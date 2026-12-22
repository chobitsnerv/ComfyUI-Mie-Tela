"""Tela Dub Video: command assembly, clip gates, incompatible settings and the AUDIO output."""

import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import torch

from _comfy_stubs import load_plugin_module

dub = load_plugin_module("dub_node")
media = load_plugin_module("cli_media")
backend = load_plugin_module("backend")
viggle = load_plugin_module("viggle_node")
v2 = load_plugin_module("media_v2")


def clip(duration=5.0, dims=(1920, 1080)):
    return SimpleNamespace(get_duration=lambda: duration, get_dimensions=lambda: dims)


class DubVideoTest(unittest.TestCase):
    def setUp(self):
        self.task = Path(tempfile.mkdtemp())
        self.model = dict(checkpoint="ref2va.safetensors", text_encoder="qwen.safetensors",
                          video_vae="video_vae.safetensors", audio_vae="audio_vae.safetensors")
        self.audio = {"waveform": torch.zeros((1, 2, 4)), "sample_rate": 48000}

    def render(self, video=None, options=None, source="source.mp4", prompt="rain", seed=42, **inputs):
        with (patch.object(dub, "allocate_comfy_task_directory", return_value=self.task),
              patch.object(dub, "video_source", return_value=self.task / source),
              patch.object(dub, "run_cli", side_effect=lambda task, args, name, **kw: task / name) as run,
              patch.object(dub, "video_file", side_effect=lambda path: ("VIDEO", path)),
              patch.object(dub, "audio_track", return_value=self.audio)):
            result = dub.TelaDubVideo.execute(self.model, video or clip(), prompt, seed, options=options, **inputs)
        return run, result

    def test_schema_follows_refvsr_video_and_the_viggle_size_controls(self):
        schema = dub.TelaDubVideo.define_schema()
        fields = {p["id"]: p for p in schema.inputs}
        self.assertEqual(list(fields), ["model", "options", "video", "prompt", "seed", "steps", "frames",
                                        "reference_audio", "size_mode", "megapixels", "width", "height"])
        self.assertEqual([o["id"] for o in schema.outputs], ["video", "audio"])
        self.assertTrue(fields["options"]["optional"] and fields["reference_audio"]["optional"])
        self.assertEqual((fields["steps"]["default"], fields["frames"]["default"]), (0, 0))
        remake = {p["id"]: p for p in v2.TelaViggleRemakeV2.define_schema().inputs}
        for key in ("size_mode", "megapixels", "width", "height"):
            self.assertEqual({k: v for k, v in fields[key].items() if k != "tooltip"},
                             {k: v for k, v in remake[key].items() if k != "tooltip"}, key)

    def test_command_locks_the_clip_and_generates_audio(self):
        run, result = self.render()
        task, args, name = run.call_args.args
        self.assertEqual((task, name), (self.task, "dub.mp4"))
        self.assertEqual(run.call_args.kwargs, dict(vram_budget="auto", keep_comfy_models=False, retry_on_oom=True))
        pairs = dict(zip(args[::2], args[1::2]))
        self.assertEqual(pairs["--dub"], str(self.task / "source.mp4"))
        self.assertEqual(pairs["--audio"], "generate")
        self.assertEqual(pairs["--seed"], "42")
        self.assertEqual(pairs["--size"], "0.5mp")
        self.assertEqual(pairs["--vram-budget"], "auto")
        self.assertEqual(pairs["--checkpoint"], str(Path("ref2va.safetensors").resolve()))
        self.assertEqual(pairs["--video-vae"], pairs["--video-vae-decode"])
        self.assertTrue(pairs["--prompt"].startswith("@inputs-") and pairs["--prompt"].endswith("prompt.txt"))
        for flag in ("--frames", "--steps", "--lora", "--ref", "--canvas", "--video-codec"):
            self.assertNotIn(flag, args)
        self.assertEqual(result.args, (("VIDEO", self.task / "dub.mp4"), self.audio))

    def test_frames_steps_size_lora_and_reference_audio_reach_tela(self):
        self.model["lora_stack"] = (backend.LoRA(Path("pika.safetensors"), 1.0, "fold"),)
        sound = {"waveform": torch.zeros((1, 1, 160)), "sample_rate": 16000}
        run, _ = self.render(steps=8, frames=22, size_mode="Custom", width=960, height=544, reference_audio=sound)
        args = run.call_args.args[1]
        pairs = dict(zip(args[::2], args[1::2]))
        self.assertEqual((pairs["--steps"], pairs["--frames"], pairs["--size"]), ("8", "22", "960x544"))
        self.assertEqual(pairs["--lora"], "pika.safetensors:1:fold")
        self.assertTrue(pairs["--ref"].endswith("audio.wav"))
        for mode, expected in (("Match Source", "1920x1088"), ("Tela Default", None),
                               ({"size_mode": "Megapixels", "megapixels": 1, "width": 1, "height": 1}, "1mp")):
            with self.subTest(mode=mode):
                run, _ = self.render(size_mode=mode)
                args = run.call_args.args[1]
                if expected is None:
                    self.assertNotIn("--size", args)
                else:
                    self.assertEqual(args[args.index("--size") + 1], expected)

    def test_frame_rules_follow_tela(self):
        self.assertEqual([dub.round_up_frames(n) for n in (0, 1, 5, 6, 22, 23, 124, 125)],
                         [5, 5, 5, 22, 22, 39, 124, 141])
        self.assertEqual([dub.dub_span(n) for n in (5, 21, 22, 124, 150)], [5, 5, 22, 124, 141])
        self.assertEqual(dub.source_frames(clip(5.0)), 120)
        self.assertEqual(dub.source_frames(SimpleNamespace(get_frame_count=lambda: 150,
                                                           get_frame_rate=lambda: Fraction(30))), 120)
        self.assertIsNone(dub.source_frames(SimpleNamespace()))
        self.assertEqual(dub.check_frames(0, 5), 0)
        self.assertEqual(dub.check_frames(124, 124), 124)
        self.assertEqual(dub.check_frames(5, None), 5)
        with self.assertRaisesRegex(ValueError, "at least 5 frames"):
            dub.check_frames(0, 4)
        with self.assertRaisesRegex(ValueError, "rounds up to 141, but the clip has 124 frames"):
            dub.check_frames(130, 124)
        with self.assertRaisesRegex(ValueError, "at least 5 frames"):
            self.render(video=clip(0.1))
        with self.assertRaisesRegex(ValueError, "Set Frames to 0 to dub the first 107 frames"):
            self.render(frames=125)
        # Without frame metadata the plugin leaves the count to Tela.
        run, _ = self.render(video=SimpleNamespace(get_dimensions=lambda: (640, 352)), frames=39)
        self.assertEqual(run.call_args.args[1][run.call_args.args[1].index("--frames") + 1], "39")

    def test_incompatible_settings_are_rejected_and_runtime_settings_forwarded(self):
        cases = [
            ({"native_upscale": {"mode": "refvsr"}}, "copied unchanged"),
            ({"live_preview": True}, "Live previews"),
            ({"spectral": "on"}, "Spectral"),
            ({"video_codec": "libx264", "video_preset": "medium"}, "Video Encoding Options"),
            ({"segment_cache": {"group": "a"}}, "Segment Cache"),
            ({"window_prompts": {"beats": ["a", "b"]}}, "Window Prompts"),
            ({"force_single_pass": True}, "Set Frames on Tela Dub Video"),
        ]
        for options, message in cases:
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, message):
                self.render(options=options, video=SimpleNamespace(get_dimensions=lambda: (640, 352)))
        run, _ = self.render(options={"spectral": "off", "video_codec": "auto", "video_preset": None,
                                      "force_single_pass": True}, frames=22)
        args = run.call_args.args[1]
        self.assertNotIn("--video-codec", args)
        self.assertEqual(args[args.index("--window-frames") + 1], "22")
        run, _ = self.render(options={"force_single_pass": True})  # 5 s clip: Tela dubs 107 frames
        args = run.call_args.args[1]
        self.assertEqual(args[args.index("--window-frames") + 1], "107")
        run, _ = self.render(options={"window_settings": {"window_frames": 56, "window_overlap": 22}})
        args = run.call_args.args[1]
        self.assertEqual((args[args.index("--window-frames") + 1], args[args.index("--window-overlap") + 1]), ("56", "22"))
        run, _ = self.render(options={"vram_budget": "8gb", "keep_comfy_models": True, "retry_on_oom": False})
        self.assertEqual(run.call_args.kwargs, dict(vram_budget="8gb", keep_comfy_models=True, retry_on_oom=False))
        args = run.call_args.args[1]
        self.assertEqual(args[args.index("--vram-budget") + 1], "8gb")

    def test_output_container_follows_the_source(self):
        for suffix, expected in ((".mp4", "dub.mp4"), (".M4V", "dub.mp4"), (".mov", "dub.mov"), (".mkv", "dub.mkv"),
                                 (".webm", "dub.webm"), (".avi", "dub.mkv"), ("", "dub.mkv")):
            self.assertEqual(dub.output_name(Path("clip" + suffix)), expected, suffix)
        run, result = self.render(source="source.mkv")
        self.assertEqual(run.call_args.args[2], "dub.mkv")
        self.assertEqual(result.args[0], ("VIDEO", self.task / "dub.mkv"))

    def test_audio_track_decodes_the_soundtrack(self):
        frames = torch.zeros((2, 16, 16, 3))
        for channels in (2, 1):
            wave = (torch.sin(torch.linspace(0, 200, 3200)) * 0.5).repeat(channels, 1).unsqueeze(0)
            path = self.task / f"clip{channels}.mkv"
            media._components_to_file(SimpleNamespace(images=frames, frame_rate=Fraction(24),
                                                      audio={"waveform": wave, "sample_rate": 16000}), path)
            audio = media.audio_track(path)
            self.assertEqual(audio["sample_rate"], 16000)
            self.assertEqual(tuple(audio["waveform"].shape), (1, channels, 3200))
            self.assertEqual(audio["waveform"].dtype, torch.float32)
            self.assertTrue(torch.allclose(audio["waveform"], wave, atol=1e-6))
        silent = self.task / "silent.mkv"
        media._components_to_file(SimpleNamespace(images=frames, frame_rate=Fraction(24), audio=None), silent)
        with self.assertRaisesRegex(RuntimeError, "no audio track"):
            media.audio_track(silent)

    def test_size_messages_name_the_node(self):
        with self.assertRaisesRegex(ValueError, "Viggle Megapixels"):
            viggle.viggle_size(clip(), dict(size_mode="Megapixels", megapixels=20, width=0, height=0))
        with self.assertRaisesRegex(ValueError, "Dub Width and Height"):
            viggle.viggle_size(clip(), dict(size_mode="Custom", megapixels=0.5, width=100, height=544), label="Dub")


if __name__ == "__main__":
    unittest.main()
