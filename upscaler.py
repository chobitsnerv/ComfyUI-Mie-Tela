"""Standalone pixel upscaling. No H3 schedules, latent geometry or FPS defaults."""

import math
from pathlib import Path

import folder_paths
import torch
from comfy_api.latest import io

from .backend import allocate_comfy_task_directory, temporary_inputs
from .cli_media import SELECT, keep_comfy_models, retry_on_oom, run_cli, runtime_args, video_output, video_source
from .image_node import load_still
from .nodes import TelaRuntimeNode, save_reference

AUTO = "Tela default"
FAMILY_FIELDS = {
    "RelayVSR": ("detail", "interval"),
    "SeedVR2": ("color_fix", "batch", "overlap", "tile", "tile_overlap", "noise"),
}


def _seed_directories():
    registered = getattr(folder_paths, "folder_names_and_paths", {})
    aliases = [key for key in registered if key.lower() == "seedvr2"]
    for alias in aliases:
        yield from map(Path, folder_paths.get_folder_paths(alias))
    if not aliases:
        for folder in folder_paths.get_folder_paths("diffusion_models"):
            yield Path(folder).parent / "SEEDVR2"


def model_files(decoder=False):
    """Prefix choices with their folder. Resolve only names from this allowlist."""
    choices = {}
    for category in (("vae",) if decoder else ("upscale_models", "diffusion_models")):
        for name in folder_paths.get_filename_list(category):
            choices[f"{category}/{Path(name).as_posix()}"] = (category, name)
    roots = dict.fromkeys(d.resolve() for d in _seed_directories() if d.is_dir())
    for index, folder in enumerate(roots, 1):
        prefix = "SEEDVR2" if index == 1 else f"SEEDVR2[{index}]"
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.suffix.lower() in folder_paths.supported_pt_extensions:
                choices[f"{prefix}/{path.relative_to(folder).as_posix()}"] = (None, path)
    return choices


def resolve_upscaler(name, decoder=False):
    if decoder and name == AUTO:
        return None
    item = model_files(decoder).get(name.replace(chr(92), "/"))
    if item is None:
        raise ValueError(f"Select an available {'decoder' if decoder else 'upscaler'} file: {name}")
    category, value = item
    return value if category is None else Path(folder_paths.get_full_path_or_raise(category, value)).resolve()


def _value(value):
    text = str(value).strip()
    if ":" in text or "\x00" in text:
        raise ValueError("An upscaler field must contain a single value.")
    return text


def upscale_spec(model, decoder, family, scale="", quant="default", seed=""):
    # DynamicCombo keeps the selected family under its own name. Rebuild every time,
    # including for API clients which may still have both sets of modifiers.
    parts = [str(model)]
    if _value(scale):
        parts.append("x" + _value(scale))
    if decoder is not None:
        parts.append(f"vae={decoder}")
    if quant != "default":
        parts.append("quant=" + _value(quant))
    if _value(seed):
        parts.append("seed=" + _value(seed))
    for key in FAMILY_FIELDS[family["family"]]:
        value = family.get(key)
        if value is None or (key == "color_fix" and value == "default"):
            continue
        text = _value(value)
        if text:
            parts.append(key.replace("_", "-") + "=" + text)
    return ":".join(parts)


# A missing modifier is different from seed 0, zero noise, or automatic tiling.
NUMBERS = {
    "scale": (2.0, 0.01, 2147483647),
    "seed": (0, 0, 0xffffffffffffffff),
    "detail": (1.0, 0, 1),
    "interval": (15, 1, 2147483647),
    "batch": (5, 1, 2147483647),
    "overlap": (2, 0, 2147483647),
    "tile": (0, 0, 2147483647),
    "tile_overlap": (64, 0, 2147483647),
    "noise": (1.0, 0, 1e6),
}


def numeric_field(name, tip):
    default, low, high = NUMBERS[name]
    label = name.replace("_", " ").title()
    if isinstance(default, float):
        number = io.Float.Input("value", display_name=label, default=default, min=low, max=high, step=0.01,
                                display_mode=io.NumberDisplay.slider if name == "detail" else None)
    else:
        number = io.Int.Input("value", display_name=label, default=default, min=low, max=high,
                              step=4 if name == "batch" else 1, control_after_generate=False)
    choices = [io.DynamicCombo.Option("default", [])]
    if name == "batch":
        choices.append(io.DynamicCombo.Option("auto", []))
    choices.append(io.DynamicCombo.Option("Custom", [number]))
    return io.DynamicCombo.Input(name, display_name=label, options=choices,
                                 tooltip=tip + " Default leaves this setting to Tela.")


def modifier(name, value):
    if isinstance(value, dict):
        mode = value[name]
        if mode == "default":
            return ""
        if name == "batch" and mode == "auto":
            return "0"
        if mode != "Custom":
            raise ValueError(f"Invalid {name} mode.")
        value = value.get("value")
    if value == "":
        return ""
    default, low, high = NUMBERS[name]
    if isinstance(value, str):
        value = type(default)(value)
    if (type(value) not in (int, float) or (type(default) is int and type(value) is not int)
            or not low <= value <= high or not math.isfinite(value)):
        raise ValueError(f"Invalid upscaler {name}. Expected {type(default).__name__} in [{low}, {high}].")
    if name == "batch" and value % 4 != 1:
        raise ValueError("Use auto or a SeedVR2 batch of 4n+1 frames (1, 5, 9, 13, ...).")
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def upscale_values(settings):
    values = dict(settings)
    for key in ("scale", "seed"):
        values[key] = modifier(key, values.get(key, ""))
    family = settings["family"]
    name = family["family"]
    values["family"] = {"family": name}
    for key in FAMILY_FIELDS[name]:
        if key in family:
            values["family"][key] = family[key] if key == "color_fix" else modifier(key, family[key])
    return values


def settings_inputs(*, numeric=False):
    def field(name, tip):
        if numeric:
            return numeric_field(name, tip)
        return io.String.Input(name, default="", socketless=True,
                               tooltip=tip + " Leave blank for Tela defaults. 留空沿用 Tela 默认值。")

    return [
        io.Combo.Input("upscaler", options=[SELECT, *model_files()], default=SELECT),
        io.Combo.Input("decoder", options=[AUTO, *model_files(True)], default=AUTO,
                       display_name="VAE / Flash Decoder", tooltip="Tela default omits the decoder path."),
        field("scale", "Factor, e.g. 2 or 4. Match the RelayVSR model."),
        io.Combo.Input("quant", options=["default", "auto", "int8", "bf16"]),
        field("seed", "Upscaler seed, including 0."),
        io.DynamicCombo.Input("family", options=[
            io.DynamicCombo.Option("RelayVSR", [
                field("detail", "Flash residual detail from 0 to 1."),
                field("interval", "Video keyframe stride."),
            ]),
            io.DynamicCombo.Option("SeedVR2", [
                io.Combo.Input("color_fix", options=["default", "lab", "wavelet", "adain", "off"]),
                field("batch", "Temporal chunk size, 4n+1 frames or 0 for auto."),
                field("overlap", "Temporal overlap in latent frames."),
                field("tile", "Spatial tile in pixels, 0 for auto."),
                field("tile_overlap", "Spatial overlap in pixels."),
                field("noise", "Initial noise scale."),
            ]),
        ], tooltip="Select the options for your checkpoint. 仅传递当前模型家族的参数。"),
    ]


def _spec(upscaler, decoder, **settings):
    return upscale_spec(resolve_upscaler(upscaler), resolve_upscaler(decoder, True), **settings)


def _upscale(task, source, spec, output, extra=(), **handoff):
    return run_cli(task, ["-i", str(source), "--upscaler", spec, *extra], output, **handoff)


def _runtime(vram_budget, runtime_options):
    args = runtime_args(runtime_options)
    if vram_budget and vram_budget != "auto":
        args.extend(["--vram-budget", vram_budget])
    return args


def _handoff(vram_budget, runtime_options):
    return dict(vram_budget=vram_budget, keep_comfy_models=keep_comfy_models(runtime_options),
                retry_on_oom=retry_on_oom(runtime_options))


class TelaImageUpscaler(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaImageUpscaler", display_name="Tela Image Upscaler 🐑", category="Mie/Tela",
            is_deprecated=True,
            description="RelayVSR or SeedVR2. Each batch item is an independent still image.",
            inputs=[io.Image.Input("images"), *settings_inputs()], outputs=[io.Image.Output("images")],
        )

    @classmethod
    def execute(cls, images, vram_budget=None, runtime_options=None, **settings):
        if not len(images):
            raise ValueError("Connect at least one image.")
        spec = _spec(**settings)
        extra = _runtime(vram_budget, runtime_options)
        task = allocate_comfy_task_directory("mie-tela-photo-")
        results = []
        with temporary_inputs("inputs-", parent=task) as work:
            for idx, frame in enumerate(images):
                source = save_reference(frame.unsqueeze(0), work / "input.png")
                output = _upscale(task, source, spec, f"image-{idx}.png", extra, **_handoff(vram_budget, runtime_options))
                try:
                    results.append(load_still(output))
                finally:
                    output.unlink(missing_ok=True)
        return io.NodeOutput(torch.cat(results) if len(results) > 1 else results[0])


class TelaVideoUpscaler(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaVideoUpscaler", display_name="Tela Video Upscaler 🐑", category="Mie/Tela",
            is_deprecated=True,
            description="Upscale one VIDEO with temporal context. For IMAGE batches, connect Create Video first.",
            inputs=[io.Video.Input("video"), *settings_inputs()], outputs=[io.Video.Output("video")],
        )

    @classmethod
    def execute(cls, video, vram_budget=None, runtime_options=None, **settings):
        spec = _spec(**settings)
        extra = _runtime(vram_budget, runtime_options)
        task = allocate_comfy_task_directory("mie-tela-video-")
        with temporary_inputs("inputs-", parent=task) as work:
            output = _upscale(task, video_source(video, work), spec, "upscaled.mp4", extra,
                              **_handoff(vram_budget, runtime_options))
        return video_output(output)
