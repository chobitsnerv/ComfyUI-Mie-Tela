"""Tela image node — MiniMax-H3-Image still generation.

Renders a single still with the external Sfumato Tela runtime and returns it as a
native ComfyUI IMAGE tensor, so the result can feed any downstream image node.

H3 Image V2 renders on the resident H3 worker when Model Residency allows it, so
consecutive stills reuse the loaded model. Live preview uses the worker's native
step callback. Both write the final Image VAE output to the same PNG handoff as
the original `tela render` CLI path, which remains the fallback.
"""

import json
from pathlib import Path
import sys

import numpy as np
import torch
from PIL import Image
from comfy import model_management
from comfy_api.latest import io
import folder_paths

from .backend import (
    MAX_REFERENCE_IMAGES, MemoryPlan,
    allocate_comfy_task_directory, find_executable, find_h3_library, make_comfy_progress_callback,
    prepare_vram_for_subprocess, runtime_root, spectral_wire_options,
    run_output_process, run_with_memory_retry, tela_subprocess_env, temporary_inputs,
)
from .lora_modes import lora_arguments
from .nodes import TelaLoRAStack, TelaRuntimeNode, ordered_reference_pictures, save_reference
from .sampler_node import SELECT_ENCODER, SELECT_VAE


MISSING_IMAGE_CHECKPOINT = "(add a MiniMax H3 Image checkpoint)"


def image_checkpoint_names() -> list[str]:
    """Checkpoints that can plausibly drive H3-Image.

    Tela loads whatever `--checkpoint` points at, so every diffusion_models entry is
    offered; the ones whose name mentions image are listed first for convenience.
    """
    names = folder_paths.get_filename_list("diffusion_models") or []
    if not names:
        return [MISSING_IMAGE_CHECKPOINT]
    preferred = [name for name in names if "image" in Path(name).name.lower()]
    rest = [name for name in names if name not in preferred]
    return preferred + rest


def image_options(*, checkpoint, text_encoder, image_vae, steps, sampler, vram_budget,
                  extra_loras=(), video_vae=None, plato_key=None):
    # Keep explicit LoRA order and omit steps=0 to use the checkpoint schedule.
    options = [
        ("checkpoint", str(checkpoint)), ("text-encoder", str(text_encoder)),
        ("image-vae", str(image_vae)), ("sampler", sampler), ("audio", "none"),
        ("vram-budget", vram_budget), ("lora", "none"),
    ]
    if plato_key is not None:
        options.append(("plato-key", str(plato_key)))
    if steps:
        options.append(("steps", str(steps)))
    options.extend(("lora", spec) for spec in lora_arguments(checkpoint, extra_loras))
    if video_vae is not None:
        options.append(("video-vae", str(video_vae)))
    return options


def image_command(*, executable, prompt_file, output, width, height, seed,
                  reference_images=(), video_vae=None, runtime_args=(), **model) -> list[str]:
    if width <= 0 or height <= 0 or width % 32 or height % 32:
        raise ValueError("Width and height must be positive multiples of 32.")
    options = image_options(**model, video_vae=video_vae if reference_images else None)
    return [
        str(executable), "render", *(v for k, val in options for v in ("--" + k, val)),
        "--prompt", f"@{prompt_file}", "--width", str(width), "--height", str(height),
        "--seed", str(seed), *([] if "--cfg" in runtime_args else ["--cfg", "1.0"]),
        "--preview", "off", *runtime_args, "-o", str(output),
        *(v for picture in reference_images for v in ("--ref", str(picture))),
    ]


def still_job(library, tokenizer, settings, pictures, prompt, width, height, seed, model, *, progress_file, preview=None):
    """The worker job for one still: image_options() as key=value pairs plus the render inputs.

    The CLI command and this job come from the same image_options() call, so a still renders
    with the same model options on both transports. --prompt, --cfg, --prompt-neg, --width,
    --height, --seed and --ref become fields of the native Inputs structure.
    """
    from .cli_media import runtime_values

    values = runtime_values({**settings, "live_preview": False}, h3=True)
    cfg = float(values.pop("cfg", 1.0))
    negative = values.pop("prompt-neg", "")
    # Tela Video Encoding Options only configure the CLI's MP4 writer. The H3 engine parser rejects
    # unknown keys, and a PNG has no codec, so a chain the CLI accepts must not fail on the worker.
    for key in ("video-codec", "video-preset"):
        values.pop(key, None)
    options = [*image_options(**model), ("tokenizer", str(tokenizer)), *values.items()]
    job = {
        "library": str(library), "image_options": [f"{k}={v}" for k, v in options],
        "prompt": prompt, "negative_prompt": negative, "cfg": cfg,
        "width": width, "height": height, "frames": 1, "seed": seed,
        "references": [str(p) for p in pictures], "vram_budget": model["vram_budget"],
        "progress_file": str(progress_file),
    }
    if preview:
        job["live_preview"] = preview
    return job


def vram_handoff(settings, vram_budget):
    """What ComfyUI frees before a still: only this job's budget with Keep ComfyUI Models on, otherwise everything."""
    from .cli_media import keep_comfy_models

    return dict(vram_budget=vram_budget, keep_comfy_models=keep_comfy_models(settings))


def render_still_natively(executable, work, output, settings, pictures, prompt, width, height, seed, model):
    """Render one still through Tela's native library, or return False so the CLI path runs.

    The resident H3 worker is tried first, under the Model Residency policy of the connected
    Tela Runtime Settings, so consecutive stills reuse the loaded model. When no worker may be
    used, a live preview still needs the native step callback and runs a one-shot worker; a
    plain render returns False and keeps the original `tela render` command.
    """
    from .latent_node import prepare_live_preview
    from .latent_worker import PREVIEW_DEFAULTS
    from .residency import AUTOMATIC, try_resident_task

    if width <= 0 or height <= 0 or width % 32 or height % 32:
        raise ValueError("Width and height must be positive multiples of 32.")
    live = bool(settings.get("live_preview"))
    try:
        library = find_h3_library(executable)
    except FileNotFoundError:
        if live:
            raise
        return False
    tokenizer = runtime_root(executable) / "assets" / "qwen2-tokenizer"
    if not (tokenizer / "vocab.json").is_file():
        if live:
            raise FileNotFoundError("H3 Image live preview requires the bundled tokenizer.")
        return False
    config = work / "image.json"
    progress_file = work / "progress.json"
    preview_file = work / "preview.json" if live else None
    preview_settings = {k: settings.get("preview_" + k, v) for k, v in PREVIEW_DEFAULTS.items()}
    preview_settings["frames"] = 1
    params, preview, media = prepare_live_preview(executable, preview_file, preview_settings)
    try:
        config.write_text(json.dumps(still_job(
            library, tokenizer, settings, pictures, prompt, width, height, seed, model,
            progress_file=progress_file, preview=preview,
        )), encoding="utf-8")
        description = "a rendered still"
        handoff = vram_handoff(settings, model["vram_budget"])
        progress = dict(progress_file=progress_file, preview_file=preview_file if preview else None,
                        on_progress=make_comfy_progress_callback(params["size"] != PREVIEW_DEFAULTS["size"]),
                        on_media=media.show if media else None)
        if try_resident_task(executable, library, config, output, model_management, description,
                             residency_policy=settings.get("residency_policy", AUTOMATIC), **handoff, **progress):
            return True
        if not live:
            return False
        prepare_vram_for_subprocess(model_management, **handoff)
        run_output_process(
            [sys.executable, str(Path(__file__).with_name("latent_worker.py")), str(config), str(output)],
            output, model_management.throw_exception_if_processing_interrupted, description,
            env=tela_subprocess_env(executable, library=library), cwd=work, **progress,
        )
        return True
    finally:
        if media is not None:
            media.close()


def load_still(path: Path) -> torch.Tensor:
    """Read a rendered PNG back as an IMAGE batch of one frame, [1, H, W, 3]."""
    with Image.open(path) as handle:
        rgb = handle.convert("RGB")
        pixels = np.asarray(rgb, dtype=np.float32) / 255.0
    return torch.from_numpy(pixels).unsqueeze(0)


class TelaImage(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaImage",
            display_name="Tela Image 🐑",
            category="Mie/Tela",
            description=(
                "Generate an image or edit a reference with MiniMax-H3-Image. "
                "Connect the source as Picture 1 and describe what to change and keep. "
                "Needs an H3-Image checkpoint and the 2D Image VAE; returns a ComfyUI IMAGE."
            ),
            not_idempotent=True,
            inputs=[
                io.Combo.Input("checkpoint", options=image_checkpoint_names(),
                               tooltip="MiniMax-H3-Image diffusion model."),
                io.Combo.Input("text_encoder", options=[SELECT_ENCODER, *folder_paths.get_filename_list("text_encoders")],
                               default=SELECT_ENCODER,
                               tooltip="H3 Qwen3-VL 32B or, in V2, a smaller Qwen3-VL with a matching Plato Key."),
                io.Combo.Input("image_vae", options=[SELECT_VAE, *folder_paths.get_filename_list("vae")],
                               default=SELECT_VAE, display_name="Image VAE (H3)",
                               tooltip="Select a MiniMax H3 2D Image VAE from vae."),
                io.Combo.Input("video_vae", optional=True, display_name="Video VAE",
                               options=["auto", *folder_paths.get_filename_list("vae")], default="auto",
                               tooltip="Editing only. Choose a full H3 Video VAE (INT8 ConvRot or FP16) to encode "
                                       "the references. Auto uses Tela's search paths. Image VAE decodes the result. "
                                       "仅编辑图片时使用。选择完整的 H3 视频 VAE 编码参考图。auto 由 Tela 查找，"
                                       "文生图可留在 auto。图片 VAE 负责解码结果。"),
                io.String.Input("prompt", multiline=True),
                io.Int.Input("width", default=1024, min=32, max=8192, step=32, tooltip="Multiples of 32. 16 MP is 3552x4736."),
                io.Int.Input("height", default=1024, min=32, max=8192, step=32, tooltip="Multiples of 32. 16 MP is 3552x4736."),
                io.Int.Input("steps", default=0, min=0, max=100, display_name="Steps (0 = Auto)",
                             tooltip="0 lets Tela use the checkpoint's native schedule."),
                io.Int.Input("seed", default=42, min=0, max=0xFFFFFFFFFFFFFFFF,
                             control_after_generate=True),
                io.String.Input("sampler", default="euler",
                               tooltip="Any Tela sampler: lcm, euler, piflow, res_2s, euler_ancestral, res_multistep, dpmpp_2m, dpmpp_2m_sde, er_sde, dpmpp_3m_sde."),
                io.String.Input("vram_budget", default="8gb",
                               tooltip="auto, or a hard cap such as 6gb / 8gb / 12gb / 16gb / 7230mb, up to 1024 GiB."),
                io.Autogrow.Input("reference_images", optional=True,
                                  display_name="Reference Pictures",
                                  template=io.Autogrow.TemplatePrefix(
                                      input=io.Image.Input("reference_picture"),
                                      prefix="ref_image_", min=0, max=MAX_REFERENCE_IMAGES,
                                  ),
                                  tooltip="Connect the original image first. Refer to it as <Picture 1> in the edit prompt. "
                                          "Up to nine pictures in connected socket order. No pixel mask is applied."),
                TelaLoRAStack.Input("lora_stack", optional=True),
            ],
            outputs=[io.Image.Output("image")],
        )

    @classmethod
    def execute(cls, checkpoint, text_encoder, image_vae, prompt, width, height,
                steps, seed, sampler, vram_budget, lora_stack=None,
                reference_images=None, video_vae="auto", runtime_options=None, plato_key="none") -> io.NodeOutput:
        if checkpoint == MISSING_IMAGE_CHECKPOINT:
            raise ValueError(MISSING_IMAGE_CHECKPOINT)
        if text_encoder in (SELECT_ENCODER, "auto", ""):
            raise ValueError("Select the H3 text encoder.")
        if image_vae in (SELECT_VAE, "auto"):
            raise ValueError("Select a MiniMax H3 2D Image VAE.")
        if not prompt.strip():
            raise ValueError("Enter an image prompt.")
        executable = find_executable()
        checkpoint_path = Path(folder_paths.get_full_path_or_raise("diffusion_models", checkpoint)).resolve()
        encoder_path = Path(folder_paths.get_full_path_or_raise("text_encoders", text_encoder)).resolve()
        key_path = (None if plato_key in (None, "none") else
                    Path(folder_paths.get_full_path_or_raise("plato_keys", plato_key)).resolve())
        vae_path = Path(folder_paths.get_full_path_or_raise("vae", image_vae)).resolve()
        references = ordered_reference_pictures(reference_images)
        video_path = None
        if references and video_vae not in (None, "", "auto"):
            video_path = Path(folder_paths.get_full_path_or_raise("vae", video_vae)).resolve()

        task = allocate_comfy_task_directory("mie-tela-image-")
        output = task / "tela.png"
        with temporary_inputs("inputs-", parent=task) as work:
            from .cli_media import retry_on_oom, runtime_args
            pictures = [save_reference(image, work / f"ref-{index}.png")
                        for index, image in enumerate(references, start=1)]
            settings = spectral_wire_options(runtime_options, executable)
            model = dict(checkpoint=checkpoint_path, text_encoder=encoder_path, image_vae=vae_path,
                         video_vae=video_path, steps=steps, sampler=sampler, vram_budget=vram_budget,
                         extra_loras=tuple(lora_stack or ()), plato_key=key_path)
            try:
                def attempt(plan):
                    # The V2 wrapper always passes runtime_options (an empty dict when no Tela Runtime Settings
                    # is chained); Model Residency then defaults to Automatic as for the video samplers. The
                    # original Tela Image node passes None and keeps the CLI. A retry after running out of
                    # memory applies its tighter plan to the settings and the model budget on both transports.
                    planned = plan.settings_for(settings)
                    planned_model = {**model, "vram_budget": plan.vram_budget}
                    native = runtime_options is not None and render_still_natively(
                        executable, work, output, planned, pictures, prompt, width, height, seed, planned_model)
                    if not native:
                        prompt_file = work / "prompt.txt"
                        prompt_file.write_text(prompt, encoding="utf-8")
                        command = image_command(
                            executable=executable, prompt_file=prompt_file.relative_to(task), output=Path(output.name),
                            width=width, height=height, seed=seed, **planned_model,
                            reference_images=[picture.relative_to(task) for picture in pictures],
                            runtime_args=runtime_args(planned, h3=True, work=work),
                        )
                        prepare_vram_for_subprocess(model_management, **vram_handoff(planned, plan.vram_budget))
                        run_output_process(
                            command, output, model_management.throw_exception_if_processing_interrupted,
                            "a rendered still", env=tela_subprocess_env(executable), cwd=task,
                        )

                run_with_memory_retry(attempt, MemoryPlan.from_settings(settings, vram_budget),
                                      enabled=retry_on_oom(runtime_options), model_management=model_management,
                                      log_path=output.with_suffix(".log"), description="a rendered still")
            except BaseException:
                output.unlink(missing_ok=True)
                raise
            image = load_still(output)
        output.unlink(missing_ok=True)
        return io.NodeOutput(image)
