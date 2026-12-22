from base64 import b64encode
from io import BytesIO
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from _comfy_stubs import load_plugin_module

backend = load_plugin_module("backend")


class ReferenceFrameRateTest(unittest.TestCase):
    def test_30_fps_guide_becomes_24_fps_without_speed_change(self):
        indices = backend.reference_frame_indices(30, 30.0)
        self.assertEqual(len(indices), 24)
        self.assertEqual(indices[:6], [0, 1, 2, 3, 5, 6])
        self.assertEqual(indices[-1], 28)

    def test_low_fps_guide_repeats_frames(self):
        self.assertEqual(backend.reference_frame_indices(2, 12.0), [0, 0, 1, 1])

    def test_guide_requires_at_least_five_resampled_frames(self):
        with self.assertRaisesRegex(ValueError, "5"):
            backend.validate_guide_frames(1)
        backend.validate_guide_frames(5)


class TempDirectoryTest(unittest.TestCase):
    def test_temporary_inputs_retries_windows_sharing_violation_after_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            task = pathlib.Path(directory) / "inputs"
            task.mkdir()
            locked = PermissionError("child still releasing its working directory")
            locked.winerror = 32
            rmtree = backend.shutil.rmtree
            with (patch.object(backend, "allocate_comfy_task_directory", return_value=task),
                  patch.object(backend.shutil, "rmtree", side_effect=[locked, None]) as cleanup):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    with backend.temporary_inputs("mie-tela-input-"):
                        raise RuntimeError("interrupted")
                self.assertEqual(cleanup.call_count, 2)
            rmtree(task)

    def test_missing_comfy_temp_directory_is_created(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory) / "ComfyUI" / "temp"
            work = backend.allocate_task_directory("mie-tela-input-", root, pathlib.Path(directory) / "output")
            self.assertEqual(work.parent, root)

    def test_existing_unwritable_temp_falls_back_to_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            temp, output = root / "temp", root / "output"
            temp.mkdir()
            mkdir = pathlib.Path.mkdir

            def allocate(path, *args, **kwargs):
                if path.parent == temp:
                    raise PermissionError("read only")
                return mkdir(path, *args, **kwargs)

            with patch.object(pathlib.Path, "mkdir", allocate):
                work = backend.allocate_task_directory("mie-tela-input-", temp, output)
            self.assertEqual(work.parent, output / "_mie_tela_temp")

    def test_both_unwritable_roots_are_in_the_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            mkdir = pathlib.Path.mkdir

            def allocate(path, *args, **kwargs):
                if path.parent.name in ("temp", "_mie_tela_temp"):
                    raise PermissionError("temp denied" if path.parent.name == "temp" else "output denied")
                return mkdir(path, *args, **kwargs)

            with patch.object(pathlib.Path, "mkdir", allocate):
                with self.assertRaisesRegex(OSError, r"temp: temp denied.*_mie_tela_temp: output denied"):
                    backend.allocate_task_directory("mie-tela-input-", root / "temp", root / "output")


class TelaSummaryTest(unittest.TestCase):
    def test_memory_summary_distinguishes_mapping_from_fusion_and_preload_warnings(self):
        def summary(text):
            with tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / "tela.log"
                path.write_text(text, encoding="utf-8")
                with self.assertLogs(backend.logger, level="INFO") as records:
                    backend._emit_tela_summary(path)
            return "\n".join(records.output)

        mapped = summary("dit_load checkpoint_tail_bytes=6169526272\n[tela:perf] text_evictions=2")
        self.assertIn("file-backed weights 5.75 GiB", mapped)
        self.assertIn("text encoder evictions 2", mapped)
        self.assertNotIn("WARNING", mapped)
        warm = summary("tela_worker engine=reused\n[tela:perf] quant_norm=OFF(branch_lora) text_evictions=0")
        self.assertNotIn("file-backed weights", warm)
        self.assertNotIn("try Auto or Fold", warm)
        fallback = summary("codecs preload_codecs degraded to disk (reason=host_ram_insufficient)")
        self.assertIn("host_ram_insufficient", fallback)
        self.assertNotIn("RAM Budget", fallback)
        pageable = summary("[tela:perf:warn] heap_host_pageable(x1: cudaHostRegister_fallback)")
        self.assertIn("heap_host_pageable", pageable)
        self.assertNotIn("pageable host memory", pageable)

    def test_attention_banner_and_strict_error(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text("  . : = +###   attention  Spark fidelity | top-k 20 %\n"
                           "tela: [tela:perf:strict] graph fallback\n"
                           "  . : = +###   weights  internal\n", encoding="utf-8")
            with self.assertLogs(backend.logger, level="INFO") as records:
                backend._emit_tela_summary(log)
            self.assertEqual([r.levelname for r in records.records], ["INFO", "ERROR"])
            self.assertIn("attention  Spark fidelity", records.output[0])
            self.assertIn("[tela:perf:strict] graph fallback", records.output[1])

    def test_window_plan_prompt_and_warning_survive_long_worker_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text(
                "render_settings sampling=auto frames=243 budget=6gb\n"
                "context_window mode=auto W=22 (73f) windows=5 rope=local blend=pin\n"
                "tela: context windowing enabled (single-pass estimate exceeds budget)\n"
                "context_window_prompts windows=5 ms=130.0\n"
                + "unrelated diagnostic line\n" * 1000
                + "window_step window=5/5 step=6/6\nrender · render · 10.1 s\n",
                encoding="utf-8",
            )
            with self.assertLogs(backend.logger, level="DEBUG") as records:
                backend._emit_tela_summary(log)
            content = "\n".join(records.output)
            for line in ("render_settings", "context_window mode", "context_window_prompts", "window_step", "render ·"):
                self.assertIn(line, content)
            self.assertIn("WARNING", next(line for line in records.output if "context windowing enabled" in line))
            self.assertNotIn("unrelated diagnostic", content)


class RuntimeProbeTest(unittest.TestCase):
    def test_runtime_library_lookup_prefers_legacy_engine_when_both_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / "lib").mkdir()
            (root / "bin").mkdir()
            for platform, old, new in (("win32", "bin/h3.dll", "bin/tela.dll"),
                                       ("linux", "lib/libh3.so", "lib/libtela.so")):
                with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                    exe = root / "bin" / "tela"
                    (root / new).touch()
                    self.assertEqual(backend.find_h3_library(exe), root / new)
                    (root / old).touch()
                    self.assertEqual(backend.find_h3_library(exe), root / old)

    def test_manual_runtime_rejects_an_unapproved_version_with_the_same_abi(self):
        bundled = {"version": "v0.5.1", "abi": 4}
        with tempfile.TemporaryDirectory() as folder:
            executable = pathlib.Path(folder) / "tela.exe"
            executable.touch()
            with (patch.dict(os.environ, {"TELA_EXECUTABLE": str(executable)}),
                  patch.object(backend, "load_runtime_release", return_value=bundled),
                  patch.object(backend.subprocess, "run", return_value=Mock(
                      returncode=0, stdout="sfumato tela 0.5.99 (abi v4)\n",
                  ))):
                with self.assertRaisesRegex(RuntimeError, "0.5.99.*not approved"):
                    backend.find_executable()

    @unittest.skipUnless(os.name == "nt", "requires the Windows diagnostic fallback")
    def test_windows_doctor_falls_back_when_json_cannot_encode_paths(self):
        with (patch.object(backend, "find_h3_library", return_value=pathlib.Path("h3.dll")),
              patch.object(backend.subprocess, "run", side_effect=[
                  Mock(returncode=1, stdout="", stderr="tela: invalid UTF-8 byte at index 41"),
                  Mock(returncode=1, stdout=(
                      "  .:=#  sfumato - tela doctor  v0.5.1 (abi v4)\n"
                      "  .:=#  gpu         RTX 5080 (sm_120) | 14.6 GB / 15.9 GB free | supported\n"
                  )),
                  Mock(returncode=0, stdout="4"),
              ]) as calls):
            result = backend.probe_tela_runtime(pathlib.Path("tela.exe"))
        self.assertEqual((result["abi_version"], result["version"], result["name"]), (4, "0.5.1", "RTX 5080"))
        self.assertEqual(calls.call_args_list[1].kwargs["env"]["NO_COLOR"], "1")
        self.assertEqual(calls.call_count, 3)

    def test_missing_json_version_runs_a_version_command_without_a_second_doctor(self):
        executable = pathlib.Path("tela.exe")
        with (patch.object(backend, "find_h3_library", return_value=pathlib.Path("h3.dll")),
              patch.object(backend.subprocess, "run", side_effect=[
                  Mock(returncode=0, stdout='{"abi_version":4,"gpu":{"ok":true}}'),
                  Mock(returncode=0, stdout="4"),
                  Mock(returncode=0, stdout="sfumato tela 0.5.1 (abi v4)\n"),
              ]) as calls):
            result = backend.probe_tela_runtime(executable)
        self.assertEqual(result["version"], "0.5.1")
        self.assertEqual(calls.call_args_list[0].args[0], [str(executable), "doctor", "--json"])
        self.assertEqual(calls.call_args_list[2].args[0], [str(executable), "--version"])

    def test_reports_cli_library_abi_mismatch(self):
        with (patch.object(backend, "find_h3_library", return_value=pathlib.Path("h3.dll")),
              patch.object(backend.subprocess, "run", side_effect=[
                  Mock(returncode=0, stdout='{"abi_version":4,"gpu":{"ok":true}}'),
                  Mock(returncode=0, stdout="2"),
              ])):
            with self.assertRaisesRegex(RuntimeError, "CLI.*4.*library.*2"):
                backend.probe_tela_runtime(pathlib.Path("tela.exe"))

    def test_linux_probe_prioritizes_tela_libraries_for_child_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            library = root / "lib" / "libh3.so"
            library.parent.mkdir()
            library.touch()
            executable = root / "bin" / "tela"
            inherited = "/opt/conda/lib"
            with (
                patch.object(sys, "platform", "linux"),
                patch.dict(os.environ, {"LD_LIBRARY_PATH": inherited}),
                patch.object(backend.subprocess, "run", side_effect=[
                    Mock(stdout='{"version":"0.4.8","abi_version":2,"gpu":{"ok":true}}'),
                    Mock(returncode=0, stdout="2"),
                ]) as run,
            ):
                backend.probe_tela_runtime(executable)
                loader_path = run.call_args.kwargs["env"]["LD_LIBRARY_PATH"]
                self.assertEqual(loader_path, f"{library.parent}:{inherited}")
                self.assertEqual(os.environ["LD_LIBRARY_PATH"], inherited)

    @patch.object(backend.subprocess, "run")
    def test_accepts_cuda_and_abi_when_cli_model_scan_fails(self, run):
        run.side_effect = [
            Mock(returncode=1, stdout='{"ok":false,"version":"0.4.8","abi_version":2,"gpu":{"ok":true,"name":"Test GPU"}}'),
            Mock(returncode=0, stdout="2"),
        ]
        with patch.object(backend, "find_h3_library", return_value=pathlib.Path("h3.dll")):
            self.assertEqual(backend.probe_tela_runtime(pathlib.Path("tela.exe"))["name"], "Test GPU")

    @patch.object(backend.subprocess, "run")
    def test_rejects_unavailable_cuda(self, run):
        run.return_value = Mock(returncode=1, stdout='{"ok":false,"abi_version":2,"gpu":{"ok":false}}')
        with self.assertRaisesRegex(RuntimeError, "CUDA"):
            backend.probe_tela_runtime(pathlib.Path("tela.exe"))

    @patch.object(backend.subprocess, "run")
    def test_rejects_wrong_h3_abi(self, run):
        run.return_value = Mock(returncode=0, stdout='{"ok":true,"abi_version":1,"gpu":{"ok":true}}')
        with self.assertRaisesRegex(RuntimeError, "ABI"):
            backend.probe_tela_runtime(pathlib.Path("tela.exe"))


class SamplerAudioTest(unittest.TestCase):
    def test_keep_audio_selects_forced_and_takes_priority(self):
        keep_audio, reference_audio = object(), object()
        self.assertEqual(backend.sampler_generation_audio(keep_audio, reference_audio), ("forced", keep_audio))

    def test_reference_audio_alone_remains_a_generation_reference(self):
        reference_audio = object()
        self.assertEqual(backend.sampler_generation_audio(None, reference_audio), ("generate", reference_audio))
        self.assertEqual(backend.sampler_generation_audio(None, None), ("generate", None))


class RenderCommandTest(unittest.TestCase):
    def command(self, **changes):
        parameters = dict(
            executable=pathlib.Path("C:/Runtime With Spaces/tela.exe"),
            weights=backend.Weights(
                checkpoint=pathlib.Path("E:/H3/fl2va.safetensors"),
                text_encoder=pathlib.Path("E:/H3/encoder.safetensors"),
                video_vae=pathlib.Path("F:/H3/video.safetensors"),
                audio_vae=pathlib.Path("F:/H3/audio.safetensors"),
                lora=pathlib.Path("F:/H3/turbo.safetensors"),
            ),
            prompt_file=pathlib.Path("F:/Some Job/prompt.txt"),
            output=pathlib.Path("F:/Some Job/take.mp4"),
            mode="FL2VA", width=512, height=320, frames=73, steps=8, seed=42,
            sampler="euler", shift="6/3", lora_strength=1.0, audio="generate",
            vram_budget="12gb", reference_image=pathlib.Path("F:/Some Job/first.png"),
            last_frame=pathlib.Path("F:/Some Job/last.png"),
        )
        parameters.update(changes)
        return backend.render_command(**parameters)

    def test_fl2va_preserves_absolute_paths_without_a_shell(self):
        command = self.command()
        self.assertEqual(command[:2], [str(pathlib.Path("C:/Runtime With Spaces/tela.exe")), "render"])
        for flag, path in [("--checkpoint", "E:/H3/fl2va.safetensors"),
                           ("--text-encoder", "E:/H3/encoder.safetensors"),
                           ("--video-vae", "F:/H3/video.safetensors"),
                           ("--video-vae-decode", "F:/H3/video.safetensors"),
                           ("--audio-vae", "F:/H3/audio.safetensors"),
                           ("--first-frame", "F:/Some Job/first.png"),
                           ("--last-frame", "F:/Some Job/last.png")]:
            self.assertEqual(command[command.index(flag) + 1], str(pathlib.Path(path)))
        self.assertNotIn("--ref", command)
        self.assertIn("@" + str(pathlib.Path("F:/Some Job/prompt.txt")), command)
        self.assertIn(str(pathlib.Path("F:/H3/turbo.safetensors")) + ":1:branch", command)

    def test_ref2va_passes_reference_image_and_rejects_last_frame(self):
        command = self.command(mode="Ref2VA", last_frame=None)
        self.assertEqual(command[command.index("--ref") + 1], str(pathlib.Path("F:/Some Job/first.png")))
        self.assertNotIn("--first-frame", command)
        with self.assertRaisesRegex(ValueError, "last frame"):
            self.command(mode="Ref2VA")

    def test_ref2va_passes_ordered_images_one_video_and_one_audio(self):
        picture = pathlib.Path("F:/Some Job/second.png")
        video = pathlib.Path("F:/Some Job/guide.mp4")
        audio = pathlib.Path("F:/Some Job/voice.wav")
        command = self.command(mode="Ref2VA", last_frame=None, reference_images=(picture,),
                               reference_video=video, reference_audio=audio)
        refs = [command[index + 1] for index, flag in enumerate(command) if flag == "--ref"]
        self.assertEqual(refs, [str(pathlib.Path("F:/Some Job/first.png")), str(picture), str(audio)])
        self.assertEqual(command[command.index("--guide") + 1], str(video))
        self.assertEqual(command[command.index("--audio") + 1], "generate")

    def test_lora_stack_keeps_order_and_per_item_mode(self):
        second = pathlib.Path("F:/Some Job/style.safetensors")
        third = pathlib.Path("F:/Some Job/identity.safetensors")
        command = self.command(extra_loras=(backend.LoRA(second, 0.5, "fold"), backend.LoRA(third, 0.7)))
        loras = [command[index + 1] for index, flag in enumerate(command) if flag == "--lora"]
        self.assertEqual(loras, ["none", str(pathlib.Path("F:/H3/turbo.safetensors")) + ":1:branch",
                                 str(second) + ":0.5:fold", str(third) + ":0.7:branch"])

    def test_fl2va_rejects_ref2va_fields(self):
        with self.assertRaisesRegex(ValueError, "Ref2VA"):
            self.command(reference_video=pathlib.Path("F:/Some Job/guide.mp4"))

    def test_ref2va_allows_nine_images_but_rejects_the_tenth(self):
        pictures = tuple(pathlib.Path(f"F:/ref-{index}.png") for index in range(9))
        command = self.command(mode="Ref2VA", last_frame=None, reference_image=None, reference_images=pictures)
        self.assertEqual(command.count("--ref"), 9)
        with self.assertRaisesRegex(ValueError, "nine"):
            self.command(mode="Ref2VA", last_frame=None, reference_images=pictures)

    def test_ref2va_rejects_audio_without_a_visual_reference(self):
        with self.assertRaisesRegex(ValueError, "picture or guide video"):
            self.command(mode="Ref2VA", last_frame=None, reference_image=None,
                         reference_audio=pathlib.Path("F:/voice.wav"))

    def test_invalid_frame_count_or_dimensions_fail_before_launch(self):
        with self.assertRaisesRegex(ValueError, "17"):
            self.command(frames=72)
        with self.assertRaisesRegex(ValueError, "32"):
            self.command(width=513)


class OutputProcessTest(unittest.TestCase):
    def test_preview_uses_latest_sequence_without_rewinding_progress(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "preview.json"
            jpeg = BytesIO()
            Image.new("RGB", (64, 32), (50, 100, 150)).save(jpeg, format="JPEG")
            payload = {"sequence": 2, "value": 1, "max": 4, "jpeg": b64encode(jpeg.getvalue()).decode("ascii")}
            path.write_text(json.dumps(payload), encoding="ascii")
            on_progress = Mock()
            seq = backend._read_live_preview(path, 0, (3, 4), on_progress)
            self.assertEqual(seq, 2)
            self.assertEqual(on_progress.call_args.args, (3, 4))
            self.assertEqual(on_progress.call_args.kwargs["image"].size, (64, 32))
            self.assertEqual(backend._read_live_preview(path, seq, (4, 4), on_progress), seq)
            on_progress.assert_called_once()
            path.write_text("partial", encoding="ascii")
            self.assertEqual(backend._read_live_preview(path, seq, (4, 4), on_progress), seq)

    def test_progress_file_reports_updates_during_process_execution(self):
        seen = []
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            output = root / "result.bin"
            progress = root / "progress.json"
            script = (
                "import json, pathlib, sys, time; "
                "pathlib.Path(sys.argv[1]).write_text(json.dumps({'value': 2, 'max': 6})); "
                "time.sleep(0.35); "
                "pathlib.Path(sys.argv[2]).write_bytes(b'ok')"
            )
            backend.run_output_process(
                [sys.executable, "-c", script, str(progress), str(output)],
                output,
                lambda: None,
                "a test output",
                progress_file=progress,
                on_progress=lambda value, total: seen.append((value, total)),
            )
            self.assertIn((2, 6), seen)
            self.assertTrue(output.with_suffix(".log").is_file())

    def test_successful_process_retains_log_and_forwards_tela_summary_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            output = root / "result.bin"
            script = (
                "import pathlib, sys; "
                "print('dit_stream resident=22/50 streamed=28'); "
                "print('stages prompt_ms=10.0 sample_ms=50.0'); "
                "print('[tela:perf:warn] text_evictions=1'); "
                "print('unrelated verbose line'); "
                "pathlib.Path(sys.argv[1]).write_bytes(b'ok')"
            )
            with self.assertLogs(backend.logger, level="INFO") as captured:
                backend.run_output_process(
                    [sys.executable, "-c", script, str(output)],
                    output,
                    lambda: None,
                    "a test output",
                )
            self.assertTrue(output.with_suffix(".log").is_file())
            joined = "\n".join(captured.output)
            self.assertIn("dit_stream resident=22/50", joined)
            self.assertIn(f"WARNING:{backend.logger.name}:[Mie-Tela] [tela:perf:warn] text_evictions=1", joined)
            self.assertNotIn("unrelated verbose line", joined)


class VramHandoffTest(unittest.TestCase):
    def test_explicit_budgets_convert_to_bytes_and_everything_else_means_auto(self):
        # The spellings the plugin's budget controls produce, a subset of Tela's budget_bytes() syntax: decimal
        # amount, gib/gb/mib/mb in any case, no bare g/m, no whitespace. Tela also takes .5gb or 1e3mb; those
        # never reach this function, so they read as auto here.
        gib, mib = 2**30, 2**20
        for text, expected in (("8gb", 8 * gib), ("7230mb", 7230 * mib), ("12GB", 12 * gib), ("6gib", 6 * gib),
                               ("512MiB", 512 * mib), ("7.5gb", int(7.5 * gib)), ("0.5GiB", 512 * mib),
                               (" 12GB ", None), ("24g", None), ("8m", None), ("1e3mb", None), (".5gb", None),
                               ("auto", None), ("", None), (None, None), ("0gb", None), ("0.0gb", None),
                               ("8gb --device 1", None), (8, None)):
            with self.subTest(text=text):
                self.assertEqual(backend.vram_budget_bytes(text), expected)

    def test_switch_without_a_parsable_budget_warns_once_and_unloads_everything(self):
        with patch.object(backend, "_keep_models_warned", False):
            manager = Mock()
            with self.assertLogs(backend.logger.name, level="WARNING") as logs:
                backend.prepare_vram_for_subprocess(manager, vram_budget="auto", keep_comfy_models=True)
            self.assertIn("Keep ComfyUI Models needs an explicit VRAM Budget (got 'auto'); unloading all ComfyUI models.",
                          logs.output[-1])
            manager.unload_all_models.assert_called_once_with()
            manager = Mock()
            manager.loaded_models.return_value = [object()]
            with self.assertNoLogs(backend.logger.name, level="WARNING"):
                backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget="24g", keep_comfy_models=True)
            manager.free_memory.assert_called_once_with(1e30, "cuda:1")
        # The switch alone never warns.
        with patch.object(backend, "_keep_models_warned", False), self.assertNoLogs(backend.logger.name, level="WARNING"):
            backend.prepare_vram_for_subprocess(Mock(), vram_budget="auto")
            backend.prepare_vram_for_subprocess(Mock(), vram_budget="8gb", keep_comfy_models=True)

    def test_warm_resident_worker_only_needs_the_headroom(self):
        manager = Mock()
        manager.loaded_models.return_value = [object()]
        with self.assertLogs(backend.logger.name, level="INFO") as logs:
            backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget="8gb", keep_comfy_models=True,
                                                resident_warm=True)
        manager.free_memory.assert_called_once_with(backend.VRAM_BUDGET_HEADROOM, "cuda:1")
        self.assertIn("already holds its 8gb budget", logs.output[-1])
        manager.soft_empty_cache.assert_called_once_with()
        # A cold worker, the switch off and an auto budget keep their previous requests.
        manager = Mock()
        manager.loaded_models.return_value = [object()]
        backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget="8gb", keep_comfy_models=True)
        manager.free_memory.assert_called_once_with(8 * 2**30 + backend.VRAM_BUDGET_HEADROOM, "cuda:1")
        for budget, switch in (("8gb", False), ("auto", True)):
            manager = Mock()
            manager.loaded_models.return_value = [object()]
            backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget=budget, keep_comfy_models=switch,
                                                resident_warm=True)
            manager.free_memory.assert_called_once_with(1e30, "cuda:1")

    def test_default_handoff_is_unchanged_and_the_switch_needs_an_explicit_budget(self):
        for budget in ("8gb", "auto", None):
            manager = Mock()
            backend.prepare_vram_for_subprocess(manager, vram_budget=budget)
            manager.unload_all_models.assert_called_once_with()
            manager.free_memory.assert_not_called()
        # The switch alone changes nothing: an auto budget still unloads everything.
        manager = Mock()
        backend.prepare_vram_for_subprocess(manager, vram_budget="auto", keep_comfy_models=True)
        manager.unload_all_models.assert_called_once_with()
        manager.free_memory.assert_not_called()
        manager = Mock()
        manager.loaded_models.return_value = [object()]
        backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget="auto", keep_comfy_models=True)
        manager.free_memory.assert_called_once_with(1e30, "cuda:1")

    def test_budgeted_handoff_frees_the_budget_plus_headroom_on_the_job_device(self):
        manager = Mock()
        manager.get_torch_device.return_value = "cuda:0"
        with self.assertLogs(backend.logger.name, level="INFO") as logs:
            backend.prepare_vram_for_subprocess(manager, vram_budget="8gb", keep_comfy_models=True)
        manager.free_memory.assert_called_once_with(8 * 2**30 + backend.VRAM_BUDGET_HEADROOM, "cuda:0")
        manager.unload_all_models.assert_not_called()
        manager.soft_empty_cache.assert_called_once_with()
        self.assertIn("8gb budget", logs.output[-1])
        # A resident worker's device wins over the default device.
        manager = Mock()
        manager.loaded_models.return_value = [object()]
        backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget="7230mb", keep_comfy_models=True)
        manager.free_memory.assert_called_once_with(7230 * 2**20 + backend.VRAM_BUDGET_HEADROOM, "cuda:1")
        manager.get_torch_device.assert_not_called()
        # Nothing loaded on the worker's device still means nothing to free.
        manager = Mock()
        manager.loaded_models.return_value = []
        backend.prepare_vram_for_subprocess(manager, device="cuda:1", vram_budget="8gb", keep_comfy_models=True)
        manager.free_memory.assert_not_called()
        manager.soft_empty_cache.assert_called_once_with()


class DoctorReportTest(unittest.TestCase):
    def probe(self, report):
        with (patch.object(backend, "find_h3_library", return_value=pathlib.Path("h3.dll")),
              patch.object(backend.subprocess, "run", side_effect=[Mock(returncode=0, stdout=report),
                                                                  Mock(returncode=0, stdout="4")])):
            return backend.probe_tela_runtime(pathlib.Path("tela.exe"))

    def test_kernel_image_failure_is_reported_before_the_first_render(self):
        gpu = ('{"ok":true,"name":"RTX 5080","support":"supported","kernel_image_ok":false,'
               '"kernel_image_error":"cudaErrorInsufficientDriver"}')
        with self.assertRaisesRegex(RuntimeError, r"RTX 5080.*cudaErrorInsufficientDriver.*update the driver"):
            self.probe('{"version":"0.5.26","abi_version":4,"gpu":' + gpu + "}")
        gpu = '{"ok":true,"name":"GTX 1080","support":"no_kernel_image","kernel_image_ok":false,"kernel_image_error":""}'
        with self.assertRaisesRegex(RuntimeError, r"GTX 1080.*no_kernel_image.*no kernels for this GPU architecture"):
            self.probe('{"version":"0.5.26","abi_version":4,"gpu":' + gpu + "}")
        # A doctor without the field, as in older Tela releases, keeps the previous behaviour.
        result = self.probe('{"version":"0.5.20","abi_version":4,"gpu":{"ok":true,"name":"RTX 4090"}}')
        self.assertEqual((result["name"], result["host"], result["tools"]), ("RTX 4090", {}, {}))

    def test_probe_returns_host_and_tool_facts(self):
        report = ('{"version":"0.5.26","abi_version":4,"gpu":{"ok":true,"name":"RTX 5080","kernel_image_ok":true,'
                  '"driver_version":12080,"runtime_version":13000},"host":{"os":"windows","ram_total_mb":65432,'
                  '"ram_avail_mb":31970,"effective_available_bytes":1},'
                  '"media":{"ffmpeg":true,"ffprobe":false,"codec_gazer":false,"version":"8.1"}}')
        result = self.probe(report)
        self.assertEqual(result["host"], {"os": "windows", "ram_total_mb": 65432, "ram_avail_mb": 31970})
        self.assertEqual(result["tools"], {"ffmpeg": True, "ffprobe": False, "version": "8.1"})
        self.assertEqual((result["driver_version"], result["runtime_version"]), (12080, 13000))

    def test_format_cuda_version(self):
        self.assertEqual([backend.format_cuda_version(v) for v in (12080, 13000, 0, None, "12")],
                         ["12.8", "13.0", "", "", ""])


if __name__ == "__main__":
    unittest.main()
