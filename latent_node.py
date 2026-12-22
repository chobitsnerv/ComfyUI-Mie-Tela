"""A Pika Ref2VA render that can feed the native H3 latent upscaler."""

import json
import logging
from pathlib import Path
import sys

import folder_paths
import numpy as np
import torch
from comfy import model_management
from comfy_api.latest import io

from .backend import (
    H3_FPS, LoRA, MemoryPlan, PreviewMedia, allocate_comfy_task_directory, check_cfg_negative_prompt, executable_features,
    find_executable, find_h3_library,
    make_comfy_progress_callback, manual_runtime_identity, prepare_vram_for_subprocess, reference_frame_indices,
    record_engine_notice, run_output_process, run_with_memory_retry, runtime_root, tela_subprocess_env,
    spectral_wire_options, temporary_inputs, validate_guide_frames, validate_reference_inputs,
)
from .install import runtime_features
from .latent_worker import NATIVE_TAEH3, PIKA_KNOTS, PREVIEW_DEFAULTS, TAEH3_NAME, UPGRADE_TELA_HINT, uses_refine_modifiers
from .lora_modes import lora_arguments
from .media_tools import resolve_tools
from .nodes import (
    AUDIO_VAE, ENCODER, MISSING_CHECKPOINT, VIDEO_VAE, TelaLoRAStack, TelaRuntimeNode, checkpoint_names,
    find_weight, ordered_reference_pictures, ref2va_inputs, reference_audio_samples, resolve_weight, save_reference,
)
from .refine_request import AUDIO_SHIFT, h3_audio_steps
from .residency import AUTOMATIC, try_resident_task


PIKA_REF2VA = "pika_h3_flex_ref2va_v1_bf16.safetensors"
logger = logging.getLogger(__name__)


class TelaPikaLatent(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaPikaLatent",
            display_name="Tela Pika Latent (Ref2VA) 🐑",
            category="Mie/Tela",
            is_deprecated=True,
            description="Render with the six-step Pika Ref2VA schedule and return the native H3 video latent and original audio.",
            inputs=[
                io.Combo.Input("checkpoint", options=checkpoint_names()),
                io.String.Input("prompt", multiline=True),
                io.Int.Input("width", default=480, min=32, max=4096, step=32),
                io.Int.Input("height", default=864, min=32, max=4096, step=32),
                io.Int.Input("frames", default=73, min=5, max=14400),
                io.Int.Input("seed", default=66, min=0, max=0xFFFFFFFFFFFFFFFF,
                             control_after_generate=True),
                io.Combo.Input("vram_budget", options=["auto", "6gb", "8gb", "12gb", "16gb"]),
                io.Image.Input("reference_image", optional=True, display_name="Picture 1"),
                io.Image.Input("reference_image_2", optional=True, display_name="Picture 2"),
                TelaLoRAStack.Input("lora_stack", optional=True,
                                   tooltip="Extra LoRAs appended after the fixed Pika LoRA."),
                *ref2va_inputs(),
            ],
            outputs=[io.Latent.Output("video_latent"), io.Audio.Output("audio"), io.Image.Output("preview_frames")],
        )

    @classmethod
    def execute(cls, checkpoint, prompt, width, height, frames, seed, vram_budget,
                reference_image=None, reference_image_2=None, reference_images=None,
                reference_video=None, reference_audio=None, lora_stack=None):
        if checkpoint == MISSING_CHECKPOINT or not prompt.strip():
            raise ValueError("Select a Ref2VA checkpoint and enter a prompt.")
        if width % 32 or height % 32 or frames < 5 or (frames - 5) % 17:
            raise ValueError("Use dimensions divisible by 32 and 17 × n + 5 frames.")
        images = [image for image in (reference_image, reference_image_2, *ordered_reference_pictures(reference_images))
                  if image is not None]
        validate_reference_inputs(
            "Ref2VA", primary_picture=False, extra_picture_count=len(images),
            guide=reference_video is not None, audio=reference_audio is not None,
        )
        loras = (LoRA(find_weight("loras", PIKA_REF2VA), 1.0), *(lora_stack or ()))
        return io.NodeOutput(*generate_latent(
            checkpoint, prompt, (width, height, frames), seed, vram_budget, "lcm", PIKA_KNOTS,
            loras, images, reference_video, reference_audio, preview=True,
        ))


def video_at_h3_fps(components):
    frames = components.images
    fps = float(components.frame_rate)
    resampled = frames if (fps == H3_FPS and len(frames)) else frames[reference_frame_indices(len(frames), fps)]
    validate_guide_frames(len(resampled))
    return resampled


def prepare_live_preview(executable, preview_file, preview_settings):
    """Share decoder setup and preview transport between H3 video and still renders."""
    preview = None
    preview_media = None
    settings = {**PREVIEW_DEFAULTS, **(preview_settings or {})}
    if preview_file is not None and settings["decoder"] == NATIVE_TAEH3:
        stat = executable.stat()
        identity = manual_runtime_identity(executable, stat.st_mtime_ns, stat.st_size)
        if "native_preview" not in runtime_features(*identity):
            raise ValueError("TAEH3 Native needs the Tela 0.5.22 preview interface.")
        path = next((p for name in ("taeh3_decoder_int8.safetensors", TAEH3_NAME)
                     if (p := folder_paths.get_full_path("vae_approx", name))), None)
        if not path:
            raise FileNotFoundError("TAEH3 Native needs taeh3_decoder_int8.safetensors or "
                                    "taeh3.safetensors in models/vae_approx.")
        settings["native_path"] = Path(path).as_posix()
    if preview_file is not None:
        try:
            from comfy.latent_formats import MiniMaxH3Video

            tiny_path = None
            if settings["decoder"] == TAEH3_NAME:
                tiny_path = folder_paths.get_full_path("vae_approx", TAEH3_NAME)
                if tiny_path is None:
                    logger.warning("Tela preview could not find %s in vae_approx; using Latent2RGB.", TAEH3_NAME)
            if tiny_path or settings["frames"] > 1:
                preview_media = PreviewMedia(settings, tiny_path)
                if preview_media.sender is None:
                    settings["frames"] = 1
            preview = {
                **settings,
                "path": str(preview_file), "factors": MiniMaxH3Video.latent_rgb_factors,
                "bias": MiniMaxH3Video.latent_rgb_factors_bias,
                "tiny_vae": bool(tiny_path and preview_media.sender),
            }
        except (ImportError, AttributeError):
            logger.warning("The MiniMax H3 color transform is unavailable. Rendering without live preview.")
            preview_file = None
    return settings, preview, preview_media


def report_window_prompt_split(log_path, beats, description=None):
    """Tela logs context_window_prompts only when it split the prompt; without it the separators were encoded."""
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        if line.startswith("context_window_prompts "):
            logger.info("[Mie-Tela] Tela encoded %d window prompts: %s", beats, line.strip())
            return
    message = (f"Tela did not split the {beats} window prompts: the clip rendered as a single context window and the "
               "whole text, `||` separators included, was encoded as one prompt. Lower Window Frames or lengthen the clip.")
    record_engine_notice("warning", message, job=description, log_path=log_path, source="plugin")
    logger.warning("[Mie-Tela] %s", message)


def generate_latent(checkpoint, prompt, geometry, seed, vram_budget, sampler, knots, loras,
                    images, reference_video, reference_audio, first=None, last=None, *, preview=False,
                    video_shift=12.0, audio_mode="generate", text_encoder="auto", video_vae="auto", audio_vae="auto",
                    vae_tileshare=False, force_single_pass=False, spark=None, explicit_schedule=False,
                    audio_shift=AUDIO_SHIFT, audio_refs=(), live_preview=False, preview_settings=None,
                    window_settings=None, strict_runtime_options=False, pins=(), refmods=(),
                    residency_policy=AUTOMATIC, native_upscale=None, return_audio_latent=False, host_options=None,
                    cfg=1.0, negative_prompt="", include_guide_audio=True, keep_comfy_models=False,
                    retry_on_oom=True, video_file=None, window_beats=0):
    """Render one H3 clip natively. Returns (latent, audio, frames): frames is the decoded IMAGE tensor when
    preview is set, the Path of the encoded file when video_file (codec, preset, crf) is given, else None."""
    executable = find_executable()
    if native_upscale:
        features = executable_features(executable)
        if "native_upscale" not in features:
            raise ValueError("Native upscale requires a compatible Tela runtime (v0.5.20 or newer). "
                             "Use Update Tela in Tela Check Runtime, or update your external runtime.")
        if uses_refine_modifiers(native_upscale) and "latent_refine_modifiers" not in features:
            raise ValueError("Same-size refine, refine_steps and refine_sampler require Tela v0.5.26 or newer. "
                             f"{UPGRADE_TELA_HINT}")
    check_cfg_negative_prompt(lambda: executable_features(executable), cfg, negative_prompt)
    library = find_h3_library(executable)
    tokenizer = runtime_root(executable) / "assets" / "qwen2-tokenizer"
    if not (tokenizer / "vocab.json").is_file():
        raise FileNotFoundError("Tela latent generation requires the bundled tokenizer.")

    width, height, frames = geometry
    with temporary_inputs("mie-tela-input-") as work:
        references = [
            save_reference(image, work / f"reference-{index}.png")
            for index, image in enumerate(images, start=1)
        ]
        media = {}
        if cfg != 1.0:
            media["cfg"] = cfg
        if negative_prompt:
            media["negative_prompt"] = negative_prompt
        guide_audio = None
        if reference_video is not None:
            components = reference_video.get_components()
            guide = work / "guide.npy"
            rgb = (video_at_h3_fps(components)[..., :3].detach().cpu().clamp(0, 1) * 255).byte()
            np.save(guide, rgb.numpy(), allow_pickle=False)
            media.update(guide=str(guide), guide_fps=H3_FPS)
            if include_guide_audio:
                guide_audio = components.audio
        for key, audio in (("guide_sound", guide_audio), ("sound", reference_audio)):
            if audio is not None:
                sound = work / f"{key}.npy"
                np.save(sound, reference_audio_samples(audio).numpy(), allow_pickle=False)
                media.update({key: str(sound), f"{key}_rate": audio["sample_rate"]})
        if audio_refs:
            media["audio_refs"] = []
            for index, audio in enumerate(audio_refs, start=1):
                sound = work / f"audio-reference-{index}.npy"
                np.save(sound, reference_audio_samples(audio).numpy(), allow_pickle=False)
                media["audio_refs"].append({"path": str(sound), "rate": audio["sample_rate"]})
        if audio_mode == "forced" and reference_audio is None and guide_audio is None:
            raise ValueError("Forced audio needs a reference audio clip or a guide video with an audio track.")
        # Keep tela.log in ComfyUI's temp folder for post-run inspection and failed renders.
        output_dir = allocate_comfy_task_directory("mie-tela-latent-")
        output = output_dir / "tela.npz"
        progress_file = output_dir / "progress.json"
        preview_file = work / "preview.json" if live_preview else None
        settings, preview_config, preview_media = prepare_live_preview(executable, preview_file, preview_settings)
        if preview_config:
            media["live_preview"] = preview_config
        else:
            preview_file = None
        video_path = None
        if video_file:
            tools = resolve_tools(Path(__file__).resolve().parent, executable)
            if "ffmpeg" not in tools:
                raise ValueError("Output Mode video_file needs ffmpeg. Install or import FFmpeg from Tela Check Runtime, "
                                 "or set Output Mode to images.")
            video_path = output_dir / "tela.mp4"
            media["video_file"] = {**video_file, "path": str(video_path), "fps": H3_FPS,
                                   "ffmpeg": tools["ffmpeg"], "ffprobe": tools.get("ffprobe")}
            preview = True
        config = work / "render.json"
        # Tela uses these paths both in its filesystem API and as FFmpeg arguments.
        first_frame = save_reference(first, work / "first.png")
        last_frame = save_reference(last, work / "last.png")
        checkpoint_path = Path(folder_paths.get_full_path_or_raise("diffusion_models", checkpoint)).resolve()
        wired_host_options = spectral_wire_options(host_options, executable)
        job = {
            "library": str(library),
            "tokenizer": str(tokenizer),
            "checkpoint": str(checkpoint_path),
            "text_encoder": str(resolve_weight("text_encoders", text_encoder, ENCODER)),
            "video_vae": str(resolve_weight("vae", video_vae, VIDEO_VAE)),
            "audio_vae": str(resolve_weight("vae", audio_vae, AUDIO_VAE)),
            "sampler": sampler, "knots": knots, "explicit_schedule": explicit_schedule,
            "loras": lora_arguments(checkpoint_path, loras),
            "shift": f"{video_shift:g}/{audio_shift:g}", "audio_mode": audio_mode,
            "first_frame": first_frame.name if first_frame else None,
            "last_frame": last_frame.name if last_frame else None,
            "references": [str(path) for path in references],
            "prompt": prompt, "width": width, "height": height, "frames": frames,
            "seed": seed, "vram_budget": vram_budget, "preview": preview,
            "host_options": wired_host_options,
            "vae_tileshare": vae_tileshare,
            "force_single_pass": force_single_pass,
            "window_settings": window_settings,
            "native_upscale": native_upscale,
            # Forced tracks and partial locks can splice PCM after latent decoding.
            "return_audio_steps": h3_audio_steps(frames) if return_audio_latent and audio_mode == "generate" else 0,
            "strict_runtime_options": strict_runtime_options,
            "pins": list(pins),
            "refmods": [str(item) if isinstance(item, (str, Path)) else item.argument(work, i)
                        for i, item in enumerate(refmods)],
            "spark": spark,
            "progress_file": str(progress_file),
            **media,
        }
        worker = Path(__file__).resolve().with_name("latent_worker.py")
        try:
            description = "a native H3 latent with Force Single Pass enabled" if force_single_pass else "a native H3 latent"
            plan = MemoryPlan(vram_budget=vram_budget or "auto",
                              preload_codecs=wired_host_options.get("preload-codecs", "default"),
                              live_preview=bool(preview_config), keep_comfy_models=keep_comfy_models)

            def attempt(plan):
                # A retry rewrites the job: tighter budget, codec preloading as planned, previews off.
                host = {key: value for key, value in wired_host_options.items() if key != "preload-codecs"}
                if plan.preload_codecs != "default":
                    host["preload-codecs"] = plan.preload_codecs
                job.update(vram_budget=plan.vram_budget, host_options=host)
                if plan.live_preview and preview_config:
                    job["live_preview"] = preview_config
                else:
                    job.pop("live_preview", None)
                config.write_text(json.dumps(job), encoding="utf-8")
                progress = dict(progress_file=progress_file, preview_file=preview_file if plan.live_preview else None,
                                on_progress=make_comfy_progress_callback(settings["size"] != PREVIEW_DEFAULTS["size"]),
                                on_media=preview_media.show if preview_media and plan.live_preview else None)
                handoff = dict(vram_budget=plan.vram_budget, keep_comfy_models=plan.keep_comfy_models)
                if not try_resident_task(executable, library, config, output, model_management, description,
                                         residency_policy=residency_policy, **handoff, **progress):
                    prepare_vram_for_subprocess(model_management, **handoff)
                    run_output_process(
                        [sys.executable, str(worker), str(config), str(output)], output,
                        model_management.throw_exception_if_processing_interrupted, description,
                        env=tela_subprocess_env(executable, library=library), cwd=work, **progress,
                    )

            run_with_memory_retry(attempt, plan, enabled=retry_on_oom, model_management=model_management,
                                  log_path=output.with_suffix(".log"), description=description)
            if window_beats:
                report_window_prompt_split(output.with_suffix(".log"), window_beats, description)
            with np.load(output, allow_pickle=False) as data:
                latent = {"samples": torch.from_numpy(data["latent"]).unsqueeze(0)}
                if "audio_latent" in data:
                    latent["generated_audio"] = torch.from_numpy(data["audio_latent"]).unsqueeze(0)
                audio = {
                    "waveform": torch.from_numpy(data["audio"]).transpose(0, 1).unsqueeze(0).contiguous(),
                    "sample_rate": int(data["audio_rate"]),
                }
                preview_frames = torch.from_numpy(data["frames"]).float().div_(255) if preview and "frames" in data else None
            if video_path is not None:
                if not video_path.is_file() or not video_path.stat().st_size:
                    raise RuntimeError(f"Tela decoded the clip but no video file was written to {video_path}.")
                return latent, audio, video_path
            return latent, audio, preview_frames
        finally:
            if preview_media is not None:
                preview_media.close()
            output.unlink(missing_ok=True)
            progress_file.unlink(missing_ok=True)
