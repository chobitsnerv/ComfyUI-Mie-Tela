"""Leftover Tela processes: list them for Check Runtime and end one only on an explicit request.

A ComfyUI that was killed while Tela ran can leave a ``tela.exe`` render or a resident worker
(``python latent_worker.py --worker``) alive and holding VRAM. This module lists Tela processes of the
machine, marks the ones this ComfyUI session owns (its resident workers and running renders, or any live
child of this process), and ends a process only when the panel asks for that exact process id and start
time. Nothing here runs on its own.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import PureWindowsPath
import signal
import subprocess
import sys

from .backend import active_process_pids, logger
from .residency import worker_pids

TELA_NAMES = {"tela", "tela.exe"}
WORKER_MARK = "latent_worker.py"
_PS_SCRIPT = (
    "$items = Get-CimInstance Win32_Process -Filter \"Name='tela.exe' OR CommandLine LIKE '%latent_worker.py%'\" "
    "| Select-Object ProcessId, ParentProcessId, Name, CommandLine, @{n='Created';e={$_.CreationDate.ToString('o')}}; "
    "ConvertTo-Json -InputObject @($items) -Compress"
)
_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def is_tela_process(name: str, command: str) -> bool:
    """A Tela executable, or a Python process running the plugin's worker script."""
    base = PureWindowsPath(name).name.lower() if name else ""
    if base in TELA_NAMES:
        return True
    return base.startswith("python") and WORKER_MARK in (command or "")


def parse_windows_processes(text: str) -> list[dict]:
    try:
        items = json.loads(text or "[]")
    except ValueError:
        return []
    if isinstance(items, dict):
        items = [items]
    records = []
    for item in items if isinstance(items, list) else []:
        try:
            records.append({"pid": int(item["ProcessId"]), "parent": int(item.get("ParentProcessId") or 0),
                            "name": str(item.get("Name") or ""), "command": str(item.get("CommandLine") or ""),
                            "started": str(item.get("Created") or "")})
        except (KeyError, TypeError, ValueError):
            continue
    return records


def parse_posix_processes(text: str, now: datetime | None = None) -> list[dict]:
    """Lines of ``ps -eo pid=,ppid=,etimes=,args=``."""
    now = now or datetime.now(timezone.utc).astimezone()
    records = []
    for line in (text or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid, parent, elapsed = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        command = parts[3].strip()
        started = (now - timedelta(seconds=elapsed)).replace(microsecond=0).isoformat()
        records.append({"pid": pid, "parent": parent, "name": os.path.basename(command.split(" ", 1)[0]),
                        "command": command, "started": started})
    return records


def enumerate_processes() -> list[dict]:
    """Every process of the machine that may be Tela, as raw records; empty when the tools are missing."""
    try:
        if os.name == "nt":
            encoded = base64.b64encode(_PS_SCRIPT.encode("utf-16-le")).decode("ascii")
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                    capture_output=True, text=True, timeout=30, creationflags=_FLAGS, check=False)
            return parse_windows_processes(result.stdout)
        result = subprocess.run(["ps", "-eo", "pid=,ppid=,etimes=,args="], capture_output=True, text=True,
                                timeout=30, check=False)
        return parse_posix_processes(result.stdout)
    except (OSError, subprocess.SubprocessError) as error:
        logger.debug("[Mie-Tela] Could not list processes: %s", error)
        return []


def parse_gpu_memory(text: str) -> dict[int, int | None]:
    """``nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits``; [N/A] becomes None."""
    usage = {}
    for line in (text or "").splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        try:
            usage[pid] = int(float(parts[1]))
        except ValueError:
            usage[pid] = None
    return usage


def gpu_memory_by_pid() -> dict[int, int | None]:
    try:
        result = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=15, creationflags=_FLAGS, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    return parse_gpu_memory(result.stdout) if result.returncode == 0 else {}


def list_tela_processes(*, raw=None, own_pid=None, tracked=None, memory=None) -> list[dict]:
    """Tela processes of the machine, oldest first, each marked ``owned`` when this ComfyUI session runs it."""
    raw = enumerate_processes() if raw is None else raw
    own_pid = os.getpid() if own_pid is None else own_pid
    if tracked is None:
        tracked = set(active_process_pids()) | set(worker_pids())
    processes = []
    for record in raw:
        if record["pid"] == own_pid or not is_tela_process(record["name"], record["command"]):
            continue
        owned = record["pid"] in tracked or record["parent"] == own_pid
        processes.append({**record, "owned": owned, "vram_mb": None})
    if processes:
        usage = gpu_memory_by_pid() if memory is None else memory
        for process in processes:
            process["vram_mb"] = usage.get(process["pid"])
    return sorted(processes, key=lambda item: (item["started"], item["pid"]))


def describe_tela_processes(processes) -> str:
    leftovers = [item for item in processes if not item["owned"]]
    owned = len(processes) - len(leftovers)
    note = f" ({owned} belong to this ComfyUI session)" if owned else ""
    if not leftovers:
        return f"Leftover Tela processes: none{note}."
    parts = []
    for item in leftovers:
        text = f"pid {item['pid']} {item['name']} started {item['started'][:19].replace('T', ' ')}"
        if item["vram_mb"] is not None:
            text += f" · {item['vram_mb'] / 1024:.1f} GiB VRAM"
        parts.append(text)
    return f"Leftover Tela processes: {'; '.join(parts)}{note}."


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=_FLAGS, check=False, timeout=30)
    else:
        os.kill(pid, signal.SIGKILL)


def end_tela_process(pid: int, started: str | None, *, processes=None, kill=None) -> dict:
    """End the leftover Tela process the panel named; the id and start time must still match a listed one."""
    processes = list_tela_processes() if processes is None else processes
    match = next((item for item in processes if item["pid"] == pid), None)
    if match is None:
        raise LookupError(f"No Tela process with pid {pid} is running any more.")
    if match["owned"]:
        raise PermissionError(f"pid {pid} belongs to this ComfyUI session; cancel its job or use Unload Models instead.")
    if started and match["started"] != started:
        raise LookupError(f"pid {pid} was reused by another process since the panel listed it; check again.")
    (kill or _kill)(pid)
    logger.warning("[Mie-Tela] Ended leftover Tela process pid=%s (%s) on request from the Check Runtime panel.",
                   pid, match["name"])
    return match
