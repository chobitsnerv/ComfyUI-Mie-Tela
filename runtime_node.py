"""Check or update the Tela runtime on the ComfyUI server."""

import asyncio
from functools import partial
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Event, Lock
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from comfy_api.latest import io
from server import PromptServer

from .backend import (
    describe_engine_notices, describe_resource_history, engine_notices, external_runtime, find_h3_library,
    format_cuda_version, manual_runtime_identity, probe_tela_runtime, require_approved_executable, resolve_runtime,
    resource_history, runtime_cache_key, runtime_root,
)
from .install import (
    activate_runtime, approved_runtime_releases, archive_sha256, cuda_build_error, detect_cuda_driver_version,
    discard_archive, discard_partial, format_cuda_driver_version, install_runtime, installed_runtimes,
    load_runtime_release, managed_runtime, MANUAL_RUNTIME, partial_download, PARTIAL_SUFFIX, previous_runtime,
    read_partial, required_runtime_files, response_plan, resume_headers, rollback_runtime, runtime_build,
    runtime_catalog, runtime_key, runtime_selection, update_runtime, verify_runtime, windows_access_error,
    write_partial_state, write_selection,
)
from .nodes import normalize_prompt_model_paths
from .media_tools import TOOLS, install_tools, media_permission_hint, media_status, package as media_package
from .residency import describe_worker_statistics, release_all_workers, residency_fallback_reason, worker_statistics
from .tela_processes import describe_tela_processes, end_tela_process, list_tela_processes


logger = logging.getLogger(__name__)
_registered_servers: set[int] = set()
_runtime_update_lock = Lock()
_runtime_job = None
UPDATE_HEARTBEAT = 15
CONFIRM_TIMEOUT = 180
MAX_ARCHIVE_BYTES = 2 * 1024**3
_receiving_archive = False

COMMON_RUNTIME_ASSETS = (
    "assets/qwen2-tokenizer/vocab.json",
    "assets/qwen2-tokenizer/merges.txt",
    "assets/h3-act-scales.safetensors",
)


def _verify_runtime_files(executable: Path, managed_root: Path | None, release=None, abi=None) -> None:
    runtime = runtime_root(executable)
    find_h3_library(executable)
    required = COMMON_RUNTIME_ASSETS
    if release is not None and managed_root is not None and runtime.resolve() == managed_root.resolve():
        required = required_runtime_files(release)
    elif abi is not None and abi >= 4:
        required = (*required, "assets/qwen3vl-act-scales.safetensors")
    missing = [name for name in required if not (runtime / name).is_file()]
    if missing:
        raise FileNotFoundError("Missing runtime files: " + ", ".join(missing))


def external_notice(source):
    if source == "manual":
        return "Local Tela selected. Disconnect it to return to automatic runtime selection."
    if source == "shared":
        return ("Shared Tela runtime. Manage updates and rollback in the shared installation "
                "(TELA_HOME or the model library's tela-runtime folder).")
    if source == "TELA_EXECUTABLE":
        return "TELA_EXECUTABLE selects a manual runtime. Remove the override to use plugin-managed updates."
    return ""


def external_source(root, release):
    if os.environ.get("TELA_EXECUTABLE"):
        return "TELA_EXECUTABLE"
    if (root / ".runtime" / MANUAL_RUNTIME).exists():
        return "manual"
    external = external_runtime(release, root)
    return external[1] if external else None


def management_blocker(release):
    return external_notice(external_source(Path(__file__).resolve().parent, release))


# The facts of Tela's doctor --json gpu block that Check Runtime hands to the panel and the API.
DOCTOR_GPU_KEYS = ("name", "cc", "support", "kernel_image_ok", "kernel_image_error", "vram_free_mb", "vram_total_mb",
                   "driver_version", "runtime_version", "unified")


def describe_partial(partial):
    """One status line for an unfinished runtime download that the next update resumes."""
    received = partial["received"] / 2**20
    size = f"{received:.1f} of {partial['total'] / 2**20:.1f} MiB" if partial["total"] else f"{received:.1f} MiB"
    archive = Path(partial["path"]).name
    if archive.endswith(PARTIAL_SUFFIX):
        archive = archive[:-len(PARTIAL_SUFFIX)]
    return f"Partial download kept: {size} of {archive} in .runtime. Update Tela resumes it."


def check_runtime_status(on_progress=None):
    result = _check_engine(on_progress)
    root = Path(__file__).resolve().parent
    media = media_status(root, result.pop("_executable", None))
    result["media"] = media
    for name in TOOLS:
        path = media["paths"].get(name, "not found")
        error = media["errors"].get(name)
        result["status"] += f"\n{name}: {path}" + (f" ({error})" if error else "")
    processes = list_tela_processes()
    result["tela_processes"] = processes
    result["status"] += "\n" + describe_tela_processes(processes)
    return result


def _check_engine(on_progress=None):
    if on_progress:
        on_progress({"event": "progress", "phase": "runtime"})

    root = Path(__file__).resolve().parent
    release = load_runtime_release(root)
    runtime_dir = root / ".runtime"
    source = "TELA_EXECUTABLE" if os.environ.get("TELA_EXECUTABLE") else None
    if not source and (runtime_dir / MANUAL_RUNTIME).exists():
        source = "manual"
    installed = {}
    managed_root = active_release = None
    try:
        executable, source = resolve_runtime(root)
        if source == "managed":
            installed = installed_runtimes(runtime_dir, release)
            managed_root = runtime_root(executable)
            active_release = next((item for path, item in installed.values() if path == managed_root), None)
        _verify_runtime_files(executable, managed_root, active_release)
    except (OSError, RuntimeError) as error:
        result = {"runtime_ready": False, "status": str(error)}
        if notice := external_notice(source):
            result.update(source=source, external=True, status=f"{notice}\n{error}")
        elif release is not None:
            result["download"] = {"official": release["url"],
                                  "archive": release["name"], "directory": str(root)}
        if partial := partial_download(runtime_dir, release):
            result["partial_download"] = partial
            result["status"] += "\n" + describe_partial(partial)
        return result

    if on_progress:
        on_progress({"event": "progress", "phase": "cuda"})
    try:
        gpu = probe_tela_runtime(executable)
        _verify_runtime_files(executable, managed_root, active_release, abi=gpu["abi_version"])
    except (RuntimeError, OSError) as error:
        notice = external_notice(source)
        return {"runtime_ready": False, "source": source, "external": bool(notice),
                "status": f"{notice}\n{error}" if notice else str(error)}

    summary = gpu.get("name") or "NVIDIA CUDA device"
    free = gpu.get("vram_free_mb")
    total = gpu.get("vram_total_mb")
    if isinstance(free, int) and isinstance(total, int) and total:
        summary += f" · {free / 1024:.1f} / {total / 1024:.1f} GiB VRAM free"
    version = gpu.get("version") or "unknown version"
    from comfy import model_management
    try:
        device = model_management.get_torch_device()
    except (RuntimeError, OSError, AttributeError):
        device = None
    reason = residency_fallback_reason(version, gpu["abi_version"], device)
    residency = f"One-shot ({reason})" if reason else "Available in Automatic mode"
    summary += f" · Model residency: {residency}"
    build = runtime_build(active_release) if active_release else None
    if not build and release:
        builds = {runtime_build(item) for item in approved_runtime_releases(release)
                  if item["version"].lstrip("v") == version.lstrip("v")}
        if len(builds) == 1:
            build = builds.pop()
    if build:
        version += f" ({build})"
    cuda = ""
    if driver := format_cuda_version(gpu.get("driver_version")):
        cuda = f" · CUDA driver {driver} / runtime {format_cuda_version(gpu.get('runtime_version')) or '?'}"
    lines = [f"Runtime ready: {executable}", summary,
             f"Tela {version} · H3 ABI {gpu['abi_version']} · CUDA initialized{cuda}.",
             f"H3 library: {gpu['library']}"]
    host = gpu.get("host") or {}
    if all(isinstance(host.get(key), int) for key in ("ram_avail_mb", "ram_total_mb")) and host["ram_total_mb"]:
        lines.append(f"Host RAM: {host['ram_avail_mb'] / 1024:.1f} / {host['ram_total_mb'] / 1024:.1f} GiB free "
                     "(Tela doctor)")
    lines.extend([describe_worker_statistics(), describe_resource_history(), describe_engine_notices()])
    if gpu.get("support") == "untested":
        lines.append("Tela reports this GPU architecture as untested.")
    elif gpu.get("support") == "unsupported":
        lines.append("Tela reports this GPU architecture as unsupported. Renders may fail; see Tela's supported GPUs.")
    notice = external_notice(source)
    lines.append(notice or f"Runtime source: {source}")
    partial = partial_download(runtime_dir, release)
    if partial:
        lines.append(describe_partial(partial))
    if source == "manual":
        summary += " · Local executable"
    result = {"runtime_ready": True, "summary": summary, "status": "\n".join(lines), "_executable": executable,
              "source": source, "external": bool(notice), "residency_available": not reason,
              "residency_workers": worker_statistics(), "resource_history": resource_history(),
              "engine_notices": engine_notices(),
              "doctor": {"gpu": {key: gpu[key] for key in DOCTOR_GPU_KEYS if key in gpu}, "host": host,
                         "tools": gpu.get("tools") or {}}}
    if build:
        result["active_build"] = build
    if partial:
        result["partial_download"] = partial
    if previous := previous_runtime(installed, runtime_selection(runtime_dir)):
        result["previous_version"] = previous[1]["version"]
        result["previous_build"] = runtime_build(previous[1])
    return result


def runtime_build_choices(root):
    release = load_runtime_release(root)
    source = external_source(root, release)
    if source:
        return {"choices": [], "external": True, "source": source, "reason": external_notice(source)}
    if release is None:
        return {"choices": [], "reason": "No managed runtime is available for this platform."}
    releases = {}
    for candidate in approved_runtime_releases(release):
        releases.setdefault(runtime_build(candidate), candidate)
    driver = detect_cuda_driver_version()
    current = managed_runtime(root / ".runtime", release)
    choices = []
    for build, target in releases.items():
        error = cuda_build_error(build, driver)
        choices.append({"build": build, "version": target["version"], "enabled": error is None,
                        "reason": error, "url": target.get("url")})
    return {"choices": choices, "active_build": runtime_build(current[1] if current else release),
            "driver_cuda": format_cuda_driver_version(driver) if driver is not None else None}


def executable_version(executable):
    stat = executable.stat()
    version, _ = manual_runtime_identity(executable, stat.st_mtime_ns, stat.st_size)
    return "v" + version.lstrip("v")


def current_runtime_label(root):
    try:
        executable, source = resolve_runtime(root)
        if source == "managed":
            current = managed_runtime(root / ".runtime", load_runtime_release(root))
            if current:
                return release_label(current[1])
        return f"Tela {executable_version(executable)} · {executable}"
    except (OSError, RuntimeError):
        return None


def release_label(release):
    return f"Tela {release['version']} · {runtime_build(release)}"


def preview_change(root, on_progress, target):
    on_progress({"event": "progress", "phase": "confirm", "current": current_runtime_label(root),
                 "target": target})


def verify_managed_runtime(directory, release, on_progress):
    abi = verify_runtime(directory, release)
    executable = directory / "bin" / ("tela.exe" if sys.platform == "win32" else "tela")
    on_progress({"event": "progress", "phase": "cuda"})
    probe_tela_runtime(executable)
    return abi


def update_runtime_status(on_progress, *, build=None, downloader=None):
    if not _runtime_update_lock.acquire(blocking=False):
        raise RuntimeError("A Tela update is already running on this ComfyUI server.")
    try:
        if reason := management_blocker(load_runtime_release(Path(__file__).resolve().parent)):
            raise RuntimeError(reason)
        previous = runtime_cache_key()
        root = Path(__file__).resolve().parent
        update_runtime(root, build=build, on_progress=on_progress, downloader=downloader,
                       before_install=lambda item: preview_change(root, on_progress, release_label(item)),
                       verify=lambda directory, release: verify_managed_runtime(directory, release, on_progress))
        if runtime_cache_key() != previous:
            release_all_workers()
        return check_runtime_status(on_progress)
    finally:
        _runtime_update_lock.release()


def rollback_runtime_status(on_progress):
    if not _runtime_update_lock.acquire(blocking=False):
        raise RuntimeError("A Tela update is already running on this ComfyUI server.")
    try:
        if reason := management_blocker(load_runtime_release(Path(__file__).resolve().parent)):
            raise RuntimeError(reason)
        previous = runtime_cache_key()
        root = Path(__file__).resolve().parent

        def confirm_and_verify(directory, release):
            preview_change(root, on_progress, release_label(release))
            return verify_managed_runtime(directory, release, on_progress)

        rollback_runtime(root, verify=confirm_and_verify)
        if runtime_cache_key() != previous:
            release_all_workers()
        return check_runtime_status(on_progress)
    finally:
        _runtime_update_lock.release()


def pick_local_executable():
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("runtime_picker.py"))],
                                capture_output=True, encoding="utf-8", errors="replace",
                                creationflags=flags, timeout=180, check=True)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise RuntimeError("Could not open or complete the server desktop picker. On a headless server "
                           "set TELA_EXECUTABLE before starting ComfyUI.") from error


def select_local_runtime(root, on_progress):
    catalog = runtime_catalog(root)
    if not catalog:
        raise RuntimeError("Manual builds require Windows or Linux.")
    on_progress({"event": "progress", "phase": "picker"})
    chosen = pick_local_executable()
    if not chosen:
        return
    executable = Path(chosen)
    expected = "tela.exe" if sys.platform == "win32" else "tela"
    if not executable.is_absolute() or executable.name.lower() != expected or not executable.is_file():
        raise RuntimeError(f"Choose the installed {expected} inside the trusted runtime folder.")
    on_progress({"event": "progress", "phase": "verify"})
    executable = executable.resolve()
    _verify_runtime_files(executable, None)
    require_approved_executable(executable, approved_runtime_releases(catalog))
    version = executable_version(executable)
    preview_change(root, on_progress, f"Tela {version} · {executable}")
    on_progress({"event": "progress", "phase": "cuda"})
    gpu = probe_tela_runtime(executable)
    if gpu.get("version", "").lstrip("v") != version.lstrip("v"):
        raise RuntimeError("The selected Tela version changed during verification. Select it again.")
    _verify_runtime_files(executable, None, abi=gpu["abi_version"])
    write_selection(root / ".runtime" / MANUAL_RUNTIME, {"executable": str(executable)})


def import_official_archive(root, archive, on_progress):
    catalog = load_runtime_release(root)
    if not catalog:
        raise RuntimeError("Official archives are x86_64 only. Select your own executable instead.")
    if reason := management_blocker(catalog):
        raise RuntimeError(reason)
    on_progress({"event": "progress", "phase": "checksum"})
    checksum = archive_sha256(archive)
    release = next((r for r in approved_runtime_releases(catalog) if r["sha256"] == checksum), None)
    if not release:
        raise RuntimeError("SHA-256 mismatch. Choose an unmodified, supported official Tela archive for "
                           "the server OS. For a custom build, select the extracted executable locally.")
    if reason := cuda_build_error(runtime_build(release), detect_cuda_driver_version()):
        raise RuntimeError(reason)
    preview_change(root, on_progress, release_label(release))
    runtime = root / ".runtime"
    current = managed_runtime(runtime, catalog)
    key = runtime_key(release)
    existing = installed_runtimes(runtime, catalog).get(key)
    if existing:
        verify_managed_runtime(existing[0], release, on_progress)
    else:
        installed = install_runtime(runtime, release, offline_archive=archive, offline_only=True,
                                    verify=lambda path, item: verify_managed_runtime(path, item, on_progress),
                                    on_progress=on_progress)
        if not installed:
            raise RuntimeError("Could not install the selected Tela archive.")
    if not current or key != runtime_key(current[1]):
        activate_runtime(runtime, key, runtime_key(current[1]) if current else None)


def local_runtime_status(on_progress, *, action, archive=None):
    root = Path(__file__).resolve().parent
    try:
        with _runtime_update_lock:
            if os.environ.get("TELA_EXECUTABLE"):
                raise RuntimeError(external_notice("TELA_EXECUTABLE"))
            previous = runtime_cache_key()
            if action == "archive":
                import_official_archive(root, archive, on_progress)
            elif action == "pick":
                select_local_runtime(root, on_progress)
            elif action == "disconnect":
                (root / ".runtime" / MANUAL_RUNTIME).unlink(missing_ok=True)
            if runtime_cache_key() != previous:
                release_all_workers()
            return check_runtime_status(on_progress)
    finally:
        if archive is not None:
            discard_archive(archive)


# Runtime archives come over HTTPS only. Tests widen this to reach a local test server.
DOWNLOAD_SCHEMES = ("https",)


class ChangeCancelled(Exception):
    pass


class RuntimeJob:
    def __init__(self, action, operation, build=None):
        self.action = action
        self.build = build
        self.token = secrets.token_urlsafe(24)
        self.decision = Event()
        self.accepted = False
        self.transfer = None
        self.event = {"event": "progress", "phase": {"rollback": "rollback", "pick": "picker",
                      "archive": "checksum"}.get(action, "release")}
        self.changed = asyncio.Event()
        self.task = asyncio.create_task(self.run(operation))

    @property
    def running(self):
        return self.event["event"] == "progress" and not self.task.done()

    def publish(self, event):
        self.event = event
        self.changed.set()
        self.changed = asyncio.Event()

    async def download(self, url, archive, partial=None):
        """Only the transfer is interruptible. The installer owns staging and cleanup.

        The body goes to the partial file next to the installed runtimes (install.partial_path) and moves to
        archive once complete. A cancelled or dropped transfer leaves the partial file and its .json state
        behind, and the next update resumes it with Range and If-Range; install.download_archive follows the
        same rules for the command-line installer."""
        parsed = urlsplit(url)
        if parsed.scheme not in DOWNLOAD_SCHEMES or not parsed.hostname:
            raise ValueError("Tela runtime downloads require an HTTPS URL.")
        partial = Path(partial) if partial is not None else archive.with_name(archive.name + PARTIAL_SUFFIX)
        self.transfer = asyncio.current_task()
        self.publish({"event": "progress", "phase": "connecting"})
        received = resumed = total = 0
        progress_timer = None
        loop = asyncio.get_running_loop()

        def report_download():
            nonlocal progress_timer
            progress_timer = None
            if self.event.get("phase") != "cancelling":
                event = {"event": "progress", "phase": "download", "received": received, "total": total}
                if resumed:
                    event["resumed"] = resumed
                self.publish(event)

        def finish():
            os.replace(partial, archive)
            discard_partial(partial)

        try:
            timeout = ClientTimeout(total=None, connect=60, sock_read=60)
            for attempt in range(2):
                received, state = read_partial(partial, url)
                headers = {"Accept-Encoding": "identity", **resume_headers(received, state)}
                async with ClientSession(timeout=timeout, trust_env=True, auto_decompress=False,
                                         headers=headers) as session:
                    async with session.get(url) as response:
                        if response.url.scheme not in DOWNLOAD_SCHEMES:
                            raise RuntimeError("Tela runtime downloads require HTTPS.")
                        if response.status == 416 and received and attempt == 0:
                            plan = "retry"
                        else:
                            response.raise_for_status()
                            plan, total = response_plan(response.status, response.headers, received)
                        if plan == "retry":
                            if attempt:
                                raise RuntimeError("Tela download failed: the server did not continue the partial file.")
                            logger.info("Tela download: the server could not continue %s; starting over", partial.name)
                            discard_partial(partial)
                            continue
                        if plan == "restart":
                            received = 0
                        resumed = received
                        write_partial_state(partial, url, response.headers, total)
                        report_download()
                        with partial.open("ab" if plan == "append" else "wb") as target:
                            async for chunk in response.content.iter_chunked(256 * 1024):
                                # Finish the current disk write before closing or removing the file.
                                write = loop.run_in_executor(None, target.write, chunk)
                                try:
                                    await asyncio.shield(write)
                                except asyncio.CancelledError:
                                    await write
                                    raise
                                received += len(chunk)
                                if progress_timer is None:
                                    progress_timer = loop.call_later(.2, report_download)
                        if total and received != total:
                            raise RuntimeError(f"Tela download ended after {received} of {total} bytes. "
                                               "Run Update Tela again to resume it.")
                        break
        except asyncio.CancelledError:
            raise ChangeCancelled from None
        except (ClientError, asyncio.TimeoutError) as error:
            raise RuntimeError(f"Tela download failed: {str(error) or 'connection timed out'}") from error
        finally:
            if progress_timer is not None:
                progress_timer.cancel()
            self.transfer = None
        await loop.run_in_executor(None, finish)
        self.publish({"event": "progress", "phase": "checksum"})

    async def run(self, operation):
        loop = asyncio.get_running_loop()

        def download(url, archive, on_progress, partial=None):
            # Wait for the coroutine to unwind before leaving install_runtime's staging directory.
            asyncio.run_coroutine_threadsafe(self.download(url, archive, partial), loop).result()

        def report(event):
            loop.call_soon_threadsafe(self.publish, event)
            if event.get("phase") == "confirm":
                if not self.decision.wait(CONFIRM_TIMEOUT) or not self.accepted:
                    raise ChangeCancelled

        logger.info("Tela runtime %s started", self.action)
        try:
            if self.action == "update":
                operation = partial(operation, downloader=download)
            result = await asyncio.to_thread(operation, report)
        except ChangeCancelled:
            logger.info("Tela runtime %s cancelled", self.action)
            self.publish({"event": "cancelled"})
        except (RuntimeError, OSError) as error:
            logger.warning("Tela runtime %s failed: %s", self.action, error)
            self.publish({"event": "error", "status": str(error)})
        except Exception:
            logger.exception("Tela runtime %s failed", self.action)
            self.publish({"event": "error", "status": f"Runtime {self.action} failed. See the ComfyUI server log."})
        else:
            logger.info("Tela runtime %s completed (ready=%s)", self.action, result["runtime_ready"])
            self.publish({"event": "result", **result})

    async def stream(self, request, *, owner=False):
        response = await runtime_stream(request)
        try:
            while True:
                event, changed = self.event, self.changed
                if owner and self.transfer and event.get("phase") in ("connecting", "download"):
                    event = {**event, "token": self.token}
                if event.get("phase") == "confirm":
                    if owner:
                        event = {**event, "token": self.token, "action": self.action}
                    else:
                        event = {"event": "progress", "phase": "waiting"}
                await response.write((json.dumps(event) + "\n").encode("utf-8"))
                if event["event"] != "progress":
                    break
                while not changed.is_set():
                    try:
                        await asyncio.wait_for(changed.wait(), UPDATE_HEARTBEAT)
                    except asyncio.TimeoutError:
                        await response.write(b'{"event":"heartbeat"}\n')
        except ConnectionResetError:
            logger.info("Tela runtime %s client disconnected", self.action)
        finally:
            if owner and not self.decision.is_set():
                self.decision.set()
        return response


async def runtime_stream(request):
    response = web.StreamResponse(headers={
        "Content-Type": "application/x-ndjson",
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",
    })
    await response.prepare(request)
    return response


def install_media_status(on_progress, archive=None):
    try:
        install_tools(Path(__file__).resolve().parent, on_progress, archive=archive)
        return check_runtime_status(on_progress)
    finally:
        if archive is not None:
            discard_archive(archive)


async def receive_archive(request, *, media=False):
    # Use a generated name, never a browser path or filename. Only catalog hashes reach extraction.
    global _runtime_job, _receiving_archive
    root = Path(__file__).resolve().parent
    if media and (not media_package() or request.content_length != media_package()["size"]):
        return web.json_response({"status": "Select the original FFmpeg archive for this server."}, status=400)
    if not media and not load_runtime_release(root):
        return web.json_response({"status": "Official packages require x86_64. Choose a local executable."}, status=400)
    if not request.content_length or request.content_length > MAX_ARCHIVE_BYTES:
        return web.json_response({"status": "Choose a non-empty archive up to 2 GiB."}, status=413)
    _receiving_archive = True
    archive = None
    try:
        runtime = root / ".runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        suffix = ".tar.gz" if sys.platform == "linux" else ".zip"
        with NamedTemporaryFile(dir=runtime, suffix=suffix, prefix="upload-", delete=False) as output:
            archive = Path(output.name)
            received = 0
            async for chunk in request.content.iter_chunked(1024 * 1024):
                received += len(chunk)
                if received > request.content_length:
                    raise RuntimeError("Unexpected archive size.")
                await asyncio.to_thread(output.write, chunk)
            if received != request.content_length:
                raise RuntimeError("Incomplete upload. Please select the archive again.")
        if media:
            _runtime_job = RuntimeJob("media_archive", partial(install_media_status, archive=archive))
        else:
            operation = partial(local_runtime_status, action="archive", archive=archive)
            _runtime_job = RuntimeJob("archive", operation)
        archive = None  # The job owns cleanup even if the browser disconnects.
    except (OSError, RuntimeError) as error:
        denied = isinstance(error, PermissionError) or windows_access_error(error)
        status = media_permission_hint(root, error) if media and denied else str(error)
        return web.json_response({"status": status}, status=400)
    finally:
        _receiving_archive = False
        if archive is not None:
            discard_archive(archive)
    return await _runtime_job.stream(request, owner=True)


async def check_runtime_endpoint(request):
    global _runtime_job
    action = request.query.get("action")
    local = request.remote in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
    if action == "cancel_download":
        job = _runtime_job
        if (not job or not job.running or job.action != "update" or not job.transfer
                or job.event.get("phase") not in ("connecting", "download")
                or request.headers.get("X-Mie-Tela-Token") != job.token):
            return web.json_response({"status": "This download is no longer cancellable."}, status=409)
        job.publish({"event": "progress", "phase": "cancelling"})
        job.transfer.cancel()
        return web.json_response({"accepted": True})
    if action in ("confirm", "cancel"):
        job = _runtime_job
        if (not job or not job.running or job.event.get("phase") != "confirm" or job.decision.is_set()
                or request.headers.get("X-Mie-Tela-Token") != job.token):
            return web.json_response({"status": "This runtime change is no longer pending."}, status=409)
        job.accepted = action == "confirm"
        job.decision.set()
        return web.json_response({"accepted": job.accepted})
    if action == "end_process":
        if request.headers.get("X-Mie-Tela-Local") != "1" or not local:
            return web.json_response({"status": "End leftover Tela processes from the Check Runtime panel in a browser "
                                                "on the server itself."}, status=403)
        try:
            pid = int(request.query.get("pid", ""))
        except ValueError:
            return web.json_response({"status": "A process id is required."}, status=400)
        try:
            ended = await asyncio.to_thread(end_tela_process, pid, request.query.get("started") or None)
        except (LookupError, PermissionError) as error:
            return web.json_response({"status": str(error)}, status=409)
        return web.json_response({"ended": True, "pid": pid, "name": ended["name"]})
    if _receiving_archive:
        return web.json_response({"status": "A Tela archive is being uploaded."}, status=409)
    if action in ("archive", "pick", "disconnect", "media_install", "media_archive"):
        if request.headers.get("X-Mie-Tela-Local") != "1":
            return web.json_response({"status": "Use the Tela Check Runtime panel."}, status=403)
        if _runtime_job is not None and _runtime_job.running:
            return web.json_response({"status": "Wait for the current Tela operation to finish."}, status=409)
        if action in ("archive", "media_archive"):
            return await receive_archive(request, media=action == "media_archive")
        if action == "media_install":
            _runtime_job = RuntimeJob(action, install_media_status)
            return await _runtime_job.stream(request, owner=True)
        if not local:
            return web.json_response({"status": "Open ComfyUI on localhost at the server or set TELA_EXECUTABLE "
                                     "there. Remote clients can import official archives."}, status=403)
        _runtime_job = RuntimeJob(action, partial(local_runtime_status, action=action))
        return await _runtime_job.stream(request, owner=True)
    build = request.query.get("cuda") if action == "update" else None
    if action == "builds":
        if _runtime_job is not None and _runtime_job.running:
            return web.json_response({"busy": True})
        options = await asyncio.to_thread(runtime_build_choices, Path(__file__).resolve().parent)
        return web.json_response({**options, "local": local, "executable": "tela.exe" if sys.platform == "win32" else "tela"})
    if action == "status" and _runtime_job is not None:
        return await _runtime_job.stream(request)
    if _runtime_job is not None and _runtime_job.running:
        if action in ("update", "rollback") and (action != _runtime_job.action
                                                   or (build is not None and build != _runtime_job.build)):
            return web.json_response({"status": "Wait for the current Tela operation to finish."}, status=409)
        return await _runtime_job.stream(request)
    if action in ("update", "rollback"):
        operation = update_runtime_status if action == "update" else rollback_runtime_status
        if build is not None:
            operation = partial(operation, build=build)
        _runtime_job = RuntimeJob(action, operation, build)
        return await _runtime_job.stream(request, owner=True)

    response = await runtime_stream(request)
    label = "check"
    timeout = 30
    loop = asyncio.get_running_loop()
    events = asyncio.Queue()
    stopped = Event()
    logger.info("Tela runtime %s started", label)

    def report(event):
        if stopped.is_set():
            raise InterruptedError(f"The runtime {label} request ended.")
        loop.call_soon_threadsafe(events.put_nowait, event)

    async def inspect():
        try:
            result = await asyncio.to_thread(check_runtime_status, report)
        except InterruptedError:
            if not stopped.is_set():
                events.put_nowait({"event": "error", "status": f"Runtime {label} was interrupted."})
        except (RuntimeError, OSError) as error:
            logger.warning("Tela runtime %s failed: %s", label, error)
            events.put_nowait({"event": "error", "status": str(error)})
        except Exception:
            logger.exception("Tela runtime %s failed", label)
            events.put_nowait({"event": "error", "status": f"Runtime {label} failed. See the ComfyUI server log."})
        else:
            logger.info("Tela runtime %s completed (ready=%s)", label, result["runtime_ready"])
            events.put_nowait({"event": "result", **result})

    worker = asyncio.create_task(inspect())
    try:
        while True:
            try:
                event = await asyncio.wait_for(events.get(), timeout=timeout)
            except asyncio.TimeoutError:
                logger.warning("Tela runtime %s stopped reporting progress", label)
                event = {"event": "error", "status": f"Runtime {label} reported no progress for {timeout} seconds."}
            await response.write((json.dumps(event) + "\n").encode("utf-8"))
            if event["event"] != "progress":
                break
    except ConnectionResetError:
        logger.info("Tela runtime %s client disconnected", label)
    finally:
        stopped.set()
        worker.cancel()
    return response


async def refmod_info_endpoint(request):
    from safetensors import SafetensorError
    from .refmod_options import file_entries
    from .refmod_replay import file_counts

    name = request.query.get("file")

    def inspect_file():
        # Reuse the node's catalog lookup. Never open a path supplied by the client.
        entry = next(file_entries(name, 1., 1, "[]"), None)
        return file_counts(entry.source) if entry else None

    try:
        counts = await asyncio.to_thread(inspect_file)
    except (OSError, ValueError, TypeError, SafetensorError, RecursionError):
        counts = None
    return web.json_response(counts, headers={"Cache-Control": "no-store"})


def register_routes(server_instance=None):
    instance = server_instance if server_instance is not None else getattr(PromptServer, "instance", None)
    if instance is None or getattr(instance, "routes", None) is None:
        return False
    key = id(instance)
    if key in _registered_servers:
        return False
    instance.routes.post("/mie/tela/check-runtime")(check_runtime_endpoint)
    instance.routes.get("/mie/tela/refmod-info")(refmod_info_endpoint)
    instance.add_on_prompt_handler(normalize_prompt_model_paths)
    _registered_servers.add(key)
    return True


register_routes()


class TelaCheckRuntime(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaCheckRuntime",
            display_name="Tela Check Runtime 🐑",
            category="Mie/Tela",
            description="Check Tela, CUDA and media tools. Install missing FFmpeg tools from the panel.",
            is_output_node=True,
            outputs=[
                io.Boolean.Output("runtime_ready"),
                io.String.Output("status"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls):
        return float("nan")

    @classmethod
    def execute(cls):
        result = check_runtime_status()
        status = result["status"]
        return io.NodeOutput(
            result["runtime_ready"],
            status,
            ui={"text": (status,), "tela_runtime": (result,)},
        )
