"""Single-segment ABI. No storyboard, project storage or asset-library dependency."""

import logging
import subprocess

import torch
from comfy_api.latest import io
from comfy_execution.graph_utils import ExecutionBlocker

from .backend import H3_FPS
from .nodes import AUDIO_VAE, TelaRuntimeNode
from .refine_node import audio_continuation_path
from .refine_request import (
    AUDIO_SHIFT, VIDEO_SHIFT, h3_audio_steps, matches_audio_grid, silent_audio, split_latents, video_geometry,
)
from .sampler_node import load_vae, ordered_reference_audio, sample_h3
from .segment_cache import DEFAULT_GROUP, SegmentCache, cache_group, segment_key
from .sampler_v2 import (
    settings_schema,
    CATEGORY, FL2VAReferences, Ref2VAReferences, TelaModel, TelaOptions, TelaPrepareContinuation,
)

logger = logging.getLogger(__name__)
SEGMENT_SAMPLERS = ["pika_6", "euler", "lcm", "piflow"]
CONTINUATION_MODES = ["video_only", "audio_video", "audio_only"]
DRIFT_MODES = ["off", "dynamic", "dynamic_anchor", "anchor"]


def reference_input(lazy=False):
    return io.MultiType.Input("references", types=[FL2VAReferences, Ref2VAReferences], optional=True, lazy=lazy)


def advanced_sampling_inputs(lazy=False):
    from comfy import samplers

    return [
        io.Combo.Input("scheduler", options=["default", *samplers.SCHEDULER_NAMES], optional=True, advanced=True),
        io.Float.Input("video_shift", display_name="Video Shift", default=VIDEO_SHIFT,
                       min=1, max=24, step=0.1, optional=True, advanced=True),
        io.Float.Input("audio_shift", display_name="Audio Shift", default=AUDIO_SHIFT,
                       min=0.1, max=24, step=0.1, optional=True, advanced=True),
        io.Sigmas.Input("sigmas", display_name="Sigmas", optional=True, lazy=lazy),
        io.Sampler.Input("sampler_override", display_name="Sampler Override", optional=True, lazy=lazy),
    ]


def _preflight(samples, start_from, previous, history_frames, continuation_model, original_audio, references):
    video, audio = split_latents(samples)
    width, height, frames = video_geometry(video)
    initial = start_from == "empty latent"
    if not initial and start_from != "input latent":
        raise ValueError("Select empty latent or input latent.")
    if type(history_frames) is not int or history_frames < 0:
        raise ValueError("history_frames must be a non-negative integer.")
    if (previous is None) != (history_frames == 0):
        raise ValueError("Connect previous and set history_frames together. For a cut use 0 and no previous.")
    if continuation_model is not None and (not initial or previous is None):
        raise ValueError("continuation_model is only for a first pass with previous video history.")
    if original_audio is not None:
        if initial or not matches_audio_grid(audio, frames):
            raise ValueError("original_audio requires an input AV latent with matching audio steps.")
        wave = original_audio.get("waveform") if isinstance(original_audio, dict) else None
        rate = original_audio.get("sample_rate") if isinstance(original_audio, dict) else None
        if (type(rate) is not int or rate <= 0 or not isinstance(wave, torch.Tensor) or wave.ndim != 3
                or not wave.is_floating_point() or wave.shape[0] != 1 or wave.shape[1] not in (1, 2)
                or not wave.shape[2]):
            raise ValueError("original_audio requires one mono or stereo AUDIO waveform and a sample rate.")
    if previous is not None:
        if samples.get("noise_mask") is not None:
            raise ValueError("Use previous or an already masked input latent, not both.")
        if (references or {}).get("frame_pins"):
            raise ValueError("Frame Pins cannot be combined with video history.")
        prior, _ = split_latents(previous)
        pw, ph, available = video_geometry(prior)
        if (width, height) != (pw, ph):
            raise ValueError("previous must use the current stage's canvas dimensions.")
        if (history_frames < 5 or (history_frames - 5) % 17 or history_frames > available
                or history_frames >= frames):
            raise ValueError("history_frames must fit previous, use 5 + 17k and leave at least 17 new frames.")
        if not initial and not matches_audio_grid(audio, frames):
            raise ValueError("Refining a continuation requires the upscaled target AV latent.")
    return frames


def previous_sound(previous):
    prior, sound = split_latents(previous)
    if not matches_audio_grid(sound, video_geometry(prior)[2]):
        raise ValueError("For audio continuation connect the previous segment's av_latent to previous.")
    return sound


def history_pcm(previous, sound, history_frames, audio_vae):
    # A direct AV link carries the original PCM. An archived AV pair may have only tensors.
    track = previous.get("_mie_tela_pcm")
    if track is None:
        from comfy_extras.nodes_audio import vae_decode_audio

        track = vae_decode_audio(load_vae(audio_vae, AUDIO_VAE), {"samples": sound})
    rate = int(track["sample_rate"])
    wave = track["waveform"]
    count = round(history_frames * rate / H3_FPS)
    if count < 1 or wave.shape[-1] < count:
        raise ValueError("The previous soundtrack is shorter than history_frames.")
    return {"sample_rate": rate, "waveform": wave[..., -count:].contiguous()}


def _video_replay_available():
    # Probe only before sampling. Never retry a failed render through the legacy path.
    try:
        return audio_continuation_path() == "replay"
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        logger.info("Tela video_only: using fixed-track replay (audio probe: %s)", error)
        return False


def silent_history(history_frames, audio_vae, cache=None):
    """Reserve the discarded overlap without inheriting sound. A zero latent is audible."""
    from comfy_extras.nodes_audio import VAEEncodeAudio

    vae = load_vae(audio_vae, AUDIO_VAE, cache=cache)
    encoded = VAEEncodeAudio.execute(vae, silent_audio(history_frames)).args[0]["samples"]
    if encoded.shape != (1, 32, 2, h3_audio_steps(history_frames)):
        raise ValueError("The selected H3 Audio VAE produced an invalid silent history.")
    return encoded


def audio_history_target(previous, sound, samples, frames, history_frames, include_video):
    from comfy.nested_tensor import NestedTensor

    video, _ = split_latents(samples)
    # A whole archived segment can contain one fewer tick than a new canvas.
    steps = min(h3_audio_steps(history_frames), sound.shape[-1])
    audio = sound.new_zeros((1, 32, 2, h3_audio_steps(frames)))
    audio[..., :steps] = sound[..., -steps:]
    target = {"samples": NestedTensor((torch.zeros_like(video), audio))}
    if include_video:
        target = TelaPrepareContinuation.execute(
            previous, history_frames, frames - history_frames, target_av=target
        ).args[0]
    return target, steps


def _anchor_tail(video, av, reference, history, strength):
    """Blend toward first-shot channel statistics without editing the saved overlap or audio."""
    from comfy.nested_tensor import NestedTensor

    current, sound = split_latents(av)
    adjusted = current.clone()
    tail = adjusted[:, :, history:]
    source = reference[:, :, history:].to(device=tail.device, dtype=torch.float32)
    std, mean = torch.std_mean(tail.float(), dim=(2, 3, 4), keepdim=True)
    ref_std, ref_mean = torch.std_mean(source, dim=(2, 3, 4), keepdim=True)
    gain = (ref_std / std.clamp_min(1e-5)).clamp(.82, 1.15)
    matched = (tail.float() - mean) * gain + ref_mean
    ramp = torch.arange(1, tail.shape[2] + 1, device=tail.device).div(10).clamp_max(1) * strength
    tail.lerp_(matched.to(tail.dtype), ramp.to(tail.dtype).view(1, 1, -1, 1, 1))
    return ({**video, "samples": adjusted},
            {**av, "samples": NestedTensor((adjusted, sound))})


def sample_segment(model, mode, prompt, samples, start_from, sampler, steps, denoise, seed,
                   references=None, options=None, previous=None, history_frames=0,
                   continuation_model=None, original_audio=None, continuation_mode="video_only",
                   drift_control="off", anchor_latent=None, anchor_strength=0.25, **sampling):
    """Return an untrimmed segment, reusing a stored one when Tela Segment Cache is chained into options."""
    spec = (options or {}).get("segment_cache") or sampling.pop("segment_cache", None)
    if options and "segment_cache" in options:
        options = {key: value for key, value in options.items() if key != "segment_cache"}
    arguments = dict(model=model, mode=mode, prompt=prompt, samples=samples, start_from=start_from, sampler=sampler,
                     steps=steps, denoise=denoise, seed=seed, references=references, options=options,
                     previous=previous, history_frames=history_frames, continuation_model=continuation_model,
                     original_audio=original_audio, continuation_mode=continuation_mode, drift_control=drift_control,
                     anchor_latent=anchor_latent, anchor_strength=anchor_strength)
    if not spec:
        return _sample_segment(**arguments, **sampling)
    cache = SegmentCache(spec.get("group"))
    key = segment_key(model=model, mode=mode, prompt=prompt, samples=samples, start_from=start_from, sampler=sampler,
                      steps=steps, denoise=denoise, seed=seed, references=references,
                      settings={**(options or {}), **sampling}, previous=previous, history_frames=history_frames,
                      continuation_model=continuation_model, original_audio=original_audio,
                      continuation_mode=continuation_mode, drift_control=drift_control, anchor_latent=anchor_latent,
                      anchor_strength=anchor_strength)
    with cache.lock(key):
        stored = cache.lookup(key)
        if stored is not None:
            return stored
        video, audio, av, calls = _sample_segment(**arguments, **sampling)
        cache.store(key, video, audio, av, calls, {"mode": mode, "start_from": start_from, "seed": seed,
                                                    "history_frames": history_frames,
                                                    "continuation_mode": continuation_mode,
                                                    "prompt": (prompt or "")[:160]})
        return video, audio, av, calls


def _sample_segment(model, mode, prompt, samples, start_from, sampler, steps, denoise, seed,
                    references=None, options=None, previous=None, history_frames=0,
                    continuation_model=None, original_audio=None, continuation_mode="video_only",
                    drift_control="off", anchor_latent=None, anchor_strength=0.25, **sampling):
    """Return an untrimmed segment. The caller owns ordering, storage and timeline cuts."""
    frames = _preflight(samples, start_from, previous, history_frames, continuation_model,
                        original_audio, references)
    if continuation_mode not in CONTINUATION_MODES:
        raise ValueError("Unknown continuation_mode.")
    if continuation_mode != "video_only" and previous is None:
        raise ValueError("Connect previous and set history_frames for continuation.")
    if options and "media" in options:
        raise ValueError("Connect Runtime Settings before the image, upscaler or Viggle options branch to Segment Sampler.")
    settings = {**(options or {}), **sampling}
    if settings.get("native_upscale"):
        raise ValueError("Native upscale needs a V2 FL2VA or Ref2VA sampler. For segments, upscale AV latents separately.")
    if drift_control not in DRIFT_MODES:
        raise ValueError("Unknown drift_control.")
    dynamic = drift_control in ("dynamic", "dynamic_anchor")
    history = 0
    reference = None
    if drift_control != "off":
        if previous is None or start_from != "empty latent" or continuation_mode == "audio_only":
            raise ValueError("Drift control needs a first-pass video continuation with previous and history_frames.")
        history = 2 + 5 * ((history_frames - 5) // 17)
        if denoise != 1.0 or settings.get("sigmas") is not None:
            raise ValueError("Drift control requires denoise 1 without custom sigmas.")
        if dynamic and (sampler != "euler" or steps < 2 or settings.get("sampler_override") is not None):
            raise ValueError("Dynamic history requires Euler with at least two steps and no sampler override.")
        if drift_control in ("anchor", "dynamic_anchor"):
            if not 0 <= anchor_strength <= 1:
                raise ValueError("anchor_strength must be between 0 and 1.")
            if anchor_latent is None:
                raise ValueError("Connect the first segment's video or AV latent to anchor_latent.")
            reference, _ = split_latents(anchor_latent)
            video_geometry(reference)
            if reference.shape[2] <= history or reference.shape[-2:] != split_latents(samples)[0].shape[-2:]:
                raise ValueError("anchor_latent must use the same canvas and be longer than the history.")
    calls = 0
    # Keep the audio encoder available for conditioning and the final PCM decode.
    vae_cache = {}

    def run(weights, target, start, track=None, audio_steps=0, prefix=None):
        nonlocal calls
        progressive = dynamic and start == "input latent"
        result = sample_h3(model_type=mode, prompt=prompt, samples=target, start_from=start,
                           sampler=sampler, steps=steps, denoise=denoise, seed=seed,
                           strict_runtime_options=True, decode_images=False, preserved_audio=track,
                           audio_history_steps=audio_steps, audio_prefix=prefix, vae_cache=vae_cache,
                           drift_steps=history if progressive else 0,
                           **weights, **(references or {}), **settings)
        video, audio, _, av = result.args
        if isinstance(av, ExecutionBlocker):
            raise RuntimeError(av.message or "Unable to produce the H3 AV latent.")
        if denoise != 0 or settings.get("sigmas") is not None:
            calls += steps if progressive else 1
        return video, audio, av

    prefix = sound = None
    continuing = previous is not None and start_from == "empty latent"
    refs = references or {}
    separate_model = (continuation_mode != "audio_only" and continuation_model is not None
                      and continuation_model != model)
    active = denoise != 0 or settings.get("sigmas") is not None
    if continuing and continuation_mode == "video_only":
        if (active and not dynamic and not separate_model and refs.get("source_audio") is None
                and _video_replay_available()):
            sound = silent_history(history_frames, model["audio_vae"], cache=vae_cache)
    elif continuing:
        if not active:
            raise ValueError("Continuation requires active sampling.")
        if refs.get("source_audio") is not None:
            raise ValueError("Disconnect Keep Audio to generate audio, or select video_only for a fixed track.")
        sound = previous_sound(previous)
        path = audio_continuation_path()
        # Step-wise video masks need fixed PCM. An explicitly separate continuation
        # model also needs the original model to generate the soundtrack first.
        if path == "window" or dynamic or separate_model:
            if ordered_reference_audio(refs.get("reference_audio"), refs.get("additional_reference_audio")):
                reasons = []
                if separate_model:
                    diff = sorted(k for k in model.keys() | continuation_model.keys()
                                  if model.get(k) != continuation_model.get(k))
                    reasons.append(f"disconnect continuation_model (different fields: {', '.join(diff)})")
                if dynamic:
                    reasons.append("set drift_control to off or anchor")
                if path == "window":
                    reasons.append("update to Tela v0.5.20 with replay audio")
                raise ValueError("Windowed audio history cannot use separate voice clips. To keep both, "
                                 + " and ".join(reasons) + ". Otherwise remove voice references or select video_only.")
            prefix = history_pcm(previous, sound, history_frames, model["audio_vae"])

    if previous is None:
        video, audio, av = run(model, samples, start_from, original_audio)
    elif sound is not None and prefix is None:
        target, steps_audio = audio_history_target(
            previous, sound, samples, frames, history_frames, continuation_mode != "audio_only"
        )
        video, audio, av = run(model, target, "input latent", audio_steps=steps_audio)
    elif continuation_mode == "audio_only":
        # Normal generation can return the continued audio and fresh picture together.
        video, audio, av = run(model, samples, start_from, original_audio, prefix=prefix)
    else:
        refining = start_from == "input latent"
        if refining:
            target = samples
        else:
            # Lock the sound prefix first, then carry the whole track into masked video replay.
            _, original_audio, target = run(model, samples, "empty latent", prefix=prefix)
        prepared = TelaPrepareContinuation.execute(
            previous, history_frames, frames - history_frames, target_av=target, keep_target_video=refining
        ).args[0]
        video, audio, av = run(continuation_model or model, prepared, "input latent", original_audio)
    if reference is not None and anchor_strength:
        video, av = _anchor_tail(video, av, reference, history, anchor_strength)
    logger.info("Tela segment V1 | %s | %s | seed %s | frames %s | history %s | render_calls %s",
                mode, start_from, seed, frames, history_frames, calls)
    return video, audio, {**av, "_mie_tela_pcm": audio}, calls


class TelaContinuationSettings(io.ComfyNode):
    """Shared controls and matching trim values for equal-length H3 segments."""
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaContinuationSettings", display_name="Tela Continuation Settings 🐑",
            category=f"{CATEGORY}/Settings",
            inputs=[
                io.Latent.Input("samples", display_name="Segment Canvas"),
                io.Combo.Input("continuation_mode", options=CONTINUATION_MODES, default="audio_video",
                               tooltip="video_only continues motion with fresh audio. Compatible runtimes render "
                                       "both together when the model is shared and drift control is off or anchor."),
                io.Combo.Input("drift_control", options=DRIFT_MODES, default="off",
                               tooltip="Audio only uses off. Dynamic modes require Euler. Anchor needs the opening latent."),
                io.Float.Input("anchor_strength", default=.25, min=0., max=1., step=.05),
                io.Int.Input("history_frames", default=39, min=5, max=4096, step=17,
                             tooltip="5, 22, 39, 56, ... Leave at least 17 new frames. Trim outputs follow this value."),
            ],
            outputs=[io.Combo.Output("drift_control", options=DRIFT_MODES), io.Float.Output("anchor_strength"),
                     io.Combo.Output("continuation_mode", options=CONTINUATION_MODES), io.Int.Output("history_frames"),
                     io.Int.Output("latent_start"), io.Int.Output("latent_count"),
                     io.Float.Output("audio_start"), io.Float.Output("audio_duration")],
        )

    @classmethod
    def execute(cls, samples, continuation_mode, drift_control, anchor_strength, history_frames):
        if continuation_mode not in CONTINUATION_MODES or drift_control not in DRIFT_MODES or not 0 <= anchor_strength <= 1:
            raise ValueError("Invalid continuation mode or drift settings.")
        video, _ = split_latents(samples)
        frames = video_geometry(video)[2]
        if history_frames < 5 or (history_frames - 5) % 17 or history_frames >= frames:
            raise ValueError("Use 5, 22, 39, 56... history frames and leave at least 17 new frames.")
        start = 2 + 5 * ((history_frames - 5) // 17)
        return io.NodeOutput("off" if continuation_mode == "audio_only" else drift_control,
                             anchor_strength, continuation_mode, history_frames, start, video.shape[2] - start,
                             history_frames / H3_FPS, (frames - history_frames) / H3_FPS)


class TelaSegmentCache(io.ComfyNode):
    """Chain into Tela Segment Sampler options to reuse finished segments after an interruption."""

    @classmethod
    def define_schema(cls):
        return settings_schema("MieTelaSegmentCache", "Tela Segment Cache", [
            io.String.Input("group", display_name="Group", default=DEFAULT_GROUP,
                            tooltip="Folder name under output/mie-tela/segments. Use one group per long video. A segment "
                                    "whose request matches a stored file is loaded instead of rendered."),
        ])

    @classmethod
    def execute(cls, group=DEFAULT_GROUP, options=None):
        return io.NodeOutput({**(options or {}), "segment_cache": {"group": cache_group(group)}})


class TelaDriftControl(io.ComfyNode):
    """Share one pair of continuation settings without loading the runtime."""

    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaDriftControl", display_name="Tela Drift Control 🐑", category=CATEGORY,
            description="Share drift controls across first-pass video continuations. Keep each previous connection separate.",
            inputs=[
                io.Combo.Input("drift_control", options=DRIFT_MODES, default="off",
                               tooltip="Anchor modes need the opening latent. Dynamic modes require Euler and replay each step."),
                io.Float.Input("anchor_strength", min=0., max=1., default=.25, step=.05,
                               tooltip="Only affects anchor and dynamic_anchor. Start at 0.25."),
            ],
            outputs=[io.Combo.Output("drift_control", options=DRIFT_MODES), io.Float.Output("anchor_strength")],
        )

    @classmethod
    def execute(cls, drift_control, anchor_strength):
        if drift_control not in DRIFT_MODES or not 0 <= anchor_strength <= 1:
            raise ValueError("Select a supported drift mode and an anchor strength between 0 and 1.")
        return io.NodeOutput(drift_control, anchor_strength)


class TelaSegmentSamplerV1(TelaRuntimeNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaSegmentSamplerV1", display_name="Tela Segment Sampler 🐑",
            category=CATEGORY,
            description="Sample one untrimmed H3 segment without decoding video. Save AV Latent and Audio together.",
            inputs=[
                TelaModel.Input("model"),
                io.Combo.Input("mode", options=["Ref2VA", "FL2VA"]),
                io.String.Input("prompt", force_input=True),
                io.Latent.Input("samples", tooltip="Empty H3 canvas or the AV latent to refine."),
                io.Combo.Input("start_from", options=["empty latent", "input latent"]),
                io.Combo.Input("sampler", options=SEGMENT_SAMPLERS),
                io.Int.Input("steps", default=6, min=1, max=100),
                io.Float.Input("denoise", default=1.0, min=0.0, max=1.0, step=0.01),
                io.Int.Input("seed", default=66, min=0, max=2**64-1, control_after_generate=True),
                reference_input(), TelaOptions.Input("options", optional=True),
                io.Latent.Input("previous", optional=True, tooltip="Previous video or AV latent at the same stage."),
                io.Int.Input("history_frames", default=0, min=0, max=4096, optional=True,
                             tooltip="0 for a cut. With previous use 5, 22, 39... frames."),
                io.Audio.Input("original_audio", optional=True,
                               tooltip="Pass the untrimmed first-pass PCM through a refinement unchanged."),
                TelaModel.Input("continuation_model", optional=True, advanced=True,
                                tooltip="Optional model for masked replay after first-pass sound generation."),
                *advanced_sampling_inputs(),
                io.Combo.Input("continuation_mode", options=CONTINUATION_MODES, default="video_only", optional=True,
                               tooltip="video_only automatically generates fresh audio with the picture when supported. "
                                       "Keep Audio, different models or dynamic masks use a fixed track. Connect an "
                                       "AV latent for sound history. Refinement keeps the first-pass audio."),
                io.Combo.Input("drift_control", options=DRIFT_MODES, default="off", optional=True, advanced=True,
                               tooltip="Experimental first-pass video continuation. Dynamic runs one native replay per "
                                       "Euler step and may change scene details. Anchor matches latent channel statistics."),
                io.Latent.Input("anchor_latent", optional=True, advanced=True,
                                tooltip="For anchor modes connect the first segment's video or AV latent at this resolution."),
                io.Float.Input("anchor_strength", optional=True, advanced=True, min=0., max=1., default=.25, step=.05,
                               tooltip="Only used by anchor modes. High values can darken subjects or introduce texture artifacts."),
            ],
            outputs=[io.Latent.Output("video_latent"), io.Audio.Output("audio"),
                     io.Latent.Output("av_latent"), io.Int.Output("render_calls")],
        )

    @classmethod
    def validate_inputs(cls, continuation_mode="video_only", start_from="empty latent"):
        # Linked combo values are None until upstream settings have executed.
        # sample_segment checks the resolved values before entering either pass.
        if continuation_mode is not None and continuation_mode not in CONTINUATION_MODES:
            return "Unknown continuation_mode."
        if start_from is not None and start_from not in ("empty latent", "input latent"):
            return "Unknown start_from."
        if start_from == "empty latent" and continuation_mode in ("audio_video", "audio_only"):
            try:
                audio_continuation_path()
            except (OSError, ValueError, RuntimeError) as error:
                return str(error)
        return True

    @classmethod
    def execute(cls, **inputs):
        return io.NodeOutput(*sample_segment(**inputs))
