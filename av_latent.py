"""Save and load H3 latents as Tela `tela_av_latent_v1` safetensors files under ComfyUI output."""

import json
from pathlib import Path
import re
import struct

import folder_paths
import torch
from comfy_api.latest import io, ui
from comfy_execution.graph_utils import ExecutionBlocker

from .output_latent import output_latents, output_path
from .refine_request import align_audio_latent, matches_audio_grid, split_latents, video_geometry

FORMAT = "tela_av_latent_v1"
SUFFIX = ".safetensors"
SELECT = "Select a .safetensors file"
DEFAULT_PREFIX = "latents/Tela/av_latent"
HEADER_LIMIT = 64 * 1024 * 1024  # the safetensors header is JSON; anything larger is not one of these files


def plugin_version():
    try:
        text = Path(__file__).with_name("pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    return match[1] if match else "unknown"


def read_header(path):
    """The safetensors header as a dict, or None when the file is not a readable safetensors file."""
    try:
        with open(path, "rb") as stream:
            prefix = stream.read(8)
            if len(prefix) != 8:
                return None
            (length,) = struct.unpack("<Q", prefix)
            if not 0 < length <= HEADER_LIMIT:
                return None
            header = json.loads(stream.read(length).decode("utf-8"))
    except (OSError, ValueError):
        return None
    return header if isinstance(header, dict) else None


def is_av_latent_file(path):
    header = read_header(path)
    metadata = header.get("__metadata__") if header else None
    return isinstance(metadata, dict) and metadata.get("format") == FORMAT and "video" in header


def output_av_latents():
    return output_latents(SUFFIX, accept=is_av_latent_file)


def output_av_path(latent):
    path = output_path(latent, SUFFIX, SELECT)
    if not is_av_latent_file(path):
        raise ValueError(f"{latent} is not a {FORMAT} file. Save one with Tela Save AV Latent or tela render --decode=off.")
    return path


def workflow_metadata(hidden):
    """The prompt and workflow entries ComfyUI's Save Latent writes, unless metadata is disabled."""
    try:
        from comfy.cli_args import args
        if getattr(args, "disable_metadata", False):
            return {}
    except ImportError:
        pass
    metadata = {}
    prompt = getattr(hidden, "prompt", None)
    if prompt is not None:
        metadata["prompt"] = json.dumps(prompt)
    extra = getattr(hidden, "extra_pnginfo", None)
    if isinstance(extra, dict):
        for key, value in extra.items():
            metadata[key] = json.dumps(value)
    return metadata


def av_latent_tensors(samples):
    """Tela's tensors and the canvas facts for one plugin LATENT (video alone or nested with audio)."""
    video, audio = split_latents(samples)
    width, height, frames = video_geometry(video)
    tensors = {"video": video[0].detach().to(device="cpu", dtype=torch.float32).contiguous()}
    steps = 0
    if audio is not None and audio.shape[-1]:
        tensors["audio"] = audio[0].detach().to(device="cpu", dtype=torch.float32).contiguous()
        steps = int(audio.shape[-1])
    return tensors, {"width": width, "height": height, "frames": frames, "audio_steps": steps}


def save_av_latent(path, samples, *, hidden=None, extra=None):
    """Write one tela_av_latent_v1 file; returns the canvas facts that went into its metadata.

    `extra` adds string metadata entries, for example the segment cache key.
    """
    from safetensors.torch import save_file

    tensors, facts = av_latent_tensors(samples)
    metadata = {"format": FORMAT, "family": "h3",
                "tela": json.dumps({"plugin": "ComfyUI-Mie-Tela", "plugin_version": plugin_version(), **facts})}
    metadata.update(workflow_metadata(hidden))
    metadata.update({str(key): str(value) for key, value in (extra or {}).items()})
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    save_file(tensors, str(path), metadata=metadata)
    return facts


def load_av_latent(path):
    """The plugin LATENT dict for the video and the [1, 32, 2, steps] audio latent (or None) in a file."""
    from safetensors.torch import load_file

    tensors = load_file(str(path))
    video = tensors.get("video")
    if not isinstance(video, torch.Tensor) or video.ndim != 4 or video.shape[0] != 24:
        raise ValueError(f"{Path(path).name} holds no H3 video latent shaped [24, T, H, W].")
    if video.shape[1] == 1:
        raise ValueError(f"{Path(path).name} is a still-image latent. The video samplers need 5 × n + 2 time steps.")
    video = video.to(torch.float32).unsqueeze(0)
    frames = video_geometry(video)[2]
    audio = tensors.get("audio")
    if audio is None:
        return {"samples": video}, None
    if audio.ndim != 3 or tuple(audio.shape[:2]) != (32, 2) or not audio.shape[-1]:
        raise ValueError(f"{Path(path).name} holds an audio latent that is not shaped [32, 2, steps].")
    audio = audio.to(torch.float32).unsqueeze(0)
    if not matches_audio_grid(audio, frames):
        audio = align_audio_latent(audio, frames)
    return {"samples": video}, audio


class TelaSaveAVLatent(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaSaveAVLatent", display_name="Tela Save AV Latent 🐑", category="Mie/Tela",
            description="Write a video latent, with its audio latent when AV Latent is connected, as one "
                        "tela_av_latent_v1 safetensors file under ComfyUI output. Tela's CLI reads the file as --canvas.",
            is_output_node=True,
            inputs=[
                io.Latent.Input("samples", display_name="Video or AV Latent",
                                tooltip="Connect video_latent for the picture alone or AV Latent to keep the audio latent."),
                io.String.Input("filename_prefix", default=DEFAULT_PREFIX,
                                tooltip="Relative to ComfyUI output. Subfolders are created and a counter is appended."),
            ],
            hidden=[io.Hidden.prompt, io.Hidden.extra_pnginfo],
            outputs=[io.String.Output("path", tooltip="The saved file, relative to ComfyUI output.")],
        )

    @classmethod
    def execute(cls, samples, filename_prefix=DEFAULT_PREFIX):
        if not isinstance(filename_prefix, str) or not filename_prefix.strip():
            raise ValueError(f"Enter a filename prefix such as {DEFAULT_PREFIX}.")
        folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix.strip(), folder_paths.get_output_directory())
        name = f"{filename}_{counter:05}_{SUFFIX}"
        facts = save_av_latent(Path(folder) / name, samples, hidden=cls.hidden)
        relative = (Path(subfolder) / name).as_posix() if subfolder else name
        sound = f"{facts['audio_steps']} audio steps" if facts["audio_steps"] else "no audio latent"
        return io.NodeOutput(relative, ui=ui.PreviewText(
            f"Saved output/{relative} ({facts['frames']} frames at {facts['width']} × {facts['height']}, {sound})"))


class TelaLoadAVLatent(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MieTelaLoadAVLatent", display_name="Tela Load AV Latent 🐑", category="Mie/Tela",
            description="Load a tela_av_latent_v1 safetensors file from ComfyUI output: Tela Save AV Latent files "
                        "and tela render --decode=off results.",
            inputs=[io.Combo.Input("latent", options=[SELECT, *output_av_latents()], default=SELECT,
                                   tooltip="Relative to output. Click Refresh Latents after saving.")],
            outputs=[io.Latent.Output("video_latent"),
                     io.Latent.Output("av_latent", display_name="AV Latent",
                                      tooltip="Video and audio latents together. Blocked when the file holds no audio latent.")],
        )

    @classmethod
    def validate_inputs(cls, latent):
        try:
            output_av_path(latent)
        except (ValueError, OSError, RuntimeError) as exc:
            return str(exc)
        return True

    @classmethod
    def fingerprint_inputs(cls, latent):
        path = output_av_path(latent)
        stat = path.stat()
        return str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino

    @classmethod
    def execute(cls, latent):
        from comfy.nested_tensor import NestedTensor

        video, audio = load_av_latent(output_av_path(latent))
        if audio is None:
            av_latent = ExecutionBlocker(f"{latent} holds no audio latent. Connect video_latent, or save an AV Latent.")
        else:
            av_latent = {"samples": NestedTensor((video["samples"], audio))}
        return io.NodeOutput(video, av_latent)
