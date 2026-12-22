"""Tela Dub Video: a generated soundtrack for an existing clip whose video stream Tela copies unchanged.

Tela's --dub locks every video latent of the clip, samples audio from the prompt and remuxes the source
video stream with the new track (-c:v copy, AAC 192k), so the picture is never re-encoded. The node runs
the Tela CLI: the ABI returns no frames for a dub and would leave the remux to the host.
"""

import logging

from comfy_api.latest import io

from .backend import allocate_comfy_task_directory, temporary_inputs
from .cli_media import (audio_track, keep_comfy_models, retry_on_oom, run_cli, runtime_args, video_file, video_source,
                        weight_path, write_prompt)
from .lora_modes import lora_arguments
from .nodes import TelaRuntimeNode, save_audio_reference
from .sampler_node import effective_vram_budget
from .sampler_v2 import TelaModel, TelaOptions
from .viggle_node import viggle_size, viggle_size_inputs

logger = logging.getLogger(__name__)

H3_FPS = 24
MIN_FRAMES = 5
# Tela's remux copies the source video stream, so the output keeps a container that can hold it.
# Anything else goes to Matroska, which stores every stream ffmpeg can copy.
CONTAINERS = {".mp4": ".mp4", ".m4v": ".mp4", ".mov": ".mov", ".mkv": ".mkv", ".webm": ".webm"}
# Chained settings that Tela rejects together with --dub, or that cannot apply to a copied video stream.
INCOMPATIBLE = (
    ("native_upscale", "Tela Native Upscale Settings and Tela RefVSR Settings do not apply to Tela Dub Video: "
                       "the video stream is copied unchanged. Disconnect them."),
    ("live_preview", "Live previews are not available on Tela Dub Video: Tela does not decode the video."),
)


def round_up_frames(frames):
    """Tela's rule for --frames: the next 17 × n + 5 at or above frames (native/src/models/h3/geometry.cpp)."""
    return frames + (5 - frames % 17 + 17) % 17


def dub_span(frames):
    """The frames Tela dubs without --frames: the longest 17 × n + 5 span of the clip on the 24 fps timeline."""
    return (frames - MIN_FRAMES) // 17 * 17 + MIN_FRAMES


def source_frames(video):
    """The clip's frame count on Tela's 24 fps timeline, or None when the VIDEO object cannot tell.

    Tela resamples the dub clip to 24 fps before it locks the latents (engine::inpaint::load_canvas)."""
    try:
        duration = float(video.get_duration())
    except Exception:
        try:
            duration = int(video.get_frame_count()) / float(video.get_frame_rate())
        except Exception:
            return None
    if not duration > 0:
        return None
    return int(duration * H3_FPS + 1e-6)


def check_frames(frames, available):
    """Validate the Frames control against the clip's 24 fps frame count; returns the --frames value, 0 for Tela's default."""
    if type(frames) is not int or frames < 0:
        raise ValueError("Frames must be 0 or a positive whole number.")
    if available is not None and available < MIN_FRAMES:
        raise ValueError(f"Tela Dub Video needs a clip of at least {MIN_FRAMES} frames at 24 fps; this one has {available}.")
    if frames:
        needed = round_up_frames(frames)
        if available is not None and needed > available:
            raise ValueError(f"Frames {frames} rounds up to {needed}, but the clip has {available} frames at 24 fps. "
                             f"Set Frames to 0 to dub the first {dub_span(available)} frames, or lower it.")
    return frames


def check_dub_options(settings):
    """Reject chained settings that cannot apply to a dub and drop the ones Tela would ignore.

    Returns the video codec the user asked for, which must be auto: the dubbed file keeps the source stream."""
    for key, message in INCOMPATIBLE:
        if settings.get(key):
            raise ValueError(message)
    if settings.get("spectral") not in (None, "", "off"):
        raise ValueError("Tela rejects Spectral with dubbing (spectral: cannot be combined with --dub). "
                         "Set Tela Spectral Settings to off or disconnect it.")
    codec = settings.pop("video_codec", None)
    settings.pop("video_preset", None)
    if codec not in (None, "auto"):
        raise ValueError("Tela Video Encoding Options does not apply to Tela Dub Video: the dubbed file keeps the source "
                         "video stream (-c:v copy). Set its codec to auto or disconnect it.")


def output_name(source):
    """The output file name for a source clip: the same container when the copied stream fits it, else Matroska."""
    return "dub" + CONTAINERS.get(source.suffix.lower(), ".mkv")


class TelaDubVideo(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaDubVideo", display_name="Tela Dub Video 🐑", category="Mie/Tela",
            description="Generate a soundtrack for an existing clip. Tela locks the picture, samples audio from the "
                        "prompt and copies the video stream unchanged into the output (Tela --dub).",
            inputs=[
                TelaModel.Input("model", tooltip="Tela H3 Models with an H3 video checkpoint, for example Ref2VA with "
                                                 "the Pika flex LoRA as in Tela's dubbing example."),
                TelaOptions.Input("options", optional=True,
                                  tooltip="Chain Tela Runtime Settings for VRAM, RAM or GPU limits and Tela Guidance "
                                          "Settings for CFG. Upscale, Spectral and Video Encoding settings do not apply."),
                io.Video.Input("video", tooltip="The clip to dub. Its video stream is copied unchanged; its own "
                                                "soundtrack is replaced. Tela samples the clip at 24 fps."),
                io.String.Input("prompt", multiline=True,
                                tooltip="Describe the sound: ambience, effects, music or speech. 描述需要的声音。"),
                io.Int.Input("seed", default=42, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True),
                io.Int.Input("steps", default=0, min=0, max=1000, display_name="Steps (0 = Default)",
                             tooltip="0 keeps Tela's schedule for the checkpoint and LoRA."),
                io.Int.Input("frames", default=0, min=0, max=1000000, display_name="Frames (0 = Default)",
                             tooltip="0 dubs the longest 17 × n + 5 span of the clip. A smaller count dubs the first "
                                     "frames only; Tela rounds it up to 17 × n + 5."),
                io.Audio.Input("reference_audio", optional=True, display_name="Reference Audio (Ref2VA)",
                               tooltip="One voice or sound clip that guides the generated track. Needs a Ref2VA "
                                       "checkpoint."),
                *viggle_size_inputs(),
            ],
            outputs=[io.Video.Output("video"), io.Audio.Output("audio")],
        )

    @classmethod
    def execute(cls, model, video, prompt, seed, steps=0, frames=0, options=None, reference_audio=None,
                size_mode=None, megapixels=0.5, width=960, height=544):
        settings = dict(options or {})
        check_dub_options(settings)
        if not isinstance(size_mode, dict):
            size_mode = dict(size_mode=size_mode or "Megapixels", megapixels=megapixels, width=width, height=height)
        size = viggle_size(video, size_mode, label="Dub")
        if type(steps) is not int or steps < 0:
            raise ValueError("Steps must be 0 or a positive whole number.")
        available = source_frames(video)
        frames = check_frames(frames, available)
        planned = frames or (dub_span(available) if available else 0)
        if settings.get("force_single_pass") and not planned:
            raise ValueError("Set Frames on Tela Dub Video to use Force Single Pass, or disconnect Tela Window Settings.")
        if available is not None:
            logger.info("[Mie-Tela] Dub: %d of %d frames at 24 fps, size %s", planned, available, size or "source")
        checkpoint = weight_path("diffusion_models", model["checkpoint"])
        vae = weight_path("vae", model["video_vae"])
        budget = effective_vram_budget(settings.get("vram_budget", "auto"), settings.get("custom_vram_budget", ""))
        task = allocate_comfy_task_directory("mie-tela-dub-")
        with temporary_inputs("inputs-", parent=task) as work:
            source = video_source(video, work)
            args = ["--checkpoint", str(checkpoint),
                    "--text-encoder", str(weight_path("text_encoders", model["text_encoder"])),
                    "--video-vae", str(vae), "--video-vae-decode", str(vae),
                    "--audio-vae", str(weight_path("vae", model["audio_vae"])),
                    "--dub", str(source), "--audio", "generate",
                    "--prompt", write_prompt(work, prompt), "--seed", str(seed), "--vram-budget", budget]
            if steps:
                args.extend(["--steps", str(steps)])
            if frames:
                args.extend(["--frames", str(frames)])
            if size:
                args.extend(["--size", size])
            for item in lora_arguments(checkpoint, model.get("lora_stack") or ()):
                args.extend(["--lora", item])
            if reference_audio is not None:
                args.extend(["--ref", str(save_audio_reference(reference_audio, work / "audio.wav"))])
            args.extend(runtime_args(settings, h3=True, work=work, frames=planned or None))
            output = run_cli(task, args, output_name(source), vram_budget=budget,
                             keep_comfy_models=keep_comfy_models(settings), retry_on_oom=retry_on_oom(settings))
        return io.NodeOutput(video_file(output), audio_track(output))
