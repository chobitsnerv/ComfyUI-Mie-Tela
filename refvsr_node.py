"""TaoMate-RefVSR can refine generated latents or a video canvas."""
from comfy_api.latest import io

from .backend import (allocate_comfy_task_directory, executable_features, find_executable, require_stage2_warmup,
                      temporary_inputs)
from .cli_media import (keep_comfy_models, pictures_input, run_cli, runtime_args, upright_video_source, video_output,
                        weight_input, weight_path, write_pictures, write_prompt)
from .latent_worker import latent_upscaler_argument, uses_refine_modifiers
from .lora_modes import lora_arguments
from .nodes import TelaRuntimeNode
from .sampler_node import effective_vram_budget
from .sampler_v2 import (SAME_SAMPLER, TelaModel, TelaOptions, refine_sampler_input, refine_sampler_value,
                         set_stage2_warmup, settings_schema, stage2_warmup_inputs)


class TelaRefVSRSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaRefVSRSettings", "Tela RefVSR Settings", description=(
            "Choose the TaoMate RefVSR upsampler, scale and refinement. "
            "Connect options to Tela RefVSR Video for an existing video, or to Tela Ref2VA Sampler V2 for the clip it generates."
        ), inputs=[
            weight_input("upscale_model", "latent_upscale_models", "TaoMate RefVSR Upsampler"),
            io.Float.Input("scale", default=2.0, min=1.0, max=4.0, step=0.05),
            io.Float.Input("denoise", default=0.5, min=0.01, max=1.0, step=0.01),
            io.Int.Input("steps", default=2, min=1, max=2,
                         tooltip="Refinement steps only. Add the matching TaoMate adapter to Tela H3 Models."),
        ], extra_inputs=[refine_sampler_input(tooltip="Solver for the RefVSR refinement steps (Tela v0.5.26+). "
                                                      "same keeps Tela's RefVSR default, Euler."), *stage2_warmup_inputs()])

    @classmethod
    def execute(cls, upscale_model, scale=2., denoise=0.5, steps=2, options=None, refine_sampler=SAME_SAMPLER,
                stage2_spark_warmup_mode="default", stage2_spark_warmup=0.):
        if type(steps) is not int or steps not in (1, 2) or not 0 < denoise <= 1 or not 1 <= scale <= 4:
            raise ValueError("RefVSR requires 1 or 2 steps, denoise in (0, 1] and scale from 1 to 4.")
        spec = dict(mode="refvsr", path=str(weight_path("latent_upscale_models", upscale_model)),
                    scale=scale, denoise=denoise, steps=steps)
        set_stage2_warmup(spec, stage2_spark_warmup_mode, stage2_spark_warmup)
        if sampler := refine_sampler_value(refine_sampler):
            spec["refine_sampler"] = sampler
        return io.NodeOutput({**(options or {}), "native_upscale": spec})


class TelaVideoEncodingOptions(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaVideoEncodingOptions", "Tela Video Encoding Options", description=(
            "Choose the encoder for video files that Tela writes itself. "
            "Connect options to Tela Video Upscaler V2, Tela Viggle Remake V2 or Tela RefVSR Video."
        ), inputs=[
            io.DynamicCombo.Input("codec", options=[
                io.DynamicCombo.Option("auto", []),
                io.DynamicCombo.Option("h264_nvenc", [io.Combo.Input("preset", default="p4",
                    options=[f"p{i}" for i in range(1, 8)])]),
                io.DynamicCombo.Option("libx264", [io.Combo.Input("preset", default="medium", options=[
                    "ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo"])]),
            ], tooltip="For Tela CLI video files only. ComfyUI Save Video has its own encoder."),
        ])

    @classmethod
    def execute(cls, codec, options=None):
        return io.NodeOutput({**(options or {}), "video_codec": codec["codec"],
                              "video_preset": codec.get("preset") if codec["codec"] != "auto" else None})


class TelaRefVSRVideo(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaRefVSRVideo", display_name="Tela RefVSR Video 🐑", category="Mie/Tela",
            description="Upscale an existing video with Ref2VA, the TaoMate adapter and RefVSR Settings.",
            inputs=[TelaModel.Input("model"), TelaOptions.Input("options"), io.Video.Input("video"),
                    io.String.Input("prompt", multiline=True),
                    io.Int.Input("seed", default=42, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True),
                    pictures_input()],
            outputs=[io.Video.Output("video")],
        )

    @classmethod
    def execute(cls, model, options, video, prompt, seed, reference_images=None):
        settings = dict(options)
        spec = settings.pop("native_upscale", None)
        if not spec or spec["mode"] != "refvsr":
            raise ValueError("Connect Tela RefVSR Settings to Tela RefVSR Video.")
        checkpoint = weight_path("diffusion_models", model["checkpoint"])
        vae = weight_path("vae", model["video_vae"])
        budget = effective_vram_budget(settings.get("vram_budget", "auto"), settings.get("custom_vram_budget", ""))
        if spec.get("stage2_spark_warmup") is not None:
            require_stage2_warmup(spec, executable_features(find_executable()))
        if uses_refine_modifiers(spec) and "latent_refine_modifiers" not in executable_features(find_executable()):
            raise ValueError("RefVSR refine_sampler requires Tela v0.5.26 or newer. "
                             "Use Update Tela → Import archive, or select a compatible local runtime.")
        task = allocate_comfy_task_directory("mie-tela-refvsr-")
        with temporary_inputs("inputs-", parent=task) as work:
            args = ["--checkpoint", str(checkpoint),
                    "--text-encoder", str(weight_path("text_encoders", model["text_encoder"])),
                    "--video-vae", str(vae), "--video-vae-decode", str(vae),
                    "--audio-vae", str(weight_path("vae", model["audio_vae"])),
                    "--canvas", str(upright_video_source(video, work)), "--prompt", write_prompt(work, prompt),
                    "--seed", str(seed), "--vram-budget", budget, "--latent-upscaler", latent_upscaler_argument(spec)]
            # "none" first: with the checkpoint of its default preset, Tela would add the LoRA and Spark of that preset.
            for item in ("none", *lora_arguments(checkpoint, model.get("lora_stack") or ())):
                args.extend(["--lora", item])
            if model.get("plato_key"):
                args.extend(["--plato-key", str(weight_path("plato_keys", model["plato_key"]))])
            for pic in write_pictures(reference_images, work):
                args.extend(["--ref", str(pic)])
            args.extend(runtime_args(settings, h3=True, work=work))
            output = run_cli(task, args, "refvsr.mp4", vram_budget=budget, keep_comfy_models=keep_comfy_models(settings))
        return video_output(output)
