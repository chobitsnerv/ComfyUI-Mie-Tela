import asyncio
import importlib.util
import json
import ntpath
import os
import pathlib
import re
import posixpath
import sys
import threading
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))
from _comfy_stubs import PACKAGE_NAME, install_comfy_stubs, load_plugin_module

install_comfy_stubs()
if "aiohttp" not in sys.modules:
    aiohttp = types.ModuleType("aiohttp")
    aiohttp.web = types.SimpleNamespace(StreamResponse=Mock)
    sys.modules["aiohttp"] = aiohttp


class RuntimeUpdateStreamTest(unittest.IsolatedAsyncioTestCase):
    async def test_refmod_info_resolves_only_catalog_entries(self):
        runtime = load_plugin_module("runtime_node")
        ref = load_plugin_module("refmod_options")
        replay = load_plugin_module("refmod_replay")
        expected = dict(image=1, audio=1, video=0)
        with patch.object(ref, "filenames", return_value=["dir/白猫.safetensors"]), \
                patch.object(ref.folder_paths, "get_full_path_or_raise", return_value="cat.safetensors") as resolve, \
                patch.object(replay, "file_counts", return_value=expected) as counts:
            async def fetch(name):
                response = await runtime.refmod_info_endpoint(types.SimpleNamespace(query={"file": name}))
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                return json.loads(response.text)

            for name in ("none", None, "cat.safetensors", "../cat.safetensors", "/tmp/cat.safetensors"):
                self.assertIsNone(await fetch(name))
            resolve.assert_not_called()
            self.assertEqual(await fetch(r"dir\白猫.safetensors"), expected)
            resolve.assert_called_once_with("refmods", "dir/白猫.safetensors")
            counts.side_effect = ValueError("bad file")
            self.assertIsNone(await fetch("dir/白猫.safetensors"))

    async def test_build_choices_report_incompatible_driver_before_update(self):
        runtime_node = load_plugin_module("runtime_node")
        catalog = {"version": "v0.5.18", "older": [{"version": "v0.5.18", "cuda": "cu134"}]}
        app = web.Application()
        app.router.add_post("/runtime", runtime_node.check_runtime_endpoint)
        with (patch.object(runtime_node, "load_runtime_release", return_value=catalog),
              patch.object(runtime_node, "managed_runtime", return_value=None),
              patch.object(runtime_node, "detect_cuda_driver_version", return_value=12080)):
            async with TestClient(TestServer(app)) as client:
                response = await client.post("/runtime?action=builds")
                data = await response.json()
        self.assertEqual(data["driver_cuda"], "12.8")
        self.assertEqual(data["active_build"], "cu128")
        primary, alternate = data["choices"]
        self.assertTrue(primary["enabled"])
        self.assertFalse(alternate["enabled"])
        self.assertIn("CUDA 13.0", alternate["reason"])

    async def test_panel_download_resumes_after_a_dropped_connection(self):
        runtime_node = load_plugin_module("runtime_node")
        payload = bytes(range(256)) * 4096  # 1 MiB
        cut = 300 * 1024
        ranges = []

        async def serve(request):
            ranges.append(request.headers.get("Range"))
            if ranges[-1]:
                start = int(ranges[-1].split("=")[1].rstrip("-"))
                return web.Response(body=payload[start:], status=206, headers={
                    "Content-Range": f"bytes {start}-{len(payload) - 1}/{len(payload)}", "ETag": '"v1"'})
            response = web.StreamResponse(headers={"Content-Length": str(len(payload)), "ETag": '"v1"'})
            await response.prepare(request)
            await response.write(payload[:cut])
            request.transport.close()  # The connection drops before the body is complete.
            return response

        app = web.Application()
        app.router.add_get("/tela.zip", serve)
        with tempfile.TemporaryDirectory() as folder:
            archive = pathlib.Path(folder) / "tela.zip"
            partial = archive.with_name("tela.zip.part")
            job = runtime_node.RuntimeJob("status", lambda report: {"runtime_ready": True, "status": ""})
            await job.task
            events = []
            publish = job.publish
            job.publish = lambda event: (events.append(event), publish(event))
            with patch.object(runtime_node, "DOWNLOAD_SCHEMES", ("http", "https")):
                async with TestServer(app) as server:
                    url = str(server.make_url("/tela.zip"))
                    with self.assertRaisesRegex(RuntimeError, "Tela download failed"):
                        await job.download(url, archive, partial)
                    self.assertEqual(partial.stat().st_size, cut)
                    state = json.loads(partial.with_name("tela.zip.part.json").read_text(encoding="utf-8"))
                    self.assertEqual((state["url"], state["etag"], state["total"]), (url, '"v1"', len(payload)))
                    self.assertFalse(archive.exists())
                    await job.download(url, archive, partial)
            self.assertEqual(ranges, [None, f"bytes={cut}-"])
            self.assertEqual(archive.read_bytes(), payload)
            self.assertFalse(partial.exists())
            self.assertFalse(partial.with_name("tela.zip.part.json").exists())
            resumed = [event for event in events if event.get("resumed")]
            self.assertEqual((resumed[0]["received"], resumed[0]["total"]), (cut, len(payload)))
            self.assertEqual(events[-1], {"event": "progress", "phase": "checksum"})

    async def test_cancelled_panel_download_keeps_the_partial_file(self):
        runtime_node = load_plugin_module("runtime_node")
        payload = bytes(range(256)) * 2048
        first_chunk_sent = asyncio.Event()
        release = asyncio.Event()

        async def serve(request):
            response = web.StreamResponse(headers={"Content-Length": str(len(payload)), "ETag": '"v2"'})
            await response.prepare(request)
            await response.write(payload[:256 * 1024])
            first_chunk_sent.set()
            await release.wait()
            return response

        app = web.Application()
        app.router.add_get("/tela.zip", serve)
        with tempfile.TemporaryDirectory() as folder:
            archive = pathlib.Path(folder) / "tela.zip"
            partial = archive.with_name("tela.zip.part")
            job = runtime_node.RuntimeJob("status", lambda report: {"runtime_ready": True, "status": ""})
            await job.task
            with patch.object(runtime_node, "DOWNLOAD_SCHEMES", ("http", "https")):
                async with TestServer(app) as server:
                    transfer = asyncio.create_task(job.download(str(server.make_url("/tela.zip")), archive, partial))
                    await asyncio.wait_for(first_chunk_sent.wait(), 5)
                    while partial.stat().st_size < 256 * 1024 if partial.exists() else True:
                        await asyncio.sleep(.01)
                    transfer.cancel()
                    with self.assertRaises(runtime_node.ChangeCancelled):
                        await transfer
                    release.set()
            self.assertEqual(partial.stat().st_size, 256 * 1024)
            self.assertEqual(json.loads(partial.with_name("tela.zip.part.json").read_text(encoding="utf-8"))["etag"], '"v2"')
            self.assertFalse(archive.exists())
            self.assertIsNone(job.transfer)

    async def test_update_continues_after_disconnect_and_check_rejoins(self):
        runtime_node = load_plugin_module("runtime_node")
        release = threading.Event()

        def update(report, *, downloader):
            report({"event": "progress", "phase": "extract"})
            if not release.wait(4):
                raise RuntimeError("test waited too long for reconnect")
            report({"event": "progress", "phase": "verify"})
            return {"runtime_ready": True, "status": "Tela updated"}

        app = web.Application()
        app.router.add_post("/runtime", runtime_node.check_runtime_endpoint)
        with (patch.object(runtime_node, "UPDATE_HEARTBEAT", .01),
              patch.object(runtime_node, "update_runtime_status", side_effect=update) as operation,
              patch.object(runtime_node, "check_runtime_status", return_value={"runtime_ready": True, "status": "old version"})):
            async with TestClient(TestServer(app)) as client:
                first = await client.post("/runtime?action=update")
                try:
                    while (await first.content.readline()).find(b"extract") < 0:
                        if first.content.at_eof():
                            self.fail("update stream ended before extraction")
                    self.assertIn(b"heartbeat", await first.content.readline())
                    first.close()
                    second = await client.post("/runtime")
                    joined = await second.content.readline()
                    self.assertIn(b"extract", joined)
                    release.set()
                    self.assertIn("Tela updated", await second.text())
                    status = await client.post("/runtime?action=status")
                    self.assertIn("Tela updated", await status.text())
                    operation.assert_called_once()
                finally:
                    release.set()


class LifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_free_preserves_accepted_responses_and_releases_only_on_request(self):
        residency = load_plugin_module("residency")
        app = web.Application()
        async def accepted(request):
            return web.Response(text="accepted")
        app.router.add_post("/free", accepted)
        app.router.add_post("/api/free", accepted)
        with patch.object(residency, "install_memory_hook"), patch.object(residency, "release_all_workers") as stop:
            residency.register_lifecycle(types.SimpleNamespace(app=app))
            async with TestClient(TestServer(app)) as client:
                for body in ("", "invalid", "[]", "null", "{}", '{"free_memory":false}'):
                    response = await client.post("/free", data=body)
                    self.assertEqual(await response.text(), "accepted")
                stop.assert_not_called()
                await client.post("/free", json={"unload_models": True})
                await client.post("/api/free", json={"free_memory": True})
                self.assertEqual(stop.call_count, 2)


class RuntimeNodeTest(unittest.TestCase):
    def test_residency_capability_is_not_a_runtime_failure(self):
        node = load_plugin_module("runtime_node")
        residency = load_plugin_module("residency")
        from comfy import model_management
        gpu = dict(name="GPU", library="tela.dll", version="0.5.20", abi_version=5)
        with (patch.object(node, "resolve_runtime", return_value=(pathlib.Path("tela.exe"), "PATH")),
              patch.object(node, "_verify_runtime_files"),
              patch.object(node, "probe_tela_runtime", return_value=gpu),
              patch.object(model_management, "get_torch_device", return_value=Mock(type="cuda")) as device,
              patch.object(residency, "_workers", {}),
              patch.object(residency, "_memory_hook_active", True)):
            result = node.check_runtime_status()
            self.assertTrue(result["residency_available"])
            self.assertIn("Resident workers: none started in this ComfyUI session.", result["status"].splitlines())
            self.assertEqual(result["residency_workers"], [])
            worker = residency.ResidentWorker("cuda:0")
            worker.stats.update(parks=2, closes=1, last_close={"reason": "still short after park", "at": 0})
            residency._workers["cuda:0"] = worker
            result = node.check_runtime_status()
            self.assertIn("Resident workers: cuda:0 stopped · 2 parks · 1 close · last close: still short after park",
                          result["status"].splitlines())
            self.assertEqual(result["residency_workers"][0]["parks"], 2)
            self.assertFalse(result["residency_workers"][0]["running"])
            device.return_value = Mock(type="cpu")
            self.assertFalse(node.check_runtime_status()["residency_available"])
            device.return_value = Mock(type="cuda")
            residency._memory_hook_active = False
            result = node.check_runtime_status()
            self.assertTrue(result["runtime_ready"])
            self.assertFalse(result["residency_available"])
            self.assertIn("memory hook unavailable", result["summary"])

    def test_check_runtime_reports_doctor_facts(self):
        node = load_plugin_module("runtime_node")
        residency = load_plugin_module("residency")
        from comfy import model_management
        gpu = dict(name="RTX 5080", library="tela.dll", version="0.5.26", abi_version=5, support="unsupported",
                   vram_free_mb=14950, vram_total_mb=16303, driver_version=12080, runtime_version=13000,
                   kernel_image_ok=True, host={"os": "windows", "ram_total_mb": 65432, "ram_avail_mb": 31970},
                   tools={"ffmpeg": True, "ffprobe": True, "version": "8.1"})
        with (patch.object(node, "resolve_runtime", return_value=(pathlib.Path("tela.exe"), "PATH")),
              patch.object(node, "_verify_runtime_files"),
              patch.object(node, "probe_tela_runtime", return_value=gpu),
              patch.object(model_management, "get_torch_device", return_value=Mock(type="cuda")),
              patch.object(residency, "_workers", {}),
              patch.object(residency, "_memory_hook_active", True)):
            result = node.check_runtime_status()
        lines = result["status"].splitlines()
        self.assertTrue(any(re.fullmatch(r"Tela 0\.5\.26.* · H3 ABI 5 · CUDA initialized · CUDA driver 12\.8 / runtime 13\.0\.", line)
                            for line in lines), lines)
        self.assertIn("Host RAM: 31.2 / 63.9 GiB free (Tela doctor)", lines)
        self.assertTrue(any(line.startswith("Tela reports this GPU architecture as unsupported") for line in lines))
        self.assertIn("14.6 / 15.9 GiB VRAM free", result["summary"])
        self.assertEqual(result["doctor"]["gpu"]["driver_version"], 12080)
        self.assertEqual(result["doctor"]["host"]["ram_avail_mb"], 31970)
        self.assertTrue(result["doctor"]["tools"]["ffmpeg"])
        # Without the doctor facts the lines stay as before.
        gpu = dict(name="GPU", library="tela.dll", version="0.5.20", abi_version=5)
        with (patch.object(node, "resolve_runtime", return_value=(pathlib.Path("tela.exe"), "PATH")),
              patch.object(node, "_verify_runtime_files"),
              patch.object(node, "probe_tela_runtime", return_value=gpu),
              patch.object(model_management, "get_torch_device", return_value=Mock(type="cuda")),
              patch.object(residency, "_workers", {}),
              patch.object(residency, "_memory_hook_active", True)):
            result = node.check_runtime_status()
        self.assertTrue(any(line.endswith("· H3 ABI 5 · CUDA initialized.") for line in result["status"].splitlines()))
        self.assertNotIn("Host RAM", result["status"])
        self.assertEqual(result["doctor"], {"gpu": {"name": "GPU"}, "host": {}, "tools": {}})

    def test_imports_cleanly_when_prompt_server_instance_is_none(self):
        runtime_node = load_plugin_module("runtime_node")
        self.assertTrue(hasattr(runtime_node, "TelaCheckRuntime"))

        spec = importlib.util.spec_from_file_location(PACKAGE_NAME, ROOT / "__init__.py")
        init_mod = importlib.util.module_from_spec(spec)
        init_mod.__path__ = [str(ROOT)]
        sys.modules[PACKAGE_NAME] = init_mod
        spec.loader.exec_module(init_mod)
        coro = init_mod.comfy_entrypoint()
        try:
            coro.send(None)
        except StopIteration as done:
            ext = done.value
        coro2 = ext.get_node_list()
        try:
            coro2.send(None)
        except StopIteration as done2:
            nodes = done2.value
        core_names = [
            "TelaRuntimeSettingsV2", "TelaUpscalerOptionsV2", "TelaRef2VAFramePinsV2",
            "TelaColorMatch", "TelaH3Soft",
            "TelaIdeogramImage", "TelaImageUpscaler", "TelaVideoUpscaler", "TelaViggleRemake",
            "TelaIdeogramOptions", "TelaH3ImageOptions", "TelaViggleOptions", "TelaUpscalerOptions",
            "TelaIdeogramImageV2", "TelaH3ImageV2", "TelaViggleRemakeV2", "TelaImageUpscalerV2", "TelaVideoUpscalerV2",
            "TelaFL2VASampler", "TelaRef2VASampler", "TelaCheckRuntime", "TelaAddLoRA",
            "TelaRender", "TelaH3Sampler", "TelaPikaLatent", "TelaRefineLatent", "TelaImage",
            "TelaFL2VASamplerV2", "TelaRef2VASamplerV2", "TelaH3Models",
            "TelaRuntimeSettings", "TelaWindowSettings", "TelaPreviewSettings", "TelaGuidanceSettings", "TelaSpectralSettings",
            "TelaFL2VAReferences", "TelaRef2VAReferencesV2", "TelaRefModOptions", "TelaCreateRefMod",
            "TelaStepCacheSettings", "TelaIdeogramCanvasV2", "TelaRefVSRSettings", "TelaRefVSRVideo", "TelaDubVideo", "TelaVideoEncodingOptions",
            "TelaRef2VAReferences", "TelaRef2VAFramePins", "TelaRef2VATailPins", "TelaJoinH3Segments", "TelaPrepareContinuation",
            "TelaSegmentSamplerV1", "TelaDriftControl", "TelaContinuationSettings", "TelaNativeUpscaleSettings",
            "TelaLoadLatentFromOutput", "TelaSaveAVLatent", "TelaLoadAVLatent", "TelaWindowPrompts", "TelaSegmentCache",
        ]
        self.assertCountEqual([node.__name__ for node in nodes], core_names)

    def test_register_routes_is_idempotent(self):
        runtime_node = load_plugin_module("runtime_node")
        post = Mock(side_effect=lambda _path: (lambda fn: fn))
        get = Mock(side_effect=lambda _path: (lambda fn: fn))
        fake_server = types.SimpleNamespace(routes=types.SimpleNamespace(post=post, get=get), add_on_prompt_handler=Mock())
        runtime_node.register_routes(fake_server)
        runtime_node.register_routes(fake_server)
        post.assert_called_once_with("/mie/tela/check-runtime")
        get.assert_called_once_with("/mie/tela/refmod-info")
        fake_server.add_on_prompt_handler.assert_called_once_with(runtime_node.normalize_prompt_model_paths)

    def test_shared_runtime_is_authoritative_and_read_only(self):
        runtime = load_plugin_module("runtime_node")
        backend = load_plugin_module("backend")
        install = load_plugin_module("install")
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            shared = root / "tela-runtime"
            catalog = json.loads((ROOT / "runtime_release.json").read_text("utf8"))
            (root / "runtime_release.json").write_text(json.dumps(catalog), "utf8")
            external = next(r for r in catalog["win32"] if r["version"] == "v0.5.8")
            managed = next(r for r in catalog["win32"] if r.get("cuda") == "cu134")
            for parent, item in ((shared, external), (root / ".runtime", managed)):
                for rel in install.required_runtime_files(item):
                    path = install.runtime_directory(parent, item) / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
            marker = shared / "active.json"
            marker.write_text(json.dumps({"active": external["version"]}), "utf8")
            exe = install.runtime_directory(shared, external) / "bin/tela.exe"
            info = dict(library=str(exe.with_name("h3.dll")), version="0.5.8", abi_version=5)
            with (patch.object(sys, "platform", "win32"), patch("platform.machine", return_value="AMD64"),
                  patch.object(runtime, "__file__", str(root / "runtime_node.py")),
                  patch.object(backend, "__file__", str(root / "backend.py")),
                  patch.dict(os.environ, {"TELA_EXECUTABLE": "", "TELA_HOME": str(shared)}),
                  patch.object(sys.modules["folder_paths"], "models_dir", str(root / "models"), create=True),
                  patch.object(backend, "manual_runtime_identity", return_value=("0.5.8", 5)) as identity,
                  patch.object(runtime, "probe_tela_runtime", return_value=info),
                  patch.object(runtime, "update_runtime") as update,
                  patch.object(runtime, "rollback_runtime") as rollback):
                for home in (str(shared), ""):
                    os.environ["TELA_HOME"] = home
                    self.assertEqual(backend.find_executable(), exe)
                    result = runtime.check_runtime_status()
                    self.assertTrue(result["runtime_ready"])
                    self.assertEqual(result["source"], "shared")
                    self.assertEqual(result["active_build"], "cu128")
                    self.assertNotIn("previous_version", result)
                    self.assertEqual(runtime.runtime_build_choices(root)["choices"], [])
                    for operation in (runtime.update_runtime_status, runtime.rollback_runtime_status):
                        with self.assertRaisesRegex(RuntimeError, "Shared"):
                            operation(lambda _: None)
                update.assert_not_called()
                rollback.assert_not_called()
                marker.write_text("[]", "utf8")
                identity.return_value = (managed["version"][1:], managed["abi"])
                self.assertEqual(backend.resolve_runtime(root)[1], "managed")

    def test_manual_abi5_requires_qwen_scales(self):
        runtime = load_plugin_module("runtime_node")
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            for name in (*runtime.COMMON_RUNTIME_ASSETS, "bin/tela.exe", "bin/tela.dll"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            with patch.object(sys, "platform", "win32"):
                with self.assertRaisesRegex(FileNotFoundError, "qwen3vl"):
                    runtime._verify_runtime_files(root / "bin/tela.exe", None, abi=5)
                (root / "assets/qwen3vl-act-scales.safetensors").touch()
                runtime._verify_runtime_files(root / "bin/tela.exe", None, abi=5)

    def test_linux_runtime_check_requires_bundled_tokenizer(self):
        runtime_node = load_plugin_module("runtime_node")
        with tempfile.TemporaryDirectory() as folder:
            bin_dir = pathlib.Path(folder) / "bin"
            bin_dir.mkdir(parents=True)
            exe = bin_dir / "tela"
            exe.write_bytes(b"elf")
            lib_dir = bin_dir.parent / "lib"
            lib_dir.mkdir()
            (lib_dir / "libh3.so").write_bytes(b"so")
            with patch.object(runtime_node, "resolve_runtime", return_value=(exe, "PATH")), \
                 patch.object(sys, "platform", "linux"):
                result = runtime_node.check_runtime_status()
                self.assertFalse(result["runtime_ready"])
                self.assertIn("vocab.json", result["status"])

    def test_custom_windows_executable_allows_system_cuda_dlls(self):
        runtime_node = load_plugin_module("runtime_node")
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            for rel in (
                "bin/tela.exe",
                "bin/h3.dll",
                "bin/tela.dll",
                "assets/qwen2-tokenizer/vocab.json",
                "assets/qwen2-tokenizer/merges.txt",
                "assets/h3-act-scales.safetensors",
            ):
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"ok")
            exe = root / "bin" / "tela.exe"
            with patch.dict(os.environ, {"TELA_EXECUTABLE": str(exe)}), \
                 patch.object(runtime_node, "resolve_runtime", return_value=(exe, "TELA_EXECUTABLE")), \
                 patch.object(sys, "platform", "win32"), \
                 patch.object(runtime_node, "probe_tela_runtime", return_value={
                     "name": "RTX 5080", "abi_version": 2, "version": "0.4.8", "library": str(exe.with_name("h3.dll")),
                 }):
                result = runtime_node.check_runtime_status()
                self.assertTrue(result["runtime_ready"])

    def test_execute_returns_structured_tela_runtime_ui_payload(self):
        runtime_node = load_plugin_module("runtime_node")
        sample = {"runtime_ready": True, "summary": "RTX 5080", "status": "Runtime ready"}
        with patch.object(runtime_node, "check_runtime_status", return_value=sample):
            output = runtime_node.TelaCheckRuntime.execute()
            self.assertEqual(output.args, (True, "Runtime ready"))
            self.assertEqual(output.ui["tela_runtime"], (sample,))
            self.assertEqual(output.ui["text"], ("Runtime ready",))


    def test_flat_linux_runtime_uses_assets_beside_executable(self):
        runtime_node = load_plugin_module("runtime_node")
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder) / "tela-runtime"
            for name in ("tela", "libh3.so", *runtime_node.COMMON_RUNTIME_ASSETS):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
            with patch.object(sys, "platform", "linux"):
                runtime_node._verify_runtime_files(root / "tela", managed_root=None)

    def test_prompt_names_match_installed_paths_in_both_directions(self):
        nodes = load_plugin_module("nodes")
        categories = {
            "diffusion_models": "MiniMax-H3/model.safetensors",
            "loras": "MiniMax-H3/adapter.safetensors",
            "latent_upscale_models": "H3/upscale.safetensors",
        }
        for host_path, saved_path in ((posixpath, ntpath), (ntpath, posixpath)):
            with self.subTest(host=host_path.__name__), patch.object(
                nodes.folder_paths, "get_filename_list",
                side_effect=lambda key: [host_path.normpath(categories[key])],
            ):
                graph = {
                    "1": {"class_type": "MieTelaFL2VASampler", "inputs": {
                        "checkpoint": saved_path.normpath(categories["diffusion_models"]),
                    }},
                    "2": {"class_type": "MieTelaAddLoRA", "inputs": {"lora": saved_path.normpath(categories["loras"])}},
                    "3": {"class_type": "LatentUpscaleModelLoader", "inputs": {
                        "model_name": saved_path.normpath(categories["latent_upscale_models"]),
                    }},
                    "4": {"class_type": "MieTelaAddLoRA", "inputs": {"lora": "Different/adapter.safetensors"}},
                }
                data = {"prompt": graph}
                self.assertIs(nodes.normalize_prompt_model_paths(data), data)
                self.assertEqual(graph["1"]["inputs"]["checkpoint"], host_path.normpath(categories["diffusion_models"]))
                self.assertEqual(graph["2"]["inputs"]["lora"], host_path.normpath(categories["loras"]))
                self.assertEqual(graph["3"]["inputs"]["model_name"], host_path.normpath(categories["latent_upscale_models"]))
                self.assertEqual(graph["4"]["inputs"]["lora"], "Different/adapter.safetensors")

    def test_unrelated_prompt_does_not_rewrite_native_loader(self):
        nodes = load_plugin_module("nodes")
        model_name = ntpath.join("H3", "upscale.safetensors")
        loader = {"class_type": "LatentUpscaleModelLoader", "inputs": {"model_name": model_name}}
        with patch.object(nodes.folder_paths, "get_filename_list") as list_models:
            nodes.normalize_prompt_model_paths({"prompt": {"1": loader}})
        list_models.assert_not_called()
        self.assertEqual(loader["inputs"]["model_name"], model_name)


if __name__ == "__main__":
    unittest.main()
