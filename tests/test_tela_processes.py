"""Leftover Tela processes listed by Check Runtime and ended only on request."""
import os
import pathlib
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from _comfy_stubs import load_plugin_module

processes = load_plugin_module("tela_processes")

WINDOWS_JSON = (
    '[{"ProcessId":4242,"ParentProcessId":1,"Name":"tela.exe","CommandLine":"D:\\\\tela\\\\bin\\\\tela.exe render -o x.mp4",'
    '"Created":"2026-12-23T01:14:53.6155670+09:00"},'
    '{"ProcessId":5151,"ParentProcessId":9000,"Name":"python.exe","CommandLine":"python.exe D:\\\\ComfyUI\\\\custom_nodes\\\\ComfyUI-Mie-Tela\\\\latent_worker.py --worker",'
    '"Created":"2026-12-23T00:10:00.0000000+09:00"},'
    '{"ProcessId":6161,"ParentProcessId":9000,"Name":"powershell.exe","CommandLine":"powershell -Command Get-CimInstance ... latent_worker.py",'
    '"Created":"2026-12-23T02:00:00.0000000+09:00"},'
    '{"ProcessId":7171,"ParentProcessId":9000,"Name":"tela.exe","CommandLine":"tela.exe doctor","Created":"2026-12-23T02:00:01.0000000+09:00"}]'
)


class ParsingTest(unittest.TestCase):
    def test_windows_json_and_posix_ps_become_the_same_records(self):
        records = processes.parse_windows_processes(WINDOWS_JSON)
        self.assertEqual([item["pid"] for item in records], [4242, 5151, 6161, 7171])
        self.assertEqual(records[0]["started"], "2026-12-23T01:14:53.6155670+09:00")
        self.assertEqual(processes.parse_windows_processes('{"ProcessId": 1, "Name": "tela.exe"}')[0]["parent"], 0)
        self.assertEqual(processes.parse_windows_processes("not json"), [])
        self.assertEqual(processes.parse_windows_processes('[{"Name": "tela.exe"}]'), [])
        now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        posix = processes.parse_posix_processes(
            " 4242   1   3600 /opt/tela/bin/tela render -o x.mp4\n"
            " 5151 9000     60 python3 /srv/ComfyUI/custom_nodes/ComfyUI-Mie-Tela/latent_worker.py --worker\n"
            "garbage line\n", now=now)
        self.assertEqual([(item["pid"], item["parent"], item["name"]) for item in posix],
                         [(4242, 1, "tela"), (5151, 9000, "python3")])
        self.assertEqual(posix[0]["started"], "2026-12-23T11:00:00+00:00")

    def test_only_tela_executables_and_worker_scripts_count(self):
        self.assertTrue(processes.is_tela_process("tela.exe", "tela.exe render"))
        self.assertTrue(processes.is_tela_process("D:\\tela\\bin\\TELA.EXE", ""))
        self.assertTrue(processes.is_tela_process("python3.12", "python3.12 /x/latent_worker.py --worker"))
        self.assertFalse(processes.is_tela_process("python.exe", "python.exe main.py"))
        self.assertFalse(processes.is_tela_process("powershell.exe", "powershell Get-CimInstance latent_worker.py"))
        self.assertFalse(processes.is_tela_process("", ""))

    def test_nvidia_smi_memory_tolerates_not_available(self):
        usage = processes.parse_gpu_memory("4242, 3276\n5151, [N/A]\nbad, 1\n")
        self.assertEqual(usage, {4242: 3276, 5151: None})


class ListingTest(unittest.TestCase):
    def test_processes_of_this_session_are_marked_owned(self):
        raw = processes.parse_windows_processes(WINDOWS_JSON)
        listed = processes.list_tela_processes(raw=raw, own_pid=9000, tracked={5151}, memory={4242: 3276})
        self.assertEqual([(item["pid"], item["owned"], item["vram_mb"]) for item in listed],
                         [(5151, True, None), (4242, False, 3276), (7171, True, None)])
        self.assertEqual(processes.describe_tela_processes(listed),
                         "Leftover Tela processes: pid 4242 tela.exe started 2026-12-23 01:14:53 · 3.2 GiB VRAM "
                         "(2 belong to this ComfyUI session).")
        self.assertEqual(processes.describe_tela_processes([]), "Leftover Tela processes: none.")
        self.assertEqual(processes.list_tela_processes(raw=[], own_pid=1), [])

    def test_the_live_tracking_sets_feed_the_listing(self):
        backend = load_plugin_module("backend")
        residency = load_plugin_module("residency")
        worker = residency.ResidentWorker("cuda:0")
        worker.process = Mock(pid=5151)
        worker.process.poll.return_value = None
        gone = residency.ResidentWorker("cuda:1")
        gone.process = Mock(pid=5152)
        gone.process.poll.return_value = 0
        with (patch.object(residency, "_workers", {"cuda:0": worker, "cuda:1": gone}),
              patch.object(backend, "_active_processes", {4242}),
              patch.object(processes, "enumerate_processes", return_value=processes.parse_windows_processes(WINDOWS_JSON)),
              patch.object(processes, "gpu_memory_by_pid", return_value={})):
            self.assertEqual(residency.worker_pids(), [5151])
            self.assertEqual(backend.active_process_pids(), {4242})
            listed = processes.list_tela_processes(own_pid=1)
        self.assertEqual({item["pid"]: item["owned"] for item in listed}, {4242: True, 5151: True, 7171: False})

    def test_running_renders_are_tracked_while_they_run(self):
        import sys
        import tempfile
        backend = load_plugin_module("backend")
        seen = []
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "out.bin"
            script = "import pathlib, sys, time; time.sleep(0.6); pathlib.Path(sys.argv[1]).write_bytes(b'ok')"
            original = backend._read_progress

            def spy(*args):
                seen.append(set(backend.active_process_pids()))
                return original(*args)

            with patch.object(backend, "_read_progress", side_effect=spy):
                backend.run_output_process([sys.executable, "-c", script, str(output)], output, lambda: None, "a tracked job")
        self.assertTrue(any(seen), "the child's pid is listed while it runs")
        self.assertEqual(backend.active_process_pids(), set())


class EndingTest(unittest.TestCase):
    def setUp(self):
        raw = processes.parse_windows_processes(WINDOWS_JSON)
        self.listed = processes.list_tela_processes(raw=raw, own_pid=9000, tracked={5151}, memory={})

    def test_only_a_listed_leftover_with_the_same_start_time_is_ended(self):
        kill = Mock()
        with self.assertLogs(processes.logger, level="WARNING"):
            ended = processes.end_tela_process(4242, "2026-12-23T01:14:53.6155670+09:00", processes=self.listed, kill=kill)
        kill.assert_called_once_with(4242)
        self.assertEqual(ended["name"], "tela.exe")
        for pid, started, error in ((4242, "2026-12-23T01:14:54+09:00", LookupError), (5151, None, PermissionError),
                                    (7171, None, PermissionError), (8282, None, LookupError)):
            with self.subTest(pid=pid), self.assertRaises(error):
                processes.end_tela_process(pid, started, processes=self.listed, kill=Mock(side_effect=AssertionError("no kill")))
        with self.assertLogs(processes.logger, level="WARNING"):
            processes.end_tela_process(4242, None, processes=self.listed, kill=kill)
        self.assertEqual(kill.call_count, 2)


class EndpointTest(unittest.IsolatedAsyncioTestCase):
    async def test_end_process_needs_the_local_panel_and_reports_mismatches(self):
        runtime_node = load_plugin_module("runtime_node")
        app = web.Application()
        app.router.add_post("/runtime", runtime_node.check_runtime_endpoint)
        ended = Mock(return_value={"name": "tela.exe"})
        with patch.object(runtime_node, "end_tela_process", ended):
            async with TestClient(TestServer(app)) as client:
                response = await client.post("/runtime?action=end_process&pid=4242")
                self.assertEqual(response.status, 403)
                headers = {"X-Mie-Tela-Local": "1"}
                response = await client.post("/runtime?action=end_process&pid=abc", headers=headers)
                self.assertEqual(response.status, 400)
                response = await client.post("/runtime?action=end_process&pid=4242&started=2026-12-23T01:14:53%2B09:00",
                                             headers=headers)
                self.assertEqual(response.status, 200)
                self.assertEqual(await response.json(), {"ended": True, "pid": 4242, "name": "tela.exe"})
                ended.assert_called_once_with(4242, "2026-12-23T01:14:53+09:00")
                ended.side_effect = LookupError("pid 4242 was reused")
                response = await client.post("/runtime?action=end_process&pid=4242", headers=headers)
                self.assertEqual(response.status, 409)
                self.assertIn("reused", (await response.json())["status"])

    async def test_check_runtime_reports_leftover_processes(self):
        runtime_node = load_plugin_module("runtime_node")
        leftovers = [{"pid": 4242, "parent": 1, "name": "tela.exe", "command": "tela.exe render",
                      "started": "2026-12-23T01:14:53+09:00", "owned": False, "vram_mb": None}]
        with (patch.object(runtime_node, "_check_engine", return_value={"runtime_ready": False, "status": "no runtime"}),
              patch.object(runtime_node, "media_status", return_value={"paths": {}, "errors": {}, "ready": False}),
              patch.object(runtime_node, "list_tela_processes", return_value=leftovers)):
            result = runtime_node.check_runtime_status()
        self.assertEqual(result["tela_processes"], leftovers)
        self.assertIn("Leftover Tela processes: pid 4242 tela.exe started 2026-12-23 01:14:53.", result["status"].splitlines())


if __name__ == "__main__":
    unittest.main()
