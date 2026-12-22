"""Tela Save AV Latent / Tela Load AV Latent: Tela's tela_av_latent_v1 safetensors files under ComfyUI output."""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import torch

from _comfy_stubs import load_plugin_module

av = load_plugin_module("av_latent")
output = load_plugin_module("output_latent")


def nested(video, audio):
    return types.SimpleNamespace(is_nested=True, tensors=(video, audio))


class AVLatentFileTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "output"
        self.root.mkdir()
        self.enterContext(patch.object(av.folder_paths, "get_output_directory", return_value=str(self.root)))
        module = types.ModuleType("comfy.nested_tensor")
        module.NestedTensor = lambda tensors: nested(*tensors)
        self.enterContext(patch.dict(sys.modules, {"comfy.nested_tensor": module}))
        self.video = torch.arange(24 * 7 * 4 * 6, dtype=torch.float32).reshape(1, 24, 7, 4, 6)   # 22 frames, 96 × 64
        self.audio = torch.linspace(-1, 1, 32 * 2 * 37).reshape(1, 32, 2, 37)                    # 37 steps = 22 frames

    def test_save_then_load_keeps_video_audio_and_metadata(self):
        result = av.TelaSaveAVLatent.execute({"samples": nested(self.video, self.audio)}, "latents/Tela/av_latent")
        self.assertEqual(result.args[0], "latents/Tela/av_latent_00001_.safetensors")
        self.assertIn("22 frames at 96 × 64, 37 audio steps", result.ui["text"][0])
        path = self.root / result.args[0]
        header = av.read_header(path)
        self.assertEqual(header["video"]["shape"], [24, 7, 4, 6])
        self.assertEqual(header["audio"]["shape"], [32, 2, 37])
        metadata = header["__metadata__"]
        self.assertEqual((metadata["format"], metadata["family"]), ("tela_av_latent_v1", "h3"))
        facts = json.loads(metadata["tela"])
        self.assertEqual((facts["plugin"], facts["width"], facts["height"], facts["frames"], facts["audio_steps"]),
                         ("ComfyUI-Mie-Tela", 96, 64, 22, 37))
        self.assertRegex(facts["plugin_version"], r"^\d+\.\d+")
        self.assertEqual(av.output_av_latents(), ["latents/Tela/av_latent_00001_.safetensors"])
        self.assertEqual(av.TelaLoadAVLatent.define_schema().inputs[0]["options"],
                         [av.SELECT, "latents/Tela/av_latent_00001_.safetensors"])
        self.assertIs(av.TelaLoadAVLatent.validate_inputs(result.args[0]), True)
        loaded = av.TelaLoadAVLatent.execute(result.args[0])
        video_latent, av_latent = loaded.args
        self.assertTrue(torch.equal(video_latent["samples"], self.video))
        self.assertTrue(av_latent["samples"].is_nested)
        self.assertTrue(torch.equal(av_latent["samples"].tensors[1], self.audio))
        # A second save continues the counter instead of overwriting.
        again = av.TelaSaveAVLatent.execute({"samples": self.video}, "latents/Tela/av_latent")
        self.assertEqual(again.args[0], "latents/Tela/av_latent_00002_.safetensors")

    def test_video_only_files_block_the_av_output(self):
        result = av.TelaSaveAVLatent.execute({"samples": self.video}, "clips/take")
        self.assertEqual(result.args[0], "clips/take_00001_.safetensors")
        self.assertIn("no audio latent", result.ui["text"][0])
        self.assertNotIn("audio", av.read_header(self.root / result.args[0]))
        video_latent, av_latent = av.TelaLoadAVLatent.execute(result.args[0]).args
        self.assertEqual(tuple(video_latent["samples"].shape), (1, 24, 7, 4, 6))
        self.assertIsInstance(av_latent, av.ExecutionBlocker)

    def test_workflow_metadata_follows_save_latent(self):
        hidden = types.SimpleNamespace(prompt={"3": {"class_type": "MieTelaSaveAVLatent"}},
                                       extra_pnginfo={"workflow": {"nodes": [], "links": []}})
        with patch.object(av.TelaSaveAVLatent, "hidden", hidden):
            result = av.TelaSaveAVLatent.execute({"samples": self.video}, "meta")
        metadata = av.read_header(self.root / result.args[0])["__metadata__"]
        self.assertEqual(json.loads(metadata["prompt"]), hidden.prompt)
        self.assertEqual(json.loads(metadata["workflow"]), hidden.extra_pnginfo["workflow"])
        self.assertEqual(av.workflow_metadata(types.SimpleNamespace(prompt=None, extra_pnginfo=None)), {})

    def test_invalid_latents_and_prefixes_are_rejected_before_writing(self):
        still = torch.zeros((1, 24, 1, 4, 6))
        with self.assertRaisesRegex(ValueError, "5 × n \\+ 2"):
            av.TelaSaveAVLatent.execute({"samples": still}, "x")
        with self.assertRaisesRegex(ValueError, "filename prefix"):
            av.TelaSaveAVLatent.execute({"samples": self.video}, "   ")
        with self.assertRaises(Exception):
            av.TelaSaveAVLatent.execute({"samples": self.video}, "../escape")
        self.assertEqual(list(self.root.rglob("*.safetensors")), [])

    def test_listing_skips_foreign_safetensors_and_loading_checks_shapes(self):
        from safetensors.torch import save_file

        (self.root / "weights").mkdir()
        save_file({"weight": torch.zeros(3)}, str(self.root / "weights" / "lora.safetensors"))
        (self.root / "truncated.safetensors").write_bytes(b"\x05\x00")
        (self.root / "junk.safetensors").write_bytes(struct.pack("<Q", 4) + b"abcd")
        (self.root / "huge.safetensors").write_bytes(struct.pack("<Q", 1 << 40) + b"{}")
        save_file({"video": torch.zeros((24, 6, 4, 4))}, str(self.root / "bad_t.safetensors"),
                  metadata={"format": "tela_av_latent_v1"})
        save_file({"video": torch.zeros((24, 7, 4, 4)), "audio": torch.zeros((16, 2, 37))},
                  str(self.root / "bad_audio.safetensors"), metadata={"format": "tela_av_latent_v1"})
        save_file({"video": torch.zeros((24, 7, 4, 4)), "audio": torch.zeros((32, 2, 40))},
                  str(self.root / "cli_grid.safetensors"), metadata={"format": "tela_av_latent_v1", "family": "h3"})
        self.assertEqual(av.output_av_latents(), ["bad_audio.safetensors", "bad_t.safetensors", "cli_grid.safetensors"])
        self.assertIsNone(av.read_header(self.root / "truncated.safetensors"))
        self.assertIsNone(av.read_header(self.root / "junk.safetensors"))
        self.assertIsNone(av.read_header(self.root / "huge.safetensors"))
        self.assertIn("not a tela_av_latent_v1 file", av.TelaLoadAVLatent.validate_inputs("weights/lora.safetensors"))
        for value in (av.SELECT, "", "video.latent", "../x.safetensors", "C:/x.safetensors", "missing.safetensors"):
            with self.subTest(value=value):
                self.assertIsInstance(av.TelaLoadAVLatent.validate_inputs(value), str)
        with self.assertRaisesRegex(ValueError, "5 × n \\+ 2"):
            av.TelaLoadAVLatent.execute("bad_t.safetensors")
        with self.assertRaisesRegex(ValueError, "\\[32, 2, steps\\]"):
            av.TelaLoadAVLatent.execute("bad_audio.safetensors")
        # A CLI file on the exact 40 Hz grid is trimmed to the plugin's rounded grid (37 steps for 22 frames).
        _, av_latent = av.TelaLoadAVLatent.execute("cli_grid.safetensors").args
        self.assertEqual(tuple(av_latent["samples"].tensors[1].shape), (1, 32, 2, 37))

    def test_fingerprint_changes_with_the_file(self):
        result = av.TelaSaveAVLatent.execute({"samples": self.video}, "fp")
        name = result.args[0]
        before = av.TelaLoadAVLatent.fingerprint_inputs(name)
        path = self.root / name
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 2_000_000_000))
        self.assertNotEqual(before, av.TelaLoadAVLatent.fingerprint_inputs(name))
        # The .latent loader keeps its own list and suffix.
        self.assertEqual(output.output_latents(), [])


if __name__ == "__main__":
    unittest.main()
