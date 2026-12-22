"""Load native Save Latent files from the configured ComfyUI output directory."""

import os
from pathlib import Path, PureWindowsPath

import folder_paths
from comfy_api.latest import io

SELECT = "Select a .latent file"


def output_latents(suffix=".latent", accept=None):
    """Files under ComfyUI output with the suffix, relative POSIX paths, links skipped; accept filters by path."""
    root = Path(folder_paths.get_output_directory()).resolve()
    files = []
    for parent, dirs, names in os.walk(root):
        directory = Path(parent)
        # Don't descend into links or Windows junctions, including cycles.
        dirs[:] = [d for d in dirs if os.path.realpath(directory / d) == str(directory / d)]
        for name in names:
            if name.lower().endswith(suffix):
                path = directory / name
                if not path.is_symlink() and path.is_file() and (accept is None or accept(path)):
                    files.append(path.relative_to(root).as_posix())
    return sorted(files, key=str.casefold)


def output_path(latent, suffix=".latent", placeholder=SELECT):
    if not latent or latent == placeholder:
        raise ValueError("Save a latent, click Refresh Latents and select a file from output.")
    if (not isinstance(latent, str) or "\x00" in latent or ":" in latent or PureWindowsPath(latent).anchor
            or ".." in PureWindowsPath(latent).parts or not latent.lower().endswith(suffix)):
        raise ValueError(f"Select a relative {suffix} file inside ComfyUI output.")
    root = Path(folder_paths.get_output_directory()).resolve()
    path = root / latent
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"Output latent unavailable: {latent!r}. Click Refresh Latents and select a file.")
    return path


class TelaLoadLatentFromOutput(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaLoadLatentFromOutput",
            display_name="Tela Load Latent From Output 🐑",
            category="Mie/Tela",
            description="Load a video or audio latent saved by ComfyUI Save Latent. For input, use Load Latent.",
            inputs=[io.Combo.Input("latent", options=[SELECT, *output_latents()], default=SELECT,
                                   tooltip="Relative to output. Refresh after saving and choose the matching take.")],
            outputs=[io.Latent.Output()],
        )

    @classmethod
    def validate_inputs(cls, latent):
        try:
            output_path(latent)
        except (ValueError, OSError, RuntimeError) as exc:
            return str(exc)
        return True

    @classmethod
    def fingerprint_inputs(cls, latent):
        path = output_path(latent)
        stat = path.stat()
        return str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino

    @classmethod
    def execute(cls, latent):
        from nodes import LoadLatent

        path = output_path(latent)
        relative = path.relative_to(Path(folder_paths.get_output_directory()).resolve()).as_posix()
        # Use the native loader's format version handling, including legacy scaling.
        return io.NodeOutput(LoadLatent().load(relative + " [output]")[0])
