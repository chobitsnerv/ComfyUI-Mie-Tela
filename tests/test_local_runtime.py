import asyncio
from contextlib import asynccontextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))
from _comfy_stubs import load_plugin_module


class LocalRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.node = load_plugin_module("runtime_node")
        self.backend = load_plugin_module("backend")
        self.install = load_plugin_module("install")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runtime = self.root / ".runtime"
        shutil.copy(ROOT / "runtime_release.json", self.root)
        self.enterContext(patch.object(self.node, "__file__", str(self.root / "runtime_node.py")))
        self.enterContext(patch.object(self.node, "_runtime_job", None))
        self.enterContext(patch.object(self.node, "runtime_cache_key", return_value=None))
        self.enterContext(patch.dict(os.environ, TELA_EXECUTABLE="", TELA_HOME=""))
        self.enterContext(patch.object(self.backend, "_shared_runtime_root", return_value=None))
        self.enterContext(patch.object(self.backend, "manual_runtime_identity", return_value=("0.5.20", 5)))
        self.enterContext(patch.object(self.node, "manual_runtime_identity", self.backend.manual_runtime_identity))
        self.enterContext(patch.object(self.node, "probe_tela_runtime",
                                       return_value=dict(abi_version=5, library="tela.dll", version="0.5.20")))
        self.enterContext(patch("platform.machine", return_value="ARM64"))
        self.exe = self.root / "custom" / "bin" / ("tela.exe" if sys.platform == "win32" else "tela")
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        for item in self.node.COMMON_RUNTIME_ASSETS + ("assets/qwen3vl-act-scales.safetensors",):
            p = self.root / "custom" / item
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()
        lib = self.root / "custom" / ("bin/tela.dll" if sys.platform == "win32" else "lib/libtela.so")
        lib.parent.mkdir(exist_ok=True)
        lib.touch()

    def test_explicit_arm_build_checks_identity_without_enabling_downloads(self):
        self.assertIsNone(self.install.load_runtime_release(self.root))
        with patch.dict(os.environ, TELA_EXECUTABLE=str(self.exe)):
            self.assertEqual(self.backend.resolve_runtime(self.root), (self.exe, "TELA_EXECUTABLE"))
            self.assertEqual(self.node.runtime_build_choices(self.root)["choices"], [])
            for identity in (("0.5.20", 4), ("0.5.99", 5)):
                with patch.object(self.backend, "manual_runtime_identity", return_value=identity):
                    with self.assertRaisesRegex(RuntimeError, "not approved"):
                        self.backend.resolve_runtime(self.root)
        with self.assertRaisesRegex(RuntimeError, "No managed build"):
            self.backend.resolve_runtime(self.root)

    @unittest.skipUnless(sys.platform == "win32", "Windows common file dialog")
    def test_embedded_windows_picker_requires_desktop_confirmation(self):
        import ctypes as c
        picker = load_plugin_module("runtime_picker")
        def choose(dialog):
            form = dialog._obj
            self.assertEqual(form.lStructSize, 152 if c.sizeof(c.c_void_p) == 8 else 88)
            target = c.c_void_p.from_address(c.addressof(form) + type(form).lpstrFile.offset).value
            c.memmove(target, c.create_unicode_buffer(str(self.exe)), (len(str(self.exe)) + 1) * 2)
            return 1

        with (patch.object(c.windll.comdlg32, "GetOpenFileNameW", side_effect=choose),
              patch.object(c.windll.user32, "MessageBoxW", side_effect=[7, 6])):
            self.assertIsNone(picker.pick_windows())
            self.assertEqual(picker.pick_windows(), str(self.exe))

    def test_selection_survives_cancel_failure_and_disconnect(self):
        with patch.object(self.node, "pick_local_executable", return_value=str(self.exe)) as pick:
            self.node.select_local_runtime(self.root, lambda event: None)
            self.assertEqual(self.backend.resolve_runtime(self.root), (self.exe, "manual"))
            self.assertTrue(self.node.check_runtime_status()["external"])
            self.assertEqual(self.node.runtime_build_choices(self.root)["source"], "manual")
            pick.return_value = None
            self.node.select_local_runtime(self.root, lambda event: None)
            pick.return_value = str(self.exe)
            with patch.object(self.node, "probe_tela_runtime", side_effect=RuntimeError("CUDA failed")):
                with self.assertRaisesRegex(RuntimeError, "CUDA failed"):
                    self.node.select_local_runtime(self.root, lambda event: None)
            self.assertEqual(self.install.manual_executable(self.root), self.exe)
            self.exe.unlink()
            self.assertEqual(self.node.check_runtime_status()["source"], "manual")
            self.node.local_runtime_status(lambda event: None, action="disconnect")
            self.assertIsNone(self.install.manual_executable(self.root))

    async def test_browser_cannot_send_an_executable_path(self):
        app = web.Application()
        app.router.add_post("/runtime", self.node.check_runtime_endpoint)
        with patch.object(self.node, "pick_local_executable", return_value=None) as picker:
            from aiohttp.test_utils import make_mocked_request
            remote = make_mocked_request("POST", "/runtime?action=pick", headers={"X-Mie-Tela-Local": "1"})
            remote = remote.clone(remote="192.168.31.150")
            self.assertEqual((await self.node.check_runtime_endpoint(remote)).status, 403)
            async with TestClient(TestServer(app)) as client:
                r = await client.post("/runtime?action=pick", json={"path": str(self.exe)})
                self.assertEqual(r.status, 403)
                picker.assert_not_called()
                headers = {"X-Mie-Tela-Local": "1"}
                r = await client.post("/runtime?action=pick", json={"path": str(self.exe)}, headers=headers)
                await r.read()
                picker.assert_called_once_with()
                self.assertIsNone(self.install.manual_executable(self.root))
                r = await client.post("/runtime?action=archive", data=b"zip", headers=headers)
                self.assertEqual(r.status, 400)

    async def read_preview(self, response):
        while line := await response.content.readline():
            event = json.loads(line)
            if event.get("phase") == "confirm":
                return event
            self.assertEqual(event["event"], "progress", event)
        self.fail("Missing runtime preview")

    @unittest.skipUnless(sys.platform in {"win32", "linux"}, "FFmpeg package platforms")
    async def test_media_install_requires_confirmation_and_cleans_cancelled_upload(self):
        app = web.Application()
        app.router.add_post("/runtime", self.node.check_runtime_endpoint)
        media = load_plugin_module("media_tools")
        headers = {"X-Mie-Tela-Local": "1"}
        with (patch("platform.machine", return_value="x86_64"),
              patch.object(self.node, "CONFIRM_TIMEOUT", 3),
              patch.object(media, "download_archive") as download):
            async with TestClient(TestServer(app)) as client:
                denied = await client.post("/runtime?action=media_install")
                self.assertEqual(denied.status, 403)
                bad = await client.post("/runtime?action=media_archive", data=b"bad", headers=headers)
                self.assertEqual(bad.status, 400)
                pkg = dict(media.package(), size=3)
                with patch.object(self.node, "media_package", return_value=pkg):
                    for action, data in (("media_install", None), ("media_archive", b"zip")):
                        r = await client.post("/runtime?action=" + action, headers=headers, data=data)
                        preview = await self.read_preview(r)
                        self.assertEqual(preview["target"], pkg["name"])
                        token = {"X-Mie-Tela-Token": preview["token"]}
                        self.assertEqual((await client.post("/runtime?action=cancel", headers=token)).status, 200)
                        self.assertIn("cancelled", await r.text())
                        self.assertFalse(any(p.is_file() for p in self.runtime.rglob("*")))
                download.assert_not_called()

    async def test_manual_confirm_requires_request_token_and_cancel_keeps_selection(self):
        app = web.Application()
        app.router.add_post("/runtime", self.node.check_runtime_endpoint)
        with (patch.object(self.node, "pick_local_executable", return_value=str(self.exe)),
              patch.object(self.node, "CONFIRM_TIMEOUT", 3)):
            async with TestClient(TestServer(app)) as client:
                r = await client.post("/runtime?action=pick", headers={"X-Mie-Tela-Local": "1"})
                preview = await self.read_preview(r)
                self.assertIsNone(preview["current"])
                self.assertIn("Tela v0.5.20", preview["target"])
                self.assertIn(str(self.exe), preview["target"])
                self.assertIsNone(self.install.manual_executable(self.root))
                denied = await client.post("/runtime?action=confirm")
                self.assertEqual(denied.status, 409)
                observer = await client.post("/runtime?action=check")
                self.assertEqual(json.loads(await observer.content.readline())["phase"], "waiting")
                headers = {"X-Mie-Tela-Token": preview["token"]}
                self.assertEqual((await client.post("/runtime?action=cancel", headers=headers)).status, 200)
                self.assertIn("cancelled", await r.text())
                self.assertIn("cancelled", await observer.text())
                self.assertIsNone(self.install.manual_executable(self.root))
                self.node.probe_tela_runtime.assert_not_called()

    async def test_update_previews_build_before_download_and_expires_safely(self):
        app = web.Application()
        app.router.add_post("/runtime", self.node.check_runtime_endpoint)
        with (patch("platform.machine", return_value="x86_64"),
              patch.object(self.install, "detect_cuda_driver_version", return_value=13000),
              patch.object(self.install, "download_archive") as download,
              patch.object(self.node, "CONFIRM_TIMEOUT", 0.2),
              patch.object(self.node, "current_runtime_label", return_value="Tela v0.5.19 · cu128")):
            async with TestClient(TestServer(app)) as client:
                r = await client.post("/runtime?action=update&cuda=cu134")
                preview = await self.read_preview(r)
                self.assertEqual(preview["current"], "Tela v0.5.19 · cu128")
                self.assertEqual(preview["target"], "Tela v0.5.26 · cu134")
                self.assertIn("cancelled", await r.text())
                download.assert_not_called()

    async def test_cancel_slow_download_before_headers_and_mid_body_then_retry(self):
        release = json.loads((ROOT / "runtime_release.json").read_text())["win32"][0]
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for name in self.install.required_runtime_files(release):
                z.writestr(name, "data")
        archive = data.getvalue()
        release["sha256"] = hashlib.sha256(archive).hexdigest()
        self.runtime.mkdir()
        self.install.activate_runtime(self.runtime, "v0.5.24", "v0.5.23")
        original = self.install.runtime_selection(self.runtime)
        started = asyncio.Event()
        stopped = asyncio.Event()
        ranges = []
        partial = self.install.partial_path(self.runtime, release)

        @asynccontextmanager
        async def request(session, url, **kwargs):
            self.assertEqual(url, release["url"])
            ranges.append(session.headers.get("Range"))

            async def chunks(size):
                yield archive[:16]
                if phase == "download":
                    await asyncio.sleep(30)
                yield archive[16:]

            try:
                started.set()
                if phase == "connecting":
                    await asyncio.sleep(30)
                # A real response carries these; the server here ignores Range and answers with the whole body.
                yield SimpleNamespace(url=SimpleNamespace(scheme="https"), status=200, content_length=len(archive),
                                      headers={"Content-Length": str(len(archive))}, raise_for_status=lambda: None,
                                      content=SimpleNamespace(iter_chunked=chunks))
            finally:
                stopped.set()

        app = web.Application()
        app.router.add_post("/runtime", self.node.check_runtime_endpoint)
        cancel = "/runtime?action=cancel_download"
        with (patch.object(self.node.ClientSession, "get", request),
              patch.object(self.node, "load_runtime_release", return_value=release),
              patch.object(self.install, "load_runtime_release", return_value=release),
              patch.object(self.install, "detect_cuda_driver_version", return_value=12080),
              patch.object(self.node, "current_runtime_label", return_value="Tela v0.5.24"),
              patch.object(self.node, "verify_managed_runtime", return_value=5) as verify,
              patch.object(self.node, "check_runtime_status", return_value={"runtime_ready": True})):
            async with TestClient(TestServer(app)) as client:
                old_token = {}
                for phase in ("connecting", "download", "retry"):
                    started.clear()
                    stopped.clear()
                    stream = await client.post("/runtime?action=update")
                    preview = await self.read_preview(stream)
                    token = {"X-Mie-Tela-Token": preview["token"]}
                    self.assertEqual((await client.post(cancel, headers=token)).status, 409)
                    self.assertEqual((await client.post("/runtime?action=confirm", headers=token)).status, 200)
                    await asyncio.wait_for(started.wait(), 3)
                    if phase == "retry":
                        self.assertIn('"event": "result"', await stream.text())
                        break
                    while True:
                        event = json.loads(await asyncio.wait_for(stream.content.readline(), 3))
                        if event.get("phase") == phase and (phase == "connecting" or event["received"] > 0):
                            break
                    self.assertEqual(event["token"], preview["token"])
                    observer = await client.post("/runtime?action=status")
                    self.assertNotIn("token", json.loads(await observer.content.readline()))
                    self.assertEqual((await client.post(cancel, headers=old_token)).status, 409)
                    self.assertEqual((await client.post(cancel, headers=token)).status, 200)
                    self.assertIn("cancelled", await asyncio.wait_for(stream.text(), 3))
                    self.assertIn("cancelled", await observer.text())
                    self.assertTrue(stopped.is_set())
                    self.assertEqual((await client.post(cancel, headers=token)).status, 409)
                    self.assertEqual(original, self.install.runtime_selection(self.runtime))
                    self.assertFalse(list(self.runtime.glob("install-*")))
                    # Cancelling mid-body keeps the partial file for the next attempt to resume.
                    self.assertEqual(partial.exists(), phase == "download")
                    if phase == "download":
                        self.assertEqual(partial.stat().st_size, 16)
                    verify.assert_not_called()
                    old_token = token
        verify.assert_called_once()
        self.assertEqual(self.install.runtime_selection(self.runtime)["active"], release["version"])
        # The retry asked to resume; the server's full 200 answer restarted the file, which then verified.
        self.assertEqual(ranges, [None, None, "bytes=16-"])
        self.assertFalse(partial.exists())

    async def test_verified_offline_import_and_bad_upload_keep_current_runtime(self):
        release = json.loads((ROOT / "runtime_release.json").read_text())["win32"][0]
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for name in self.install.required_runtime_files(release):
                z.writestr(name, "data")
        archive = data.getvalue()
        release["sha256"] = hashlib.sha256(archive).hexdigest()
        app = web.Application()
        app.router.add_post("/runtime", self.node.check_runtime_endpoint)
        with (patch.object(self.node, "load_runtime_release", return_value=release),
              patch.object(self.node, "CONFIRM_TIMEOUT", 3),
              patch.object(self.node, "verify_managed_runtime", return_value=5) as verify,
              patch.object(self.node, "detect_cuda_driver_version", return_value=None),
              patch.object(self.node, "check_runtime_status", return_value={"runtime_ready": True}),
              patch.object(self.install, "download_archive") as download,
              patch.object(sys, "platform", "win32")):
            async with TestClient(TestServer(app)) as client:
                for body, expected in [(archive, "result"), (b"tampered", "error")]:
                    r = await client.post("/runtime?action=archive", data=body, headers={"X-Mie-Tela-Local": "1"})
                    if expected == "result":
                        preview = await self.read_preview(r)
                        self.assertEqual(preview["target"], "Tela v0.5.26 · cu128")
                        verify.assert_not_called()
                        self.assertFalse(self.install.runtime_selection(self.runtime))
                        ack = await client.post("/runtime?action=confirm", headers={"X-Mie-Tela-Token": preview["token"]})
                        self.assertEqual(ack.status, 200)
                    self.assertEqual(json.loads((await r.text()).splitlines()[-1])["event"], expected)
                    self.assertFalse(list(self.runtime.glob("upload-*")))
                    self.assertEqual(self.install.runtime_selection(self.runtime)["active"], release["version"])
            verify.assert_called_once()
            download.assert_not_called()
