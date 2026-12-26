"""Own the persistent Tela worker and coordinate its GPU with ComfyUI."""

import atexit
from contextlib import suppress
from functools import wraps
from inspect import Parameter, signature
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Condition, Lock
from time import monotonic, sleep, time
from typing import NamedTuple

from .install import runtime_features
from .latent_worker import ONE_SHOT
from .worker_job import attach_windows_job


logger = logging.getLogger(__name__)
AUTOMATIC = "Automatic"
RELEASE_AFTER_RUN = "Release After Run"
POLICIES = [AUTOMATIC, RELEASE_AFTER_RUN]
# Parking sends tela_free_vram() through the worker. Before unmapping its heaps Tela snapshots every
# weight range that is not file-backed to host RAM, or to an NVMe spill file on hosts that prefer it,
# so a slow host or a large INT4 checkpoint can take longer than this. A reply after the deadline is
# treated as a stuck engine and the worker is closed; the next job starts a fresh one.
PARK_TIMEOUT = 15
# Tela stops within the current step. Loading the models, encoding and decoding finish first. A worker that
# needs longer than this many seconds is closed, and the next job loads the weights again.
CANCEL_TIMEOUT = 10
# Engine options whose values are per-render files, frame indices or picture numbers. They change the engine
# configuration (tela_set) but not which weights are loaded, so they stay out of the warm-worker key.
# control= is the per-render control clip; controlnet= names a model file, so it stays in the key.
PER_RENDER_OPTIONS = frozenset({"first-frame", "last-frame", "refmod", "pins", "canvas", "mask", "extend",
                                "prompt-refs", "control"})
# Engine options that decide which DiT weights the engine holds, as the plugin spells them. Tela v0.5.26
# native/src/models/h3/pipeline.cpp needs_weight_reload() reloads the weights when the checkpoint, the
# device, the LoRA stack (fold LoRAs; a changed branch stack is a rebranch that loads new branch weights),
# vram-budget, ram-budget, refiner-residency (force_host_refiner), spill-dir, act-scales, hessians,
# dwd-adapter, dial, hadamard, av-lambda, keep-int8-blocks or the weight precision (quant=dit=...) change.
# Every other difference, such as text-encoder, the VAEs, tokenizer, sampler, knots, steps, audio,
# preview, preload-codecs, decode or spark, at most resets the codecs (same_codecs()) and keeps the DiT.
# The plugin emits checkpoint=, lora=, vram-budget=, ram-budget=, refiner-residency= and quant=; the
# device is fixed per worker; spill-dir= is listed so a future emission compares correctly. The plugin's
# quant spellings (INT8 TileShare and the precision controls) are codec and attention settings for Tela, but the
# same option name carries the DiT precision, so the whole option counts here and errs on the cold side.
WEIGHT_OPTIONS = frozenset({"checkpoint", "lora", "vram-budget", "ram-budget", "refiner-residency", "spill-dir", "quant"})
# Both generation_options() and the replay request open their LoRA list with this clearing entry
# (Tela empties the stack on lora=none); it names no weights and is dropped from the weights key.
LORA_RESET = "lora=none"


class EngineKey(NamedTuple):
    """The engine configuration of one worker job, see engine_configuration_key().

    kind is "generation", "pika", "still" or "replay". full is every option the worker hands to
    tela_open/tela_set except PER_RENDER_OPTIONS; EngineSession.configure() skips tela_set when it
    repeats, unless One Shot is on. weights is the WEIGHT_OPTIONS subset of full, which decides
    whether Tela keeps the DiT weights across a tela_set: the scalar options sorted by name, since
    Tela compares them field by field, then the lora= entries in order, since Tela compares the
    stacks index by index.
    """
    kind: str
    full: tuple
    weights: tuple


def model_file_stamps(options):
    """Size and modification time of the model files in options such as lora=D:/a.safetensors:1:fold."""
    stamps = {}
    for option in options:
        path = re.search(r"=(.+?\.(?:safetensors|sft))(?=:|$)", option, re.IGNORECASE)
        if path:
            with suppress(OSError):
                stat = os.stat(path[1])
                stamps[path[1]] = stat.st_size, stat.st_mtime_ns
    return stamps


def weights_key(options):
    scalars, loras = [], []
    for option in options:
        name = option.partition("=")[0]
        if name == "lora":
            if option != LORA_RESET:
                loras.append(option)
        elif name in WEIGHT_OPTIONS:
            scalars.append(option)
    return (*sorted(scalars), *loras)


def normalize_residency(policy):
    # API prompts saved before the two-option UI can still send the former default.
    if policy == "Follow Server Default":
        return AUTOMATIC
    if policy not in POLICIES:
        raise ValueError("Model Residency must be Automatic or Release After Run.")
    return policy


class WorkerUnavailable(RuntimeError):
    """The worker could not start, before any render was submitted."""


class RenderCancelled(RuntimeError):
    """Tela stopped the render as requested. The worker still holds its engine."""


def _gib(count):
    return f"{count / 2**30:.1f} GiB"


class ResidentWorker:
    def __init__(self, device):
        self.device = device
        self.state_lock = Condition()
        self.busy = False
        self.pending_stop = False
        self.stop_reason = "release requested"
        self.process = None
        # A parked engine has handed its VRAM back; a completed render loads it again. engine_key is the
        # configuration of the last successful job (see engine_configuration_key). Both decide whether the
        # next render may ask ComfyUI for the headroom only instead of the whole budget.
        self.released = False
        self.engine_key = None
        self.model_files = {}
        # Read by Check Runtime. "last_yield" is the latest reaction to a ComfyUI memory request.
        self.stats = {"parks": 0, "closes": 0, "last_yield": None, "last_close": None}

    def _note_yield(self, action, reason, seconds):
        with self.state_lock:
            self.stats["last_yield"] = {"action": action, "reason": reason, "seconds": seconds, "at": time()}

    def _start(self, command, env, key):
        from .backend import _terminate_process_tree

        self.directory = None
        self.job_close = None
        self.key = key
        self.released = False
        self.engine_key = None
        self.model_files = {}
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        try:
            self.directory = tempfile.TemporaryDirectory(prefix="mie-tela-worker-")
            path = Path(self.directory.name)
            self.response = path / "response.json"
            self.cancel_request = path / "cancel"
            self.log_path = path / "worker.log"
            self.log_offset = 0
            with self.log_path.open("wb") as log:
                self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                                                encoding="utf-8", env=env, cwd=path, **flags)
            self.job_close = attach_windows_job(self.process)
        except OSError as error:
            if self.process is not None:
                _terminate_process_tree(self.process)
            self.process = None
            if self.directory is not None:
                with suppress(OSError):
                    self.directory.cleanup()
            raise WorkerUnavailable(str(error)) from error
        logger.info("[Mie-Tela] Started worker pid=%s device=%s", self.process.pid, self.device)

    def _send(self, operation, **payload):
        self.response.unlink(missing_ok=True)
        message = dict(operation=operation, response=str(self.response), **payload)
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def _wait(self, tick, deadline=None):
        while True:
            tick()
            if self.response.is_file():
                try:
                    answer = self.response.read_text(encoding="utf-8")
                except PermissionError:
                    # Windows cannot open the file until the worker has finished renaming it.
                    sleep(0.05)
                    answer = self.response.read_text(encoding="utf-8")
                result = json.loads(answer)
                if not result["ok"]:
                    raise (RenderCancelled if result.get("cancelled") else RuntimeError)(result["message"])
                return
            if self.process.poll() is not None:
                raise RuntimeError(f"Tela worker exited with status {self.process.returncode}.")
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError("Tela did not acknowledge VRAM release.")
            sleep(0.10)

    def _stop_render(self, check_interrupted, engine_key):
        """Cancel the submitted render. False when the worker has to be closed instead.

        A second Cancel raises from check_interrupted. It ends the wait, and run() closes the worker.
        """
        started = monotonic()
        try:
            self.cancel_request.touch()
            self._wait(check_interrupted, started + CANCEL_TIMEOUT)
        except RenderCancelled:
            pass
        except Exception as error:
            reason = "Tela is still busy" if isinstance(error, TimeoutError) else error
            logger.info("[Mie-Tela] Closing the worker %.1f s after Cancel: %s", monotonic() - started, reason)
            return False
        # Tela applied the options of this job and, except with One Shot on, loaded its weights before it stopped.
        self.released, self.engine_key = False, engine_key
        logger.info("[Mie-Tela] Cancelled the render in %.1f s. Worker pid=%s keeps its engine.",
                    monotonic() - started, self.process.pid)
        return True

    def _copy_log(self, target):
        with self.log_path.open("rb") as source:
            source.seek(self.log_offset)
            chunk = source.read()
            self.log_offset = source.tell()
        target.write(chunk)
        target.flush()

    def _close(self, reason="worker reset", grace=3):
        from .backend import _terminate_process_tree

        if self.process is None:
            return
        process = self.process
        try:
            if process.poll() is None:
                try:
                    self._send("stop")
                    process.wait(timeout=grace)
                except (OSError, subprocess.TimeoutExpired):
                    if self.job_close is None:
                        _terminate_process_tree(process)
            if self.job_close is not None:
                self.job_close()
                self.job_close = None
            if process.poll() is None:
                _terminate_process_tree(process)
            with suppress(OSError):
                process.stdin.close()
            logger.info("[Mie-Tela] Released worker pid=%s device=%s (%s)", process.pid, self.device, reason)
        finally:
            self.process = None
            self.released = False
            self.engine_key = None
            with self.state_lock:
                self.stats["closes"] += 1
                self.stats["last_close"] = {"reason": reason, "at": time()}
            try:
                self.directory.cleanup()
            except OSError:
                logger.debug("Could not remove Tela worker directory", exc_info=True)

    def _claim(self, *, wait):
        with self.state_lock:
            if not wait and self.busy:
                return False
            self.state_lock.wait_for(lambda: not self.busy)
            self.busy = True
            return True

    def _finish(self):
        with self.state_lock:
            if not self.pending_stop:
                self.busy = False
                self.state_lock.notify_all()
                return
            reason = self.stop_reason
        try:
            self._close(reason)
        finally:
            with self.state_lock:
                self.pending_stop = False
                self.busy = False
                self.state_lock.notify_all()

    def request_stop(self, reason="release requested"):
        with self.state_lock:
            self.pending_stop = True
            self.stop_reason = reason
            if self.busy:
                return
            self.busy = True
        self._finish()

    def release_for_pressure(self, free_bytes, required, *, close=False):
        """React to a ComfyUI free_memory() call on this device while the worker is idle.

        Parking sends tela_free_vram() through the worker: the engine evicts its VRAM but the
        process and the engine stay alive, so the next render reloads instead of restarting.
        Any real shortfall parks, whatever its size, as in 0.24.8: a small request that ComfyUI
        could not satisfy itself would otherwise leave the calling node to run out of memory.
        The worker is closed only when ComfyUI asks for everything ("ComfyUI asked to unload all
        models"), when the parked engine still leaves ComfyUI short ("still short after park"),
        when Tela does not answer within PARK_TIMEOUT seconds ("park timed out after 15.0 s"), or
        when the park itself fails, for example because the worker exited: the close reason is
        then "park failed" and the yield reason "park failed: <message>" keeps Tela's message.
        """
        if not self._claim(wait=False):
            return
        started = monotonic()
        try:
            if self.process is None:
                return
            if close:
                self._close("ComfyUI asked to unload all models")
                return
            before = free_bytes()
            if before >= required:
                return
            pid = self.process.pid
            request = f"{_gib(required)} requested, {_gib(before)} free"
            logger.info("[Mie-Tela] Parking worker pid=%s: %.0f MiB free, %.0f MiB required",
                        pid, before / 2**20, required / 2**20)
            self._send("park")
            # From here on the engine no longer holds its weights, even if the acknowledgement is late.
            self.released = True
            self._wait(lambda: None, monotonic() + PARK_TIMEOUT)
            after = free_bytes()
            elapsed = monotonic() - started
            retained = after >= required
            logger.info("[Mie-Tela] Parked worker pid=%s in %.2fs: %.0f MiB free, %s",
                        pid, elapsed, after / 2**20,
                        "retaining worker" if retained else "still short, closing worker")
            with self.state_lock:
                self.stats["parks"] += 1
            self._note_yield("parked" if retained else "closed", request, elapsed)
            if not retained:
                self._close("still short after park")
        except (RuntimeError, OSError, ValueError) as error:
            elapsed = monotonic() - started
            logger.warning("[Mie-Tela] Could not park Tela after %.2fs; closing worker", elapsed, exc_info=True)
            if isinstance(error, TimeoutError):
                reason = f"park timed out after {PARK_TIMEOUT:.1f} s"
            else:
                reason = f"park failed: {error}"
            self._note_yield("closed", reason, elapsed)
            self._close(reason if isinstance(error, TimeoutError) else "park failed")
        finally:
            self._finish()

    def is_warm(self, engine_key):
        """True when the live engine still holds the weights the job with this EngineKey needs.

        A parked engine, a fresh process, a failed job or an unknown key never count, nor does a last
        job with One Shot on: Tela may have dropped its weights for the decode. Otherwise the same
        engine options apart from the per-render inputs keep everything loaded. The refine pass of
        a two-stage sampler, a replay job, is warm on any job with the same checkpoint, LoRAs and
        budgets as well: Tela keeps the DiT weights across that tela_set (needs_weight_reload() in
        pipeline.cpp ignores the codec and sampling options that differ) and the replay does not
        use the text encoder and VAEs it resets. The other direction is cold: a generation, still
        or legacy job after a replay has to load those codecs again, so ComfyUI must free the whole
        budget.
        """
        if (self.process is None or self.process.poll() is not None or self.released
                or engine_key is None or self.engine_key is None or ONE_SHOT in self.engine_key.full):
            return False
        if engine_key.full == self.engine_key.full:
            return True
        return engine_key.kind == "replay" and engine_key.weights == self.engine_key.weights

    def run(self, command, config, output, check_interrupted, description, *, key, env,
            prepare, release, progress_file, preview_file, on_progress, on_media, engine_key=None, cancellable=False):
        from .backend import _emit_tela_summary, _read_live_preview, _read_progress

        self._claim(wait=True)
        log_path = output.with_suffix(".log")
        idle = True
        try:
            check_interrupted()
            files = model_file_stamps(engine_key.full) if engine_key is not None else {}
            if self.process is not None:
                if self.process.poll() is not None:
                    self._close("worker exited")
                elif self.key != key:
                    self._close("runtime or media tools changed")
                elif any(self.model_files.get(path, stamp) != stamp for path, stamp in files.items()):
                    # Tela compares paths, not contents. The open engine would keep the old weights.
                    self._close("a model file was replaced")
            # The previous call may have handed the GPU back to a ComfyUI encoder.
            # Hold the busy claim so our own pressure hook cannot evict this worker.
            # A warm worker already holds its weights, which cudaMemGetInfo() does not count as
            # free, so the handoff only needs to make room for the headroom then.
            prepare(resident_warm=self.is_warm(engine_key))
            if self.process is None:
                self._start(command, env, key)

            with log_path.open("wb") as log:
                last_progress = None
                sequence = 0

                def update():
                    nonlocal last_progress, sequence
                    check_interrupted()
                    self._copy_log(log)
                    last_progress = _read_progress(progress_file, last_progress, on_progress)
                    sequence = _read_live_preview(preview_file, sequence, last_progress, on_progress, on_media)

                message = dict(config=str(config), output=str(output), device=self.device.index or 0)
                if cancellable:
                    self.cancel_request.unlink(missing_ok=True)
                    message["cancel"] = str(self.cancel_request)
                self.model_files.update(files)
                self._send("render", **message)
                idle = False
                try:
                    self._wait(update)
                except (RuntimeError, OSError):
                    raise
                except BaseException:
                    idle = cancellable and self._stop_render(check_interrupted, engine_key)
                    raise
                finally:
                    self._copy_log(log)
            if not output.is_file() or not output.stat().st_size:
                raise RuntimeError(f"Tela did not produce {description}.")
            # The engine now holds this configuration's weights until the next park or close.
            self.released = False
            self.engine_key = engine_key
        except (RuntimeError, OSError) as error:
            if isinstance(error, WorkerUnavailable):
                raise
            if self.process is not None:
                self._close("render failed")
            raise RuntimeError(f"Tela failed to produce {description}. Log: {log_path}\n{error}") from error
        except BaseException:
            # An idle worker keeps its engine: the render was not sent yet, or Tela has stopped it.
            # A busy one reads "stop" only after its render, so there is nothing to wait for.
            if not idle:
                self._close("interrupted", grace=0)
            raise
        finally:
            _emit_tela_summary(log_path)
            if release:
                with self.state_lock:
                    self.pending_stop = True
                    self.stop_reason = "Release After Run"
            self._finish()


_workers = {}
_workers_lock = Lock()
_memory_hook_active = False


def release_all_workers(reason="release requested"):
    with _workers_lock:
        workers = tuple(_workers.values())
    for worker in workers:
        worker.request_stop(reason)


atexit.register(release_all_workers)


def _plural(count, noun):
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _age(seconds):
    return f"{seconds / 60:.0f} min ago" if seconds >= 60 else f"{seconds:.0f} s ago"


def worker_statistics():
    """Read-only park and close counters per device, oldest device first."""
    with _workers_lock:
        workers = sorted(_workers.items(), key=lambda item: str(item[0]))
    report = []
    for device, worker in workers:
        with worker.state_lock:
            stats = dict(worker.stats)
        process = worker.process
        report.append({"device": str(device), "running": process is not None and process.poll() is None, **stats})
    return report


def describe_worker_statistics(now=None):
    """One status line for Check Runtime. Counters cover this ComfyUI session."""
    report = worker_statistics()
    if not report:
        return "Resident workers: none started in this ComfyUI session."
    now = time() if now is None else now
    parts = []
    for item in report:
        text = (f"{item['device']} {'running' if item['running'] else 'stopped'} · {_plural(item['parks'], 'park')} · "
                f"{_plural(item['closes'], 'close')}")
        last = item["last_yield"]
        if last is not None:
            action = {"parked": f"parked in {last['seconds']:.1f} s", "closed": f"closed after {last['seconds']:.1f} s"}
            text += f" · last: {action.get(last['action'], last['action'])} ({last['reason']}) {_age(now - last['at'])}"
        if item["last_close"] is not None:
            text += f" · last close: {item['last_close']['reason']}"
        parts.append(text)
    return "Resident workers: " + "; ".join(parts)


def install_memory_hook(model_management):
    global _memory_hook_active

    original = getattr(model_management, "free_memory", None)
    if getattr(original, "_mie_tela_memory_hook", False):
        _memory_hook_active = True
        return
    try:
        params = tuple(signature(original).parameters.values())
    except (TypeError, ValueError):
        params = ()
    # Only these two arguments are interpreted here. Forward all other arguments unchanged.
    positional = (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
    if (tuple(p.name for p in params[:2]) != ("memory_required", "device")
            or any(p.kind not in positional or p.default is not Parameter.empty for p in params[:2])):
        _memory_hook_active = False
        logger.info("[Mie-Tela] Unrecognized ComfyUI memory manager; using one-shot workers.")
        return

    @wraps(original)
    def free_memory(memory_required, device, *args, **kwargs):
        result = original(memory_required, device, *args, **kwargs)
        if getattr(device, "type", None) == "cuda" and device.index is None:
            device = model_management.get_torch_device()
        with _workers_lock:
            worker = _workers.get(device)
        if worker is not None:
            worker.release_for_pressure(lambda: model_management.get_free_memory(device), memory_required,
                                        close=memory_required >= 1e29)
        return result

    free_memory._mie_tela_memory_hook = True
    model_management.free_memory = free_memory
    _memory_hook_active = True


def register_lifecycle(server):
    import asyncio
    from aiohttp import web
    from comfy import model_management

    app = getattr(server, "app", None)
    if app is None or app.frozen or app.middlewares.frozen or getattr(server, "_mie_tela_lifecycle", False):
        return

    @web.middleware
    async def free_tela(request, handler):
        response = await handler(request)
        if request.method == "POST" and request.path in ("/free", "/api/free") and response.status == 200:
            try:
                payload = await request.json()
            except (ValueError, TypeError, OSError):
                return response
            if isinstance(payload, dict) and (payload.get("unload_models") or payload.get("free_memory")):
                await asyncio.to_thread(release_all_workers, "ComfyUI asked to unload models")
        return response

    async def stop(_app):
        await asyncio.to_thread(release_all_workers, "ComfyUI shutdown")

    app.middlewares.append(free_tela)
    app.on_shutdown.append(stop)
    server._mie_tela_lifecycle = True
    install_memory_hook(model_management)


def residency_fallback_reason(version, abi, device):
    """An empty reason means Automatic can try to reuse a worker, not that weights are loaded."""
    if sys.platform not in ("win32", "linux"):
        return "unsupported platform"
    if "resident" not in runtime_features(version, abi):
        return "unsupported Tela version or ABI"
    if not _memory_hook_active:
        return "ComfyUI memory hook unavailable"
    if device is None:
        return "ComfyUI device unavailable"
    if getattr(device, "type", None) != "cuda":
        return "ComfyUI is not using CUDA"
    return ""


def engine_configuration_key(config, abi):
    """The EngineKey of the options the worker will hand to tela_open/tela_set for this job, or None when unknown.

    Mirrors latent_worker.render() and replay(): EngineSession.configure() reuses the engine without a
    tela_set when the whole option list repeats. Prompt, seed, size and reference pictures travel in
    the native inputs and are not part of it. PER_RENDER_OPTIONS are dropped so consecutive renders
    of one model configuration compare equal even though their input files differ. The kind and the
    weights subset let ResidentWorker.is_warm() recognise the refine pass of a two-stage sampler.
    """
    from .latent_worker import generation_options, is_still, pika_options, still_options

    try:
        job = json.loads(Path(config).read_text(encoding="utf-8"))
        if "request" in job:
            kind, options = "replay", job["options"]
        elif is_still(job):
            kind, options = "still", still_options(job, abi)
        elif "sampler" in job:
            kind, options = "generation", generation_options(job, abi)
        else:
            kind, options = "pika", pika_options(job, abi)
        full = tuple(option for option in options if option.partition("=")[0] not in PER_RENDER_OPTIONS)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return EngineKey(kind, full, weights_key(full))


def try_resident_task(executable, library, config, output, model_management, description, *,
                      residency_policy=AUTOMATIC, progress_file=None, preview_file=None, on_progress=None, on_media=None,
                      vram_budget=None, keep_comfy_models=False):
    from .backend import manual_runtime_identity, prepare_vram_for_subprocess, tela_subprocess_env

    worker_script = str(Path(__file__).with_name("latent_worker.py"))
    env = tela_subprocess_env(executable, library=library)
    # A running worker cannot inherit newly installed media tools.
    media_key = tuple((env or {}).get(k) for k in ("TELA_FFMPEG", "TELA_FFPROBE", "PATH"))
    check = model_management.throw_exception_if_processing_interrupted
    residency_policy = normalize_residency(residency_policy)

    def prepare(resident_warm=False):
        prepare_vram_for_subprocess(model_management, device=device, vram_budget=vram_budget,
                                    keep_comfy_models=keep_comfy_models, resident_warm=resident_warm)

    if _memory_hook_active and sys.platform in ("win32", "linux"):
        device = model_management.get_torch_device()
        stat = executable.stat()
        identity = manual_runtime_identity(executable, stat.st_mtime_ns, stat.st_size)
        if not residency_fallback_reason(*identity, device):
            with _workers_lock:
                resident = _workers.get(device)
                if resident is None and residency_policy == AUTOMATIC:
                    resident = _workers[device] = ResidentWorker(device)
            if resident is not None:
                try:
                    resident.run([sys.executable, worker_script, "--worker"], config, output, check, description,
                                 key=(library, library.stat().st_mtime_ns, media_key), env=env, prepare=prepare,
                                 release=residency_policy == RELEASE_AFTER_RUN, progress_file=progress_file,
                                 preview_file=preview_file, on_progress=on_progress, on_media=on_media,
                                 engine_key=engine_configuration_key(config, identity[1]),
                                 cancellable="cancel" in runtime_features(*identity)
                                 and residency_policy == AUTOMATIC)
                except WorkerUnavailable as error:
                    logger.warning("[Mie-Tela] Could not start a persistent worker; using one-shot execution: %s", error)
                else:
                    return True
        # When switching to an older runtime, free any idle worker on this device first.
        else:
            with _workers_lock:
                resident = _workers.get(device)
            if resident is not None:
                resident.request_stop("runtime without residency support")

    return False
