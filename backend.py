"""Build and execute an isolated Tela CLI render."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from base64 import b64decode
from dataclasses import dataclass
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
from time import sleep
from uuid import uuid4

from .install import approved_runtime_releases, load_runtime_release, managed_runtime, manual_executable, runtime_catalog
from .latent_worker import SUPPORTED_ABI_TEXT, SUPPORTED_H3_ABIS, encode_preview
from .lora_modes import lora_arguments
from .media_tools import media_env, media_status
from .worker_job import attach_windows_job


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
        raise ValueError(f"Each Tela reference video needs at least {MIN_GUIDE_FRAMES} frames at {H3_FPS} fps, "
                         f"got {frame_count}.")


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
    After a park, a job with One Shot on, a checkpoint, LoRA or budget change, or a generation that
    follows a refine pass, the whole budget is requested again.
    """
    model_management.throw_exception_if_processing_interrupted()
    if device is not None:
        loaded = getattr(model_management, "loaded_models", None)
        if callable(loaded) and not loaded():
            # Consecutive native steps have no ComfyUI models to unload. A text encoder of the previous workflow may be
            # off the list too, while reference cycles between its layers keep its VRAM until Python collects them.
            gc.collect()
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


def require_stage2_warmup(spec, features):
    if spec.get("stage2_spark_warmup") is not None and "stage2_spark_warmup" not in features:
        raise ValueError("Custom Stage 2 Spark Warmup needs Tela v0.6.1 or newer. "
                         "Select a compatible runtime in Update Tela or use default.")


def require_prefix_noise(executable):
    # Old Replay readers silently skip unknown safetensors fields.
    if "prefix_noise_aug" not in executable_features(executable):
        raise ValueError("Prefix Noise needs Tela v0.6.1 or newer. "
                         "Select a compatible runtime in Update Tela or set Prefix Noise to 0.")


def metadata_arguments(executable):
    """Follow ComfyUI's --disable-metadata: tela render otherwise writes prompt and model paths into its files."""
    try:
        from comfy.cli_args import args
    except ImportError:
        return []
    if not getattr(args, "disable_metadata", False) or "metadata" not in executable_features(executable):
        return []
    return ["--metadata", "none"]


def spectral_wire_options(options, executable):
    """Keep saved fixed schedules usable with both the old and new parsers."""
    value = (options or {}).get("spectral", "")
    if value.startswith("fixed:") and "@" in value:
        if "spectral_speed" in executable_features(executable):
            return {**options, "spectral": "on:" + value[6:]}
    return options or {}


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
    return {**gpu, "abi_version": abi, "version": version, "library": str(library)}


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
                              has_refmod=False, has_canvas=False):
    if mode != "Ref2VA" and (extra_picture_count or guide or audio):
        raise ValueError("Extra reference pictures, a guide video and reference audio require Ref2VA.")
    picture_count = int(primary_picture) + extra_picture_count
    if picture_count > MAX_REFERENCE_IMAGES:
        raise ValueError("Ref2VA takes at most nine reference pictures across all image inputs.")
    if audio and not (picture_count or guide or has_frame_lock or has_refmod or has_canvas):
        raise ValueError("Reference audio needs at least one picture or guide video.")


# auto is forced with Keep Audio, otherwise generate.
AUDIO_MODES = ("auto", "generate", "none", "forced")


def sampler_generation_audio(keep_audio, reference_audio, audio_mode="auto"):
    if audio_mode not in AUDIO_MODES:
        raise ValueError(f"Audio Mode must be one of {', '.join(AUDIO_MODES)}; got {audio_mode!r}.")
    if keep_audio is not None:
        if audio_mode in ("generate", "none"):
            raise ValueError(f"Keep Audio fixes the soundtrack, but Audio Mode is {audio_mode}. "
                             "Disconnect Keep Audio, or set Audio Mode to auto or forced.")
        return "forced", keep_audio
    return "generate" if audio_mode == "auto" else audio_mode, reference_audio


def lock_audio(audio_mode, lock_start_s, lock_end_s, frames):
    """<mode>:<start>ms-<end>ms when a lock time is set. An end of 0 is the end of the clip. Tela checks the mode."""
    for name, seconds in (("Lock Start", lock_start_s), ("Lock End", lock_end_s)):
        if type(seconds) not in (int, float) or not 0 <= seconds < math.inf:
            raise ValueError(f"{name} must be a number of seconds, 0 or more; got {seconds!r}.")
    if not lock_start_s and not lock_end_s:
        return audio_mode
    end_ms = round(lock_end_s * 1000) or math.ceil(frames * 1000 / H3_FPS)
    return f"{audio_mode}:{round(lock_start_s * 1000)}ms-{end_ms}ms"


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
        str(executable), "render", *metadata_arguments(executable),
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
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            env=env, cwd=cwd, **popen_kwargs,
        )
        job_close = None
        try:
            try:
                # Without the job a render keeps running, hidden, after ComfyUI is closed.
                job_close = attach_windows_job(process)
            except OSError as error:
                # Windows also refuses a process that has already ended.
                logger.debug("[Mie-Tela] Could not bind the Tela process to ComfyUI: %s", error)
            while process.poll() is None:
                check_interrupted()
                last_reported = _read_progress(progress_file, last_reported, on_progress)
                last_sequence = _read_live_preview(preview_file, last_sequence, last_reported, on_progress, on_media)
                try:
                    process.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    continue
            last_reported = _read_progress(progress_file, last_reported, on_progress)
            _read_live_preview(preview_file, last_sequence, last_reported, on_progress, on_media)
        finally:
            try:
                if process.poll() is None:
                    _terminate_process_tree(process)
            finally:
                if job_close:
                    job_close()

    _emit_tela_summary(log_path)
    if process.returncode or not output.is_file() or not output.stat().st_size:
        with log_path.open("rb") as log:
            log.seek(max(0, log_path.stat().st_size - 8192))
            tail = log.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Tela did not produce {description} (exit {process.returncode}). Log: {log_path}\n{tail}")


def _emit_tela_summary(log_path: Path) -> None:
    mapped = evictions = None
    branch_lora = False
    warnings_seen = set()
    try:
        with log_path.open(encoding="utf-8", errors="replace") as log:
            for raw_line in log:
                line = raw_line.strip()
                if line.startswith("dit_load "):
                    match = re.search(r"\bcheckpoint_tail_bytes=(\d{1,20})\b", line)
                    if match:
                        mapped = int(match[1])
                elif line.startswith("[tela:perf]"):
                    match = re.search(r"\btext_evictions=(\d{1,10})\b", line)
                    if match:
                        evictions = int(match[1])
                    branch_lora |= "OFF(branch_lora)" in line
                if line.startswith(("tela: warning:", "[tela:perf:warn]", "tela: context windowing enabled",
                                    "cudaStreamSynchronize failed")):
                    if line not in warnings_seen:
                        warnings_seen.add(line)
                        logger.warning("[Mie-Tela] %s", line)
                elif "[tela:perf:strict]" in line:
                    logger.error("[Mie-Tela] %s", line)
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
    logger.debug("[Mie-Tela] Process log retained at %s", log_path)
