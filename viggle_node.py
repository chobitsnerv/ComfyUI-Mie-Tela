"""Viggle Remake uses a source video followed by picture references."""

import math

from comfy_api.latest import io

from .backend import allocate_comfy_task_directory, temporary_inputs
from .cli_media import (
    keep_comfy_models, pictures_input, retry_on_oom, run_cli, runtime_args, video_output, video_source, weight_input,
    weight_path,
    write_pictures, write_prompt,
)
from .nodes import TelaRuntimeNode

EDIT_KNOTS = "1.0,0.983607,0.96,0.923077,0.857143,0.705882,0.0"


def viggle_size_inputs():
    # Fixed sockets keep the reference-image autogrow group stable across reloads.
    return [
        io.Combo.Input("size_mode", display_name="Size Mode", optional=True, socketless=True,
                       options=["Megapixels", "Match Source", "Custom", "Tela Default"], default="Megapixels",
                       tooltip="Match Source rounds each dimension to the nearest multiple of 32."),
        io.Float.Input("megapixels", optional=True, socketless=True, default=0.5, min=0.01, max=16.0, step=0.01,
                       display_name="Megapixels", tooltip="Fit the source aspect ratio. 按源视频比例计算尺寸。"),
        io.Int.Input("width", optional=True, socketless=True, default=960, min=32, max=8192, step=32, display_name="Width"),
        io.Int.Input("height", optional=True, socketless=True, default=544, min=32, max=8192, step=32, display_name="Height"),
    ]


def viggle_size(video, size_mode, label="Viggle"):
    """The --size text for a node with the Viggle size controls; label names the node in error messages."""
    mode = size_mode["size_mode"]
    if mode == "Tela Default":
        return ""
    if mode == "Megapixels":
        mp = size_mode["megapixels"]
        if not math.isfinite(mp) or not 0.01 <= mp <= 16:
            raise ValueError(f"{label} Megapixels must be between 0.01 and 16.")
        return f"{mp:g}mp"
    if mode == "Match Source":
        width, height = video.get_dimensions()
        if width <= 0 or height <= 0:
            raise ValueError("Cannot determine the source video dimensions.")
        width, height = (max(32, (n + 16) // 32 * 32) for n in (width, height))
    elif mode == "Custom":
        width, height = size_mode["width"], size_mode["height"]
        if any(type(n) is not int or not 32 <= n <= 8192 or n % 32 for n in (width, height)):
            raise ValueError(f"{label} Width and Height must be multiples of 32 from 32 to 8192.")
    else:
        raise ValueError(f"Unknown {label} size mode: {mode}")
    return f"{width}x{height}"


def viggle_args(checkpoint, text_encoder, video_vae, audio_vae, task_type, source, pictures,
                prompt, size, frames, seed, pins, knots, vram_budget):
    args = ["--preset", "viggle-remake", "--checkpoint", str(checkpoint),
            "--text-encoder", str(text_encoder), "--video-vae", str(video_vae),
            "--video-vae-decode", str(video_vae), "--audio-vae", str(audio_vae),
            "--ref", str(source)]
    for picture in pictures:
        args.extend(["--ref", str(picture)])
    args.extend(["--prompt", prompt, "--seed", str(seed)])
    if frames:
        args.extend(["--frames", str(frames)])
    for key, value in (("--size", size), ("--pins", pins), ("--vram-budget", vram_budget)):
        if value.strip():
            args.extend([key, value.strip()])
    schedule = knots.strip() or (EDIT_KNOTS if task_type == "edit" else "")
    if schedule:
        args.extend(["--knots", schedule])
    return args


class TelaViggleRemake(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaViggleRemake", display_name="Tela Viggle Remake 🐑", category="Mie/Tela",
            is_deprecated=True,
            description="Video editing or subject replacement with dedicated Viggle Remake weights.",
            inputs=[
                io.Video.Input("video"),
                weight_input("checkpoint", "diffusion_models", "Viggle Model"),
                weight_input("text_encoder", "text_encoders", "Text Encoder"),
                weight_input("video_vae", "vae", "Video VAE"),
                weight_input("audio_vae", "vae", "Audio VAE"),
                io.Combo.Input("task_type", options=["swap", "edit"],
                               tooltip="Select matching weights above. Edit uses the official six-step knots. "
                                       "请同时选择对应的主模型，Edit 使用官方六步时间表。"),
                io.String.Input("prompt", multiline=True),
                io.String.Input("size", default="", display_name="Legacy Size"),
                io.Int.Input("frames", default=0, min=0, max=1000000, display_name="Frames (0 = Default)"),
                io.Int.Input("seed", default=42, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True),
                io.String.Input("pins", default="", tooltip="Picture order only, e.g. none,0. 按参考图片顺序指定帧号。"),
                io.String.Input("knots", default="", tooltip="Override the task schedule with comma-separated sigmas.",
                                advanced=True),
                io.String.Input("vram_budget", default="auto"),
                pictures_input(),
                *viggle_size_inputs(),
            ], outputs=[io.Video.Output("video")],
        )

    @classmethod
    def execute(cls, video, checkpoint, text_encoder, video_vae, audio_vae, task_type, prompt,
                frames, seed, pins, knots, vram_budget, reference_images=None, runtime_options=None,
                size="", size_mode=None, megapixels=0.5, width=960, height=544):
        # An externally wired size or an old API value must still reach Tela verbatim.
        if not size.strip() and size_mode is not None:
            if isinstance(size_mode, str):
                size_mode = dict(size_mode=size_mode, megapixels=megapixels, width=width, height=height)
            size = viggle_size(video, size_mode)
        task = allocate_comfy_task_directory("mie-tela-remake-")
        with temporary_inputs("inputs-", parent=task) as work:
            args = viggle_args(
                weight_path("diffusion_models", checkpoint), weight_path("text_encoders", text_encoder),
                weight_path("vae", video_vae), weight_path("vae", audio_vae), task_type,
                video_source(video, work), write_pictures(reference_images, work),
                write_prompt(work, prompt), size, frames, seed, pins, knots, vram_budget,
            )
            args.extend(runtime_args(runtime_options, h3=True, work=work, frames=frames))
            output = run_cli(task, args, "remake.mp4", vram_budget=vram_budget,
                             keep_comfy_models=keep_comfy_models(runtime_options),
                             retry_on_oom=retry_on_oom(runtime_options))
        return video_output(output)
