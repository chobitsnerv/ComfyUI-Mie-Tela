"""Socket-based Tela samplers and composable settings for H3 workflows."""

import folder_paths
import torch
import torch.nn.functional as F
from comfy_api.latest import io

from .latent_worker import NATIVE_TAEH3, PREVIEW_DEFAULTS, SAME_SIZE_REFINE, TAEH3_NAME
from .nodes import TelaLoRAStack, TelaRuntimeNode, plato_key_input, ref2va_inputs
from .refine_request import AUDIO_SHIFT, H3_FPS, matches_audio_grid, split_latents, video_geometry
from .residency import normalize_residency
from .sampler_node import (
    ATTENTION_MODES, BASE_VRAM_BUDGETS, ResidencyPolicyInput, additional_reference_audio_input,
    parse_gpu_limit,
    model_weight_inputs, persona_pack_input, ref2va_frame_inputs, residency_input, sample_h3, sampler_output_ports,
)
from .window_prompts import MAIN_PROMPT_MODES, split_window_prompts

TelaModel = io.Custom("MIE_TELA_MODEL")
TelaOptions = io.Custom("MIE_TELA_OPTIONS")
FL2VAReferences = io.Custom("MIE_TELA_FL2VA_REFERENCES")
Ref2VAReferences = io.Custom("MIE_TELA_REF2VA_REFERENCES")
Ref2VAFramePins = io.Custom("MIE_TELA_REF2VA_FRAME_PINS")

CATEGORY = "Mie/Tela"
SETTINGS = f"{CATEGORY}/Settings"
DEFAULT_SAMPLING = dict(start_from="empty latent", sampler="euler", steps=6, denoise=1.0, seed=66)


class TelaH3Models(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaH3Models", display_name="Tela H3 Models 🐑", category=CATEGORY,
            description="Choose the FL2VA or Ref2VA main model that matches the connected sampler, "
                        "a Qwen3-VL text encoder, and the separate H3 video and audio VAEs.",
            inputs=[*model_weight_inputs(show_model_types=True), TelaLoRAStack.Input("lora_stack", optional=True),
                    plato_key_input()],
            outputs=[TelaModel.Output("model")],
        )

    @classmethod
    def execute(cls, checkpoint, text_encoder, video_vae, audio_vae, lora_stack=None, plato_key="none"):
        model = dict(checkpoint=checkpoint, text_encoder=text_encoder, video_vae=video_vae,
                     audio_vae=audio_vae, lora_stack=lora_stack)
        if plato_key not in (None, "none"):
            model["plato_key"] = plato_key
        return io.NodeOutput(model)


def settings_schema(node_id, title, inputs, *, extra_inputs=()):
    return io.Schema(
        node_id=node_id, display_name=f"{title} 🐑", category=SETTINGS,
        inputs=[*inputs, TelaOptions.Input("options", optional=True,
                                          tooltip="Chain settings from another Tela settings node."), *extra_inputs],
        outputs=[TelaOptions.Output("options")],
    )


VRAM_PRESETS = [*BASE_VRAM_BUDGETS, "24gb", "32gb"]


def memory_input(name, presets, amount):
    return io.DynamicCombo.Input(name, display_name=name.split("_")[0].upper() + " Budget", optional=name == "ram_budget", options=[
        *(io.DynamicCombo.Option(preset, []) for preset in presets),
        io.DynamicCombo.Option("Custom", [
            io.Int.Input("amount", display_name="Amount", default=amount, min=1, max=1048576),
            io.Combo.Input("unit", display_name="Unit", options=["GB", "MB"]),
        ]),
    ], tooltip="Auto follows Tela. Custom supports up to 1024 GB.")


def output_mode_values(mode):
    """Normalize the Output Mode control (a DynamicCombo dict, a plain mode, or absent on old workflows)."""
    if isinstance(mode, dict):
        crf = mode.get("video_crf", 17)
        if type(crf) is not int or not 0 <= crf <= 51:
            raise ValueError("Video Quality (CRF) must be an integer from 0 to 51.")
        mode, values = mode.get("output_mode", "images"), {"video_crf": crf}
    else:
        values = {}
    if mode is None:
        mode = "images"
    if mode not in ("images", "video_file"):
        raise ValueError("Output Mode must be images or video_file.")
    return {"output_mode": mode, **values}


def runtime_values(settings):
    values = dict(settings)
    for name, presets in (("vram_budget", VRAM_PRESETS), ("ram_budget", ["auto"])):
        value = settings.get(name)
        if not isinstance(value, dict):
            continue
        mode = value.get(name)
        if mode == "Custom":
            amount, unit = value.get("amount"), value.get("unit")
            if type(amount) is not int or unit not in ("GB", "MB") or not 0 < amount <= (1024 if unit == "GB" else 1048576):
                raise ValueError(f"{name} must be a positive integer up to 1024 GB or 1048576 MB.")
            mode = f"{amount}{unit.lower()}"
        elif mode not in presets:
            raise ValueError(f"Invalid {name} preset.")
        values[name] = mode
    limit = settings.get("gpu_limit")
    if isinstance(limit, dict):
        if limit.get("gpu_limit") == "default":
            values["gpu_limit"] = ""
        elif limit.get("gpu_limit") == "Custom" and type(limit.get("percent")) is int:
            values["gpu_limit"] = str(parse_gpu_limit(limit["percent"]))
        else:
            raise ValueError("Choose default or a GPU limit of 10–100%.")
    if "keep_comfy_models" in values and type(values["keep_comfy_models"]) is not bool:
        raise ValueError("Keep ComfyUI Models must be true or false.")
    if "retry_on_oom" in values and type(values["retry_on_oom"]) is not bool:
        raise ValueError("Retry After Out Of Memory must be true or false.")
    return values


# Keep the published widget order and STRING sockets for saved GUI and API graphs.
class TelaRuntimeSettings(ResidencyPolicyInput, io.ComfyNode):
    @classmethod
    def define_schema(cls):
        schema = settings_schema("MieTelaRuntimeSettings", "Tela Runtime Settings", [
            io.Combo.Input("vram_budget", display_name="VRAM Budget", options=BASE_VRAM_BUDGETS + ["24gb", "32gb"],
                           default="auto"),
            io.String.Input("custom_vram_budget", display_name="Custom VRAM Budget", default="",
                            tooltip="Optional override such as 7230mb or 24gb."),
            io.Combo.Input("attention_mode", display_name="Attention", options=list(ATTENTION_MODES), default="default"),
            io.Boolean.Input("vae_tileshare", display_name="INT8 TileShare", default=False,
                             tooltip="Use the Tela v0.4.8 TileShare decoder during first-pass generation."),
            residency_input(),
            io.Combo.Input("preload_codecs", display_name="Preload Codecs", options=["default", "on", "off"],
                           default="default", optional=True, socketless=True, advanced=True,
                           tooltip="Ask Tela to keep its text encoder and VAEs in system RAM when possible. "
                                   "Default respects the runtime environment. Latent replay always skips "
                                   "preloading because its conditions are already encoded."),
            io.String.Input("ram_budget", display_name="RAM Budget", default="auto",
                            optional=True, socketless=True, advanced=True,
                            tooltip="System memory budget for Tela, e.g. 48gb or 49152mb. "
                                    "Auto respects runtime defaults. Custom values require Tela v0.5.16 or newer."),
            io.String.Input("gpu_limit", display_name="GPU Limit (%)", default="", optional=True,
                            socketless=True, advanced=True,
                            tooltip="10–100, e.g. 60 or 60%. Leave blank for the runtime default."),
            io.Combo.Input("refiner_residency", display_name="Text Refiner Residency", options=["auto", "host"],
                           default="auto", optional=True, socketless=True, advanced=True,
                           tooltip="Host places the H3 text refiner and conditioning projection in system RAM."),
        ])
        schema.is_deprecated = True
        return schema

    @classmethod
    def execute(cls, options=None, **settings):
        merged = {**(options or {}), **settings}
        if "residency_policy" in merged:
            merged["residency_policy"] = normalize_residency(merged["residency_policy"])
        return io.NodeOutput(merged)


class TelaRuntimeSettingsV2(ResidencyPolicyInput, io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaRuntimeSettingsV2", "Tela Runtime Settings", [
            memory_input("vram_budget", VRAM_PRESETS, 12),
            io.Combo.Input("attention_mode", display_name="Attention", options=list(ATTENTION_MODES), default="default"),
            io.Boolean.Input("vae_tileshare", display_name="INT8 TileShare", default=False,
                             tooltip="Use the Tela v0.4.8 TileShare decoder during first-pass generation."),
            residency_input(),
            io.Combo.Input("preload_codecs", display_name="Preload Codecs", options=["default", "on", "off"],
                           default="default", optional=True, socketless=True, advanced=True,
                           tooltip="Ask Tela to keep its text encoder and VAEs in system RAM when possible. "
                                   "Default respects the runtime environment. Latent replay always skips "
                                   "preloading because its conditions are already encoded."),
            memory_input("ram_budget", ["auto"], 48),
            io.DynamicCombo.Input("gpu_limit", display_name="GPU Limit", optional=True, options=[
                io.DynamicCombo.Option("default", []),
                io.DynamicCombo.Option("Custom", [
                    io.Int.Input("percent", display_name="Limit (%)", min=10, max=100, default=100,
                                 display_mode=io.NumberDisplay.slider),
                ]),
            ]),
            io.Combo.Input("refiner_residency", display_name="Text Refiner Residency", options=["auto", "host"],
                           default="auto", optional=True, socketless=True, advanced=True,
                           tooltip="Host places the H3 text refiner and conditioning projection in system RAM."),
            io.Combo.Input("strict_fastpath", display_name="Strict Fastpath", options=["default", "on", "off"],
                           default="default", optional=True, socketless=True, advanced=True,
                           tooltip="Diagnostics (Tela v0.5.25+). On makes Tela fail a render on performance "
                                   "warnings. Default inherits TELA_STRICT_FASTPATH. Off explicitly disables it."),
            io.Boolean.Input("keep_comfy_models", display_name="Keep ComfyUI Models", default=False,
                             optional=True, socketless=True, advanced=True,
                             tooltip="Requires an explicit VRAM Budget. Before Tela starts, free only that budget "
                                     "plus 2 GiB of headroom instead of every ComfyUI model, so models that still "
                                     "fit stay loaded for the next steps. ComfyUI's own models yield first; an idle "
                                     "resident H3 worker is parked only if that leaves ComfyUI short, and it keeps "
                                     "its host memory while parked. Off, or an auto budget, unloads every ComfyUI "
                                     "model as before."),
            io.Boolean.Input("retry_on_oom", display_name="Retry After Out Of Memory", default=True,
                             optional=True, socketless=True, advanced=True,
                             tooltip="When Tela reports that VRAM or host RAM ran out, run the job once more with "
                                     "every ComfyUI model unloaded and live previews off. After a VRAM failure the "
                                     "VRAM Budget drops by 512 MiB (auto becomes the free VRAM minus 512 MiB), which "
                                     "can make Tela window the clip; after a host RAM failure Preload Codecs turns "
                                     "off instead. Off fails at once."),
        ])

    @classmethod
    def execute(cls, options=None, **settings):
        merged = dict(options or {})
        if "vram_budget" in settings:
            merged.pop("custom_vram_budget", None)
        merged.update(runtime_values(settings))
        if "residency_policy" in merged:
            merged["residency_policy"] = normalize_residency(merged["residency_policy"])
        return io.NodeOutput(merged)


NATIVE_UPSCALE_MODES = ["M+N", "denoise", "upscale_only", SAME_SIZE_REFINE, "off"]
NO_UPSCALER = "Add an H3 3D-Conv model to models/latent_upscale_models"
# Tela's canonical flow-matching solvers (models/common/sampler.h). "same" omits :sampler=; Tela then reuses the
# first-pass sampler for denoise/same_size/M+N and Euler for RefVSR.
SAME_SAMPLER = "same"
REFINE_SAMPLERS = [SAME_SAMPLER, "euler", "lcm", "res_multistep", "dpmpp_2m", "res_2s", "er_sde", "euler_ancestral",
                   "dpmpp_2m_sde", "dpmpp_3m_sde", "piflow"]


def refine_sampler_input(name="refine_sampler", tooltip=None):
    return io.Combo.Input(name, optional=True, options=REFINE_SAMPLERS, default=SAME_SAMPLER,
                          tooltip=tooltip or "Solver for the refine pass only (Tela v0.5.26+). "
                                             "The first pass keeps the main sampler.")


def refine_sampler_value(selection):
    if selection in (None, "", SAME_SAMPLER):
        return None
    if selection not in REFINE_SAMPLERS:
        raise ValueError(f"Unknown refine sampler {selection!r}. Choose one of {', '.join(REFINE_SAMPLERS[1:])}.")
    return selection


class TelaNativeUpscaleSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaNativeUpscaleSettings", "Tela Native Upscale Settings", [
            io.Combo.Input("upscale_model", options=folder_paths.get_filename_list("latent_upscale_models") or [NO_UPSCALER]),
            io.Combo.Input("mode", options=NATIVE_UPSCALE_MODES, default="M+N",
                           tooltip="V2 empty latent only. M+N splits one schedule. Denoise finishes it before refinement. "
                                   "Upscale only skips refinement. Same size refines in place without an upscaler "
                                   "(Tela v0.5.26+). Both stages share LoRAs."),
            io.Float.Input("scale", default=2., min=1., max=4., step=.05,
                           tooltip="Tela rounds the scaled width and height to multiples of 32."),
            io.Float.Input("refine_denoise", default=.2, min=.01, max=1., step=.01,
                           tooltip="Used in denoise and same_size modes. Leave the main sampler at denoise 1."),
        ], extra_inputs=[
            io.Int.Input("low_res_steps", optional=True, default=4, min=1, max=99,
                         tooltip="M. Steps before upscaling. M+N replaces sampler steps. Pika requires M+N = 6."),
            io.Int.Input("high_res_steps", optional=True, default=2, min=1, max=99,
                         tooltip="N. Steps after upscaling. For SIGMAS, M+N must equal the number of intervals."),
            io.Float.Input("split_sigma", optional=True, advanced=True, default=0., min=0., max=.999999, step=.01,
                           tooltip="0 = follow the schedule. A manual split changes the switch point and rebuilds "
                                   "the remaining schedule. Keep 0 to preserve Pika or custom sigmas."),
            io.Int.Input("refine_steps", optional=True, default=0, min=0, max=99,
                         tooltip="Denoise and same_size modes (Tela v0.5.26+). 0 reuses the schedule below "
                                 "refine_denoise. A positive value resamples that many shifted refine steps."),
            refine_sampler_input(),
        ])

    @classmethod
    def execute(cls, upscale_model, mode, scale, refine_denoise, options=None,
                low_res_steps=4, high_res_steps=2, split_sigma=0., refine_steps=0, refine_sampler=SAME_SAMPLER):
        settings = dict(options or {})
        if mode == "off":
            settings.pop("native_upscale", None)
        else:
            if mode not in NATIVE_UPSCALE_MODES:
                raise ValueError("Choose M+N and enter low_res_steps and high_res_steps for split sampling.")
            refines = mode in ("denoise", SAME_SIZE_REFINE)
            if not 1 <= scale <= 4 or (refines and not 0 < refine_denoise <= 1):
                raise ValueError("Invalid native upscale scale or denoise.")
            spec = dict(mode=mode, scale=scale, denoise=refine_denoise)
            if mode == "M+N":
                if (any(type(n) is not int or n < 1 for n in (low_res_steps, high_res_steps))
                        or low_res_steps + high_res_steps > 100):
                    raise ValueError("M+N requires positive integer step counts with a total of at most 100.")
                spec["mode"] = f"{low_res_steps}+{high_res_steps}"
                if not 0 <= split_sigma < 1:
                    raise ValueError("Use split_sigma 0 for automatic or a value between 0 and 1.")
                if split_sigma:
                    spec["split_sigma"] = split_sigma
            # The frontend hides refine_steps outside denoise/same_size and refine_sampler in upscale_only,
            # yet saved values still arrive. Like split_sigma, read each control only in the modes that use it.
            if refines:
                if type(refine_steps) is not int or not 0 <= refine_steps <= 99:
                    raise ValueError("refine_steps must be an integer from 0 (follow the schedule) to 99.")
                if refine_steps:
                    spec["refine_steps"] = refine_steps
            if mode != "upscale_only" and (sampler := refine_sampler_value(refine_sampler)):
                spec["refine_sampler"] = sampler
            if mode != SAME_SIZE_REFINE:
                if not upscale_model or upscale_model == NO_UPSCALER:
                    raise ValueError(NO_UPSCALER)
                spec["path"] = str(folder_paths.get_full_path_or_raise("latent_upscale_models", upscale_model))
            settings["native_upscale"] = spec
        return io.NodeOutput(settings)

    @classmethod
    def validate_inputs(cls, upscale_model=None, mode=None):
        # ComfyUI rejects a combo value missing from the local list even when the mode hides the widget, so a
        # same_size or off workflow opened without that upscaler file would fail on an invisible control.
        # Naming these inputs here replaces ComfyUI's own checks for them; linked values are None until run time.
        if mode is None:
            return True
        if mode not in NATIVE_UPSCALE_MODES:
            return f"mode: {mode!r} is not one of {', '.join(NATIVE_UPSCALE_MODES)}."
        if mode in ("off", SAME_SIZE_REFINE) or upscale_model is None:
            return True
        if not upscale_model or upscale_model == NO_UPSCALER:
            return NO_UPSCALER
        try:
            folder_paths.get_full_path_or_raise("latent_upscale_models", upscale_model)
        except FileNotFoundError:
            return (f"upscale_model: {upscale_model!r} is not in latent_upscale_models; "
                    f"pick an installed file or choose {SAME_SIZE_REFINE}/off.")
        return True


class TelaWindowSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaWindowSettings", "Tela Window Settings", [
            io.Boolean.Input("force_single_pass", display_name="Force Single Pass", default=False),
            io.Combo.Input("window_blend", display_name="Window Blend", options=["auto", "pin", "average", "warmup"],
                           default="auto"),
            io.Int.Input("window_frames", display_name="Window Frames", default=0, min=0, max=100000,
                         tooltip="0 lets Tela choose. Positive values set the requested context window length."),
            io.Int.Input("window_overlap", display_name="Window Overlap", default=0, min=0, max=100000,
                         tooltip="0 lets Tela choose. The engine aligns the effective overlap to the H3 time grid."),
            io.Int.Input("warmup_steps", display_name="Warm-up Steps", default=0, min=0, max=100, advanced=True,
                         tooltip="0 uses the engine default. Applies in warmup mode."),
            io.Int.Input("carry_frames", display_name="Carry Frames", default=0, min=0, max=100000, advanced=True,
                         tooltip="0 uses the engine default. Applies to pin or to warmup with explicit Warm-up Steps."),
            io.Combo.Input("window_rope", display_name="Window RoPE", options=["local", "global"],
                           default="local", advanced=True),
        ])

    @classmethod
    def execute(cls, force_single_pass=False, window_blend="auto", window_frames=0, window_overlap=0,
                warmup_steps=0, carry_frames=0, window_rope="local", options=None):
        if not force_single_pass:
            if window_frames and window_overlap >= window_frames:
                raise ValueError("Window Overlap must be smaller than Window Frames.")
            if window_blend == "pin" and carry_frames:
                window_blend = f"pin:{carry_frames}"
            elif window_blend == "warmup":
                if carry_frames and not warmup_steps:
                    raise ValueError("Set Warm-up Steps to use explicit Carry Frames with warmup.")
                if warmup_steps:
                    window_blend = f"warmup:{warmup_steps}"
                    if carry_frames:
                        window_blend += f":{carry_frames}"
        windows = dict(window_frames=window_frames, window_overlap=window_overlap,
                       window_blend=window_blend, window_rope=window_rope)
        return io.NodeOutput({**(options or {}), "force_single_pass": force_single_pass, "window_settings": windows})


class TelaWindowPrompts(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaWindowPrompts", "Tela Window Prompts", [
            io.String.Input("prompts", display_name="Window Prompts", multiline=True, default="",
                            tooltip="One paragraph per context window, separated by blank lines. Tela encodes paragraph "
                                    "k for window k and repeats the last one for any remaining windows."),
            io.Combo.Input("main_prompt", display_name="Main Prompt", options=list(MAIN_PROMPT_MODES), default="prefix",
                           tooltip="prefix puts the sampler's prompt before each paragraph; ignore sends the paragraphs alone."),
        ])

    @classmethod
    def execute(cls, prompts="", main_prompt="prefix", options=None):
        beats = split_window_prompts(prompts)
        if main_prompt not in MAIN_PROMPT_MODES:
            raise ValueError("Main Prompt must be prefix or ignore.")
        return io.NodeOutput({**(options or {}), "window_prompts": {"beats": beats, "main_prompt": main_prompt}})


class TelaSpectralSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaSpectralSettings", "Tela Spectral Settings", [
            io.Combo.Input("mode", options=["on", "fixed", "off", "speed", "speed fixed"], default="on",
                           tooltip="Speed also scales dense references on coarse steps (Tela v0.5.24+)."),
            io.Float.Input("delta", default=0.01, min=0.000001, max=0.999999, step=0.001,
                           tooltip="Noise-floor threshold for automatic mode."),
            io.Float.Input("min_scale", default=0.0, min=0.0, max=1.0, step=0.01,
                           tooltip="Minimum latent scale in automatic mode. Zero uses Tela's default."),
            io.String.Input("fixed_schedule", default="",
                            tooltip="Enter scale@step or latent HxW@step stages, e.g. 0.65@0,1.0@2."),
        ])

    @classmethod
    def execute(cls, mode="on", delta=0.01, min_scale=0.0, fixed_schedule="", options=None):
        if mode in ("on", "speed"):
            value = mode if (delta, min_scale) == (0.01, 0.0) else f"{mode}:{delta}:{min_scale}"
        elif mode in ("fixed", "speed fixed"):
            schedule = fixed_schedule.strip()
            if schedule.startswith(("on:", "speed:", "fixed:")):
                schedule = schedule.split(":", 1)[1]
            value = ("fixed:" if mode == "fixed" else "speed:") + schedule
        elif mode == "off":
            value = "off"
        else:
            raise ValueError("Unknown Spectral Settings mode.")
        return io.NodeOutput({**(options or {}), "spectral": value})


class TelaStepCacheSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaStepCacheSettings", "Tela Step Cache Settings", [
            io.Combo.Input("step_cache", options=["liteca", "off", "reuse", "tea", "taylor", "reuse+tea", "reuse+taylor"],
                           tooltip="LiteCa requires Tela v0.5.24+ and targets deterministic H3 samplers "
                                   "such as Euler with 10+ steps. "
                                   "Tela decides whether to skip steps. Disconnect to inherit the runtime default."),
        ])

    @classmethod
    def execute(cls, step_cache="liteca", options=None):
        return io.NodeOutput({**(options or {}), "step_cache": step_cache})


class TelaGuidanceSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaGuidanceSettings", "Tela Guidance Settings", [
            io.Float.Input("cfg", display_name="CFG", default=1.0, min=0.0, max=20.0, step=0.1),
            io.String.Input("negative_prompt", display_name="Negative Prompt", default="", multiline=True),
            io.String.Input("guidance", display_name="Guidance", default="linear",
                            tooltip="Tela guidance stages, e.g. zero-star,tcfg,norm=1.0"),
            io.String.Input("slg", display_name="Skip-Layer Guidance", default="off",
                            tooltip="Tela SLG expression, e.g. 7,8,9:scale=2.5:range=0.1..0.5"),
        ])

    @classmethod
    def execute(cls, cfg=1.0, negative_prompt="", guidance="linear", slg="off", options=None):
        return io.NodeOutput({**(options or {}), "cfg": cfg, "negative_prompt": negative_prompt,
                              "guidance": guidance, "slg": slg})


class TelaPreviewSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaPreviewSettings", "Tela Preview Settings", [
            io.Boolean.Input("live_preview", display_name="Live Preview", default=False,
                             tooltip="Preview H3 Image V2 or empty-latent video sampling. Stills ignore Frames and Playback FPS."),
            io.Float.Input("preview_interval", display_name="Refresh Interval (s)",
                           default=PREVIEW_DEFAULTS["interval"], min=0.25, max=10.0, step=0.25),
            io.Int.Input("preview_size", display_name="Long Edge", default=PREVIEW_DEFAULTS["size"], min=64, max=1024, step=8),
            io.Int.Input("preview_frames", display_name="Frames", default=PREVIEW_DEFAULTS["frames"], min=1, max=16),
            io.Int.Input("preview_fps", display_name="Playback FPS", default=PREVIEW_DEFAULTS["fps"], min=1, max=30),
            io.Combo.Input("preview_decoder", display_name="Decoder", options=[PREVIEW_DEFAULTS["decoder"], TAEH3_NAME, NATIVE_TAEH3],
                           default=PREVIEW_DEFAULTS["decoder"]),
        ])

    @classmethod
    def execute(cls, live_preview=False, options=None, **settings):
        return io.NodeOutput({**(options or {}), "live_preview": live_preview, **settings})


class TelaFL2VAReferences(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaFL2VAReferences", display_name="Tela FL2VA References 🐑", category=CATEGORY,
            inputs=[
                io.Image.Input("first_frame", optional=True, display_name="First Frame"),
                io.Image.Input("last_frame", optional=True, display_name="Last Frame"),
                io.Audio.Input("source_audio", optional=True, display_name="Keep Audio"),
            ],
            outputs=[FL2VAReferences.Output("references")],
        )

    @classmethod
    def execute(cls, first_frame=None, last_frame=None, source_audio=None):
        return io.NodeOutput(dict(reference_image=first_frame, last_frame=last_frame, source_audio=source_audio))


class TelaPrepareContinuation(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaPrepareContinuation", display_name="Tela Prepare Continuation 🐑", category=CATEGORY,
            description="Lock the previous shot's video latent tail for input latent sampling. For refinement, use the previous refined shot and keep the upscaled target video.",
            inputs=[
                io.Latent.Input("previous", tooltip="The immediately preceding shot's sampled Video or AV Latent."),
                io.Int.Input("history_frames", default=22, min=5, max=4096, step=17,
                             tooltip="History in pixel frames on the H3 grid: 5, 22, 39, ..."),
                io.Int.Input("new_frames", default=119, min=17, max=4096, step=17,
                             tooltip="New pixel frames after the history, in multiples of 17."),
                io.Latent.Input("target_av", optional=True, tooltip="Optional AV latent of the complete target shot "
                                "(history + new frames). Its audio is preserved by replay. Omit for a silent continuation."),
                io.Boolean.Input("keep_target_video", default=False, optional=True,
                                 tooltip="For refinement: keep the target shot's video after the locked history. Requires Target AV."),
            ],
            outputs=[io.Latent.Output("samples"), io.Int.Output("overlap_frames")],
        )

    @classmethod
    def execute(cls, previous, history_frames, new_frames, target_av=None, keep_target_video=False):
        video, _ = split_latents(previous)
        _, _, available = video_geometry(video)
        if history_frames < 5 or (history_frames - 5) % 17 or history_frames > available:
            raise ValueError("History must fit the previous shot and use the H3 grid (5, 22, 39, ... frames).")
        if new_frames <= 0 or new_frames % 17:
            raise ValueError("New frames must be a positive multiple of 17.")
        history_steps = 2 + 5 * ((history_frames - 5) // 17)
        steps = history_steps + 5 * (new_frames // 17)
        target = video.new_zeros((1, 24, steps, *video.shape[-2:]))
        target[:, :, :history_steps] = video[:, :, -history_steps:]
        mask = torch.ones((1, 1, steps, 1, 1), device=video.device, dtype=torch.float32)
        mask[:, :, :history_steps] = 0
        if keep_target_video and target_av is None:
            raise ValueError("Connect the upscaled Target AV latent to keep its video for refinement.")
        if target_av is not None:
            from comfy.nested_tensor import NestedTensor

            target_video, audio = split_latents(target_av)
            if target_video.shape != target.shape or not matches_audio_grid(audio, history_frames + new_frames):
                raise ValueError("Target AV must match this shot's canvas and total frame count, and contain its audio latent.")
            if keep_target_video:
                target[:, :, history_steps:] = target_video[:, :, history_steps:]
            target = NestedTensor((target, audio))
        return io.NodeOutput({"samples": target, "noise_mask": mask}, history_frames)


class TelaRef2VAFramePins(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaRef2VAFramePins", display_name="Tela Ref2VA Frame Pins 🐑", category=CATEGORY, is_deprecated=True,
            inputs=[
                io.Image.Input("images", display_name="Images"),
                io.String.Input("frame_indices", display_name="Frame Indices", default="0",
                                tooltip="Comma-separated output frame indices starting at 0, in image batch order."),
                Ref2VAFramePins.Input("frame_pins", optional=True, display_name="Frame Pins",
                                      tooltip="Append these images to the pins from another Frame Pins node."),
            ],
            outputs=[Ref2VAFramePins.Output("frame_pins", display_name="Frame Pins")],
        )

    @classmethod
    def execute(cls, images, frame_indices, frame_pins=None):
        indices = [value.strip() for value in frame_indices.split(",")]
        if not all(value.isascii() and value.isdecimal() for value in indices):
            raise ValueError("Frame Indices must be comma-separated non-negative integers.")
        if len(indices) != len(images):
            raise ValueError(f"Enter one frame index per image ({len(indices)} indices for {len(images)} images).")
        pins = tuple((int(value), images[i:i + 1]) for i, value in enumerate(indices))
        return io.NodeOutput((*tuple(frame_pins or ()), *pins))


class TelaRef2VAFramePinsV2(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaRef2VAFramePinsV2", display_name="Tela Ref2VA Frame Pins 🐑", category=CATEGORY,
            inputs=[
                io.Image.Input("images", display_name="Images"),
                io.DynamicCombo.Input("frame_indices", display_name="Frame Indices", options=[
                    io.DynamicCombo.Option("Consecutive", [
                        io.Int.Input("start", display_name="Start Frame", default=0, min=0, max=2147483647),
                    ]),
                    io.DynamicCombo.Option("Custom", [
                        io.String.Input("indices", default="0", display_name="Frame List",
                                        tooltip="One frame per image in batch order, e.g. 0,12,24."),
                    ]),
                ]),
                Ref2VAFramePins.Input("frame_pins", optional=True, display_name="Frame Pins",
                                      tooltip="Append these images to the pins from another Frame Pins node."),
            ],
            outputs=[Ref2VAFramePins.Output("frame_pins", display_name="Frame Pins")],
        )

    @classmethod
    def execute(cls, images, frame_indices, frame_pins=None):
        if isinstance(frame_indices, dict):
            if frame_indices["frame_indices"] == "Consecutive":
                start = frame_indices.get("start")
                if type(start) is not int or start < 0:
                    raise ValueError("Start Frame must be a non-negative integer.")
                pins = tuple((start + i, images[i:i + 1]) for i in range(len(images)))
                return io.NodeOutput((*tuple(frame_pins or ()), *pins))
            if frame_indices["frame_indices"] != "Custom":
                raise ValueError("Choose Consecutive or Custom frame indices.")
            frame_indices = frame_indices["indices"]
        return TelaRef2VAFramePins.execute(images, frame_indices, frame_pins)


class TelaRef2VATailPins(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaRef2VATailPins", display_name="Tela Ref2VA Tail Pins 🐑", category=CATEGORY,
            description="Pin the last N frames of one H3 segment to frames 0 through N-1 of the next.",
            inputs=[io.Image.Input("images"), io.Int.Input("overlap_frames", default=3, min=0, max=2147483647,
                    tooltip="Number of frames shared by the two segments. Use 0 for a plain cut.")],
            outputs=[Ref2VAFramePins.Output("frame_pins", display_name="Frame Pins"),
                     io.Int.Output("overlap_frames", display_name="Overlap Frames")],
        )

    @classmethod
    def execute(cls, images, overlap_frames):
        if not 0 <= overlap_frames <= len(images):
            raise ValueError(f"Overlap Frames must be between 0 and the first segment length ({len(images)}).")
        # A cached pin list should only retain its selected frames, even for long source clips.
        tail = images[len(images) - overlap_frames:].clone()
        return io.NodeOutput(tuple((i, tail[i:i + 1]) for i in range(overlap_frames)), overlap_frames)


class TelaJoinH3Segments(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaJoinH3Segments", display_name="Tela Join H3 Segments 🐑", category=CATEGORY,
            description="Keep segment A and append segment B after its overlap, including matching 24 fps audio.",
            inputs=[io.Image.Input("images_a"), io.Audio.Input("audio_a"), io.Image.Input("images_b"),
                    io.Audio.Input("audio_b"), io.Int.Input("overlap_frames", force_input=True)],
            outputs=[io.Image.Output("images"), io.Audio.Output("audio")],
        )

    @classmethod
    def execute(cls, images_a, audio_a, images_b, audio_b, overlap_frames):
        if not (0 <= overlap_frames <= len(images_a) and overlap_frames < len(images_b)):
            raise ValueError("Overlap Frames must fit segment A and leave at least one frame of segment B.")
        if images_a.shape[1:] != images_b.shape[1:]:
            raise ValueError("Both H3 segments must have the same frame dimensions.")
        rate, rate_b = audio_a["sample_rate"], audio_b["sample_rate"]
        a, b = audio_a["waveform"], audio_b["waveform"]
        if min(rate, rate_b) <= 0 or a.shape[0] != b.shape[0]:
            raise ValueError("Both H3 audio segments need positive sample rates and matching batches.")
        if rate != rate_b:
            from comfy_extras.nodes_audio import match_audio_sample_rates

            a, b, rate = match_audio_sample_rates(a, rate, b, rate_b)
        if a.shape[1] != b.shape[1]:
            if min(a.shape[1], b.shape[1]) != 1:
                raise ValueError("To combine different H3 channel layouts, one segment must be mono.")
            channels = max(a.shape[1], b.shape[1])
            a, b = a.expand(-1, channels, -1), b.expand(-1, channels, -1)
        frames = torch.cat((images_a, images_b[overlap_frames:]))
        # Set audio boundaries from the 24 fps video clock, including when H3's 40 Hz grid ends early.
        split = round(len(images_a) * rate / H3_FPS)
        skip = round(overlap_frames * rate / H3_FPS)
        remaining = round(len(frames) * rate / H3_FPS) - split
        a, b = a[..., :split], b[..., skip:skip + remaining]
        waveform = torch.cat((F.pad(a, (0, split - a.shape[-1])),
                              F.pad(b, (0, remaining - b.shape[-1]))), dim=-1)
        return io.NodeOutput(frames, {"waveform": waveform, "sample_rate": rate})


class TelaRef2VAReferences(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaRef2VAReferences", display_name="Tela Ref2VA References 🐑", category=CATEGORY,
            is_deprecated=True,
            inputs=[*ref2va_inputs(accept_image_batches=True), additional_reference_audio_input(),
                    io.Audio.Input("source_audio", optional=True, display_name="Keep Audio"),
                    *ref2va_frame_inputs(suffix=""), persona_pack_input(),
                    Ref2VAFramePins.Input("frame_pins", optional=True, display_name="Frame Pins",
                                          tooltip="Extra frame conditions for Ref2VA generation from empty latent.")],
            outputs=[Ref2VAReferences.Output("references")],
        )

    @classmethod
    def execute(cls, lock_first_frame=None, lock_last_frame=None, **references):
        if lock_first_frame is not None or lock_last_frame is not None:
            references["frame_locks"] = (lock_first_frame, lock_last_frame)
        return io.NodeOutput(references)


class TelaRef2VAReferencesV2(TelaRef2VAReferences):
    @classmethod
    def define_schema(cls):
        schema = super().define_schema()
        schema.node_id = "MieTelaRef2VAReferencesV2"
        schema.display_name = "Tela Ref2VA References V2 🐑"
        schema.is_deprecated = False
        schema.inputs.insert(0, io.Combo.Input(
            "video_audio", display_name="Video Audio", options=["Ignore", "Include"], default="Ignore",
            socketless=True, tooltip="Ignore uses only video frames. Include puts the guide soundtrack, if present, "
                                     "before standalone voices as <Audio 1>. Keep Audio fixes the output track separately.",
        ))
        return schema

    @classmethod
    def execute(cls, video_audio="Ignore", **references):
        if video_audio not in ("Ignore", "Include"):
            raise ValueError("Video Audio must be Ignore or Include.")
        return super().execute(include_guide_audio=video_audio == "Include", **references)


class TelaSamplerV2(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        from comfy import samplers

        return io.Schema(
            node_id=f"MieTela{cls.mode}SamplerV2", display_name=f"Tela {cls.mode} Sampler V2 🐑", category=CATEGORY,
            inputs=[
                TelaModel.Input("model"),
                io.String.Input("prompt", force_input=True),
                io.Latent.Input("samples", display_name="H3 Latent"),
                cls.reference_type.Input("references", optional=True),
                TelaOptions.Input("options", optional=True, tooltip="Connect runtime, native upscale, window or preview settings."),
                io.Combo.Input("start_from", display_name="Start From", options=["empty latent", "input latent"]),
                io.Int.Input("seed", default=66, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True),
                io.Int.Input("steps", default=6, min=1, max=100,
                             tooltip="Native M+N uses low_res_steps + high_res_steps instead. Pika requires six in total."),
                io.Combo.Input("sampler", options=["euler", "lcm", "pika_6", "piflow"]),
                io.Combo.Input("scheduler", options=["default", *samplers.SCHEDULER_NAMES]),
                io.Float.Input("denoise", default=1.0, min=0.0, max=1.0, step=0.01),
                io.Float.Input("video_shift", display_name="Video Shift", default=12.0, min=1.0, max=24.0, step=0.1,
                               optional=True, advanced=True),
                io.Float.Input("audio_shift", display_name="Audio Shift", default=AUDIO_SHIFT, min=0.1, max=24.0, step=0.1,
                               optional=True, advanced=True),
                io.Sigmas.Input("sigmas", display_name="Sigmas", optional=True, tooltip="Overrides scheduler and step count."),
                io.Sampler.Input("sampler_override", display_name="Sampler Override", optional=True,
                                 tooltip="Connect KSamplerSelect set to Euler, LCM or res_multistep."),
                io.DynamicCombo.Input("output_mode", display_name="Output Mode", optional=True, options=[
                    io.DynamicCombo.Option("images", []),
                    io.DynamicCombo.Option("video_file", [
                        io.Int.Input("video_crf", display_name="Video Quality (CRF)", default=17, min=0, max=51,
                                     tooltip="Constant rate factor for libx264, constant quality for h264_nvenc. Lower is better."),
                    ]),
                ], tooltip="images (default) returns IMAGE frames. video_file encodes the clip with its audio inside the Tela "
                           "worker and returns it on the Video File output, with Start From set to empty latent; chain "
                           "Tela Video Encoding Options to pick the codec."),
            ],
            outputs=sampler_output_ports(include_images=True, include_video=True),
        )

    @classmethod
    def execute(cls, model, prompt, samples, references=None, options=None, **sampling):
        if options and "media" in options:
            raise ValueError("Connect Runtime Settings before the image, upscaler or Viggle options branch to this H3 sampler.")
        sampling.update(output_mode_values(sampling.pop("output_mode", None)))
        settings = {**(options or {}), **DEFAULT_SAMPLING, **sampling}
        return sample_h3(model_type=cls.mode, prompt=prompt, samples=samples,
                         strict_runtime_options=True,
                         **model, **(references or {}), **settings)


class TelaFL2VASamplerV2(TelaSamplerV2):
    mode = "FL2VA"
    reference_type = FL2VAReferences


class TelaRef2VASamplerV2(TelaSamplerV2):
    mode = "Ref2VA"
    reference_type = Ref2VAReferences
