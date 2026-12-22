"""Tela warnings collected for Check Runtime and pushed to the ComfyUI page."""
import pathlib
import tempfile
import unittest
from unittest.mock import Mock, patch

from _comfy_stubs import load_plugin_module

backend = load_plugin_module("backend")

AUTO_WINDOW = ("tela: warning: context_window: auto-windowing enabled (single-pass needs ~9.1 GiB > 6.0 GiB VRAM budget; "
               "5 windows of 73f, blend=pin)")
AUTO_WINDOW_0519 = ("tela: context windowing enabled (single-pass needs ~9.1 GiB > 6.0 GiB VRAM budget; 5 windows of 73f, "
                    "blend=pin). Tip: separate per-window prompt beats with `||`.")
GPU_MONITOR = "[tela:warn] GPU monitoring (nvml) unavailable: NVML_ERROR_LIBRARY_NOT_FOUND"
PERF = "[tela:perf:warn] heap_host_pageable(x1: cudaHostRegister_fallback)"
STRICT = "tela: [tela:perf:strict] graph fallback"
GPU_OOM = "tela: GPU 0 (NVIDIA GeForce RTX 4070) out of memory: 0.4 / 12.0 GiB free (11.6 GiB used) [preflight]"


class ClassifyTest(unittest.TestCase):
    def test_tela_lines_are_graded(self):
        for line, level in ((AUTO_WINDOW, "warning"), (AUTO_WINDOW_0519, "warning"), (GPU_MONITOR, "warning"),
                            ("tela: warning: window: --window-frames 300 collapses to a single pass", "warning"),
                            (PERF, "performance"), (STRICT, "error"), ("[tela:perf:strict] graph fallback", "error")):
            with self.subTest(line=line[:40]):
                self.assertEqual(backend.classify_engine_line(line), level)
        for line in ("stages sample_ms=10", "[tela:perf] text_evictions=0", "render_settings sampling=auto", GPU_OOM, ""):
            with self.subTest(line=line[:40]):
                self.assertIsNone(backend.classify_engine_line(line))


class RecordTest(unittest.TestCase):
    def setUp(self):
        backend._engine_notices.clear()

    def tearDown(self):
        backend._engine_notices.clear()

    def test_repeats_are_counted_once_and_the_oldest_notices_fall_out(self):
        with patch.object(backend, "_push_engine_notice") as push:
            first = backend.record_engine_notice("warning", AUTO_WINDOW, job="a clip", log_path=pathlib.Path("a.log"))
            again = backend.record_engine_notice("warning", AUTO_WINDOW, job="a still")
            self.assertEqual((first["count"], again["count"], again["job"], again["log"]), (1, 2, "a still", "a.log"))
            self.assertEqual(len(backend.engine_notices()), 1)
            for index in range(backend.ENGINE_NOTICE_LIMIT + 5):
                backend.record_engine_notice("performance", f"[tela:perf:warn] hint {index}")
            notices = backend.engine_notices()
            self.assertEqual(len(notices), backend.ENGINE_NOTICE_LIMIT)
            self.assertNotIn(AUTO_WINDOW, [item["text"] for item in notices])
            self.assertEqual(notices[-1]["text"], f"[tela:perf:warn] hint {backend.ENGINE_NOTICE_LIMIT + 4}")
            # Only warnings and errors interrupt the page; performance hints wait for Check Runtime.
            self.assertEqual(push.call_count, 2)
            notices[0]["text"] = "mutated copy"
            self.assertNotEqual(backend.engine_notices()[0]["text"], "mutated copy")

    def test_warnings_are_pushed_through_the_prompt_server_when_a_page_is_open(self):
        import server
        pushed = Mock()
        with patch.object(server.PromptServer, "instance", pushed):
            backend.record_engine_notice("error", STRICT, job="a clip")
        name, payload = pushed.send_sync.call_args.args
        self.assertEqual(name, "mie_tela_engine_notice")
        self.assertEqual({key: payload[key] for key in ("level", "text", "job", "source", "count")},
                         {"level": "error", "text": STRICT, "job": "a clip", "source": "tela", "count": 1})
        self.assertIn("at", payload)
        pushed.send_sync.side_effect = RuntimeError("socket closed")
        with patch.object(server.PromptServer, "instance", pushed):
            backend.record_engine_notice("warning", GPU_MONITOR)
        with patch.object(server.PromptServer, "instance", None):
            backend.record_engine_notice("warning", AUTO_WINDOW)
        self.assertEqual(len(backend.engine_notices()), 3)

    def test_the_status_line_lists_the_newest_first(self):
        self.assertEqual(backend.describe_engine_notices(), "Recent engine notices: none in this ComfyUI session.")
        with patch.object(backend, "_push_engine_notice"):
            backend.record_engine_notice("performance", PERF, job="a clip")
            backend.record_engine_notice("warning", GPU_MONITOR)
            backend.record_engine_notice("warning", GPU_MONITOR)
        self.assertEqual(backend.describe_engine_notices(),
                         f"Recent engine notices: [warning] {GPU_MONITOR} (x2); [performance] {PERF} · a clip")
        self.assertEqual(backend.describe_engine_notices(limit=1), f"Recent engine notices: [warning] {GPU_MONITOR} (x2)")


class SummaryTest(unittest.TestCase):
    def setUp(self):
        backend._engine_notices.clear()

    def tearDown(self):
        backend._engine_notices.clear()

    def test_the_summary_records_each_distinct_warning_with_its_job(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(backend, "_push_engine_notice") as push:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text(f"{GPU_MONITOR}\n{AUTO_WINDOW}\n{PERF}\n{AUTO_WINDOW}\n{STRICT}\nstages sample_ms=10\n",
                           encoding="utf-8")
            with self.assertLogs(backend.logger, level="INFO") as records:
                backend._emit_tela_summary(log, "a native H3 latent")
        notices = backend.engine_notices()
        self.assertEqual([(item["level"], item["text"]) for item in notices],
                         [("warning", GPU_MONITOR), ("warning", AUTO_WINDOW), ("performance", PERF), ("error", STRICT)])
        self.assertTrue(all(item["job"] == "a native H3 latent" and item["log"] == str(log) for item in notices))
        self.assertEqual(push.call_count, 3)
        levels = {record.getMessage().split("] ", 1)[1]: record.levelname for record in records.records
                  if record.getMessage().startswith("[Mie-Tela] ")}
        self.assertEqual(levels[PERF], "WARNING", "the console keeps performance hints at WARNING as before")
        self.assertEqual(levels[STRICT], "ERROR")
        self.assertEqual(levels[GPU_MONITOR], "WARNING")
        self.assertEqual(sum(1 for record in records.records if AUTO_WINDOW in record.getMessage()), 1)

    def test_plugin_render_warnings_use_the_same_channel(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(backend, "_push_engine_notice") as push:
            log = pathlib.Path(directory) / "tela.log"
            log.write_text("render_settings sampling=single-pass frames=243 size=512x320 budget=6gb window_frames=243\n"
                           "context_window mode=auto total_t=73 (243f) W=22 (73f) S=15 O=7 windows=5 rope=local blend=pin\n",
                           encoding="utf-8")
            with self.assertLogs(backend.logger, level="WARNING"):
                backend._emit_tela_summary(log, "a clip")
            calls = []

            def attempt(plan):
                calls.append(plan)
                if len(calls) == 1:
                    raise RuntimeError(GPU_OOM)
                return "rendered"

            with self.assertLogs(backend.logger, level="WARNING"):
                backend.run_with_memory_retry(attempt, backend.MemoryPlan(vram_budget="8gb"), description="a still")
        notices = backend.engine_notices()
        self.assertEqual([(item["level"], item["source"], item["job"]) for item in notices],
                         [("warning", "plugin", "a clip"), ("warning", "plugin", "a still")])
        self.assertIn("Context window plan differs from the request", notices[0]["text"])
        self.assertIn("Retrying once with vram-budget=7680mb", notices[1]["text"])
        self.assertEqual(push.call_count, 2)


class CheckRuntimeTest(unittest.TestCase):
    def test_check_runtime_lists_engine_notices(self):
        node = load_plugin_module("runtime_node")
        residency = load_plugin_module("residency")
        from comfy import model_management
        backend._engine_notices.clear()
        gpu = dict(name="GPU", library="tela.dll", version="0.5.26", abi_version=5)
        with (patch.object(node, "resolve_runtime", return_value=(pathlib.Path("tela.exe"), "PATH")),
              patch.object(node, "_verify_runtime_files"),
              patch.object(node, "probe_tela_runtime", return_value=gpu),
              patch.object(model_management, "get_torch_device", return_value=Mock(type="cuda")),
              patch.object(residency, "_workers", {}),
              patch.object(residency, "_memory_hook_active", True),
              patch.object(backend, "_push_engine_notice")):
            result = node.check_runtime_status()
            self.assertIn("Recent engine notices: none in this ComfyUI session.", result["status"].splitlines())
            self.assertEqual(result["engine_notices"], [])
            backend.record_engine_notice("warning", AUTO_WINDOW, job="a clip")
            result = node.check_runtime_status()
            self.assertIn(f"Recent engine notices: [warning] {AUTO_WINDOW} · a clip", result["status"].splitlines())
            self.assertEqual(result["engine_notices"][0]["text"], AUTO_WINDOW)
        backend._engine_notices.clear()


if __name__ == "__main__":
    unittest.main()
