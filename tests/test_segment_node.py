import json
from pathlib import Path
import sys
import unittest
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock, patch

import torch

from _comfy_stubs import load_plugin_module

segment = load_plugin_module("segment_node")
sampler = load_plugin_module("sampler_node")


def nested(values):
    return SimpleNamespace(is_nested=True, tensors=values)


def latent(value=0., width=4, steps=12):
    video = torch.full((1, 24, steps, 2, width), float(value))
    frames = segment.video_geometry(video)[2]
    sound = torch.full((1, 32, 2, segment.h3_audio_steps(frames)), float(value))
    return {"samples": nested((video, sound))}


def audio():
    return {"sample_rate": 32000, "waveform": torch.randn(1, 2, 52000)}


class SegmentTest(unittest.TestCase):
    def test_shared_controls_in_both_bakery_workflows(self):
        examples = Path(__file__).parents[1] / "example_workflows"
        for name in ("Tela Segment Continuation.json", "Tela Segment Two Stage.json"):
            graph = json.loads((examples / name).read_text(encoding="utf-8"))
            nodes = {n["id"]: n for n in graph["nodes"]}
            inputs = {(dst, nodes[dst]["inputs"][slot]["name"]): (src, port)
                      for _, src, port, dst, slot, _ in graph["links"]}
            self.assertEqual(nodes[7]["type"], "MieTelaContinuationSettings")
            self.assertEqual(inputs[7, "samples"], (5, 0))
            # V9 can read named widget values instead of the positional array.
            self.assertIn("pika_h3_flex_fl2va", nodes[1]["widgets_values"][0])
            self.assertEqual(nodes[1]["widgets_values_named"]["lora"], nodes[1]["widgets_values"][0])
            video_vae = nodes[2]["widgets_values_named"]["video_vae"]
            self.assertIn("video_vae_int8_convrot", video_vae)
            for model in (n for n in graph["nodes"] if n["type"] == "MieTelaH3Models"):
                self.assertEqual(model["widgets_values"][2], video_vae)
                self.assertEqual(model["widgets_values_named"]["video_vae"], video_vae)
            self.assertEqual(nodes[51]["widgets_values"][0], video_vae)
            self.assertEqual(nodes[51]["widgets_values_named"]["vae_name"], video_vae)
            self.assertEqual(inputs[52, "vae"], (51, 0))
            for stage in (11, 21, 31):
                self.assertEqual(nodes[stage]["widgets_values"][2:5], ["pika_6", 6, 1])
                settings = nodes[stage]["widgets_values_named"]
                self.assertEqual((settings["sampler"], settings["steps"], settings["denoise"]),
                                 ("pika_6", 6, 1))
            notes = "\n".join(node["widgets_values"][0] for node in graph["nodes"]
                              if node["type"] == "MarkdownNote" and node["pos"][0] < nodes[7]["pos"][0])
            for label in ("continuation_mode", "drift_control", "anchor_strength", "history_frames",
                          "25", "1.625", "3.542"):
                self.assertIn(label, notes)
            for n in (21, 31):
                self.assertEqual(inputs[n, "previous"], (n - 10, 2))
                for port, key in enumerate(("drift_control", "anchor_strength", "continuation_mode", "history_frames")):
                    self.assertEqual(inputs[n, key], (7, port))
                for dest, key, port in ((n+3, "index", 4), (n+3, "amount", 5),
                                        (n+5, "start_index", 6), (n+5, "duration", 7)):
                    self.assertEqual(inputs[dest, key], (7, port))
                if n + 2 in nodes:
                    self.assertEqual(inputs[n+2, "previous"], (n - 8, 2))
                    self.assertEqual(inputs[n+2, "original_audio"], (n, 1))
                    self.assertEqual(inputs[n+2, "continuation_mode"], (7, 2))
                    self.assertEqual(inputs[n+2, "history_frames"], (7, 3))

    def setUp(self):
        modules = patch.dict(sys.modules, {"comfy.nested_tensor": SimpleNamespace(NestedTensor=nested)})
        modules.start()
        self.addCleanup(modules.stop)
        self.args = dict(model=dict(checkpoint="base", text_encoder="enc", video_vae="vae", audio_vae="audio"),
                         mode="Ref2VA", prompt="Bakery", samples=latent(), start_from="empty latent",
                         sampler="euler", steps=6, denoise=1.0, seed=77)
        self.track = audio()

    def run_node(self, **kw):
        return segment.TelaSegmentSamplerV1.execute(**(self.args | kw)).args

    def fake(self, **kw):
        av = latent(3, steps=segment.split_latents(kw["samples"])[0].shape[2])
        return segment.io.NodeOutput({"samples": av["samples"].tensors[0]},
                                     kw["preserved_audio"] or self.track, None, av)

    def test_contract(self):
        # H3 Engine and saved workflows depend on this. New inputs stay optional and go to the end.
        schema = segment.TelaSegmentSamplerV1.define_schema()
        self.assertEqual(schema.node_id, "MieTelaSegmentSamplerV1")
        # ComfyUI reports a display name in place of the ID, and H3 Engine reads that field.
        self.assertEqual([(p.get("display_name") or p.id, p.io_type) for p in schema.outputs], [
            ("video_latent", "LATENT"), ("audio", "AUDIO"), ("av_latent", "LATENT"), ("render_calls", "INT")])
        required = [("model", "MIE_TELA_MODEL"), ("mode", "COMBO"), ("prompt", "STRING"), ("samples", "LATENT"),
                    ("start_from", "COMBO"), ("sampler", "COMBO"), ("steps", "INT"), ("denoise", "FLOAT"),
                    ("seed", "INT")]
        released = required + [
            ("references", "MIE_TELA_FL2VA_REFERENCES,MIE_TELA_REF2VA_REFERENCES"), ("options", "MIE_TELA_OPTIONS"),
            ("previous", "LATENT"), ("history_frames", "INT"), ("original_audio", "AUDIO"),
            ("continuation_model", "MIE_TELA_MODEL"), ("scheduler", "COMBO"), ("video_shift", "FLOAT"),
            ("audio_shift", "FLOAT"), ("sigmas", "SIGMAS"), ("sampler_override", "SAMPLER"),
            ("continuation_mode", "COMBO"), ("drift_control", "COMBO"), ("anchor_latent", "LATENT"),
            ("anchor_strength", "FLOAT")]
        self.assertEqual([(p.id, p.io_type) for p in schema.inputs][:len(released)], released)
        self.assertEqual([p.id for p in schema.inputs if not p.get("optional")], [name for name, _ in required])
        options = {p.id: p["options"] for p in schema.inputs if p.io_type == "COMBO"}
        for name, choices in (("mode", {"Ref2VA", "FL2VA"}), ("start_from", {"empty latent", "input latent"}),
                              ("sampler", {"pika_6", "euler", "lcm", "piflow"}),
                              ("scheduler", {"default", "simple", "karras"}),
                              ("continuation_mode", {"video_only", "audio_video", "audio_only"}),
                              ("drift_control", {"off", "dynamic", "dynamic_anchor", "anchor"})):
            self.assertLessEqual(choices, set(options[name]), name)
        self.assertFalse({"plan", "scene_id", "asset_collection", "scene_references"} &
                         {p["id"] for p in schema.inputs})

    def test_plato_key_follows_the_selected_continuation_model(self):
        donor = dict(self.args["model"], plato_key="test.safetensors")
        with patch.object(segment, "sample_h3", side_effect=self.fake) as run:
            self.run_node(model=donor)
            self.assertEqual(run.call_args.kwargs["plato_key"], "test.safetensors")
            run.reset_mock()
            self.run_node(previous=latent(7), history_frames=22, continuation_model=donor)
            initial, replay = (call.kwargs for call in run.call_args_list)
            self.assertNotIn("plato_key", initial)
            self.assertEqual(replay["start_from"], "input latent")
            self.assertEqual(replay["plato_key"], "test.safetensors")

    def test_cut_and_continuation(self):
        with patch.object(segment, "sample_h3", side_effect=self.fake) as sample:
            result = self.run_node()
            self.assertEqual(result[3], 1)
            self.assertIs(result[1], self.track)
            self.assertIs(result[0]["samples"], result[2]["samples"].tensors[0])
            self.assertFalse(sample.call_args.kwargs["decode_images"])
            sample.reset_mock()
            refs = {"reference_image": torch.rand(1, 16, 16, 3)}
            result = self.run_node(previous=latent(7), history_frames=22,
                                   continuation_model={"checkpoint": "other"}, references=refs)
            self.assertEqual(result[3], 2)
            self.assertEqual(sample.call_count, 2)
            initial, replay = (c.kwargs for c in sample.call_args_list)
            self.assertEqual(initial["checkpoint"], "base")
            self.assertEqual(replay["checkpoint"], "other")
            self.assertEqual(replay["start_from"], "input latent")
            self.assertIs(replay["reference_image"], refs["reference_image"])
            self.assertIs(replay["preserved_audio"], self.track)
            prepared = replay["samples"]
            self.assertEqual(prepared["noise_mask"].flatten().tolist(), [0]*7+[1]*5)
            video, sound = segment.split_latents(prepared)
            self.assertTrue(torch.all(video[:, :, :7] == 7))
            self.assertTrue(torch.all(video[:, :, 7:] == 0))
            self.assertTrue(torch.all(sound == 3))

    def test_shared_continuation_controls_linked_and_resolved(self):
        validate = segment.TelaSegmentSamplerV1.validate_inputs
        self.assertTrue(validate(None, "empty latent"))
        self.assertTrue(validate("audio_video", None))
        self.assertEqual(validate("invalid"), "Unknown continuation_mode.")
        control = segment.TelaContinuationSettings.execute
        for history, start in [(5, 2), (22, 7), (39, 12), (124, 37)]:
            out = control(latent(steps=42), "audio_video", "anchor", .25, history).args
            self.assertEqual(tuple(out), ("anchor", .25, "audio_video", history, start, 42-start,
                                           history/24, (141-history)/24))
        self.assertEqual(control(latent(steps=42), "audio_only", "dynamic", .25, 39).args[0], "off")
        for history in (0, 3, 6, 141, 158):
            with self.assertRaises(ValueError):
                control(latent(steps=42), "video_only", "off", .25, history)

    def test_shared_drift_settings(self):
        control = segment.TelaDriftControl
        schema = control.define_schema()
        self.assertEqual(schema.inputs[0]["options"], segment.DRIFT_MODES)
        self.assertEqual(schema.outputs[0]["options"], segment.DRIFT_MODES)
        for mode in segment.DRIFT_MODES:
            self.assertEqual(tuple(control.execute(mode, .35).args), (mode, .35))
        for args in (("bad", .25), ("anchor", float("nan")), ("off", 1.01)):
            with self.assertRaises(ValueError):
                control.execute(*args)

    def test_menu_appends_the_other_solvers_and_keeps_dynamic_history_on_euler(self):
        menu = next(p for p in segment.TelaSegmentSamplerV1.define_schema().inputs if p["id"] == "sampler")
        more = ["res_multistep", "dpmpp_2m", "res_2s", "er_sde", "euler_ancestral", "dpmpp_2m_sde", "dpmpp_3m_sde"]
        self.assertEqual(menu["options"], ["pika_6", "euler", "lcm", "piflow", *more])
        self.assertNotIn("default", menu)
        history = dict(previous=latent(7), history_frames=22)
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            for solver in more:
                with self.subTest(solver=solver):
                    self.run_node(sampler=solver)
                    self.run_node(sampler=solver, continuation_mode="audio_video", **history)
                    self.assertEqual({call.kwargs["sampler"] for call in sample.call_args_list}, {solver})
                    sample.reset_mock()
                    with self.assertRaisesRegex(ValueError, "Dynamic history requires Euler"):
                        self.run_node(sampler=solver, drift_control="dynamic", **history)
                    sample.assert_not_called()

    def test_drift_defaults_and_preflight(self):
        controls = {p.id: p for p in segment.TelaSegmentSamplerV1.define_schema().inputs}
        self.assertEqual(controls["drift_control"]["default"], "off")
        args = dict(previous=latent(2), history_frames=22, drift_control="dynamic")
        with patch.object(segment, "sample_h3") as sample:
            for bad in (dict(sampler="lcm"), dict(steps=1), dict(previous=None, history_frames=0),
                        dict(start_from="input latent"), dict(continuation_mode="audio_only"),
                        dict(sampler_override=object()), dict(sigmas=torch.tensor([1., 0.])),
                        dict(drift_control="bad"), dict(drift_control="dynamic_anchor"),
                        dict(drift_control="anchor", anchor_latent=latent(steps=7)),
                        dict(drift_control="anchor", anchor_strength=float("nan"), anchor_latent=latent())):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.run_node(**(args | bad))
            sample.assert_not_called()

    def test_dynamic_anchor_keeps_sound_and_only_corrects_new_frames(self):
        prior = latent(7)
        prior["_mie_tela_pcm"] = audio()
        with (patch.object(segment, "audio_continuation_path", return_value="window"),
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            v, pcm, av, count = self.run_node(previous=prior, history_frames=22, continuation_mode="audio_video",
                                              drift_control="dynamic_anchor", anchor_latent=latent(1))
        self.assertEqual(count, 7)
        self.assertEqual([c.kwargs["drift_steps"] for c in sample.call_args_list], [0, 7])
        self.assertIs(pcm, self.track)
        self.assertIs(av["_mie_tela_pcm"], pcm)
        picture, sound = segment.split_latents(av)
        self.assertIs(av["_mie_tela_pcm_latent"], sound)
        self.assertIs(v["samples"], picture)
        self.assertTrue(torch.all(picture[:, :, :7] == 3))
        self.assertTrue(torch.all(picture[:, :, 7:] < 3))
        self.assertTrue(torch.all(sound == 3))
        self.assertTrue(torch.all(segment.split_latents(prior)[0] == 7))

    def test_refmod_options_reach_both_segment_replay_paths(self):
        entries = (object(),)
        opts = {"refmod_entries": entries}
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "sample_h3", side_effect=self.fake) as render):
            self.run_node(options=opts, start_from="input latent", samples=latent(2), original_audio=self.track)
            self.run_node(options=opts, previous=latent(2), history_frames=22, continuation_mode="audio_video")
        self.assertEqual(render.call_count, 2)
        for call in render.call_args_list:
            self.assertEqual(call.kwargs["start_from"], "input latent")
            self.assertIs(call.kwargs["refmod_entries"], entries)
        self.assertGreater(render.call_args.kwargs["audio_history_steps"], 0)

    def test_anchor_auto_replay_never_edits_the_original_samples(self):
        reference = latent(1)
        records = []
        def sample(**kwargs):
            records.append(self.fake(**kwargs))
            return records[-1]
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "silent_history", return_value=torch.zeros(1, 32, 2, 37)),
              patch.object(segment, "sample_h3", side_effect=sample)):
            v, _, _, count = self.run_node(previous=latent(2), history_frames=22, drift_control="anchor",
                                          anchor_latent=reference, anchor_strength=.25)
        self.assertEqual(count, 1)
        self.assertEqual(len(records), 1)
        self.assertTrue(torch.all(records[-1].args[0]["samples"] == 3))
        self.assertTrue(torch.all(segment.split_latents(reference)[0] == 1))
        self.assertAlmostEqual(float(v["samples"][0, 0, 7, 0, 0]), 2.95, places=5)
        self.assertAlmostEqual(float(v["samples"][0, 0, 11, 0, 0]), 2.75, places=5)

    def test_dynamic_replay_passes_state_and_tapers_only_temporary_mask(self):
        refine = load_plugin_module("refine_node")
        shape = (24, 17, 2, 4)
        mask = torch.ones(shape)
        mask[:, :12] = 0
        request = dict(video=torch.ones(shape), clean_video=torch.full(shape, 4.),
                       sigmas=torch.tensor([1., .75, .25, 0.]), mask_video=mask, audio=object())
        seen = []
        def run(part):
            seen.append(part)
            self.assertIs(part["audio"], request["audio"])
            return {"samples": (part["video"] + 2).unsqueeze(0)}
        for value in (None, 0., .05):
            seen.clear()
            current = dict(request)
            if value is not None:
                current["prefix_noise_aug"] = torch.tensor(value)
            out = refine._dynamic_euler(current, 12, run)["samples"]
            for part in seen:
                self.assertIs(part.get("prefix_noise_aug"), current.get("prefix_noise_aug"))
            self.assertTrue(torch.equal(out[0, :, :12], request["clean_video"][:, :12]))
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[0]["mask_video"][0, 8:12, 0, 0].tolist(), [.5625, .375, .1875, 0])
        self.assertAlmostEqual(float(seen[1]["mask_video"][0, 0, 0, 0]), 1/3)
        self.assertTrue(torch.equal(seen[2]["mask_video"], mask))
        self.assertTrue(torch.all(mask[:, :12] == 0))
        self.assertTrue(torch.all(out[:, :, :12] == 4))
        self.assertTrue(torch.all(out[:, :, 12:] == 7))

    def test_window_pass_uses_last_39_frames_then_replays_picture_with_that_track(self):
        prior = latent(7, steps=17)
        pcm = torch.linspace(-0.8, 0.8, 74400).view(1, 1, -1)
        prior["_mie_tela_pcm"] = {"waveform": pcm, "sample_rate": 32000}
        with (patch.object(segment, "audio_continuation_path", return_value="window"),
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            self.assertTrue(segment.TelaSegmentSamplerV1.validate_inputs("audio_video"))
            result = self.run_node(previous=prior, history_frames=39, samples=latent(steps=17),
                                   continuation_mode="audio_video")
            first, replay = [call.kwargs for call in sample.call_args_list]
            self.assertEqual(result[3], 2)
            self.assertTrue(torch.equal(first["audio_prefix"]["waveform"], pcm[..., -52000:]))
            self.assertIsNone(replay["audio_prefix"])
            self.assertIs(replay["preserved_audio"], result[1])
            self.assertEqual(replay["samples"]["noise_mask"].flatten().tolist(), [0]*12 + [1]*5)
            self.assertTrue(torch.all(segment.split_latents(replay["samples"])[0][:, :, :12] == 7))

    def test_history_uses_the_attached_pcm_only_while_the_clip_ends_with_its_latent(self):
        own, other = torch.rand(1, 32, 2, 93), torch.rand(1, 32, 2, 93)
        track, decoded = ({"waveform": torch.rand(1, 2, 93 * 800), "sample_rate": 32000} for _ in range(2))
        short = {**track, "waveform": track["waveform"][..., :70 * 800]}
        decoder = SimpleNamespace(audio_sample_rate=32000, decode=lambda latent: decoded["waveform"].movedim(1, -1))
        with patch.object(segment, "load_vae", return_value=decoder):
            for name, pcm, sound, kept in (("untouched", track, own, True), ("rounded by a sampler", track, own + 1e-6, True),
                                           ("start cut off", track, own[..., 20:], True),
                                           ("another clip in front", track, torch.cat((other, own), -1), True),
                                           ("end cut off", track, own[..., :73], False),
                                           ("another clip behind", track, torch.cat((own, other), -1), False),
                                           ("sound replaced", track, other, False),
                                           ("kept audio shorter than the clip", short, own, False)):
                with self.subTest(name):
                    previous = {"_mie_tela_pcm": pcm, "_mie_tela_pcm_latent": own}
                    history = segment.history_pcm(previous, sound, 39, "audio")
                    source = track if kept else decoded
                    self.assertTrue(torch.equal(history["waveform"], source["waveform"][..., -52000:]))

    def test_window_option_uses_explicit_milliseconds(self):
        with (patch.object(sampler, "generate_latent", return_value=({}, self.track, None)) as render,
              patch.object(sampler, "sampler_outputs")):
            sampler.sample_h3(model_type="FL2VA", samples=latent(steps=17), start_from="empty latent",
                              prompt="test", sampler="euler", steps=8, denoise=1., seed=27,
                              audio_prefix=self.track, **self.args["model"])
            self.assertEqual(render.call_args.kwargs["audio_mode"], "forced:0ms-1625ms")
            self.assertIs(render.call_args.args[10], self.track)

    def test_audio_only_from_restored_av_uses_one_window_render(self):
        decoder = SimpleNamespace(audio_sample_rate=self.track["sample_rate"], decode=lambda x: self.track["waveform"].movedim(1, -1))
        with (patch.object(segment, "load_vae", return_value=decoder),
              patch.object(segment, "audio_continuation_path", return_value="window"),
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            result = self.run_node(previous=latent(7), history_frames=22, continuation_mode="audio_only")
            sample.assert_called_once()
            self.assertEqual(result[3], 1)
            self.assertEqual(sample.call_args.kwargs["audio_prefix"]["waveform"].shape[-1], 29333)
            self.assertNotIn("noise_mask", sample.call_args.kwargs["samples"])

    def test_window_rejects_conflicting_audio_inputs_before_render(self):
        with (patch.object(segment, "audio_continuation_path", return_value="window"),
              patch.object(segment, "sample_h3") as sample):
            for refs in ({"source_audio": audio()}, {"reference_audio": audio()},
                         {"additional_reference_audio": {"audio_0": audio()}}):
                with self.assertRaisesRegex(ValueError, "Keep Audio|voice clips"):
                    self.run_node(previous=latent(7), history_frames=22, continuation_mode="audio_video",
                                  references=refs)
            sample.assert_not_called()

    def test_new_runtime_preserves_separate_models_and_dynamic_audio_path(self):
        prior = latent(7)
        prior["_mie_tela_pcm"] = audio()
        for options, calls in (({"drift_control": "dynamic"}, 7),
                               ({"continuation_model": {"checkpoint": "other"}}, 2)):
            with (self.subTest(options=options),
                  patch.object(segment, "audio_continuation_path", return_value="replay"),
                  patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
                result = self.run_node(previous=prior, history_frames=22, continuation_mode="audio_video", **options)
                first, replay = [call.kwargs for call in sample.call_args_list]
                self.assertEqual(result[3], calls)
                self.assertEqual(first["checkpoint"], "base")
                self.assertIsNotNone(first["audio_prefix"])
                self.assertIs(replay["preserved_audio"], self.track)
                self.assertEqual(replay["checkpoint"], "other" if calls == 2 else "base")

    def test_audio_modes_use_one_pass_and_separate_video_history(self):
        prior = latent(7)
        sound = prior["samples"].tensors[1]
        sound[:] = torch.arange(65)
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            for mode in ("audio_video", "audio_only"):
                sample.reset_mock()
                result = self.run_node(previous=prior, history_frames=22, continuation_mode=mode,
                                       options={"gpu_limit": "60%"})
                sample.assert_called_once()
                self.assertEqual(result[3], 1)
                args = sample.call_args.kwargs
                self.assertEqual(args["gpu_limit"], "60%")
                self.assertEqual(args["audio_history_steps"], 37)
                self.assertIsNone(args["preserved_audio"])
                target = args["samples"]
                video, audio_prefix = segment.split_latents(target)
                self.assertTrue(torch.equal(audio_prefix[..., :37], sound[..., -37:]))
                self.assertFalse(audio_prefix[..., 37:].any())
                if mode == "audio_video":
                    self.assertTrue(torch.all(video[:, :, :7] == 7))
                    self.assertEqual(target["noise_mask"].flatten().tolist(), [0]*7 + [1]*5)
                else:
                    self.assertFalse(video.any())
                    self.assertNotIn("noise_mask", target)

    def test_audio_modes_fail_before_sampling_on_unsupported_runtime(self):
        with (patch.object(segment, "audio_continuation_path", side_effect=ValueError("select video_only")),
              patch.object(segment, "sample_h3") as sample):
            self.assertTrue(segment.TelaSegmentSamplerV1.validate_inputs())
            for mode in ("audio_only", "audio_video"):
                self.assertIn("video_only", segment.TelaSegmentSamplerV1.validate_inputs(mode))
                with self.assertRaisesRegex(ValueError, "video_only"):
                    self.run_node(previous=latent(7), history_frames=22, continuation_mode=mode)
                with self.assertRaisesRegex(ValueError, "av_latent"):
                    self.run_node(previous={"samples": latent()["samples"].tensors[0]},
                                  history_frames=22, continuation_mode=mode)
            sample.assert_not_called()

    def test_audio_replay_decodes_generated_latent_and_keeps_it_in_av(self):
        generated = torch.full((1, 32, 2, 65), 5.)
        result = {"samples": torch.ones(1, 24, 12, 2, 4), "generated_audio": generated}
        wave = torch.tensor([[[.75, -.75], [-.5, .5], [.6, .6]]])
        decoder = SimpleNamespace(decode=lambda z: wave, audio_sample_rate_output=32000)
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(sampler, "encode_conditions", return_value=([], None)),
              patch.object(sampler, "load_vae", return_value=decoder),
              patch.object(sampler, "refine_latent", return_value=result) as replay):
            video, track, av, calls = self.run_node(previous=latent(7), history_frames=22,
                                                    continuation_mode="audio_video")
            self.assertEqual(track["sample_rate"], 32000)
            self.assertTrue(torch.equal(track["waveform"], wave.transpose(1, 2)))
            self.assertTrue(torch.equal(segment.split_latents(av)[1], generated))
            self.assertNotIn("generated_audio", video)
            self.assertEqual(calls, 1)
            self.assertEqual(replay.call_args.kwargs["audio_history_steps"], 37)

    def test_replay_voice_references_with_and_without_video_history(self):
        decoder = SimpleNamespace(decode=lambda z: torch.ones(1, 32000, 2))

        def replay(*args, **kwargs):
            return {"samples": torch.zeros(1, 24, 12, 2, 4), "generated_audio": torch.ones(1, 32, 2, 65)}

        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "silent_history", return_value=torch.full((1, 32, 2, 37), .125)),
              patch.object(sampler, "encode_conditions", return_value=([], None)) as conditions,
              patch.object(sampler, "load_vae", return_value=decoder),
              patch.object(sampler, "refine_latent", side_effect=replay) as refine):
            for mode in ("audio_only", "audio_video", "video_only"):
                for count in (1, 2, 3, 16):
                    with self.subTest(mode=mode, count=count):
                        clips = [audio() for _ in range(count)]
                        refs = dict(reference_image=torch.ones(1, 32, 64, 3), reference_audio=clips[0],
                                    additional_reference_audio={
                                        f"audio_{i}": x for i, x in reversed([*enumerate(clips[1:])])})
                        refine.reset_mock()
                        result = self.run_node(previous=latent(7), history_frames=22, continuation_mode=mode,
                                               references=refs)
                        self.assertEqual(result[3], 1)
                        refine.assert_called_once()
                        self.assertEqual(conditions.call_args.kwargs["audio_references"], tuple(clips))
                        self.assertEqual(refine.call_args.kwargs["video_mask"] is None, mode == "audio_only")
                        self.assertEqual(refine.call_args.kwargs["audio_history_steps"], 37)
                        prefix = .125 if mode == "video_only" else 7
                        self.assertTrue(torch.all(refine.call_args.args[1][..., :37] == prefix))

    def test_replay_numbers_guide_sound_before_multiple_standalone_voices(self):
        # Use distinct objects to detect a missing track or a swap, including a socket gap.
        voices = [audio() for _ in range(3)]
        guide = SimpleNamespace(images=torch.zeros(5, 32, 64, 3), frame_rate=24, audio=None)
        video = SimpleNamespace(get_components=lambda: guide)
        decoder = SimpleNamespace(decode=lambda z: torch.ones(1, 32000, 2))

        def replay(*args, **kwargs):
            return {"samples": torch.zeros(1, 24, 12, 2, 4), "generated_audio": torch.ones(1, 32, 2, 65)}

        conditioner = Mock()
        conditioner.execute.return_value = SimpleNamespace(args=([], None))
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "silent_history", return_value=torch.zeros(1, 32, 2, 37)),
              patch.object(sampler, "require_h3", return_value=(conditioner,)),
              patch.object(sampler.comfy.sd, "load_clip", create=True),
              patch.object(sampler, "load_vae", return_value=decoder),
              patch.object(sampler, "refine_latent", side_effect=replay)):
            for mode, policy in product(("audio_only", "audio_video", "video_only"), (None, False, True)):
                for soundtrack in (None, audio()):
                    guide.audio = soundtrack
                    for count, extras in enumerate(({}, {}, {"audio_1": voices[1]},
                                                     {"audio_0": voices[1], "audio_1": voices[2]})):
                        with self.subTest(mode=mode, policy=policy, soundtrack=guide.audio is not None, voices=count):
                            refs = dict(reference_video=video, reference_audio=voices[0] if count else None,
                                        additional_reference_audio=extras)
                            if policy is not None:
                                refs["include_guide_audio"] = policy
                            result = self.run_node(previous=latent(7), history_frames=22,
                                                   continuation_mode=mode, references=refs)
                            self.assertEqual(result[3], 1)
                            args = conditioner.execute.call_args.kwargs
                            tracks = args["ref_video_audios"] or {}
                            include = (count != 1) if policy is None else policy
                            expected = guide.audio if include else None
                            self.assertIs(tracks.get("ref_video_audio_0"), expected)
                            clips = args["ref_audios"] or {}
                            self.assertEqual(list(clips), [f"ref_audio_{i}" for i in range(count)])
                            for i in range(count):
                                self.assertIs(clips[f"ref_audio_{i}"], voices[i])

    def test_every_segment_kind_sends_all_guides_with_their_sound(self):
        def video(sound):
            parts = SimpleNamespace(images=torch.zeros(5, 32, 64, 3), frame_rate=24, audio=sound)
            return SimpleNamespace(get_components=lambda: parts)

        tracks = audio(), audio()
        clips = video(tracks[0]), video(None), video(tracks[1])
        refs = dict(reference_video=clips[0], additional_reference_videos={"video_10": clips[2], "video_2": clips[1]},
                    include_guide_audio=True, video_megapixels=.001)
        conditioner = Mock()
        conditioner.execute.return_value = SimpleNamespace(args=([], None))
        decoder = SimpleNamespace(decode=lambda z: torch.ones(1, 32000, 2))
        replayed = {"samples": torch.zeros(1, 24, 12, 2, 4), "generated_audio": torch.ones(1, 32, 2, 65)}
        generated = {"samples": torch.zeros(1, 24, 12, 2, 4), "generated_audio": torch.ones(1, 32, 2, 65)}
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "silent_history", return_value=torch.zeros(1, 32, 2, 37)),
              patch.object(sampler, "require_h3", return_value=(conditioner,)),
              patch.object(sampler.comfy.sd, "load_clip", create=True),
              patch.object(sampler, "load_vae", return_value=decoder),
              patch.object(sampler, "generate_latent",
                           side_effect=lambda *a, **k: (dict(generated), self.track, None)) as render,
              patch.object(sampler, "refine_latent", side_effect=lambda *a, **k: dict(replayed))):
            for mode in ("audio_only", "audio_video", "video_only"):
                with self.subTest(mode=mode):
                    self.run_node(previous=latent(7), history_frames=22, continuation_mode=mode, references=refs)
                    sent = conditioner.execute.call_args.kwargs
                    self.assertEqual({key: tuple(clip.shape) for key, clip in sent["ref_videos"].items()},
                                     {f"ref_video_{i}": (5, 16, 48, 3) for i in range(3)})
                    self.assertEqual(list(sent["ref_video_audios"]), ["ref_video_audio_0", "ref_video_audio_2"])
                    for sound, track in zip(sent["ref_video_audios"].values(), tracks):
                        self.assertIs(sound, track)
            render.assert_not_called()
            self.run_node(references=refs)
            self.assertIs(render.call_args.args[9], clips[0])
            self.assertEqual(render.call_args.kwargs["more_guides"], [clips[1], clips[2]])
            self.assertEqual(render.call_args.kwargs["video_megapixels"], .001)
            self.assertTrue(render.call_args.kwargs["include_guide_audio"])
            # Without replay audio, the previous sound is a fixed track, which rules out the guides' own.
            prior = dict(latent(7), _mie_tela_pcm=audio())
            with patch.object(segment, "audio_continuation_path", return_value="window"):
                self.run_node(previous=prior, history_frames=22, continuation_mode="audio_only", references=refs)
            self.assertEqual(render.call_args.kwargs["more_guides"], [clips[1], clips[2]])
            self.assertEqual(render.call_args.kwargs["video_megapixels"], .001)
            self.assertFalse(render.call_args.kwargs["include_guide_audio"])
            self.assertTrue(render.call_args.kwargs["audio_mode"].startswith("forced:0ms-"))

    def test_silent_history_uses_vae_and_the_h3_time_grid(self):
        def encode(vae, track):
            wave = track["waveform"]
            self.assertFalse(wave.any())
            self.assertEqual(track["sample_rate"], 32000)
            return segment.io.NodeOutput({"samples": torch.full((1, 32, 2, wave.shape[-1] // 800), .125)})

        audio_nodes = SimpleNamespace(VAEEncodeAudio=SimpleNamespace(execute=encode))
        with (patch.dict(sys.modules, {"comfy_extras.nodes_audio": audio_nodes}),
              patch.object(segment, "load_vae", return_value=object())):
            for frames, steps in ((5, 8), (22, 37), (39, 65)):
                self.assertEqual(segment.silent_history(frames, "vae").shape[-1], steps)

    def test_default_video_needs_no_previous_audio_and_auto_selects_replay(self):
        previous = {"samples": segment.split_latents(latent(7))[0]}
        opts = dict(previous=previous, history_frames=22)
        with (patch.object(segment, "audio_continuation_path", return_value="replay") as path,
              patch.object(segment, "silent_history", return_value=torch.full((1, 32, 2, 37), .125)) as silence,
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            self.assertEqual(self.run_node(**opts)[3], 1)
            target = sample.call_args.kwargs["samples"]
            video, sound = segment.split_latents(target)
            self.assertTrue(torch.all(sound[..., :37] == .125))
            self.assertFalse(sound[..., 37:].any())
            self.assertTrue(torch.all(video[:, :, :7] == 7))
            self.assertFalse(video[:, :, 7:].any())
            first_cache = sample.call_args.kwargs["vae_cache"]
            sample.reset_mock()
            for extra, count in ((dict(continuation_model=dict(self.args["model"], video_vae="other")), 2),
                                 (dict(drift_control="dynamic"), 7),
                                 (dict(references={"source_audio": self.track}), 2)):
                self.assertEqual(self.run_node(**opts, **extra)[3], count)
                initial, replay = [c.kwargs for c in sample.call_args_list]
                self.assertIs(initial.get("source_audio"), extra.get("references", {}).get("source_audio"))
                self.assertIs(replay["preserved_audio"], self.track)
                sample.reset_mock()
            path.assert_called_once()
            path.return_value = "window"
            self.assertEqual(self.run_node(**opts)[3], 2)
            path.side_effect = ValueError("no replay audio")
            self.assertEqual(self.run_node(**opts)[3], 2)
            silence.assert_called_once_with(22, "audio", cache=first_cache)
            self.assertIs(silence.call_args.kwargs["cache"], first_cache)
            self.assertIsNot(first_cache, sample.call_args.kwargs["vae_cache"])

    def test_video_settings_and_old_runtime_validation(self):
        mode = "video_only"
        self.assertEqual(segment.CONTINUATION_MODES, ["video_only", "audio_video", "audio_only"])
        control = segment.TelaContinuationSettings.execute(latent(), mode, "anchor", .25, 22)
        self.assertEqual(tuple(control.args[:4]), ("anchor", .25, mode, 22))
        validate = segment.TelaSegmentSamplerV1.validate_inputs
        with patch.object(segment, "audio_continuation_path", side_effect=AssertionError("no probe")):
            self.assertTrue(validate(mode, "empty latent"))
            self.assertTrue(validate(mode, "input latent"))

    def test_replay_failure_never_starts_a_second_render(self):
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "silent_history", return_value=torch.zeros(1, 32, 2, 37)),
              patch.object(segment, "sample_h3", side_effect=RuntimeError("render failed")) as sample):
            with self.assertRaisesRegex(RuntimeError, "render failed"):
                self.run_node(previous=latent(7), history_frames=22, continuation_model=dict(self.args["model"]))
            sample.assert_called_once()
            self.assertEqual(sample.call_args.kwargs["start_from"], "input latent")

    def test_conflicting_vae_diagnostic(self):
        with (patch.object(segment, "audio_continuation_path", return_value="replay"),
              patch.object(segment, "sample_h3") as sample):
            with self.assertRaisesRegex(ValueError, "continuation_model.*video_vae"):
                self.run_node(previous=latent(7), history_frames=22, continuation_mode="audio_video",
                              continuation_model=dict(self.args["model"], video_vae="other"),
                              references={"reference_audio": audio()})
            sample.assert_not_called()

    def test_audio_mode_refinement_keeps_first_pass_pcm(self):
        with (patch.object(segment, "audio_continuation_path", side_effect=AssertionError("no new sound")),
              patch.object(segment, "sample_h3", side_effect=self.fake) as sample):
            for mode in ("audio_only", "audio_video", "video_only"):
                target = latent(4)
                result = self.run_node(previous=latent(7), history_frames=22, continuation_mode=mode,
                                       samples=target, start_from="input latent", original_audio=self.track)
                self.assertIs(result[1], self.track)
                self.assertEqual(result[3], 1)
                self.assertEqual("noise_mask" in sample.call_args.kwargs["samples"], mode != "audio_only")

    def test_refinement_reuses_original_pcm_and_target_after_history(self):
        target = latent(4)
        with patch.object(segment, "sample_h3", side_effect=self.fake) as sample:
            out = self.run_node(start_from="input latent", samples=target, previous=latent(9),
                                history_frames=22, original_audio=self.track, denoise=0.2)
        sample.assert_called_once()
        self.assertIs(out[1], self.track)
        self.assertEqual(out[3], 1)
        video, sound = segment.split_latents(sample.call_args.kwargs["samples"])
        self.assertTrue(torch.all(video[:, :, :7] == 9))
        self.assertTrue(torch.all(video[:, :, 7:] == 4))
        self.assertIs(sound, target["samples"].tensors[1])

    def test_real_sampler_without_image_or_audio_decode(self):
        restored = latent(3)
        with (patch.object(sampler, "encode_conditions", return_value=([], None)),
              patch.object(sampler, "load_vae", side_effect=AssertionError("unexpected decode")),
              patch.object(sampler, "generate_latent", side_effect=AssertionError("unexpected initial pass")),
              patch.object(sampler, "refine_latent", return_value={"samples": torch.ones(1, 24, 12, 2, 4)}) as replay):
            for denoise in (0.0, 0.2):
                video, track, av, calls = self.run_node(start_from="input latent", samples=restored,
                                                       denoise=denoise, original_audio=self.track)
                self.assertIs(track, self.track)
                self.assertTrue(torch.equal(av["samples"].tensors[1], restored["samples"].tensors[1]))
                self.assertIs(video["samples"], av["samples"].tensors[0])
                self.assertEqual(calls, int(denoise > 0))
            replay.assert_called_once()

    def test_archived_floor_grid_and_native_grid_preserve_track_and_latent(self):
        video = torch.ones(1, 24, 37, 2, 4)  # 124 frames
        with (patch.object(sampler, "encode_conditions", return_value=([], None)),
              patch.object(sampler, "load_vae", side_effect=AssertionError("unexpected codec")),
              patch.object(sampler, "refine_latent", return_value={"samples": video}) as replay):
            for ticks in (206, 207):
                sound = torch.ones(1, 32, 2, ticks)
                saved = {"samples": nested((video, sound))}
                self.assertIs(segment.previous_sound(saved), sound)
                _, pcm, av, _ = self.run_node(start_from="input latent", samples=saved, original_audio=self.track,
                                              previous=latent(7), history_frames=22, denoise=0.2)
                self.assertIs(replay.call_args.args[1], sound)
                self.assertIs(pcm, self.track)
                self.assertIs(segment.split_latents(av)[1], sound)
                target, prefix = segment.audio_history_target(saved, sound, latent(steps=42), 141, 124, True)
                self.assertEqual(prefix, ticks)
                audio = segment.split_latents(target)[1]
                self.assertEqual(audio.shape[-1], 235)
                self.assertTrue(torch.equal(audio[..., :prefix], sound))
                self.assertFalse(audio[..., prefix:].any())
            for ticks in (205, 208):
                bad = {"samples": nested((video, torch.ones(1, 32, 2, ticks)))}
                with self.assertRaises(ValueError):
                    segment.previous_sound(bad)
                with self.assertRaises(ValueError):
                    self.run_node(start_from="input latent", samples=bad, original_audio=self.track)

    def test_decode_crops_only_excess_pcm(self):
        pcm = {"waveform": torch.randn(1, 2, 207 * 800), "sample_rate": 32000}
        trimmed = sampler.trim_decoded_audio(pcm, 124)
        self.assertTrue(torch.equal(trimmed["waveform"], pcm["waveform"][..., :165333]))
        self.assertEqual(pcm["waveform"].shape[-1], 165600)
        self.assertIs(sampler.trim_decoded_audio(pcm, 141), pcm)

    def test_invalid_requests_do_not_start_sampling(self):
        prior = latent(1)
        bad = [dict(previous=prior), dict(history_frames=22), dict(history_frames=3, previous=prior),
               dict(previous=prior, history_frames=39), dict(previous=latent(width=8), history_frames=22),
               dict(previous=prior, history_frames=22, references={"frame_pins": [(0, "image")]}),
               dict(previous=prior, history_frames=22, samples={**latent(), "noise_mask": torch.zeros(12)}),
               dict(original_audio=self.track), dict(continuation_model={}),
               dict(original_audio=self.track, start_from="input latent",
                    samples={"samples": torch.zeros(1, 24, 12, 2, 4)})]
        with patch.object(segment, "sample_h3") as sample:
            for kw in bad:
                with self.subTest(fields=list(kw)), self.assertRaises(ValueError):
                    self.run_node(**kw)
            sample.assert_not_called()

    def test_audio_encode_failure_cannot_create_partial_checkpoint(self):
        failed = segment.io.NodeOutput({}, self.track, None, segment.ExecutionBlocker("bad Audio VAE"))
        with patch.object(segment, "sample_h3", return_value=failed) as sample:
            with self.assertRaisesRegex(RuntimeError, "bad Audio VAE"):
                self.run_node(previous=latent(1), history_frames=22)
            sample.assert_called_once()
