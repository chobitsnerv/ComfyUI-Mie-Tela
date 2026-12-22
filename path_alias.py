"""ASCII aliases for Windows paths that Tela's DLL cannot carry in the host ANSI code page.

Tela reads the DLL's path options as UTF-8 (v0.5.20 and newer) or in the ANSI code page (older runtimes),
but still turns several paths back into narrow strings inside the engine: the model identity that keys its
caches (checkpoint, text encoder, VAEs, tokenizer, Plato key), the resolved checkpoint in the option history
and the text of its errors. On Windows that conversion fails with Win32 error 1113 for every character the
code page cannot represent, for example a Chinese folder on an English system or an emoji anywhere.

An alias is a second name for the same file that contains only ASCII characters, so both the UTF-8 and the
narrow form are identical and safe:

1. the file's 8.3 short name, when its volume keeps short names;
2. otherwise a hard link in an ASCII folder on the same volume (``<drive>:\\MieTelaAlias`` first, then
   ``%ProgramData%``, ``%LOCALAPPDATA%`` or ``%TEMP%``);
3. otherwise, when only the folders are non-ASCII, a directory junction to the file's folder.

Nothing is copied or moved. Aliases are reused by hash, listed in ``manifest.json`` beside them, and removed
once their target is gone. The worker process imports this module by file name, so it uses only the standard
library.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
from time import time

ALIAS_FOLDER = "MieTelaAlias"
MANIFEST = "manifest.json"


def code_page_representable(text: str) -> bool:
    """True when text survives a round trip through the ANSI code page, which Tela's narrow strings need."""
    if os.name != "nt":
        return True
    try:
        return text.encode("mbcs").decode("mbcs") == text
    except UnicodeError:
        return False


def short_path_name(path: str) -> str | None:
    """The 8.3 form of an existing path, or None when Windows has none to give."""
    if os.name != "nt":
        return None
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else None


def create_junction(link: Path, target: Path) -> None:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def alias_roots(path: Path) -> list[Path]:
    """ASCII folders that may hold aliases for path: its own volume first, then the usual writable places."""
    roots = []
    if path.drive and not path.drive.startswith("\\\\"):
        roots.append(Path(path.drive + "\\") / ALIAS_FOLDER)
    for name in ("ProgramData", "LOCALAPPDATA", "TEMP"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value) / ALIAS_FOLDER)
    unique = []
    for root in roots:
        if str(root).isascii() and root not in unique:
            unique.append(root)
    return unique


def _digest(path: Path) -> str:
    return hashlib.sha1(os.path.normcase(str(path)).encode("utf-8")).hexdigest()[:12]


def _load_manifest(root: Path) -> dict:
    try:
        manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        return manifest if isinstance(manifest, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_manifest(root: Path, manifest: dict) -> None:
    try:
        (root / MANIFEST).write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _record(root: Path, alias: Path, target: Path, kind: str) -> None:
    manifest = _load_manifest(root)
    manifest[str(alias)] = {"target": str(target), "kind": kind, "created": time()}
    _save_manifest(root, manifest)


def prune_aliases(root: Path) -> int:
    """Drop aliases whose target disappeared; returns how many were removed."""
    manifest = _load_manifest(root)
    removed = 0
    for alias_text, entry in list(manifest.items()):
        alias = Path(alias_text)
        target = Path(entry.get("target", "")) if isinstance(entry, dict) else None
        if target and target.exists() and alias.exists():
            continue
        try:
            if alias.is_dir():
                os.rmdir(alias)  # a junction is removed as an empty directory; its target is untouched
            elif alias.exists():
                alias.unlink()
        except OSError:
            if alias.exists():
                continue
        del manifest[alias_text]
        removed += 1
    if removed:
        _save_manifest(root, manifest)
    return removed


def ascii_alias(path_text: str, key: str = "path", *, roots=None, representable=code_page_representable,
                short_name=short_path_name, link=os.link, junction=create_junction) -> str:
    """An ASCII name for path_text that Tela can carry, or path_text itself when the code page already can."""
    if representable(path_text):
        return path_text
    path = Path(path_text)
    if not path.exists():
        raise ValueError(f"Tela's Windows DLL cannot represent the {key} path in the current ANSI code page and the "
                         f"file does not exist, so no ASCII alias can be made: {path_text}")
    short = short_name(str(path))
    if short and short.isascii() and short != str(path) and Path(short).exists():
        return short
    failures = []
    for root in (roots if roots is not None else alias_roots(path)):
        root = Path(root)
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            failures.append(f"{root}: {error.strerror or error}")
            continue
        prune_aliases(root)
        if path.is_file() and root.drive.lower() == path.drive.lower():
            alias = root / f"file_{_digest(path)}{path.suffix if path.suffix.isascii() else ''}"
            try:
                if not alias.exists():
                    link(str(path), str(alias))
                if os.path.samefile(alias, path):
                    _record(root, alias, path, "hardlink")
                    return str(alias)
                failures.append(f"{alias}: names another file")
            except OSError as error:
                failures.append(f"{alias}: {error.strerror or error}")
        if path.name.isascii():
            alias_dir = root / f"dir_{_digest(path.parent)}"
            try:
                if not alias_dir.exists():
                    junction(alias_dir, path.parent)
                candidate = alias_dir / path.name
                if candidate.exists() and os.path.samefile(candidate, path):
                    _record(root, alias_dir, path.parent, "junction")
                    return str(candidate)
                failures.append(f"{alias_dir}: does not reach {path.name}")
            except OSError as error:
                failures.append(f"{alias_dir}: {error.strerror or error}")
    detail = "; ".join(failures) if failures else "no ASCII folder is available for aliases"
    raise ValueError(f"Tela's Windows DLL cannot represent the {key} path in the current ANSI code page: {path_text}. "
                     f"No ASCII alias could be made ({detail}). Move or rename the file to a path with ASCII "
                     f"characters only, or enable 8.3 short names on its volume (fsutil 8dot3name).")
