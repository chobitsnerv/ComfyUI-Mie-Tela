"""Run a separate Tela refinement pass from an upscaled H3 latent."""

from pathlib import Path
from functools import lru_cache
import json
import logging
import subprocess
import sys
from time import sleep

import folder_paths
from comfy import model_management
from comfy_api.latest import io
from safetensors.torch import load_file, save_file

from .backend import (
    LoRA, MemoryPlan, allocate_comfy_task_directory, find_executable, find_h3_library, manual_runtime_identity,
    prepare_vram_for_subprocess, run_output_process, run_with_memory_retry, spectral_wire_options, tela_subprocess_env,
)
from .install import runtime_features
from .latent_worker import UPGRADE_TELA_HINT
from .lora_modes import lora_arguments
from .nodes import MISSING_CHECKPOINT, TelaRuntimeNode, checkpoint_names, lora_names, lora_strength_input
from .refine_request import AUDIO_SHIFT, VIDEO_SHIFT, build_request, simple_refine_sigmas, split_latents, temporal_noise_mask
from .residency import AUTOMATIC, try_resident_task


logger = logging.getLogger(__name__)


class TelaRefineLatent(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaRefineLatent",
            display_name="Tela Refine Latent 🐑",
            category="Mie/Tela",
            is_deprecated=True,
            description="Run Tela Euler refinement from an upscaled H3 latent with MiniMax H3 positive conditioning. An attached audio latent is held fixed.",
            inputs=[
                io.Latent.Input("samples", display_name="Starting Latent"),
                io.Conditioning.Input("positive"),
                io.Combo.Input("checkpoint", options=checkpoint_names()),
                io.Combo.Input("lora", options=lora_names()),
                lora_strength_input("lora_strength", default=0.75, step=0.01),
                io.Int.Input("steps", default=3, min=1, max=100),
                io.Float.Input("denoise", default=0.2, min=0.0, max=1.0, step=0.01),
                io.Int.Input("seed", default=66, min=0, max=0xFFFFFFFFFFFFFFFF, control_after_generate=True),
                io.Combo.Input("vram_budget", options=["auto", "6gb", "8gb", "12gb", "16gb"]),
            ],
            outputs=[io.Latent.Output("video_latent")],
        )

    @classmethod
    def execute(cls, samples, positive, checkpoint, lora, lora_strength, steps, denoise, seed, vram_budget):
        video, audio = split_latents(samples)
        mask = temporal_noise_mask(samples, video)
        if denoise == 0:
            return io.NodeOutput({"samples": video})
        if checkpoint == MISSING_CHECKPOINT:
            raise ValueError("Select a MiniMax H3 checkpoint for Tela refinement.")
        loras = ()
        if lora != "none" and lora_strength:
            lora_path = Path(folder_paths.get_full_path_or_raise("loras", lora)).resolve()
            loras = (LoRA(lora_path, lora_strength),)
        sigmas = simple_refine_sigmas(steps, denoise)
        return io.NodeOutput(refine_latent(video, audio, positive, checkpoint, loras, "euler", sigmas, seed, vram_budget,
                                          video_mask=mask))


@lru_cache(maxsize=8)
def _has_audio_replay(executable, library, mtime_ns, size):
    worker = Path(__file__).with_name("latent_worker.py")
    result = subprocess.run(
        [sys.executable, str(worker), "--audio-replay", str(library)],
        env=tela_subprocess_env(executable, library=library), capture_output=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError("Tela audio replay probe failed: " + result.stderr.decode(errors="replace")[-350:])
    return result.stdout.strip() == b"1"


def audio_continuation_path():
    executable = find_executable()
    info = executable.stat()
    # v0.5.19 can lock PCM in a normal render, but a captured request returns video only.
    features = runtime_features(*manual_runtime_identity(executable, info.st_mtime_ns, info.st_size))
    if "window_audio" in features:
        return "window"
    if "replay_audio" not in features:
        raise ValueError("This Tela runtime does not support audio history. Select video_only or update Tela.")
    library = find_h3_library(executable)
    stat = library.stat()
    if _has_audio_replay(executable, library, stat.st_mtime_ns, stat.st_size):
        return "replay"
    raise ValueError("Audio continuation needs Tela v0.5.19 or a supported replay audio runtime. "
                     "Select video_only or update Tela.")


def refine_latent(video, audio, positive, checkpoint, loras, sampler, sigmas, seed, vram_budget,
                  video_shift=VIDEO_SHIFT, *, spark=None, audio_shift=AUDIO_SHIFT, residency_policy=AUTOMATIC,
                  video_mask=None, audio_history_steps=0, drift_steps=0, host_options=None, keep_comfy_models=False,
                  retry_on_oom=True):
    if drift_steps and (sampler != "euler" or video_mask is None or audio_history_steps):
        raise ValueError("Dynamic history requires masked Euler replay with fixed audio.")
    request = build_request(video, audio, positive, sigmas, seed, sampler, video_shift, audio_shift=audio_shift,
                            video_mask=video_mask, audio_history_steps=audio_history_steps)

    def run(data):
        return _replay_request(data, video, audio, checkpoint, loras, sampler, vram_budget,
                               spark, residency_policy, audio_history_steps, host_options=host_options,
                               keep_comfy_models=keep_comfy_models, retry_on_oom=retry_on_oom)

    return _dynamic_euler(request, drift_steps, run) if drift_steps else run(request)


def _dynamic_euler(request, history, run):
    """Advance just the video state. Keep fixed AV conditioning and the original noise field."""
    sigmas = request["sigmas"]
    clean = request["clean_video"]
    if not 0 < history < clean.shape[1] or len(sigmas) < 3:
        raise ValueError("Dynamic history needs a prefix, new frames and at least two Euler steps.")
    # The final carried slice stays clean. Use the same mask for native input,
    # per-row timestep conditioning, velocity and output blending.
    taper = min(4, history)
    weights = clean.new_ones((1, history, 1, 1))
    for j in range(taper):
        weights[:, -1-j] = j / taper
    current = request["video"]
    for j in range(len(sigmas) - 1):
        model_management.throw_exception_if_processing_interrupted()
        mask = request["mask_video"].clone()
        mask[:, :history] = weights * (sigmas[j + 1] / sigmas[j])
        step = dict(request, video=current, mask_video=mask, sigmas=sigmas[j:j+2].clone())
        result = run(step)
        current = result["samples"][0].contiguous()
    # Never publish a perturbed copy of the history, even after a nonzero intermediate mask.
    current = current.clone()
    current[:, :history] = clean[:, :history]
    return {"samples": current.unsqueeze(0)}


def _replay_request(request, video, audio, checkpoint, loras, sampler, vram_budget,
                    spark, residency_policy, audio_history_steps, *, host_options=None, keep_comfy_models=False,
                    retry_on_oom=True):
    executable = find_executable()
    try:
        library = find_h3_library(executable)
    except FileNotFoundError:
        library = None
    native_replay = False
    if library is not None or sampler == "res_multistep":
        stat = executable.stat()
        version, abi = manual_runtime_identity(executable, stat.st_mtime_ns, stat.st_size)
        if sampler == "res_multistep" and abi < 5:
            raise ValueError(f"res_multistep requires Tela v0.5.8 (H3 ABI 5). {UPGRADE_TELA_HINT}")
        native_replay = library is not None and "native_replay" in runtime_features(version, abi)
    if audio_history_steps:
        if audio_continuation_path() != "replay":
            raise ValueError("This Tela runtime cannot return a replay audio latent.")
        native_replay = True
    checkpoint_path = Path(folder_paths.get_full_path_or_raise("diffusion_models", checkpoint)).resolve()
    work = allocate_comfy_task_directory("mie-tela-refine-")
    request_path = work / "request.safetensors"
    output = work / "refined.safetensors"
    config = work / "replay.json"
    # Keep repeated LoRA keys in order. Both backends must reset the previous stack first.
    options = [
        ("checkpoint", str(checkpoint_path)), ("audio", "generate" if audio_history_steps else "none"),
        ("preview", "off"), ("vram-budget", vram_budget), ("lora", "none"),
    ]
    # Replay consumes packed conditions and returns latents. Opening Tela codecs
    # here can require a tokenizer even before the request is read. Explicit off
    # also overrides TELA_PRELOAD_CODECS on both CLI and native workers.
    replay_options = {**spectral_wire_options(host_options, executable), "preload-codecs": "off"}
    options.extend(replay_options.items())
    if spark is not None:
        options.append(("spark", spark))
    options.extend(("lora", spec) for spec in lora_arguments(checkpoint_path, loras))

    try:
        save_file(request, request_path)
        if native_replay and audio_history_steps:
            # The getter needs audio enabled. Decode the returned latent in ComfyUI.
            options.append(("decode", "off"))
        description = "a refined H3 latent"
        worker = Path(__file__).with_name("latent_worker.py")

        def attempt(plan):
            planned = [(key, plan.vram_budget if key == "vram-budget" else value) for key, value in options]
            if native_replay:
                config.write_text(json.dumps({
                    "library": str(library), "request": request_path.name,
                    "return_audio_steps": audio.shape[-1] if audio_history_steps else 0,
                    "latent_shape": list(video.shape[1:]), "options": [f"{key}={value}" for key, value in planned],
                }), encoding="utf-8")
                command = [sys.executable, str(worker), str(config), str(output)]
            else:
                command = [str(executable), "render", "--request", request_path.name, "-o", output.name]
                for key, value in planned:
                    command.extend((f"--{key}", value))
            handoff = dict(vram_budget=plan.vram_budget, keep_comfy_models=plan.keep_comfy_models)
            if not native_replay or not try_resident_task(executable, library, config, output, model_management,
                                                           description, residency_policy=residency_policy, **handoff):
                prepare_vram_for_subprocess(model_management, **handoff)
                run_output_process(command, output, model_management.throw_exception_if_processing_interrupted,
                                   description, env=tela_subprocess_env(executable), cwd=work)

        # Replay already runs without previews or codec preloading: a host-RAM retry can only drop
        # Keep ComfyUI Models, a VRAM retry tightens the budget.
        run_with_memory_retry(attempt, MemoryPlan(vram_budget=vram_budget or "auto", preload_codecs="off",
                                                  keep_comfy_models=keep_comfy_models),
                              enabled=retry_on_oom, model_management=model_management,
                              log_path=output.with_suffix(".log"), description=description)
        tensors = load_file(output)
        refined = tensors.pop("video").unsqueeze(0)
        if refined.shape != video.shape:
            shape = tuple(refined.shape)
            del refined
            raise RuntimeError(f"Tela returned latent shape {shape}, expected {tuple(video.shape)}.")
        if sys.platform == "win32":
            # Release any file-backed storage before Windows tries to remove the result file.
            refined = refined.clone()
        result = {"samples": refined}
        if audio_history_steps:
            generated = tensors.pop("audio").unsqueeze(0)
            if generated.shape != audio.shape:
                raise RuntimeError("Tela returned an unexpected audio latent shape.")
            result["generated_audio"] = generated.clone()
            del generated
        return result
    finally:
        # Keep refined.log and retry briefly if another Windows handle still holds a tensor file.
        for path in (request_path, output, config):
            for delay in (0.05, 0.1, 0.2, None):
                try:
                    path.unlink(missing_ok=True)
                    break
                except OSError as error:
                    if delay is None or getattr(error, "winerror", None) not in (5, 32, 33):
                        logger.warning("Could not remove Tela refinement file %s: %s", path, error)
                        break
                    sleep(delay)
