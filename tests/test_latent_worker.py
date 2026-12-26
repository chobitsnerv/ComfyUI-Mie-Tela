from contextlib import ExitStack
import json
import locale
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import latent_worker


class TelaLatentTest(unittest.TestCase):
    def test_canvas_uses_full_rgb_and_pcm_instead_of_crop_latent(self):
        w = latent_worker
        session, lib = Mock(), Mock()
        session.load.return_value = lib, 5, w.InputsV5
        spec = w.OutputSpec(fps=24, family=b"h3", latent_c=24)
        frames = np.arange(5 * 32 * 64 * 3, dtype=np.uint8)
        pcm = np.arange(12, dtype=np.float32).reshape(6, 2)
        result = w.Outputs(frames=frames.ctypes.data_as(w.RGB), frame_count=5, width=64, height=32,
                           audio=pcm.ctypes.data_as(w.PCM), audio_samples=6, audio_rate=32000,
                           latent_floats=17)

        def copy_to(ptr, obj):
            w.c.memmove(ptr, w.c.byref(obj), w.c.sizeof(obj))
            return 0

        lib.h3_get_output_spec.side_effect = lambda engine, ptr: copy_to(ptr, spec)
        lib.h3_render.side_effect = lambda engine, inputs, ptr: copy_to(ptr, result)
        job = dict(library="tela.dll", checkpoint="h3", text_encoder="text", video_vae="video",
                   audio_vae="audio", tokenizer="tok", vram_budget="auto", sampler="euler", knots="1,0",
                   loras=[], prompt="p", seed=1, references=[], width=64, height=32, frames=5,
                   preview=False, pixel_canvas=True, host_options={"canvas": "in.mkv", "facefix": "on"})
        with tempfile.TemporaryDirectory() as d, patch.object(w, "video_shape", side_effect=AssertionError):
            output = pathlib.Path(d) / "canvas.npz"
            w.render(job, str(output), session)
            expected_frames, expected_pcm = frames.tobytes(), pcm.copy()
            frames.fill(0)
            pcm.fill(0)
            self.assertEqual(output.with_suffix(".rgb").read_bytes(), expected_frames)
            with np.load(output) as data:
                self.assertEqual(set(data.files), {"audio", "audio_rate"})
                np.testing.assert_array_equal(data["audio"], expected_pcm)
                self.assertEqual(data["audio_rate"], 32000)
            for field in ("width", "height", "frame_count", "audio_samples", "audio_rate", "frames", "audio"):
                with self.subTest(field=field):
                    original = w.Outputs.from_buffer_copy(result)
                    setattr(result, field, None if field in ("frames", "audio") else 0)
                    with self.assertRaisesRegex(RuntimeError, "composited canvas|no audio"):
                        w.render(job, str(output), session)
                    result = original
            # With Audio Mode none Tela returns no sound. The node outputs silence as long as the video.
            result.audio, result.audio_samples, result.audio_rate = None, 0, 0
            w.render({**job, "audio_mode": "none"}, str(output), session)
            with np.load(output) as data:
                self.assertEqual((data["audio"].shape, int(data["audio_rate"])), ((6667, 2), 32000))
                self.assertFalse(data["audio"].any())

    def test_image_preview_accepts_zero_fps_and_saves_only_the_final_rgb(self):
        from PIL import Image

        worker = latent_worker
        session = Mock()
        lib = Mock()
        session.load.return_value = lib, 5, worker.InputsV5
        lib.h3_progress_event_bytes.return_value = worker.c.sizeof(worker.ProgressEvent)
        spec = worker.OutputSpec(fps=0, family=b"h3", latent_c=24)
        rgb = np.full((32, 64, 3), (16, 32, 64), dtype=np.uint8)
        result = worker.Outputs(frames=rgb.ctypes.data_as(worker.RGB), frame_count=1, width=64, height=32)

        def copy_to(ptr, obj):
            worker.c.memmove(ptr, worker.c.byref(obj), worker.c.sizeof(obj))
            return 0

        lib.h3_get_output_spec.side_effect = lambda engine, ptr: copy_to(ptr, spec)
        lib.h3_render.side_effect = lambda engine, inputs, ptr: copy_to(ptr, result)
        with tempfile.TemporaryDirectory() as d, patch.object(worker, "LivePreview"):
            output = pathlib.Path(d) / "image.png"
            job = dict(library="tela.dll", prompt="portrait", seed=42, references=[],
                       width=64, height=32, frames=1, image_options=["image-vae=2d", "audio=none"],
                       vram_budget="8gb", progress_file=str(output.with_suffix(".json")),
                       live_preview={"frames": 1, "native_path": "tiny.safetensors"})
            worker.render(job, output, session)
            session.configure.assert_called_once_with(["image-vae=2d", "audio=none", "preview=tiny.safetensors:fps=24"])
            self.assertEqual(lib.h3_set_progress.call_count, 2)
            with Image.open(output) as image:
                np.testing.assert_array_equal(np.asarray(image), rgb)
            # A video checkpoint reports 24 fps and still renders one frame; other rates are not an H3 still.
            spec.fps = 24
            worker.render(job, output, session)
            self.assertEqual(lib.h3_render.call_count, 2)
            spec.fps = 30
            with self.assertRaisesRegex(RuntimeError, "output spec"):
                worker.render(job, output, session)
            self.assertEqual(lib.h3_render.call_count, 2)
            spec.fps = 0
            result.frame_count = 2
            with self.assertRaisesRegex(RuntimeError, "one H3 image"):
                worker.render(job, output, session)

    def test_render_maps_two_pass_progress_into_tela_bands(self):
        from io import StringIO

        worker = latent_worker
        c = worker.c
        latent = np.zeros(24 * 2 * 2 * 4, dtype=np.float32)
        frames = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        audio = np.zeros(20, dtype=np.float32)
        result = worker.Outputs(frames=frames.ctypes.data_as(worker.RGB), frame_count=5, width=64, height=32,
                                audio=audio.ctypes.data_as(worker.PCM), audio_samples=10, audio_rate=32000,
                                latent=latent.ctypes.data_as(worker.PCM), latent_floats=latent.size)
        spec = worker.OutputSpec(fps=24, family=b"h3", latent_c=24)
        single, first, second = (0, 1, 0., 1.), (0, 2, 0., .75), (1, 2, .75, 1.)
        band = [single]
        callbacks = []
        pairs, waits = [], []

        def read_pass(engine, index, count, start, end):
            index._obj.value, count._obj.value, start._obj.value, end._obj.value = band[0]
            return 0

        def copy_to(ptr, obj):
            c.memmove(ptr, c.byref(obj), c.sizeof(obj))
            return 0

        def fire(stage, step=0, steps=0, block=0, blocks=1):
            prefix = worker.ProgressPrefix(stage=stage, step=step, steps=steps, block=block, blocks=blocks)
            callbacks[0](None, c.pointer(prefix))

        def sample(steps, blocks=4):
            fire(2, 0, steps)
            for step in range(steps):
                for block in range(blocks):
                    fire(3, step, steps, block, blocks)
                fire(4, step, steps, blocks, blocks)

        def render(engine, inputs, ptr):
            # Tela v0.5.26 encodes once, in the render prologue, before either pass band is set: ENCODE_START
            # (stage 0) and ENCODE_DONE (stage 1) arrive under the default single band.
            fire(0, 0, 6)
            fire(1, 0, 6)
            band[0] = first
            sample(6)
            band[0] = single        # the latent upscale handoff runs outside both pass bands and emits nothing
            band[0] = second
            sample(8)               # the refine pass opens directly with SAMPLE_START carrying its own step count
            band[0] = single        # decode and done report no pass band either
            fire(5, 0, 8)
            fire(6, 0, 8)
            fire(7, 0, 8)
            return copy_to(ptr, result)

        lib = Mock()
        lib.tela_get_progress_pass = read_pass
        lib.h3_get_output_spec.side_effect = lambda engine, ptr: copy_to(ptr, spec)
        lib.h3_render.side_effect = render
        session = Mock()
        session.load.return_value = lib, 5, worker.InputsV5
        wrap = worker.PROGRESS_FN
        with (tempfile.TemporaryDirectory() as d, patch("sys.stderr", new_callable=StringIO),
              patch.object(worker, "PROGRESS_FN", side_effect=lambda fn: callbacks.append(fn) or wrap(fn)),
              patch.object(worker, "step_waiter", return_value=lambda event: waits.append(len(pairs))),
              patch.object(worker, "write_progress", side_effect=lambda path, pair: pairs.append(pair) or True)):
            output = pathlib.Path(d) / "tela.npz"
            job = dict(library="tela.dll", checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                       tokenizer="tokenizer", vram_budget="auto", sampler="euler", knots="1,.8,.6,.4,.2,.1,0", loras=[],
                       prompt="p", seed=1, references=[], width=64, height=32, frames=5, preview=False,
                       progress_file=str(output.with_name("progress.json")),
                       native_upscale=dict(path="up", mode="denoise", scale=2., denoise=.2, refine_steps=8))
            worker.render(job, str(output), session)
            self.assertTrue(output.is_file())
        self.assertEqual(waits[:2], [0, 1])
        values = [value for value, _ in pairs]
        # Encoding precedes both bands, so its single write keeps the raw pair of six steps (6 * 10 + 2 units);
        # ENCODE_DONE repeats it and is not written again.
        self.assertEqual(pairs[0], (0, 62))
        banded = pairs[1:]
        self.assertTrue(all(total == worker.PROGRESS_BAND_UNITS for _, total in banded), banded)
        self.assertEqual(values, sorted(values), "progress went backwards")
        self.assertEqual(len(set(values)), len(values), "duplicate progress writes")
        self.assertEqual(banded[0], (12, 1000))  # SAMPLE_START of six steps inside the first 75 %
        self.assertEqual(max(v for v in values if v < 750), 738)  # the last STEP of the first pass
        self.assertEqual(pairs[-1], (1000, 1000))
        # The refine pass keeps BLOCK granularity: eight steps of four blocks, not eight step ticks.
        refine = [v for v in values if v > 750]
        self.assertGreaterEqual(len(refine), 30)
        self.assertEqual(refine[0], 753)  # SAMPLE_START under the second band: one of 82 units past 75 %
        # An ENCODE event inside the refine band would map to exactly 750; Tela never emits one there.
        self.assertNotIn(750, values)

    def test_progress_keeps_last_good_file_when_windows_denies_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "progress.json"
            self.assertTrue(latent_worker.write_progress(path, (1, 6)))
            with patch.object(pathlib.Path, "replace", side_effect=PermissionError):
                self.assertFalse(latent_worker.write_progress(path, (2, 6)))
            self.assertEqual(json.loads(path.read_text()), {"value": 1, "max": 6})
            self.assertFalse(path.with_suffix(".tmp").exists())
            self.assertTrue(latent_worker.write_progress(path, (3, 6)))
            self.assertEqual(json.loads(path.read_text()), {"value": 3, "max": 6})

    def test_media_unmaps_even_with_live_references_after_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "audio.npy"
            np.save(path, np.zeros((100, 2), dtype=np.float32))
            with self.assertRaisesRegex(RuntimeError, "failed"), ExitStack() as resources:
                audio, rate = latent_worker.load_pcm({"sound": path, "sound_rate": 32000}, "sound", resources)
                self.assertEqual(rate, 32000)
                mapping = audio._mmap
                self.assertFalse(mapping.closed)
                raise RuntimeError("failed")
            self.assertTrue(mapping.closed)
            path.unlink()

    def test_empty_preview_indices_are_rejected_before_copy(self):
        event = Mock(video_t=1, video_h=1, video_w=1, latent_channels=24, is_device=True)
        with self.assertRaisesRegex(ValueError, "preview frame"):
            latent_worker.copy_preview_latent(event, Mock(), [])

    def test_unified_engine_symbols_include_probes_session_and_audio(self):
        names = ("abi_version", "open", "set", "render", "get_audio_latent",
                 "set_progress", "get_output_spec", "free_vram", "close")
        for prefix in ("h3_", "tela_"):
            lib = Mock(spec=[prefix + name for name in names])
            with self.subTest(prefix=prefix), patch.object(latent_worker.c, "CDLL", return_value=lib):
                adapter = latent_worker.load_engine_library("local")
                for name in names:
                    self.assertIs(getattr(adapter, "h3_" + name), getattr(lib, prefix + name))
                self.assertIs(latent_worker.audio_reader(adapter), getattr(lib, prefix + "get_audio_latent"))

    def test_audio_latent_is_copied_before_the_next_render(self):
        c = latent_worker.c
        buf = np.ones((32, 2, 65), dtype=np.float32)

        def read(engine, data, count, shape, ndim):
            c.cast(data, c.POINTER(c.POINTER(c.c_float)))[0] = buf.ctypes.data_as(c.POINTER(c.c_float))
            count._obj.value = buf.size
            shape[:3] = buf.shape
            ndim._obj.value = 3
            return 0

        self.assertIsNone(latent_worker.audio_reader(object()))
        for symbol in ("h3_get_audio_latent", "tela_get_audio_latent"):
            lib = Mock(spec=[symbol])
            getattr(lib, symbol).side_effect = read
            reader = latent_worker.audio_reader(lib)
            buf.fill(1)
            sound = latent_worker.copy_audio_latent(reader, None, 65)
            buf.fill(0)
            self.assertTrue(np.all(sound == 1))
            with self.assertRaisesRegex(RuntimeError, "invalid audio"):
                latent_worker.copy_audio_latent(reader, None, 64)
            with self.assertRaisesRegex(RuntimeError, "invalid audio"):
                latent_worker.generated_audio_latent(lib, None, 93)
            buf.fill(np.nan)
            with self.assertRaisesRegex(RuntimeError, "non-finite"):
                latent_worker.generated_audio_latent(lib, None, 65)
            buf.fill(1)
            self.assertTrue(np.array_equal(latent_worker.generated_audio_latent(lib, None, 65), buf))
        self.assertIsNone(latent_worker.generated_audio_latent(object(), None, 65))

    @unittest.skipUnless(os.name == "nt", "Only Windows has code pages for paths")
    def test_unified_library_switches_narrow_paths_to_utf8(self):
        self.addCleanup(locale.setlocale, locale.LC_CTYPE, locale.setlocale(locale.LC_CTYPE))
        # Tela's std::filesystem asks this function how to convert a path.
        code_page = getattr(latent_worker.c.CDLL("ucrtbase"), "___lc_codepage_func")
        for symbol, expected in (("h3_abi_version", 1252), ("tela_abi_version", 65001)):
            with self.subTest(symbol=symbol), patch.object(latent_worker.c, "CDLL", return_value=Mock(spec=[symbol])):
                locale.setlocale(locale.LC_CTYPE, "English_United States.1252")
                latent_worker.load_engine_library("tela.dll")
                self.assertEqual(code_page(), expected)

    def test_unified_paths_are_utf8_for_open_and_reset(self):
        session = latent_worker.EngineSession()
        lib = Mock()
        session.library = latent_worker._TelaSymbols(lib)
        lib.tela_open.return_value = 21
        lib.tela_set.return_value = 0
        for key in ("checkpoint", "lora"):
            option = key + "=F:/测试目录/模型🐑.safetensors"
            session.configure([option])
            if key == "checkpoint":
                self.assertEqual(lib.tela_open.call_args.args[0][0], option.encode("utf-8"))
            else:
                self.assertEqual(lib.tela_set.call_args.args[1][1], option.encode("utf-8"))

    def test_configure_warm_engine_resets_only_when_options_change(self):
        worker = latent_worker
        session = worker.EngineSession()
        session.library = Mock()
        session.library.h3_open.return_value = 123
        session.library.h3_set.return_value = 0
        self.assertEqual(session.configure(["checkpoint=a", "first-frame=frame.png"]), 123)
        self.assertEqual(session.configure(["checkpoint=a", "first-frame=frame.png"]), 123)
        self.assertEqual(session.configure(["checkpoint=a"]), 123)
        session.library.h3_open.assert_called_once()
        self.assertEqual(list(session.library.h3_set.call_args.args[1]), [b"reset", b"checkpoint=a"])

    def test_one_shot_does_not_leak_between_resident_tasks(self):
        session = latent_worker.EngineSession()
        session.library = Mock()
        session.library.h3_open.return_value = 123
        session.library.h3_set.return_value = 0
        session.configure(["checkpoint=a"])
        for flags in (["one-shot=on"], ["one-shot=off"], []):
            session.configure(["checkpoint=a", *flags])
            self.assertEqual(list(session.library.h3_set.call_args.args[1]),
                             [b"reset", b"checkpoint=a", *(flag.encode() for flag in flags)])
        session.library.h3_open.assert_called_once()

    def test_one_shot_configures_the_engine_before_every_render(self):
        # Tela may have dropped the DiT for the last decode, and only tela_set loads it again.
        for mode, updates in (("on", 2), ("off", 0)):
            with self.subTest(mode=mode):
                session = latent_worker.EngineSession()
                session.library = Mock()
                session.library.h3_open.return_value = 123
                session.library.h3_set.return_value = 0
                for _ in range(3):
                    self.assertEqual(session.configure(["checkpoint=a", f"one-shot={mode}"]), 123)
                session.library.h3_open.assert_called_once()
                self.assertEqual([list(call.args[1]) for call in session.library.h3_set.call_args_list],
                                 [[b"reset", b"checkpoint=a", b"one-shot=on"]] * updates)

    def test_replay_reports_the_steps_of_its_request(self):
        worker = latent_worker
        c = worker.c
        latent = np.ones(24 * 2 * 2 * 4, dtype=np.float32)
        result = worker.Outputs(latent=latent.ctypes.data_as(worker.PCM), latent_floats=latent.size)
        registered, pairs, waits = [], [], []

        def render(engine, inputs, ptr, steps=3, status=0):
            def fire(stage, step=0, block=0):
                event = worker.ProgressPrefix(stage=stage, step=step, steps=steps, block=block, blocks=4)
                c.cast(registered[-1], worker.PROGRESS_FN)(None, c.pointer(event))

            if registered and registered[-1]:
                # A request is packed already. Tela sends no encode or decode events for it.
                fire(2)
                for step in range(steps):
                    for block in range(4):
                        fire(3, step, block)
                    fire(4, step)
                fire(7)
            c.memmove(ptr, c.byref(result), c.sizeof(result))
            return status

        library = Mock()
        library.h3_get_output_spec.return_value = 0
        library.h3_error.return_value = b"render cancelled"
        library.h3_set_progress.side_effect = lambda engine, callback, context: registered.append(callback)
        with (tempfile.TemporaryDirectory() as directory,
              patch.object(worker, "step_waiter", return_value=lambda event: waits.append(len(pairs))),
              patch.object(worker, "write_progress", side_effect=lambda path, pair: pairs.append((path, pair)) or True)):
            output, report = pathlib.Path(directory) / "refined.safetensors", pathlib.Path(directory) / "progress.json"
            job = {"library": "tela.dll", "latent_shape": [24, 2, 2, 4]}

            def replay(progress=True, **options):
                registered.clear()
                pairs.clear()
                waits.clear()
                library.h3_render.side_effect = lambda *args: render(*args, **options)
                worker.render_replay(library, "engine", 5, worker.InputsV5(),
                                     dict(job, **({"progress_file": str(report)} if progress else {})), output)

            for steps in (1, 3):
                with self.subTest(steps=steps):
                    replay(steps=steps)
                    self.assertEqual({path for path, _ in pairs}, {report})
                    values = [value for _, (value, total) in pairs if total == steps * 10 + 2]
                    self.assertEqual(len(values), len(pairs))
                    self.assertEqual((values[0], values[-1]), (1, steps * 10 + 2))
                    self.assertEqual(values, sorted(set(values)))
                    self.assertGreater(len(values), steps * 4)
                    self.assertEqual(waits[:2], [0, 1])
                    self.assertIsNone(registered[-1])
            with self.assertRaisesRegex(RuntimeError, "render cancelled"):
                replay(status=1)
            self.assertEqual(len(registered), 2)
            self.assertIsNone(registered[-1])
            replay(progress=False)
            self.assertFalse(registered or pairs or waits)

    def test_step_wait_errors_are_logged_once_per_code_per_render(self):
        worker = latent_worker
        c = worker.c
        library = Mock()
        library.h3_progress_event_bytes.return_value = c.sizeof(worker.ProgressEvent)
        event = worker.ProgressEvent(stage=4, step=1, resident_blocks=50, total_blocks=50)
        pointer = c.cast(c.pointer(event), c.POINTER(worker.ProgressPrefix))
        with patch.object(worker, "open_preview_cuda") as load, patch.object(worker.sys, "stderr") as stderr:
            load.return_value.cudaStreamSynchronize.side_effect = [0, 700, 700, 719, 700]
            wait = worker.step_waiter(library, 5, pathlib.Path("tela.dll"))
            for _ in range(4):
                wait(pointer)
            worker.step_waiter(library, 5, pathlib.Path("tela.dll"))(pointer)
            lines = [args[0] for args, _ in stderr.write.call_args_list if args[0].strip()]
            self.assertEqual(lines, [f"cudaStreamSynchronize failed (CUDA error {code}, step 2)."
                                     for code in (700, 719, 700)])

    def test_a_step_counts_after_the_gpu_has_finished_it(self):
        worker = latent_worker
        c = worker.c
        library = Mock()
        measure = library.h3_progress_event_bytes
        with patch.object(worker, "open_preview_cuda") as load:
            load.return_value.cudaStreamSynchronize.return_value = 0

            def waits(abi=5, size=c.sizeof(worker.ProgressEvent), **fields):
                load.return_value.reset_mock()
                measure.return_value = size
                event = worker.ProgressEvent(cuda_stream=77, **{"stage": 4, "resident_blocks": 50, "total_blocks": 50, **fields})
                wait = worker.step_waiter(library, abi, pathlib.Path("tela.dll"))
                wait(c.cast(c.pointer(event), c.POINTER(worker.ProgressPrefix)))
                calls = [call.args for call in load.return_value.cudaStreamSynchronize.call_args_list]
                self.assertIn(calls, ([], [(77,)]))
                return bool(calls)

            self.assertTrue(waits())
            self.assertFalse(waits(stage=3))
            # Streamed blocks hold Tela back already. A wait would delay the uploads for the next step.
            self.assertFalse(waits(resident_blocks=49))
            # Without this layout the stream cannot be read. ABI 2 does not report its size.
            self.assertFalse(waits(size=8))
            measure.reset_mock()
            self.assertFalse(waits(abi=2))
            measure.assert_not_called()
            load.side_effect = OSError
            self.assertFalse(waits())

    def test_native_replay_starts_with_an_empty_input(self):
        inputs = latent_worker.replay_inputs(latent_worker.InputsV5, "request.safetensors")
        self.assertEqual(inputs.request, b"request.safetensors")
        self.assertFalse(inputs.prompt or inputs.guide or inputs.sheets or inputs.audio_refs)

    @unittest.skipUnless(os.name == "nt", "requires the Windows ANSI code page")
    def test_windows_dll_encodes_paths_in_the_ansi_code_page(self):
        path = "F:/中文模型/权重.safetensors"
        try:
            path.encode("mbcs")
        except UnicodeEncodeError:
            self.skipTest("local ANSI code page cannot represent the sample path")
        for key, value in (
            ("checkpoint", path), ("text-encoder", path), ("video-vae", path),
            ("video-vae-decode", path), ("audio-vae", path), ("image-vae", path), ("plato-key", path),
            ("tokenizer", path), ("first-frame", path), ("last-frame", path), ("lora", f"{path}:0.4:branch"),
        ):
            with self.subTest(key=key):
                option = f"{key}={value}"
                self.assertEqual(latent_worker.encode_native_option(option), option.encode("mbcs"))
        self.assertEqual(latent_worker.encode_native_option("prompt=中文"), "prompt=中文".encode("utf-8"))

    @unittest.skipUnless(os.name == "nt", "requires the Windows ANSI code page")
    def test_windows_dll_rejects_lossy_path_encoding(self):
        for character in ("🧪", "中文", "العربية"):
            option = f"checkpoint=F:/{character}/h3.safetensors"
            try:
                if option.encode("mbcs").decode("mbcs") == option:
                    continue
            except UnicodeError:
                pass
            with self.assertRaisesRegex(ValueError, "Windows.*checkpoint"):
                latent_worker.encode_native_option(option)
            return
        self.skipTest("local ANSI code page can round-trip all sample paths")

    @unittest.skipIf(os.name == "nt", "requires a non-Windows host")
    def test_native_model_paths_remain_utf8_on_other_platforms(self):
        option = "checkpoint=/models/中文模型/权重.safetensors"
        self.assertEqual(latent_worker.encode_native_option(option), option.encode("utf-8"))

    def test_abi4_input_layout_preserves_the_abi2_prefix(self):
        self.assertEqual(latent_worker.c.sizeof(latent_worker.Inputs), 128)
        self.assertEqual(latent_worker.c.sizeof(latent_worker.InputsV4), 144)
        self.assertEqual(latent_worker.InputsV4.guides.offset, 128)
        self.assertEqual(latent_worker.InputsV4.guide_count.offset, 136)

    def test_abi5_layout_and_independent_audio_array(self):
        worker = latent_worker
        self.assertEqual([worker.c.sizeof(t) for t in
                          (worker.PictureV5, worker.GuideVideoV5, worker.AudioRef, worker.InputsV5)],
                         [32, 64, 24, 160])
        self.assertEqual(worker.PictureV5.window_mask.offset, 24)
        self.assertEqual(worker.GuideVideoV5.window_mask.offset, 56)
        self.assertEqual(worker.InputsV5.audio_refs.offset, 144)
        self.assertEqual(worker.InputsV5.audio_ref_count.offset, 152)
        guide = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        sound = np.ones((200, 2), dtype=np.float32)
        values = [index / 16 for index in range(1, 17)]
        refs = [(np.full((120, 1), value, dtype=np.float32), 32000) for value in values]
        for count in (3, 16):
            inputs = worker.InputsV5()
            worker.populate_media(inputs, 5, guide, 24, sound, 44100, None, 0, refs[:count])
            self.assertEqual(inputs.guides[0].audio_rate, 44100)
            self.assertEqual(inputs.guides[0].window_mask, 0)
            self.assertEqual(inputs.audio_ref_count, count)
            self.assertEqual([inputs.audio_refs[i].pcm[0] for i in range(count)], values[:count])

    def test_several_guides_keep_their_own_size_and_sound(self):
        worker = latent_worker
        guides = [np.full((5, 32, 64 + 16 * i, 3), i, dtype=np.uint8) for i in range(3)]
        first, last, voice = (np.full((100 * i, 2), i / 4, dtype=np.float32) for i in (1, 2, 3))
        more = [(guides[1], None, 0), (guides[2], last, 48000)]
        for abi, input_type in ((4, worker.InputsV4), (5, worker.InputsV5)):
            for sound in (None, voice):
                with self.subTest(abi=abi, sound=sound is not None):
                    inputs = input_type()
                    worker.populate_media(inputs, abi, guides[0], 24, first, 44100, sound, 32000, more_guides=more)
                    self.assertEqual(inputs.guide_count, 3)
                    sent = [inputs.guides[i] for i in range(3)]
                    self.assertEqual([(g.rgb[0], g.frames, g.width, g.height, g.fps) for g in sent],
                                     [(i, 5, 64 + 16 * i, 32, 24) for i in range(3)])
                    # As with one guide, a single external clip replaces the guide sound on ABI 5 only.
                    muted = abi == 5 and sound is not None
                    self.assertEqual([(g.audio[0], g.audio_samples, g.audio_rate) if g.audio else None for g in sent],
                                     [None] * 3 if muted else [(.25, 100, 44100), None, (.5, 200, 48000)])
                    self.assertEqual(inputs.audio_samples, 300 if sound is not None else 0)
        with self.assertRaisesRegex(ValueError, "v0.5.1.*Update Tela"):
            worker.populate_media(worker.Inputs(), 2, guides[0], 24, first, 44100, None, 0, more_guides=more)

    def test_guide_area_reaches_every_guide(self):
        worker = latent_worker
        guide = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        for abi, input_type in ((4, worker.InputsV4), (5, worker.InputsV5)):
            for more in ((), ((guide, None, 0), (guide, None, 0))):
                for settings, expected in (({}, 0), ({"guide_megapixels": .46}, .46)):
                    with self.subTest(abi=abi, guides=1 + len(more), settings=settings):
                        inputs = input_type()
                        worker.populate_media(inputs, abi, guide, 24, None, 0, None, 0, more_guides=more, **settings)
                        self.assertEqual([inputs.guides[i].megapixels for i in range(inputs.guide_count)],
                                         [expected] * (1 + len(more)))
        with self.assertRaisesRegex(ValueError, "Video Megapixels.*v0.5.1.*Update Tela"):
            worker.populate_media(worker.Inputs(), 2, guide, 24, None, 0, None, 0, guide_megapixels=.46)

    def test_preview_loads_cuda_runtime_bundled_with_tela(self):
        from unittest.mock import patch

        for platform, library_name, cuda_name in (
            ("nt", "h3.dll", "cudart64_13.dll"),
            ("nt", "h3.dll", "cudart64_12.dll"),
            ("posix", "libh3.so", "libcudart.so.13"),
            ("posix", "libh3.so", "libcudart.so.12"),
        ):
            with self.subTest(cuda_name=cuda_name), tempfile.TemporaryDirectory() as folder:
                library = pathlib.Path(folder) / library_name
                cuda_runtime = library.with_name(cuda_name)
                cuda_runtime.touch()
                with patch.object(latent_worker.os, "name", platform), patch.object(latent_worker.c, "CDLL") as load:
                    latent_worker.open_preview_cuda(library)
                load.assert_called_once_with(str(cuda_runtime))

    def test_preview_frame_copies_each_channel_at_the_requested_time(self):
        planes = np.arange(24 * 3 * 2 * 4, dtype=np.float32).reshape(24, 3, 2, 4)
        ev = latent_worker.ProgressEvent(video_t=3, video_h=2, video_w=4, denoised=planes.ctypes.data_as(latent_worker.PCM))
        result = latent_worker.copy_preview_latent(ev)
        np.testing.assert_array_equal(result, planes[:, 1])
        planes[:] = -1
        self.assertGreater(result.min(), -1)

    def test_preview_encodes_uniformly_sampled_animation_at_requested_size(self):
        import base64
        from io import BytesIO
        import json
        from PIL import Image

        latent = np.zeros((24, 5, 2, 4), dtype=np.float32)
        latent[0] = np.linspace(-1, 1, 5)[:, None, None]
        event = latent_worker.ProgressEvent(video_t=5, video_h=2, video_w=4,
                                            denoised=latent.ctypes.data_as(latent_worker.PCM))
        factors = np.zeros((24, 3), dtype=np.float32)
        factors[0, 0] = 1
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "preview.json"
            preview = latent_worker.LivePreview(dict(path=path, factors=factors, bias=np.zeros(3),
                                                     frames=3, size=64, fps=12), path.with_name("h3.dll"))
            preview.submit(event, (11, 62))
            packet = json.loads(path.read_text())
            with Image.open(BytesIO(base64.b64decode(packet["webp"]))) as image:
                self.assertEqual(image.size, (64, 32))
                self.assertEqual(image.n_frames, 3)

    def test_abi4_keeps_video_sound_and_standalone_audio_separate(self):
        video = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        video_audio = np.ones((200, 2), dtype=np.float32)
        separate_audio = np.full((120, 1), 0.5, dtype=np.float32)
        inputs = latent_worker.InputsV4()
        latent_worker.populate_media(inputs, 4, video, 24, video_audio, 44100, separate_audio, 32000)
        self.assertEqual(inputs.guide_count, 1)
        self.assertFalse(inputs.guide)
        guide = inputs.guides[0]
        self.assertEqual((guide.frames, guide.width, guide.height, guide.fps), (5, 64, 32, 24))
        self.assertEqual((guide.audio_samples, guide.audio_channels, guide.audio_rate), (200, 2, 44100))
        self.assertEqual((inputs.audio_samples, inputs.audio_channels, inputs.audio_rate), (120, 1, 32000))
        self.assertEqual((guide.audio[0], inputs.audio[0]), (1, 0.5))

    def test_abi2_retains_guide_audio_as_fallback(self):
        video = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        video_audio = np.ones((200, 2), dtype=np.float32)
        inputs = latent_worker.Inputs()
        latent_worker.populate_media(inputs, 2, video, 24, video_audio, 44100, None, 0)
        self.assertTrue(inputs.guide)
        self.assertEqual((inputs.audio_samples, inputs.audio_channels, inputs.audio_rate), (200, 2, 44100))

    def test_abi5_single_external_audio_still_replaces_guide_soundtrack(self):
        video = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        guide_audio = np.ones((200, 2), dtype=np.float32)
        external_audio = np.full((120, 1), 0.5, dtype=np.float32)
        inputs = latent_worker.InputsV5()
        latent_worker.populate_media(inputs, 5, video, 24, guide_audio, 44100, external_audio, 32000)
        self.assertEqual(inputs.guide_count, 1)
        self.assertFalse(inputs.guides[0].audio)
        self.assertEqual((inputs.audio[0], inputs.audio_rate), (0.5, 32000))

    def test_73_frames_match_comfy_h3_video_latent(self):
        self.assertEqual(latent_worker.video_shape(480, 864, 73, 24 * 22 * 54 * 30), (24, 22, 54, 30))

    def test_inconsistent_dll_output_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "latent"):
            latent_worker.video_shape(480, 864, 73, 24 * 17 * 54 * 30)

    def test_pika_profile_uses_reference_schedule(self):
        job = dict(checkpoint="E:/ref.safetensors", text_encoder="E:/encoder.safetensors",
                   video_vae="F:/video.safetensors", audio_vae="F:/audio.safetensors",
                   lora="F:/pika.safetensors", tokenizer="F:/assets/tokenizer", vram_budget="12gb")
        job["extra_loras"] = [{"path": "F:/identity.safetensors", "strength": 0.4, "mode": "branch"}]
        options = latent_worker.pika_options(job)
        self.assertIn("sampler=lcm", options)
        self.assertIn("steps=6", options)
        self.assertIn("knots=1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0", options)
        self.assertEqual(options[-2:], ["lora=F:/pika.safetensors:1.0:branch",
                                       "lora=F:/identity.safetensors:0.4:branch"])

    def test_generation_accepts_zero_or_ordered_weighted_loras(self):
        job = dict(checkpoint="E:/h3.safetensors", text_encoder="E:/encoder.safetensors",
                   video_vae="F:/video.safetensors", audio_vae="F:/audio.safetensors",
                   tokenizer="F:/assets/tokenizer", vram_budget="12gb", sampler="euler", knots="1,0")
        self.assertEqual(latent_worker.generation_options(dict(job, loras=[]))[-1], "lora=none")
        host = {"preload-codecs": "on", "ram-budget": "48gb"}
        opts = latent_worker.generation_options(dict(job, loras=[], host_options=host), 5)
        self.assertIn("preload-codecs=on", opts)
        self.assertIn("ram-budget=48gb", opts)
        self.assertEqual([x for x in opts if not x.startswith(("preload-codecs=", "ram-budget="))],
                         latent_worker.generation_options(dict(job, loras=[]), 5))
        specs = ["F:/identity.safetensors:0.4:branch", "F:/style.safetensors:0.7:fold"]
        options = latent_worker.generation_options(dict(job, loras=specs))
        self.assertEqual(options[-3:], ["lora=none", *(f"lora={spec}" for spec in specs)])

    def test_native_upscale_split_and_refine_schedules(self):
        job = dict(checkpoint="base", text_encoder="encoder", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="euler", loras=[])
        for mode, count in (("2+1", 3), ("3+1", 4), ("denoise", 8)):
            spec = dict(path="F:/模型/up.safetensors", mode=mode, scale=2., denoise=.2)
            knots = ",".join(str(x/count) for x in range(count, -1, -1))
            options = latent_worker.generation_options(dict(job, knots=knots, native_upscale=spec), 5)
            self.assertIn(f"steps={count}", options)
            suffix = "denoise=0.2" if mode == "denoise" else mode
            self.assertIn(f"latent-upscaler=F:/模型/up.safetensors:x2:{suffix}", options)
            self.assertEqual(f"knots={knots}" in options, mode == "denoise")

        for steps in (1, 2):
            spec = dict(path="refvsr", mode="refvsr", scale=2., denoise=.5, steps=steps)
            options = latent_worker.generation_options(dict(job, knots="1,.8,0", native_upscale=spec), 5)
            self.assertIn(f"latent-upscaler=refvsr:x2:denoise=0.5:steps={steps}", options)
            self.assertIn("knots=1,.8,0", options)
        for mode, suffix in (("4+2", ":4+2"), ("upscale_only", "")):
            spec = dict(path="lms", mode=mode, scale=2.)
            options = latent_worker.generation_options(dict(job, knots=latent_worker.PIKA_KNOTS,
                                                           native_upscale=spec, explicit_schedule=True), 5)
            self.assertIn("latent-upscaler=lms:x2" + suffix, options)
            self.assertIn("knots=" + latent_worker.PIKA_KNOTS, options)
            self.assertFalse(any(opt.startswith("steps=") for opt in options))
        spec = dict(path="lms", mode="2+1", scale=2., split_sigma=.72)
        options = latent_worker.generation_options(dict(job, knots="1,.9,.7,0", native_upscale=spec), 5)
        self.assertIn("latent-upscaler=lms:x2:2+1:split=0.72", options)

    def test_generation_preserves_forced_audio_and_video_shift(self):
        job = dict(checkpoint="E:/h3.safetensors", text_encoder="E:/encoder.safetensors",
                   video_vae="F:/video.safetensors", audio_vae="F:/audio.safetensors",
                   tokenizer="F:/assets/tokenizer", vram_budget="12gb", sampler="euler", knots="1,0",
                   loras=[], shift="6/3", audio_mode="forced")
        self.assertIn("shift=6/3", latent_worker.generation_options(job))
        self.assertIn("audio=forced", latent_worker.generation_options(job))

    def test_attention_changes_only_explicitly_requested_native_options(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="euler", knots="1,0", loras=[])
        for abi in (2, 4):
            default = latent_worker.generation_options(job, abi)
            self.assertEqual(latent_worker.generation_options(dict(job, spark=None), abi), default)
            for mode in ("on", "off"):
                selected = latent_worker.generation_options(dict(job, spark=mode), abi)
                self.assertEqual(selected, [*default, f"spark={mode}"])

    def test_pinned_references_and_persona_packs_follow_the_loras(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="euler", knots="1,0", loras=["lora:1:fold"])
        default = latent_worker.generation_options(job, 5)
        locked = latent_worker.generation_options(dict(job, pins=[None, 0, 157], refmods=["F:/packs/hero.safetensors"]), 5)
        self.assertEqual(locked, [*default, "pins=none,0,157", "refmod=F:/packs/hero.safetensors"])
        self.assertEqual(latent_worker.generation_options(dict(job, pins=[], refmods=[]), 5), default)
        self.assertEqual(latent_worker.encode_native_option("refmod=F:/packs/hero.safetensors"),
                         "refmod=F:/packs/hero.safetensors".encode("mbcs" if os.name == "nt" else "utf-8"))

    def test_frame_locks_require_the_runtime_that_supports_the_selected_pins(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="euler", knots="1,0", loras=[],
                   pins=[0])
        with self.assertRaisesRegex(ValueError, "v0.5.1.*Tela Check Runtime.*Update Tela"):
            latent_worker.generation_options(job, 2)
        self.assertIn("pins=0", latent_worker.generation_options(job, 4))
        mixed = dict(job, pins=[None, 0])
        for abi in (2, 4):
            with self.subTest(abi=abi), self.assertRaisesRegex(ValueError, "v0.5.8.*Tela Check Runtime.*Update Tela"):
                latent_worker.generation_options(mixed, abi)
        self.assertIn("pins=none,0", latent_worker.generation_options(mixed, 5))

    def test_explicit_schedule_omits_steps_that_override_knots_in_tela(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="piflow", knots="1,0.8,0.4,0", loras=[])
        for abi in (2, 4):
            legacy = latent_worker.generation_options(job, abi)
            explicit = latent_worker.generation_options(dict(job, explicit_schedule=True), abi)
            self.assertIn("steps=3", legacy)
            self.assertIn("knots=1,0.8,0.4,0", explicit)
            self.assertEqual(explicit, [option for option in legacy if option != "steps=3"])

    def test_progress_units_monotonically_advance_across_stages(self):
        enc = latent_worker.progress_units(0, 0, 6, 0, 50, 6)
        mid = latent_worker.progress_units(3, 2, 6, 25, 50, 6)
        step_done = latent_worker.progress_units(4, 2, 6, 50, 50, 6)
        done = latent_worker.progress_units(7, 6, 6, 50, 50, 6)
        self.assertEqual(enc[1], done[1])
        self.assertLess(enc[0], mid[0])
        self.assertLess(mid[0], step_done[0])
        self.assertEqual(done[0], done[1])

    def test_tileshare_is_opt_in_for_native_video_decode(self):
        job = dict(checkpoint="E:/h3.safetensors", text_encoder="E:/encoder.safetensors",
                   video_vae="F:/video.safetensors", audio_vae="F:/audio.safetensors",
                   tokenizer="F:/assets/tokenizer", vram_budget="auto", sampler="euler",
                   knots="1,0", loras=[])
        option = "quant=vae-video-dec=int8:tile"
        default = latent_worker.generation_options(job)
        self.assertNotIn(option, default)
        self.assertEqual(latent_worker.generation_options(dict(job, vae_tileshare=False)), default)
        enabled = latent_worker.generation_options(dict(job, vae_tileshare=True))
        self.assertEqual(enabled.count(option), 1)
        self.assertEqual([argument for argument in enabled if argument != option], default)
        abi4 = latent_worker.generation_options(dict(job, vae_tileshare=True), abi=4)
        int8 = "quant=vae-video-dec=int8"
        self.assertLess(abi4.index(int8), abi4.index("video-vae-decode=F:/video.safetensors"))
        self.assertNotIn(option, abi4)

    def test_v2_reports_unsupported_runtime_options_at_sampling(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="euler", knots="1,0", loras=[],
                   strict_runtime_options=True)
        for abi in (4, 5):
            with self.subTest(abi=abi), self.assertRaisesRegex(ValueError, "TileShare.*Tela Check Runtime"):
                latent_worker.generation_options(dict(job, vae_tileshare=True), abi)
        self.assertIn("quant=vae-video-dec=int8:tile",
                      latent_worker.generation_options(dict(job, vae_tileshare=True), 2))
        with self.assertRaisesRegex(ValueError, "Live Preview.*Tela Check Runtime.*Update Tela"):
            latent_worker.generation_options(dict(job, live_preview=True), 2)
        latent_worker.generation_options(dict(job, live_preview=True), 4)
        with self.assertRaisesRegex(ValueError, "res_multistep.*Tela Check Runtime.*Update Tela"):
            latent_worker.generation_options(dict(job, sampler="res_multistep"), 4)

    def test_force_single_pass_covers_the_entire_clip_at_the_same_budget(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", frames=243, vram_budget="6gb", sampler="lcm", knots="1,0", loras=[])
        default = latent_worker.generation_options(job)
        enabled = latent_worker.generation_options(dict(job, force_single_pass=True))
        self.assertIn("vram-budget=6gb", enabled)
        self.assertIn("window-frames=243", enabled)
        self.assertEqual([item for item in enabled if item != "window-frames=243"], default)

    def test_v2_window_settings_are_forwarded_and_gated_by_runtime(self):
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", frames=243, vram_budget="auto", sampler="lcm", knots="1,0", loras=[])
        window = dict(window_frames=124, window_overlap=39, window_blend="warmup:4:5", window_rope="global")
        manual = dict(job, window_settings=window)
        flags = [item for item in latent_worker.generation_options(manual, 5) if item.startswith("window-")]
        self.assertCountEqual(flags, ["window-frames=124", "window-overlap=39", "window-blend=warmup:4:5", "window-rope=global"])
        with self.assertRaisesRegex(ValueError, "Tela v0.5.1.*Tela Check Runtime.*Update Tela"):
            latent_worker.generation_options(manual, 2)
        single = latent_worker.generation_options(dict(manual, force_single_pass=True), 2)
        self.assertEqual([item for item in single if item.startswith("window-")], ["window-frames=243"])

    def test_pin_progress_ignores_local_blocks_and_keeps_global_total_until_end(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text("context_window mode=auto windows=5 rope=local blend=pin\n", encoding="utf-8")
            progress = latent_worker.RenderProgress(6, log)
            self.assertEqual(progress.update(2, 0, 6, 0, 50), (1, 302))
            self.assertIsNone(progress.update(3, 0, 6, 25, 50))
            self.assertEqual(progress.update(4, 0, 30, 0, 50), (11, 302))
            self.assertEqual(progress.update(4, 5, 30, 0, 50), (61, 302))
            self.assertIsNone(progress.update(3, 0, 6, 5, 50))
            self.assertEqual(progress.update(4, 6, 30, 0, 50), (71, 302))
            self.assertEqual(progress.update(5, 0, 6, 0, 50), (301, 302))
            self.assertEqual(progress.update(7, 0, 6, 0, 50), (302, 302))

    def test_average_uses_global_step_completions_and_single_pass_keeps_block_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "tela.log"
            single = latent_worker.RenderProgress(6, log)
            single.update(2, 0, 6, 0, 50)
            self.assertEqual(single.update(3, 0, 6, 25, 50), (6, 62))
            log.write_text("context_window mode=auto windows=5 rope=local blend=average\n", encoding="utf-8")
            average = latent_worker.RenderProgress(6, log)
            self.assertEqual(average.update(2, 0, 6, 0, 50), (1, 62))
            self.assertIsNone(average.update(3, 0, 6, 25, 50))
            self.assertEqual(average.update(4, 0, 6, 0, 50), (11, 62))


    def test_abi4_uses_the_global_total_from_sample_start_without_multiplying_it(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text("context_window mode=auto windows=6 rope=local blend=pin\n", encoding="utf-8")
            progress = latent_worker.RenderProgress(6, log, abi=4)
            self.assertEqual(progress.update(2, 0, 36, 0, 50), (1, 362))
            self.assertIsNone(progress.update(3, 0, 6, 25, 50))
            self.assertEqual(progress.update(4, 23, 36, 0, 50), (241, 362))
            self.assertEqual(progress.update(7, 0, 36, 0, 50), (362, 362))


class ReblockReuseTest(unittest.TestCase):
    def test_reblock_reuse_is_sent_only_when_chosen(self):
        windows = dict(window_frames=124, window_overlap=39, window_blend="pin", window_rope="local")
        job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio", tokenizer="tokenizer",
                   frames=243, vram_budget="auto", sampler="lcm", knots="1,.75,.5,.25,0", loras=[], spark="on",
                   window_settings=windows)
        for changes in ({}, {"force_single_pass": True}):
            untouched = latent_worker.generation_options(dict(job, **changes), 5)
            self.assertEqual([option for option in untouched if "reblock" in option], [])
            for mode in ("on", "off"):
                with self.subTest(mode=mode, **changes):
                    options = latent_worker.generation_options(
                        dict(job, **changes, window_settings=dict(windows, reblock_reuse=mode)), 5)
                    after = untouched.index("spark=on") + 1
                    self.assertEqual(options, [*untouched[:after], f"spark-reblock-reuse={mode}", *untouched[after:]])


if __name__ == "__main__":
    unittest.main()
