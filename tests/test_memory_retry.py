"""One automatic retry after Tela runs out of VRAM or host RAM."""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from _comfy_stubs import load_plugin_module

backend = load_plugin_module("backend")

# Texts as Tela writes them (native/src/core/check.cpp format_oom, native/src/core/os/mem.cpp require_host_ram).
GPU_OOM = ("tela: GPU 0 (NVIDIA GeForce RTX 4070) out of memory: 0.4 / 12.0 GiB free (11.6 GiB used) [preflight]\n\n"
           "  top processes holding VRAM on GPU 0:\n    PID 4242  python.exe  9.1 GiB\n"
           "  lower --vram-budget (e.g. 6gb/12gb) or pass --device <n>")
HEAP_OOM = "GPU 1 out of memory [Heap: physical allocation]"
CUDA_OOM = "native/src/core/arena.cpp:71: cudaErrorMemoryAllocation"
HOST_OOM = ("h3 decoded video frames: needs 18.42 GiB host RAM, but only 6.10 GiB headroom is available "
            "(available=8.10 GiB, reserve=2.00 GiB, total=31.9 GiB); shorten the clip, lower resolution, "
            "use a streaming upscaler, or raise --ram-budget")
VIRTUAL_ALLOC = "alloc_host: VirtualAlloc of 4294967296 bytes failed (win32 error 1455, avail_commit=1048576)"
CONTROLNET_BUDGET = ("controlnet: dwd requires 9.00 GiB VRAM (fp16) which exceeds the 7.00 GiB usable VRAM budget; "
                     "raise --vram-budget or drop --controlnet")
GIB = 2**30


class DiagnoseMemoryFailureTest(unittest.TestCase):
    def test_tela_and_cuda_texts_name_the_exhausted_memory(self):
        for text in (GPU_OOM, HEAP_OOM, CUDA_OOM, "CUDA_ERROR_OUT_OF_MEMORY", "CUDA out of memory. Tried to allocate"):
            with self.subTest(text=text[:40]):
                self.assertEqual(backend.diagnose_memory_failure(text), "vram")
        for text in (HOST_OOM, VIRTUAL_ALLOC, "alloc_host: mmap of 1024 bytes failed", "std::bad_alloc",
                     "bad allocation", "MemoryError", "OSError: [Errno 12] Cannot allocate memory"):
            with self.subTest(text=text[:40]):
                self.assertEqual(backend.diagnose_memory_failure(text), "ram")

    def test_other_failures_and_hopeless_budgets_are_not_retried(self):
        for text in ("Tela did not produce an MP4 (exit 1). Log: tela.log\nmodel loaded\nsomething else failed",
                     CONTROLNET_BUDGET, "tae: required VRAM exceeds budget", "",
                     GPU_OOM + "\nffmpeg: Broken pipe", "No space left on device"):
            with self.subTest(text=text[:40]):
                self.assertIsNone(backend.diagnose_memory_failure(text))
        # A full spill disk reports as an allocation problem, but a tighter budget would not help.
        self.assertIsNone(backend.diagnose_memory_failure(GPU_OOM, "SpillSession: insufficient free space in D:/spill"))

    def test_the_log_tail_completes_a_terse_worker_message_and_the_later_report_wins(self):
        worker = "Tela failed to produce a native H3 latent. Log: worker.log\nTela worker exited with status 1."
        self.assertIsNone(backend.diagnose_memory_failure(worker))
        self.assertEqual(backend.diagnose_memory_failure(worker, "Traceback\nRuntimeError: " + GPU_OOM), "vram")
        self.assertEqual(backend.diagnose_memory_failure("", HOST_OOM + "\n" + GPU_OOM), "vram")
        self.assertEqual(backend.diagnose_memory_failure("", GPU_OOM + "\n" + HOST_OOM), "ram")

    def test_log_tail_reads_the_end_of_the_file_and_tolerates_missing_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            log = pathlib.Path(folder) / "tela.log"
            log.write_text("x" * 30000 + "\n" + GPU_OOM, encoding="utf-8")
            tail = backend.read_log_tail(log)
            self.assertLessEqual(len(tail.encode("utf-8")), backend.LOG_TAIL_BYTES)
            self.assertIn("out of memory", tail)
            self.assertEqual(backend.read_log_tail(log.with_name("missing.log")), "")
        self.assertEqual(backend.read_log_tail(None), "")


class TightenMemoryPlanTest(unittest.TestCase):
    def test_explicit_vram_budgets_lose_half_a_gibibyte(self):
        plan = backend.MemoryPlan(vram_budget="7230mb", live_preview=True, keep_comfy_models=True)
        tighter = backend.tighten_memory_plan(plan, "vram")
        self.assertEqual(tighter, backend.MemoryPlan(vram_budget="6718mb", live_preview=False, keep_comfy_models=False))
        self.assertEqual(backend.tighten_memory_plan(backend.MemoryPlan(vram_budget="8gb"), "vram").vram_budget, "7680mb")
        # 2.5 GB - 512 MiB lands exactly on the floor and is still worth one try; 2 GB is not.
        self.assertEqual(backend.tighten_memory_plan(backend.MemoryPlan(vram_budget="2.5gb"), "vram").vram_budget, "2048mb")
        self.assertIsNone(backend.tighten_memory_plan(backend.MemoryPlan(vram_budget="2gb"), "vram"))

    def test_auto_budgets_become_explicit_from_the_measured_free_vram(self):
        tighter = backend.tighten_memory_plan(backend.MemoryPlan(), "vram", free_vram=10 * GIB)
        self.assertEqual(tighter.vram_budget, "9728mb")
        # Without a measurement only the switches can change; with nothing to change there is no retry.
        self.assertEqual(backend.tighten_memory_plan(backend.MemoryPlan(live_preview=True), "vram"),
                         backend.MemoryPlan())
        self.assertIsNone(backend.tighten_memory_plan(backend.MemoryPlan(), "vram"))
        self.assertIsNone(backend.tighten_memory_plan(backend.MemoryPlan(), "vram", free_vram=2 * GIB))

    def test_host_ram_retries_stop_codec_preloading_and_leave_the_ram_budget_alone(self):
        tighter = backend.tighten_memory_plan(backend.MemoryPlan(vram_budget="8gb", preload_codecs="on", live_preview=True), "ram")
        self.assertEqual(tighter, backend.MemoryPlan(vram_budget="8gb", preload_codecs="off"))
        self.assertIsNone(backend.tighten_memory_plan(backend.MemoryPlan(preload_codecs="off"), "ram"))
        self.assertEqual(backend.tighten_memory_plan(backend.MemoryPlan(preload_codecs="off", keep_comfy_models=True), "ram"),
                         backend.MemoryPlan(preload_codecs="off"))
        self.assertIsNone(backend.tighten_memory_plan(backend.MemoryPlan(), "disk"))

    def test_plans_come_from_settings_chains_and_go_back_into_them(self):
        plan = backend.MemoryPlan.from_settings({"preload_codecs": "on", "live_preview": True, "keep_comfy_models": True})
        self.assertEqual(plan, backend.MemoryPlan("auto", "on", True, True))
        self.assertEqual(backend.MemoryPlan.from_settings(None, "8gb"), backend.MemoryPlan(vram_budget="8gb"))
        self.assertEqual(backend.MemoryPlan.from_settings({"keep_comfy_models": 1}).keep_comfy_models, False)
        self.assertEqual(backend.MemoryPlan().settings_for({}), {})
        self.assertEqual(backend.MemoryPlan().settings_for({"live_preview": True, "gpu_limit": "60"}),
                         {"live_preview": False, "gpu_limit": "60"})
        self.assertEqual(backend.MemoryPlan(preload_codecs="off").settings_for(None), {"preload_codecs": "off"})
        self.assertEqual(backend.MemoryPlan(vram_budget="6gb", live_preview=True).describe(),
                         "vram-budget=6gb, preload-codecs=default, preview=on, keep-comfy-models=off")

    def test_cli_commands_express_and_receive_plans(self):
        command = ["tela", "render", "--vram-budget", "8gb", "--preview", "auto", "-o", "clip.mp4"]
        plan = backend.memory_plan_from_command(command, keep_comfy_models=True)
        self.assertEqual(plan, backend.MemoryPlan("8gb", "default", True, True))
        self.assertEqual(backend.memory_plan_from_command(["tela", "render", "-o", "x.png"]), backend.MemoryPlan())
        tighter = backend.tighten_memory_plan(plan, "ram")
        self.assertEqual(backend.apply_memory_plan(command, tighter),
                         ["tela", "render", "--vram-budget", "8gb", "--preview", "off", "--preload-codecs", "off", "-o", "clip.mp4"])
        self.assertEqual(backend.apply_memory_plan(command, backend.tighten_memory_plan(plan, "vram"))[2:6],
                         ["--vram-budget", "7680mb", "--preview", "off"])
        bare = ["tela", "render", "--seed", "1", "-o", "x.png"]
        self.assertEqual(backend.apply_memory_plan(bare, backend.MemoryPlan()), bare)
        self.assertEqual(backend.apply_memory_plan(bare, backend.MemoryPlan(vram_budget="6gb")),
                         ["tela", "render", "--seed", "1", "--vram-budget", "6gb", "-o", "x.png"])


class RunWithMemoryRetryTest(unittest.TestCase):
    def manager(self, free=10 * GIB):
        manager = Mock()
        manager.get_torch_device.return_value = "cuda:0"
        manager.get_free_memory.return_value = free
        manager.loaded_models.return_value = []
        return manager

    def run_retry(self, errors, plan=backend.MemoryPlan(), *, enabled=True, free=10 * GIB, log_text=None):
        plans = []
        with tempfile.TemporaryDirectory() as folder:
            log = pathlib.Path(folder) / "tela.log"

            def attempt(current):
                plans.append(current)
                if log_text is not None:
                    log.write_text(log_text, encoding="utf-8")
                if len(plans) <= len(errors) and errors[len(plans) - 1] is not None:
                    raise errors[len(plans) - 1]
                return "rendered"

            with self.assertLogs(backend.logger, level="WARNING") as records:
                backend.logger.warning("sentinel")
                try:
                    result = backend.run_with_memory_retry(attempt, plan, enabled=enabled, model_management=self.manager(free),
                                                           log_path=log, description="a clip")
                except RuntimeError as error:
                    result = error
            kept = log.with_name("tela.attempt1.log").is_file()
        return plans, result, "\n".join(records.output), kept

    def test_an_out_of_memory_failure_runs_once_more_with_a_tighter_plan(self):
        plans, result, logs, kept = self.run_retry([RuntimeError(GPU_OOM)], backend.MemoryPlan(live_preview=True),
                                                   log_text="model loaded")
        self.assertEqual(result, "rendered")
        self.assertEqual(plans, [backend.MemoryPlan(live_preview=True), backend.MemoryPlan(vram_budget="9728mb")])
        self.assertIn("Tela ran out of VRAM rendering a clip. Retrying once with vram-budget=9728mb", logs)
        self.assertTrue(kept)

    def test_host_ram_failures_turn_codec_preloading_off(self):
        plans, result, logs, _ = self.run_retry([RuntimeError(HOST_OOM)], backend.MemoryPlan(vram_budget="8gb"))
        self.assertEqual(result, "rendered")
        self.assertEqual(plans[1], backend.MemoryPlan(vram_budget="8gb", preload_codecs="off"))
        self.assertIn("ran out of host RAM", logs)

    def test_the_switch_other_errors_and_hopeless_plans_fail_at_once(self):
        plans, result, _, _ = self.run_retry([RuntimeError(GPU_OOM)], enabled=False)
        self.assertEqual((len(plans), str(result)), (1, GPU_OOM))
        plans, result, _, _ = self.run_retry([RuntimeError("Tela did not produce a clip (exit 1). Log: x\nbad request")])
        self.assertEqual(len(plans), 1)
        self.assertIsInstance(result, RuntimeError)
        plans, result, logs, kept = self.run_retry([RuntimeError(GPU_OOM)], backend.MemoryPlan(vram_budget="2gb"))
        self.assertEqual((len(plans), str(result)), (1, GPU_OOM))
        self.assertIn("nothing tighter is left to try", logs)
        self.assertFalse(kept)

    def test_a_second_failure_reports_both_plans(self):
        plans, result, _, _ = self.run_retry([RuntimeError(GPU_OOM), RuntimeError("Tela did not produce a clip (exit 1).")],
                                             backend.MemoryPlan(vram_budget="8gb"))
        self.assertEqual(len(plans), 2)
        self.assertTrue(str(result).startswith("Mie-Tela retried once after Tela ran out of VRAM (vram-budget=8gb"))
        self.assertIn("-> vram-budget=7680mb", str(result))
        self.assertTrue(str(result).endswith("Tela did not produce a clip (exit 1)."))
        self.assertIsInstance(result.__cause__, RuntimeError)

    def test_the_log_tail_decides_for_terse_worker_messages_and_interrupts_pass_through(self):
        worker = RuntimeError("Tela failed to produce a native H3 latent. Log: w.log\nTela worker exited with status 1.")
        plans, result, _, _ = self.run_retry([worker], backend.MemoryPlan(vram_budget="8gb"), log_text="RuntimeError: " + HOST_OOM)
        self.assertEqual((len(plans), result), (2, "rendered"))

        class Interrupted(Exception):
            pass

        calls = []

        def attempt(plan):
            calls.append(plan)
            raise Interrupted(GPU_OOM)

        with self.assertRaises(Interrupted):
            backend.run_with_memory_retry(attempt, backend.MemoryPlan(vram_budget="8gb"), model_management=self.manager())
        self.assertEqual(len(calls), 1)

    def test_free_vram_is_read_from_comfyui_and_never_fails(self):
        self.assertEqual(backend.free_vram_bytes(self.manager(3 * GIB), "cuda:1"), 3 * GIB)
        self.assertEqual(backend.free_vram_bytes(self.manager((4 * GIB, 1)), None), 4 * GIB)
        self.assertIsNone(backend.free_vram_bytes(self.manager(0)))
        broken = Mock()
        broken.get_free_memory.side_effect = RuntimeError("no cuda")
        self.assertIsNone(backend.free_vram_bytes(broken))
        self.assertIsNone(backend.free_vram_bytes(object()))


class RuntimeSettingsSwitchTest(unittest.TestCase):
    def test_the_switch_travels_with_the_options_chain(self):
        v2 = load_plugin_module("sampler_v2")
        media = load_plugin_module("cli_media")
        settings = v2.TelaRuntimeSettingsV2.execute
        self.assertNotIn("retry_on_oom", settings(vram_budget="auto").args[0])
        options = settings(retry_on_oom=False).args[0]
        self.assertIs(options["retry_on_oom"], False)
        self.assertIs(settings(options=options, vram_budget="8gb").args[0]["retry_on_oom"], False)
        with self.assertRaisesRegex(ValueError, "Retry After Out Of Memory must be true or false"):
            settings(retry_on_oom="no")
        for chain in (None, {}, {"retry_on_oom": True}, {"keep_comfy_models": True}):
            self.assertTrue(media.retry_on_oom(chain))
        self.assertFalse(media.retry_on_oom(options))

    def test_the_switch_reaches_both_sampler_stages(self):
        import torch
        v2 = load_plugin_module("sampler_v2")
        sampler = load_plugin_module("sampler_node")
        options = v2.TelaRuntimeSettingsV2.execute(retry_on_oom=False).args[0]
        model = v2.TelaH3Models.execute("base", "text", "video", "audio").args[0]
        latent = {"samples": torch.zeros((1, 24, 7, 12, 20))}
        with (patch.object(sampler, "encode_conditions", return_value=([], None)),
              patch.object(sampler, "generate_latent", return_value=({}, {}, None)) as gen,
              patch.object(sampler, "refine_latent", return_value={}) as replay,
              patch.object(sampler, "sampler_outputs")):
            for start, fn in (("empty latent", gen), ("input latent", replay)):
                v2.TelaFL2VASamplerV2.execute(model, "prompt", latent, options=options, start_from=start)
                self.assertIs(fn.call_args.kwargs["retry_on_oom"], False)
                v2.TelaFL2VASamplerV2.execute(model, "prompt", latent, start_from=start)
                self.assertIs(fn.call_args.kwargs["retry_on_oom"], True)

    def test_cli_renders_retry_with_a_rewritten_command(self):
        media = load_plugin_module("cli_media")
        commands = []

        def run(command, output, *_args, **_kwargs):
            commands.append(command)
            if len(commands) == 1:
                raise RuntimeError(f"Tela did not produce out.png (exit 1). Log: x\n{GPU_OOM}")

        with (patch.object(media, "find_executable", return_value=pathlib.Path("tela.exe")),
              patch.object(media, "prepare_vram_for_subprocess") as prepare,
              patch.object(media, "run_output_process", side_effect=run),
              patch.object(media, "tela_subprocess_env", return_value={}),
              self.assertLogs(backend.logger, level="WARNING")):
            media.run_cli(pathlib.Path("task"), ["--vram-budget", "8gb", "--seed", "1"], "out.png", vram_budget="8gb",
                          keep_comfy_models=True)
        self.assertEqual(commands[0][2:6], ["--vram-budget", "8gb", "--seed", "1"])
        self.assertEqual(commands[1][2:6], ["--vram-budget", "7680mb", "--seed", "1"])
        self.assertEqual([call.kwargs for call in prepare.call_args_list],
                         [dict(vram_budget="8gb", keep_comfy_models=True), dict(vram_budget="7680mb", keep_comfy_models=False)])
        commands.clear()
        with (patch.object(media, "find_executable", return_value=pathlib.Path("tela.exe")),
              patch.object(media, "prepare_vram_for_subprocess"),
              patch.object(media, "run_output_process", side_effect=run),
              patch.object(media, "tela_subprocess_env", return_value={}),
              self.assertRaisesRegex(RuntimeError, "out of memory")):
            media.run_cli(pathlib.Path("task"), ["--vram-budget", "8gb"], "out.png", vram_budget="8gb", retry_on_oom=False)
        self.assertEqual(len(commands), 1)


class GenerateLatentRetryTest(unittest.TestCase):
    def test_the_native_job_is_rewritten_for_the_retry(self):
        latent_node = load_plugin_module("latent_node")
        jobs = []

        def fake_latent_process(cmd, output, *_args, **kwargs):
            jobs.append((json.loads(pathlib.Path(cmd[2]).read_text(encoding="utf-8")), kwargs.get("preview_file")))
            if len(jobs) == 1:
                output.with_suffix(".log").write_text("tela_worker engine=open\n" + GPU_OOM, encoding="utf-8")
                raise RuntimeError(f"Tela did not produce a native H3 latent (exit 1). Log: {output.with_suffix('.log')}\n{GPU_OOM}")
            output.with_suffix(".log").write_text("stages sample_ms=12.3\n", encoding="utf-8")
            np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                     audio=np.zeros((52000, 2), dtype=np.float32), audio_rate=np.int64(32000),
                     frames=np.zeros((39, 512, 320, 3), dtype=np.uint8))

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
            temp_dir = root / "temp"
            with (patch.object(latent_node, "find_executable", return_value=fake_exe),
                  patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(temp_dir)),
                  patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)),
                  patch.object(latent_node, "resolve_weight", return_value=fake_exe),
                  patch.object(latent_node, "run_output_process", side_effect=fake_latent_process),
                  self.assertLogs(backend.logger, level="WARNING") as records):
                latent_node.generate_latent("ckpt.safetensors", "prompt", (320, 512, 39), 1, "8gb", "euler", "1,0", (),
                                            [], None, None, host_options={"preload-codecs": "on", "gpu-limit": "60"},
                                            vae_tileshare=True, force_single_pass=True)
            self.assertEqual([job["vram_budget"] for job, _ in jobs], ["8gb", "7680mb"])
            self.assertEqual([job["host_options"] for job, _ in jobs],
                             [{"preload-codecs": "on", "gpu-limit": "60"}, {"preload-codecs": "on", "gpu-limit": "60"}])
            self.assertTrue(all(preview is None for _, preview in jobs))
            self.assertIn("Retrying once with vram-budget=7680mb", "\n".join(records.output))
            self.assertEqual(len(list(temp_dir.rglob("tela.attempt1.log"))), 1)
            jobs.clear()
            with (patch.object(latent_node, "find_executable", return_value=fake_exe),
                  patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(temp_dir)),
                  patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)),
                  patch.object(latent_node, "resolve_weight", return_value=fake_exe),
                  patch.object(latent_node, "run_output_process", side_effect=fake_latent_process),
                  self.assertRaisesRegex(RuntimeError, "out of memory")):
                latent_node.generate_latent("ckpt.safetensors", "prompt", (320, 512, 39), 1, "8gb", "euler", "1,0", (),
                                            [], None, None, retry_on_oom=False)
            self.assertEqual(len(jobs), 1)


if __name__ == "__main__":
    unittest.main()
