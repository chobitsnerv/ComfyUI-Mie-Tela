"""Output Mode video_file: the Tela worker encodes the clip and the sampler returns a video file."""
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from _comfy_stubs import load_plugin_module

worker = load_plugin_module("latent_worker")
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


class EncoderCommandTest(unittest.TestCase):
    def test_codec_preset_and_quality_follow_the_spec(self):
        spec = {"ffmpeg": "ffmpeg", "codec": "auto", "preset": None, "crf": 17, "fps": 24}
        command = worker.video_encoder_command(spec, 64, 32, 10, pathlib.Path("a.pcm"), 32000, pathlib.Path("out.mp4"))
        self.assertEqual(command[:3], ["ffmpeg", "-y", "-hide_banner"])
        self.assertEqual(command[command.index("-s") + 1], "64x32")
        self.assertEqual(command[command.index("-c:v") + 1:command.index("-c:v") + 5], ["libx264", "-preset", "medium", "-crf"])
        self.assertEqual(command[command.index("-crf") + 1], "17")
        self.assertNotIn("-shortest", command)
        self.assertEqual(command[command.index("-c:a") + 1:command.index("-c:a") + 4], ["aac", "-b:a", "192k"])
        self.assertEqual(command[command.index("-frames:v") + 1], "10")
        self.assertEqual(command[-1], "out.mp4")
        nvenc = worker.video_encoder_command({**spec, "codec": "h264_nvenc", "crf": 23}, 64, 32, 10, None, 0, pathlib.Path("o.mp4"))
        self.assertEqual(nvenc[nvenc.index("-c:v") + 1:nvenc.index("-c:v") + 9],
                         ["h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v"])
        self.assertNotIn("-c:a", nvenc)
        slow = worker.video_encoder_command({**spec, "codec": "libx264", "preset": "slow"}, 64, 32, 10, None, 0, pathlib.Path("o.mp4"))
        self.assertEqual(slow[slow.index("-preset") + 1], "slow")


class EncodeVideoFileTest(unittest.TestCase):
    def frames(self, count=10, width=64, height=32):
        clip = np.zeros((count, height, width, 3), dtype=np.uint8)
        for index in range(count):
            clip[index, :, :, 0] = index * 20
            clip[index, :, :, 1] = np.linspace(0, 255, width, dtype=np.uint8)
        return clip

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_frames_and_audio_become_a_video_file(self):
        clip = self.frames()
        audio = np.zeros((round(10 * 32000 / 24), 2), dtype=np.float32)
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "tela.mp4"
            spec = {"ffmpeg": FFMPEG, "ffprobe": FFPROBE, "path": str(target), "codec": "auto", "crf": 20, "fps": 24}
            with patch("sys.stderr", new_callable=lambda: __import__("io").StringIO()) as err, \
                    patch.object(worker, "VIDEO_CHUNK_FRAMES", 3):
                result = worker.encode_video_file(spec, clip.ctypes.data_as(worker.RGB), 10, 64, 32, audio, 32000)
            self.assertEqual(result, target)
            self.assertTrue(target.stat().st_size > 0)
            self.assertFalse(target.with_suffix(".pcm").exists(), "the PCM scratch file is removed")
            self.assertIn("video_file path=", err.getvalue())
            if FFPROBE:
                self.assertEqual(worker.probe_frame_count(FFPROBE, target), 10)
                streams = __import__("subprocess").run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type",
                                                        "-of", "csv=p=0", str(target)], capture_output=True, text=True).stdout
                self.assertEqual(sorted(streams.split()), ["audio", "video"])

    def test_missing_ffmpeg_and_frame_count_mismatches_are_errors(self):
        clip = self.frames(2)
        with self.assertRaisesRegex(RuntimeError, "needs ffmpeg"):
            worker.encode_video_file({"path": "x.mp4"}, clip.ctypes.data_as(worker.RGB), 2, 64, 32)
        if not FFMPEG:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "tela.mp4"
            spec = {"ffmpeg": FFMPEG, "ffprobe": "ffprobe", "path": str(target), "codec": "libx264", "preset": "ultrafast"}
            with patch.object(worker, "probe_frame_count", return_value=1), patch("sys.stderr", new_callable=lambda: __import__("io").StringIO()):
                with self.assertRaisesRegex(RuntimeError, "holds 1 frames, but Tela decoded 2"):
                    worker.encode_video_file(spec, clip.ctypes.data_as(worker.RGB), 2, 64, 32)
            broken = {"ffmpeg": FFMPEG, "path": str(pathlib.Path(folder) / "no-such-dir" / "x.mp4"), "codec": "libx264"}
            with self.assertRaisesRegex(RuntimeError, "ffmpeg could not write"):
                worker.encode_video_file(broken, clip.ctypes.data_as(worker.RGB), 2, 64, 32)
        self.assertIsNone(worker.probe_frame_count("no-such-ffprobe-binary", pathlib.Path("x.mp4")))

    def test_the_render_result_keeps_no_frames_when_a_video_file_is_requested(self):
        c = worker.c
        latent = np.zeros(24 * 2 * 2 * 4, dtype=np.float32)
        frames = np.zeros((5, 32, 64, 3), dtype=np.uint8)
        audio = np.zeros(20, dtype=np.float32)
        result = worker.Outputs(frames=frames.ctypes.data_as(worker.RGB), frame_count=5, width=64, height=32,
                                audio=audio.ctypes.data_as(worker.PCM), audio_samples=10, audio_rate=32000,
                                latent=latent.ctypes.data_as(worker.PCM), latent_floats=latent.size)

        def copy_to(ptr, obj):
            c.memmove(ptr, c.byref(obj), c.sizeof(obj))
            return 0

        lib = Mock()
        lib.h3_get_output_spec.side_effect = lambda engine, ptr: copy_to(ptr, worker.OutputSpec(fps=24, family=b"h3", latent_c=24))
        lib.h3_render.side_effect = lambda engine, inputs, ptr: copy_to(ptr, result)
        session = Mock()
        session.load.return_value = lib, 5, worker.InputsV5
        encoded = []
        with (tempfile.TemporaryDirectory() as d, patch("sys.stderr", new_callable=lambda: __import__("io").StringIO()),
              patch.object(worker, "encode_video_file", side_effect=lambda spec, *args: encoded.append((spec, args)))):
            output = pathlib.Path(d) / "tela.npz"
            spec = {"ffmpeg": "ffmpeg", "path": str(pathlib.Path(d) / "tela.mp4"), "codec": "auto", "crf": 17, "fps": 24}
            job = dict(library="tela.dll", checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio",
                       tokenizer="tokenizer", vram_budget="auto", sampler="euler", knots="1,.8,.6,.4,.2,.1,0", loras=[],
                       prompt="p", seed=1, references=[], width=64, height=32, frames=5, preview=True, video_file=spec)
            worker.render(job, str(output), session)
            with np.load(output) as data:
                self.assertEqual(sorted(data.files), ["audio", "audio_rate", "latent"])
            worker.render({**job, "video_file": None}, str(output), session)
            with np.load(output) as data:
                self.assertIn("frames", data.files)
        self.assertEqual(len(encoded), 1)
        spec_seen, (frames_ptr, count, width, height, pcm, rate) = encoded[0]
        self.assertEqual((spec_seen, count, width, height, rate, pcm.shape), (spec, 5, 64, 32, 32000, (10, 2)))


class GenerateLatentVideoFileTest(unittest.TestCase):
    def run_generate(self, folder, fake_process, **kwargs):
        latent_node = load_plugin_module("latent_node")
        backend = load_plugin_module("backend")
        root = pathlib.Path(folder)
        fake_exe = root / "runtime" / "bin" / "tela.exe"
        fake_exe.parent.mkdir(parents=True, exist_ok=True)
        fake_exe.write_bytes(b"exe")
        library = fake_exe.with_name("h3.dll") if sys.platform == "win32" else fake_exe.parent.parent / "lib" / "libh3.so"
        library.parent.mkdir(exist_ok=True)
        library.write_bytes(b"library")
        tok = root / "runtime" / "assets" / "qwen2-tokenizer"
        tok.mkdir(parents=True, exist_ok=True)
        (tok / "vocab.json").write_text("{}", encoding="utf-8")
        with (patch.object(latent_node, "find_executable", return_value=fake_exe),
              patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(root / "temp")),
              patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)),
              patch.object(latent_node, "resolve_weight", return_value=fake_exe),
              patch.object(latent_node, "resolve_tools", return_value=kwargs.pop("tools", {"ffmpeg": "F:/ffmpeg.exe", "ffprobe": "F:/ffprobe.exe"})),
              patch.object(latent_node, "run_output_process", side_effect=fake_process)):
            return latent_node.generate_latent("ckpt.safetensors", "prompt", (320, 512, 39), 1, "auto", "euler", "1,0", (),
                                               [], None, None, **kwargs)

    def test_the_job_asks_the_worker_for_a_file_and_the_path_comes_back(self):
        jobs = []

        def fake_process(cmd, output, *_args, **_kwargs):
            job = json.loads(pathlib.Path(cmd[2]).read_text(encoding="utf-8"))
            jobs.append(job)
            pathlib.Path(job["video_file"]["path"]).write_bytes(b"mp4")
            np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                     audio=np.zeros((52000, 2), dtype=np.float32), audio_rate=np.int64(32000))

        with tempfile.TemporaryDirectory() as folder:
            latent, audio, video = self.run_generate(folder, fake_process,
                                                     video_file={"codec": "auto", "preset": None, "crf": 20})
            self.assertIsInstance(video, pathlib.Path)
            self.assertTrue(video.is_file())
            self.assertEqual(video.name, "tela.mp4")
            self.assertEqual(latent["samples"].shape, (1, 24, 12, 32, 20))
            self.assertEqual(audio["sample_rate"], 32000)
        spec = jobs[0]["video_file"]
        self.assertEqual((spec["codec"], spec["crf"], spec["fps"], spec["ffmpeg"], spec["ffprobe"]),
                         ("auto", 20, 24, "F:/ffmpeg.exe", "F:/ffprobe.exe"))
        self.assertEqual(spec["path"], str(video))
        self.assertTrue(jobs[0]["preview"], "the worker must decode the frames it encodes")

    def test_a_missing_video_file_and_missing_ffmpeg_are_reported(self):
        def no_file(cmd, output, *_args, **_kwargs):
            np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                     audio=np.zeros((52000, 2), dtype=np.float32), audio_rate=np.int64(32000))

        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "no video file was written"):
                self.run_generate(folder, no_file, video_file={"codec": "auto", "preset": None, "crf": 17})
            with self.assertRaisesRegex(ValueError, "needs ffmpeg"):
                self.run_generate(folder, no_file, video_file={"codec": "auto", "preset": None, "crf": 17}, tools={})
            # Without the mode nothing changes: frames come back as a tensor when requested.
            def frames_too(cmd, output, *_args, **_kwargs):
                np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                         audio=np.zeros((52000, 2), dtype=np.float32), audio_rate=np.int64(32000),
                         frames=np.zeros((39, 512, 320, 3), dtype=np.uint8))
            _, _, images = self.run_generate(folder, frames_too, preview=True)
            self.assertEqual(tuple(images.shape), (39, 512, 320, 3))


class SamplerOutputsTest(unittest.TestCase):
    def test_the_fifth_output_only_exists_for_samplers_with_an_output_mode(self):
        import torch
        sampler = load_plugin_module("sampler_node")
        latent = {"samples": torch.zeros((1, 24, 2, 4, 4))}
        audio = {"waveform": torch.zeros((1, 2, 100)), "sample_rate": 32000}
        with patch.object(sampler, "make_av_latent", return_value="av"):
            four = sampler.sampler_outputs(latent, audio, "vae", return_images=True, images="frames")
            self.assertEqual(len(four.args), 4)
            blocked = sampler.sampler_outputs(latent, audio, "vae", return_images=True, images="frames", video=None)
            self.assertEqual(blocked.args[2], "frames")
            self.assertIsInstance(blocked.args[4], sampler.ExecutionBlocker)
            with patch.object(sampler, "load_vae", side_effect=AssertionError("no decode in video_file mode")):
                filed = sampler.sampler_outputs(latent, audio, "vae", return_images=True, video=pathlib.Path("D:/x/tela.mp4"))
            self.assertIsInstance(filed.args[2], sampler.ExecutionBlocker)
            self.assertEqual(filed.args[4], ("file", "D:\\x\\tela.mp4" if sys.platform == "win32" else "D:/x/tela.mp4"))
        ports = sampler.sampler_output_ports(include_images=True, include_video=True)
        self.assertEqual([port["id"] for port in ports], ["video_latent", "audio", "images", "av_latent", "video"])
        self.assertEqual(len(sampler.sampler_output_ports(include_images=True)), 4)

    def test_output_mode_values_are_normalized_and_checked(self):
        v2 = load_plugin_module("sampler_v2")
        self.assertEqual(v2.output_mode_values(None), {"output_mode": "images"})
        self.assertEqual(v2.output_mode_values("images"), {"output_mode": "images"})
        self.assertEqual(v2.output_mode_values({"output_mode": "images"}), {"output_mode": "images", "video_crf": 17})
        self.assertEqual(v2.output_mode_values({"output_mode": "video_file", "video_crf": 23}),
                         {"output_mode": "video_file", "video_crf": 23})
        for bad in ({"output_mode": "video_file", "video_crf": 60}, {"output_mode": "video_file", "video_crf": "17"}, "mp4"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                v2.output_mode_values(bad)


class SamplerV2VideoFileTest(unittest.TestCase):
    def setUp(self):
        import torch
        self.v2 = load_plugin_module("sampler_v2")
        self.sampler = load_plugin_module("sampler_node")
        self.model = self.v2.TelaH3Models.execute("base", "text", "video", "audio").args[0]
        self.latent = {"samples": torch.zeros((1, 24, 7, 12, 20))}
        self.audio = {"waveform": torch.zeros((1, 2, 100)), "sample_rate": 32000}

    def test_the_schema_ends_with_output_mode_and_the_video_port(self):
        schema = self.v2.TelaFL2VASamplerV2.define_schema()
        last = schema.inputs[-1]
        self.assertEqual(last["id"], "output_mode")
        self.assertEqual([option["name"] for option in last["options"]], ["images", "video_file"])
        self.assertEqual([item["id"] for item in last["options"][1]["inputs"]], ["video_crf"])
        self.assertEqual(schema.outputs[-1]["id"], "video")
        self.assertEqual(len(schema.outputs), 5)

    def test_video_file_mode_hands_the_worker_file_to_the_video_output(self):
        with (patch.object(self.sampler, "encode_conditions", return_value=([], None)),
              patch.object(self.sampler, "generate_latent", return_value=(dict(self.latent), self.audio, pathlib.Path("D:/t/tela.mp4"))) as gen,
              patch.object(self.sampler, "make_av_latent", return_value="av")):
            result = self.v2.TelaFL2VASamplerV2.execute(self.model, "prompt", self.latent, start_from="empty latent",
                                                        output_mode={"output_mode": "video_file", "video_crf": 20},
                                                        options={"video_codec": "h264_nvenc", "video_preset": "p5"})
        self.assertEqual(gen.call_args.kwargs["video_file"], {"codec": "h264_nvenc", "preset": "p5", "crf": 20})
        self.assertTrue(gen.call_args.kwargs["preview"])
        self.assertEqual(len(result.args), 5)
        self.assertIsInstance(result.args[2], self.sampler.ExecutionBlocker)
        self.assertEqual(result.args[4][0], "file")

    def test_images_mode_is_unchanged_and_the_video_port_is_blocked(self):
        with (patch.object(self.sampler, "encode_conditions", return_value=([], None)),
              patch.object(self.sampler, "generate_latent", return_value=(dict(self.latent), self.audio, "frames")) as gen,
              patch.object(self.sampler, "make_av_latent", return_value="av")):
            result = self.v2.TelaFL2VASamplerV2.execute(self.model, "prompt", self.latent, start_from="empty latent")
        self.assertIsNone(gen.call_args.kwargs["video_file"])
        self.assertEqual(result.args[2], "frames")
        self.assertIsInstance(result.args[4], self.sampler.ExecutionBlocker)

    def test_mode_conflicts_stop_before_rendering(self):
        with self.assertRaisesRegex(ValueError, "Set Output Mode to video_file"):
            self.v2.TelaFL2VASamplerV2.execute(self.model, "prompt", self.latent, start_from="empty latent",
                                               options={"video_codec": "libx264", "video_preset": "slow"})
        with self.assertRaisesRegex(ValueError, "Start From set to empty latent"):
            self.v2.TelaFL2VASamplerV2.execute(self.model, "prompt", self.latent, start_from="input latent",
                                               output_mode={"output_mode": "video_file", "video_crf": 17})
        with self.assertRaisesRegex(ValueError, "denoise above 0"):
            self.v2.TelaFL2VASamplerV2.execute(self.model, "prompt", self.latent, start_from="empty latent", denoise=0.0,
                                               output_mode={"output_mode": "video_file", "video_crf": 17})


if __name__ == "__main__":
    unittest.main()
