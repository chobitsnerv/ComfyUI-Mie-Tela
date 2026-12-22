"""Tela Segment Cache: finished segments are stored under output and reused for the same request."""
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import torch

from _comfy_stubs import load_plugin_module

cache_mod = load_plugin_module("segment_cache")
segment = load_plugin_module("segment_node")
sampler = load_plugin_module("sampler_node")
av = load_plugin_module("av_latent")
cli_media = load_plugin_module("cli_media")


def nested(values):
    return SimpleNamespace(is_nested=True, tensors=values)


def latent(value=0., width=4, steps=12):
    video = torch.full((1, 24, steps, 2, width), float(value))
    frames = segment.video_geometry(video)[2]
    sound = torch.full((1, 32, 2, segment.h3_audio_steps(frames)), float(value))
    return {"samples": nested((video, sound))}


def audio(seed=0):
    generator = torch.Generator().manual_seed(seed)
    return {"sample_rate": 32000, "waveform": torch.randn(1, 2, 52000, generator=generator)}


MODEL = dict(checkpoint="base", text_encoder="enc", video_vae="vae", audio_vae="audio")


class KeyTest(unittest.TestCase):
    def request(self, **overrides):
        base = dict(model=MODEL, mode="Ref2VA", prompt="Bakery", samples=latent(), start_from="empty latent",
                    sampler="euler", steps=6, denoise=1.0, seed=77, references=None,
                    settings={"attention_mode": "default", "vram_budget": "8gb"}, previous=None, history_frames=0,
                    continuation_model=None, original_audio=None, continuation_mode="video_only",
                    drift_control="off", anchor_latent=None, anchor_strength=0.25)
        base.update(overrides)
        return cache_mod.segment_key(**base)

    def test_result_neutral_settings_do_not_change_the_key(self):
        key = self.request()
        self.assertEqual(len(key), 64)
        self.assertEqual(key, self.request(settings={"attention_mode": "default", "vram_budget": "auto", "live_preview": True,
                                                     "retry_on_oom": False, "ram_budget": "4gb", "residency_policy": "Resident",
                                                     "preview_size": 512, "keep_comfy_models": True}))
        # Anchor strength and the anchor latent only count once an anchor mode uses them.
        self.assertEqual(key, self.request(anchor_strength=0.9, anchor_latent=latent(5)))

    def test_result_shaping_inputs_change_the_key(self):
        key = self.request()
        changes = (dict(prompt="Other"), dict(seed=78), dict(steps=8), dict(denoise=0.6), dict(sampler="lcm"),
                   dict(settings={"attention_mode": "spark"}), dict(settings={"attention_mode": "default", "step_cache": "liteca"}),
                   dict(previous=latent(1), history_frames=22), dict(samples=latent(2)), dict(samples=latent(0, width=6)),
                   dict(model={**MODEL, "checkpoint": "other"}), dict(model={**MODEL, "lora_stack": [{"path": "x", "strength": 1}]}),
                   dict(continuation_model=MODEL), dict(drift_control="anchor", anchor_latent=latent(1)),
                   dict(original_audio=audio()), dict(references={"first_frame": torch.zeros(1, 4, 4, 3)}),
                   dict(continuation_mode="audio_video"), dict(start_from="input latent"), dict(mode="FL2VA"))
        for change in changes:
            with self.subTest(change=list(change)):
                self.assertNotEqual(key, self.request(**change))
        anchored = dict(drift_control="anchor", anchor_latent=latent(1))
        self.assertNotEqual(self.request(**anchored), self.request(**anchored, anchor_strength=0.5))
        self.assertNotEqual(self.request(**anchored), self.request(drift_control="anchor", anchor_latent=latent(2)))

    def test_weight_files_are_identified_by_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as folder:
            file = pathlib.Path(folder) / "base.safetensors"
            file.write_bytes(b"1")
            with patch.object(cache_mod.folder_paths, "get_full_path_or_raise", return_value=str(file)):
                first = cache_mod.model_identity({"checkpoint": "base.safetensors", "plato_key": "none"})
                file.write_bytes(b"22")
                second = cache_mod.model_identity({"checkpoint": "base.safetensors", "plato_key": "none"})
        self.assertEqual((first["checkpoint"]["name"], first["checkpoint"]["bytes"], first["plato_key"]), ("base.safetensors", 1, "none"))
        self.assertNotEqual(first["checkpoint"], second["checkpoint"])
        # The stub returns the bare name, which has no file: the name alone identifies the weight.
        self.assertEqual(cache_mod.model_identity({"checkpoint": "missing.safetensors"})["checkpoint"], {"name": "missing.safetensors"})
        self.assertIsNone(cache_mod.model_identity(None))

    def test_digest_handles_nested_tensors_callables_and_objects(self):
        def value(fill):
            return {"x": nested((torch.ones(2), torch.full((2,), fill))), "f": len, "o": SimpleNamespace(a=1), "p": pathlib.Path("a")}
        self.assertEqual(cache_mod.digest(value(0.)), cache_mod.digest(value(0.)))
        self.assertNotEqual(cache_mod.digest(value(0.)), cache_mod.digest(value(1.)))
        half = torch.ones(3, dtype=torch.bfloat16)
        self.assertEqual(cache_mod.digest(half), cache_mod.digest(half.clone()))
        self.assertNotEqual(cache_mod.digest(half), cache_mod.digest(half.float()))

    def test_group_names(self):
        self.assertEqual(cache_mod.cache_group(""), "default")
        self.assertEqual(cache_mod.cache_group(None), "default")
        self.assertEqual(cache_mod.cache_group(" bakery 01 "), "bakery 01")
        self.assertEqual(cache_mod.cache_group("面包店"), "面包店")
        for bad in ("../x", "a/b", "a\\b", ".hidden", "x" * 65, "end.", "a..b", "a:b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cache_mod.cache_group(bad)


class CacheRoundTripTest(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, {"comfy.nested_tensor": SimpleNamespace(NestedTensor=nested)})
        modules.start()
        self.addCleanup(modules.stop)
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for module in (cache_mod, av):
            self.enterContext(patch.object(module.folder_paths, "get_output_directory", return_value=str(self.root)))
        self.args = dict(model=MODEL, mode="Ref2VA", prompt="Bakery", samples=latent(), start_from="empty latent",
                         sampler="euler", steps=6, denoise=1.0, seed=77)
        self.track = audio()
        self.folder = self.root / "mie-tela" / "segments" / "bakery"

    def fake(self, **kw):
        result = latent(3, steps=segment.split_latents(kw["samples"])[0].shape[2])
        return segment.io.NodeOutput({"samples": result["samples"].tensors[0]}, kw["preserved_audio"] or self.track, None, result)

    def run_node(self, options, **overrides):
        return segment.TelaSegmentSamplerV1.execute(**{**self.args, **overrides}, options=options).args

    def test_second_run_reuses_the_stored_segment(self):
        options = segment.TelaSegmentCache.execute("bakery").args[0]
        self.assertEqual(options, {"segment_cache": {"group": "bakery"}})
        with patch.object(segment, "sample_h3", side_effect=self.fake) as run:
            video, sound, result, calls = self.run_node(options)
            self.assertEqual(run.call_count, 1)
            latent_file = next(self.folder.glob("*.safetensors"))
            self.assertTrue(av.is_av_latent_file(latent_file))
            self.assertIn(latent_file.relative_to(self.root).as_posix(), av.output_av_latents())
            manifest = json.loads((self.folder / "manifest.json").read_text(encoding="utf-8"))
            (entry,) = manifest["segments"].values()
            self.assertEqual((entry["file"], entry["render_calls"], entry["seed"], entry["frames"], entry["prompt"]),
                             (latent_file.name, 1, 77, 39, "Bakery"))
            self.assertEqual(entry["audio"], latent_file.name.replace(".safetensors", ".audio.npz"))
            with self.assertLogs(cache_mod.logger, level="INFO") as records:
                again = self.run_node(options)
            self.assertEqual(run.call_count, 1)
            self.assertIn("Segment reused from mie-tela/segments/bakery/", "\n".join(records.output))
        self.assertTrue(torch.equal(again[0]["samples"], video["samples"]))
        self.assertTrue(torch.equal(again[1]["waveform"], sound["waveform"]))
        self.assertEqual(again[1]["sample_rate"], 32000)
        self.assertTrue(again[2]["samples"].is_nested)
        self.assertTrue(torch.equal(again[2]["samples"].tensors[1], result["samples"].tensors[1]))
        self.assertIs(again[2]["_mie_tela_pcm"], again[1])
        self.assertEqual(again[3], calls)
        with patch.object(segment, "sample_h3", side_effect=self.fake) as run:
            self.run_node(options, seed=78)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(len(list(self.folder.glob("*.safetensors"))), 2)
        self.assertFalse(list(self.folder.glob("*.tmp")))

    def test_unreadable_entries_render_again_and_are_replaced(self):
        options = segment.TelaSegmentCache.execute("bakery").args[0]
        with patch.object(segment, "sample_h3", side_effect=self.fake):
            self.run_node(options)
        latent_file = next(self.folder.glob("*.safetensors"))
        latent_file.write_bytes(b"broken")
        with (patch.object(segment, "sample_h3", side_effect=self.fake) as run,
              self.assertLogs(cache_mod.logger, level="WARNING") as records):
            self.run_node(options)
        self.assertEqual(run.call_count, 1)
        self.assertIn("unreadable", "\n".join(records.output))
        self.assertTrue(av.is_av_latent_file(latent_file))
        next(self.folder.glob("*.audio.npz")).unlink()
        with patch.object(segment, "sample_h3", side_effect=self.fake) as run:
            self.run_node(options)
        self.assertEqual(run.call_count, 1)
        self.assertTrue(list(self.folder.glob("*.audio.npz")))

    def test_without_the_node_nothing_is_written(self):
        with patch.object(segment, "sample_h3", side_effect=self.fake):
            segment.TelaSegmentSamplerV1.execute(**self.args)
        self.assertFalse((self.root / "mie-tela").exists())

    def test_lock_waits_for_another_process_and_honours_cancel(self):
        cache = cache_mod.SegmentCache("bakery")
        key = "k" * 64
        held, release = threading.Event(), threading.Event()

        def holder():
            with cache.lock(key):
                held.set()
                release.wait(5)

        thread = threading.Thread(target=holder)
        thread.start()
        self.assertTrue(held.wait(5))
        order = []

        def poll():
            order.append("poll")
            if len(order) == 2:
                release.set()

        with (patch.object(cache_mod.model_management, "throw_exception_if_processing_interrupted", side_effect=poll),
              patch.object(cache_mod, "LOCK_POLL_SECONDS", 0.01),
              self.assertLogs(cache_mod.logger, level="INFO") as records):
            with cache.lock(key):
                order.append("acquired")
        thread.join(5)
        self.assertGreaterEqual(order.count("poll"), 1)
        self.assertEqual(order[-1], "acquired")
        self.assertIn("Waiting for another process", "\n".join(records.output))
        held.clear()
        release.clear()
        thread = threading.Thread(target=holder)
        thread.start()
        self.assertTrue(held.wait(5))
        with (patch.object(cache_mod.model_management, "throw_exception_if_processing_interrupted", side_effect=KeyboardInterrupt),
              patch.object(cache_mod, "LOCK_POLL_SECONDS", 0.01)):
            with self.assertRaises(KeyboardInterrupt):
                with cache.lock(key):
                    pass
        release.set()
        thread.join(5)

    def test_schema_and_guards(self):
        schema = segment.TelaSegmentCache.define_schema()
        self.assertEqual([port["id"] for port in schema.inputs], ["group", "options"])
        self.assertEqual(schema.inputs[0]["default"], "default")
        with self.assertRaises(ValueError):
            segment.TelaSegmentCache.execute("../x")
        with self.assertRaisesRegex(ValueError, "Tela Segment Sampler"):
            cli_media.runtime_values({"segment_cache": {"group": "x"}}, h3=True, frames=124)
        with self.assertRaisesRegex(ValueError, "Tela Segment Sampler"):
            sampler.sample_h3(samples=latent(), start_from="empty latent", model_type="FL2VA", checkpoint="c", prompt="p",
                              sampler="euler", steps=6, denoise=1.0, seed=1, segment_cache={"group": "x"})


if __name__ == "__main__":
    unittest.main()
