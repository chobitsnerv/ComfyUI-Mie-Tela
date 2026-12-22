"""Tela Window Prompts: one paragraph per context window, joined with Tela's ` || ` separator."""
import json
import logging
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import torch

from _comfy_stubs import load_plugin_module

wp = load_plugin_module("window_prompts")
sampler_node = load_plugin_module("sampler_node")
v2 = load_plugin_module("sampler_v2")
cli_media = load_plugin_module("cli_media")

BEATS = "Beat one.\n\nBeat two,\nstill two.\r\n\r\n   \n\nBeat three.\n"


class SplitAndComposeTest(unittest.TestCase):
    def test_blank_lines_separate_beats_and_inner_lines_are_kept(self):
        self.assertEqual(wp.split_window_prompts(BEATS), ["Beat one.", "Beat two,\nstill two.", "Beat three."])

    def test_bad_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "at least two"):
            wp.split_window_prompts("Only one paragraph.")
        with self.assertRaisesRegex(ValueError, "at least two"):
            wp.split_window_prompts("\n\n  \n")
        with self.assertRaisesRegex(ValueError, "prompt 2 contains"):
            wp.split_window_prompts("First.\n\nSecond || third.")
        with self.assertRaises(ValueError):
            wp.split_window_prompts(None)

    def test_compose_prefixes_or_ignores_the_main_prompt(self):
        beats = ["Beat one.", "Beat two."]
        self.assertEqual(wp.compose_prompt(" Shared. ", beats), "Shared. Beat one.\n || \nShared. Beat two.")
        self.assertEqual(wp.compose_prompt("", beats), "Beat one.\n || \nBeat two.")
        self.assertEqual(wp.compose_prompt("Shared.", beats, "ignore"), "Beat one.\n || \nBeat two.")
        with self.assertRaises(ValueError):
            wp.compose_prompt("Shared.", beats, "append")
        # Tela only splits at `||` with whitespace on both sides.
        self.assertRegex(wp.SEPARATOR, r"\s\|\|\s")


class WindowPlanTest(unittest.TestCase):
    def test_counts_follow_tela_plan_windows(self):
        # 243 frames = 72 latent steps; 124-frame windows (37 steps) with a 39-frame overlap step by 25: 0, 25, 35.
        self.assertEqual(wp.planned_window_count(243, 124, 39), 3)
        # The example workflow: 124 frames (37 steps), 56-frame windows (17 steps), 22-frame overlap → 0, 10, 20.
        self.assertEqual(wp.planned_window_count(124, 56, 22), 3)
        # The auto plan in the worker logs: W=22 (73f) windows=5 for 243 frames.
        self.assertEqual(wp.planned_window_count(243, 73, 0), 5)
        self.assertEqual(wp.planned_window_count(124, 124, 0), 1)
        self.assertEqual(wp.planned_window_count(39, 124, 0), 1)
        self.assertEqual(wp.planned_window_count(5, 124, 0), 1)
        # Window Frames snaps to the 17k + 5 grid: 130 behaves like 124, 20 like 39.
        self.assertEqual(wp.snap_window_steps(130), wp.snap_window_steps(124))
        self.assertEqual(wp.snap_window_steps(20), 12)

    def test_check_requires_explicit_windows_and_reports_mismatches(self):
        beats = ["a", "b", "c"]
        explicit = {"window_frames": 124, "window_overlap": 39}
        self.assertIsNone(wp.check_window_prompts(beats, 243, explicit))
        with self.assertRaisesRegex(ValueError, "Force Single Pass"):
            wp.check_window_prompts(beats, 243, explicit, force_single_pass=True)
        for settings in (None, {}, {"window_frames": 0}):
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, "Window Frames above 0"):
                wp.check_window_prompts(beats, 243, settings)
        with self.assertRaisesRegex(ValueError, "one window"):
            wp.check_window_prompts(beats, 124, explicit)
        self.assertIn("last prompt repeats", wp.check_window_prompts(beats[:2], 243, explicit))
        self.assertIn("trailing prompts are dropped", wp.check_window_prompts(beats + ["d"], 243, explicit))


class SamplerIntegrationTest(unittest.TestCase):
    def options(self, text=BEATS, main_prompt="prefix", window_frames=124, overlap=39):
        windows = v2.TelaWindowSettings.execute(window_frames=window_frames, window_overlap=overlap).args[0]
        return v2.TelaWindowPrompts.execute(text, main_prompt, options=windows).args[0]

    def test_node_appends_the_beats_to_the_chain(self):
        options = self.options()
        self.assertEqual(options["window_prompts"], {"beats": ["Beat one.", "Beat two,\nstill two.", "Beat three."],
                                                     "main_prompt": "prefix"})
        self.assertEqual(options["window_settings"]["window_frames"], 124)
        schema = v2.TelaWindowPrompts.define_schema()
        self.assertEqual([port["id"] for port in schema.inputs], ["prompts", "main_prompt", "options"])
        self.assertTrue(schema.inputs[0]["multiline"])
        self.assertEqual(schema.inputs[1]["options"], ["prefix", "ignore"])
        with self.assertRaises(ValueError):
            v2.TelaWindowPrompts.execute(BEATS, "append")

    def sample(self, options, start="empty latent", frames=243):
        model = v2.TelaH3Models.execute("ckpt", "encoder", "video", "audio").args[0]
        steps = (frames - 5) // 17 * 5 + 2
        latent = {"samples": torch.zeros((1, 24, steps, 12, 20))}
        with (patch.object(sampler_node, "find_executable", return_value=pathlib.Path(__file__)),
              patch.object(sampler_node, "manual_runtime_identity", return_value=("0.5.26", 5)),
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate,
              patch.object(sampler_node, "refine_latent", return_value={}),
              patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "record_engine_notice") as notice):
            v2.TelaFL2VASamplerV2.execute(model, "Shared.", latent, options=options, start_from=start)
        return generate, notice

    def test_sampler_composes_the_prompt_and_tells_the_worker_how_many_beats(self):
        generate, notice = self.sample(self.options())
        args, kwargs = generate.call_args
        self.assertEqual(args[1], "Shared. Beat one.\n || \nShared. Beat two,\nstill two.\n || \nShared. Beat three.")
        self.assertEqual(kwargs["window_beats"], 3)
        self.assertEqual(kwargs["window_settings"]["window_frames"], 124)
        notice.assert_not_called()
        generate, _ = self.sample(self.options(main_prompt="ignore"))
        self.assertEqual(generate.call_args.args[1], "Beat one.\n || \nBeat two,\nstill two.\n || \nBeat three.")

    def test_mismatch_warns_and_bad_plans_are_rejected_before_rendering(self):
        with self.assertLogs(sampler_node.logger, level="WARNING") as records:
            generate, notice = self.sample(self.options("One.\n\nTwo."))
        self.assertEqual(generate.call_args.kwargs["window_beats"], 2)
        self.assertIn("last prompt repeats", notice.call_args.args[1])
        self.assertEqual(notice.call_args.kwargs["source"], "plugin")
        self.assertIn("Tela plans 3 context windows", "\n".join(records.output))
        with self.assertRaisesRegex(ValueError, "Window Frames above 0"):
            self.sample(self.options(window_frames=0, overlap=0))
        with self.assertRaisesRegex(ValueError, "one window"):
            self.sample(self.options(), frames=124)
        with self.assertRaisesRegex(ValueError, "empty latent"):
            self.sample(self.options(), start="input latent")
        single = v2.TelaWindowSettings.execute(force_single_pass=True, window_frames=124).args[0]
        with self.assertRaisesRegex(ValueError, "Force Single Pass"):
            self.sample(v2.TelaWindowPrompts.execute(BEATS, options=single).args[0])

    def test_without_the_node_the_prompt_is_unchanged(self):
        windows = v2.TelaWindowSettings.execute(window_frames=124, window_overlap=39).args[0]
        generate, _ = self.sample(windows)
        self.assertEqual(generate.call_args.args[1], "Shared.")
        self.assertEqual(generate.call_args.kwargs["window_beats"], 0)

    def test_media_nodes_reject_window_prompts(self):
        with self.assertRaisesRegex(ValueError, "H3 video samplers"):
            cli_media.runtime_values({"window_prompts": {"beats": ["a", "b"]}}, h3=True, frames=243)


class WorkerLogTest(unittest.TestCase):
    def test_split_is_confirmed_from_the_log_or_reported(self):
        latent_node = load_plugin_module("latent_node")
        with tempfile.TemporaryDirectory() as folder:
            log = pathlib.Path(folder) / "tela.log"
            with patch.object(latent_node, "record_engine_notice") as notice:
                latent_node.report_window_prompt_split(log, 3, "job")  # no log yet: nothing to say
                notice.assert_not_called()
                log.write_text("context_window mode=explicit W=37 (124f) windows=3 rope=local blend=auto\n"
                               "context_window_prompts windows=3 ms=130.0\n", encoding="utf-8")
                with self.assertLogs(latent_node.logger, level="INFO") as records:
                    latent_node.report_window_prompt_split(log, 3, "job")
                self.assertIn("windows=3", "\n".join(records.output))
                notice.assert_not_called()
                log.write_text("render_settings sampling=auto frames=124\n", encoding="utf-8")
                with self.assertLogs(latent_node.logger, level="WARNING"):
                    latent_node.report_window_prompt_split(log, 3, "job")
                self.assertIn("did not split the 3 window prompts", notice.call_args.args[1])
                self.assertEqual(notice.call_args.kwargs["job"], "job")

    def test_generate_latent_checks_the_log_only_when_beats_were_sent(self):
        latent_node = load_plugin_module("latent_node")
        calls = []

        def fake_process(cmd, output, *_args, **_kwargs):
            np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                     audio=np.zeros((52000, 2), dtype=np.float32), audio_rate=np.int64(32000))
            output.with_suffix(".log").write_text("render_settings frames=39\n", encoding="utf-8")

        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            fake_exe = root / "runtime" / "bin" / "tela.exe"
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_bytes(b"exe")
            library = fake_exe.with_name("h3.dll") if sys.platform == "win32" else fake_exe.parent.parent / "lib" / "libh3.so"
            library.parent.mkdir(exist_ok=True)
            library.write_bytes(b"library")
            tok = root / "runtime" / "assets" / "qwen2-tokenizer"
            tok.mkdir(parents=True)
            (tok / "vocab.json").write_text("{}", encoding="utf-8")
            with (patch.object(latent_node, "find_executable", return_value=fake_exe),
                  patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(root / "temp")),
                  patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)),
                  patch.object(latent_node, "resolve_weight", return_value=fake_exe),
                  patch.object(latent_node, "run_output_process", side_effect=fake_process),
                  patch.object(latent_node, "report_window_prompt_split", side_effect=lambda *a: calls.append(a))):
                for beats in (0, 2):
                    latent_node.generate_latent("ckpt.safetensors", "a\n || \nb", (320, 512, 39), 1, "auto", "euler",
                                                "1,0", (), [], None, None, window_beats=beats)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], 2)
        self.assertEqual(calls[0][0].name, "tela.log")


if __name__ == "__main__":
    unittest.main()
