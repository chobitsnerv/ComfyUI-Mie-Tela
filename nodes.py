"""ComfyUI inputs and VIDEO output for the independent Tela runtime."""
import json
from pathlib import Path
import wave

import folder_paths
from comfy import model_management
from comfy_api.latest import InputImpl, Types, io
from PIL import Image

from .backend import (
    MAX_REFERENCE_IMAGES, LoRA, Weights, allocate_comfy_task_directory, apply_memory_plan, find_executable,
    memory_plan_from_command, prepare_vram_for_subprocess, render_command, run_render, run_with_memory_retry,
    runtime_cache_key, temporary_inputs, validate_reference_inputs,
)


MISSING_CHECKPOINT = "(add a MiniMax H3 video checkpoint)"
ENCODER = "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
VIDEO_VAE = "minimax_h3_video_vae_int8_convrot.safetensors"
AUDIO_VAE = "minimax_h3_audio_vae_fp32.safetensors"
TelaLoRAStack = io.Custom("MIE_TELA_LORA_STACK")

SAMPLER_MODEL_FIELDS = {
    "checkpoint": "diffusion_models", "text_encoder": "text_encoders",
    "video_vae": "vae", "audio_vae": "vae",
}
TELA_MODEL_FIELDS = {
    "MieTelaIdeogramImage": {"checkpoint": "diffusion_models", "text_encoder": "text_encoders", "vae": "vae"},
    "MieTelaViggleRemake": SAMPLER_MODEL_FIELDS,
    "MieTelaFL2VASampler": SAMPLER_MODEL_FIELDS,
    "MieTelaRef2VASampler": SAMPLER_MODEL_FIELDS,
    "MieTelaH3Models": {**SAMPLER_MODEL_FIELDS, "plato_key": "plato_keys"},
    "MieTelaH3Sampler": SAMPLER_MODEL_FIELDS,
    "MieTelaPikaLatent": SAMPLER_MODEL_FIELDS,
    "MieTelaRefineLatent": {"checkpoint": "diffusion_models", "lora": "loras"},
    "MieTelaRender": {**SAMPLER_MODEL_FIELDS, "lora": "loras"},
    "MieTelaAddLoRA": {"lora": "loras"},
    "MieTelaRefModOptions": {"refmod": "refmods"},
    "MieTelaCreateRefMod": {"video_vae": "vae", "audio_vae": "vae"},
    "MieTelaRefVSRSettings": {"upscale_model": "latent_upscale_models"},
    "MieTelaImage": {"checkpoint": "diffusion_models", "text_encoder": "text_encoders",
                     "image_vae": "vae", "video_vae": "vae"},
}


TELA_MODEL_FIELDS.update({
    "MieTelaIdeogramOptions": TELA_MODEL_FIELDS["MieTelaIdeogramImage"],
    "MieTelaViggleOptions": SAMPLER_MODEL_FIELDS,
    "MieTelaH3ImageOptions": {**TELA_MODEL_FIELDS["MieTelaImage"], "plato_key": "plato_keys"},
})


def register_plato_keys():
    # Also discover sibling folders in shared model libraries configured via extra_model_paths.yaml.
    roots = [Path(folder_paths.models_dir)]
    roots.extend(Path(p).parent for p in folder_paths.get_folder_paths("text_encoders")
                 if Path(p).name.lower() == "text_encoders")
    for root in dict.fromkeys(roots):
        folder_paths.add_model_folder_path("plato_keys", str(root / "plato_keys"))


def plato_key_input():
    return io.Combo.Input(
        "plato_key", display_name="Plato Key", optional=True, socketless=True,
        options=["none", *folder_paths.get_filename_list("plato_keys")], default="none",
        tooltip="Leave at none for H3 32B. For a smaller Qwen3-VL, choose its matching projection "
                "from models/plato_keys. Replay needs an unquantized, single-file Qwen3-VL donor.",
    )


def normalize_prompt_model_paths(data):
    prompt = data.get("prompt")
    if not isinstance(prompt, dict):
        return data
    nodes = [node for node in prompt.values() if isinstance(node, dict)]
    if not any(node.get("class_type") in TELA_MODEL_FIELDS for node in nodes):
        return data

    names = {}
    for node in nodes:
        node_type = node.get("class_type")
        fields = ({"model_name": "latent_upscale_models"} if node_type == "LatentUpscaleModelLoader"
                  else TELA_MODEL_FIELDS.get(node_type, {}))
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for name, category in fields.items():
            value = inputs.get(name)
            if not isinstance(value, str) or not ("/" in value or chr(92) in value):
                continue
            if category not in names:
                names[category] = folder_paths.get_filename_list(category)
            options = names[category]
            if value not in options:
                canonical = value.replace(chr(92), "/")
                matches = [option for option in options if option.replace(chr(92), "/") == canonical]
                if len(matches) == 1:
                    inputs[name] = matches[0]
    return data


def find_weight(category: str, filename: str) -> Path:
    for candidate in folder_paths.get_filename_list(category):
        if Path(candidate).name.casefold() == filename.casefold():
            return Path(folder_paths.get_full_path_or_raise(category, candidate)).resolve()
    raise FileNotFoundError(f"Add {filename} to ComfyUI's {category} model paths.")


def resolve_weight(category: str, selection: str, default_filename: str) -> Path:
    if selection in ("auto", None):
        return find_weight(category, default_filename)
    return Path(folder_paths.get_full_path_or_raise(category, selection)).resolve()


def checkpoint_names() -> list[str]:
    return folder_paths.get_filename_list("diffusion_models") or [MISSING_CHECKPOINT]


def save_reference(tensor, path: Path) -> Path | None:
    if tensor is None:
        return None
    if len(tensor) != 1:
        raise ValueError("Tela reference inputs accept one image each.")
    frame = tensor[0].detach().cpu()
    if frame.ndim == 3 and frame.shape[-1] == 1:
        frame = frame.repeat(1, 1, 3)
    elif frame.ndim == 3 and frame.shape[-1] >= 3:
        frame = frame[..., :3]
    pixels = (frame.clamp(0, 1) * 255).byte().numpy()
    Image.fromarray(pixels).save(path)
    return path


def reference_audio_samples(audio):
    waveform = audio["waveform"]
    if waveform.shape[0] != 1 or waveform.shape[1] not in (1, 2) or waveform.shape[2] == 0:
        raise ValueError("Tela takes one non-empty mono or stereo reference audio clip.")
    return waveform[0].detach().cpu().transpose(0, 1).float().clamp(-1, 1).contiguous()


def save_audio_reference(audio, path: Path) -> Path:
    samples = reference_audio_samples(audio)
    pcm = (samples * 32767).round().numpy().astype("<i2").tobytes()
    with wave.open(str(path), "wb") as output:
        output.setnchannels(samples.shape[1])
        output.setsampwidth(2)
        output.setframerate(audio["sample_rate"])
        output.writeframes(pcm)
    return path


def ref2va_inputs(*, accept_image_batches=False):
    guide_options = {"optional": True, "display_name": "Reference Video (Ref2VA)"}
    if accept_image_batches:
        guide = io.MultiType.Input("reference_video", types=[io.Video, io.Image], **guide_options,
                                   tooltip="Connect a VIDEO or an IMAGE frame batch at 24 fps.")
    else:
        guide = io.Video.Input("reference_video", **guide_options, tooltip="One guide video.")
    return [
        io.Autogrow.Input("reference_images", optional=True, display_name="Reference Pictures (Ref2VA)",
            template=io.Autogrow.TemplatePrefix(
                input=io.Image.Input("reference_picture"), prefix="ref_image_", min=0,
                max=MAX_REFERENCE_IMAGES,
            ), tooltip="Pictures are numbered in socket order. Nine pictures total."),
        guide,
        io.Audio.Input("reference_audio", optional=True, display_name="Reference Audio (Ref2VA)",
                       tooltip="One audio clip, with a picture or guide video."),
    ]


def _reference_sort_key(item):
    name = item[0]
    suffix = name.rsplit("_", 1)[-1]
    return (0, int(suffix)) if suffix.isdigit() else (1, name)


def ordered_reference_pictures(reference_images):
    return [image for _, image in sorted((reference_images or {}).items(), key=_reference_sort_key) if image is not None]


def lora_names() -> list[str]:
    return ["none", *folder_paths.get_filename_list("loras")]


def lora_strength_input(name, *, default=1.0, step=0.05):
    return io.Float.Input(name, default=default, min=-10.0, max=10.0, step=step)


LORA_MODES = ("branch", "fold", "ref", "auto")


def extra_lora_entries(extra_loras):
    """Additional rows share one optional field so old ports and API prompts stay valid."""
    if extra_loras in (None, "", "[]"):
        return
    try:
        rows = json.loads(extra_loras)
    except (TypeError, ValueError) as exc:
        raise ValueError("Tela Add LoRA: extra_loras must be a JSON list.") from exc
    if not isinstance(rows, list):
        raise ValueError("Tela Add LoRA: extra_loras must be a JSON list.")
    files = {name.replace("\\", "/"): name for name in folder_paths.get_filename_list("loras")}
    for index, row in enumerate(rows, 2):
        if not isinstance(row, dict) or not isinstance(row.get("lora"), str):
            raise ValueError(f"LoRA {index}: select a LoRA file.")
        name = row["lora"]
        strength = row.get("strength", 1.0)
        mode = row.get("apply_mode", "auto")
        if type(strength) not in (int, float) or not -10 <= strength <= 10:
            raise ValueError(f"LoRA {index}: strength must be between -10 and 10.")
        if mode not in LORA_MODES:
            raise ValueError(f"LoRA {index}: unknown application mode.")
        if name == "none" or not strength:
            continue
        filename = files.get(name.replace("\\", "/"))
        if not filename:
            raise ValueError(f"LoRA {index}: {name} is missing. Select a file from models/loras.")
        path = Path(folder_paths.get_full_path_or_raise("loras", filename)).resolve()
        yield LoRA(path, strength, mode)


class TelaAddLoRA(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaAddLoRA",
            display_name="Tela Add LoRA 🐑",
            category="Mie/Tela",
            description="Select a LoRA to add another row. Choose none to remove a row or set strength to 0 to mute it.",
            inputs=[
                io.Combo.Input("lora", options=lora_names()),
                lora_strength_input("strength"),
                io.Combo.Input("apply_mode", options=list(LORA_MODES), default="auto",
                               tooltip="Auto uses fold for recognized INT8/BF16 H3 models and branch for "
                                       "4-bit or unknown models. Choose ref explicitly for reference-only LoRAs."),
                TelaLoRAStack.Input("stack", optional=True),
                io.String.Input("extra_loras", default="[]", optional=True, socketless=True, dynamic_prompts=False),
            ],
            outputs=[TelaLoRAStack.Output("stack")],
        )

    @classmethod
    def execute(cls, lora, strength, apply_mode, stack=None, extra_loras="[]"):
        entries = tuple(stack or ())
        if lora != "none" and strength:
            path = Path(folder_paths.get_full_path_or_raise("loras", lora)).resolve()
            entries += (LoRA(path, strength, apply_mode),)
        return io.NodeOutput(entries + tuple(extra_lora_entries(extra_loras)))


class TelaRuntimeNode(io.ComfyNode):
    @classmethod
    def fingerprint_inputs(cls, **_inputs):
        return runtime_cache_key()


class TelaRender(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        checkpoints = checkpoint_names()
        return io.Schema(
            node_id="MieTelaRender",
            display_name="Tela Render 🐑",
            category="Mie/Tela",
            is_deprecated=True,
            description="Generate a MiniMax H3 video with the external Sfumato Tela runtime. Connect to Save Video.",
            not_idempotent=True,
            inputs=[
                io.Combo.Input("checkpoint", options=checkpoints),
                io.Combo.Input("mode", options=["FL2VA", "Ref2VA"]),
                io.String.Input("prompt", multiline=True),
                io.Int.Input("width", default=512, min=32, max=4096, step=32),
                io.Int.Input("height", default=320, min=32, max=4096, step=32),
                io.Int.Input("frames", default=124, min=5, max=14400, step=1,
                             tooltip="Use 17 × n + 5 frames, e.g. 73 or 124."),
                io.Int.Input("steps", default=8, min=1, max=100),
                io.Int.Input("seed", default=42, min=0, max=0xFFFFFFFFFFFFFFFF,
                             control_after_generate=True),
                io.Combo.Input("lora", options=lora_names()),
                lora_strength_input("lora_strength"),
                io.Combo.Input("sampler", options=["euler", "lcm"]),
                io.Combo.Input("shift", options=["6/3", "12/3"]),
                io.Combo.Input("audio", options=["generate", "none", "forced"],
                               tooltip="Generate new audio, mute, or keep the reference soundtrack."),
                io.Combo.Input("vram_budget", options=["auto", "6gb", "8gb", "12gb", "16gb"]),
                io.Image.Input("reference_image", optional=True, display_name="First Frame / Picture 1",
                               tooltip="FL2VA opening frame. In Ref2VA it comes before Reference Pictures."),
                io.Image.Input("last_frame", optional=True, display_name="Last Frame (FL2VA)",
                               tooltip="FL2VA closing frame."),
                TelaLoRAStack.Input("lora_stack", optional=True,
                                    tooltip="Appended after the LoRA selected in this node."),
                *ref2va_inputs(),
            ],
            outputs=[io.Video.Output("video")],
        )

    @classmethod
    def execute(
        cls, checkpoint, mode, prompt, width, height, frames, steps, seed, lora,
        lora_strength, sampler, shift, audio, vram_budget,
        reference_image=None, last_frame=None, lora_stack=None,
        reference_images=None, reference_video=None, reference_audio=None,
    ) -> io.NodeOutput:
        if checkpoint == MISSING_CHECKPOINT:
            raise ValueError(MISSING_CHECKPOINT)
        if not prompt.strip():
            raise ValueError("Enter a video prompt.")
        extra_images = ordered_reference_pictures(reference_images)
        validate_reference_inputs(
            mode, primary_picture=reference_image is not None, extra_picture_count=len(extra_images),
            guide=reference_video is not None, audio=reference_audio is not None,
        )
        executable = find_executable()
        weights = Weights(
            checkpoint=Path(folder_paths.get_full_path_or_raise("diffusion_models", checkpoint)).resolve(),
            text_encoder=find_weight("text_encoders", ENCODER),
            video_vae=find_weight("vae", VIDEO_VAE),
            audio_vae=find_weight("vae", AUDIO_VAE),
            lora=None if lora == "none" else Path(folder_paths.get_full_path_or_raise("loras", lora)).resolve(),
        )
        task = allocate_comfy_task_directory("mie-tela-")
        output = task / "tela.mp4"
        with temporary_inputs("inputs-", parent=task) as work:
            prompt_file = work / "prompt.txt"
            prompt_file.write_text(prompt, encoding="utf-8")
            pictures = [save_reference(image, work / f"extra-{index}.png")
                        for index, image in enumerate(extra_images, start=1)]
            guide = None
            if reference_video is not None:
                guide = work / "guide.mp4"
                reference_video.save_to(str(guide), format=Types.VideoContainer.MP4, codec=Types.VideoCodec.AUTO)
            sound = save_audio_reference(reference_audio, work / "audio.wav") if reference_audio is not None else None
            first = save_reference(reference_image, work / "reference.png")
            last = save_reference(last_frame, work / "last.png")
            command = render_command(
                executable=executable, weights=weights, prompt_file=prompt_file.relative_to(task), output=Path(output.name),
                mode=mode, width=width, height=height, frames=frames, steps=steps, seed=seed,
                sampler=sampler, shift=shift, lora_strength=lora_strength, audio=audio, vram_budget=vram_budget,
                reference_image=first.relative_to(task) if first else None,
                last_frame=last.relative_to(task) if last else None,
                reference_images=[picture.relative_to(task) for picture in pictures],
                reference_video=guide.relative_to(task) if guide else None,
                reference_audio=sound.relative_to(task) if sound else None,
                extra_loras=tuple(lora_stack or ()),
            )
            def attempt(plan):
                # The V1 node has no Keep ComfyUI Models switch, so this stays a full unload.
                prepare_vram_for_subprocess(model_management, vram_budget=plan.vram_budget)
                try:
                    run_render(apply_memory_plan(command, plan), output,
                               model_management.throw_exception_if_processing_interrupted, cwd=task)
                except BaseException:
                    output.unlink(missing_ok=True)
                    raise

            run_with_memory_retry(attempt, memory_plan_from_command(command), model_management=model_management,
                                  log_path=output.with_suffix(".log"), description="an MP4")
        return io.NodeOutput(InputImpl.VideoFromFile(output))
