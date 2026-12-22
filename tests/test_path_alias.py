"""ASCII aliases for model paths the Windows code page cannot carry."""
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import Mock, patch

from _comfy_stubs import load_plugin_module

alias = load_plugin_module("path_alias")
worker = load_plugin_module("latent_worker")

ascii_only = str.isascii


class AsciiAliasTest(unittest.TestCase):
    def make_file(self, root, folder="中文模型", name="权重.safetensors"):
        folder_path = pathlib.Path(root) / folder
        folder_path.mkdir(parents=True, exist_ok=True)
        target = folder_path / name
        target.write_bytes(b"weights")
        return target

    def test_paths_the_code_page_carries_pass_through_untouched(self):
        self.assertEqual(alias.ascii_alias("F:/中文/h3.safetensors", representable=lambda text: True), "F:/中文/h3.safetensors")
        self.assertEqual(alias.ascii_alias("F:/plain/h3.safetensors", representable=ascii_only), "F:/plain/h3.safetensors")

    def test_a_missing_file_is_reported_instead_of_aliased(self):
        with self.assertRaisesRegex(ValueError, "checkpoint path.*does not exist.*missing"):
            alias.ascii_alias("F:/中文/missing.safetensors", "checkpoint", representable=ascii_only)

    def test_the_short_name_wins_when_windows_keeps_one(self):
        with tempfile.TemporaryDirectory() as root:
            target = self.make_file(root)
            short = pathlib.Path(root) / "ZHONGW~1" / "QUANZ~1.SAF"
            short.parent.mkdir()
            short.write_bytes(b"stand-in for the 8.3 name")
            seen = []
            result = alias.ascii_alias(str(target), representable=ascii_only, short_name=lambda path: seen.append(path) or str(short),
                                       link=Mock(side_effect=AssertionError("no link needed")))
            self.assertEqual((result, seen), (str(short), [str(target)]))
            # A short name that is still non-ASCII, or the long name itself, does not count.
            for useless in (str(target), str(pathlib.Path(root) / "中~1" / "QUANZ~1.SAF")):
                with self.assertRaises(ValueError):
                    alias.ascii_alias(str(target), representable=ascii_only, short_name=lambda path, value=useless: value,
                                      roots=[], link=Mock(side_effect=OSError("no")), junction=Mock(side_effect=OSError("no")))

    @unittest.skipUnless(os.name == "nt", "hard links and junctions are exercised on Windows")
    def test_a_hard_link_in_an_ascii_folder_is_made_once_and_listed(self):
        with tempfile.TemporaryDirectory() as root:
            target = self.make_file(root)
            alias_root = pathlib.Path(root) / "alias"
            result = alias.ascii_alias(str(target), "checkpoint", roots=[alias_root], representable=ascii_only,
                                       short_name=lambda path: None)
            self.assertTrue(result.isascii())
            self.assertTrue(result.startswith(str(alias_root)))
            self.assertTrue(result.endswith(".safetensors"))
            self.assertTrue(os.path.samefile(result, target))
            manifest = json.loads((alias_root / alias.MANIFEST).read_text(encoding="utf-8"))
            self.assertEqual(manifest[result]["target"], str(target))
            self.assertEqual(manifest[result]["kind"], "hardlink")
            again = alias.ascii_alias(str(target), "checkpoint", roots=[alias_root], representable=ascii_only,
                                      short_name=lambda path: None, link=Mock(side_effect=AssertionError("already linked")))
            self.assertEqual(again, result)
            # Once the model is gone its alias is pruned on the next request for another file.
            target.unlink()
            other = self.make_file(root, "另一个", "other.safetensors")
            alias.ascii_alias(str(other), roots=[alias_root], representable=ascii_only, short_name=lambda path: None)
            self.assertFalse(pathlib.Path(result).exists())
            self.assertNotIn(result, json.loads((alias_root / alias.MANIFEST).read_text(encoding="utf-8")))

    @unittest.skipUnless(os.name == "nt", "hard links and junctions are exercised on Windows")
    def test_a_junction_to_the_folder_serves_ascii_file_names_when_links_fail(self):
        with tempfile.TemporaryDirectory() as root:
            target = self.make_file(root, "中文模型", "h3.safetensors")
            alias_root = pathlib.Path(root) / "alias"
            result = alias.ascii_alias(str(target), roots=[alias_root], representable=ascii_only, short_name=lambda path: None,
                                       link=Mock(side_effect=OSError(1, "not supported")))
            self.assertTrue(result.isascii())
            self.assertEqual(pathlib.Path(result).name, "h3.safetensors")
            self.assertTrue(os.path.samefile(result, target))
            manifest = json.loads((alias_root / alias.MANIFEST).read_text(encoding="utf-8"))
            self.assertEqual(manifest[str(pathlib.Path(result).parent)]["kind"], "junction")
            self.assertEqual(alias.prune_aliases(alias_root), 0)
            target.unlink()
            target.parent.rmdir()
            self.assertEqual(alias.prune_aliases(alias_root), 1)
            self.assertFalse(pathlib.Path(result).parent.exists())

    def test_without_any_way_out_the_error_names_every_attempt(self):
        with tempfile.TemporaryDirectory() as root:
            target = self.make_file(root)
            with self.assertRaisesRegex(ValueError, "lora path.*No ASCII alias could be made.*not supported.*8.3 short names"):
                alias.ascii_alias(str(target), "lora", roots=[pathlib.Path(root) / "alias"], representable=ascii_only,
                                  short_name=lambda path: None, link=Mock(side_effect=OSError(1, "not supported")),
                                  junction=Mock(side_effect=AssertionError("non-ASCII file names cannot use a junction")))

    def test_alias_roots_prefer_the_files_own_volume_and_skip_non_ascii_folders(self):
        with patch.dict(os.environ, {"ProgramData": "C:\\ProgramData", "LOCALAPPDATA": "C:\\Users\\用户\\AppData\\Local",
                                     "TEMP": "C:\\Temp"}, clear=False):
            roots = alias.alias_roots(pathlib.PureWindowsPath("D:/模型/h3.safetensors")) if os.name == "nt" else None
        if os.name != "nt":
            self.skipTest("Windows drives")
        self.assertEqual([str(root) for root in roots],
                         ["D:\\MieTelaAlias", "C:\\ProgramData\\MieTelaAlias", "C:\\Temp\\MieTelaAlias"])

    def test_code_page_round_trip_is_the_test_on_windows(self):
        self.assertTrue(alias.code_page_representable("C:/models/h3.safetensors"))
        if os.name == "nt":
            try:
                "🧪".encode("mbcs")
            except UnicodeEncodeError:
                self.assertFalse(alias.code_page_representable("C:/🧪/h3.safetensors"))


class WorkerPathOptionTest(unittest.TestCase):
    def test_lora_values_are_split_into_path_and_strength(self):
        self.assertEqual(worker.split_path_option("lora", "F:/中文/l.safetensors:0.4:branch"), ("F:/中文/l.safetensors", ":0.4:branch"))
        self.assertEqual(worker.split_path_option("lora", "F:/中文/l.safetensors:1"), ("F:/中文/l.safetensors", ":1"))
        self.assertEqual(worker.split_path_option("lora", "F:/中文/l.safetensors"), ("F:/中文/l.safetensors", ""))
        self.assertEqual(worker.split_path_option("lora", "none"), ("none", ""))
        self.assertEqual(worker.split_path_option("checkpoint", "F:/a:b/c.safetensors"), ("F:/a:b/c.safetensors", ""))

    @unittest.skipUnless(os.name == "nt", "Windows path options")
    def test_path_options_are_aliased_for_both_bindings(self):
        calls = []

        def fake_alias(path, key):
            calls.append((path, key))
            return "D:/MieTelaAlias/file_abc.safetensors" if path.startswith("F:/中文") else path

        with patch.object(worker, "ascii_alias", fake_alias):
            self.assertEqual(worker.native_path_option("checkpoint=F:/中文/h3.safetensors", utf8=True),
                             b"checkpoint=D:/MieTelaAlias/file_abc.safetensors")
            self.assertEqual(worker.native_path_option("lora=F:/中文/l.safetensors:0.4:branch", utf8=False),
                             b"lora=D:/MieTelaAlias/file_abc.safetensors:0.4:branch")
            self.assertEqual(worker.native_path_option("prompt=中文", utf8=False), "prompt=中文".encode("utf-8"))
            self.assertEqual(worker.native_path_option("lora=none", utf8=True), b"lora=none")
            self.assertEqual(calls, [("F:/中文/h3.safetensors", "checkpoint"), ("F:/中文/l.safetensors", "lora"), ("none", "lora")])
            unified = worker._TelaSymbols(Mock())
            argv = worker.native_options(["checkpoint=F:/中文/h3.safetensors", "seed=1"], unified)
            self.assertEqual(list(argv), [b"checkpoint=D:/MieTelaAlias/file_abc.safetensors", b"seed=1"])
            argv = worker.native_options(["checkpoint=F:/plain/h3.safetensors"], Mock())
            self.assertEqual(list(argv), ["checkpoint=F:/plain/h3.safetensors".encode("mbcs")])

    def test_alias_errors_surface_as_value_errors_from_the_option(self):
        if os.name != "nt":
            self.skipTest("Windows path options")
        with patch.object(worker, "ascii_alias", side_effect=ValueError("cannot represent the checkpoint path")):
            with self.assertRaisesRegex(ValueError, "checkpoint path"):
                worker.native_path_option("checkpoint=F:/🧪/h3.safetensors", utf8=True)


if __name__ == "__main__":
    unittest.main()
