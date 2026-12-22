"""Reuse finished Tela segments across interrupted grouped renders.

Every Tela Segment Sampler request is keyed by what shapes its result: the model files, prompt, sampler
settings, canvas, previous latent, references and the chained options that change the output. Budgets,
previews and process handling stay out of the key. A rendered segment is stored under
output/mie-tela/segments/<group>/ as a tela_av_latent_v1 safetensors file, which Tela Load AV Latent lists
and Tela itself reads as --canvas, next to the decoded PCM, and a manifest records what each file holds.
Rendering the same request again reuses the stored result; changing the first segment changes every
later key, because each key includes the previous latent.
"""

import contextlib
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import time

import folder_paths
import numpy as np
import torch
from comfy import model_management

from .av_latent import load_av_latent, plugin_version, save_av_latent

logger = logging.getLogger(__name__)

CACHE_VERSION = 1
CACHE_FOLDER = ("mie-tela", "segments")
MANIFEST = "manifest.json"
DEFAULT_GROUP = "default"
GROUP_PATTERN = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._ -]{0,63}$")
LOCK_POLL_SECONDS = 0.5
# Chained settings that steer memory, previews and process handling but never the sampled latent.
RESULT_NEUTRAL_SETTINGS = frozenset({
    "vram_budget", "custom_vram_budget", "ram_budget", "preload_codecs", "gpu_limit", "strict_fastpath",
    "keep_comfy_models", "retry_on_oom", "residency_policy", "refiner_residency", "live_preview", "preview_interval",
    "preview_size", "preview_frames", "preview_fps", "preview_decoder", "segment_cache", "strict_runtime_options",
})
WEIGHT_CATEGORIES = {"checkpoint": "diffusion_models", "text_encoder": "text_encoders", "video_vae": "vae", "audio_vae": "vae"}


def cache_group(name):
    """A safe folder name under output/mie-tela/segments; blank means the default group."""
    name = (name or "").strip() or DEFAULT_GROUP
    if not isinstance(name, str) or not GROUP_PATTERN.match(name) or name.endswith(".") or ".." in name:
        raise ValueError("Group names use letters, digits, spaces, dots, dashes and underscores (up to 64 characters), "
                         "without slashes.")
    return name


def _feed(hasher, value):
    if isinstance(value, torch.Tensor):
        tensor = value.detach().to("cpu").contiguous()
        hasher.update(f"T{tuple(tensor.shape)}{tensor.dtype}".encode())
        if tensor.dtype == torch.bfloat16:
            tensor = tensor.view(torch.int16)
        hasher.update(tensor.numpy().tobytes())
    elif isinstance(value, np.ndarray):
        hasher.update(f"A{value.shape}{value.dtype}".encode())
        hasher.update(np.ascontiguousarray(value).tobytes())
    elif getattr(value, "is_nested", False) and hasattr(value, "tensors"):
        hasher.update(b"N")
        for tensor in value.tensors:
            _feed(hasher, tensor)
    elif isinstance(value, dict):
        hasher.update(b"{")
        for key in sorted(value, key=str):
            hasher.update(str(key).encode())
            _feed(hasher, value[key])
        hasher.update(b"}")
    elif isinstance(value, (list, tuple)):
        hasher.update(b"[")
        for item in value:
            _feed(hasher, item)
        hasher.update(b"]")
    elif value is None or isinstance(value, (bool, int, float, str)):
        hasher.update(json.dumps(value).encode())
    elif isinstance(value, Path):
        hasher.update(str(value).encode())
    elif callable(value):
        hasher.update(getattr(value, "__qualname__", repr(value)).encode())
    elif hasattr(value, "__dict__"):
        _feed(hasher, {"__class__": type(value).__qualname__, **vars(value)})
    else:
        hasher.update(repr(value).encode())


def digest(value):
    """A SHA-256 hex digest of nested dicts, lists, scalars, tensors and plain objects."""
    hasher = hashlib.sha256()
    _feed(hasher, value)
    return hasher.hexdigest()


def model_identity(model):
    """Model names with the size and mtime of each resolvable weight file, so a replaced file misses."""
    if not model:
        return None
    identity = {}
    for key, value in model.items():
        entry = value
        category = WEIGHT_CATEGORIES.get(key)
        if category and isinstance(value, str) and value not in ("", "auto"):
            try:
                stat = Path(folder_paths.get_full_path_or_raise(category, value)).stat()
                entry = {"name": value, "bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            except (OSError, ValueError, TypeError):
                entry = {"name": value}
        identity[key] = entry
    return identity


def segment_key(*, model, mode, prompt, samples, start_from, sampler, steps, denoise, seed, references, settings,
                previous, history_frames, continuation_model, original_audio, continuation_mode, drift_control,
                anchor_latent, anchor_strength):
    """The cache key of one segment request."""
    anchored = drift_control in ("anchor", "dynamic_anchor")
    request = {
        "cache": CACHE_VERSION, "mode": mode, "prompt": prompt, "start_from": start_from, "sampler": sampler,
        "steps": steps, "denoise": denoise, "seed": seed, "history_frames": history_frames,
        "continuation_mode": continuation_mode, "drift_control": drift_control,
        "anchor_strength": anchor_strength if anchored else None,
        "model": model_identity(model), "continuation_model": model_identity(continuation_model),
        "settings": {key: value for key, value in (settings or {}).items() if key not in RESULT_NEUTRAL_SETTINGS},
        "samples": samples, "previous": previous, "anchor_latent": anchor_latent if anchored else None,
        "original_audio": original_audio, "references": references,
    }
    return digest(request)


if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle):
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle):
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(handle):
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle):
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SegmentCache:
    def __init__(self, group=None):
        self.group = cache_group(group)
        self.output = Path(folder_paths.get_output_directory()).resolve()
        self.root = self.output.joinpath(*CACHE_FOLDER, self.group)

    def latent_path(self, key):
        return self.root / f"{key[:16]}.safetensors"

    def audio_path(self, key):
        return self.root / f"{key[:16]}.audio.npz"

    def relative(self, path):
        return path.relative_to(self.output).as_posix()

    @contextlib.contextmanager
    def lock(self, name):
        """Hold an exclusive lock file; another ComfyUI process waits for it and then reuses the result."""
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{name[:16]}.lock"
        handle = open(path, "a+b")
        waited = False
        try:
            while True:
                try:
                    _try_lock(handle)
                    break
                except OSError:
                    if not waited:
                        logger.info("[Mie-Tela] Waiting for another process that holds %s", self.relative(path))
                        waited = True
                    model_management.throw_exception_if_processing_interrupted()
                    time.sleep(LOCK_POLL_SECONDS)
            yield
        finally:
            try:
                _unlock(handle)
            except OSError:
                pass
            handle.close()

    def manifest(self):
        path = self.root / MANIFEST
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("segments"), dict):
            return {"version": CACHE_VERSION, "segments": {}}
        return data

    def update_manifest(self, key, entry):
        with self.lock("manifest"):
            data = self.manifest()
            data.update(version=CACHE_VERSION, updated=_now(), plugin_version=plugin_version())
            data["segments"][key] = entry
            path = self.root / MANIFEST
            temporary = path.with_name(MANIFEST + ".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temporary, path)

    def lookup(self, key):
        """The stored (video, audio, av, render_calls) for `key`, or None when nothing usable is stored."""
        latent_file, audio_file = self.latent_path(key), self.audio_path(key)
        if not latent_file.is_file() or not audio_file.is_file():
            return None
        try:
            video, audio_latent = load_av_latent(latent_file)
            with np.load(audio_file, allow_pickle=False) as data:
                waveform = torch.from_numpy(np.ascontiguousarray(data["waveform"])).float()
                rate, calls = int(data["sample_rate"]), int(data["render_calls"])
        except Exception as error:  # a damaged cache entry must never stop the render; safetensors raises its own type
            logger.warning("[Mie-Tela] Segment cache entry %s is unreadable (%s); rendering again.",
                           self.relative(latent_file), error)
            return None
        if waveform.ndim != 3 or rate <= 0:
            logger.warning("[Mie-Tela] Segment cache entry %s holds no usable audio; rendering again.",
                           self.relative(audio_file))
            return None
        audio = {"waveform": waveform, "sample_rate": rate}
        if audio_latent is None:
            av = {"samples": video["samples"]}
        else:
            from comfy.nested_tensor import NestedTensor

            av = {"samples": NestedTensor((video["samples"], audio_latent))}
        entry = self.manifest()["segments"].get(key) or {}
        logger.info("[Mie-Tela] Segment reused from %s (stored %s, %d render calls)", self.relative(latent_file),
                    entry.get("created", "earlier"), calls)
        return video, audio, {**av, "_mie_tela_pcm": audio}, calls

    def store(self, key, video, audio, av, calls, summary):
        """Write the segment and record it in the manifest; returns the latent file's path relative to output."""
        self.root.mkdir(parents=True, exist_ok=True)
        latent_file, audio_file = self.latent_path(key), self.audio_path(key)
        temporary = latent_file.with_name(latent_file.name + ".tmp")
        facts = save_av_latent(temporary, av if av is not None else video,
                               extra={"segment": json.dumps({"key": key, "group": self.group})})
        os.replace(temporary, latent_file)
        temporary = audio_file.with_name(audio_file.name + ".tmp")
        with open(temporary, "wb") as stream:
            np.savez(stream, waveform=audio["waveform"].detach().to("cpu").float().numpy(),
                     sample_rate=np.int64(audio["sample_rate"]), render_calls=np.int64(calls))
        os.replace(temporary, audio_file)
        entry = {**facts, **summary, "key": key, "file": latent_file.name, "audio": audio_file.name,
                 "bytes": latent_file.stat().st_size + audio_file.stat().st_size, "render_calls": calls,
                 "created": _now(), "plugin_version": plugin_version()}
        self.update_manifest(key, entry)
        logger.info("[Mie-Tela] Segment stored as %s", self.relative(latent_file))
        return self.relative(latent_file)
