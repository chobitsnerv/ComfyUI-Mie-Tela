"""Ideogram 4.6 has its own VAE and edit semantics, independent of H3."""

from comfy_api.latest import io

from .backend import allocate_comfy_task_directory, temporary_inputs
from .cli_media import (keep_comfy_models, pictures_input, retry_on_oom, run_cli, runtime_args, weight_input, weight_path,
                        write_pictures, write_prompt)
from .image_node import load_still
from .nodes import TelaLoRAStack, TelaRuntimeNode, save_reference


def canvas_args(work, canvas, mask, denoise, diff_diffusion, facefix, invert, grow, feather):
    if canvas.ndim != 4 or len(canvas) != 1:
        raise ValueError("Ideogram Canvas expects a single image.")
    args = ["--canvas", str(save_reference(canvas, work / "canvas.png")),
            "--denoise", str(denoise), "--diff-diffusion", diff_diffusion]
    if mask is not None:
        from PIL import Image
        if mask.ndim == 3 and len(mask) == 1:
            mask = mask[0]
        if mask.ndim != 2:
            raise ValueError("Ideogram Canvas expects a single mask.")
        path = work / "mask.png"
        Image.fromarray((mask.detach().cpu().float().clamp(0, 1) * 255).round().byte().numpy()).save(path)
        spec = str(path) + (":invert" if invert else "")
        if grow:
            spec += f":grow={grow}"
        if feather:
            spec += f":feather={feather}"
        args.extend(["--mask", spec])
    if facefix:
        args.append("--facefix")
    return args


def validate_size(size_mode, width, height):
    if size_mode in ("match first picture", "canvas"):
        return
    if size_mode != "custom":
        raise ValueError("Choose custom or match first picture for Ideogram Size Mode.")
    for name, value in (("width", width), ("height", height)):
        if type(value) is not int or not 1 <= value <= 16384:
            raise ValueError(f"Ideogram {name} must be an integer between 1 and 16384.")


def ideogram_args(checkpoint, text_encoder, vae, prompt, size_mode, width, height, steps, seed,
                  vram_budget, snapback, pictures, loras):
    validate_size(size_mode, width, height)
    args = ["--checkpoint", str(checkpoint), "--text-encoder", str(text_encoder),
            "--vae", str(vae), "--prompt", prompt, "--seed", str(seed)]
    if size_mode == "custom":
        args.extend(["--size", f"{width}x{height}"])
    elif size_mode == "match first picture" and not pictures:
        raise ValueError("Match first picture requires a connected reference image.")
    if steps:
        args.extend(["--steps", str(steps)])
    if vram_budget.strip():
        args.extend(["--vram-budget", vram_budget.strip()])
    if snapback != "default":
        args.extend(["--snapback", snapback])
    for path in pictures:
        args.extend(["--ref", str(path)])
    for lora in loras or ():
        # No H3 header probe. Omitting mode delegates the default to Tela.
        spec = f"{lora.path}:{lora.strength:g}" if lora.mode == "auto" else lora.argument()
        args.extend(["--lora", spec])
    return args


class TelaIdeogramImage(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaIdeogramImage", display_name="Tela Ideogram Image 🐑", category="Mie/Tela",
            is_deprecated=True,
            description="Ideogram 4.6 dev. Generate an image, edit one picture or combine multiple references.",
            inputs=[
                weight_input("checkpoint", "diffusion_models", "Ideogram Model"),
                weight_input("text_encoder", "text_encoders", "Text Encoder"),
                weight_input("vae", "vae", "VAE"),
                io.String.Input("prompt", multiline=True),
                io.Combo.Input("size_mode", options=["custom", "match first picture"],
                               tooltip="Match omits width and height. 匹配首张参考图时忽略下方宽高。"),
                io.Int.Input("width", default=1024, min=1, max=16384, step=16),
                io.Int.Input("height", default=1024, min=1, max=16384, step=16),
                io.Int.Input("steps", default=0, min=0, max=1000, display_name="Steps (0 = Default)"),
                io.Int.Input("seed", default=42, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True),
                io.String.Input("vram_budget", default="auto"),
                io.Combo.Input("snapback", options=["default", "on", "off"],
                               tooltip="Background protection for same-size edits. 同尺寸编辑时保护原图背景。"),
                pictures_input(),
                TelaLoRAStack.Input("lora_stack", optional=True, tooltip="Auto leaves the mode to Tela."),
            ], outputs=[io.Image.Output("image")],
        )

    @classmethod
    def execute(cls, checkpoint, text_encoder, vae, prompt, size_mode, width, height, steps, seed,
                vram_budget, snapback, reference_images=None, lora_stack=None, runtime_options=None,
                canvas=None, mask=None, denoise=0.7, diff_diffusion="auto", facefix=False,
                invert=False, grow=0, feather=0):
        validate_size(size_mode, width, height)
        task = allocate_comfy_task_directory("mie-tela-ideogram-")
        with temporary_inputs("inputs-", parent=task) as work:
            args = ideogram_args(
                weight_path("diffusion_models", checkpoint), weight_path("text_encoders", text_encoder),
                weight_path("vae", vae), write_prompt(work, prompt), size_mode, width, height, steps, seed,
                vram_budget, snapback, write_pictures(reference_images, work), lora_stack,
            )
            if canvas is not None:
                args.extend(canvas_args(work, canvas, mask, denoise, diff_diffusion, facefix, invert, grow, feather))
            output = run_cli(task, args + runtime_args(runtime_options), "ideogram.png", vram_budget=vram_budget,
                             keep_comfy_models=keep_comfy_models(runtime_options),
                             retry_on_oom=retry_on_oom(runtime_options))
            try:
                return io.NodeOutput(load_still(output))
            finally:
                output.unlink(missing_ok=True)
