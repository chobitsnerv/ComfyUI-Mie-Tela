"""Run Tela's H3 ABI in a separate process and transfer its native video latent or a rendered still."""

from contextlib import ExitStack, contextmanager, nullcontext, suppress
from base64 import b64encode
import ctypes as c
from io import BytesIO
import json
import locale
import math
import os
from pathlib import Path
from queue import Queue
import re
import signal
import sys
from threading import Event, Lock, Thread
import traceback
from time import monotonic


RGB = c.POINTER(c.c_uint8)
PCM = c.POINTER(c.c_float)
PIKA_KNOTS = "1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0"
SUPPORTED_H3_ABIS = (2, 4, 5)
SUPPORTED_ABI_TEXT = ", ".join(map(str, SUPPORTED_H3_ABIS))
SAME_SIZE_REFINE = "same_size"
PROGRESS_BAND_UNITS = 1000
PREVIEW_DEFAULTS = {"interval": 1.0, "size": 256, "frames": 1, "fps": 12, "decoder": "Latent2RGB"}
TAEH3_NAME = "taeh3.safetensors"
NATIVE_TAEH3 = "TAEH3 Native"
UPGRADE_TELA_HINT = "Open Tela Check Runtime and click Update Tela to install an approved runtime."
# With this option Tela may drop the DiT to make room for the decode. Only tela_set loads it again.
ONE_SHOT = "one-shot=on"


class Picture(c.Structure):
    _fields_ = [
        ("rgb", RGB), ("width", c.c_int), ("height", c.c_int),
        ("megapixels", c.c_double),
    ]


class Inputs(c.Structure):
    _fields_ = [
        ("guide", RGB), ("guide_frames", c.c_int), ("guide_width", c.c_int),
        ("guide_height", c.c_int), ("guide_fps", c.c_float),
        ("sheet", RGB), ("sheet_width", c.c_int), ("sheet_height", c.c_int),
        ("prompt", c.c_char_p), ("audio", PCM), ("audio_samples", c.c_int),
        ("audio_rate", c.c_int), ("audio_channels", c.c_int),
        ("width", c.c_int), ("height", c.c_int), ("frames", c.c_int),
        ("seed", c.c_uint64), ("request", c.c_char_p),
        ("sheets", c.POINTER(Picture)), ("sheet_count", c.c_int),
        ("prompt_neg", c.c_char_p), ("cfg_scale", c.c_float),
    ]


class GuideVideo(c.Structure):
    _fields_ = [
        ("rgb", RGB), ("frames", c.c_int), ("width", c.c_int), ("height", c.c_int),
        ("fps", c.c_float), ("megapixels", c.c_double), ("audio", PCM),
        ("audio_samples", c.c_int), ("audio_rate", c.c_int), ("audio_channels", c.c_int),
    ]


class InputsV4(Inputs):
    _fields_ = [("guides", c.POINTER(GuideVideo)), ("guide_count", c.c_int)]


class PictureV5(Picture):
    _fields_ = [("window_mask", c.c_uint64)]


class GuideVideoV5(GuideVideo):
    _fields_ = [("window_mask", c.c_uint64)]


class AudioRef(c.Structure):
    _fields_ = [("pcm", PCM), ("samples", c.c_int), ("rate", c.c_int), ("channels", c.c_int)]


class InputsV5(c.Structure):
    _fields_ = [(name, c.POINTER(PictureV5) if name == "sheets" else field)
                for name, field in Inputs._fields_] + [
        ("guides", c.POINTER(GuideVideoV5)), ("guide_count", c.c_int),
        ("audio_refs", c.POINTER(AudioRef)), ("audio_ref_count", c.c_int),
    ]


class OutputSpec(c.Structure):
    _fields_ = [
        ("fps", c.c_float), ("latent_c", c.c_int), ("latent_t", c.c_int),
        ("latent_h", c.c_int), ("latent_w", c.c_int), ("family", c.c_char_p),
    ]


class Outputs(c.Structure):
    _fields_ = [
        ("frames", RGB), ("frame_count", c.c_int), ("width", c.c_int),
        ("height", c.c_int), ("audio", PCM), ("audio_samples", c.c_int),
        ("audio_rate", c.c_int), ("latent", PCM), ("latent_floats", c.c_size_t),
        ("is_cache_hit", c.c_int), ("encode_ms", c.c_double), ("pack_ms", c.c_double),
        ("sample_ms", c.c_double), ("decode_ms", c.c_double), ("restore_ms", c.c_double),
        ("step_ms", c.POINTER(c.c_double)), ("steps", c.c_int), ("peak_bytes", c.c_size_t),
    ]


class ProgressPrefix(c.Structure):
    _fields_ = [
        ("stage", c.c_int), ("step", c.c_int), ("steps", c.c_int),
        ("block", c.c_int), ("blocks", c.c_int),
    ]


class ProgressEvent(ProgressPrefix):
    _fields_ = [
        ("frames", c.c_int), ("width", c.c_int), ("height", c.c_int),
        ("video_t", c.c_int), ("video_h", c.c_int), ("video_w", c.c_int),
        ("packed_rows", c.c_int), ("resident_blocks", c.c_int), ("total_blocks", c.c_int),
        ("is_spark", c.c_int), ("spark_topk", c.c_float), ("cc", c.c_int),
        ("gpu_name", c.c_char_p), ("quant", c.c_char_p),
        ("vram_budget", c.c_size_t), ("stream_bytes", c.c_size_t),
        ("stage_ms", c.c_double), ("encode_ms", c.c_double), ("dit_ms", c.c_double), ("decode_ms", c.c_double),
        ("denoised", PCM), ("is_device", c.c_int), ("cuda_stream", c.c_void_p), ("label", c.c_char_p),
        ("decoded_rgb", RGB), ("decoded_w", c.c_int), ("decoded_h", c.c_int), ("latent_channels", c.c_int),
        ("step_tflops", c.c_double),
    ]


PROGRESS_FN = c.CFUNCTYPE(None, c.c_void_p, c.POINTER(ProgressPrefix))


def open_preview_cuda(library_path: Path):
    names = ("cudart64_13.dll", "cudart64_12.dll") if os.name == "nt" else ("libcudart.so.13", "libcudart.so.12")
    bundled = (library_path.with_name(name) for name in names)
    runtime = next((str(path) for path in bundled if path.is_file()), names[-1])
    cuda = c.CDLL(runtime)
    cuda.cudaMemcpy2DAsync.argtypes = [c.c_void_p, c.c_size_t, c.c_void_p, c.c_size_t,
                                      c.c_size_t, c.c_size_t, c.c_int, c.c_void_p]
    cuda.cudaMemcpy2DAsync.restype = c.c_int
    cuda.cudaStreamSynchronize.argtypes = [c.c_void_p]
    cuda.cudaStreamSynchronize.restype = c.c_int
    return cuda


def has_full_events(library, abi):
    if abi < 4:
        return False
    measure = library.h3_progress_event_bytes
    measure.restype = c.c_size_t
    return measure() == c.sizeof(ProgressEvent)


def step_waiter(library, abi, library_path):
    """Return a function that waits in Tela's step callback until the GPU has finished that step.

    With the whole model in VRAM Tela queues many steps at once. The progress would run ahead of the GPU, and Tela
    would not look for a cancel again before the render ends.
    """
    try:
        cuda = open_preview_cuda(library_path) if has_full_events(library, abi) else None
    except OSError:
        cuda = None
    reported = set()

    def wait(event_ptr):
        if cuda is not None and event_ptr.contents.stage == 4:
            event = c.cast(event_ptr, c.POINTER(ProgressEvent)).contents
            if event.resident_blocks >= event.total_blocks:
                error = cuda.cudaStreamSynchronize(event.cuda_stream)
                # Exceptions cannot propagate through a ctypes callback. Keep Tela's render
                # result authoritative and surface each CUDA status once per render.
                if error and error not in reported:
                    reported.add(error)
                    print(f"cudaStreamSynchronize failed (CUDA error {error}, step {event.step + 1}).",
                          file=sys.stderr, flush=True)

    return wait


def copy_preview_latent(event, cuda=None, indices=None):
    import numpy as np

    t, h, w = event.video_t, event.video_h, event.video_w
    if not event.denoised or min(t, h, w) <= 0 or max(t, h, w) > 4096 or event.latent_channels not in (0, 24):
        raise ValueError("Tela returned an invalid H3 preview latent.")
    single = indices is None
    indices = [t // 2] if single else indices
    if len(indices) == 0:
        raise ValueError("At least one preview frame is required.")
    if not event.is_device:
        source = np.ctypeslib.as_array(event.denoised, shape=(24 * t * h * w,)).reshape(24, t, h, w)
        planes = np.stack([source[:, index] for index in indices])
    else:
        if cuda is None:
            raise RuntimeError("CUDA runtime is unavailable for Tela GPU previews.")
        planes = np.empty((len(indices), 24, h, w), dtype=np.float32)
        plane_bytes = h * w * planes.itemsize
        source = c.cast(event.denoised, c.c_void_p).value
        for frame, index in zip(planes, indices, strict=True):
            error = cuda.cudaMemcpy2DAsync(frame.ctypes.data, plane_bytes, source + index * plane_bytes,
                                           t * plane_bytes, plane_bytes, 24, 2, event.cuda_stream)
            if error:
                break
        # Wait for any queued copies before the callback releases its borrowed CUDA pointer.
        sync_error = cuda.cudaStreamSynchronize(event.cuda_stream)
        if error or sync_error:
            raise RuntimeError(f"CUDA could not copy the Tela preview latent (error {error or sync_error}).")
    return planes[0] if single else planes


def encode_preview(images, fps=12):
    buffer = BytesIO()
    if len(images) == 1:
        images[0].save(buffer, format="JPEG", quality=80)
    else:
        images[0].save(buffer, format="WEBP", save_all=True, append_images=images[1:],
                       duration=round(1000 / fps), loop=0, quality=80, method=0)
    return b64encode(buffer.getvalue()).decode("ascii")


def preview_option(job):
    settings = job.get("live_preview") or {}
    if not isinstance(settings, dict) or not settings.get("native_path"):
        return "preview=off"
    density = min(24, max(1, settings["frames"] * 24 / job["frames"]))
    return f"preview={settings['native_path']}:fps={density:.6g}"


def is_still(job):
    """A MiniMax H3 Image job: one frame, decoded by the 2D image VAE, returned as RGB."""
    return "image_options" in job


def still_options(job, abi):
    """Engine options for one H3 Image still.

    The node serializes the model options with image_node.image_options(), the same
    function that builds the `tela render` command, so the CLI and the native paths send
    identical key=value pairs: explicit zero steps omitted, LoRAs in order, the video VAE
    only with references. The worker adds only the preview selection.
    """
    if abi < 4:
        raise ValueError(f"Native H3 Image rendering requires Tela v0.5.1 (H3 ABI 4) or newer. {UPGRADE_TELA_HINT}")
    return [*job["image_options"], preview_option(job)]


def preview_reader(library):
    reader = getattr(library, "tela_get_preview_frames", None)
    if reader is None:
        raise RuntimeError("The selected Tela library lacks tela_get_preview_frames.")
    reader.argtypes = [c.c_void_p, c.POINTER(RGB), c.POINTER(c.c_int), c.POINTER(c.c_int),
                       c.POINTER(c.c_int), c.POINTER(c.c_float)]
    reader.restype = c.c_int
    return reader


class LivePreview:
    def __init__(self, settings, library_path: Path, library=None, engine=None):
        import numpy as np

        self.library_path = library_path
        self.path = Path(settings["path"])
        self.staging = self.path.with_suffix(".tmp")
        self.factors = np.asarray(settings["factors"], dtype=np.float32)
        self.bias = np.asarray(settings["bias"], dtype=np.float32)
        self.interval = settings.get("interval", PREVIEW_DEFAULTS["interval"])
        self.size = settings.get("size", PREVIEW_DEFAULTS["size"])
        self.frames = settings.get("frames", PREVIEW_DEFAULTS["frames"])
        self.fps = settings.get("fps", PREVIEW_DEFAULTS["fps"])
        self.tiny_vae = settings.get("tiny_vae", False)
        self.native = bool(settings.get("native_path"))
        self.engine = engine
        self.reader = preview_reader(library) if self.native and self.frames > 1 else None
        self.next_frame = 0
        self.sequence = 0
        self.cuda = None
        self.gpu_failed = False
        self.warned = False

    def submit(self, event, progress):
        import numpy as np
        now = monotonic()
        if now < self.next_frame or (event.is_device and self.gpu_failed):
            return
        self.next_frame = now + self.interval
        if self.native:
            try:
                self.submit_native(event, progress)
            except (OSError, ValueError, RuntimeError) as error:
                self.warn(error)
            return
        try:
            if event.is_device and self.cuda is None:
                self.cuda = open_preview_cuda(self.library_path)
            center = event.video_t // 2
            count = min(self.frames, event.video_t)
            indices = [center]
            if count > 1:
                indices.extend(range(min(7, event.video_t)) if self.tiny_vae else
                               np.linspace(0, event.video_t - 1, count).round().astype(int).tolist())
            unique_indices = list(dict.fromkeys(indices))
            planes = dict(zip(unique_indices, copy_preview_latent(event, self.cuda, unique_indices), strict=True))
        except (OSError, ValueError, RuntimeError) as error:
            self.gpu_failed = bool(event.is_device)
            self.warn(error)
            return
        try:
            value, total = progress
            packet = {"sequence": self.sequence + 1, "value": value, "max": total,
                      "jpeg": encode_preview([self.rgb_image(planes[center])])}
            if self.tiny_vae:
                latent = np.asarray([planes[index] for index in (indices[1:] or indices)], dtype="<f2")
                packet["latent"] = {"shape": latent.shape, "data": b64encode(latent.tobytes()).decode("ascii")}
            elif count > 1:
                try:
                    packet["webp"] = encode_preview([self.rgb_image(planes[index]) for index in indices[1:]], self.fps)
                except (OSError, ValueError) as error:
                    self.warn(error)
            self.publish(packet, "GPU" if event.is_device else "CPU")
        except (OSError, ValueError) as error:
            self.warn(error)

    def publish(self, packet, source):
        self.staging.write_text(json.dumps(packet), encoding="ascii")
        self.staging.replace(self.path)
        if self.sequence == 0:
            mode = "native" if self.native else "off"
            print(f"[tela:perf] STEP_X0 preview source={source} preview={mode} "
                  f"animation={'webp' in packet}", file=sys.stderr, flush=True)
        self.sequence += 1

    def submit_native(self, event, progress):
        from PIL import Image
        import numpy as np

        # Tela owns both RGB buffers until this callback returns. Resize here
        # so only selected, compressed previews cross the process boundary.
        if not event.decoded_rgb or event.decoded_w <= 0 or event.decoded_h <= 0:
            return

        def resize(ptr, width, height, index=0):
            stride = width * height * 3
            pixels = c.string_at(c.addressof(ptr.contents) + index * stride, stride)
            image = Image.frombytes("RGB", (width, height), pixels)
            image.thumbnail((self.size, self.size), Image.Resampling.BILINEAR)
            return image

        packet = {"sequence": self.sequence + 1, "value": progress[0], "max": progress[1],
                  "jpeg": encode_preview([resize(event.decoded_rgb, event.decoded_w, event.decoded_h)])}
        if self.reader is not None:
            ptr, count, w, h, fps = RGB(), c.c_int(), c.c_int(), c.c_int(), c.c_float()
            if self.reader(self.engine, c.byref(ptr), c.byref(count), c.byref(w), c.byref(h), c.byref(fps)):
                raise RuntimeError("tela_get_preview_frames failed")
            if ptr and count.value > 1 and w.value > 0 and h.value > 0:
                indices = np.linspace(0, count.value - 1, min(count.value, self.frames)).round().astype(int)
                packet["webp"] = encode_preview([resize(ptr, w.value, h.value, int(i)) for i in indices], self.fps)
        self.publish(packet, "TAEH3")

    def rgb_image(self, planes):
        import numpy as np
        from PIL import Image

        rgb = planes.transpose(1, 2, 0) @ self.factors + self.bias
        image = Image.fromarray(np.uint8(np.clip(rgb * 127.5 + 127.5, 0, 255)))
        scale = self.size / max(image.size)
        return image.resize(tuple(max(1, round(length * scale)) for length in image.size), Image.Resampling.BILINEAR)

    def warn(self, error):
        if not self.warned:
            print(f"[tela:perf:warn] Tela live preview: {error}", file=sys.stderr, flush=True)
            self.warned = True


def banded_units(pair, band):
    """Place a per-pass (value, total) inside Tela's weighted progress band so two-stage renders fill one bar."""
    if pair is None or band is None or band[1] <= 1:
        return pair
    _, _, start, end = band
    value, total = pair
    fraction = min(1.0, max(0.0, value / max(1, total)))
    units = round((start + (end - start) * fraction) * PROGRESS_BAND_UNITS)
    return min(PROGRESS_BAND_UNITS, max(0, units)), PROGRESS_BAND_UNITS


class ProgressBands:
    """Follow tela_get_progress_pass (Tela v0.5.26+) across the passes of one render.

    Tela encodes once, before the first pass and under no band: ENCODE_START and ENCODE_DONE arrive while
    the tracker still reports the default single band, so they keep the raw per-pass pair. It then scopes
    a weighted band around each sampling pass only. Every pass opens directly with SAMPLE_START, which
    carries that pass's own step count; the latent upscale handoff between the passes emits nothing and
    decoding runs under the single band again. Events outside the passes keep the last pass segment so
    the bar never falls back to the raw pair, and the final pass segment ends at 1.0 by construction.
    """

    def __init__(self):
        self.current = None
        self.last = None
        self.restart = False

    def follow(self, band):
        """The band to map this event through; remember when a later pass has begun."""
        if band is None or band[1] <= 1:
            return self.last
        if self.current is not None and band[0] != self.current:
            self.restart = True
        self.current = band[0]
        self.last = band
        return band

    def take_restart(self, stage):
        """True once per later pass, at the first event inside its band.

        In Tela that event is SAMPLE_START, which announces the pass's own step count. The stage >= 2 gate
        is a defensive guard only: no ENCODE event is ever emitted inside a pass band, so it never has to
        hold the restart back for a later SAMPLE_START."""
        if self.restart and stage >= 2:
            self.restart = False
            return True
        return False


def progress_pass_reader(library, engine):
    """tela_get_progress_pass (Tela v0.5.26+) as a callable returning (index, count, start, end), or None."""
    reader = getattr(library, "tela_get_progress_pass", None)
    if reader is None:
        return None
    reader.argtypes = [c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_int), c.POINTER(c.c_double), c.POINTER(c.c_double)]
    reader.restype = c.c_int
    index, count, start, end = c.c_int(), c.c_int(), c.c_double(), c.c_double()

    def read():
        if reader(engine, c.byref(index), c.byref(count), c.byref(start), c.byref(end)):
            return None
        return index.value, count.value, start.value, end.value

    return read


def progress_units(stage: int, step: int, steps: int, block: int, blocks: int, fallback_steps: int) -> tuple[int, int]:
    total_steps = max(1, steps or fallback_steps)
    total = total_steps * 10 + 2
    if stage <= 0:
        return 0, total
    if stage in (1, 2):
        return 1, total
    if stage == 3:
        frac = min(1.0, max(0.0, block / max(1, blocks)))
        return min(total - 1, 1 + int((max(0, step) + frac) * 10)), total
    if stage == 4:
        return min(total - 1, 1 + (max(0, step) + 1) * 10), total
    if stage == 5:
        return total - 1, total
    if stage in (6, 7):
        return total, total
    return 0, total


class RenderProgress:
    def __init__(self, steps: int, log_path: Path, abi: int = 2):
        self.steps = steps
        self.log_path = log_path
        self.abi = abi
        self.windowed = False

    def update(self, stage: int, step: int, steps: int, block: int, blocks: int) -> tuple[int, int] | None:
        if self.abi >= 4:
            if stage == 2:
                self.windowed = steps > self.steps
                self.steps = steps or self.steps
        elif stage == 2:  # ABI 2 logs the plan before emitting SAMPLE_START.
            self.steps = steps or self.steps
            try:
                with self.log_path.open(encoding="utf-8", errors="replace") as log:
                    for line in log:
                        if not line.startswith("context_window "):
                            continue
                        plan = re.search(r"\bwindows=(\d+)\b.*\bblend=(pin|average)\b", line)
                        if plan:
                            self.windowed = int(plan[1]) > 1
                            if plan[2] == "pin":
                                self.steps *= int(plan[1])
                        break
            except OSError:
                pass
        elif stage == 4 and steps > self.steps:
            self.windowed = True
            self.steps = steps

        if stage == 3 and self.windowed:
            return None

        # Before SAMPLE_START the total is tentative. Keep its progress at zero.
        return progress_units(stage if stage >= 2 else 0, step, self.steps, block, blocks, self.steps)


def video_shape(width, height, frames, latent_floats):
    if width < 32 or height < 32 or width % 32 or height % 32 or frames < 5 or (frames - 5) % 17:
        raise RuntimeError(f"Tela returned invalid video latent dimensions: {width}x{height}, {frames} frames")
    shape = (24, ((frames - 5) // 17) * 5 + 2, height // 16, width // 16)
    if shape[0] * shape[1] * shape[2] * shape[3] != latent_floats:
        raise RuntimeError(f"Tela returned {latent_floats} floats for video latent {shape}")
    return shape


def pika_options(job, abi=2):
    loras = [f"{job['lora']}:1.0:branch"]
    loras.extend(f"{item['path']}:{item['strength']:g}:{item['mode']}" for item in job.get("extra_loras", ()))
    return generation_options(dict(job, sampler="lcm", knots=PIKA_KNOTS, loras=loras), abi)


def generation_window_options(job, abi):
    if job.get("force_single_pass"):
        return [f"window-frames={job['frames']}"]
    settings = job.get("window_settings") or {}
    blend = settings.get("window_blend", "auto")
    if abi < 4 and blend not in ("auto", "pin", "average"):
        raise ValueError(f"Warmup and custom carry frames require Tela v0.5.1 or newer. {UPGRADE_TELA_HINT}")
    defaults = {"window_frames": 0, "window_overlap": 0, "window_blend": "auto", "window_rope": "local"}
    return [f"{key.replace('_', '-')}={settings[key]}" for key, default in defaults.items()
            if settings.get(key, default) != default]


# Reblock Reuse on Tela Window Settings. default sends nothing.
REBLOCK_REUSE_MODES = ("default", "on", "off")


# These modes finish the main schedule first; split modes (M+N) hand Tela the step counts instead of knots.
REFINE_AFTER_FULL_SCHEDULE = ("denoise", "upscale_only", "refvsr", SAME_SIZE_REFINE)


def uses_refine_modifiers(spec):
    """Tela v0.5.26 syntax: same-size refine (none:denoise), :steps on a refine pass and :sampler."""
    return bool(spec) and (spec["mode"] == SAME_SIZE_REFINE or bool(spec.get("refine_steps"))
                           or bool(spec.get("refine_sampler")))


def latent_upscaler_argument(spec):
    """Serialize a native_upscale settings dict as Tela's --latent-upscaler value.

    Modes: "M+N" split steps (with optional split_sigma), "denoise" (full schedule, then an upscaled
    refine pass), "upscale_only", "refvsr" (TaoMate 1–2 steps) and "same_size" (no upscaler weights;
    Tela refines the latent in place). refine_steps and refine_sampler add :steps= and :sampler=.
    """
    mode = spec["mode"]
    if mode == SAME_SIZE_REFINE:
        value = f"none:denoise={spec['denoise']:g}"
    else:
        value = f"{spec['path']}:x{spec['scale']:g}"
        if mode == "refvsr":
            value += f":denoise={spec['denoise']:g}:steps={spec['steps']}"
        elif mode == "denoise":
            value += f":denoise={spec['denoise']:g}"
        elif mode != "upscale_only":
            value += f":{mode}"
            if spec.get("split_sigma"):
                value += f":split={spec['split_sigma']:.9g}"
    if spec.get("refine_steps") and mode != "refvsr":
        value += f":steps={int(spec['refine_steps'])}"
    if spec.get("refine_sampler"):
        value += f":sampler={spec['refine_sampler']}"
    if spec.get("stage2_spark_warmup") is not None and mode != "upscale_only":
        value += f":spark-warmup={spec['stage2_spark_warmup']:.9g}"
    return value


def extend_argument(clip, spec):
    """<clip>:<frames>[:at=<index>][:no-audio][:soft], the spelling of --extend."""
    value = f"{clip}:{spec['frames']}"
    if spec.get("at"):
        value += f":at={spec['at']}"
    if not spec.get("include_audio", True):
        value += ":no-audio"
    if spec.get("soft"):
        value += ":soft"
    return value


def option_items(mapping):
    """(key, value) pairs of an option dict. A list value repeats its key, as in quant=attn=fp8 and quant=text=int8."""
    for key, value in (mapping or {}).items():
        for item in (value if isinstance(value, (list, tuple)) else (value,)):
            yield key, item


def controlnet_argument(model, spec):
    """<file>:<strength>:<start>:<end>, the spelling of --controlnet."""
    return f"{model}:{spec['strength']:g}:{spec['start']:g}:{spec['end']:g}"


def generation_options(job, abi=2):
    if job["sampler"] == "res_multistep" and abi < 5:
        raise ValueError(f"res_multistep requires Tela v0.5.8 (H3 ABI 5). {UPGRADE_TELA_HINT}")
    pins = job.get("pins") or ()
    if abi < 5 and None in pins:
        raise ValueError(f"Ref2VA frame locks with ordinary reference pictures require Tela v0.5.8 or newer. {UPGRADE_TELA_HINT}")
    if abi < 4 and (pins or job.get("refmods")):
        raise ValueError(f"Ref2VA frame locks in empty latent mode require Tela v0.5.1 or newer. {UPGRADE_TELA_HINT}")
    if job.get("strict_runtime_options"):
        if job.get("live_preview") and abi < 4:
            raise ValueError(f"Live Preview requires Tela v0.5.1 (H3 ABI 4) or newer. {UPGRADE_TELA_HINT}")
        if job.get("vae_tileshare") and abi != 2:
            raise ValueError("INT8 TileShare requires Tela v0.4.8 (H3 ABI 2). Turn off INT8 TileShare, "
                             "or use Restore Previous Version in Tela Check Runtime if v0.4.8 is installed "
                             "as the previous runtime.")
    knots = job["knots"]
    options = [
        f"checkpoint={job['checkpoint']}", f"text-encoder={job['text_encoder']}",
        f"video-vae={job['video_vae']}", f"video-vae-decode={job['video_vae']}",
        f"audio-vae={job['audio_vae']}", f"tokenizer={job['tokenizer']}",
        f"vram-budget={job['vram_budget']}", f"sampler={job['sampler']}",
    ]
    # Video Decoder Precision (quant=) has to follow video-vae-decode=, which resets it.
    options.extend(f"{key}={value}" for key, value in option_items(job.get("host_options")))
    # In ABI 4, a positive steps option clears explicit knots during engine configuration.
    if not job.get("explicit_schedule"):
        options.append(f"steps={len(knots.split(',')) - 1}")
    upscale = job.get("native_upscale")
    if not upscale or upscale["mode"] in REFINE_AFTER_FULL_SCHEDULE or job.get("explicit_schedule"):
        options.append(f"knots={knots}")
    if upscale:
        options.append("latent-upscaler=" + latent_upscaler_argument(upscale))
    options.extend((
        f"shift={job.get('shift', '12/3')}", f"audio={job.get('audio_mode', 'generate')}",
        preview_option(job), "lora=none",
    ))
    if job.get("vae_tileshare"):
        if abi == 2:
            options.append("quant=vae-video-dec=int8:tile")
        else:
            # The quant option also assigns a preset filename. The explicit selection must win.
            options.insert(0, "quant=vae-video-dec=int8")
    options.extend(generation_window_options(job, abi))
    if job.get("spark") is not None:
        options.append(f"spark={job['spark']}")
    reblock_reuse = (job.get("window_settings") or {}).get("reblock_reuse")
    if reblock_reuse:
        options.append(f"spark-reblock-reuse={reblock_reuse}")
    for key in ("first_frame", "last_frame"):
        if job.get(key):
            options.append(f"{key.replace('_', '-')}={job[key]}")
    options.extend("extend=" + extend_argument(spec["clip"], spec) for spec in job.get("extend") or ())
    if job.get("controlnet_model"):
        options.append("controlnet=" + controlnet_argument(job["controlnet_model"], job["controlnet"]))
        options.append(f"control={job['control']}")
    options.extend(f"lora={spec}" for spec in job["loras"])
    if pins:
        options.append("pins=" + ",".join("none" if frame is None else str(frame) for frame in pins))
    options.extend(f"refmod={path}" for path in job.get("refmods") or ())
    if job.get("prompt_refs"):
        options.append(f"prompt-refs={job['prompt_refs']}")
    return options


WINDOWS_PATH_OPTIONS = {
    "checkpoint", "text-encoder", "video-vae", "video-vae-decode", "audio-vae", "image-vae",
    "plato-key", "tokenizer", "first-frame", "last-frame", "lora", "refmod", "extend", "controlnet", "control",
}


def encode_native_option(option: str) -> bytes:
    key, _, value = option.partition("=")
    if os.name != "nt" or key not in WINDOWS_PATH_OPTIONS:
        return option.encode("utf-8")

    # Tela constructs Windows filesystem paths from narrow strings.
    try:
        encoded = value.encode("mbcs")
        if encoded.decode("mbcs") == value:
            return key.encode("ascii") + b"=" + encoded
    except UnicodeError:
        pass
    raise ValueError(f"Tela's Windows DLL cannot represent the {key} path in the current ANSI code page: {value}")


def native_error(message: bytes) -> str:
    try:
        return message.decode("utf-8")
    except UnicodeDecodeError:
        return message.decode("mbcs" if os.name == "nt" else "utf-8", errors="replace")


class _TelaSymbols:
    """Map the plugin's legacy names to the unified v0.5.20 C API."""
    def __init__(self, library):
        self.library = library

    def __getattr__(self, name):
        symbol = "tela_" + name[3:] if name.startswith("h3_") else name
        return getattr(self.library, symbol)


def load_engine_library(path):
    library = c.CDLL(str(path))
    if hasattr(library, "h3_abi_version"):
        return library
    if os.name == "nt":
        # Unified Tela expects UTF-8 in narrow paths. tela.exe asks Windows for it in its manifest, python.exe does not.
        # Without a language, it would use the system's. C++ libraries such as NumPy's cannot restore names like
        # "Turkish_Türkiye.utf8" and leave the "C" locale behind.
        with suppress(locale.Error):
            locale.setlocale(locale.LC_CTYPE, "en_US.UTF-8")
    return _TelaSymbols(library)


def library_abi(library):
    library.h3_abi_version.restype = c.c_uint32
    return library.h3_abi_version()


def bind(library):
    abi = library_abi(library)
    if abi not in SUPPORTED_H3_ABIS:
        raise RuntimeError(f"Unsupported Tela H3 ABI {abi}. Supported H3 ABIs: {SUPPORTED_ABI_TEXT}.")
    input_type = {2: Inputs, 4: InputsV4, 5: InputsV5}[abi]
    structures = [("h3_picture_bytes", PictureV5 if abi == 5 else Picture),
                  ("h3_inputs_bytes", input_type), ("h3_outputs_bytes", Outputs)]
    if abi >= 4:
        structures += [("h3_video_bytes", GuideVideoV5 if abi == 5 else GuideVideo),
                       ("h3_output_spec_bytes", OutputSpec)]
        library.h3_get_output_spec.argtypes = [c.c_void_p, c.POINTER(OutputSpec)]
        library.h3_get_output_spec.restype = c.c_int
    if abi == 5:
        structures.append(("h3_audio_ref_bytes", AudioRef))
    for name, structure in structures:
        measure = getattr(library, name)
        measure.restype = c.c_size_t
        if measure() != c.sizeof(structure):
            raise RuntimeError(f"Tela ABI size mismatch for {structure.__name__}.")
    library.h3_open.argtypes = [c.POINTER(c.c_char_p), c.c_int]
    library.h3_open.restype = c.c_void_p
    library.h3_error.argtypes = [c.c_void_p]
    library.h3_error.restype = c.c_char_p
    library.h3_render.argtypes = [c.c_void_p, c.POINTER(input_type), c.POINTER(Outputs)]
    library.h3_render.restype = c.c_int
    library.h3_set_progress.argtypes = [c.c_void_p, c.c_void_p, c.c_void_p]
    library.h3_set_progress.restype = None
    library.h3_close.argtypes = [c.c_void_p]
    library.h3_close.restype = None
    return abi, input_type


def dll_search_path(path):
    return os.add_dll_directory(str(path.parent)) if os.name == "nt" else nullcontext()


def replay_inputs(input_type, request):
    # The request is a fixed ASCII filename within the task directory.
    return input_type(request=os.fsencode(request))


def audio_reader(library):
    for name in ("tela_get_audio_latent", "h3_get_audio_latent"):
        reader = getattr(library, name, None)
        if reader is not None:
            reader.argtypes = [c.c_void_p, c.POINTER(c.POINTER(c.c_float)), c.POINTER(c.c_size_t),
                               c.POINTER(c.c_int), c.POINTER(c.c_int)]
            reader.restype = c.c_int
            return reader
    return None


def copy_audio_latent(reader, engine, steps, *, library=None, allow_empty=False):
    import numpy as np

    ptr, count = c.POINTER(c.c_float)(), c.c_size_t()
    shape, ndim = (c.c_int * 4)(), c.c_int()
    status = reader(engine, c.byref(ptr), c.byref(count), shape, c.byref(ndim))
    if status:
        error = getattr(library, "h3_error", None)
        detail = (error(None) or error(engine)) if error else None
        message = native_error(detail) if detail else f"get_audio_latent returned {status}"
        raise RuntimeError(message)
    if allow_empty and not ptr and not count.value and not ndim.value and not any(shape):
        return None
    expected = (32, 2, steps)
    if not ptr or ndim.value != 3 or tuple(shape[:3]) != expected or count.value != math.prod(expected):
        raise RuntimeError(f"Tela returned missing or invalid audio latent, expected {expected}.")
    # The next render can reuse the engine's buffer. The getter already unscales it.
    audio = np.ctypeslib.as_array(ptr, shape=(count.value,)).reshape(expected).copy()
    if not np.isfinite(audio).all():
        raise RuntimeError("Tela returned non-finite audio latent values.")
    return audio


def generated_audio_latent(library, engine, steps):
    # Unlike joint replay, generation also provides PCM for older runtimes.
    reader = audio_reader(library)
    if reader is not None:
        latent = copy_audio_latent(reader, engine, steps, library=library, allow_empty=True)
        if latent is not None:
            return latent
    reason = "getter_unavailable" if reader is None else "empty_result"
    print(f"audio_latent source=pcm fallback={reason} steps={steps} "
          "Re-encoding PCM with the ComfyUI Audio VAE for AV Latent.", file=sys.stderr, flush=True)
    return None


@contextmanager
def replay_progress(library, engine, abi, job, output):
    """Report the blocks and steps of a request. Its first event, SAMPLE_START, names the step count."""
    if not job.get("progress_file"):
        yield
        return
    path, log_path = Path(job["progress_file"]), Path(output).with_suffix(".log")
    wait_for_step = step_waiter(library, abi, Path(job["library"]))
    progress = last_pair = None

    def _on_progress(_ctx, event_ptr):
        nonlocal progress, last_pair
        if not event_ptr:
            return
        wait_for_step(event_ptr)
        ev = event_ptr.contents
        if ev.stage == 2:
            progress = RenderProgress(ev.steps or 1, log_path, abi)
        if progress is None:
            return
        pair = progress.update(ev.stage, ev.step, ev.steps, ev.block, ev.blocks)
        if pair != last_pair and write_progress(path, pair):
            last_pair = pair

    callback_ref = PROGRESS_FN(_on_progress)
    library.h3_set_progress(engine, c.cast(callback_ref, c.c_void_p), None)
    try:
        yield
    finally:
        library.h3_set_progress(engine, None, None)


def render_replay(library, engine, abi, inputs, job, output):
    import numpy as np
    from safetensors.numpy import save_file

    steps = job.get("return_audio_steps", 0)
    reader = audio_reader(library) if steps else None
    if steps and reader is None:
        raise RuntimeError("This Tela runtime cannot return replay audio. Select video_only.")
    result = Outputs()
    with replay_progress(library, engine, abi, job, output):
        if library.h3_render(engine, c.byref(inputs), c.byref(result)):
            raise RuntimeError(native_error(library.h3_error(engine)))
    shape = tuple(job["latent_shape"])
    spec = OutputSpec()
    if abi >= 4:
        if library.h3_get_output_spec(engine, c.byref(spec)):
            raise RuntimeError(native_error(library.h3_error(engine)))
        reported = (spec.latent_c, spec.latent_t, spec.latent_h, spec.latent_w)
        if len(reported) != len(shape) or any(
            value > 0 and value != expected for value, expected in zip(reported, shape, strict=True)
        ):
            raise RuntimeError(f"Tela reported a refined latent of shape {reported}; expected {shape}.")
    if not result.latent or result.latent_floats != math.prod(shape):
        raise RuntimeError(f"Tela returned {result.latent_floats} latent values; expected {math.prod(shape)}.")
    latent = np.ctypeslib.as_array(result.latent, shape=(result.latent_floats,)).reshape(shape)
    tensors = {"video": latent.copy()}
    if steps:
        tensors["audio"] = copy_audio_latent(reader, engine, steps, library=library)
    save_file(tensors, output)


def native_options(options, library=None):
    # Unified Tela parses paths as UTF-8, even on Windows. The legacy H3
    # bindings still require the system code page for filesystem options.
    encode = str.encode if isinstance(library, _TelaSymbols) else encode_native_option
    encoded = [encode(option) for option in options]
    return (c.c_char_p * len(encoded))(*encoded)


class EngineSession:
    def __init__(self):
        self.library = None
        self.engine = None
        self.options = None
        self.stack = ExitStack()
        # cancel() runs on another thread. It must never see a handle that is being closed.
        self.lock = Lock()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            self.close_engine()
        finally:
            self.stack.close()

    def load(self, path):
        if self.library is None:
            self.stack.enter_context(dll_search_path(path))
            self.library = load_engine_library(path)
            self.abi, self.input_type = bind(self.library)
            self.path = path
        elif self.path != path:
            raise RuntimeError("The Tela library changed within a worker session.")
        return self.library, self.abi, self.input_type

    def configure(self, options):
        if self.engine is None:
            argv = native_options(options, self.library)
            self.engine = self.library.h3_open(argv, len(argv))
            if not self.engine:
                raise RuntimeError(native_error(self.library.h3_error(None)))
            print(f"tela_worker engine=open pid={os.getpid()}", file=sys.stderr, flush=True)
        elif options != self.options or ONE_SHOT in options:
            update = self.library.h3_set
            update.argtypes = [c.c_void_p, c.POINTER(c.c_char_p), c.c_int]
            update.restype = c.c_int
            argv = native_options(["reset", *options], self.library)
            if update(self.engine, argv, len(argv)):
                error = native_error(self.library.h3_error(self.engine))
                self.close_engine()
                raise RuntimeError(error)
            print(f"tela_worker engine=updated pid={os.getpid()}", file=sys.stderr, flush=True)
        else:
            print(f"tela_worker engine=reused pid={os.getpid()}", file=sys.stderr, flush=True)
        self.options = list(options)
        return self.engine

    def free_vram(self):
        if self.engine is not None:
            free = self.library.h3_free_vram
            free.argtypes = [c.c_void_p]
            free.restype = c.c_int
            if free(self.engine):
                raise RuntimeError(native_error(self.library.h3_error(self.engine)))

    def cancel(self):
        with self.lock:
            if self.engine:
                cancel = self.library.h3_cancel
                cancel.argtypes = [c.c_void_p]
                cancel.restype = None
                cancel(self.engine)

    def close_engine(self):
        with self.lock:
            if self.engine:
                self.library.h3_close(self.engine)
                self.engine = None
                self.options = None


@contextmanager
def relay_cancel(session, request):
    """Call tela_cancel() while the file at request exists, until the current render returns.

    Tela clears its cancel flag when a render or tela_set() starts, so a single early call could be lost.
    """
    if request is None:
        yield
        return
    finished = Event()

    def relay():
        while not finished.wait(0.05):
            if request.exists():
                session.cancel()

    thread = Thread(target=relay, daemon=True)
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join()


def replay(job, output, session=None):
    path = Path(job["library"]).resolve()
    with (nullcontext(session) if session is not None else EngineSession()) as active:
        library, abi, input_type = active.load(path)
        engine = active.configure(device_options(job, job["options"]))
        render_replay(library, engine, abi, replay_inputs(input_type, job["request"]), job, output)


def mapped_input(path, resources):
    """Keep borrowed media buffers mapped through h3_render, including its callbacks."""
    import numpy as np

    array = np.load(path, mmap_mode="r", allow_pickle=False)
    mapping = getattr(array, "_mmap", None)
    if mapping is not None:
        resources.callback(mapping.close)
    return array


def load_pcm(job, key, resources):
    if job.get(key):
        return mapped_input(job[key], resources), job[f"{key}_rate"]
    return None, 0


def write_progress(path, pair):
    pending = path.with_suffix(".tmp")
    try:
        pending.write_text(json.dumps({"value": pair[0], "max": pair[1]}), encoding="utf-8")
        pending.replace(path)
        return True
    except OSError:
        # Windows can deny replacement while the parent reads the previous progress report.
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def guide_video(video_type, fps, megapixels, guide, sound, sound_rate):
    frames, height, width = guide.shape[:3]
    video = video_type(guide.ctypes.data_as(RGB), frames, width, height, fps, megapixels)
    if sound is not None:
        video.audio = sound.ctypes.data_as(PCM)
        video.audio_samples, video.audio_channels = sound.shape
        video.audio_rate = sound_rate
    return video


def populate_media(inputs, abi, guide, fps, guide_sound, guide_rate, sound, sound_rate, audio_refs=(), more_guides=(),
                   guide_megapixels=0.0):
    if guide is not None:
        guides = [(guide, guide_sound, guide_rate), *more_guides]
        if abi == 5 and sound is not None and not audio_refs:
            # Keep one external clip on the original guide-audio slot across ABI 5 releases.
            guides = [(clip, None, 0) for clip, _, _ in guides]
        if abi >= 4:
            video_type = GuideVideoV5 if abi == 5 else GuideVideo
            inputs.guides = (video_type * len(guides))(*(
                guide_video(video_type, fps, guide_megapixels, *clip) for clip in guides))
            inputs.guide_count = len(guides)
        elif more_guides:
            raise ValueError(f"More than one reference video requires Tela v0.5.1 (H3 ABI 4) or newer. {UPGRADE_TELA_HINT}")
        elif guide_megapixels:
            raise ValueError(f"Video Megapixels requires Tela v0.5.1 (H3 ABI 4) or newer. {UPGRADE_TELA_HINT}")
        else:
            frames, height, width = guide.shape[:3]
            inputs.guide = guide.ctypes.data_as(RGB)
            inputs.guide_frames, inputs.guide_height, inputs.guide_width = frames, height, width
            inputs.guide_fps = fps
            if sound is None:
                sound, sound_rate = guide_sound, guide_rate
    if sound is not None:
        inputs.audio = sound.ctypes.data_as(PCM)
        inputs.audio_samples, inputs.audio_channels = sound.shape
        inputs.audio_rate = sound_rate
    if audio_refs:
        if abi != 5:
            raise ValueError(f"Multiple standalone reference audios require Tela v0.5.8 (H3 ABI 5). {UPGRADE_TELA_HINT}")
        inputs.audio_refs = (AudioRef * len(audio_refs))(*(
            AudioRef(audio.ctypes.data_as(PCM), audio.shape[0], rate, audio.shape[1])
            for audio, rate in audio_refs
        ))
        inputs.audio_ref_count = len(audio_refs)


def rendered_sound(result):
    """The rendered soundtrack and its rate, or silence as long as the video when Tela returned none."""
    import numpy as np

    if result.audio and result.audio_samples > 0:
        return np.ctypeslib.as_array(result.audio, shape=(result.audio_samples * 2,)).reshape(-1, 2), result.audio_rate
    return np.zeros((round(result.frame_count * 32000 / 24), 2), dtype=np.float32), 32000


def render(job, output, session=None):
    import numpy as np
    from PIL import Image

    sampling = "single-pass" if job.get("force_single_pass") else "auto"
    if sampling == "auto" and (job.get("window_settings") or {}).get("window_frames"):
        sampling = "manual-window"
    print(f"render_settings sampling={sampling} frames={job['frames']} "
          f"size={job['width']}x{job['height']} budget={job['vram_budget']}", file=sys.stderr, flush=True)
    path = Path(job["library"]).resolve()
    with ExitStack() as resources, (nullcontext(session) if session is not None else EngineSession()) as active:
        library, abi, input_type = active.load(path)
        print(f"render_settings H3 ABI {abi} library={path}", file=sys.stderr, flush=True)
        still = is_still(job)
        if still:
            options = still_options(job, abi)
        else:
            options = generation_options(job, abi) if "sampler" in job else pika_options(job, abi)
        references = []
        for image_path in job["references"]:
            with Image.open(image_path) as image:
                references.append(np.array(image.convert("RGB")))
        picture_type = PictureV5 if abi == 5 else Picture
        megapixels = job.get("reference_megapixels") or [0.0] * len(references)
        pictures = (picture_type * len(references))(*(
            picture_type(img.ctypes.data_as(RGB), img.shape[1], img.shape[0], size)
            for img, size in zip(references, megapixels)
        ))
        inputs = input_type(
            prompt=job["prompt"].encode("utf-8"), width=job["width"], height=job["height"],
            frames=job["frames"], seed=job["seed"], sheets=pictures, sheet_count=len(pictures),
            cfg_scale=job.get("cfg", 1.0),
            prompt_neg=job.get("negative_prompt", "").encode("utf-8") or None,
        )
        guide = mapped_input(job["guide"], resources) if job.get("guide") else None
        guide_sound, guide_rate = load_pcm(job, "guide_sound", resources)
        sound, sound_rate = load_pcm(job, "sound", resources)
        audio_refs = [(mapped_input(item["path"], resources), item["rate"])
                      for item in job.get("audio_refs", ())]
        more_guides = [(mapped_input(item["guide"], resources), *load_pcm(item, "guide_sound", resources))
                       for item in job.get("more_guides", ())]
        populate_media(inputs, abi, guide, job.get("guide_fps", 24), guide_sound, guide_rate, sound, sound_rate,
                       audio_refs, more_guides, job.get("guide_megapixels", 0.0))
        engine = active.configure(device_options(job, options))
        callback_ref = None
        progress_path = Path(job["progress_file"]) if job.get("progress_file") else None
        if progress_path is not None:
            fallback_steps = max(1, len(job.get("knots", "1,0").split(",")) - 1)
            log_path = Path(output).with_suffix(".log")
            progress = RenderProgress(fallback_steps, log_path, abi)
            last_pair = None
            live_preview = None
            # Tela v0.5.26 reports which weighted pass (first sampling, latent upscale refine) is running.
            read_band = progress_pass_reader(library, engine)
            bands = ProgressBands()
            wait_for_step = step_waiter(library, abi, path)
            if job.get("live_preview"):
                if has_full_events(library, abi):
                    live_preview = LivePreview(job["live_preview"], path, library, engine)
                if live_preview is None:
                    if job["live_preview"].get("native_path"):
                        raise RuntimeError("Incompatible Tela preview event layout.")
                    print("[tela:perf:warn] This Tela runtime cannot provide live previews.", file=sys.stderr, flush=True)

            def _on_progress(_ctx, event_ptr):
                nonlocal last_pair, progress
                if not event_ptr:
                    return
                wait_for_step(event_ptr)
                ev = event_ptr.contents
                band = bands.follow(read_band() if read_band is not None else None)
                if bands.take_restart(ev.stage):
                    # The refine pass announces its own step count at SAMPLE_START. Seeding its tracker with
                    # that count keeps BLOCK events flowing; the first-pass count would read as windowing.
                    progress = RenderProgress(ev.steps if ev.steps > 0 else fallback_steps, log_path, abi)
                pair = banded_units(progress.update(ev.stage, ev.step, ev.steps, ev.block, ev.blocks), band)
                if live_preview is not None and ev.stage == 4 and pair is not None:
                    live_preview.submit(c.cast(event_ptr, c.POINTER(ProgressEvent)).contents, pair)
                if pair is None or pair == last_pair:
                    return
                if write_progress(progress_path, pair):
                    last_pair = pair

            callback_ref = PROGRESS_FN(_on_progress)
            library.h3_set_progress(engine, c.cast(callback_ref, c.c_void_p), None)
        try:
            if abi >= 4:
                spec = OutputSpec()
                # Stills share the 24 latent channels of video. An image-only checkpoint reports no frame
                # rate; a video checkpoint reports 24 fps but still renders one frame through the image
                # VAE (Tela only rejects frames > 1 on image-only weights), so both pass for a still.
                accepted_fps = (0.0, 24.0) if still else (24.0,)
                if (library.h3_get_output_spec(engine, c.byref(spec)) or (spec.family, spec.latent_c) != (b"h3", 24)
                        or spec.fps not in accepted_fps):
                    raise RuntimeError(f"Tela ABI {abi} did not report the expected MiniMax H3 output spec.")
            result = Outputs()
            if library.h3_render(engine, c.byref(inputs), c.byref(result)):
                raise RuntimeError(native_error(library.h3_error(engine)))
            if still:
                if not result.frames or result.frame_count != 1 or (result.width, result.height) != (job["width"], job["height"]):
                    raise RuntimeError("Tela did not return one H3 image at the requested size.")
                # The RGB pointer belongs to the engine. Finish writing before the session closes.
                Image.frombytes("RGB", (result.width, result.height),
                                c.string_at(result.frames, result.width * result.height * 3)).save(output)
                return
            if job.get("pixel_canvas"):
                # FaceFix returns a full composited frame and a *crop* latent. They do not share geometry.
                size = (result.width, result.height, result.frame_count)
                if not result.frames or size != (job["width"], job["height"], job["frames"]):
                    raise RuntimeError(f"Tela did not return the requested composited canvas. Received {size}.")
                if job.get("audio_mode") != "none" and (
                        not result.audio or result.audio_samples <= 0 or result.audio_rate <= 0):
                    raise RuntimeError("Tela returned no audio for the requested Canvas audio mode.")
                sound, audio_rate = rendered_sound(result)
                np.savez(output, audio=sound, audio_rate=audio_rate)
                with Path(output).with_suffix(".rgb").open("wb") as rgb:
                    count = result.width * result.height * 3 * result.frame_count
                    np.ctypeslib.as_array(result.frames, shape=(count,)).tofile(rgb)
                return
            shape = video_shape(result.width, result.height, result.frame_count, result.latent_floats)
            silent_mode = job.get("audio_mode") == "none"
            if not result.latent or not result.frames or (not silent_mode and (not result.audio or result.audio_samples < 1)):
                raise RuntimeError("Tela produced an incomplete video latent, preview or audio.")
            latent = np.ctypeslib.as_array(result.latent, shape=(result.latent_floats,)).reshape(shape)
            audio, audio_rate = rendered_sound(result)
            data = dict(latent=latent, audio=audio, audio_rate=audio_rate)
            if job.get("return_audio_steps"):
                audio_z = generated_audio_latent(library, engine, job["return_audio_steps"])
                if audio_z is not None:
                    data["audio_latent"] = audio_z
                    print(f"audio_latent source=native steps={audio_z.shape[-1]}", file=sys.stderr, flush=True)
            if job.get("preview", True):
                frames_shape = (result.frame_count, result.height, result.width, 3)
                data["frames"] = np.ctypeslib.as_array(result.frames, shape=(int(np.prod(frames_shape)),)).reshape(frames_shape)
            np.savez(output, **data)
        finally:
            if callback_ref is not None:
                library.h3_set_progress(engine, None, None)


def device_options(job, options):
    return [*options, f"device={job['device']}"] if "device" in job else options


def serve_worker():
    commands = sys.stdin.buffer
    if os.name != "nt":
        # Windows uses a Job Object. On Linux a reader can detect parent death during CUDA work.
        pending_commands = Queue()

        def read_commands():
            for line in sys.stdin.buffer:
                pending_commands.put(line)
            if os.getpgrp() == os.getpid():
                os.killpg(os.getpgrp(), signal.SIGKILL)
            pending_commands.put(None)

        Thread(target=read_commands, daemon=True).start()
        commands = iter(pending_commands.get, None)
    home = Path.cwd()
    with EngineSession() as session:
        for line in commands:
            message = json.loads(line)
            operation = message["operation"]
            if operation == "stop":
                return
            response = Path(message["response"])
            cancel = Path(message["cancel"]) if message.get("cancel") else None
            result = {"ok": True}
            try:
                if operation == "park":
                    session.free_vram()
                elif operation == "render":
                    config = Path(message["config"])
                    job = json.loads(config.read_text(encoding="utf-8"))
                    job["device"] = message["device"]
                    os.chdir(config.parent)
                    for key in ("first_frame", "last_frame"):
                        if job.get(key):
                            job[key] = str(Path(job[key]).resolve())
                    with relay_cancel(session, cancel):
                        (replay if "request" in job else render)(job, message["output"], session)
                else:
                    raise ValueError(f"Invalid Tela worker command: {operation}")
            except Exception as error:
                # Tela reports "render cancelled" or "cancelled" and keeps the engine usable. Any other failure
                # closes it, even when a cancel was requested at the same time.
                cancelled = (cancel is not None and cancel.exists() and session.engine is not None
                             and str(error).endswith("cancelled"))
                if cancelled:
                    print(f"tela_worker render=cancelled pid={os.getpid()}", file=sys.stderr, flush=True)
                else:
                    traceback.print_exc()
                    session.close_engine()
                result = {"ok": False, "message": str(error), **({"cancelled": True} if cancelled else {})}
            finally:
                os.chdir(home)
            pending = response.with_suffix(".tmp")
            pending.write_text(json.dumps(result), encoding="utf-8")
            pending.replace(response)
            if not result["ok"] and not result.get("cancelled"):
                return


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        serve_worker()
    elif sys.argv[1] in ("--abi", "--verify-abi", "--audio-replay"):
        path = Path(sys.argv[2]).resolve()
        with dll_search_path(path):
            library = load_engine_library(path)
            if sys.argv[1] == "--audio-replay":
                print(int(bind(library)[0] == 5 and audio_reader(library) is not None))
            else:
                print(bind(library)[0] if sys.argv[1] == "--verify-abi" else library_abi(library))
    else:
        config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        (replay if "request" in config else render)(config, sys.argv[2])
