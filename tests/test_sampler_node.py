import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import weakref

import numpy as np
import torch

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))
from _comfy_stubs import load_plugin_module

backend = load_plugin_module("backend")
nodes = load_plugin_module("nodes")
sampler_node = load_plugin_module("sampler_node")
latent_node = load_plugin_module("latent_node")
refine_node = load_plugin_module("refine_node")


class SamplerNodeTest(unittest.TestCase):
    def test_native_mn_profiles_and_validation(self):
        setup = load_plugin_module("sampler_v2").TelaNativeUpscaleSettings.execute
        def sample(low=4, high=2, split=0., sampler="pika_6", **kwargs):
            settings = setup("up.safetensors", "M+N", 2., .2, low_res_steps=low,
                             high_res_steps=high, split_sigma=split).args[0]
            sampler_node.sample_h3(samples={"samples": torch.zeros((1, 24, 12, 2, 4))},
                                   start_from="empty latent", model_type="Ref2VA", checkpoint="base",
                                   prompt="hello", sampler=sampler, steps=8, denoise=1., seed=3,
                                   text_encoder="enc", video_vae="video", audio_vae="audio", **settings, **kwargs)
        with (patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as run,
              patch.object(sampler_node, "sampler_outputs")):
            for m in range(1, 6):
                sample(m, 6-m, gpu_limit="60%")
                self.assertEqual(run.call_args.kwargs["host_options"]["gpu-limit"], "60")
                self.assertEqual(run.call_args.args[5], "lcm")
                self.assertEqual(run.call_args.kwargs["native_upscale"]["mode"], f"{m}+{6-m}")
                self.assertTrue(run.call_args.kwargs["explicit_schedule"])
                np.testing.assert_allclose([float(x) for x in run.call_args.args[6].split(",")],
                                           [1., .972973, .923077, .8, .571429, .333333, 0.])
            sample(6, 2, sampler="euler")
            self.assertFalse(run.call_args.kwargs["explicit_schedule"])
            self.assertEqual(len(run.call_args.args[6].split(",")), 9)
            sample(2, 1, .72, sampler="euler", sigmas=torch.tensor([1., .8, .4, 0.]))
            self.assertTrue(run.call_args.kwargs["explicit_schedule"])
            self.assertEqual(run.call_args.kwargs["native_upscale"]["split_sigma"], .72)
            for bad in (dict(low=0), dict(high=0), dict(split=1.), dict(split=.9), dict(low=3),
                        dict(sampler="euler", sigmas=torch.tensor([1., .5, 0.]))):
                with self.assertRaises(ValueError):
                    sample(**bad)
            self.assertEqual(run.call_count, 7)

    def test_native_upscale_settings_chain_and_modes(self):
        module = load_plugin_module("sampler_v2")
        self.assertEqual(module.NATIVE_UPSCALE_MODES, ["M+N", "denoise", "upscale_only", "same_size", "off"])
        setup = module.TelaNativeUpscaleSettings.execute
        previous = dict(vram_budget="auto")
        for preset in ("2+1", "3+1"):
            with self.assertRaises(ValueError):
                setup("up.safetensors", preset, 2., .2, previous)
        active = setup("up.safetensors", "M+N", 2., .2, previous, low_res_steps=3, high_res_steps=1).args[0]
        self.assertEqual(active["native_upscale"]["mode"], "3+1")
        self.assertEqual(setup("up.safetensors", "off", 2., .2, active).args[0], previous)
        self.assertNotIn("native_upscale", previous)
        args = dict(samples={"samples": torch.zeros((1, 24, 12, 2, 4))}, start_from="empty latent",
                    model_type="FL2VA", checkpoint="base", prompt="hello", sampler="euler", steps=8,
                    denoise=1., seed=3, text_encoder="enc", video_vae="video", audio_vae="audio", **active)
        with (patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as run,
              patch.object(sampler_node, "sampler_outputs")):
            sampler_node.sample_h3(**args)
            self.assertEqual(len(run.call_args.args[6].split(",")), 5)
            for invalid in (dict(sampler="pika_6"), dict(start_from="input latent"), dict(denoise=.2)):
                with self.assertRaises(ValueError):
                    sampler_node.sample_h3(**(args | invalid))
            run.assert_called_once()

    def test_continuation_copies_only_the_previous_tail_and_protects_it(self):
        prepare = load_plugin_module("sampler_v2").TelaPrepareContinuation.execute
        previous = torch.randn(1, 24, 57, 4, 4)
        packed, overlap = prepare({"samples": previous}, 22, 221).args
        self.assertEqual(overlap, 22)
        self.assertEqual(tuple(packed["samples"].shape), (1, 24, 72, 4, 4))
        self.assertTrue(torch.equal(packed["samples"][:, :, :7], previous[:, :, -7:]))
        self.assertEqual(packed["samples"][:, :, 7:].count_nonzero().item(), 0)
        self.assertEqual(packed["noise_mask"].flatten().tolist(), [0.] * 7 + [1.] * 65)
        for history, new in ((3, 221), (209, 221), (22, 1)):
            with self.subTest(history=history, new=new), self.assertRaises(ValueError):
                prepare({"samples": previous}, history, new)

    def test_continuation_preserves_only_target_audio(self):
        from types import SimpleNamespace
        prepare = load_plugin_module("sampler_v2").TelaPrepareContinuation.execute
        nested = lambda tensors: SimpleNamespace(is_nested=True, tensors=tensors)
        previous = {"samples": torch.ones(1, 24, 7, 2, 2)}
        target = torch.full((1, 24, 12, 2, 2), 5.)
        audio = torch.randn(1, 32, 2, 65)
        with patch.dict(sys.modules, {"comfy.nested_tensor": SimpleNamespace(NestedTensor=nested)}):
            result = prepare(previous, 22, 17, {"samples": nested((target, audio))}).args[0]
            video, kept_audio = result["samples"].tensors
            self.assertIs(kept_audio, audio)
            self.assertTrue(torch.equal(video[:, :, :7], previous["samples"]))
            self.assertFalse(torch.count_nonzero(video[:, :, 7:]).item())
            refined = prepare(previous, 22, 17, {"samples": nested((target, audio))}, keep_target_video=True).args[0]
            refined_video, refined_audio = refined["samples"].tensors
            self.assertTrue(torch.equal(refined_video[:, :, :7], previous["samples"]))
            self.assertTrue(torch.equal(refined_video[:, :, 7:], target[:, :, 7:]))
            self.assertIs(refined_audio, audio)
            self.assertEqual(refined["noise_mask"].flatten().tolist(), [0.] * 7 + [1.] * 5)
            self.assertTrue(torch.all(target == 5))
            with self.assertRaisesRegex(ValueError, "Target AV"):
                prepare(previous, 22, 17, keep_target_video=True)
            with self.assertRaisesRegex(ValueError, "Target AV"):
                prepare(previous, 22, 17, {"samples": nested((target, audio[..., :-1]))})

    def test_v2_sampler_owns_sampling_controls_and_forwards_chained_settings(self):
        v2 = load_plugin_module("sampler_v2")
        schema = v2.TelaFL2VASamplerV2.define_schema()
        self.assertEqual([port["id"] for port in schema.inputs], [
            "model", "prompt", "samples", "references", "options", "start_from", "seed", "steps", "sampler",
            "scheduler", "denoise", "video_shift", "audio_shift", "sigmas", "sampler_override", "output_mode",
        ])
        self.assertTrue(schema.inputs[1]["force_input"])
        # Output Mode is appended last and optional, so saved V2 graphs keep their widget order and load as images.
        self.assertTrue(schema.inputs[-1]["optional"])
        self.assertEqual([port["id"] for port in schema.outputs], ["video_latent", "audio", "images", "av_latent", "video"])
        model = v2.TelaH3Models.execute("ckpt", "encoder", "video", "audio").args[0]
        settings = v2.TelaRuntimeSettings.execute(vram_budget="8gb").args[0]
        windows = v2.TelaWindowSettings.execute(window_frames=124, window_overlap=22, window_blend="warmup",
                                                warmup_steps=4, carry_frames=5, options=settings).args[0]
        with patch.object(v2, "sample_h3") as sample:
            v2.TelaFL2VASamplerV2.execute(model, "hello", "latent", {"last_frame": "image"}, windows,
                                         seed=123, steps=4, denoise=0.4)
            inputs = sample.call_args.kwargs
        self.assertEqual((inputs["checkpoint"], inputs["seed"], inputs["last_frame"]), ("ckpt", 123, "image"))
        self.assertEqual((inputs["steps"], inputs["denoise"], inputs["vram_budget"]), (4, 0.4, "8gb"))
        self.assertEqual(inputs["window_settings"], {"window_frames": 124, "window_overlap": 22,
                                                     "window_blend": "warmup:4:5", "window_rope": "local"})
        self.assertNotIn("window_settings", settings)

    def test_v2_without_options_uses_existing_defaults(self):
        v2 = load_plugin_module("sampler_v2")
        with patch.object(v2, "sample_h3") as sample:
            v2.TelaRef2VASamplerV2.execute({}, "hello", "latent")
        calls = sample.call_args.kwargs
        self.assertEqual(calls["model_type"], "Ref2VA")
        self.assertTrue(calls["strict_runtime_options"])
        self.assertEqual((calls["start_from"], calls["sampler"], calls["steps"], calls["denoise"], calls["seed"]),
                         ("empty latent", "euler", 6, 1.0, 66))
        self.assertNotIn("window_settings", calls)

    def test_v2_memory_widgets_are_optional_and_legacy_defaults_are_not_forwarded(self):
        v2 = load_plugin_module("sampler_v2")
        inputs = v2.TelaRuntimeSettingsV2.define_schema().inputs
        self.assertEqual([i["id"] for i in inputs], [
            "vram_budget", "attention_mode", "vae_tileshare", "residency_policy",
            "preload_codecs", "ram_budget", "gpu_limit", "refiner_residency", "strict_fastpath", "keep_comfy_models",
            "retry_on_oom", "options"])
        # Retry After Out Of Memory follows Keep ComfyUI Models with its own ID; on by default.
        self.assertIs(inputs[10]["default"], True)
        self.assertTrue(inputs[10]["optional"] and inputs[10]["advanced"] and inputs[10]["socketless"])
        self.assertEqual(inputs[8]["default"], "default")
        self.assertTrue(inputs[8]["optional"] and inputs[8]["advanced"] and inputs[8]["socketless"])
        # Keep ComfyUI Models is a Boolean like INT8 TileShare, appended with its own ID and off by default.
        self.assertIs(inputs[9]["default"], False)
        self.assertTrue(inputs[9]["optional"] and inputs[9]["advanced"] and inputs[9]["socketless"])
        self.assertEqual(inputs[4]["default"], "default")
        self.assertTrue(inputs[4]["advanced"] and inputs[4]["socketless"])
        for field, default in zip(inputs[5:7], ("auto", "default"), strict=True):
            self.assertEqual(field["options"][0]["name"], default)
            self.assertTrue(field["optional"])
        with patch.object(sampler_node, "find_executable") as probe:
            self.assertEqual(sampler_node.host_memory_options("default", "auto"), {})
            self.assertEqual(sampler_node.host_memory_options("off", " "), {"preload-codecs": "off"})
            for preload, budget in (("yes", ""), ("on", "-1gb"), ("on", "0mb"), ("off", "5gb --device")):
                with self.assertRaises(ValueError):
                    sampler_node.host_memory_options(preload, budget)
            probe.assert_not_called()

    def test_v2_host_memory_uses_selected_runtime_and_reaches_both_stages(self):
        v2 = load_plugin_module("sampler_v2")
        options = v2.TelaRuntimeSettings.execute(preload_codecs="on", ram_budget=" 49152MiB ").args[0]
        model = v2.TelaH3Models.execute("base", "text", "video", "audio").args[0]
        expected = {"preload-codecs": "on", "ram-budget": "49152mb"}
        with (patch.object(sampler_node, "find_executable", return_value=pathlib.Path(__file__)),
              patch.object(sampler_node, "manual_runtime_identity", return_value=("0.5.8", 5)) as identity,
              patch.object(sampler_node, "encode_conditions", return_value=([], None)) as encode,
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate,
              patch.object(sampler_node, "refine_latent", return_value={}) as refine,
              patch.object(sampler_node, "sampler_outputs")):
            latent = {"samples": torch.zeros((1, 24, 7, 12, 20))}
            def sample(start):
                v2.TelaFL2VASamplerV2.execute(model, "prompt", latent, options=options, start_from=start)
            with self.assertRaisesRegex(ValueError, "Tela Check Runtime"):
                sample("input latent")
            encode.assert_not_called()
            for version in ("0.5.16", "0.5.18", "0.5.19", "0.5.20"):
                identity.return_value = (version, 5)
                sample("empty latent")
                self.assertEqual(generate.call_args.kwargs["host_options"], expected)
            sample("input latent")
            self.assertEqual(refine.call_args.kwargs["host_options"], expected)

    def test_v2_default_options_chain_keeps_automatic_runtime_and_preview_off(self):
        v2 = load_plugin_module("sampler_v2")
        runtime = v2.TelaRuntimeSettings.execute(vram_budget="auto", attention_mode="default", vae_tileshare=False).args[0]
        windows = v2.TelaWindowSettings.execute(options=runtime).args[0]
        preview = v2.TelaPreviewSettings.execute(options=windows).args[0]
        self.assertEqual(preview["vram_budget"], "auto")
        self.assertEqual(preview["attention_mode"], "default")
        self.assertFalse(preview["force_single_pass"])
        self.assertEqual(preview["window_settings"], dict(window_frames=0, window_overlap=0,
                                                         window_blend="auto", window_rope="local"))
        self.assertFalse(preview["live_preview"])
        self.assertTrue(v2.TelaPreviewSettings.execute(live_preview=True, options=windows).args[0]["live_preview"])

    def test_runtime_update_changes_cache_keys_without_changing_workflow_inputs(self):
        classes = (sampler_node.TelaFL2VASampler, sampler_node.TelaRef2VASampler, sampler_node.TelaH3Sampler,
                   nodes.TelaRender, latent_node.TelaPikaLatent, refine_node.TelaRefineLatent)
        with tempfile.TemporaryDirectory() as directory:
            old = pathlib.Path(directory) / "tela-v0.4.8" / "tela.exe"
            new = pathlib.Path(directory) / "tela-v0.5.1" / "tela.exe"
            for executable in (old, new):
                executable.parent.mkdir()
                executable.write_bytes(b"tela")
            with (patch.object(backend, "find_executable", return_value=old) as executable,
                  patch.object(backend, "find_h3_library", side_effect=FileNotFoundError)):
                previous = [node.fingerprint_inputs() for node in classes]
                executable.return_value = new
                current = [node.fingerprint_inputs() for node in classes]
                self.assertEqual(current, [node.fingerprint_inputs() for node in classes])
            for key, updated in zip(previous, current, strict=True):
                self.assertNotEqual(key, updated)

    def test_legacy_refine_passes_absolute_weights_with_lora_from_task_directory(self):
        video = torch.zeros((1, 24, 7, 12, 20))
        checkpoint = pathlib.Path("models/diffusion_models/h3.safetensors")
        lora = pathlib.Path("models/loras/taomate.safetensors")
        with tempfile.TemporaryDirectory() as directory:
            task = pathlib.Path(directory)
            with (
                patch.object(refine_node, "find_executable", return_value=task / "tela.exe"),
                patch.object(refine_node, "allocate_comfy_task_directory", return_value=task),
                patch.object(refine_node.folder_paths, "get_full_path_or_raise", side_effect=[str(lora), str(checkpoint)]),
                patch.object(refine_node, "build_request", return_value={}),
                patch.object(refine_node, "save_file"),
                patch.object(refine_node, "run_output_process") as render,
                patch.object(refine_node, "load_file", return_value={"video": video.squeeze(0)}),
            ):
                refine_node.TelaRefineLatent.execute(
                    {"samples": video}, [], checkpoint.name, lora.name, .75, 3, .2, 1, "auto",
                )
            command = render.call_args.args[0]
            self.assertEqual(render.call_args.kwargs["cwd"], task)
            self.assertEqual(command[command.index("--checkpoint") + 1], str(checkpoint.resolve()))
            self.assertEqual(command[-2:], ["--lora", f"{lora.resolve()}:0.75:branch"])

    def test_advanced_widgets_are_optional_and_keep_their_order(self):
        for node in (sampler_node.TelaFL2VASampler, sampler_node.TelaRef2VASampler):
            with self.subTest(node=node.__name__):
                schema = node.define_schema()
                new_ids = {"audio_shift", "custom_vram_budget", "live_preview", "additional_reference_audio",
                           "preview_interval", "preview_size", "preview_frames", "preview_fps", "preview_decoder",
                           "lock_first_frame", "lock_last_frame", "persona_pack", "residency_policy"}
                old_inputs = [port for port in schema.inputs if port["id"] not in new_ids]
                self.assertEqual(schema.inputs[:len(old_inputs)], old_inputs)
                self.assertEqual([port["id"] for port in old_inputs[-7:-4]],
                                 ["source_audio", "vae_tileshare", "force_single_pass"])
                for port in old_inputs[-6:-4]:
                    self.assertTrue(port["optional"])
                    self.assertTrue(port["socketless"])
                    self.assertIs(port["default"], False)
                self.assertEqual([port["id"] for port in old_inputs[-4:]],
                                 ["sigmas", "sampler_override", "attention_mode", "scheduler"])
                self.assertTrue(all(port["optional"] for port in schema.inputs[len(old_inputs):]))
                self.assertEqual(old_inputs[-2]["default"], "default")
                self.assertEqual(old_inputs[-1]["default"], "default")
                self.assertIn("karras", old_inputs[-1]["options"])
                defaults = {port["id"]: port.get("default") for port in schema.inputs}
                self.assertEqual(defaults["audio_shift"], 3.0)
                self.assertEqual(defaults["custom_vram_budget"], "")
                self.assertIs(defaults["live_preview"], False)
                self.assertNotIn("output_av_latent", defaults)
                self.assertEqual([defaults.get(key) for key in (
                    "preview_interval", "preview_size", "preview_frames", "preview_fps", "preview_decoder",
                )], [1.0, 256, 1, 12, "Latent2RGB"])
                method = next(port for port in schema.inputs if port["id"] == "sampler")
                self.assertEqual(method["options"], ["euler", "lcm", "pika_6", "piflow"])
                self.assertEqual([port["id"] for port in schema.outputs], ["video_latent", "audio", "images", "av_latent"])
        legacy = sampler_node.TelaH3Sampler.define_schema()
        self.assertEqual(legacy.inputs[-1]["id"], "source_audio")
        self.assertEqual([port["id"] for port in legacy.outputs], ["video_latent", "audio"])

    def test_first_pass_native_audio_skips_vae_and_keeps_video_output_clean(self):
        video = torch.ones((1, 24, 17, 2, 2))
        audio_z = torch.randn((1, 32, 2, 93))
        pcm = {"waveform": torch.zeros((1, 2, 74400)), "sample_rate": 32000}
        images = torch.ones((56, 32, 32, 3))
        nested = types.ModuleType("comfy.nested_tensor")
        nested.NestedTensor = lambda tensors: types.SimpleNamespace(is_nested=True, tensors=tensors)
        with (
            patch.dict(sys.modules, {"comfy.nested_tensor": nested}),
            patch.object(sampler_node, "generate_latent", return_value=(
                {"samples": video, "generated_audio": audio_z}, pcm, images)) as gen,
            patch.object(sampler_node, "load_vae") as load,
        ):
            out = sampler_node.TelaFL2VASampler.execute(
                samples={"samples": torch.zeros_like(video)}, start_from="empty latent",
                checkpoint="model", text_encoder="encoder", video_vae="video", audio_vae="audio",
                prompt="hello", sampler="pika_6", steps=6, denoise=1.0, seed=66, vram_budget="auto")
        self.assertTrue(gen.call_args.kwargs["return_audio_latent"])
        load.assert_not_called()
        self.assertEqual(set(out.args[0]), {"samples"})
        self.assertIs(out.args[1], pcm)
        self.assertIs(out.args[3]["samples"].tensors[1], audio_z)

    def test_av_latent_is_available_by_default_and_reuses_input_audio_latent(self):
        video = torch.ones((1, 24, 17, 2, 2))
        latent = {"samples": video}
        audio = {"waveform": torch.zeros((1, 2, 74667)), "sample_rate": 32000}
        images = torch.ones((56, 2, 2, 3))
        encoded = torch.ones((1, 32, 2, 94))
        encode = Mock(return_value=types.SimpleNamespace(args=({"samples": encoded},)))
        audio_nodes = types.ModuleType("comfy_extras.nodes_audio")
        audio_nodes.VAEEncodeAudio = types.SimpleNamespace(execute=encode)
        nested = types.ModuleType("comfy.nested_tensor")
        nested.NestedTensor = lambda tensors: types.SimpleNamespace(is_nested=True, tensors=tensors)
        with (
            patch.dict(sys.modules, {"comfy.nested_tensor": nested, "comfy_extras.nodes_audio": audio_nodes}),
            patch.object(sampler_node, "load_vae", return_value=Mock()) as load,
        ):
            enabled = sampler_node.sampler_outputs(latent, audio, "video", return_images=True, images=images,
                                                    audio_vae="audio")
            self.assertEqual(enabled.args[:3], (latent, audio, images))
            self.assertIs(enabled.args[3]["samples"].tensors[0], video)
            self.assertEqual(enabled.args[3]["samples"].tensors[1].shape[-1], 93)
            reused = sampler_node.sampler_outputs(latent, audio, "video", return_images=True, images=images,
                                                   audio_latent=encoded[..., :93])
            self.assertTrue(torch.equal(reused.args[3]["samples"].tensors[1], encoded[..., :93]))
            encode.assert_called_once()
            load.assert_called_once()

    def test_av_encoding_error_only_blocks_av_output(self):
        latent = {"samples": torch.ones((1, 24, 17, 2, 2))}
        audio = {"waveform": torch.zeros((1, 2, 74400)), "sample_rate": 32000}
        images = torch.ones((56, 2, 2, 3))
        with patch.object(sampler_node, "make_av_latent", side_effect=ValueError("wrong audio VAE")):
            out = sampler_node.sampler_outputs(latent, audio, "video", return_images=True, images=images)
        self.assertEqual(out.args[:3], (latent, audio, images))
        self.assertIn("wrong audio VAE", out.args[3].message)

    def test_empty_latent_with_zero_denoise_packages_keep_audio_waveform(self):
        video = torch.zeros((1, 24, 17, 2, 2))
        empty_audio = torch.zeros((1, 32, 2, 93))
        samples = {"samples": types.SimpleNamespace(is_nested=True, tensors=(video, empty_audio))}
        keep_audio = {"waveform": torch.ones((1, 2, 74400)), "sample_rate": 32000}
        with patch.object(sampler_node, "sampler_outputs") as outputs:
            sampler_node.TelaFL2VASampler.execute(
                samples=samples, start_from="empty latent", checkpoint="ckpt", prompt="test", sampler="euler",
                steps=3, denoise=0.0, seed=1, text_encoder="text", video_vae="video", audio_vae="audio",
                source_audio=keep_audio,
            )
        self.assertIsNone(outputs.call_args.kwargs["audio_latent"])
        self.assertTrue(torch.equal(outputs.call_args.args[1]["waveform"], keep_audio["waveform"]))

    def test_comfy_sampler_is_resolved_by_implementation_and_preserves_errors(self):
        native_names = {name: types.SimpleNamespace(sampler_function=object(), extra_options={}, inpaint_options={})
                        for name in ("euler", "lcm", "res_multistep")}
        comfy_samplers = types.SimpleNamespace(sampler_object=native_names.__getitem__)
        with patch.object(sampler_node.comfy, "samplers", comfy_samplers, create=True):
            self.assertEqual(sampler_node.tela_sampler_name(native_names["lcm"]), "lcm")
            self.assertEqual(sampler_node.tela_sampler_name(native_names["res_multistep"]), "res_multistep")
            with self.assertRaisesRegex(ValueError, "euler.*lcm"):
                sampler_node.tela_sampler_name(types.SimpleNamespace(sampler_function=object()))
            configured = types.SimpleNamespace(**vars(native_names["euler"]))
            configured.inpaint_options = {"random": True}
            with self.assertRaisesRegex(ValueError, "euler.*lcm"):
                sampler_node.tela_sampler_name(configured)

    def test_custom_budget_precedence_and_validation(self):
        self.assertEqual(sampler_node.effective_vram_budget("12gb", " 7230MiB "), "7230mb")
        self.assertEqual(sampler_node.effective_vram_budget("32gb", ""), "32gb")
        for invalid in ("32", "0gb", "12G", "1048577mb"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "budget"):
                sampler_node.effective_vram_budget("auto", invalid)

    def test_reference_audio_retains_original_port_and_compacts_extras(self):
        audio = object()
        second = object()
        third = object()
        self.assertEqual(sampler_node.ordered_reference_audio(audio, {"audio_1": third, "audio_0": second}),
                         (audio, second, third))
        self.assertEqual(sampler_node.ordered_reference_audio(None, {"audio_1": third}), (third,))

    def test_ref2va_generation_keeps_nine_reference_pictures_with_frame_locks(self):
        pictures = [torch.full((1, 8, 8, 3), index / 10) for index in range(9)]
        first, last = torch.full((1, 8, 8, 3), 0.7), torch.full((1, 8, 8, 3), 0.9)
        with (patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate):
            sampler_node.TelaRef2VASampler.execute(
                samples={"samples": torch.zeros((1, 24, 47, 54, 30))}, start_from="empty latent",
                checkpoint="h3", prompt="test", sampler="euler", steps=8, denoise=1.0, seed=1, vram_budget="auto",
                reference_images={f"ref_image_{i}": picture for i, picture in enumerate(pictures)},
                lock_first_frame=first, lock_last_frame=last,
                text_encoder="text", video_vae="video", audio_vae="audio",
            )
        args, kwargs = generate.call_args
        self.assertEqual([id(image) for image in args[8]], [id(image) for image in (*pictures, first, last)])
        self.assertEqual(kwargs["pins"], [None] * 9 + [0, 157])
        self.assertEqual(kwargs["refmods"], ())
        self.assertIsNone(args[11])

    def test_ref2va_generation_keeps_raw_pictures_with_an_explicit_persona_pack(self):
        picture, first = torch.zeros((1, 8, 8, 3)), torch.ones((1, 8, 8, 3))
        with (tempfile.TemporaryDirectory() as directory,
              patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate):
            pack = pathlib.Path(directory) / "hero.safetensors"
            pack.touch()
            sampler_node.TelaRef2VASampler.execute(
                samples={"samples": torch.zeros((1, 24, 7, 12, 20))}, start_from="empty latent",
                checkpoint="h3", prompt="test", sampler="euler", steps=8, denoise=1.0, seed=1, vram_budget="auto",
                reference_images={"ref_image_0": picture}, lock_first_frame=first, persona_pack=str(pack),
                text_encoder="text", video_vae="video", audio_vae="audio",
            )
            args, kwargs = generate.call_args
            self.assertEqual([id(image) for image in args[8]], [id(picture), id(first)])
            self.assertEqual(kwargs["pins"], [None, 0])
            self.assertEqual(kwargs["refmods"], (pack.resolve(),))

    def test_ref2va_generation_without_locks_keeps_reference_pictures(self):
        picture = torch.full((1, 8, 8, 3), 0.1)
        with (patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate):
            sampler_node.TelaRef2VASampler.execute(
                samples={"samples": torch.zeros((1, 24, 7, 12, 20))}, start_from="empty latent",
                checkpoint="h3", prompt="test", sampler="euler", steps=8, denoise=1.0, seed=1, vram_budget="auto",
                reference_images={"ref_image_0": picture}, text_encoder="text", video_vae="video", audio_vae="audio",
            )
        self.assertIs(generate.call_args.args[8][0], picture)
        self.assertEqual((generate.call_args.kwargs["pins"], generate.call_args.kwargs["refmods"]), ((), ()))

    def test_ref2va_refinement_adds_locked_frames_as_guides(self):
        first = torch.full((1, 8, 8, 3), 0.7)
        latent = {"samples": torch.ones((1, 24, 7, 12, 20))}
        with (patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "encode_conditions", return_value=([("cond", {})], Mock())),
              patch.object(sampler_node, "add_frame_guides", return_value=[("guided", {})]) as guides,
              patch.object(sampler_node, "refine_latent", return_value=latent) as refine):
            sampler_node.TelaRef2VASampler.execute(
                samples=latent, start_from="input latent", checkpoint="h3", prompt="test", sampler="euler",
                steps=3, denoise=0.2, seed=1, vram_budget="auto", lock_first_frame=first,
                reference_images={"ref_image_0": torch.zeros((1, 8, 8, 3))},
                text_encoder="text", video_vae="video", audio_vae="audio",
            )
        self.assertIs(guides.call_args.args[2], first)
        self.assertIsNone(guides.call_args.args[3])
        self.assertEqual(refine.call_args.args[2], [("guided", {})])

    def test_segment_overlap_uses_actual_lengths_for_pins_video_and_audio(self):
        v2 = load_plugin_module("sampler_v2")
        rate = 32000
        a = torch.arange(56).reshape(-1, 1, 1, 1)
        b = (100 + torch.arange(39)).reshape(-1, 1, 1, 1)
        audio_a = {"sample_rate": rate, "waveform": torch.ones(1, 2, 74400)}
        audio_b = {"sample_rate": rate, "waveform": torch.arange(52000).expand(1, 2, -1).float()}
        for n in (0, 1, 3, 5):
            with self.subTest(n=n):
                pins, overlap = v2.TelaRef2VATailPins.execute(a, n).args
                self.assertEqual([(i, frame.item()) for i, frame in pins],
                                 list(enumerate(range(len(a) - n, len(a)))))
                images, audio = v2.TelaJoinH3Segments.execute(a, audio_a, b, audio_b, overlap).args
                self.assertTrue(torch.equal(images, torch.cat((a, b[n:]))))
                wave = audio["waveform"]
                self.assertEqual(wave.shape[-1], round(len(images) * rate / 24))
                self.assertEqual(wave[0, 0, 74399].item(), 1)
                split = round(56 * rate / 24)
                self.assertEqual(wave[0, 0, split - 1].item(), 0)
                self.assertEqual(wave[0, 0, split].item(), round(n * rate / 24))
        with self.assertRaisesRegex(ValueError, "first segment length"):
            v2.TelaRef2VATailPins.execute(a, 57)
        with self.assertRaisesRegex(ValueError, "leave at least one frame"):
            v2.TelaJoinH3Segments.execute(a, audio_a, b, audio_b, 39)

    def test_v2_ref2va_references_forward_frame_locks(self):
        v2 = load_plugin_module("sampler_v2")
        ports = v2.TelaRef2VAReferences.define_schema().inputs
        self.assertEqual([port["id"] for port in ports[-4:]],
                         ["lock_first_frame", "lock_last_frame", "persona_pack", "frame_pins"])
        self.assertEqual([port["display_name"] for port in ports[-4:-2]], ["First Frame", "Last Frame"])
        v1 = {port["id"]: port for port in sampler_node.TelaRef2VASampler.define_schema().inputs}
        self.assertEqual(v1["lock_first_frame"]["display_name"], "First Frame (Ref2VA)")
        references = v2.TelaRef2VAReferences.execute(lock_last_frame="last", persona_pack="hero").args[0]
        self.assertEqual(references, {"frame_locks": (None, "last"), "persona_pack": "hero"})
        self.assertNotIn("frame_locks", v2.TelaRef2VAReferences.execute().args[0])

    def test_video_audio_policy_is_opt_in_without_migrating_existing_references(self):
        v2 = load_plugin_module("sampler_v2")
        old = v2.TelaRef2VAReferences
        new = v2.TelaRef2VAReferencesV2
        legacy, current = old.define_schema(), new.define_schema()
        self.assertTrue(legacy.is_deprecated)
        self.assertFalse(current.is_deprecated)
        self.assertEqual(current.node_id, "MieTelaRef2VAReferencesV2")
        self.assertEqual(current.inputs[0]["default"], "Ignore")
        self.assertEqual(current.inputs[0]["options"], ["Ignore", "Include"])
        self.assertEqual([i["id"] for i in current.inputs[1:]], [i["id"] for i in legacy.inputs])
        self.assertEqual(old.execute().args[0], {})
        self.assertEqual(new.execute().args[0], {"include_guide_audio": False})
        self.assertEqual(new.execute(video_audio="Include", lock_first_frame="pic").args[0],
                         {"include_guide_audio": True, "frame_locks": ("pic", None)})
        with self.assertRaisesRegex(ValueError, "Video Audio"):
            new.execute(video_audio="automatic")

    def test_plato_key_is_routed_to_only_the_active_encoder_and_does_not_persist(self):
        loader = load_plugin_module("sampler_v2").TelaH3Models
        args = ("base", "donor", "video", "audio")
        old = loader.execute(*args).args[0]
        self.assertNotIn("plato_key", old)
        self.assertEqual(old, loader.execute(*args, plato_key="none").args[0])
        small = loader.execute(*args, plato_key="test.safetensors").args[0]
        settings = dict(samples={"samples": torch.zeros(1, 24, 12, 2, 4)}, model_type="FL2VA",
                        prompt="test", sampler="euler", steps=4, denoise=1., seed=1)
        with (patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as render,
              patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node.folder_paths, "get_full_path_or_raise", return_value="/keys/test") as resolve):
            sampler_node.sample_h3(**settings, **small, start_from="empty latent")
            resolve.assert_called_once_with("plato_keys", "test.safetensors")
            self.assertEqual(render.call_args.kwargs["host_options"]["plato-key"], "/keys/test")
            sampler_node.sample_h3(**settings, **old, start_from="empty latent")
            self.assertNotIn("plato-key", render.call_args.kwargs["host_options"])
            with (patch.object(sampler_node, "encode_conditions", return_value=([], None)) as encode,
                  patch.object(sampler_node, "refine_latent", return_value={}) as refine):
                sampler_node.sample_h3(**settings, **small, start_from="input latent")
                self.assertEqual(encode.call_args.kwargs["plato_key"], "test.safetensors")
                self.assertNotIn("plato-key", refine.call_args.kwargs["host_options"])

    def test_native_guide_audio_policy_and_fixed_track(self):
        node = load_plugin_module("sampler_v2").TelaRef2VAReferencesV2
        guide, voice, fixed = object(), object(), object()
        settings = dict(samples={"samples": torch.zeros(1, 24, 12, 2, 4)}, start_from="empty latent",
                        model_type="Ref2VA", checkpoint="base", prompt="test", sampler="euler", steps=4,
                        denoise=1., seed=1, text_encoder="text", video_vae="video", audio_vae="audio")
        with (patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as render,
              patch.object(sampler_node, "sampler_outputs")):
            for mode in ("Ignore", "Include"):
                refs = node.execute(video_audio=mode, reference_video=guide).args[0]
                for count in range(4):
                    clips = [voice] + [object() for _ in range(2)]
                    sampler_node.sample_h3(**settings, **refs, reference_audio=voice if count else None,
                                           additional_reference_audio={f"audio_{i-1}": clips[i] for i in range(1, count)})
                    call = render.call_args
                    self.assertIs(call.args[9], guide)
                    self.assertEqual(call.kwargs["include_guide_audio"], mode == "Include")
                    self.assertEqual(call.kwargs["audio_mode"], "generate")
                    single = count == 1 and mode == "Ignore"
                    self.assertIs(call.args[10], voice if single else None)
                    self.assertEqual(call.kwargs["audio_refs"], () if single else tuple(clips[:count]))
                sampler_node.sample_h3(**settings, **refs, source_audio=fixed)
                self.assertIs(render.call_args.args[10], fixed)
                self.assertEqual(render.call_args.kwargs["audio_mode"], "forced")
                self.assertFalse(render.call_args.kwargs["include_guide_audio"])
                self.assertEqual(render.call_args.kwargs["audio_refs"], ())
                batch = torch.zeros(5, 32, 64, 3)
                refs = node.execute(video_audio=mode, reference_video=batch).args[0]
                sampler_node.sample_h3(**settings, **refs, reference_audio=voice)
                self.assertIs(render.call_args.args[10], voice)
                self.assertFalse(render.call_args.kwargs["include_guide_audio"])
                self.assertEqual(render.call_args.kwargs["audio_refs"], ())
            sampler_node.sample_h3(**settings, reference_video=guide, reference_audio=voice)
            self.assertTrue(render.call_args.kwargs["include_guide_audio"])
            self.assertIs(render.call_args.args[10], voice)
            self.assertEqual(render.call_args.kwargs["audio_refs"], ())

    def test_v2_frame_pins_can_chain_images_of_different_sizes(self):
        v2 = load_plugin_module("sampler_v2")
        first = torch.rand((2, 8, 12, 3))
        second = torch.rand((1, 16, 8, 3))
        pins = v2.TelaRef2VAFramePins.execute(first, "4, 2").args[0]
        combined = v2.TelaRef2VAFramePins.execute(second, "9", pins).args[0]
        self.assertEqual([index for index, _ in combined], [4, 2, 9])
        self.assertEqual([index for index, _ in pins], [4, 2])
        for (_, frame), expected in zip(combined, (first[:1], first[1:], second), strict=True):
            self.assertTrue(torch.equal(frame, expected))
        references = v2.TelaRef2VAReferences.execute(frame_pins=combined).args[0]
        self.assertIs(references["frame_pins"], combined)
        with self.assertRaisesRegex(ValueError, "one.*index.*per image"):
            v2.TelaRef2VAFramePins.execute(first, "0")
        for bad in ("2,", "2,2.5", "1,-2"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "non-negative integers"):
                v2.TelaRef2VAFramePins.execute(first, bad)

    def test_ref2va_frame_pins_keep_sheet_order_and_accept_middle_only(self):
        v2 = load_plugin_module("sampler_v2")
        ordinary, first, last, middle, another = [torch.rand((1, 8, 8, 3)) for _ in range(5)]
        model = dict(checkpoint="h3", text_encoder="text", video_vae="video", audio_vae="audio")
        latent = {"samples": torch.zeros((1, 24, 7, 12, 20))}
        options = {"residency_policy": "Automatic"}
        with (patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate):
            references = v2.TelaRef2VAReferences.execute(
                lock_first_frame=first, lock_last_frame=last,
                reference_images={"ref_image_0": ordinary}, frame_pins=((3, middle), (2, another)),
            ).args[0]
            v2.TelaRef2VASamplerV2.execute(model, "test", latent, references, options)
            self.assertEqual(generate.call_args.kwargs["pins"], [None, 0, 21, 3, 2])
            self.assertEqual(generate.call_args.kwargs["residency_policy"], "Automatic")
            for actual, expected in zip(generate.call_args.args[8], [ordinary, first, last, middle, another], strict=True):
                self.assertIs(actual, expected)
            v2.TelaRef2VASamplerV2.execute(model, "test", latent, {"frame_pins": ((3, middle),)})
            self.assertEqual(generate.call_args.kwargs["pins"], [3])

    def test_frame_pin_errors_identify_bad_mode_index_or_image(self):
        image = torch.rand((1, 8, 8, 3))
        valid = dict(model_type="Ref2VA", start_from="empty latent", checkpoint="h3", prompt="test",
                     sampler="euler", steps=3, denoise=0.0, seed=1,
                     text_encoder="text", video_vae="video", audio_vae="audio",
                     samples={"samples": torch.zeros((1, 24, 7, 12, 20))})
        for changes, error in (
            ({"start_from": "input latent", "frame_pins": ((2, image),)}, "Ref2VA.*empty latent"),
            ({"model_type": "FL2VA", "frame_pins": ((2, image),)}, "Ref2VA.*empty latent"),
            ({"frame_pins": ((22, image),)}, "22.*out of range"),
            ({"frame_pins": ((True, image),)}, "integer"),
            ({"frame_pins": ((2, image.expand(2, -1, -1, -1)),)}, "one IMAGE"),
            ({"frame_pins": ((2, image), (2, image))}, "Frame 2.*pin 1.*pin 2"),
            ({"frame_locks": (None, image), "frame_pins": ((21, image),)}, "Frame 21.*Last Frame.*pin 1"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                sampler_node.sample_h3(**(valid | changes))

    def test_connected_sigmas_take_precedence_over_zero_denoise_widget(self):
        with (patch.object(sampler_node, "sampler_outputs"),
              patch.object(sampler_node, "generate_latent", return_value=({}, {}, None)) as generate):
            sampler_node.TelaFL2VASampler.execute(
                samples={"samples": torch.zeros((1, 24, 7, 12, 20))}, start_from="empty latent",
                checkpoint="h3", prompt="test", sampler="piflow", steps=6, denoise=0.0, seed=1,
                vram_budget="auto", sigmas=torch.tensor([1, 0.5, 0]),
                text_encoder="text", video_vae="video", audio_vae="audio",
            )
        generate.assert_called_once()
        self.assertEqual(generate.call_args.args[5:7], ("piflow", "1,0.5,0"))

    def test_load_vae_caches_instances_and_explains_int8_convrot_failure(self):
        fake_vae = Mock()
        fake_vae.throw_exception_if_invalid = Mock()
        cache = {}
        with patch.object(sampler_node, "resolve_weight", return_value=pathlib.Path("F:/vae/minimax_h3_video_vae_fp16.safetensors")), \
             patch.object(sampler_node.comfy.utils, "load_torch_file", return_value=({}, {}), create=True) as load_fn, \
             patch.object(sampler_node.comfy.sd, "VAE", return_value=fake_vae, create=True):
            first = sampler_node.load_vae("fp16.safetensors", "default.safetensors", cache=cache)
            second = sampler_node.load_vae("fp16.safetensors", "default.safetensors", cache=cache)
            self.assertIs(first, second)
            load_fn.assert_called_once()

        with patch.object(sampler_node, "resolve_weight", return_value=pathlib.Path("F:/vae/minimax_h3_video_vae_int8_convrot.safetensors")), \
             patch.object(sampler_node.comfy.utils, "load_torch_file", side_effect=RuntimeError("unsupported quant"), create=True):
            with self.assertRaisesRegex(ValueError, "FP16 H3 Video VAE"):
                sampler_node.load_vae("int8.safetensors", "default.safetensors")

    def test_two_submissions_latent_only_then_images_connected_returns_real_frames(self):
        # Simulate ComfyUI's input-signature cache across two runs:
        # Run 1 only reads video_latent (slot 0); Run 2 wires images (slot 2) without changing sampler inputs.
        cache = {}
        empty_latent = {"samples": torch.zeros((1, 24, 12, 32, 20))}
        expected_frames = torch.full((39, 512, 320, 3), 0.5, dtype=torch.float32)
        expected_audio = {"waveform": torch.zeros((1, 2, 52000)), "sample_rate": 32000}

        def run_with_comfy_cache(cache_key, run_fn):
            if cache_key not in cache:
                cache[cache_key] = run_fn()
            return cache[cache_key]

        with patch.object(sampler_node, "generate_latent", return_value=(
            {"samples": torch.ones((1, 24, 12, 32, 20))}, expected_audio, expected_frames,
        )) as gen_mock:
            key = ("FL2VA", "empty latent", "ckpt.safetensors", "hello", "euler", 6, 1.0, 66)
            inputs = dict(
                samples=empty_latent, start_from="empty latent", checkpoint="ckpt.safetensors",
                prompt="hello", sampler="euler", steps=6, denoise=1.0, seed=66, vram_budget="auto",
                text_encoder="enc.safetensors", video_vae="minimax_h3_video_vae_int8_convrot.safetensors",
                audio_vae="aud.safetensors",
            )
            # Submission 1: user only consumes slot 0 (video_latent).
            first_out = run_with_comfy_cache(key, lambda: sampler_node.TelaFL2VASampler.execute(**inputs))
            _ = first_out.args[0]

            # Submission 2: user connects slot 2 (images) to SaveVideo / PreviewImage with identical inputs (cache hit).
            second_out = run_with_comfy_cache(key, lambda: self.fail("Expected ComfyUI cache hit on identical inputs"))
            gen_mock.assert_called_once()
            self.assertEqual(gen_mock.call_args.kwargs["preview"], True)
            self.assertIs(gen_mock.call_args.kwargs["vae_tileshare"], False)
            self.assertEqual(tuple(second_out.args[2].shape), (39, 512, 320, 3))
            sampler_node.TelaFL2VASampler.execute(**inputs, vae_tileshare=True)
            self.assertIs(gen_mock.call_args.kwargs["vae_tileshare"], True)
            sampler_node.TelaFL2VASampler.execute(**inputs, force_single_pass=True)
            self.assertIs(gen_mock.call_args.kwargs["force_single_pass"], True)

    def test_input_latent_ignores_keep_audio_for_both_samplers(self):
        populated = {"samples": torch.ones((1, 24, 17, 20, 32))}
        keep_audio = {"waveform": torch.ones((1, 2, 90000)), "sample_rate": 32000}
        fake_vae = Mock()
        fake_vae.decode.return_value = torch.ones((56, 2, 2, 3))

        fake_audio_nodes = types.ModuleType("comfy_extras.nodes_audio")
        fake_audio_nodes.VAEEncodeAudio = types.SimpleNamespace(
            execute=Mock(return_value=types.SimpleNamespace(args=({"samples": torch.ones((1, 32, 2, 94))},)))
        )
        fake_audio_nodes.vae_decode_audio = Mock()

        for model_type in ("FL2VA", "Ref2VA"):
            for denoise in (0.0, 0.2):
                with (
                    self.subTest(model_type=model_type, denoise=denoise),
                    patch.dict(sys.modules, {"comfy_extras": types.ModuleType("comfy_extras"),
                                             "comfy_extras.nodes_audio": fake_audio_nodes}),
                    patch.object(sampler_node, "encode_conditions", return_value=([("cond", {})], Mock())),
                    patch.object(sampler_node, "load_vae", return_value=fake_vae),
                    patch.object(sampler_node, "refine_latent", return_value=populated) as refine_mock,
                ):
                    out = sampler_node.sample_h3(
                        samples=populated, start_from="input latent", model_type=model_type,
                        checkpoint="ckpt.safetensors", prompt="refine", sampler="euler",
                        steps=3, denoise=denoise, seed=77, vram_budget="auto",
                        source_audio=keep_audio, text_encoder="enc.safetensors",
                        video_vae="minimax_h3_video_vae_fp16.safetensors", audio_vae="aud.safetensors",
                    )
                    self.assertEqual(torch.count_nonzero(out.args[1]["waveform"]).item(), 0)
                    if denoise:
                        self.assertIsNone(refine_mock.call_args.args[1])
                    else:
                        refine_mock.assert_not_called()
        fake_audio_nodes.VAEEncodeAudio.execute.assert_not_called()

    def test_masked_ref2va_replay_forwards_mask_and_both_voice_references(self):
        latent = {"samples": torch.zeros(1, 24, 7, 4, 4), "noise_mask": torch.tensor([0., 0., 1., 1., 1., 1., 1.])}
        voice_a, voice_b = object(), object()
        inputs = dict(samples=latent, start_from="input latent", model_type="Ref2VA",
                      checkpoint="ckpt", prompt="next shot", sampler="euler", steps=8, denoise=1,
                      seed=55, vram_budget="auto", text_encoder="enc", video_vae="vae", audio_vae="audio",
                      reference_image=torch.zeros(1, 32, 32, 3), reference_audio=voice_a,
                      additional_reference_audio={"audio_0": voice_b})
        with (patch.object(sampler_node, "encode_conditions", return_value=([], None)) as encode,
              patch.object(sampler_node, "refine_latent", return_value=latent) as replay,
              patch.object(sampler_node, "sampler_outputs")):
            sampler_node.sample_h3(**inputs)
            self.assertEqual(tuple(encode.call_args.kwargs["audio_references"]), (voice_a, voice_b))
            self.assertTrue(torch.equal(replay.call_args.kwargs["video_mask"].flatten(), latent["noise_mask"]))
            unmasked = {"samples": latent["samples"]}
            with self.assertRaisesRegex(ValueError, "Multiple standalone"):
                sampler_node.sample_h3(**(inputs | {"samples": unmasked}))
            with self.assertRaisesRegex(ValueError, "Keep Audio"):
                sampler_node.sample_h3(**(inputs | {"samples": unmasked, "start_from": "empty latent",
                                                   "source_audio": object()}))
            with self.assertRaisesRegex(ValueError, "input latent"):
                sampler_node.sample_h3(**(inputs | {"start_from": "empty latent"}))
            with self.assertRaisesRegex(ValueError, "require Ref2VA"):
                sampler_node.sample_h3(**(inputs | {"model_type": "FL2VA"}))
            sampler_node.sample_h3(**(inputs | {"model_type": "FL2VA", "reference_image": None,
                                                "reference_audio": None, "additional_reference_audio": None,
                                                "steps": 3, "denoise": 0.2}))
            self.assertTrue(torch.equal(replay.call_args.kwargs["video_mask"].flatten(), latent["noise_mask"]))

    def test_refinement_keeps_encoder_alive_for_subprocess_vram_cleanup(self):
        latent = {"samples": torch.ones((1, 24, 17, 20, 32))}
        encoder_refs = []

        def encode_conditions(*args, **kwargs):
            encoder = Mock()
            encoder_refs.append(weakref.ref(encoder))
            return [], encoder

        def refine_latent(*args, **kwargs):
            self.assertIsNotNone(encoder_refs[0]())
            return latent

        with (
            patch.object(sampler_node, "encode_conditions", side_effect=encode_conditions),
            patch.object(sampler_node, "refine_latent", side_effect=refine_latent),
            patch.object(sampler_node, "sampler_outputs", return_value=latent),
        ):
            sampler_node.sample_h3(
                samples=latent, start_from="input latent", model_type="FL2VA",
                checkpoint="ckpt.safetensors", prompt="refine", sampler="euler",
                steps=3, denoise=0.2, seed=77, vram_budget="auto",
                text_encoder="enc.safetensors", video_vae="video.safetensors", audio_vae="audio.safetensors",
            )
        self.assertIsNone(encoder_refs[0]())

    def test_latent_and_refine_nodes_retain_logs_while_deleting_large_tensors(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            fake_exe = root / "runtime" / "bin" / "tela.exe"
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_bytes(b"exe")
            if sys.platform == "win32":
                library = fake_exe.with_name("h3.dll")
            else:
                library = fake_exe.parent.parent / "lib" / "libh3.so"
                library.parent.mkdir()
            library.write_bytes(b"library")
            tok = root / "runtime" / "assets" / "qwen2-tokenizer"
            tok.mkdir(parents=True)
            (tok / "vocab.json").write_text("{}", encoding="utf-8")
            temp_dir = root / "temp"

            def fake_latent_process(cmd, output, *_args, **_kwargs):
                job = json.loads(pathlib.Path(cmd[2]).read_text(encoding="utf-8"))
                self.assertIs(job["vae_tileshare"], True)
                self.assertIs(job["force_single_pass"], True)
                self.assertEqual(job["shift"], "12/3")
                expected_steps = 65 if job["audio_mode"] == "generate" else 0
                self.assertEqual(job["loras"], ["pika:1:branch"] if expected_steps else [])
                self.assertEqual(job["return_audio_steps"], expected_steps)
                self.assertNotIn("live_preview", job)
                output.with_suffix(".log").write_text("stages sample_ms=12.3\n", encoding="utf-8")
                np.savez(
                    output,
                    latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                    audio=np.zeros((52000, 2), dtype=np.float32),
                    audio_rate=np.int64(32000),
                    frames=np.zeros((39, 512, 320, 3), dtype=np.uint8),
                    **({"audio_latent": np.ones((32, 2, 65), dtype=np.float32)} if expected_steps else {}),
                )

            with patch.object(latent_node, "find_executable", return_value=fake_exe), \
                 patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(temp_dir)), \
                 patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)), \
                 patch.object(latent_node, "resolve_weight", return_value=fake_exe), \
                 patch.object(latent_node, "run_output_process", side_effect=fake_latent_process):
                latent, _, _ = latent_node.generate_latent(
                    "ckpt.safetensors", "prompt", (320, 512, 39), 1, "auto", "euler", "1,0",
                    (backend.LoRA(pathlib.Path("pika"), 1, "auto"),),
                    [], None, None, preview=True, vae_tileshare=True, force_single_pass=True, return_audio_latent=True,
                )
                self.assertEqual(tuple(latent["generated_audio"].shape), (1, 32, 2, 65))
                with (patch.object(latent_node, "manual_runtime_identity", return_value=("0.5.22", 5)),
                      patch.object(latent_node.folder_paths, "get_full_path", return_value=None, create=True),
                      self.assertRaisesRegex(FileNotFoundError, "TAEH3 Native needs")):
                    latent_node.generate_latent(
                        "ckpt.safetensors", "prompt", (320, 512, 39), 1, "auto", "euler", "1,0", (),
                        [], None, None, live_preview=True, preview_settings={"decoder": "TAEH3 Native"},
                    )
                track = {"waveform": torch.ones(1, 2, 52000), "sample_rate": 32000}
                for mode in ("forced", "forced:0ms-500ms"):
                    locked, _, _ = latent_node.generate_latent(
                        "ckpt.safetensors", "prompt", (320, 512, 39), 1, "auto", "euler", "1,0", (),
                        [], None, track, audio_mode=mode, vae_tileshare=True, force_single_pass=True,
                        return_audio_latent=True,
                    )
                    self.assertNotIn("generated_audio", locked)
            logs = list(temp_dir.rglob("tela.log"))
            npz_files = list(temp_dir.rglob("*.npz"))
            self.assertEqual(len(logs), 3)
            self.assertEqual(npz_files, [])

            def fake_refine_process(_cmd, output, *_args, **_kwargs):
                self.assertEqual([_cmd[i+1] for i, option in enumerate(_cmd) if option == "--lora"],
                                 ["none", "tao:0.75:fold", "style=-2:-2:branch"])
                self.assertEqual(_cmd[_cmd.index("--preload-codecs") + 1], "off")
                self.assertEqual(_cmd[_cmd.index("--ram-budget") + 1], "32gb")
                self.assertEqual(_cmd[_cmd.index("--gpu-limit") + 1], "60")
                self.assertEqual(_cmd[_cmd.index("--request") + 1], "request.safetensors")
                self.assertEqual(_kwargs["cwd"], output.parent)
                output.with_suffix(".log").write_text("stages sample_ms=5.0\n", encoding="utf-8")
                output.write_bytes(b"safetensors")

            with patch.object(refine_node, "find_executable", return_value=fake_exe), \
                 patch.object(refine_node, "find_h3_library", side_effect=FileNotFoundError), \
                 patch.object(refine_node.folder_paths, "get_temp_directory", return_value=str(temp_dir)), \
                 patch.object(refine_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)), \
                 patch.object(refine_node, "build_request", return_value={}), \
                 patch.object(refine_node, "save_file", side_effect=lambda _d, p: pathlib.Path(p).write_bytes(b"req")), \
                 patch.object(refine_node, "run_output_process", side_effect=fake_refine_process), \
                 patch.object(refine_node, "load_file", return_value={"video": torch.zeros((24, 12, 32, 20))}):
                refine_node.refine_latent(
                    torch.zeros((1, 24, 12, 32, 20)), None, [], "ckpt.safetensors",
                    (backend.LoRA(pathlib.Path("tao"), .75, "fold"), backend.LoRA(pathlib.Path("style=-2"), -2, "branch")),
                    "euler", torch.tensor([0.2, 0.0]), 1, "auto",
                    host_options={"preload-codecs": "on", "ram-budget": "32gb", "gpu-limit": "60"},
                )
            refine_logs = list(temp_dir.rglob("refined.log"))
            st_files = list(temp_dir.rglob("*.safetensors"))
            self.assertEqual(len(refine_logs), 1)
            self.assertEqual(st_files, [])

    def test_native_callers_forward_the_vram_handoff_to_the_worker_and_its_fallback(self):
        handoffs = (("8gb", True), ("auto", False))
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            fake_exe = root / "runtime" / "bin" / "tela.exe"
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_bytes(b"exe")
            if sys.platform == "win32":
                library = fake_exe.with_name("h3.dll")
            else:
                library = fake_exe.parent.parent / "lib" / "libh3.so"
                library.parent.mkdir()
            library.write_bytes(b"library")
            tok = root / "runtime" / "assets" / "qwen2-tokenizer"
            tok.mkdir(parents=True)
            (tok / "vocab.json").write_text("{}", encoding="utf-8")

            def fake_latent_process(cmd, output, *_args, **_kwargs):
                np.savez(output, latent=np.zeros((24, 12, 32, 20), dtype=np.float32),
                         audio=np.zeros((3200, 2), dtype=np.float32), audio_rate=np.int64(32000),
                         frames=np.zeros((1, 8, 8, 3), dtype=np.uint8))

            with (patch.object(latent_node, "find_executable", return_value=fake_exe),
                  patch.object(latent_node.folder_paths, "get_temp_directory", return_value=str(root / "temp")),
                  patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(fake_exe)),
                  patch.object(latent_node, "resolve_weight", return_value=fake_exe),
                  patch.object(latent_node, "try_resident_task", return_value=False) as resident,
                  patch.object(latent_node, "prepare_vram_for_subprocess") as prepare,
                  patch.object(latent_node, "run_output_process", side_effect=fake_latent_process) as run):
                for budget, switch in handoffs:
                    with self.subTest(stage="generate", budget=budget):
                        extra = {"keep_comfy_models": True} if switch else {}
                        latent_node.generate_latent("ckpt.safetensors", "prompt", (320, 512, 39), 1, budget, "euler",
                                                    "1,0", (), [], None, None, **extra)
                        expected = dict(vram_budget=budget, keep_comfy_models=switch)
                        self.assertEqual({key: resident.call_args.kwargs[key] for key in expected}, expected)
                        self.assertEqual(resident.call_args.kwargs["residency_policy"], latent_node.AUTOMATIC)
                        # The worker could not be used: the one-shot fallback frees VRAM with the same handoff.
                        self.assertEqual(prepare.call_args.args, (latent_node.model_management,))
                        self.assertEqual(prepare.call_args.kwargs, expected)
                        self.assertEqual(pathlib.Path(run.call_args.args[0][2]).name, "render.json")
                self.assertEqual((resident.call_count, prepare.call_count, run.call_count), (2, 2, 2))

            video = torch.zeros((1, 24, 12, 2, 2))
            exe = root / "tela.exe"
            exe.touch()
            work = root / "refine"
            with (patch.object(refine_node, "find_executable", return_value=exe),
                  patch.object(refine_node, "find_h3_library", return_value=root / "tela.dll"),
                  patch.object(refine_node, "manual_runtime_identity", return_value=("0.5.20", 5)),
                  patch.object(refine_node.folder_paths, "get_full_path_or_raise", return_value=str(exe)),
                  patch.object(refine_node, "allocate_comfy_task_directory", return_value=work),
                  patch.object(refine_node, "try_resident_task", return_value=False) as resident,
                  patch.object(refine_node, "prepare_vram_for_subprocess") as prepare,
                  patch.object(refine_node, "run_output_process") as run,
                  patch.object(refine_node, "save_file"),
                  patch.object(refine_node, "load_file", side_effect=lambda _path: {"video": video[0]})):
                for budget, switch in handoffs:
                    with self.subTest(stage="replay", budget=budget):
                        work.mkdir(exist_ok=True)
                        extra = {"keep_comfy_models": True} if switch else {}
                        refine_node._replay_request({}, video, None, "base", (), "euler", budget, None,
                                                    refine_node.AUTOMATIC, 0, **extra)
                        expected = dict(vram_budget=budget, keep_comfy_models=switch)
                        self.assertEqual({key: resident.call_args.kwargs[key] for key in expected}, expected)
                        self.assertEqual(prepare.call_args.args, (refine_node.model_management,))
                        self.assertEqual(prepare.call_args.kwargs, expected)
                        self.assertEqual(pathlib.Path(run.call_args.args[0][2]).name, "replay.json")
                self.assertEqual((resident.call_count, prepare.call_count, run.call_count), (2, 2, 2))

    def test_native_replay_enables_audio_only_for_joint_generation(self):
        video = torch.zeros((1, 24, 12, 2, 2))
        audio = torch.ones((1, 32, 2, 65))
        for history, preload in ((0, "on"), (36, "on"), (0, None), (36, "off")):
            with tempfile.TemporaryDirectory() as directory, self.subTest(history=history, preload=preload):
                root = pathlib.Path(directory)
                exe = root / "tela.exe"
                exe.touch()

                def resident(_exe, _lib, config, *_args, history=history, **_kwargs):
                    job = json.loads(config.read_text(encoding="utf-8"))
                    self.assertEqual(job["return_audio_steps"], 65 if history else 0)
                    self.assertEqual([x for x in job["options"] if x.startswith("lora=")],
                                     ["lora=none", "lora=tao:0.75:fold", "lora=style=-2:-2:branch"])
                    self.assertEqual([x for x in job["options"] if x.startswith("preload-codecs=")],
                                     ["preload-codecs=off"])
                    self.assertIn("ram-budget=40gb", job["options"])
                    self.assertIn("gpu-limit=70", job["options"])
                    self.assertIn("audio=generate" if history else "audio=none", job["options"])
                    self.assertEqual("decode=off" in job["options"], bool(history))
                    return True

                with (patch.object(refine_node, "find_executable", return_value=exe),
                      patch.object(refine_node, "find_h3_library", return_value=root / "tela.dll"),
                      patch.object(refine_node, "manual_runtime_identity", return_value=("0.5.20", 5)),
                      patch.object(refine_node, "audio_continuation_path", return_value="replay"),
                      patch.object(refine_node.folder_paths, "get_full_path_or_raise", return_value=str(exe)),
                      patch.object(refine_node, "allocate_comfy_task_directory", return_value=root),
                      patch.object(refine_node, "try_resident_task", side_effect=resident) as run,
                      patch.object(refine_node, "save_file"),
                      patch.object(refine_node, "load_file", return_value={"video": video[0], "audio": audio[0]})):
                    stack = (backend.LoRA(pathlib.Path("tao"), .75, "auto"),
                             backend.LoRA(pathlib.Path("style=-2"), -2, "branch"))
                    with patch.object(load_plugin_module("lora_modes"), "_checkpoint_format", return_value="INT8"):
                        options = {"ram-budget": "40gb", "gpu-limit": "70"}
                        if preload is not None:
                            options["preload-codecs"] = preload
                        original = options.copy()
                        result = refine_node._replay_request({}, video, audio, "base", stack, "euler", "auto",
                                                             None, refine_node.AUTOMATIC, history,
                                                             host_options=options)
                        self.assertEqual(options, original)
                run.assert_called_once()
                self.assertEqual("generated_audio" in result, bool(history))

    def test_refinement_cleanup_does_not_hide_results_or_render_errors(self):
        video = torch.zeros((1, 24, 2, 4, 4))
        loaded = torch.ones_like(video[0])
        original_unlink = pathlib.Path.unlink
        for error in (None, RuntimeError("Tela render failed")):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as directory:
                work = pathlib.Path(directory)
                request = work / "request.safetensors"
                output = work / "refined.safetensors"
                request.write_bytes(b"request")
                output.write_bytes(b"result")
                requests = []

                def unlink(path, *, missing_ok=False, request=request, requests=requests):
                    if path == request:
                        requests.append(path)
                        if len(requests) > 1:
                            return original_unlink(path, missing_ok=missing_ok)
                    locked = PermissionError("File held by another process")
                    locked.winerror = 32
                    raise locked

                with (
                    patch.object(refine_node, "find_executable", return_value=work / "tela.exe"),
                    patch.object(refine_node, "allocate_comfy_task_directory", return_value=work),
                    patch.object(refine_node, "build_request", return_value={}),
                    patch.object(refine_node, "save_file"),
                    patch.object(refine_node, "run_output_process", side_effect=error),
                    patch.object(refine_node, "load_file", return_value={"video": loaded}),
                    patch.object(refine_node, "sleep", create=True),
                    patch.object(pathlib.Path, "unlink", unlink),
                    self.assertLogs(refine_node.__name__, level="WARNING") as logs,
                ):
                    args = (video, None, [], "h3.safetensors", (), "euler", torch.tensor([0.2, 0.0]), 1, "auto")
                    if error is None:
                        result = refine_node.refine_latent(*args)["samples"]
                        torch.testing.assert_close(result, loaded.unsqueeze(0))
                        if sys.platform == "win32":
                            self.assertNotEqual(result.data_ptr(), loaded.data_ptr())
                    else:
                        with self.assertRaisesRegex(RuntimeError, "Tela render failed"):
                            refine_node.refine_latent(*args)
                self.assertFalse(request.exists())
                self.assertTrue(output.exists())
                self.assertIn(str(output), logs.output[0])


if __name__ == "__main__":
    unittest.main()
