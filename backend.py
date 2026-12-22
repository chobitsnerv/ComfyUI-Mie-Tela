"""Build and execute an isolated Tela CLI render."""
from collections import deque
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from base64 import b64decode
from dataclasses import dataclass, replace
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import gc
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
from threading import Lock
from time import monotonic, sleep, time
from uuid import uuid4

from .install import approved_runtime_releases, load_runtime_release, managed_runtime, manual_executable, runtime_catalog
from .latent_worker import SUPPORTED_ABI_TEXT, SUPPORTED_H3_ABIS, encode_preview
from .lora_modes import lora_arguments
from .media_tools import media_env, media_status


logger = logging.getLogger(__name__)

H3_FPS = 24
MAX_REFERENCE_IMAGES = 9
MIN_GUIDE_FRAMES = 5
TELA_SUMMARY_PREFIXES = (
    "render_settings ", "context_window ", "context_window_prompts ", "spectral ", "refvsr ", "inpaint ",
    "step_cache mode=liteca ", "latent_upscaler auto-detected TaoMate-RefVSR ",
    "dit_load ", "dit_stream ", "stages ", "decode video_vae:", "render ·", "[tela:perf]",
)


def validate_guide_frames(frame_count: int) -> None:
    if frame_count < MIN_GUIDE_FRAMES:
        raise ValueError(f"The Tela reference video needs at least {MIN_GUIDE_FRAMES} frames at {H3_FPS} fps.")


def reference_frame_indices(frame_count: int, source_fps: float) -> list[int]:
    if frame_count < 1 or not math.isfinite(source_fps) or source_fps <= 0:
        raise ValueError("The Tela reference video needs frames and a positive frame rate.")
    output_count = max(1, round(frame_count * H3_FPS / source_fps))
    return [min(int(index * source_fps / H3_FPS), frame_count - 1) for index in range(output_count)]


def create_task_subdirectory(root: Path, prefix: str) -> Path:
    # On Windows mkdtemp may retry a real ACL denial as if it were a name collision.
    directory = root / f"{prefix}{uuid4().hex[:16]}"
    directory.mkdir(mode=0o700)
    return directory


def allocate_task_directory(prefix: str, temporary: str | Path, output: str | Path) -> Path:
    errors = []
    for root in (Path(temporary), Path(output) / "_mie_tela_temp"):
        try:
            root.mkdir(parents=True, exist_ok=True)
            return create_task_subdirectory(root.absolute(), prefix)
        except OSError as error:
            errors.append(f"{root}: {error}")
    raise OSError("Could not create a Tela task directory. " + " | ".join(errors))


def allocate_comfy_task_directory(prefix: str) -> Path:
    import folder_paths

    return allocate_task_directory(prefix, folder_paths.get_temp_directory(), folder_paths.get_output_directory())


@contextmanager
def temporary_inputs(prefix: str, *, parent: Path | None = None):
    work = allocate_comfy_task_directory(prefix) if parent is None else create_task_subdirectory(parent, prefix)
    try:
        yield work
    finally:
        # Windows descendants can briefly hold their working directory after taskkill returns.
        for delay in (0.05, 0.1, 0.2, 0.4, 0.8, None):
            try:
                shutil.rmtree(work)
                break
            except FileNotFoundError:
                break
            except OSError as error:
                if delay is None or getattr(error, "winerror", None) not in (5, 32):
                    logger.warning("Could not remove Tela input directory %s: %s", work, error)
                    break
                sleep(delay)


# Tela treats an explicit --vram-budget as the cap of its own planner and already subtracts a CUDA
# context allowance of about 450 MiB plus a 128–512 MiB safety margin from it (native/src/models/
# common/vram.h). The headroom below covers what that planner does not track: cuBLAS/cuDNN
# workspaces, allocator rounding and the frame handoff buffers of the worker. A larger value only
# unloads more ComfyUI models; a smaller one risks a Tela out-of-memory error instead.
VRAM_BUDGET_HEADROOM = 2 * 2**30
# The spellings the plugin's own budget controls produce (the VRAM Budget combo entries and the custom
# budgets _memory_size() accepts, such as 8gb, 7230mb or 6gib) plus decimal amounts such as 7.5gb: an
# amount directly followed by gib/gb/mib/mb in any letter case, no surrounding whitespace, no bare g/m.
# This is a subset of Tela's syntax (native/src/core/parse.h budget_bytes also takes .5gb or 1e3mb,
# which never reach this function). auto, blank and anything else mean auto here.
_VRAM_BUDGET = re.compile(r"([0-9]+(?:\.[0-9]+)?)(gib|gb|mib|mb)", re.IGNORECASE)
_keep_models_warned = False


def vram_budget_bytes(vram_budget) -> int | None:
    """Bytes of an explicit Tela budget such as 8gb, 7.5gb or 7230mb. None for auto, blank or unparsed text."""
    if not isinstance(vram_budget, str):
        return None
    match = _VRAM_BUDGET.fullmatch(vram_budget)
    if match is None:
        return None
    return int(float(match[1]) * (2**30 if match[2].lower().startswith("g") else 2**20)) or None


def _warn_keep_without_budget(vram_budget):
    global _keep_models_warned

    if not _keep_models_warned:
        _keep_models_warned = True
        logger.warning("[Mie-Tela] Keep ComfyUI Models needs an explicit VRAM Budget (got %r); unloading all ComfyUI models.",
                       vram_budget)


def prepare_vram_for_subprocess(model_management, *, device=None, vram_budget=None, keep_comfy_models=False,
                                resident_warm=False) -> None:
    """Make room for a Tela job. Pass device for a resident worker so other GPUs are left alone.

    By default every ComfyUI model is unloaded, as before. With keep_comfy_models and an explicit
    vram_budget, ComfyUI is asked only for the budget plus VRAM_BUDGET_HEADROOM, so models that
    still fit stay loaded for the steps after Tela. An auto budget keeps the full unload and logs
    once that the switch is ignored. resident_warm says the resident worker still holds the weights
    this job needs (residency.ResidentWorker.is_warm: the same engine options apart from the
    per-render inputs, or the refine pass of a two-stage sampler on the same checkpoint, LoRAs and
    budgets): cudaMemGetInfo() does not count them as free, so only the headroom is requested then.
    After a park, a checkpoint, LoRA or budget change, or a generation that follows a refine pass,
    the whole budget is requested again.
    """
    model_management.throw_exception_if_processing_interrupted()
    if device is not None:
        loaded = getattr(model_management, "loaded_models", None)
        if callable(loaded) and not loaded():
            # Consecutive native steps have no ComfyUI models to unload.
            model_management.soft_empty_cache()
            return
    budget = vram_budget_bytes(vram_budget) if keep_comfy_models else None
    if keep_comfy_models and budget is None:
        _warn_keep_without_budget(vram_budget)
    gc.collect()
    if budget is not None:
        target = model_management.get_torch_device() if device is None else device
        if resident_warm:
            required = VRAM_BUDGET_HEADROOM
            logger.info("[Mie-Tela] Resident worker already holds its %s budget: asking for %.1f GiB of headroom on %s",
                        vram_budget, required / 2**30, target)
        else:
            required = budget + VRAM_BUDGET_HEADROOM
            logger.info("[Mie-Tela] Keeping ComfyUI models that fit: asking for %.1f GiB on %s (%s budget + %.1f GiB headroom)",
                        required / 2**30, target, vram_budget, VRAM_BUDGET_HEADROOM / 2**30)
        model_management.free_memory(required, target)
    elif device is None:
        model_management.unload_all_models()
    else:
        # As in ComfyUI's unload_all_models(), but leave other GPUs alone.
        model_management.free_memory(1e30, device)
    gc.collect()
    model_management.soft_empty_cache()


# ---- Out-of-memory retry ------------------------------------------------------------------------
MEMORY_RETRY_STEP = 512 * 2**20
MEMORY_RETRY_FLOOR = 2 * 2**30
LOG_TAIL_BYTES = 24 * 1024
# Tela's VRAM report (native/src/core/check.cpp format_oom) and the CUDA names of the same condition.
_VRAM_EXHAUSTED = re.compile(r"\bout of memory\b|CUDA_ERROR_OUT_OF_MEMORY|cudaErrorMemoryAllocation", re.IGNORECASE)
# Tela's host checks (native/src/core/os/mem.cpp require_host_ram, VirtualAlloc and mmap failures) and the
# allocation errors of the C++ and Python runtimes.
_RAM_EXHAUSTED = re.compile(r"GiB host RAM, but only|\b(?:VirtualAlloc|mmap) of \d+ bytes failed|\bbad allocation\b"
                            r"|\bbad_alloc\b|\bMemoryError\b|Cannot allocate memory|\[Errno 12\]")
# A tighter plan does not help these: broken pipes, encoder failures, and budgets Tela already found too small.
_NO_MEMORY_RETRY = re.compile(r"Broken pipe|usable VRAM budget|exceeds budget", re.IGNORECASE)
# Nor these, wherever they appear in the log: the disk, not the memory, ran out.
_DISK_TROUBLE = re.compile(r"No space left|disk full|insufficient free space|SpillSession", re.IGNORECASE)


@dataclass(frozen=True)
class MemoryPlan:
    """The memory choices of one Tela attempt. A retry after running out of memory gets a tighter plan."""
    vram_budget: str = "auto"
    preload_codecs: str = "default"
    live_preview: bool = False
    keep_comfy_models: bool = False

    @classmethod
    def from_settings(cls, settings, vram_budget=None):
        """The plan a settings chain (Tela Runtime Settings and friends) expresses for a job."""
        settings = settings or {}
        return cls(vram_budget=str(vram_budget or settings.get("vram_budget") or "auto"),
                   preload_codecs=str(settings.get("preload_codecs") or "default"),
                   live_preview=bool(settings.get("live_preview")),
                   keep_comfy_models=settings.get("keep_comfy_models") is True)

    def settings_for(self, settings):
        """A copy of settings carrying this plan; keys the chain never set stay absent unless the plan turns them on."""
        planned = dict(settings or {})
        for key, value, default in (("live_preview", self.live_preview, False),
                                    ("preload_codecs", self.preload_codecs, "default"),
                                    ("keep_comfy_models", self.keep_comfy_models, False)):
            if key in planned or value != default:
                planned[key] = value
        return planned

    def describe(self) -> str:
        return (f"vram-budget={self.vram_budget or 'auto'}, preload-codecs={self.preload_codecs}, "
                f"preview={'on' if self.live_preview else 'off'}, "
                f"keep-comfy-models={'on' if self.keep_comfy_models else 'off'}")


def memory_budget_text(byte_count) -> str:
    """A budget Tela's parser accepts (see vram_budget_bytes), in whole mebibytes."""
    return f"{max(1, int(byte_count) // 2**20)}mb"


def read_log_tail(log_path, limit: int = LOG_TAIL_BYTES) -> str:
    """The last bytes of a process log, or an empty string when there is none."""
    if not log_path:
        return ""
    try:
        path = Path(log_path)
        with path.open("rb") as log:
            log.seek(max(0, path.stat().st_size - limit))
            return log.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def diagnose_memory_failure(message, log_tail="") -> str | None:
    """"vram" or "ram" when Tela or its worker ran out of that memory, else None.

    The exception text comes first; the end of the process log completes a worker failure whose
    message is just the engine's error. When both kinds appear, the later report wins.
    """
    message = message or ""
    log_tail = log_tail or ""
    if _NO_MEMORY_RETRY.search(message) or _DISK_TROUBLE.search(message) or _DISK_TROUBLE.search(log_tail):
        return None
    text = f"{message}\n{log_tail}"
    found = None
    for kind, pattern in (("vram", _VRAM_EXHAUSTED), ("ram", _RAM_EXHAUSTED)):
        for match in pattern.finditer(text):
            if found is None or match.start() > found[1]:
                found = (kind, match.start())
    return found[0] if found else None


def tighten_memory_plan(plan: MemoryPlan, kind: str, free_vram=None) -> MemoryPlan | None:
    """The plan for one retry after running out of `kind`, or None when nothing tighter is left to try.

    VRAM: an explicit budget loses MEMORY_RETRY_STEP; an auto budget becomes explicit from the VRAM
    left free once ComfyUI unloaded everything, less the same step; nothing below MEMORY_RETRY_FLOOR.
    Host RAM: Tela's --ram-budget caps Tela's own use (its error asks to raise it), so the retry only
    stops codec preloading. Both kinds drop live previews and the Keep ComfyUI Models switch.
    """
    tighter = replace(plan, live_preview=False, keep_comfy_models=False)
    if kind == "vram":
        base = vram_budget_bytes(plan.vram_budget)
        if base is None:
            base = free_vram
        if base is not None:
            budget = int(base) - MEMORY_RETRY_STEP
            if budget < MEMORY_RETRY_FLOOR:
                return None
            tighter = replace(tighter, vram_budget=memory_budget_text(budget))
    elif kind == "ram":
        tighter = replace(tighter, preload_codecs="off")
    else:
        return None
    return None if tighter == plan else tighter


def free_vram_bytes(model_management, device=None) -> int | None:
    """ComfyUI's view of the free VRAM on device, or None when it cannot tell."""
    try:
        target = device if device is not None else model_management.get_torch_device()
        free = model_management.get_free_memory(target)
        if isinstance(free, (tuple, list)):
            free = free[0] if free else None
        return int(free) if free and free > 0 else None
    except Exception:  # noqa: BLE001 - a diagnostic helper must never fail the render
        return None


def run_with_memory_retry(attempt, plan: MemoryPlan, *, enabled=True, model_management=None, device=None,
                          log_path=None, description="the Tela job"):
    """Run attempt(plan); after an out-of-memory failure run it once more with a tighter plan.

    attempt applies the plan to its own command or job file and raises RuntimeError on failure.
    log_path is the process log the attempts write: its tail completes a terse worker message, and
    the first attempt's log is kept beside it as *.attempt1.log.
    """
    try:
        return attempt(plan)
    except RuntimeError as error:
        if not enabled:
            raise
        kind = diagnose_memory_failure(str(error), read_log_tail(log_path))
        if kind is None:
            raise
        label = "VRAM" if kind == "vram" else "host RAM"
        free = None
        if kind == "vram" and model_management is not None:
            # The retry runs without ComfyUI models in any case; measure what that leaves free.
            prepare_vram_for_subprocess(model_management, device=device)
            free = free_vram_bytes(model_management, device)
        tighter = tighten_memory_plan(plan, kind, free)
        if tighter is None:
            logger.warning("[Mie-Tela] Tela ran out of %s rendering %s and nothing tighter is left to try (%s).",
                           label, description, plan.describe())
            raise
        _keep_first_attempt_log(log_path)
        message = (f"Tela ran out of {label} rendering {description}. Retrying once with {tighter.describe()}; "
                   f"the first attempt used {plan.describe()}.")
        record_engine_notice("warning", message, job=description, log_path=log_path, source="plugin")
        logger.warning("[Mie-Tela] %s", message)
    try:
        return attempt(tighter)
    except RuntimeError as again:
        raise RuntimeError(
            f"Mie-Tela retried once after Tela ran out of {label} ({plan.describe()} -> {tighter.describe()}). "
            "Lower the VRAM Budget, shorten the clip or reduce its size; Retry After Out Of Memory in "
            f"Tela Runtime Settings turns this retry off.\n{again}") from again


def _keep_first_attempt_log(log_path) -> None:
    if not log_path:
        return
    try:
        path = Path(log_path)
        if path.is_file():
            path.replace(path.with_name(f"{path.stem}.attempt1{path.suffix}"))
    except OSError:
        pass

# ---- Live child processes -----------------------------------------------------------------------
_active_processes = set()
_active_processes_lock = Lock()


def active_process_pids():
    """Process ids of the Tela subprocesses this ComfyUI session is running right now."""
    with _active_processes_lock:
        return set(_active_processes)


# ---- Resource observation -----------------------------------------------------------------------
RESOURCE_SAMPLE_INTERVAL = 0.5
RESOURCE_HISTORY_SIZE = 10
_resource_history = deque(maxlen=RESOURCE_HISTORY_SIZE)
_resource_lock = Lock()


def default_resource_probe(device=None):
    """(free VRAM bytes, free host RAM bytes) as the ComfyUI process sees them; None where unavailable."""
    vram = ram = None
    try:
        import torch

        if torch.cuda.is_available() and (device is None or getattr(device, "type", "cuda") == "cuda"):
            vram = int(torch.cuda.mem_get_info(device)[0] if device is not None else torch.cuda.mem_get_info()[0])
    except Exception:  # noqa: BLE001 - observation must never fail a render
        pass
    try:
        import psutil

        ram = int(psutil.virtual_memory().available)
    except Exception:  # noqa: BLE001
        pass
    return vram, ram


def progress_stage(progress_file) -> str:
    """The stage the worker last wrote to its progress file (encode, sample, decode, ...), else render."""
    if not progress_file:
        return "render"
    try:
        stage = json.loads(Path(progress_file).read_text(encoding="utf-8")).get("stage")
    except (OSError, ValueError, AttributeError):
        return "render"
    return stage if isinstance(stage, str) and stage else "render"


class ResourceSampler:
    """Free VRAM and host RAM while a Tela process runs, with the lowest value per progress stage.

    Both transports poll their process every 0.25 s; sample() rides on that poll and reads the probe
    at most every RESOURCE_SAMPLE_INTERVAL. A probe that never answers is given up after three tries.
    """

    def __init__(self, device=None, *, probe=None, clock=monotonic, interval=RESOURCE_SAMPLE_INTERVAL):
        self.device = device
        self.probe = probe or default_resource_probe
        self.clock = clock
        self.interval = interval
        self.minima = {}
        self.samples = 0
        self.empty_probes = 0
        self.last_sample = None
        self.started = clock()

    def sample(self, progress_file=None, *, force=False) -> bool:
        if self.empty_probes >= 3:
            return False
        now = self.clock()
        if not force and self.last_sample is not None and now - self.last_sample < self.interval:
            return False
        self.last_sample = now
        vram, ram = self.probe(self.device)
        if vram is None and ram is None:
            self.empty_probes += 1
            return False
        entry = self.minima.setdefault(progress_stage(progress_file), {"vram_free_min": None, "ram_free_min": None})
        for key, value in (("vram_free_min", vram), ("ram_free_min", ram)):
            if value is not None and (entry[key] is None or value < entry[key]):
                entry[key] = int(value)
        self.samples += 1
        return True

    def finish(self, description, log_path=None):
        """Record this render's minima, log them, and return the record; None when nothing was sampled."""
        if not self.samples:
            return None
        record = {"description": description, "finished": time(), "seconds": round(self.clock() - self.started, 1),
                  "samples": self.samples, "stages": self.minima, "tela_peak_vram_gib": tela_peak_vram(log_path)}
        for key in ("vram_free_min", "ram_free_min"):
            lowest = min(((entry[key], stage) for stage, entry in self.minima.items() if entry[key] is not None),
                         default=(None, None))
            record[key], record[key.replace("_free_min", "_min_stage")] = lowest
        with _resource_lock:
            _resource_history.append(record)
        logger.info("[Mie-Tela] Resource minima for %s: %s", description, describe_resource_record(record))
        return record


def tela_peak_vram(log_path):
    """Tela's own peak_vram from its [tela:perf] line, in GiB, when the log has one."""
    match = None
    for match in re.finditer(r"\bpeak_vram=([0-9]+(?:\.[0-9]+)?)GiB", read_log_tail(log_path)):
        pass
    return float(match[1]) if match else None


def describe_resource_record(record) -> str:
    gib = lambda value: f"{value / 2**30:.1f} GiB"  # noqa: E731
    parts = []
    if record.get("vram_free_min") is not None:
        parts.append(f"VRAM free {gib(record['vram_free_min'])} ({record['vram_min_stage']})")
    if record.get("ram_free_min") is not None:
        parts.append(f"host RAM free {gib(record['ram_free_min'])} ({record['ram_min_stage']})")
    if record.get("tela_peak_vram_gib") is not None:
        parts.append(f"Tela peak VRAM {record['tela_peak_vram_gib']:.1f} GiB")
    return " · ".join(parts) or "no samples"


def resource_history():
    with _resource_lock:
        return list(_resource_history)


def describe_resource_history(limit=3) -> str:
    """One status line for Check Runtime: the latest renders of this ComfyUI session, newest first."""
    records = resource_history()
    if not records:
        return "Recent renders: no resource samples in this ComfyUI session."
    return "Recent renders: " + "; ".join(f"{item['description']} · {describe_resource_record(item)}"
                                           for item in reversed(records[-limit:]))


# ---- Engine notices -----------------------------------------------------------------------------
ENGINE_NOTICE_LIMIT = 50
_engine_notices = deque(maxlen=ENGINE_NOTICE_LIMIT)
_engine_notice_lock = Lock()


def classify_engine_line(line: str):
    """Level of a Tela stderr line worth keeping: error, warning, performance, or None for the rest.

    Tela writes warnings as `tela: warning: <tag>: <text>` (v0.5.19 and v0.5.20 wrote the auto-windowing
    notice as `tela: context windowing enabled (...)`), GPU monitoring trouble as `[tela:warn] ...`,
    performance hints as `[tela:perf:warn] ...` and strict-mode failures as `[tela:perf:strict] ...`.
    """
    if "[tela:perf:strict]" in line:
        return "error"
    if line.startswith(("tela: warning:", "[tela:warn]", "tela: context windowing enabled")):
        return "warning"
    if line.startswith("[tela:perf:warn]"):
        return "performance"
    return None


def record_engine_notice(level, text, *, job=None, log_path=None, source="tela"):
    """Keep a notice for Check Runtime; warnings and errors are also pushed to the open ComfyUI page."""
    now = time()
    with _engine_notice_lock:
        for entry in _engine_notices:
            if entry["text"] == text and entry["level"] == level:
                entry.update(at=now, count=entry["count"] + 1, job=job or entry["job"],
                             log=str(log_path) if log_path else entry["log"])
                break
        else:
            entry = {"level": level, "text": text, "job": job, "source": source,
                     "log": str(log_path) if log_path else None, "at": now, "count": 1}
            _engine_notices.append(entry)
        snapshot = dict(entry)
    if level != "performance":
        _push_engine_notice(snapshot)
    return snapshot


def _push_engine_notice(entry):
    try:
        from server import PromptServer

        server = PromptServer.instance
    except (ImportError, AttributeError):
        return
    if server is None:
        return
    try:
        server.send_sync("mie_tela_engine_notice",
                         {key: entry[key] for key in ("level", "text", "job", "source", "count", "at")})
    except Exception as error:  # noqa: BLE001 - a closed page must not fail the render
        logger.debug("[Mie-Tela] Could not push an engine notice to the page: %s", error)


def engine_notices():
    with _engine_notice_lock:
        return [dict(entry) for entry in _engine_notices]


def describe_engine_notices(limit=5) -> str:
    """One status line for Check Runtime: the latest notices of this ComfyUI session, newest first."""
    notices = engine_notices()
    if not notices:
        return "Recent engine notices: none in this ComfyUI session."
    parts = []
    for item in reversed(notices[-limit:]):
        text = f"[{item['level']}] {item['text']}"
        if item["count"] > 1:
            text += f" (x{item['count']})"
        if item["job"]:
            text += f" · {item['job']}"
        parts.append(text)
    return "Recent engine notices: " + "; ".join(parts)



def memory_plan_from_command(command, *, keep_comfy_models=False) -> MemoryPlan:
    """The plan a `tela render` command already expresses."""
    def option(flag, default):
        if flag in command and command.index(flag) + 1 < len(command):
            return str(command[command.index(flag) + 1])
        return default

    preview = option("--preview", "off").lower()
    return MemoryPlan(vram_budget=option("--vram-budget", "auto") or "auto",
                      preload_codecs=option("--preload-codecs", "default") or "default",
                      live_preview=preview not in ("off", "none", "0"), keep_comfy_models=keep_comfy_models)


def apply_memory_plan(command, plan: MemoryPlan):
    """A copy of a `tela render` command with the plan's budget, codec preloading and preview switch."""
    command = list(command)

    def set_option(flag, value):
        if flag in command and command.index(flag) + 1 < len(command):
            command[command.index(flag) + 1] = value
        else:
            at = command.index("-o") if "-o" in command else len(command)
            command[at:at] = [flag, value]

    if plan.vram_budget and plan.vram_budget != "auto":
        set_option("--vram-budget", plan.vram_budget)
    if plan.preload_codecs != "default":
        set_option("--preload-codecs", plan.preload_codecs)
    if not plan.live_preview and "--preview" in command:
        set_option("--preview", "off")
    return command


def make_comfy_progress_callback(ignore_preview_limit=False):
    try:
        from comfy_api.latest import ComfyAPISync
        api = ComfyAPISync()
    except Exception:
        return None

    warned = False

    def report(value: int, total: int, *, image=None) -> None:
        nonlocal warned
        try:
            if image is None:
                api.execution.set_progress(value, total)
            elif ignore_preview_limit:
                api.execution.set_progress(value, total, preview_image=image, ignore_size_limit=True)
            else:
                api.execution.set_progress(value, total, preview_image=image)
        except Exception as error:
            if image is not None and not warned:
                logger.warning("ComfyUI could not display the Tela live preview: %s", error)
                warned = True

    return report


class PreviewMedia:
    """Show animation or CPU-decoded TAEH3 previews on the submitting client."""

    def __init__(self, settings, tiny_vae_path=None):
        self.settings = settings
        self.tiny_vae_path = tiny_vae_path
        self.model = None
        self.executor = None
        self.pending = None
        self.lock = Lock()
        self.closed = False
        self.sender = None
        try:
            from comfy_execution.utils import get_executing_context
            from server import PromptServer

            server = PromptServer.instance
            context = get_executing_context()
            if context is not None and server is not None and server.client_id:
                client_id = server.client_id

                def sender(data, mime):
                    server.send_sync("mie_tela_live_preview", {
                        "node_id": context.node_id, "prompt_id": context.prompt_id, "mime": mime, "data": data,
                    }, client_id)

                self.sender = sender
        except (ImportError, AttributeError):
            pass

    def show(self, packet):
        if self.sender is None:
            return False
        if "latent" in packet:
            if self.tiny_vae_path is None:
                self.sender(packet["jpeg"], "image/jpeg")
                return True
            if self.pending is None or self.pending.done():
                if self.executor is None:
                    self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tela-preview")
                self.pending = self.executor.submit(self._show_tiny, packet)
            return True
        if "webp" in packet:
            self.sender(packet["webp"], "image/webp")
            return True
        return False

    def _show_tiny(self, packet):
        try:
            images = self._decode_tiny(packet["latent"])
            data = encode_preview(images, self.settings["fps"])
            mime = "image/webp" if len(images) > 1 else "image/jpeg"
        except Exception as error:
            logger.warning("Tela could not decode a TAEH3 preview; using Latent2RGB: %s", error)
            self.tiny_vae_path = None
            data, mime = packet["jpeg"], "image/jpeg"
        with self.lock:
            if not self.closed:
                self.sender(data, mime)

    def _decode_tiny(self, packed):
        import numpy as np
        from PIL import Image
        import torch
        from comfy.taesd.taehv import TAEHV, apply_model_with_memblocks
        from comfy.utils import load_torch_file

        if self.model is None:
            weights = load_torch_file(str(self.tiny_vae_path), safe_load=True)
            model = TAEHV(latent_channels=24, show_progress_bar=False)
            model.load_state_dict(weights)
            del model.encoder
            self.model = model.eval()
        latent = torch.from_numpy(np.frombuffer(b64decode(packed["data"]), dtype="<f2")
                                  .astype(np.float32).reshape(packed["shape"]))
        height, width = latent.shape[-2:]
        scale = min(1, self.settings["size"] / (16 * max(height, width)))
        with torch.inference_mode():
            if scale < 1:
                latent = torch.nn.functional.interpolate(latent, size=(max(1, round(height * scale)),
                                                                       max(1, round(width * scale))),
                                                         mode="bilinear", align_corners=False)
            frames = apply_model_with_memblocks(self.model.decoder, latent.unsqueeze(0), False, False,
                                                output_device=torch.device("cpu"), patch_size=self.model.patch_size,
                                                decode=True)[0, self.model.frames_to_trim:]
            count = min(self.settings["frames"], len(frames))
            indices = torch.linspace(0, len(frames) - 1, count).round().long()
            frames = (frames[indices].movedim(1, -1).clamp(0, 1) * 255).byte().numpy()
        images = [Image.fromarray(frame) for frame in frames]
        for image in images:
            image.thumbnail((self.settings["size"],) * 2)
        return images

    def close(self):
        with self.lock:
            self.closed = True
        if self.executor is not None:
            self.executor.shutdown(wait=False, cancel_futures=True)


@dataclass(frozen=True)
class Weights:
    checkpoint: Path
    text_encoder: Path
    video_vae: Path
    audio_vae: Path
    lora: Path | None = None


@dataclass(frozen=True)
class LoRA:
    path: Path
    strength: float
    mode: str = "branch"

    def argument(self) -> str:
        return f"{self.path}:{self.strength:g}:{self.mode}"


def _shared_runtime_root() -> Path | None:
    """Locate the shared Tela runtime root (TELA_HOME, else <models>/../tela-runtime)."""
    import folder_paths

    configured = os.environ.get("TELA_HOME")
    candidates = []
    if configured:
        candidates.append(Path(configured).expanduser())
    # Model folders may be junctions (models_dir can point elsewhere), so
    # probe every registered category root instead of trusting models_dir.
    for category in ("diffusion_models", "unet", "vae", "loras"):
        try:
            for folder in folder_paths.get_folder_paths(category):
                candidate = Path(folder)
                candidates.append(candidate.parent.parent / "tela-runtime")
                candidates.append(candidate.parent / "tela-runtime")
        except Exception:
            continue
    try:
        candidates.append(Path(folder_paths.models_dir).parent / "tela-runtime")
    except Exception:
        pass
    for candidate in candidates:
        if (candidate / "active.json").is_file():
            return candidate
    return None


def _shared_executable(root: Path, name: str, approved) -> Path | None:
    """Resolve the active runtime inside a shared root, if it is usable."""
    try:
        payload = json.loads((root / "active.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = payload.get("active") if isinstance(payload, dict) else None
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", version):
        return None
    executable = root / f"tela-{version}" / "bin" / name
    if not executable.is_file():
        return None
    try:
        return require_approved_executable(executable, approved)
    except RuntimeError:
        return None


def external_runtime(release, root=None):
    """Only these sources take precedence over a plugin-managed installation."""
    approved = approved_runtime_releases(release) if release else ()
    root = root or Path(__file__).resolve().parent
    configured = os.environ.get("TELA_EXECUTABLE") or manual_executable(root)
    if configured:
        source = "TELA_EXECUTABLE" if os.environ.get("TELA_EXECUTABLE") else "manual"
        executable = Path(configured).expanduser().resolve()
        if not executable.is_file():
            raise FileNotFoundError(f"{source} points to a missing Tela executable: {executable}")
        # Explicit builds on ARM etc. share version/ABI rules, never the x86 package installer.
        if not approved and (catalog := runtime_catalog(root)):
            approved = approved_runtime_releases(catalog)
        return require_approved_executable(executable, approved), source

    if not release:
        return None

    name = "tela.exe" if sys.platform == "win32" else "tela"

    # Shared runtime: one copy serves both this plugin and the H3 Director.
    shared = _shared_runtime_root()
    if shared is not None:
        shared_exe = _shared_executable(shared, name, approved)
        if shared_exe is not None:
            return shared_exe, "shared"
    return None


def resolve_runtime(root: Path):
    release = load_runtime_release(root)
    external = external_runtime(release, root)
    if external:
        return external
    if not release:
        raise RuntimeError("No managed build for this platform. On Windows or Linux select a trusted local "
                           "Tela executable or set TELA_EXECUTABLE to a matching build for your CPU and Python.")
    name = "tela.exe" if sys.platform == "win32" else "tela"
    approved = approved_runtime_releases(release) if release else ()
    if release is not None:
        managed = managed_runtime(root / ".runtime", release)
        if managed is not None:
            directory, selected = managed
            return require_approved_executable(directory / "bin" / name, (selected,)), "managed"

    local = root / ".runtime" / "tela" / "bin" / name
    rejected = None
    if local.is_file():
        try:
            return require_approved_executable(local, approved), "local"
        except RuntimeError as error:
            rejected = error

    on_path = shutil.which(name)
    if on_path:
        return require_approved_executable(Path(on_path).resolve(), approved), "PATH"
    if rejected is not None:
        raise rejected
    raise FileNotFoundError(
        "Tela was not found. Put the official Tela archive for your platform next to install.py "
        "and restart ComfyUI, or set TELA_EXECUTABLE to an approved runtime."
    )


def find_executable() -> Path:
    return resolve_runtime(Path(__file__).resolve().parent)[0]


def require_approved_executable(executable, releases):
    if not releases:
        raise RuntimeError("This platform has no approved Tela runtime in the plugin release manifest.")
    stat_result = executable.stat()
    version, abi = manual_runtime_identity(executable, stat_result.st_mtime_ns, stat_result.st_size)
    approved = {item["version"]: item["abi"] for item in releases}
    if approved.get(f"v{version}") != abi:
        versions = ", ".join(approved)
        raise RuntimeError(f"Tela v{version} (H3 ABI {abi}) is not approved on this platform. Approved versions: {versions}.")
    return executable


@lru_cache(maxsize=16)
def manual_runtime_identity(executable, _mtime_ns, _size):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    identity = read_cli_identity(executable, tela_subprocess_env(executable), flags)
    if identity is None:
        raise RuntimeError(f"Could not verify the version of the manually installed Tela executable: {executable}")
    return identity


def executable_features(executable):
    """Optional native features approved for the selected runtime (see install.RUNTIME_FEATURES)."""
    from .install import runtime_features

    stat = executable.stat()
    return runtime_features(*manual_runtime_identity(executable, stat.st_mtime_ns, stat.st_size))


SPECTRAL_DELTA_CAP = 0.25


def spectral_delta(value):
    """The automatic-mode delta in a Spectral option such as on:0.3 or speed:0.02:0.5, else None."""
    mode, _, rest = value.partition(":")
    if mode not in ("on", "speed") or not rest or "@" in rest:
        return None
    try:
        return float(rest.split(":", 1)[0])
    except ValueError:
        return None


def spectral_wire_options(options, executable):
    """Keep saved fixed schedules usable with both the old and new parsers."""
    value = (options or {}).get("spectral", "")
    if value.startswith("fixed:") and "@" in value:
        if "spectral_speed" in executable_features(executable):
            return {**options, "spectral": "on:" + value[6:]}
    elif (delta := spectral_delta(value)) is not None and delta > SPECTRAL_DELTA_CAP:
        # Tela v0.5.26 narrowed the accepted range from (0, 1) to (0, 0.25]. Older runtimes keep saved values.
        if "spectral_delta_cap" in executable_features(executable):
            raise ValueError(f"Tela v0.5.26 and newer limit the Spectral delta to (0, {SPECTRAL_DELTA_CAP}], got {delta:g}. "
                             "Lower delta in Tela Spectral Settings, or switch to a fixed schedule such as 0.65@0,1@2.")
    return options or {}


def check_cfg_negative_prompt(features, cfg, negative_prompt, control="Tela Guidance Settings"):
    """Reject CFG above 1.0 with a blank negative prompt before Tela v0.5.26+ does with a CLI-flag message.

    v0.5.25 silently skipped CFG in that case, so saved workflows can carry the combination. features is the
    runtime feature set, or a callable returning it so the runtime is probed only when the check can fail.
    Older runtimes keep their behaviour.
    """
    if float(cfg) <= 1.0 or (negative_prompt or "").strip():
        return
    if callable(features):
        features = features()
    if "cfg_needs_negative" in features:
        raise ValueError("CFG above 1.0 requires a non-empty Negative Prompt on Tela v0.5.26 and newer. "
                         f"Lower CFG to 1.0 or fill in the Negative Prompt on {control}.")


def runtime_root(executable: Path) -> Path:
    adjacent = executable.parent
    if (adjacent / "assets").is_dir():
        return adjacent
    if adjacent.name.lower() != "bin" and any(executable.with_name(n).is_file() for n in ("libh3.so", "libtela.so")):
        return adjacent
    return adjacent.parent


def find_h3_library(executable: Path) -> Path:
    if sys.platform == "win32":
        # Older bundles contain both DLLs. Only h3.dll exports their H3 engine.
        candidates = (executable.with_name("h3.dll"), executable.with_name("tela.dll"))
    else:
        candidates = tuple(folder / name for folder in (runtime_root(executable) / "lib", executable.parent)
                           for name in ("libh3.so", "libtela.so"))
    for path in candidates:
        if path.is_file():
            return path
    locations = ", ".join(map(str, candidates))
    raise FileNotFoundError(f"Tela's H3 library was not found. Checked: {locations}")


def runtime_cache_key():
    try:
        executable = find_executable()
        signature = (str(executable), executable.stat().st_mtime_ns)
    except (OSError, RuntimeError):
        return None
    try:
        library = find_h3_library(executable)
        return (*signature, str(library), library.stat().st_mtime_ns)
    except OSError:
        return signature


def tela_subprocess_env(executable: Path, *, library: Path | None = None):
    env = media_env(Path(__file__).resolve().parent, executable)
    if sys.platform != "linux":
        return env
    if library is None:
        try:
            library = find_h3_library(executable)
        except FileNotFoundError:
            return env
    directory = str(library.parent)
    inherited = os.environ.get("LD_LIBRARY_PATH", "")
    paths = [item for item in inherited.split(":") if item and item != directory]
    return {**env, "LD_LIBRARY_PATH": ":".join([directory, *paths])}


def probe_tela_runtime(executable: Path):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    doctor = [str(executable), "doctor"]
    diagnostic_env = {**(tela_subprocess_env(executable) or os.environ), "NO_COLOR": "1"}
    try:
        result = subprocess.run(
            [*doctor, "--json"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=12,
            env=diagnostic_env,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Tela did not respond to the CUDA check within 12 seconds.") from error
    except OSError as error:
        raise RuntimeError(f"Could not start Tela: {error}") from error

    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        if os.name != "nt" or "invalid UTF-8 byte" not in detail:
            raise RuntimeError(f"Tela did not return a diagnostic report: {detail[:500]}") from error
        # Tela's JSON serializer rejects paths containing Windows ANSI bytes. Its text report still works.
        report = read_doctor_text(doctor, diagnostic_env, flags)
    abi = report.get("abi_version") if isinstance(report, dict) else None
    if type(abi) is not int or abi not in SUPPORTED_H3_ABIS:
        raise RuntimeError(f"Tela CLI reported H3 ABI {abi}. Supported H3 ABIs: {SUPPORTED_ABI_TEXT}.")
    # The CLI's top-level status also requires its own model folder and FFmpeg.
    # ComfyUI locates weights and handles sampler input/output separately.
    gpu = report.get("gpu") or {}
    if not isinstance(gpu, dict) or gpu.get("ok") is not True:
        raise RuntimeError("Tela started, but it could not initialize an NVIDIA CUDA device.")
    if gpu.get("kernel_image_ok") is False:
        raise RuntimeError(kernel_image_message(gpu))
    library = find_h3_library(executable)
    worker = Path(__file__).resolve().with_name("latent_worker.py")
    try:
        probe = subprocess.run(
            [sys.executable, str(worker), "--abi", str(library)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=6,
            env=tela_subprocess_env(executable, library=library),
            creationflags=flags,
        )
        if probe.returncode:
            raise RuntimeError(probe.stderr.strip().splitlines()[-1] if probe.stderr.strip() else f"exit code {probe.returncode}")
        native_abi = int(probe.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as error:
        raise RuntimeError(f"Could not verify the H3 library at {library}: {error}") from error
    if abi != native_abi:
        raise RuntimeError(f"Tela CLI reports H3 ABI {abi}, but library {library} reports ABI {native_abi}.")
    version = report.get("version") or read_cli_version(executable, abi, diagnostic_env, flags)
    host = report.get("host") if isinstance(report.get("host"), dict) else {}
    media = report.get("media") if isinstance(report.get("media"), dict) else {}
    return {**gpu, "abi_version": abi, "version": version, "library": str(library),
            "host": {key: host[key] for key in ("os", "ram_total_mb", "ram_avail_mb") if key in host},
            "tools": {key: media[key] for key in ("ffmpeg", "ffprobe", "version") if key in media}}


def kernel_image_message(gpu):
    """Tela's doctor found the GPU, but this build's CUDA kernels cannot run on it (gpu.kernel_image_ok false).

    Without this gate the check reports CUDA as initialized and the first render fails with a bare CUDA error."""
    name = gpu.get("name") or "the GPU"
    error = gpu.get("kernel_image_error") or gpu.get("support") or "unknown error"
    if error == "cudaErrorInsufficientDriver":
        hint = ("The NVIDIA driver is older than this Tela build's CUDA runtime: update the driver, or choose the "
                "cu128 build in Update Tela.")
    elif "no_kernel_image" in (error, gpu.get("support")):
        hint = ("This Tela build ships no kernels for this GPU architecture: choose another CUDA build in Update "
                "Tela or a Tela release that supports the GPU.")
    else:
        hint = "Check the NVIDIA driver and the CUDA build selected in Update Tela."
    return f"Tela found {name}, but its CUDA kernel image does not run on this GPU and driver ({error}). {hint}"


def format_cuda_version(value):
    """Tela doctor's integer CUDA versions (12080 -> 12.8), empty for unknown."""
    if type(value) is not int or value <= 0:
        return ""
    return f"{value // 1000}.{value % 1000 // 10}"


def read_cli_version(executable, abi, env, flags):
    identity = read_cli_identity(executable, env, flags)
    return identity[0] if identity and identity[1] == abi else None


def read_cli_identity(executable, env, flags):
    try:
        result = subprocess.run([str(executable), "--version"], capture_output=True, encoding="utf-8",
                                errors="replace", timeout=3, env=env, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = re.fullmatch(r"sfumato tela (\S+) \(abi v(\d+)\)", result.stdout.strip())
    if not result.returncode and version:
        return version[1], int(version[2])
    return None


def read_doctor_text(command, env, flags):
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=5,
                                env=env, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"Could not read Tela's diagnostic text: {error}") from error
    title = re.search(r"tela doctor\s+v(\S+) \(abi v(\d+)\)", result.stdout)
    if not title:
        raise RuntimeError("Tela did not return a diagnostic report.")
    gpu_line = re.search(r"\bgpu\s+(.+?) \(sm_\d+\) \| (\d+(?:\.\d+)?) Gi?B / (\d+(?:\.\d+)?) Gi?B free \| (\S+)", result.stdout)
    gpu = {"ok": gpu_line is not None}
    if gpu_line:
        name, free, total, support = gpu_line.groups()
        gpu.update(name=name, vram_free_mb=round(float(free) * 1024),
                   vram_total_mb=round(float(total) * 1024), support=support)
    return {"abi_version": int(title[2]), "version": title[1], "gpu": gpu}


def validate_reference_inputs(mode, *, primary_picture, extra_picture_count, guide, audio, has_frame_lock=False,
                              has_refmod=False):
    if mode != "Ref2VA" and (extra_picture_count or guide or audio):
        raise ValueError("Extra reference pictures, a guide video and reference audio require Ref2VA.")
    picture_count = int(primary_picture) + extra_picture_count
    if picture_count > MAX_REFERENCE_IMAGES:
        raise ValueError("Ref2VA takes at most nine reference pictures across all image inputs.")
    if audio and not (picture_count or guide or has_frame_lock or has_refmod):
        raise ValueError("Reference audio needs at least one picture or guide video.")


def sampler_generation_audio(keep_audio, reference_audio):
    if keep_audio is not None:
        return "forced", keep_audio
    return "generate", reference_audio


def render_command(
    *, executable, weights, prompt_file, output, mode, width, height, frames,
    steps, seed, sampler, shift, lora_strength, audio, vram_budget,
    reference_image=None, last_frame=None, reference_images=(),
    reference_video=None, reference_audio=None, extra_loras=(),
) -> list[str]:
    if width <= 0 or height <= 0 or width % 32 or height % 32:
        raise ValueError("Width and height must be positive multiples of 32.")
    if frames < 5 or (frames - 5) % 17:
        raise ValueError("H3 video frames must be 17 × n + 5, for example 73 or 124.")
    if mode == "Ref2VA" and last_frame is not None:
        raise ValueError("The last frame input is available only with FL2VA.")
    validate_reference_inputs(
        mode, primary_picture=reference_image is not None, extra_picture_count=len(reference_images),
        guide=reference_video is not None, audio=reference_audio is not None,
    )
    if audio == "forced" and reference_video is None and reference_audio is None:
        raise ValueError("Forced audio requires a reference audio clip or a guide video with sound.")

    command = [
        str(executable), "render",
        "--checkpoint", str(weights.checkpoint),
        "--text-encoder", str(weights.text_encoder),
        "--video-vae", str(weights.video_vae),
        "--video-vae-decode", str(weights.video_vae),
        "--audio-vae", str(weights.audio_vae),
        "--prompt", f"@{prompt_file}",
        "--width", str(width), "--height", str(height), "--frames", str(frames),
        "--steps", str(steps), "--seed", str(seed), "--sampler", sampler,
        "--shift", shift, "--cfg", "1.0", "--audio", audio,
        "--vram-budget", vram_budget, "--preview", "off", "--lora", "none",
        "-o", str(output),
    ]
    loras = (LoRA(weights.lora, lora_strength), *extra_loras) if weights.lora is not None else extra_loras
    for spec in lora_arguments(weights.checkpoint, loras):
        command.extend(["--lora", spec])
    if reference_image is not None:
        flag = "--first-frame" if mode == "FL2VA" else "--ref"
        command.extend([flag, str(reference_image)])
    for picture in reference_images:
        command.extend(["--ref", str(picture)])
    if reference_video is not None:
        command.extend(["--guide", str(reference_video)])
    if reference_audio is not None:
        command.extend(["--ref", str(reference_audio)])
    if last_frame is not None:
        command.extend(["--last-frame", str(last_frame)])
    return command


def run_render(command, output: Path, check_interrupted, *, cwd=None) -> None:
    status = media_status(Path(__file__).resolve().parent, Path(command[0]))
    if not status["ready"]:
        errors = ", ".join(f"{tool} ({why})" for tool, why in status["errors"].items())
        raise RuntimeError(f"MP4 rendering requires working media tools. Open Tela Check Runtime. {errors}")
    run_output_process(command, output, check_interrupted, "an MP4",
                       env=tela_subprocess_env(Path(command[0])), cwd=cwd)


def _terminate_process_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, check=False,
        )
    elif hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    if process.poll() is None:
        process.kill()
    process.wait()


def _read_progress(progress_file: Path | None, last_reported, on_progress):
    if progress_file is None or on_progress is None or not progress_file.is_file():
        return last_reported
    try:
        payload = json.loads(progress_file.read_text(encoding="utf-8"))
        current = (int(payload["value"]), int(payload["max"]))
    except (OSError, ValueError, KeyError, TypeError):
        return last_reported
    if current != last_reported and current[1] > 0:
        on_progress(*current)
        return current
    return last_reported


def _read_live_preview(preview_file, last_sequence, current, on_progress, on_media=None):
    if preview_file is None or on_progress is None:
        return last_sequence
    from PIL import Image

    try:
        payload = json.loads(preview_file.read_text(encoding="ascii"))
        sequence = int(payload["sequence"])
        if sequence <= last_sequence:
            return last_sequence
        pair = int(payload["value"]), int(payload["max"])
        if current and current[1] > 0:
            pair = (max(current[0], pair[0]), current[1]) if current[1] == pair[1] else current
        if on_media is None or not on_media(payload):
            with Image.open(BytesIO(b64decode(payload["jpeg"]))) as image:
                on_progress(*pair, image=image.copy())
    except (OSError, ValueError, KeyError, TypeError):
        return last_sequence
    return sequence


def run_output_process(
    command, output: Path, check_interrupted, description: str,
    *, progress_file: Path | None = None, preview_file: Path | None = None, on_progress=None, on_media=None,
    env=None, cwd=None,
) -> None:
    log_path = output.with_suffix(".log")
    check_interrupted()
    last_reported = None
    last_sequence = 0
    popen_kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    sampler = ResourceSampler()
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            env=env, cwd=cwd, **popen_kwargs,
        )
        with _active_processes_lock:
            _active_processes.add(process.pid)
        try:
            while process.poll() is None:
                check_interrupted()
                last_reported = _read_progress(progress_file, last_reported, on_progress)
                last_sequence = _read_live_preview(preview_file, last_sequence, last_reported, on_progress, on_media)
                sampler.sample(progress_file)
                try:
                    process.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    continue
            last_reported = _read_progress(progress_file, last_reported, on_progress)
            _read_live_preview(preview_file, last_sequence, last_reported, on_progress, on_media)
        finally:
            if process.poll() is None:
                _terminate_process_tree(process)
            with _active_processes_lock:
                _active_processes.discard(process.pid)

    sampler.finish(description, log_path)
    _emit_tela_summary(log_path, description)
    if process.returncode or not output.is_file() or not output.stat().st_size:
        with log_path.open("rb") as log:
            log.seek(max(0, log_path.stat().st_size - 8192))
            tail = log.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Tela did not produce {description} (exit {process.returncode}). Log: {log_path}\n{tail}")


def _emit_tela_summary(log_path: Path, description=None) -> None:
    mapped = evictions = None
    branch_lora = False
    warnings_seen = set()
    requested_window = window_plan = None
    try:
        with log_path.open(encoding="utf-8", errors="replace") as log:
            for raw_line in log:
                line = raw_line.strip()
                if line.startswith("render_settings "):
                    match = re.search(r"\bwindow_frames=(\d{1,9})\b", line)
                    if match:
                        requested_window = int(match[1])
                elif line.startswith("context_window "):
                    # Tela writes this line only when it windows the clip:
                    # context_window mode=auto|explicit total_t=.. (..f) W=<latent t> (<frames>f) S=.. O=.. windows=N ..
                    match = re.search(r"\bmode=(auto|explicit)\b.*\bW=\d{1,9} \((\d{1,9})f\).*\bwindows=(\d{1,9})\b", line)
                    if match:
                        window_plan = (match[1], int(match[2]), int(match[3]))
                if line.startswith("dit_load "):
                    match = re.search(r"\bcheckpoint_tail_bytes=(\d{1,20})\b", line)
                    if match:
                        mapped = int(match[1])
                elif line.startswith("[tela:perf]"):
                    match = re.search(r"\btext_evictions=(\d{1,10})\b", line)
                    if match:
                        evictions = int(match[1])
                    branch_lora |= "OFF(branch_lora)" in line
                level = classify_engine_line(line)
                if level is not None:
                    if line not in warnings_seen:
                        warnings_seen.add(line)
                        record_engine_notice(level, line, job=description, log_path=log_path)
                        (logger.error if level == "error" else logger.warning)("[Mie-Tela] %s", line)
                elif re.match(r"^[ .:+=#-]*attention\s+\S", line):
                    # The startup banner prefixes the attention row with ASCII art.
                    logger.info("[Mie-Tela] %s", line[line.index("attention"):])
                elif line.startswith((*TELA_SUMMARY_PREFIXES, "tela_worker ", "preview ", "audio_latent ")) or "preload_codecs degraded to disk" in line:
                    logger.info("[Mie-Tela] %s", line)
                elif line.startswith("window_step "):
                    logger.debug("[Mie-Tela] %s", line)
    except OSError:
        return
    # A reused engine may omit dit_load. Never interpret an absent field as zero.
    fields = []
    if mapped is not None:
        fields.append(f"file-backed weights {mapped / 2**30:.2f} GiB")
    if evictions is not None:
        fields.append(f"text encoder evictions {evictions}")
    if branch_lora:
        fields.append("fused kernels disabled by branch LoRA")
    if fields:
        logger.info("[Mie-Tela] Memory summary: %s", ", ".join(fields))
    if requested_window and window_plan and window_plan[1] != requested_window:
        mode, frames, windows = window_plan
        hint = ("The single pass did not fit the VRAM budget; raise VRAM Budget, shorten the clip or lower the size "
                "to keep the requested plan." if mode == "auto" else "Tela rounds windows to its latent grid (17k+5 frames).")
        message = (f"Context window plan differs from the request: {requested_window}-frame windows were requested, "
                   f"Tela planned {windows} windows of {frames} frames ({mode}). {hint}")
        record_engine_notice("warning", message, job=description, log_path=log_path, source="plugin")
        logger.warning("[Mie-Tela] %s", message)
    logger.debug("[Mie-Tela] Process log retained at %s", log_path)
