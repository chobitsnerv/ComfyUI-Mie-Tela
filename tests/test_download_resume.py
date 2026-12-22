"""Resumable Tela runtime downloads: Range and If-Range on retry, restarts, and the install flow."""

import hashlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import install


class FakeResponse:
    def __init__(self, body, *, status=200, headers=None, fail_after=None):
        self.body, self.status, self.headers = io.BytesIO(body), status, headers or {}
        self.fail_after, self.sent = fail_after, 0

    def read(self, size):
        if self.fail_after is not None:
            if self.sent >= self.fail_after:
                raise OSError("connection reset by peer")
            size = min(size, self.fail_after - self.sent)
        chunk = self.body.read(size)
        self.sent += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def request_headers(request):
    return {key.lower(): value for key, value in (request.header_items() if hasattr(request, "header_items") else [])}


def fake_server(payload, *, etag='"v1"', honour_range=True, fail_first_after=None):
    """A urlopen stand-in that serves payload, honours Range like a CDN, and records every request's headers."""
    calls = []

    def urlopen(request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else request
        headers = request_headers(request)
        calls.append(headers)
        wanted = headers.get("range")
        if wanted and honour_range:
            start = int(wanted.split("=")[1].rstrip("-"))
            if start >= len(payload):
                raise HTTPError(url, 416, "Range Not Satisfiable", {}, None)
            body = payload[start:]
            return FakeResponse(body, status=206, headers={
                "Content-Range": f"bytes {start}-{len(payload) - 1}/{len(payload)}",
                "Content-Length": str(len(body)), "ETag": etag})
        fail = fail_first_after if len(calls) == 1 else None
        return FakeResponse(payload, status=200, headers={"Content-Length": str(len(payload)), "ETag": etag},
                            fail_after=fail)
    return urlopen, calls


class ResumableDownloadTest(unittest.TestCase):
    CHUNK = 64 * 1024

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        self.payload = bytes(range(256)) * (12 * 1024)  # 3 MiB
        self.url = "https://example.test/tela.zip"
        self.release = {"name": "tela.zip", "url": self.url}
        self.target = self.root / "tela.zip"
        self.partial = self.root / "tela.zip.part"

    def download(self, urlopen, events=None):
        with patch.object(install, "urlopen", side_effect=urlopen):
            install.download_archive(self.url, self.target, events.append if events is not None else None,
                                     chunk_size=self.CHUNK, partial=self.partial)

    def test_interrupted_download_resumes_with_range_and_if_range(self):
        urlopen, calls = fake_server(self.payload, fail_first_after=1024 * 1024)
        events = []
        with self.assertRaises(OSError):
            self.download(urlopen, events)
        self.assertNotIn("range", calls[0])
        self.assertEqual(self.partial.stat().st_size, 1024 * 1024)
        state = json.loads(install.partial_state_path(self.partial).read_text(encoding="utf-8"))
        self.assertEqual((state["url"], state["etag"], state["total"]), (self.url, '"v1"', len(self.payload)))
        self.assertEqual(events[-1]["received"], 1024 * 1024)
        self.assertNotIn("resumed", events[-1])
        self.assertEqual(install.partial_download(self.root, self.release),
                         {"path": str(self.partial), "received": 1024 * 1024, "total": len(self.payload)})
        events = []
        self.download(urlopen, events)
        self.assertEqual((calls[1]["range"], calls[1]["if-range"]), ("bytes=1048576-", '"v1"'))
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertFalse(self.partial.exists())
        self.assertFalse(install.partial_state_path(self.partial).exists())
        self.assertEqual((events[0]["resumed"], events[0]["received"]), (1024 * 1024, 1024 * 1024 + self.CHUNK))
        self.assertEqual((events[-1]["received"], events[-1]["total"]), (len(self.payload), len(self.payload)))
        self.assertIsNone(install.partial_download(self.root, self.release))

    def test_server_ignoring_range_restarts_from_zero(self):
        urlopen, calls = fake_server(self.payload, honour_range=False, fail_first_after=512 * 1024)
        with self.assertRaises(OSError):
            self.download(urlopen)
        events = []
        self.download(urlopen, events)
        self.assertEqual(calls[1]["range"], "bytes=524288-")
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertNotIn("resumed", events[0])
        self.assertEqual(events[0]["received"], self.CHUNK)

    def test_unsatisfiable_range_discards_the_partial_and_fetches_again(self):
        # A partial file longer than the archive, for example after the release changed: the server answers 416.
        self.partial.write_bytes(b"x" * (len(self.payload) + 10))
        install.write_partial_state(self.partial, self.url, {"ETag": '"old"'}, 0)
        urlopen, calls = fake_server(self.payload)
        self.download(urlopen)
        self.assertEqual([("range" in call) for call in calls], [True, False])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_partial_of_another_url_or_a_complete_file_is_not_resumed(self):
        self.partial.write_bytes(self.payload[:100])
        install.write_partial_state(self.partial, "https://example.test/other.zip", {}, len(self.payload))
        urlopen, calls = fake_server(self.payload)
        self.download(urlopen)
        self.assertNotIn("range", calls[0])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.partial.write_bytes(self.payload)
        install.write_partial_state(self.partial, self.url, {}, len(self.payload))
        self.assertEqual(install.read_partial(self.partial, self.url), (0, None))
        self.assertIsNone(install.partial_download(self.root, self.release))
        self.assertIsNone(install.partial_download(self.root, None))

    def test_range_starting_elsewhere_is_retried_once_without_range(self):
        calls = []

        def urlopen(request, timeout=None):
            headers = request_headers(request)
            calls.append(headers)
            if "range" in headers:
                return FakeResponse(self.payload[10:], status=206, headers={
                    "Content-Range": f"bytes 10-{len(self.payload) - 1}/{len(self.payload)}"})
            return FakeResponse(self.payload, status=200, headers={"Content-Length": str(len(self.payload))})

        self.partial.write_bytes(self.payload[:4096])
        install.write_partial_state(self.partial, self.url, {"ETag": '"v1"'}, len(self.payload))
        self.download(urlopen)
        self.assertEqual([("range" in call) for call in calls], [True, False])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_short_body_keeps_the_partial_for_the_next_attempt(self):
        def urlopen(request, timeout=None):
            return FakeResponse(self.payload[:2048], status=200, headers={"Content-Length": str(len(self.payload))})

        with self.assertRaisesRegex(RuntimeError, "ended after 2048 of"):
            self.download(urlopen)
        self.assertEqual(self.partial.stat().st_size, 2048)
        self.assertFalse(self.target.exists())
        self.assertEqual(install.partial_download(self.root, self.release)["received"], 2048)

    def test_plain_file_responses_without_status_still_download(self):
        with patch.object(install, "urlopen", return_value=io.BytesIO(self.payload)) as request:
            install.download_archive(self.url, self.target, partial=self.partial)
        request.assert_called_once_with(self.url, timeout=60)
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertFalse(self.partial.exists())

    def package(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for file in (*install.REQUIRED_WINDOWS_FILES, "bin/h3.dll"):
                archive.writestr(file, "fixture" * 2000)
        package = data.getvalue()
        release = dict(version="v0.4.8", name="tela-windows-x86_64.zip", url=self.url,
                       sha256=hashlib.sha256(package).hexdigest())
        return package, release

    def test_install_runtime_resumes_after_a_dropped_connection(self):
        package, release = self.package()
        urlopen, calls = fake_server(package, fail_first_after=len(package) // 2)
        runtime = self.root / ".runtime"
        with patch.object(install, "urlopen", side_effect=urlopen):
            with self.assertRaises(OSError):
                install.install_runtime(runtime, release)
            partial = install.partial_path(runtime, release)
            self.assertEqual(partial.stat().st_size, len(package) // 2)
            self.assertEqual(install.partial_download(runtime, release)["received"], len(package) // 2)
            target = install.install_runtime(runtime, release)
        self.assertTrue((target / "bin" / "h3.dll").is_file())
        self.assertEqual(calls[1]["range"], f"bytes={len(package) // 2}-")
        self.assertFalse(partial.exists())
        self.assertIsNone(install.partial_download(runtime, release))

    def test_stale_partial_is_removed_when_the_archive_comes_from_elsewhere(self):
        package, release = self.package()
        runtime = self.root / ".runtime"
        runtime.mkdir()
        (runtime / release["name"]).write_bytes(package)
        partial = install.partial_path(runtime, release)
        partial.write_bytes(package[:100])
        install.write_partial_state(partial, self.url, {}, len(package))
        with patch.object(install, "urlopen") as request:
            target = install.install_runtime(runtime, release)
        request.assert_not_called()
        self.assertTrue((target / "bin" / "tela.exe").is_file())
        self.assertFalse(partial.exists())


class StalePartialCleanupTest(unittest.TestCase):
    def test_cleanup_lists_partials_no_approved_release_resumes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            runtime = root / ".runtime"
            runtime.mkdir()
            release = dict(version="v0.4.8", name="tela-windows-x86_64.zip", url="https://example.test/tela.zip",
                           sha256="0" * 64)
            current = install.partial_path(runtime, release)
            current.write_bytes(b"x" * 10)
            install.write_partial_state(current, release["url"], {"ETag": '"v1"'}, 100)
            stale = runtime / "tela-windows-x86_64-cu134.zip.part"
            stale.write_bytes(b"x" * 10)
            install.write_partial_state(stale, "https://example.test/old.zip", {}, 100)
            orphan = runtime / "orphan.zip.part"
            orphan.write_bytes(b"x")
            (runtime / "broken.zip.part.json").write_text("{", encoding="utf-8")
            candidates = install.cleanup_candidates(root, release)
            self.assertEqual(sorted(path.name for path in candidates),
                             ["broken.zip.part.json", "orphan.zip.part", "tela-windows-x86_64-cu134.zip.part",
                              "tela-windows-x86_64-cu134.zip.part.json"])
            with patch.object(install, "load_runtime_release", return_value=release):
                self.assertEqual(install.cleanup_runtime(root, apply=True), 4)
            self.assertEqual(sorted(path.name for path in runtime.iterdir()),
                             ["tela-windows-x86_64.zip.part", "tela-windows-x86_64.zip.part.json"])


if __name__ == "__main__":
    unittest.main()
