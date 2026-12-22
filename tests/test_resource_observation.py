"""Free VRAM and host RAM observed while Tela runs, per progress stage, and the window plan check."""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from _comfy_stubs import load_plugin_module

backend = load_plugin_module("backend")
GIB = 2**30


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def probe_sequence(*values):
    """A probe that yields the given (vram, ram) pairs in turn and then repeats the last one."""
    values = list(values)

    def probe(_device=None):
        if len(values) > 1:
            return values.pop(0)
        return values[0]

    return probe


class ProgressStageTest(unittest.TestCase):
    def test_stage_comes_from_the_progress_file_and_defaults_to_render(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "progress.json"
            self.assertEqual(backend.progress_stage(path), "render")
            path.write_text(json.dumps({"value": 1, "max": 6}), encoding="utf-8")
            self.assertEqual(backend.progress_stage(path), "render")
            path.write_text(json.dumps({"value": 2, "max": 6, "stage": "sample"}), encoding="utf-8")
            self.assertEqual(backend.progress_stage(path), "sample")
            path.write_text("{partial", encoding="utf-8")
            self.assertEqual(backend.progress_stage(path), "render")
            path.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(backend.progress_stage(path), "render")
        self.assertEqual(backend.progress_stage(None), "render")

    def test_worker_writes_the_stage_name_with_each_progress_report(self):
        worker = load_plugin_module("latent_worker")
        self.assertEqual([worker.progress_stage_name(stage) for stage in range(9)],
                         ["encode", "encode", "sample", "sample", "sample", "decode", "decode", "done", "calibrate"])
        self.assertEqual(worker.progress_stage_name(42), "stage42")
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "progress.json"
            self.assertTrue(worker.write_progress(path, (3, 12), "decode"))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"value": 3, "max": 12, "stage": "decode"})
            self.assertTrue(worker.write_progress(path, (4, 12)))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"value": 4, "max": 12})


class ResourceSamplerTest(unittest.TestCase):
    def setUp(self):
        backend._resource_history.clear()

    def test_minima_are_kept_per_stage_and_the_probe_is_rate_limited(self):
        clock = FakeClock()
        sampler = backend.ResourceSampler("cuda:0", probe=probe_sequence((10 * GIB, 20 * GIB), (6 * GIB, 19 * GIB),
                                                                           (8 * GIB, 9 * GIB), (7 * GIB, 30 * GIB)),
                                          clock=clock)
        with tempfile.TemporaryDirectory() as folder:
            progress = pathlib.Path(folder) / "progress.json"
            self.assertTrue(sampler.sample(progress))
            self.assertFalse(sampler.sample(progress), "a second poll inside the interval reads nothing")
            clock.now += 0.5
            progress.write_text(json.dumps({"value": 1, "max": 4, "stage": "sample"}), encoding="utf-8")
            self.assertTrue(sampler.sample(progress))
            clock.now += 0.5
            self.assertTrue(sampler.sample(progress))
            clock.now += 0.5
            progress.write_text(json.dumps({"value": 4, "max": 4, "stage": "decode"}), encoding="utf-8")
            self.assertTrue(sampler.sample(progress))
        self.assertEqual(sampler.minima, {
            "render": {"vram_free_min": 10 * GIB, "ram_free_min": 20 * GIB},
            "sample": {"vram_free_min": 6 * GIB, "ram_free_min": 9 * GIB},
            "decode": {"vram_free_min": 7 * GIB, "ram_free_min": 30 * GIB},
        })
        clock.now += 2.0
        with self.assertLogs(backend.logger, level="INFO") as records:
            record = sampler.finish("a native H3 latent")
        self.assertEqual((record["vram_free_min"], record["vram_min_stage"]), (6 * GIB, "sample"))
        self.assertEqual((record["ram_free_min"], record["ram_min_stage"]), (9 * GIB, "sample"))
        self.assertEqual((record["samples"], record["seconds"], record["tela_peak_vram_gib"]), (4, 3.5, None))
        self.assertIn("Resource minima for a native H3 latent: VRAM free 6.0 GiB (sample) · host RAM free 9.0 GiB (sample)",
                      records.output[0])
        self.assertEqual(backend.resource_history(), [record])

    def test_a_probe_without_answers_is_given_up_and_leaves_no_record(self):
        sampler = backend.ResourceSampler(probe=lambda _device: (None, None), clock=FakeClock())
        for _ in range(5):
            self.assertFalse(sampler.sample(None, force=True))
        self.assertEqual(sampler.empty_probes, 3)
        self.assertIsNone(sampler.finish("a clip"))
        self.assertEqual(backend.resource_history(), [])
        # Half an answer still counts: a CPU-only host reports RAM alone.
        sampler = backend.ResourceSampler(probe=lambda _device: (None, 5 * GIB), clock=FakeClock())
        self.assertTrue(sampler.sample(None))
        record = sampler.finish("a still")
        self.assertEqual((record["vram_free_min"], record["vram_min_stage"], record["ram_free_min"]), (None, None, 5 * GIB))
        self.assertEqual(backend.describe_resource_record(record), "host RAM free 5.0 GiB (render)")

    def test_the_default_probe_never_raises(self):
        vram, ram = backend.default_resource_probe()
        self.assertTrue(vram is None or isinstance(vram, int))
        self.assertTrue(ram is None or isinstance(ram, int))
        self.assertEqual(backend.default_resource_probe(Mock(type="cpu"))[0], None)

    def test_telas_own_peak_vram_is_read_from_the_log(self):
        with tempfile.TemporaryDirectory() as folder:
            log = pathlib.Path(folder) / "tela.log"
            log.write_text("[tela:perf] dit text_evictions=0 peak_vram=7.25GiB\n"
                           "stages sample_ms=10\n[tela:perf] decode peak_vram=9.87GiB heap=ok\n", encoding="utf-8")
            self.assertEqual(backend.tela_peak_vram(log), 9.87)
            log.write_text("stages sample_ms=10\n", encoding="utf-8")
            self.assertIsNone(backend.tela_peak_vram(log))
            self.assertIsNone(backend.tela_peak_vram(log.with_name("missing.log")))
            sampler = backend.ResourceSampler(probe=lambda _device: (3 * GIB, None), clock=FakeClock())
            sampler.sample(None)
            log.write_text("[tela:perf] decode peak_vram=9.87GiB\n", encoding="utf-8")
            record = sampler.finish("a clip", log)
            self.assertEqual(backend.describe_resource_record(record), "VRAM free 3.0 GiB (render) · Tela peak VRAM 9.9 GiB")

    def test_history_keeps_the_last_ten_renders_and_describes_the_newest_first(self):
        self.assertEqual(backend.describe_resource_history(), "Recent renders: no resource samples in this ComfyUI session.")
        for index in range(12):
            sampler = backend.ResourceSampler(probe=lambda _device, index=index: ((index + 1) * GIB, None), clock=FakeClock())
            sampler.sample(None)
            sampler.finish(f"render {index}")
        history = backend.resource_history()
        self.assertEqual([item["description"] for item in history], [f"render {index}" for index in range(2, 12)])
        self.assertEqual(backend.describe_resource_history(),
                         "Recent renders: render 11 · VRAM free 12.0 GiB (render); render 10 · VRAM free 11.0 GiB (render); "
                         "render 9 · VRAM free 10.0 GiB (render)")

    def test_subprocess_renders_are_sampled_while_they_run(self):
        samples = []

        def probe(_device):
            samples.append(1)
            return (4 * GIB - len(samples) * 2**20, 16 * GIB)

        with tempfile.TemporaryDirectory() as directory, patch.object(backend, "default_resource_probe", probe):
            root = pathlib.Path(directory)
            output = root / "result.bin"
            progress = root / "progress.json"
            script = ("import json, pathlib, sys, time; "
                      "pathlib.Path(sys.argv[1]).write_text(json.dumps({'value': 1, 'max': 4, 'stage': 'sample'})); "
                      "time.sleep(0.8); pathlib.Path(sys.argv[2]).write_bytes(b'ok')")
            with self.assertLogs(backend.logger, level="INFO") as records:
                backend.run_output_process([sys.executable, "-c", script, str(progress), str(output)], output, lambda: None,
                                           "a sampled output", progress_file=progress, on_progress=lambda *_: None)
        record = backend.resource_history()[-1]
        self.assertEqual(record["description"], "a sampled output")
        self.assertGreaterEqual(record["samples"], 1)
        self.assertEqual(record["ram_free_min"], 16 * GIB)
        self.assertEqual(record["vram_free_min"], 4 * GIB - len(samples) * 2**20)
        self.assertTrue(set(record["stages"]) <= {"render", "sample"})
        self.assertTrue(any("Resource minima for a sampled output" in line for line in records.output))

    def test_resident_worker_renders_are_sampled_and_recorded(self):
        residency = load_plugin_module("residency")
        worker = residency.ResidentWorker(Mock(index=0, type="cuda"))
        worker._send = Mock()
        worker._copy_log = Mock()

        def wait(update):
            for _ in range(3):
                update()

        worker._wait = Mock(side_effect=wait)

        def start(command, env, key):
            worker.process = Mock()
            worker.process.poll.return_value = None
            worker.key = key

        worker._start = Mock(side_effect=start)
        with tempfile.TemporaryDirectory() as tmp, patch.object(backend, "default_resource_probe", lambda _d: (5 * GIB, 7 * GIB)):
            output = pathlib.Path(tmp) / "render.npz"
            output.write_bytes(b"ok")
            with self.assertLogs(backend.logger, level="INFO"):
                worker.run([], "config", output, lambda: None, "a resident latent", key="same", env={},
                           prepare=lambda **_: None, release=False, progress_file=None, preview_file=None,
                           on_progress=None, on_media=None)
        record = backend.resource_history()[-1]
        self.assertEqual((record["description"], record["vram_free_min"], record["ram_free_min"]),
                         ("a resident latent", 5 * GIB, 7 * GIB))


class WindowPlanCheckTest(unittest.TestCase):
    def summary_output(self, text):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text(text, encoding="utf-8")
            with self.assertLogs(backend.logger, level="DEBUG") as records:
                backend._emit_tela_summary(log)
        return "\n".join(records.output)

    def test_a_single_pass_request_that_tela_windowed_is_reported(self):
        output = self.summary_output(
            "render_settings sampling=single-pass frames=243 size=512x320 budget=6gb window_frames=243\n"
            "context_window mode=auto total_t=73 (243f) W=22 (73f) S=15 O=7 windows=5 rope=local blend=pin "
            "seq_steps=0/6 carry=0(0f)\n")
        self.assertIn("WARNING:", output)
        self.assertIn("Context window plan differs from the request: 243-frame windows were requested, Tela planned "
                      "5 windows of 73 frames (auto). The single pass did not fit the VRAM budget", output)

    def test_manual_windows_that_tela_rounded_name_the_grid(self):
        output = self.summary_output(
            "render_settings sampling=manual-window frames=243 size=512x320 budget=auto window_frames=80\n"
            "context_window mode=explicit total_t=73 (243f) W=22 (73f) S=15 O=7 windows=5 rope=local blend=pin "
            "seq_steps=0/6 carry=0(0f)\n")
        self.assertIn("80-frame windows were requested, Tela planned 5 windows of 73 frames (explicit). "
                      "Tela rounds windows to its latent grid (17k+5 frames).", output)

    def test_matching_plans_and_automatic_sampling_stay_quiet(self):
        for text in (
            "render_settings sampling=manual-window frames=243 size=512x320 budget=auto window_frames=73\n"
            "context_window mode=explicit total_t=73 (243f) W=22 (73f) S=15 O=7 windows=5 rope=local blend=pin\n",
            "render_settings sampling=auto frames=243 size=512x320 budget=6gb\n"
            "context_window mode=auto total_t=73 (243f) W=22 (73f) S=15 O=7 windows=5 rope=local blend=pin\n",
            "render_settings sampling=single-pass frames=243 size=512x320 budget=auto window_frames=243\n"
            "stages sample_ms=10\n",
        ):
            with self.subTest(text=text[:60]):
                self.assertNotIn("Context window plan differs", self.summary_output(text))

    def test_the_worker_names_the_requested_window_in_its_settings_line(self):
        worker = load_plugin_module("latent_worker")
        from io import StringIO
        for job, expected in (
            (dict(force_single_pass=True, frames=243), " window_frames=243"),
            (dict(window_settings={"window_frames": 80}, frames=243), " window_frames=80"),
            (dict(frames=243), ""),
        ):
            with self.subTest(job=job), patch("sys.stderr", new_callable=StringIO) as err, \
                    patch.object(worker, "Path", side_effect=RuntimeError("stop after the settings line")):
                with self.assertRaises(RuntimeError):
                    worker.render(dict(job, width=512, height=320, vram_budget="auto", library="tela.dll"), "out.npz")
            line = next(line for line in err.getvalue().splitlines() if line.startswith("render_settings "))
            self.assertTrue(line.endswith(f"budget=auto{expected}"), line)


class CheckRuntimeTest(unittest.TestCase):
    def test_check_runtime_lists_recent_renders(self):
        node = load_plugin_module("runtime_node")
        residency = load_plugin_module("residency")
        from comfy import model_management
        gpu = dict(name="GPU", library="tela.dll", version="0.5.26", abi_version=5)
        backend._resource_history.clear()
        with (patch.object(node, "resolve_runtime", return_value=(pathlib.Path("tela.exe"), "PATH")),
              patch.object(node, "_verify_runtime_files"),
              patch.object(node, "probe_tela_runtime", return_value=gpu),
              patch.object(model_management, "get_torch_device", return_value=Mock(type="cuda")),
              patch.object(residency, "_workers", {}),
              patch.object(residency, "_memory_hook_active", True)):
            result = node.check_runtime_status()
            self.assertIn("Recent renders: no resource samples in this ComfyUI session.", result["status"].splitlines())
            self.assertEqual(result["resource_history"], [])
            sampler = backend.ResourceSampler(probe=lambda _d: (3 * GIB, 11 * GIB), clock=FakeClock())
            sampler.sample(None)
            sampler.finish("a native H3 latent")
            result = node.check_runtime_status()
            self.assertIn("Recent renders: a native H3 latent · VRAM free 3.0 GiB (render) · host RAM free 11.0 GiB (render)",
                          result["status"].splitlines())
            self.assertEqual(result["resource_history"][0]["vram_free_min"], 3 * GIB)
        backend._resource_history.clear()


if __name__ == "__main__":
    unittest.main()
