"""Local CLI media transport for non-latent nodes."""

from dataclasses import replace
from fractions import Fraction
from io import BytesIO
from pathlib import Path
import shutil

import folder_paths
from comfy import model_management
from comfy_api.latest import io

from .backend import (apply_memory_plan, check_cfg_negative_prompt, executable_features, find_executable,
                      memory_plan_from_command, prepare_vram_for_subprocess, run_with_memory_retry,
                      run_output_process, spectral_wire_options, tela_subprocess_env)
from .nodes import ordered_reference_pictures, save_reference
from .sampler_node import ATTENTION_MODES, host_memory_options, parse_gpu_limit

SELECT = "Choose a model"


def runtime_args(settings, *, h3=False, work=None, frames=None):
    """Translate the connected settings into CLI arguments. VRAM is resolved by the caller."""
    opts = runtime_values(settings, h3=h3, frames=frames)
    if "prompt-neg" in opts:
        path = work / "negative.txt"
        path.write_text(opts["prompt-neg"], encoding="utf-8")
        opts["prompt-neg"] = "@" + str(path.relative_to(work.parent))
    return [value for key, val in opts.items() for value in ("--" + key, str(val))]


def runtime_values(settings, *, h3=False, frames=None):
    if not settings:
        return {}
    if settings.get("native_upscale"):
        raise ValueError("Native latent upscale needs an H3 video sampler.")
    if settings.get("live_preview"):
        raise ValueError("Live previews require H3 Image V2 or an H3 video sampler.")
    if settings.get("segment_cache"):
        raise ValueError("Tela Segment Cache applies to Tela Segment Sampler. Disconnect it from this node's options.")
    if settings.get("window_prompts"):
        raise ValueError("Tela Window Prompts applies to the H3 video samplers. Disconnect it from this node's options.")
    opts = host_memory_options(settings.get("preload_codecs", "default"), settings.get("ram_budget", "auto"),
                               settings.get("strict_fastpath", "default"))
    if "spectral" in settings:
        opts["spectral"] = settings["spectral"]
    if "step_cache" in settings:
        opts["step-cache"] = settings["step_cache"]
    if settings.get("video_codec"):
        opts["video-codec"] = settings["video_codec"]
        if settings.get("video_preset"):
            opts["video-preset"] = settings["video_preset"]
    limit = parse_gpu_limit(settings.get("gpu_limit", ""))
    if limit is not None:
        opts["gpu-limit"] = str(limit)
    if "cfg" in settings:
        if not h3:
            raise ValueError("Tela Guidance Settings requires an H3 render.")
        # RefVSR Video, Viggle Remake and both H3 Image transports forward CFG from here.
        check_cfg_negative_prompt(lambda: executable_features(find_executable()), settings["cfg"],
                                  settings.get("negative_prompt"))
        opts["cfg"] = str(settings["cfg"])
        if settings.get("negative_prompt"):
            opts["prompt-neg"] = settings["negative_prompt"]
        for key, default in (("guidance", "linear"), ("slg", "off")):
            if settings.get(key) and settings[key] != default:
                opts[key] = settings[key]
    if h3:
        spark = ATTENTION_MODES[settings.get("attention_mode", "default")]
        if spark is not None:
            opts["spark"] = spark
        if settings.get("refiner_residency", "auto") != "auto":
            opts["refiner-residency"] = settings["refiner_residency"]
    if settings.get("force_single_pass") or settings.get("window_settings"):
        if frames is None:
            raise ValueError("Window Settings needs a video generation node.")
        if settings.get("force_single_pass"):
            if not frames:
                raise ValueError("Set Frames on Viggle Remake to use Force Single Pass.")
            opts["window-frames"] = frames
        else:
            windows = settings["window_settings"]
            for key in ("window_frames", "window_overlap", "window_blend", "window_rope"):
                if key in windows:
                    opts[key.replace("_", "-")] = windows[key]
    return opts


def weight_input(name, category, label):
    return io.Combo.Input(name, options=[SELECT, *folder_paths.get_filename_list(category)],
                          default=SELECT, display_name=label)


def weight_path(category, selection):
    if not selection or selection == SELECT:
        raise ValueError(f"Choose a file from {category}.")
    return Path(folder_paths.get_full_path_or_raise(category, selection)).resolve()


def pictures_input():
    return io.Autogrow.Input(
        "reference_images", optional=True, display_name="Reference Pictures",
        template=io.Autogrow.TemplatePrefix(input=io.Image.Input("picture"),
                                           prefix="ref_image_", min=0, max=100),
        tooltip="Each connected slot adds all images in its batch, in order. 每个接口按批次顺序传入全部图片。",
    )


def write_pictures(references, work):
    paths = []
    for batch in ordered_reference_pictures(references):
        if not len(batch):
            raise ValueError("A reference IMAGE batch is empty.")
        for frame in batch:
            model_management.throw_exception_if_processing_interrupted()
            paths.append(save_reference(frame.unsqueeze(0), work / f"ref-{len(paths)}.png"))
    return paths


def write_prompt(work, prompt):
    path = work / "prompt.txt"
    path.write_text(prompt, encoding="utf-8")
    return "@" + str(path.relative_to(work.parent))


def keep_comfy_models(settings):
    """The Runtime Settings switch, False for old chains and disconnected options."""
    return bool(settings) and settings.get("keep_comfy_models") is True


def retry_on_oom(settings):
    """The Retry After Out Of Memory switch, on for old chains and disconnected options."""
    return not settings or settings.get("retry_on_oom") is not False


def run_cli(task, build, name, *, vram_budget=None, keep_comfy_models=False, retry_on_oom=True):
    """Keep the diagnostic log. Only successful video outputs outlive their caller.

    vram_budget is the job's own --vram-budget text; with keep_comfy_models it bounds how much
    VRAM ComfyUI has to free. Callers without a budget keep the full unload. With retry_on_oom a
    render that ran out of VRAM or host RAM runs once more with a tighter plan.
    """
    executable = find_executable()
    output = task / name
    command = [str(executable), "render", *build, "-o", name]
    if "--spectral" in build:
        i = command.index("--spectral") + 1
        command[i] = spectral_wire_options({"spectral": command[i]}, executable)["spectral"]
    plan = memory_plan_from_command(command, keep_comfy_models=keep_comfy_models)
    if vram_budget and vram_budget != plan.vram_budget:
        plan = replace(plan, vram_budget=vram_budget)

    def attempt(plan):
        # Callers without a budget keep handing over None, so their full unload is unchanged.
        budget = plan.vram_budget if plan.vram_budget != "auto" else vram_budget
        prepare_vram_for_subprocess(model_management, vram_budget=budget, keep_comfy_models=plan.keep_comfy_models)
        try:
            run_output_process(apply_memory_plan(command, plan), output,
                               model_management.throw_exception_if_processing_interrupted,
                               name, cwd=task, env=tela_subprocess_env(executable))
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        return output

    return run_with_memory_retry(attempt, plan, enabled=retry_on_oom, model_management=model_management,
                                 log_path=output.with_suffix(".log"), description=name)


def _components_to_file(components, path):
    """Lossless RGB and floating-point PCM for connections without an original file."""
    import av

    frames = components.images
    rate = Fraction(components.frame_rate).limit_denominator(1_000_000)
    if rate <= 0 or not len(frames):
        raise ValueError("Video conversion needs frames and a positive frame rate.")
    audio = components.audio
    if audio is not None:
        waveform = audio["waveform"]
        if waveform.ndim != 3 or waveform.shape[0] != 1 or waveform.shape[1] not in (1, 2):
            raise ValueError("Video conversion supports one mono or stereo audio track.")
        hz = int(audio["sample_rate"])
        layout = "mono" if waveform.shape[1] == 1 else "stereo"
    with av.open(str(path), "w", format="matroska") as container:
        video = container.add_stream("ffv1", rate=rate)
        video.width, video.height = frames.shape[2], frames.shape[1]
        video.pix_fmt = "bgr0"
        if audio is not None:
            sound = container.add_stream("pcm_f32le", rate=hz)
            sound.layout = layout
            cursor = 0
        for idx, tensor in enumerate(frames):
            model_management.throw_exception_if_processing_interrupted()
            pixels = tensor.detach().cpu()[..., :3].clamp(0, 1).mul(255).round().byte().contiguous().numpy()
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts, frame.time_base = idx, 1 / rate
            container.mux(video.encode(frame))
            if audio is not None:
                stop = waveform.shape[-1] if idx + 1 == len(frames) else min(
                    waveform.shape[-1], round((idx + 1) * hz / rate))
                while cursor < stop:
                    samples = waveform[0, :, cursor:min(cursor + 8192, stop)].detach().cpu().float().contiguous()
                    chunk = av.AudioFrame.from_ndarray(samples.numpy(), format="fltp", layout=layout)
                    chunk.sample_rate, chunk.pts, chunk.time_base = hz, cursor, Fraction(1, hz)
                    container.mux(sound.encode(chunk))
                    cursor += samples.shape[1]
        container.mux(video.encode())
        if audio is not None:
            container.mux(sound.encode())


def video_source(video, work):
    from comfy_api.latest import InputImpl

    if (type(video) is InputImpl.VideoFromFile and hasattr(video, "get_active_trim_window")
            and hasattr(video, "get_active_crop_rect") and not any(video.get_active_trim_window())
            and video.get_active_crop_rect() is None):
        source = video.get_stream_source()
        if isinstance(source, (str, Path)) and Path(source).is_file():
            return Path(source).resolve()
        if isinstance(source, BytesIO):
            target = work / "source.mp4"
            with target.open("wb") as stream:
                shutil.copyfileobj(source, stream)
            source.seek(0)
            return target
    target = work / "source.mkv"
    _components_to_file(video.get_components(), target)
    return target


def video_file(path):
    from comfy_api.latest import InputImpl

    return InputImpl.VideoFromFile(str(path))


def video_output(path):
    return io.NodeOutput(video_file(path))


def audio_track(path):
    """The first soundtrack of a video file as ComfyUI AUDIO: a float32 waveform [1, channels, samples] and its rate.

    Planar float output at the stream's own rate; mono stays mono, anything wider is folded to stereo."""
    import av
    import numpy as np
    import torch

    with av.open(str(path)) as container:
        if not container.streams.audio:
            raise RuntimeError(f"{Path(path).name} has no audio track.")
        stream = container.streams.audio[0]
        context = stream.codec_context
        rate = int(context.rate)
        layout = "mono" if context.layout.nb_channels == 1 else "stereo"
        resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate)
        chunks = []
        for frame in container.decode(stream):
            model_management.throw_exception_if_processing_interrupted()
            chunks.extend(out.to_ndarray() for out in resampler.resample(frame))
        chunks.extend(out.to_ndarray() for out in resampler.resample(None))
    channels = 1 if layout == "mono" else 2
    samples = np.concatenate(chunks, axis=1) if chunks else np.zeros((channels, 0), dtype=np.float32)
    return {"waveform": torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32)).unsqueeze(0),
            "sample_rate": rate}
