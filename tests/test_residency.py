import gc
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import weakref

import numpy as np
import torch

from _comfy_stubs import load_plugin_module


residency = load_plugin_module("residency")


class ResidentWorkerTest(unittest.TestCase):
    def test_hook_forwards_new_optional_and_keyword_arguments_once(self):
        def free_memory(memory_required, device, keep_loaded=(), *, extra=False):
            return memory_required, device, keep_loaded, extra

        gpu = Mock(type="cuda", index=1)
        worker = Mock()
        manager = SimpleNamespace(free_memory=free_memory)
        with patch.object(residency, "_memory_hook_active", False), \
             patch.object(residency, "_workers", {gpu: worker}):
            residency.install_memory_hook(manager)
            residency.install_memory_hook(manager)
            self.assertTrue(residency._memory_hook_active)
            self.assertEqual(manager.free_memory(42, gpu, ["v"], extra=True), (42, gpu, ["v"], True))
            worker.release_for_pressure.assert_called_once()
            self.assertEqual(manager.free_memory(device=gpu, memory_required=1e30), (1e30, gpu, (), False))
            self.assertTrue(worker.release_for_pressure.call_args.kwargs["close"])

    def test_incompatible_hook_stays_one_shot(self):
        for method in (lambda device, memory_required: None,
                       lambda memory_required, *, device: None,
                       lambda memory_required, device=None: None, None):
            manager = SimpleNamespace(free_memory=method)
            with self.subTest(method=method), patch.object(residency, "_memory_hook_active", False):
                residency.install_memory_hook(manager)
                self.assertIs(manager.free_memory, method)
                self.assertFalse(residency._memory_hook_active)

    def test_residency_choices_and_saved_api_prompts(self):
        self.assertEqual(residency.POLICIES, ["Automatic", "Release After Run"])
        self.assertEqual(residency.normalize_residency("Follow Server Default"), "Automatic")
        for policy in residency.POLICIES:
            self.assertEqual(residency.normalize_residency(policy), policy)
        with self.assertRaises(ValueError):
            residency.normalize_residency("invalid")
        v1 = load_plugin_module("sampler_node")
        for cls in (v1.TelaFL2VASampler, v1.TelaRef2VASampler, load_plugin_module("sampler_v2").TelaRuntimeSettings):
            self.assertTrue(cls.validate_inputs() is True)
            self.assertTrue(cls.validate_inputs("Follow Server Default") is True)
            self.assertTrue(cls.validate_inputs("Release After Run") is True)
            self.assertIsInstance(cls.validate_inputs("invalid"), str)

    def test_runtime_settings_normalize_old_api_values_and_preserve_chained_policy(self):
        settings = load_plugin_module("sampler_v2").TelaRuntimeSettings
        previous = {"residency_policy": "Release After Run"}
        updated = settings.execute(options=previous, residency_policy="Follow Server Default").args[0]
        self.assertEqual(updated["residency_policy"], "Automatic")
        inherited = settings.execute(options=previous, vram_budget="auto").args[0]
        self.assertEqual(inherited["residency_policy"], "Release After Run")

    def test_handoff_targets_only_the_worker_device_and_skips_empty_model_list(self):
        backend = load_plugin_module("backend")
        manager = Mock()
        manager.loaded_models.side_effect = [[], [object()]]
        backend.prepare_vram_for_subprocess(manager, device="cuda:1")
        manager.free_memory.assert_not_called()
        backend.prepare_vram_for_subprocess(manager, device="cuda:1")
        manager.free_memory.assert_called_once_with(1e30, "cuda:1")
        manager.unload_all_models.assert_not_called()
        self.assertEqual(manager.soft_empty_cache.call_count, 2)

    def test_handoff_frees_the_models_of_the_previous_workflow(self):
        # ComfyUI does not list them any more. A reference cycle keeps them in VRAM until Python collects it.
        class Model:
            pass

        backend = load_plugin_module("backend")
        model, manager = Model(), Mock()
        model.patcher = [model]
        dropped = weakref.ref(model)
        manager.loaded_models.return_value = []
        manager.soft_empty_cache.side_effect = lambda: self.assertIsNone(dropped())
        gc.disable()
        self.addCleanup(gc.enable)
        del model
        backend.prepare_vram_for_subprocess(manager, device="cuda:1")
        manager.soft_empty_cache.assert_called_once()

    def test_prepare_runs_under_worker_claim_and_learns_whether_the_worker_is_warm(self):
        worker = residency.ResidentWorker(Mock(index=0))
        worker._send = Mock()
        worker._wait = Mock()
        worker._copy_log = Mock()
        def start(command, env, key):
            worker.process = Mock()
            worker.process.poll.return_value = None
            worker.key = key
        worker._start = Mock(side_effect=start)
        prepare = Mock(side_effect=lambda **_: self.assertTrue(worker.busy))
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "render.npz"
            output.write_bytes(b"ok")

            def render(engine_key):
                worker.run([], "config", output, lambda: None, "video", key="same", env={},
                           prepare=prepare, release=False, progress_file=None, preview_file=None,
                           on_progress=None, on_media=None, engine_key=engine_key)
                return prepare.call_args.kwargs["resident_warm"]

            key = residency.EngineKey("generation", ("checkpoint=h3", "sampler=euler", "vram-budget=8gb"),
                                      ("checkpoint=h3", "vram-budget=8gb"))
            # Cold: the process does not exist yet.
            self.assertFalse(render(key))
            worker._start.assert_called_once()
            # The same configuration on a live engine that was not parked holds its weights: warm.
            self.assertTrue(render(key))
            # A park hands the VRAM back until the next render completes.
            worker.release_for_pressure(Mock(side_effect=[0, 4 << 30]), 1 << 30)
            self.assertTrue(worker.released)
            self.assertFalse(render(key))
            self.assertTrue(render(key))
            # A different model configuration has to load weights again, then stays warm in turn.
            other = residency.EngineKey("generation", ("checkpoint=other", "sampler=euler", "vram-budget=8gb"),
                                        ("checkpoint=other", "vram-budget=8gb"))
            self.assertFalse(render(other))
            self.assertTrue(render(other))
            # Without a known configuration the worker is never reported warm.
            self.assertFalse(render(None))
            self.assertFalse(render(other))
            # The refine pass of a two-stage sampler keeps the DiT weights of the generation it follows:
            # run() passes prepare(resident_warm=True) for the replay, and for a repeat of the same replay.
            replay = residency.EngineKey("replay", ("checkpoint=other", "audio=none", "vram-budget=8gb"),
                                         ("checkpoint=other", "vram-budget=8gb"))
            self.assertTrue(render(replay))
            self.assertTrue(render(replay))
            # Tela has freed its text encoder and VAEs by then: a generation after the replay is cold.
            self.assertFalse(render(other))
        self.assertEqual(prepare.call_count, 11)
        self.assertEqual(worker._send.call_count, 12)
        worker._start.assert_called_once()

    def test_unload_waits_for_result_while_pressure_leaves_active_worker_alone(self):
        worker = residency.ResidentWorker("cuda:0")
        worker.process = Mock()
        worker._close = Mock()
        worker._send = Mock()
        self.assertTrue(worker._claim(wait=False))
        worker.release_for_pressure(lambda: 0, 1)
        worker._send.assert_not_called()
        worker.request_stop()
        worker.request_stop()
        worker._close.assert_not_called()
        worker._finish()
        worker._close.assert_called_once()
        self.assertFalse(worker.busy)
        self.assertFalse(worker.pending_stop)

    def test_pressure_checks_headroom_and_restores_idle_state(self):
        worker = residency.ResidentWorker("cuda:0")
        worker.process = Mock()
        worker._close = Mock()
        worker._send = Mock()
        worker._wait = Mock()
        worker.release_for_pressure(lambda: 2 << 30, 1 << 30)
        worker._send.assert_not_called()
        worker.release_for_pressure(Mock(side_effect=[0, 1 << 30]), 1 << 30)
        worker._send.assert_called_once_with("park")
        worker._close.assert_not_called()
        self.assertFalse(worker.busy)

    def test_pressure_logs_remaining_shortfall_and_closes_idle_worker(self):
        worker = residency.ResidentWorker("cuda:0")
        worker.process = Mock(pid=23)
        worker._close = Mock()
        worker._send = Mock()
        worker._wait = Mock()
        with self.assertLogs(residency.__name__, level="INFO") as logs:
            worker.release_for_pressure(Mock(side_effect=[1 << 30, 2 << 30]), 3 << 30)
        worker._close.assert_called_once_with("still short after park")
        self.assertIn("still short", logs.output[-1])
        self.assertFalse(worker.busy)

    def test_park_timeout_closes_worker_and_explicit_unload_bypasses_park(self):
        worker = residency.ResidentWorker("cuda:0")
        worker.process = Mock(pid=23)
        worker._close = Mock()
        worker._send = Mock()
        worker._wait = Mock(side_effect=TimeoutError("park timeout"))
        with self.assertLogs(residency.__name__, level="WARNING") as logs:
            worker.release_for_pressure(lambda: 0, 1 << 30)
        self.assertIn("park timeout", logs.output[-1])
        self.assertFalse(worker.busy)
        worker.release_for_pressure(lambda: self.fail("unexpected VRAM check"), 1, close=True)
        worker._send.assert_called_once_with("park")
        self.assertEqual(worker._close.call_count, 2)

    @unittest.skipUnless(sys.platform == "win32", "covers Windows DLL loader and stdin interaction")
    def test_worker_can_import_native_dependencies_after_receiving_a_command(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            response = root / "response.json"
            config = root / "render.json"
            config.write_text(json.dumps({
                "library": str(root / "missing-h3.dll"), "width": 32, "height": 32,
                "frames": 5, "vram_budget": "auto",
            }), encoding="utf-8")
            worker = Path(residency.__file__).with_name("latent_worker.py")
            message = dict(operation="render", response=str(response), config=str(config),
                           output=str(root / "result"), device=0)
            with subprocess.Popen([sys.executable, str(worker), "--worker"], cwd=root, stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, encoding="utf-8",
                                  creationflags=subprocess.CREATE_NO_WINDOW) as process:
                try:
                    process.stdin.write(json.dumps(message) + "\n")
                    process.stdin.flush()
                    process.wait(timeout=8)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
            result = json.loads(response.read_text(encoding="utf-8"))
            self.assertFalse(result["ok"])
            self.assertIn("missing-h3.dll", result["message"])


# Speaks the worker's protocol without Tela. The config file says how a render behaves.
STAND_IN_WORKER = """
import json, os, sys, time
from pathlib import Path

for line in sys.stdin:
    message = json.loads(line)
    if message["operation"] == "stop":
        break
    behaviour = Path(message["config"]).read_text()
    result = {"ok": True}
    if behaviour == "stops when cancelled":
        while not Path(message["cancel"]).exists():
            time.sleep(0.01)
        result = {"ok": False, "cancelled": True, "message": "render cancelled"}
    elif behaviour == "fails when cancelled":
        while not Path(message["cancel"]).exists():
            time.sleep(0.01)
        result = {"ok": False, "message": "CUDA out of memory"}
    elif behaviour == "never answers":
        time.sleep(60)
    else:
        Path(message["output"]).write_text("cancel" in message and Path(message["cancel"]).exists() and "stale" or "ok")
    pending = Path(message["response"] + ".tmp")
    pending.write_text(json.dumps(result))
    os.replace(pending, message["response"])
"""


MODEL_KEY = residency.EngineKey("generation", ("steps=8",), ())


class Interrupted(BaseException):
    """ComfyUI's InterruptProcessingException derives from BaseException. Older versions used Exception."""


class OldInterrupted(Exception):
    pass


class CancelRenderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "worker.py").write_text(STAND_IN_WORKER, encoding="utf-8")
        self.worker = residency.ResidentWorker(SimpleNamespace(type="cuda", index=0))
        self.addCleanup(self.worker.request_stop)

    def render(self, behaviour, interrupt_at=(), error=Interrupted, prepare=lambda **_: None, **options):
        """Run one job. ComfyUI's interrupt check raises on the given calls; the first one precedes the render."""
        config, output = self.root / "config", self.root / "render.npz"
        config.write_text(behaviour, encoding="utf-8")
        output.unlink(missing_ok=True)
        calls = iter(range(1, 10**6))

        def check_interrupted():
            if next(calls) in interrupt_at:
                raise error

        self.worker.run([sys.executable, str(self.root / "worker.py")], config, output, check_interrupted, "video",
                        key="same", env=None, prepare=prepare, progress_file=None, preview_file=None,
                        on_progress=None, on_media=None, **{"release": False, "cancellable": True, **options})
        return output.read_text(encoding="utf-8")

    def cancelled(self, *args, **kwargs):
        with (patch.object(self.worker, "_close", wraps=self.worker._close) as close,
              self.assertRaises(kwargs.get("error", Interrupted))):
            self.render(*args, **kwargs)
        if close.called and self.worker.stats["last_close"]["reason"] == "interrupted":
            # A busy worker is not given time to react to "stop": it would only read it after the render.
            close.assert_any_call("interrupted", grace=0)
        self.assertFalse(self.worker.busy)
        return self.worker.process

    def test_a_cancelled_render_keeps_the_worker_for_the_next_job(self):
        process = self.cancelled("stops when cancelled", [3], engine_key=MODEL_KEY)
        other = residency.EngineKey("generation", ("steps=9",), ())
        for error, key in ((Interrupted, MODEL_KEY), (OldInterrupted, other), (Interrupted, None)):
            with self.subTest(error=error.__name__, key=key), self.assertLogs(residency.__name__, "INFO") as logs:
                self.worker.released = True  # as after a park
                self.assertIs(self.cancelled("stops when cancelled", [3], error=error, engine_key=key), process)
                self.assertIn(f"Worker pid={process.pid} keeps its engine", logs.output[-1])
                self.assertEqual(self.worker.stats["closes"], 0)
                # Tela loads the weights of a job before it can be cancelled, so they count for the next one.
                for loaded in (MODEL_KEY, other):
                    self.assertIs(self.worker.is_warm(loaded), key is loaded)
                # The request of the cancelled job must not reach the next one.
                self.assertEqual(self.render("finishes", engine_key=MODEL_KEY), "ok")
                self.assertIs(self.worker.process, process)

    def test_a_render_that_finishes_anyway_keeps_the_worker(self):
        self.render("finishes")
        process = self.worker.process
        with patch.object(self.worker, "_wait", side_effect=[Interrupted, None]):
            self.assertIs(self.cancelled("finishes"), process)

    def test_an_answer_that_windows_still_locks_is_read_again(self):
        read, refused = Path.read_text, []

        def read_text(path, *args, **kwargs):
            if path.name == "response.json" and not refused:
                refused.append(path)
                raise PermissionError("the worker is still renaming the file")
            return read(path, *args, **kwargs)

        for job in (lambda: self.render("finishes"), lambda: self.cancelled("stops when cancelled", [3])):
            refused.clear()
            with patch.object(Path, "read_text", read_text):
                job()
            self.assertTrue(refused)
            self.assertEqual(self.worker.stats["closes"], 0)

    def test_the_worker_closes_when_tela_does_not_stop(self):
        for name, behaviour, interrupts, reason in (
                ("too slow", "never answers", [2], "Tela is still busy"),
                ("another error", "fails when cancelled", [2], "CUDA out of memory")):
            with (self.subTest(name), patch.object(residency, "CANCEL_TIMEOUT", 0.2 if name == "too slow" else 10),
                  self.assertLogs(residency.__name__, "INFO") as logs):
                self.assertIsNone(self.cancelled(behaviour, interrupts))
                self.assertIn(reason, "".join(logs.output))
                self.assertEqual(self.worker.stats["last_close"]["reason"], "interrupted")
                self.assertEqual(self.render("finishes"), "ok")

    def test_a_second_cancel_closes_the_worker_at_once(self):
        for error in (Interrupted, OldInterrupted):
            # Only the second Cancel can close the worker: the stand-in answers after 60 s and would be kept.
            with self.subTest(error=error.__name__), patch.object(residency, "CANCEL_TIMEOUT", 90):
                self.assertIsNone(self.cancelled("never answers", [2, 3], error=error))
                self.assertEqual(self.worker.stats["last_close"]["reason"], "interrupted")

    def test_unloading_the_models_during_a_cancel_closes_the_worker(self):
        wait = self.worker._wait

        def unload(*args):
            if len(args) == 2:
                # Only the wait for Tela's answer to Cancel has a deadline.
                self.worker.request_stop("ComfyUI asked to unload all models")
            return wait(*args)

        with patch.object(self.worker, "_wait", unload):
            self.assertIsNone(self.cancelled("stops when cancelled", [3]))
        self.assertEqual(self.worker.stats["last_close"]["reason"], "ComfyUI asked to unload all models")
        self.assertEqual(self.render("finishes"), "ok")

    def test_release_after_run_and_older_runtimes_close_the_worker_without_asking_tela(self):
        with patch.object(residency.ResidentWorker, "_stop_render") as stop:
            self.assertIsNone(self.cancelled("never answers", [2], cancellable=False))
            stop.assert_not_called()
            # No cancel path is sent, so an old runtime never receives a cancel.
            self.assertEqual(self.render("finishes", cancellable=False), "ok")

    def test_an_interrupt_before_the_render_was_sent_keeps_an_idle_worker(self):
        self.render("finishes", engine_key=MODEL_KEY)
        process = self.worker.process
        self.assertIs(self.cancelled("finishes", [1]), process)
        self.assertIs(self.cancelled("finishes", prepare=Mock(side_effect=Interrupted)), process)
        self.assertEqual(self.worker.engine_key, MODEL_KEY)


    def test_a_model_file_replaced_under_its_name_restarts_the_worker(self):
        base, lora, other = (self.root / name for name in ("base.safetensors", "my:lora.safetensors", "other.safetensors"))
        if os.name == "nt":
            lora = self.root / "my.safetensors.d" / "lora.SAFETENSORS"
            lora.parent.mkdir()
        for path in (base, lora, other):
            path.write_bytes(b"first")

        def key(*loras):
            options = (f"checkpoint={base}", "lora=none", *(f"lora={path}:0.5:fold" for path in loras))
            return residency.EngineKey("generation", options, ())

        def job(engine_key, behaviour="finishes", *args):
            run = self.cancelled if args else self.render
            run(behaviour, *args, engine_key=engine_key)
            return self.worker.process

        process = job(key(lora))
        self.assertIs(job(key(lora)), process)
        self.assertIs(job(key(lora, other)), process)
        self.assertIs(job(key()), process)
        self.assertEqual(self.worker.stats["closes"], 0)

        def replaced(path):
            nonlocal process
            old, process = process, job(key(lora))
            self.assertIsNot(process, old, path)
            self.assertEqual(self.worker.stats["last_close"]["reason"], "a model file was replaced")
            self.assertIs(job(key(lora)), process)

        lora.write_bytes(b"second")
        replaced(lora)
        os.utime(base, ns=(1, 1))
        replaced(base)
        # Only the first process has loaded this file.
        other.write_bytes(b"second")
        self.assertIs(job(key(lora, other)), process)
        # A cancelled job may have loaded the file already.
        lora.write_bytes(b"third!")
        self.assertIsNot(job(key(lora), "stops when cancelled", [2]), process)
        process = self.worker.process
        lora.write_bytes(b"the fourth")
        self.assertIsNot(job(key(lora)), process)
        # Tela may have read the old file when it is replaced right after the job was sent.
        send = self.worker._send
        with patch.object(self.worker, "_send", lambda *a, **k: (send(*a, **k), lora.write_bytes(b"while Tela renders"))):
            process = job(key(lora))
        replaced(lora)
        # Tela reports a missing file itself.
        process = self.worker.process
        other.unlink()
        self.assertIs(job(key(other)), process)

    def test_model_files_are_found_in_every_option_format(self):
        for name in ("model.safetensors", "model.sft", "my.sft.safetensors"):
            path = self.root / name
            path.write_bytes(b"weights")
            stat = path.stat()
            for option in ("checkpoint={}", "lora={}:0.8:branch", "latent-upscaler={}:denoise=0.3:steps=2", "plato-key={}"):
                with self.subTest(option.format(name)):
                    self.assertEqual(residency.model_file_stamps((option.format(path),)),
                                     {str(path): (stat.st_size, stat.st_mtime_ns)})
        self.assertEqual(residency.model_file_stamps(
            ("lora=none", f"tokenizer={self.root}", "knots=1,0.5,0", "live-preview", f"lora={self.root / 'gone.safetensors'}:1:fold")), {})


def fake_process(pid):
    process = Mock(pid=pid)
    process.poll.return_value = None
    return process


class PressureStatisticsTest(unittest.TestCase):
    def idle_worker(self, pid=23):
        worker = residency.ResidentWorker("cuda:0")
        worker.process = fake_process(pid)
        worker._send = Mock()
        worker._wait = Mock()
        worker.job_close = None
        worker.directory = Mock()
        return worker

    def test_small_shortfall_still_parks_the_worker(self):
        # 0.24.8 parked for any real shortfall. A request floor would leave a third-party node that asks
        # for 300 MiB unserved while the worker keeps several GiB, so there is none.
        self.assertFalse(hasattr(residency, "PRESSURE_FLOOR"))
        worker = self.idle_worker()
        worker._close = Mock()
        with self.assertLogs(residency.__name__, level="INFO") as logs:
            worker.release_for_pressure(Mock(side_effect=[100 << 20, 1 << 30]), 300 << 20)
        worker._send.assert_called_once_with("park")
        self.assertIn("retaining worker", logs.output[-1])
        self.assertEqual((worker.stats["parks"], worker.stats["closes"]), (1, 0))
        self.assertNotIn("ignored", worker.stats)
        self.assertEqual(worker.stats["last_yield"]["action"], "parked")
        self.assertEqual(worker.stats["last_yield"]["reason"], "0.3 GiB requested, 0.1 GiB free")
        self.assertFalse(worker.busy)
        # Enough free memory never counts as an event, whatever the request size.
        worker.release_for_pressure(lambda: 1 << 30, 300 << 20)
        self.assertEqual(worker.stats["parks"], 1)
        worker._send.assert_called_once()
        # Still short after the park closes; an explicit unload skips the VRAM check entirely.
        worker.release_for_pressure(Mock(side_effect=[0, 100 << 20]), 300 << 20)
        worker._close.assert_called_once_with("still short after park")
        worker.release_for_pressure(lambda: self.fail("unexpected VRAM check"), 1, close=True)
        worker._close.assert_called_with("ComfyUI asked to unload all models")

    def test_statistics_follow_parks_closes_and_reasons(self):
        backend = load_plugin_module("backend")
        worker = self.idle_worker()
        with patch.object(backend, "_terminate_process_tree") as terminate:
            # Parking leaves enough room: the worker survives and the event is recorded.
            worker.release_for_pressure(Mock(side_effect=[1 << 30, 4 << 30]), 3 << 30)
            self.assertEqual((worker.stats["parks"], worker.stats["closes"]), (1, 0))
            last = worker.stats["last_yield"]
            self.assertEqual((last["action"], last["reason"]), ("parked", "3.0 GiB requested, 1.0 GiB free"))
            self.assertIsInstance(last["seconds"], float)
            self.assertIsNotNone(worker.process)
            # Still short after the park: closed, and the close names the cause.
            worker.release_for_pressure(Mock(side_effect=[1 << 30, 2 << 30]), 3 << 30)
            self.assertEqual((worker.stats["parks"], worker.stats["closes"]), (2, 1))
            self.assertEqual(worker.stats["last_yield"]["action"], "closed")
            self.assertEqual(worker.stats["last_close"]["reason"], "still short after park")
            self.assertIsNone(worker.process)
            terminate.assert_called_once()
            # A park that times out closes the worker with the failure as the reason.
            worker.process = fake_process(24)
            worker._wait = Mock(side_effect=TimeoutError("park timeout"))
            with self.assertLogs(residency.__name__, level="WARNING"):
                worker.release_for_pressure(lambda: 0, 3 << 30)
            self.assertEqual((worker.stats["parks"], worker.stats["closes"]), (2, 2))
            self.assertEqual(worker.stats["last_yield"]["action"], "closed")
            self.assertEqual(worker.stats["last_yield"]["reason"], "park timed out after 15.0 s")
            self.assertEqual(worker.stats["last_close"]["reason"], "park timed out after 15.0 s")
            # Any other failure keeps Tela's message as the reason.
            worker.process = fake_process(25)
            worker._wait = Mock(side_effect=RuntimeError("Tela worker exited with status 1."))
            with self.assertLogs(residency.__name__, level="WARNING"):
                worker.release_for_pressure(lambda: 0, 3 << 30)
            self.assertEqual(worker.stats["last_yield"]["reason"], "park failed: Tela worker exited with status 1.")
            self.assertEqual(worker.stats["last_close"]["reason"], "park failed")
            # Policy and explicit releases are closes with their own reasons.
            worker.process = fake_process(26)
            worker.request_stop("Release After Run")
            self.assertEqual(worker.stats["closes"], 4)
            self.assertEqual(worker.stats["last_close"]["reason"], "Release After Run")
            self.assertFalse(worker.busy or worker.pending_stop)
            self.assertEqual(worker.stop_reason, "Release After Run")

    def test_worker_statistics_line_for_check_runtime(self):
        with patch.object(residency, "_workers", {}):
            self.assertEqual(residency.worker_statistics(), [])
            self.assertEqual(residency.describe_worker_statistics(),
                             "Resident workers: none started in this ComfyUI session.")
        worker = residency.ResidentWorker("cuda:0")
        worker.process = fake_process(7)
        worker.stats.update(parks=3, closes=1, last_close={"reason": "Release After Run", "at": 900.0},
                            last_yield={"action": "parked", "reason": "3.1 GiB requested, 1.2 GiB free",
                                        "seconds": 0.82, "at": 1000.0})
        other = residency.ResidentWorker("cuda:1")
        with patch.object(residency, "_workers", {"cuda:1": other, "cuda:0": worker}):
            report = residency.worker_statistics()
            self.assertEqual([item["device"] for item in report], ["cuda:0", "cuda:1"])
            self.assertEqual([item["running"] for item in report], [True, False])
            self.assertEqual(report[1]["parks"], 0)
            self.assertEqual(set(report[0]), {"device", "running", "parks", "closes", "last_yield", "last_close"})
            line = residency.describe_worker_statistics(now=1240.0)
        self.assertEqual(line, "Resident workers: cuda:0 running · 3 parks · 1 close"
                               " · last: parked in 0.8 s (3.1 GiB requested, 1.2 GiB free) 4 min ago"
                               " · last close: Release After Run; cuda:1 stopped · 0 parks · 0 closes")
        worker.stats["last_yield"] = {"action": "closed", "reason": "park timed out after 15.0 s", "seconds": 15.2,
                                      "at": 1230.0}
        with patch.object(residency, "_workers", {"cuda:0": worker}):
            self.assertIn("last: closed after 15.2 s (park timed out after 15.0 s) 10 s ago",
                          residency.describe_worker_statistics(now=1240.0))

    def test_resident_handoff_receives_the_job_budget_and_switch(self):
        backend = load_plugin_module("backend")
        manager = Mock()
        device = Mock(type="cuda", index=0)
        manager.get_torch_device.return_value = device
        worker = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            executable, library = Path(tmp) / "tela.exe", Path(tmp) / "tela.dll"
            executable.write_bytes(b"x")
            library.write_bytes(b"x")
            with (patch.object(residency, "_memory_hook_active", True),
                  patch.object(residency, "_workers", {device: worker}),
                  patch.object(backend, "manual_runtime_identity", return_value=("0.5.25", 5)),
                  patch.object(backend, "tela_subprocess_env", return_value={}),
                  patch.object(backend, "prepare_vram_for_subprocess") as prepare):
                self.assertTrue(residency.try_resident_task(executable, library, "config", "output", manager, "video",
                                                            vram_budget="8gb", keep_comfy_models=True))
                worker.run.call_args.kwargs["prepare"]()
                prepare.assert_called_once_with(manager, device=device, vram_budget="8gb", keep_comfy_models=True,
                                                resident_warm=False)
                # The worker reports a warm engine through the same hook.
                worker.run.call_args.kwargs["prepare"](resident_warm=True)
                prepare.assert_called_with(manager, device=device, vram_budget="8gb", keep_comfy_models=True,
                                           resident_warm=True)
                # An unreadable job configuration leaves the warm-worker key unknown.
                self.assertIsNone(worker.run.call_args.kwargs["engine_key"])
                # Callers without a budget still hand over the whole GPU.
                prepare.reset_mock()
                self.assertTrue(residency.try_resident_task(executable, library, "config", "output", manager, "video"))
                worker.run.call_args.kwargs["prepare"]()
                prepare.assert_called_once_with(manager, device=device, vram_budget=None, keep_comfy_models=False,
                                                resident_warm=False)

    def test_runtime_settings_switch_reaches_both_sampler_stages_and_cli_renders(self):
        v2 = load_plugin_module("sampler_v2")
        sampler = load_plugin_module("sampler_node")
        media = load_plugin_module("cli_media")
        settings = v2.TelaRuntimeSettingsV2.execute
        self.assertNotIn("keep_comfy_models", settings(vram_budget="auto").args[0])
        self.assertIs(settings(keep_comfy_models=False).args[0]["keep_comfy_models"], False)
        options = settings(keep_comfy_models=True).args[0]
        self.assertIs(options["keep_comfy_models"], True)
        self.assertIs(settings(options=options, vram_budget="8gb").args[0]["keep_comfy_models"], True)
        with self.assertRaisesRegex(ValueError, "Keep ComfyUI Models must be true or false"):
            settings(keep_comfy_models="yes")
        model = v2.TelaH3Models.execute("base", "text", "video", "audio").args[0]
        latent = {"samples": torch.zeros((1, 24, 7, 12, 20))}
        with (patch.object(sampler, "encode_conditions", return_value=([], None)),
              patch.object(sampler, "generate_latent", return_value=({}, {}, None)) as gen,
              patch.object(sampler, "refine_latent", return_value={}) as replay,
              patch.object(sampler, "sampler_outputs")):
            for start, fn in (("empty latent", gen), ("input latent", replay)):
                v2.TelaFL2VASamplerV2.execute(model, "prompt", latent, options=options, start_from=start)
                self.assertIs(fn.call_args.kwargs["keep_comfy_models"], True)
                v2.TelaFL2VASamplerV2.execute(model, "prompt", latent, start_from=start)
                self.assertIs(fn.call_args.kwargs["keep_comfy_models"], False)
        self.assertTrue(media.keep_comfy_models(options))
        for chain in ({}, None, {"keep_comfy_models": 1}, {"keep_comfy_models": "true"}):
            self.assertFalse(media.keep_comfy_models(chain))
        with (patch.object(media, "find_executable", return_value=Path("tela.exe")),
              patch.object(media, "prepare_vram_for_subprocess") as prepare,
              patch.object(media, "run_output_process"),
              patch.object(media, "tela_subprocess_env", return_value={})):
            media.run_cli(Path("task"), ["--vram-budget", "8gb"], "out.png", vram_budget="8gb", keep_comfy_models=True)
            prepare.assert_called_once_with(media.model_management, vram_budget="8gb", keep_comfy_models=True)
            prepare.reset_mock()
            media.run_cli(Path("task"), [], "out.png")
            prepare.assert_called_once_with(media.model_management, vram_budget=None, keep_comfy_models=False)


class ResidencyPolicyTest(unittest.TestCase):
    def idle_worker(self, pid=23):
        worker = residency.ResidentWorker("cuda:0")
        worker.process = fake_process(pid)
        worker._send = Mock()
        worker._wait = Mock()
        worker.job_close = None
        worker.directory = Mock()
        return worker

    def test_engine_configuration_key_mirrors_the_worker_options_without_per_render_inputs(self):
        latent_worker = load_plugin_module("latent_worker")
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "job.json"
            still = dict(library="tela.dll", image_options=["checkpoint=h3-image", "vram-budget=8gb"], prompt="a",
                         seed=1, width=64, height=32, frames=1, references=[])
            config.write_text(json.dumps(still), encoding="utf-8")
            still_key = residency.EngineKey("still", ("checkpoint=h3-image", "vram-budget=8gb", "preview=off"),
                                            ("checkpoint=h3-image", "vram-budget=8gb"))
            self.assertEqual(residency.engine_configuration_key(config, 5), still_key)
            # Prompt, seed and pictures are native inputs: the next still of the same model compares equal.
            config.write_text(json.dumps(dict(still, prompt="b", seed=2, references=["ref.png"])), encoding="utf-8")
            self.assertEqual(residency.engine_configuration_key(config, 5), still_key)
            # Generation mirrors generation_options() minus per-render files and frame locks.
            job = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio", tokenizer="tok",
                       vram_budget="8gb", sampler="euler", knots="1,0", loras=["style:1:fold"], first_frame="first.png",
                       pins=[None, 0], refmods=["F:/packs/hero.safetensors"], frames=73, width=320, height=512, seed=3,
                       prompt="x", references=[])
            config.write_text(json.dumps(job), encoding="utf-8")
            key = residency.engine_configuration_key(config, 5)
            dropped = ("first-frame", "pins", "refmod")
            self.assertEqual(key.kind, "generation")
            self.assertEqual(key.full, tuple(option for option in latent_worker.generation_options(job, 5)
                                             if option.partition("=")[0] not in dropped))
            self.assertIn("checkpoint=h3", key.full)
            self.assertIn("lora=style:1:fold", key.full)
            self.assertFalse(any(option.startswith(("first-frame=", "pins=", "refmod=")) for option in key.full))
            # The weights subset drops the lora=none clearing entry and every option Tela keeps the DiT across.
            self.assertEqual(key.weights, ("checkpoint=h3", "vram-budget=8gb", "lora=style:1:fold"))
            config.write_text(json.dumps(dict(job, first_frame="other.png", pins=[0, None], seed=9)), encoding="utf-8")
            self.assertEqual(residency.engine_configuration_key(config, 5), key)
            for change in (dict(checkpoint="h3-fast"), dict(loras=[]), dict(vram_budget="12gb"),
                           dict(host_options={"ram-budget": "32gb", "refiner-residency": "host"}), dict(vae_tileshare=True)):
                config.write_text(json.dumps(dict(job, **change)), encoding="utf-8")
                changed = residency.engine_configuration_key(config, 5)
                self.assertNotEqual(changed.full, key.full)
                self.assertNotEqual(changed.weights, key.weights)
            # Codec and sampling changes alter the engine options but not the weights Tela keeps loaded.
            config.write_text(json.dumps(dict(job, text_encoder="other-text", sampler="lcm", audio_mode="none",
                                              host_options={"preload-codecs": "off", "gpu-limit": "60"})),
                              encoding="utf-8")
            changed = residency.engine_configuration_key(config, 5)
            self.assertNotEqual(changed.full, key.full)
            self.assertEqual(changed.weights, key.weights)
            # Reblock Reuse changes only the attention plan: a warm worker keeps its DiT.
            config.write_text(json.dumps(dict(job, window_settings=dict(reblock_reuse="off"))), encoding="utf-8")
            reblocked = residency.engine_configuration_key(config, 5)
            self.assertIn("spark-reblock-reuse=off", reblocked.full)
            self.assertEqual(reblocked.weights, key.weights)
            # Replay forwards the request options; unreadable configurations are unknown, never an error.
            config.write_text(json.dumps(dict(library="tela.dll", request="request.safetensors",
                                              options=["checkpoint=h3", "audio=none"], latent_shape=[24, 12, 32, 20])),
                              encoding="utf-8")
            self.assertEqual(residency.engine_configuration_key(config, 5),
                             residency.EngineKey("replay", ("checkpoint=h3", "audio=none"), ("checkpoint=h3",)))
            self.assertIsNone(residency.engine_configuration_key(Path(tmp) / "missing.json", 5))
            config.write_text("{", encoding="utf-8")
            self.assertIsNone(residency.engine_configuration_key(config, 5))
            config.write_text(json.dumps(dict(library="tela.dll", request="request.safetensors", options=[7])),
                              encoding="utf-8")
            self.assertIsNone(residency.engine_configuration_key(config, 5))

    def test_weights_key_keeps_lora_order_and_drops_only_the_clearing_entry(self):
        # The names come from needs_weight_reload() in Tela's models/h3/pipeline.cpp, spelled as the plugin emits them.
        self.assertEqual(residency.WEIGHT_OPTIONS,
                         {"checkpoint", "lora", "vram-budget", "ram-budget", "refiner-residency", "spill-dir", "quant"})
        self.assertEqual(residency.LORA_RESET, "lora=none")
        options = ("quant=vae-video-dec=int8", "checkpoint=h3", "text-encoder=text", "vram-budget=8gb", "sampler=euler",
                   "ram-budget=32gb", "refiner-residency=host", "audio=none", "preview=off", "lora=none",
                   "spill-dir=D:/spill", "lora=b:1:branch", "lora=a:0.5:fold", "lora=none-of-the-above:1:fold")
        self.assertEqual(residency.weights_key(options),
                         ("checkpoint=h3", "quant=vae-video-dec=int8", "ram-budget=32gb", "refiner-residency=host",
                          "spill-dir=D:/spill", "vram-budget=8gb",
                          "lora=b:1:branch", "lora=a:0.5:fold", "lora=none-of-the-above:1:fold"))
        # Scalar options compare by name, LoRA stacks by position: a reordered stack is another set of weights.
        swapped = (*options[:11], "lora=a:0.5:fold", "lora=b:1:branch", options[13])
        self.assertNotEqual(residency.weights_key(swapped), residency.weights_key(options))
        self.assertEqual(residency.weights_key(("lora=none", "audio=none", "first-frame=a.png")), ())

    def test_refine_pass_is_warm_on_the_generation_weights_and_nothing_after_it_is(self):
        backend = load_plugin_module("backend")
        latent_node = load_plugin_module("latent_node")
        refine_node = load_plugin_module("refine_node")
        image_node = load_plugin_module("image_node")
        keys = {}

        def capture(name):
            def resident(_executable, _library, config, output, *_args, **_kwargs):
                keys[name] = residency.engine_configuration_key(config, 5)
                if name == "generation":
                    np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                             audio=np.zeros((3200, 2), dtype=np.float32), audio_rate=np.int64(32000),
                             frames=np.zeros((1, 8, 8, 3), dtype=np.uint8))
                return True
            return resident

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            executable = root / "runtime" / "bin" / "tela.exe"
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"exe")
            if sys.platform == "win32":
                library = executable.with_name("h3.dll")
            else:
                library = executable.parent.parent / "lib" / "libh3.so"
                library.parent.mkdir()
            library.write_bytes(b"library")
            tokenizer = root / "runtime" / "assets" / "qwen2-tokenizer"
            tokenizer.mkdir(parents=True)
            (tokenizer / "vocab.json").write_text("{}", encoding="utf-8")
            checkpoint = (root / "models" / "h3-int8.safetensors").resolve()
            loras = (backend.LoRA(root / "loras" / "tao.safetensors", 0.75, "fold"),
                     backend.LoRA(root / "loras" / "style.safetensors", -2, "branch"))
            host_options = {"ram-budget": "32gb"}
            # Stage 1 of sampler_node.sample_h3(): latent_node.generate_latent() writes render.json.
            with (patch.object(latent_node, "find_executable", return_value=executable),
                  patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(root / "temp")),
                  patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(checkpoint)),
                  patch.object(latent_node, "resolve_weight",
                               side_effect=lambda category, _selection, _default: root / "models" / f"{category}.safetensors"),
                  patch.object(latent_node, "try_resident_task", side_effect=capture("generation"))):
                latent_node.generate_latent("h3-int8.safetensors", "prompt", (320, 512, 39), 1, "8gb", "euler", "1,0",
                                            loras, [], None, None, host_options=host_options, keep_comfy_models=True)
            # Stage 2: refine_node._replay_request() writes replay.json for the same checkpoint, LoRAs and budget;
            # then the variants a user could switch to: another budget, another LoRA strength, one LoRA fewer.
            work = root / "refine"
            work.mkdir()
            video = torch.zeros((1, 24, 12, 2, 2))
            with (patch.object(refine_node, "find_executable", return_value=executable),
                  patch.object(refine_node, "find_h3_library", return_value=library),
                  patch.object(refine_node, "manual_runtime_identity", return_value=("0.5.25", 5)),
                  patch.object(refine_node.folder_paths, "get_full_path_or_raise", return_value=str(checkpoint)),
                  patch.object(refine_node, "allocate_comfy_task_directory", return_value=work),
                  patch.object(refine_node, "save_file"),
                  patch.object(refine_node, "load_file", side_effect=lambda _path: {"video": video[0]})):
                variants = (("replay", "8gb", loras), ("other budget", "12gb", loras),
                            ("other strength", "8gb", (loras[0], backend.LoRA(loras[1].path, -1.5, "branch"))),
                            ("one lora", "8gb", loras[:1]))
                for name, budget, stack in variants:
                    with patch.object(refine_node, "try_resident_task", side_effect=capture(name)):
                        refine_node._replay_request({}, video, None, "h3-int8.safetensors", stack, "euler", budget, None,
                                                    refine_node.AUTOMATIC, 0, host_options=host_options,
                                                    keep_comfy_models=True)
            # An H3 Image still on the same checkpoint from image_node.still_job(), and a legacy Pika job.
            still = image_node.still_job(library, tokenizer, {}, [], "a cat", 1024, 768, 7,
                                         dict(checkpoint=checkpoint, text_encoder=root / "models" / "text.safetensors",
                                              image_vae=root / "models" / "image-vae.safetensors", steps=0, sampler="lcm",
                                              vram_budget="8gb", extra_loras=loras), progress_file=root / "progress.json")
            config = root / "job.json"
            config.write_text(json.dumps(still), encoding="utf-8")
            keys["still"] = residency.engine_configuration_key(config, 5)
            legacy = dict(library=str(library), checkpoint=str(checkpoint), text_encoder="text", video_vae="video",
                          audio_vae="audio", tokenizer=str(tokenizer), vram_budget="8gb", lora=str(loras[0].path),
                          frames=39, width=320, height=512, seed=1, prompt="x", references=[])
            config.write_text(json.dumps(legacy), encoding="utf-8")
            keys["pika"] = residency.engine_configuration_key(config, 5)

        generation, replay = keys["generation"], keys["replay"]
        self.assertEqual([key.kind for key in keys.values()],
                         ["generation", "replay", "replay", "replay", "replay", "still", "pika"])
        # Both builders spell the shared options identically, lora= entries included, while the full option
        # lists differ (text-encoder, VAEs, sampler and knots against audio=none, preload-codecs=off ...).
        self.assertNotEqual(generation.full, replay.full)
        expected = (f"checkpoint={checkpoint}", "ram-budget=32gb", "vram-budget=8gb",
                    "lora=" + loras[0].argument(), "lora=" + loras[1].argument())
        self.assertEqual(generation.weights, expected)
        self.assertEqual(replay.weights, expected)
        self.assertEqual([option for option in generation.full if option.startswith("lora=")],
                         ["lora=none", *expected[3:]])
        self.assertEqual([option for option in replay.full if option.startswith("lora=")], ["lora=none", *expected[3:]])
        for name in ("other budget", "other strength", "one lora", "still", "pika"):
            self.assertNotEqual(keys[name].weights, expected, name)

        worker = self.idle_worker()
        # Generation, then its refine pass: warm. Any other job after the generation: cold.
        worker.engine_key = generation
        self.assertTrue(worker.is_warm(generation))
        self.assertTrue(worker.is_warm(replay))
        for name in ("other budget", "other strength", "one lora", "still", "pika"):
            with self.subTest(after="generation", job=name):
                self.assertFalse(worker.is_warm(keys[name]))
        # The same refine pass again: warm. A generation or still after the refine pass: cold.
        worker.engine_key = replay
        self.assertTrue(worker.is_warm(replay))
        self.assertFalse(worker.is_warm(generation))
        self.assertFalse(worker.is_warm(keys["still"]))
        self.assertFalse(worker.is_warm(keys["other budget"]))
        # A parked engine is cold for every job until a render completes.
        worker.engine_key = generation
        worker.released = True
        self.assertFalse(worker.is_warm(replay))
        self.assertFalse(worker.is_warm(generation))
        # With One Shot on, Tela may have dropped the weights for the last decode: cold for the same job too.
        worker.released = False
        for mode, warm in (("off", True), ("on", False)):
            worker.engine_key = generation._replace(full=(*generation.full, f"one-shot={mode}"))
            self.assertIs(worker.is_warm(worker.engine_key), warm)
            self.assertIs(worker.is_warm(replay), warm)

    def test_budgeted_handoff_parks_a_real_idle_worker_and_full_unload_closes_it(self):
        backend = load_plugin_module("backend")
        gpu = Mock(type="cuda", index=0)
        calls = []

        class Manager:
            def free_memory(self, memory_required, device):
                calls.append((memory_required, device))

            def get_torch_device(self):
                return gpu

            def loaded_models(self):
                return [object()]

            def unload_all_models(self):
                self.free_memory(1e30, gpu)

            def soft_empty_cache(self):
                pass

            def throw_exception_if_processing_interrupted(self):
                pass

        manager = Manager()
        manager.get_free_memory = Mock(side_effect=[1 << 30, 12 << 30])
        worker = self.idle_worker()
        with (patch.object(residency, "_memory_hook_active", False), patch.object(residency, "_workers", {gpu: worker}),
              patch.object(backend, "_terminate_process_tree") as terminate):
            residency.install_memory_hook(manager)
            self.assertTrue(residency._memory_hook_active)
            # Keep ComfyUI Models with an explicit budget: ComfyUI frees 10 GiB, is still short, so the idle
            # worker parks and survives.
            backend.prepare_vram_for_subprocess(manager, vram_budget="8gb", keep_comfy_models=True)
            self.assertEqual(calls, [(8 * 2**30 + backend.VRAM_BUDGET_HEADROOM, gpu)])
            worker._send.assert_called_once_with("park")
            self.assertEqual((worker.stats["parks"], worker.stats["closes"]), (1, 0))
            self.assertIsNotNone(worker.process)
            self.assertTrue(worker.released)
            terminate.assert_not_called()
            # The switch off is the previous full unload, which closes the idle worker.
            backend.prepare_vram_for_subprocess(manager, vram_budget="8gb")
            self.assertEqual(calls[-1], (1e30, gpu))
            self.assertIsNone(worker.process)
            self.assertEqual(worker.stats["last_close"]["reason"], "ComfyUI asked to unload all models")
            self.assertEqual(manager.get_free_memory.call_count, 2)

    def test_release_after_run_never_starts_a_worker_and_automatic_creates_one(self):
        backend = load_plugin_module("backend")
        manager = Mock()
        device = Mock(type="cuda", index=0)
        manager.get_torch_device.return_value = device
        with tempfile.TemporaryDirectory() as tmp:
            executable, library = Path(tmp) / "tela.exe", Path(tmp) / "tela.dll"
            executable.write_bytes(b"x")
            library.write_bytes(b"x")
            workers = {}
            with (patch.object(residency, "_memory_hook_active", True),
                  patch.object(residency, "_workers", workers),
                  patch.object(backend, "manual_runtime_identity", return_value=("0.5.25", 5)) as identity,
                  patch.object(backend, "tela_subprocess_env", return_value={}),
                  patch.object(residency.ResidentWorker, "run") as run):
                self.assertFalse(residency.try_resident_task(executable, library, "config", "output", manager, "video",
                                                             residency_policy="Release After Run"))
                self.assertEqual(workers, {})
                run.assert_not_called()
                self.assertTrue(residency.try_resident_task(executable, library, "config", "output", manager, "video"))
                self.assertIsInstance(workers[device], residency.ResidentWorker)
                self.assertIs(run.call_args.kwargs["release"], False)
                self.assertIs(run.call_args.kwargs["cancellable"], True)
                # An existing worker still serves a Release After Run job, then closes.
                self.assertTrue(residency.try_resident_task(executable, library, "config", "output", manager, "video",
                                                            residency_policy="Release After Run"))
                self.assertIs(run.call_args.kwargs["release"], True)
                self.assertIs(run.call_args.kwargs["cancellable"], False)
                self.assertEqual(run.call_count, 2)
                for version, cancellable in (("0.5.19", False), ("0.5.20", False), ("0.5.22", True), ("0.5.26", True)):
                    identity.return_value = version, 5
                    self.assertTrue(residency.try_resident_task(executable, library, "config", "output", manager, "video"))
                    self.assertIs(run.call_args.kwargs["cancellable"], cancellable, version)
                self.assertEqual(list(workers), [device])
