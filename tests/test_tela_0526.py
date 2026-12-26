"""Tela v0.5.26 adaptation: manifest, Spectral forwarding, same-size refine, refine modifiers, CFG and progress bands."""
import ctypes as c
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from _comfy_stubs import load_plugin_module

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install  # noqa: E402

backend = load_plugin_module("backend")
latent_worker = load_plugin_module("latent_worker")
v2 = load_plugin_module("sampler_v2")
ref = load_plugin_module("refvsr_node")
latent_node = load_plugin_module("latent_node")
media = load_plugin_module("cli_media")
image_node = load_plugin_module("image_node")

ROOT = Path(__file__).resolve().parents[1]
# From https://github.com/sfumato-ai/tela/releases/download/v0.5.26/SHA256SUMS.txt
SHA256SUMS = {
    "tela-windows-x86_64.zip": "f951161e9a1dea9ba27caf9b4a82908fda457a89844a6ff51af9736aeae5a25b",
    "tela-windows-x86_64-cu134.zip": "2c7bd3c4231fe8b67dcc29606f2ab6118b900084d6b5ede31d9263126f03fd8e",
    "tela-linux-x86_64.tar.gz": "45df100348c17cee1694fc9aae578643d15cd3c862dc28ba13f40101ecb194cb",
    "tela-linux-x86_64-cu134.tar.gz": "72379e49013b21d967f68a9345c20fce5f6837e4ef264fb8cfe7caaa52f07195",
}


def identity(version, abi=5):
    return patch.object(backend, "manual_runtime_identity", return_value=(version, abi))


class ManifestTests(unittest.TestCase):
    def test_061_dual_platform_packages_and_capabilities(self):
        packages = json.loads((ROOT / "runtime_release.json").read_text(encoding="utf-8"))
        for platform in ("linux", "win32"):
            entries = [item for item in packages[platform] if item["version"] == "v0.6.1"]
            self.assertEqual(sorted(map(install.runtime_build, entries)), ["cu128", "cu134"])
            for entry in entries:
                self.assertEqual(entry["abi"], 5)
                self.assertEqual(entry["url"], f"https://github.com/sfumato-ai/tela/releases/download/v0.6.1/{entry['name']}")
                self.assertRegex(entry["sha256"], r"^[a-f0-9]{64}$")
                self.assertIn("0.6.1", str(install.runtime_directory(ROOT, entry)))
                if platform == "linux":
                    self.assertIn("linux-x86_64", entry["directory"])
        self.assertNotIn("prefix_noise_aug", install.runtime_features("0.5.26", 5))
        self.assertFalse(install.runtime_features("0.6.1", 4))

    def test_v0526_packages_are_listed_with_published_checksums(self):
        manifest = json.loads((ROOT / "runtime_release.json").read_text(encoding="utf-8"))
        for platform, builds in (("win32", ("zip",)), ("linux", ("tar.gz",))):
            entries = [item for item in manifest[platform] if item["version"] == "v0.5.26"]
            self.assertEqual({item.get("cuda", "cu128") for item in entries}, {"cu128", "cu134"})
            for item in entries:
                self.assertIs(item["recommended"], False)
                self.assertEqual(item["abi"], 5)
                self.assertEqual(item["sha256"], SHA256SUMS[item["name"]])
                self.assertEqual(item["url"], f"https://github.com/sfumato-ai/tela/releases/download/v0.5.26/{item['name']}")
                self.assertTrue(item["name"].endswith(builds))
            if platform == "linux":
                self.assertEqual({item["directory"] for item in entries},
                                 {"tela-v0.5.26-linux-x86_64", "tela-v0.5.26-linux-x86_64-cu134"})

    def test_official_archive_aliases(self):
        zip_release = {"name": "tela-windows-x86_64.zip"}
        self.assertEqual(install.archive_aliases(zip_release), ("tela-windows-x86_64.zip", "tela-windows-x86_64-cu128.zip"))
        self.assertEqual(install.archive_aliases({"name": "tela-linux-x86_64-cu128.tar.gz"}),
                         ("tela-linux-x86_64-cu128.tar.gz", "tela-linux-x86_64.tar.gz"))
        self.assertEqual(install.archive_aliases({"name": "tela-linux-x86_64.tar.gz"}),
                         ("tela-linux-x86_64.tar.gz", "tela-linux-x86_64-cu128.tar.gz"))
        for name in ("tela-windows-x86_64-cu134.zip", "tela-linux-x86_64-cu134.tar.gz"):
            self.assertEqual(install.archive_aliases({"name": name, "cuda": "cu134"}), (name,))
        # Every published package is found under its manifest name first.
        manifest = json.loads((ROOT / "runtime_release.json").read_text(encoding="utf-8"))
        for platform in ("win32", "linux"):
            for entry in manifest[platform]:
                if entry["version"] == "v0.5.26":
                    self.assertEqual(install.archive_aliases(entry)[0], entry["name"])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy, suffixed = root / "tela-windows-x86_64.zip", root / "tela-windows-x86_64-cu128.zip"
            self.assertEqual(install.offline_archive_path(root, zip_release), legacy)
            suffixed.write_bytes(b"x")
            self.assertEqual(install.offline_archive_path(root, zip_release), suffixed)
            legacy.write_bytes(b"stale")
            # With both names present, the file matching this release wins, then any approved release,
            # else the legacy name as before.
            self.assertEqual(install.offline_archive_path(root, zip_release), legacy)
            checksum = hashlib.sha256(b"x").hexdigest()
            self.assertEqual(install.offline_archive_path(root, {**zip_release, "sha256": checksum}), suffixed)
            self.assertEqual(install.offline_archive_path(root, {**zip_release, "sha256": "other"}, [{"sha256": checksum}]),
                             suffixed)


class SpectralForwardingTests(unittest.TestCase):
    def test_tela_validates_delta_and_fixed_schedules_still_translate(self):
        for version in ("0.5.25", "0.5.26"):
            with self.subTest(version=version), identity(version):
                for mode in ("on", "speed"):
                    options = v2.TelaSpectralSettings.execute(mode, 0.3, 0.0, "").args[0]
                    self.assertEqual(backend.spectral_wire_options(options, Path(__file__))["spectral"],
                                     f"{mode}:0.3:0.0")
                self.assertEqual(backend.spectral_wire_options({"spectral": "fixed:0.65@0,1@2"}, Path(__file__)),
                                 {"spectral": "on:0.65@0,1@2"})
        self.assertEqual(backend.spectral_wire_options(None, None), {})


class LatentUpscalerArgumentTests(unittest.TestCase):
    def test_modifiers_and_same_size_refine(self):
        argument = latent_worker.latent_upscaler_argument
        self.assertEqual(argument(dict(mode="same_size", denoise=.3, scale=2.)), "none:denoise=0.3")
        self.assertEqual(argument(dict(mode="same_size", denoise=.3, refine_steps=4, refine_sampler="euler")),
                         "none:denoise=0.3:steps=4:sampler=euler")
        self.assertEqual(argument(dict(path="up", mode="denoise", scale=2., denoise=.2, refine_steps=3)),
                         "up:x2:denoise=0.2:steps=3")
        self.assertEqual(argument(dict(path="up", mode="4+2", scale=2., refine_sampler="dpmpp_2m")),
                         "up:x2:4+2:sampler=dpmpp_2m")
        self.assertEqual(argument(dict(path="up", mode="2+1", scale=2., split_sigma=.72)), "up:x2:2+1:split=0.72")
        self.assertEqual(argument(dict(path="up", mode="refvsr", scale=2., denoise=.5, steps=2, refine_sampler="lcm",
                                       refine_steps=7)),
                         "up:x2:denoise=0.5:steps=2:sampler=lcm")
        self.assertEqual(argument(dict(path="up", mode="upscale_only", scale=1.5)), "up:x1.5")
        self.assertFalse(latent_worker.uses_refine_modifiers(dict(path="up", mode="denoise", denoise=.2)))
        self.assertFalse(latent_worker.uses_refine_modifiers(None))
        for spec in (dict(mode="same_size", denoise=.3), dict(path="up", mode="denoise", denoise=.2, refine_steps=2),
                     dict(path="up", mode="4+2", refine_sampler="euler")):
            self.assertTrue(latent_worker.uses_refine_modifiers(spec))

    def test_same_size_keeps_the_full_schedule(self):
        job = dict(checkpoint="base", text_encoder="encoder", video_vae="video", audio_vae="audio",
                   tokenizer="tokenizer", vram_budget="auto", sampler="euler", loras=[], knots="1,.75,.5,.25,0",
                   native_upscale=dict(mode="same_size", denoise=.3, refine_steps=2, refine_sampler="euler"))
        options = latent_worker.generation_options(job, 5)
        self.assertIn("knots=1,.75,.5,.25,0", options)
        self.assertIn("steps=4", options)
        self.assertIn("latent-upscaler=none:denoise=0.3:steps=2:sampler=euler", options)


class SettingsNodeTests(unittest.TestCase):
    def test_native_upscale_settings_new_controls(self):
        setup = v2.TelaNativeUpscaleSettings.execute
        same = setup(v2.NO_UPSCALER, "same_size", 2., .3, refine_steps=2, refine_sampler="euler").args[0]["native_upscale"]
        self.assertEqual(same, dict(mode="same_size", scale=2., denoise=.3, refine_steps=2, refine_sampler="euler"))
        plain = setup("up.safetensors", "denoise", 2., .2).args[0]["native_upscale"]
        self.assertEqual(plain, dict(mode="denoise", scale=2., denoise=.2, path="up.safetensors"))
        # The frontend hides refine_steps outside denoise/same_size and refine_sampler in upscale_only, but
        # saved values still arrive in the prompt. They are ignored, never rejected, like split_sigma.
        split = setup("up.safetensors", "M+N", 2., .2, low_res_steps=4, high_res_steps=2, refine_sampler="lcm",
                      refine_steps=3)
        self.assertEqual(split.args[0]["native_upscale"]["refine_sampler"], "lcm")
        self.assertNotIn("refine_steps", split.args[0]["native_upscale"])
        plain_upscale = setup("up.safetensors", "upscale_only", 2., .2, refine_sampler="euler", refine_steps=2.5)
        self.assertEqual(plain_upscale.args[0]["native_upscale"],
                         dict(mode="upscale_only", scale=2., denoise=.2, path="up.safetensors"))
        with self.assertRaisesRegex(ValueError, "Unknown refine sampler"):
            setup("up.safetensors", "denoise", 2., .2, refine_sampler="pika_6")
        with self.assertRaisesRegex(ValueError, "Unknown refine sampler"):
            setup("up.safetensors", "M+N", 2., .2, refine_sampler="pika_6")
        for bad in (-1, 100, 2.5):
            with self.assertRaises(ValueError):
                setup("up.safetensors", "denoise", 2., .2, refine_steps=bad)
        with self.assertRaises(ValueError):
            setup(v2.NO_UPSCALER, "denoise", 2., .2)
        with self.assertRaises(ValueError):
            setup(v2.NO_UPSCALER, "same_size", 2., 0.)

    def test_native_upscale_validation_ignores_the_hidden_upscaler(self):
        validate = v2.TelaNativeUpscaleSettings.validate_inputs
        missing = FileNotFoundError("Model in folder 'latent_upscale_models' with filename 'gone' not found.")
        with patch.object(v2.folder_paths, "get_full_path_or_raise", side_effect=missing):
            # A same_size or off workflow opened on a machine without the file must still validate.
            for mode in ("same_size", "off"):
                self.assertIs(validate(upscale_model="gone.safetensors", mode=mode), True)
            for mode in ("denoise", "M+N", "upscale_only"):
                message = validate(upscale_model="gone.safetensors", mode=mode)
                self.assertIn("'gone.safetensors' is not in latent_upscale_models", message)
                self.assertIn("same_size/off", message)
            self.assertEqual(validate(upscale_model=v2.NO_UPSCALER, mode="denoise"), v2.NO_UPSCALER)
            # Linked inputs are None before execution. Naming mode here replaces ComfyUI's own combo check.
            self.assertIs(validate(upscale_model="gone.safetensors", mode=None), True)
            self.assertIs(validate(upscale_model=None, mode="denoise"), True)
            self.assertIn("mode: 'stretch'", validate(upscale_model="gone.safetensors", mode="stretch"))
        self.assertIs(validate(upscale_model="up.safetensors", mode="denoise"), True)

    def test_refvsr_settings_stage_two_sampler(self):
        build = ref.TelaRefVSRSettings.execute
        default = build("up.safetensors", 2., .5, 2).args[0]["native_upscale"]
        self.assertNotIn("refine_sampler", default)
        spec = build("up.safetensors", 2., .5, 1, refine_sampler="euler").args[0]["native_upscale"]
        self.assertEqual((spec["steps"], spec["refine_sampler"]), (1, "euler"))
        self.assertTrue(latent_worker.latent_upscaler_argument(spec).endswith("up.safetensors:x2:denoise=0.5:steps=1:sampler=euler"))
        with self.assertRaises(ValueError):
            build("up.safetensors", 2., .5, 2, refine_sampler="nope")

    def test_stage2_warmup_independent_of_refine_modifiers(self):
        native = v2.TelaNativeUpscaleSettings.execute
        old = install.runtime_features("0.5.26", 5)
        new = install.runtime_features("0.6.1", 5)
        self.assertTrue(old < new)
        self.assertIn("prefix_noise_aug", new)
        with (patch.object(v2.folder_paths, "get_full_path_or_raise", return_value="up"),
              patch.object(ref, "weight_path", return_value="up")):
            for value in (0, .2, 1):
                opts = dict(stage2_spark_warmup_mode="Custom", stage2_spark_warmup=value)
                for result in [native("up", mode, 2, .3, **opts) for mode in ("denoise", "same_size", "M+N")] + [
                        ref.TelaRefVSRSettings.execute("up", **opts)]:
                    spec = result.args[0]["native_upscale"]
                    backend.require_stage2_warmup(spec, new)
                    with self.assertRaisesRegex(ValueError, "0.6.1"):
                        backend.require_stage2_warmup(spec, old)
                    self.assertTrue(latent_worker.latent_upscaler_argument(spec).endswith(f":spark-warmup={value}"))
                self.assertNotIn("native_upscale", native("up", "off", 2, .3, **opts).args[0])
                self.assertNotIn("stage2_spark_warmup",
                                 native("up", "upscale_only", 2, .3, **opts).args[0]["native_upscale"])
            legacy = native("up", "denoise", 2, .3, refine_steps=3, stage2_spark_warmup=.2).args[0]["native_upscale"]
            backend.require_stage2_warmup(legacy, old)
            self.assertNotIn("spark-warmup", latent_worker.latent_upscaler_argument(legacy))
            for bad in (-.01, 1.01, True, float("nan")):
                with self.assertRaises(ValueError):
                    native("up", "denoise", 2, .3, stage2_spark_warmup_mode="Custom", stage2_spark_warmup=bad)

    def test_settings_schema_input_order_is_pinned(self):
        # ComfyUI assigns widgets_values positionally, so the saved examples and the index-based hidden flags
        # in web/ (tests/test_workflows.mjs) depend on this exact order. settings_schema places the `options`
        # link, which is not a widget, between the base inputs and the extra inputs.
        native = [item.id for item in v2.TelaNativeUpscaleSettings.define_schema().inputs]
        self.assertEqual(native, ["upscale_model", "mode", "scale", "refine_denoise", "options",
                                  "low_res_steps", "high_res_steps", "split_sigma", "refine_steps", "refine_sampler",
                                  "stage2_spark_warmup_mode", "stage2_spark_warmup"])
        refvsr = [item.id for item in ref.TelaRefVSRSettings.define_schema().inputs]
        self.assertEqual(refvsr, ["upscale_model", "scale", "denoise", "steps", "options", "refine_sampler",
                                  "stage2_spark_warmup_mode", "stage2_spark_warmup"])


class RuntimeGateTests(unittest.TestCase):
    def test_native_generation_requires_v0526_for_refine_modifiers(self):
        old = install.runtime_features("0.5.25", 5)
        new = install.runtime_features("0.5.26", 5)
        self.assertNotIn("latent_refine_modifiers", old)
        self.assertIn("latent_refine_modifiers", new)
        args = ("base", "prompt", (320, 192, 22), 1, "auto", "euler", "1,.5,0", [], [], None, None)
        with patch.object(latent_node, "find_executable", return_value=Path(__file__)), \
                patch.object(latent_node, "find_h3_library", side_effect=KeyError("past the gate")):
            with patch.object(latent_node, "executable_features", return_value=old):
                with self.assertRaisesRegex(ValueError, "v0.5.26"):
                    latent_node.generate_latent(*args, native_upscale=dict(mode="same_size", denoise=.3))
                with self.assertRaisesRegex(ValueError, "v0.5.26"):
                    latent_node.generate_latent(*args, native_upscale=dict(path="up", mode="denoise", scale=2., denoise=.2,
                                                                           refine_sampler="euler"))
                with self.assertRaises(KeyError):
                    latent_node.generate_latent(*args, native_upscale=dict(path="up", mode="denoise", scale=2., denoise=.2))
            with patch.object(latent_node, "executable_features", return_value=new), self.assertRaises(KeyError):
                latent_node.generate_latent(*args, native_upscale=dict(mode="same_size", denoise=.3))

    def test_refvsr_video_requires_v0526_for_stage_two_sampler(self):
        model = dict(checkpoint="ckpt", video_vae="vae", text_encoder="enc", audio_vae="avae")
        options = dict(native_upscale=dict(mode="refvsr", path="up", scale=2., denoise=.5, steps=2, refine_sampler="euler"))
        with patch.object(ref, "find_executable", return_value=Path(__file__)), \
                patch.object(ref, "executable_features", return_value=install.runtime_features("0.5.25", 5)), \
                patch.object(ref, "run_cli") as run:
            with self.assertRaisesRegex(ValueError, "v0.5.26"):
                ref.TelaRefVSRVideo.execute(model, options, object(), "prompt", 1)
            run.assert_not_called()

    def test_refvsr_video_sends_the_stage_two_sampler_on_v0526(self):
        model = dict(checkpoint="ckpt", video_vae="vae", text_encoder="enc", audio_vae="avae")
        options = ref.TelaRefVSRSettings.execute("up.safetensors", 2., .5, 2, refine_sampler="lcm").args[0]
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(ref, "find_executable", return_value=Path(__file__)), \
                patch.object(ref, "executable_features", return_value=install.runtime_features("0.5.26", 5)), \
                patch.object(ref, "allocate_comfy_task_directory", return_value=Path(folder)), \
                patch.object(ref, "upright_video_source", return_value=Path(folder) / "source.mp4"), \
                patch.object(ref, "video_output", side_effect=lambda path: path), \
                patch.object(ref, "run_cli", return_value=Path(folder) / "refvsr.mp4") as run:
            self.assertEqual(ref.TelaRefVSRVideo.execute(model, options, object(), "prompt", 7), Path(folder) / "refvsr.mp4")
            task, args, name = run.call_args.args
            self.assertEqual((task, name), (Path(folder), "refvsr.mp4"))
            upscaler = args[args.index("--latent-upscaler") + 1]
            self.assertTrue(upscaler.endswith("up.safetensors:x2:denoise=0.5:steps=2:sampler=lcm"), upscaler)
            self.assertEqual(args[args.index("--seed") + 1], "7")
            self.assertEqual(args[args.index("--canvas") + 1], str(Path(folder) / "source.mp4"))

    def test_refvsr_video_passes_the_plato_key(self):
        options = ref.TelaRefVSRSettings.execute("up.safetensors").args[0]
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(media.folder_paths, "get_full_path_or_raise", side_effect=lambda kind, name: f"{kind}/{name}"), \
                patch.object(ref, "allocate_comfy_task_directory", return_value=Path(folder)), \
                patch.object(ref, "upright_video_source", return_value=Path(folder) / "source.mp4"), \
                patch.object(ref, "video_output"), patch.object(ref, "run_cli") as run:
            for key, expected in (("none", []), ("2b.safetensors", [("plato_keys", "2b.safetensors")])):
                model = v2.TelaH3Models.execute("ckpt", "enc", "vae", "avae", plato_key=key).args[0]
                ref.TelaRefVSRVideo.execute(model, options, object(), "prompt", 7)
                args = run.call_args.args[1]
                self.assertEqual([Path(b).parts[-2:] for a, b in zip(args, args[1:]) if a == "--plato-key"], expected)

    def test_cli_preserves_tela_error_and_does_not_retry(self):
        error = RuntimeError("original Tela diagnostic")
        with (tempfile.TemporaryDirectory() as folder, identity("0.5.26"),
              patch.object(media, "find_executable", return_value=Path(__file__)),
              patch.object(media, "tela_subprocess_env", return_value={}),
              patch.object(media, "prepare_vram_for_subprocess"),
              patch.object(media, "run_output_process", side_effect=error) as run):
            with self.assertRaises(RuntimeError) as caught:
                media.run_cli(Path(folder), ["--spectral", "on:0.5"], "out.mp4")
            self.assertIs(caught.exception, error)
            run.assert_called_once()
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--spectral") + 1], "on:0.5")

    def test_refvsr_video_keeps_the_default_preset_of_tela_out(self):
        # Tela applies it by itself when the checkpoint has its name and nothing resets the LoRA list.
        options = ref.TelaRefVSRSettings.execute("up.safetensors").args[0]
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(media.folder_paths, "get_full_path_or_raise", side_effect=lambda kind, name: f"{kind}/{name}"), \
                patch.object(ref, "allocate_comfy_task_directory", return_value=Path(folder)), \
                patch.object(ref, "upright_video_source", return_value=Path(folder) / "source.mp4"), \
                patch.object(ref, "video_output"), patch.object(ref, "run_cli") as run:
            for stack, expected in ((None, ["none"]), ((backend.LoRA(Path("taomate"), 1.),), ["none", "taomate:1:branch"])):
                model = v2.TelaH3Models.execute("ckpt", "enc", "vae", "avae", lora_stack=stack).args[0]
                ref.TelaRefVSRVideo.execute(model, options, object(), "prompt", 7)
                args = run.call_args.args[1]
                self.assertEqual([b for a, b in zip(args, args[1:]) if a == "--lora"], expected)


class ProgressBandTests(unittest.TestCase):
    def test_banded_units(self):
        self.assertIsNone(latent_worker.banded_units(None, (0, 2, 0., .6)))
        self.assertEqual(latent_worker.banded_units((31, 62), None), (31, 62))
        self.assertEqual(latent_worker.banded_units((31, 62), (0, 1, 0., 1.)), (31, 62))
        self.assertEqual(latent_worker.banded_units((0, 62), (0, 2, 0., .6)), (0, 1000))
        self.assertEqual(latent_worker.banded_units((31, 62), (0, 2, 0., .6)), (300, 1000))
        self.assertEqual(latent_worker.banded_units((62, 62), (0, 2, 0., .6)), (600, 1000))
        self.assertEqual(latent_worker.banded_units((11, 22), (1, 2, .6, 1.)), (800, 1000))
        self.assertEqual(latent_worker.banded_units((99, 22), (1, 2, .6, 1.)), (1000, 1000))

    def test_progress_pass_reader(self):
        class Legacy:
            pass

        self.assertIsNone(latent_worker.progress_pass_reader(Legacy(), object()))

        class Reader:
            def __init__(self):
                self.calls = []

            def __call__(self, engine, index, count, start, end):
                self.calls.append(engine)
                index._obj.value, count._obj.value, start._obj.value, end._obj.value = 1, 2, .6, 1.
                return 0

        class Library:
            tela_get_progress_pass = Reader()

        read = latent_worker.progress_pass_reader(Library(), 1234)
        self.assertEqual(read(), (1, 2, .6, 1.))
        self.assertEqual(Library.tela_get_progress_pass.calls, [1234])
        self.assertEqual(Library.tela_get_progress_pass.restype, c.c_int)
        failing = type("Failing", (), {"tela_get_progress_pass": staticmethod(lambda *_: 1)})()
        self.assertIsNone(latent_worker.progress_pass_reader(failing, 1)())

    def test_progress_pass_reader_matches_the_c_prototype(self):
        prototype = c.CFUNCTYPE(c.c_int, c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_int),
                                c.POINTER(c.c_double), c.POINTER(c.c_double))
        engines = []

        def fill(engine, index, count, start, end):
            engines.append(engine)
            index[0], count[0], start[0], end[0] = 1, 2, .6, 1.
            return 0

        library = types.SimpleNamespace(tela_get_progress_pass=prototype(fill))
        read = latent_worker.progress_pass_reader(library, 1234)
        self.assertEqual(read(), (1, 2, .6, 1.))
        self.assertEqual(engines, [1234])
        self.assertEqual(library.tela_get_progress_pass.argtypes,
                         [c.c_void_p, c.POINTER(c.c_int), c.POINTER(c.c_int), c.POINTER(c.c_double), c.POINTER(c.c_double)])
        self.assertIs(library.tela_get_progress_pass.restype, c.c_int)
        # Unlike a plain Python callable, the prototype rejects a wrong argtypes list.
        library.tela_get_progress_pass.argtypes = [c.c_void_p, c.POINTER(c.c_double), c.POINTER(c.c_double),
                                                   c.POINTER(c.c_int), c.POINTER(c.c_int)]
        with self.assertRaises(c.ArgumentError):
            read()

    def test_refine_pass_tracker_seeded_with_its_own_step_count_keeps_block_progress(self):
        refine = latent_worker.RenderProgress(8, Path("unused.log"), abi=5)
        self.assertEqual(refine.update(2, 0, 8, 0, 0), (1, 82))
        self.assertFalse(refine.windowed)
        self.assertEqual(refine.update(3, 0, 8, 10, 20), (6, 82))
        # Seeded with the first-pass count, a longer refine pass reads as windowing and loses every BLOCK update.
        stale = latent_worker.RenderProgress(6, Path("unused.log"), abi=5)
        stale.update(2, 0, 8, 0, 0)
        self.assertTrue(stale.windowed)
        self.assertIsNone(stale.update(3, 0, 8, 10, 20))

    def test_events_outside_the_passes_stay_in_the_last_band(self):
        bands = latent_worker.ProgressBands()
        first, second, single = (0, 2, 0., .667), (1, 2, .667, 1.), (0, 1, 0., 1.)
        self.assertIsNone(bands.follow(None))
        self.assertIsNone(bands.follow(single))  # single-pass renders keep the raw pair
        self.assertEqual(bands.follow(first), first)
        self.assertFalse(bands.take_restart(2))
        self.assertEqual(bands.follow(single), first)  # the latent upscale handoff between the passes
        self.assertEqual(bands.follow(second), second)
        # Tela never emits ENCODE events inside a pass band (it encodes once, before the first band); the
        # stage >= 2 gate is only a guard that would hold the restart for SAMPLE_START if one ever arrived.
        self.assertFalse(bands.take_restart(1))
        self.assertTrue(bands.take_restart(2))
        self.assertFalse(bands.take_restart(3))
        decode = bands.follow(single)
        self.assertEqual(decode, second)
        last_sampling = latent_worker.banded_units((81, 82), second)
        self.assertEqual(latent_worker.banded_units((81, 82), decode), last_sampling)
        self.assertGreater(last_sampling[0], 990)
        self.assertEqual(latent_worker.banded_units((82, 82), decode), (1000, 1000))


class CfgForwardingTests(unittest.TestCase):
    def test_native_generation_forwards_cfg_and_spectral_without_retry(self):
        args = ("base", "prompt", (320, 192, 22), 1, "auto", "euler", "1,.5,0", [], [], None, None)
        error = RuntimeError("original Tela diagnostic")

        def render(executable, library, config, *args, **kwargs):
            job = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(job["cfg"], 3.0)
            self.assertEqual(job.get("negative_prompt", ""), "")
            self.assertEqual(job["host_options"]["spectral"], "on:0.3")
            raise error

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / "bin" / "tela"
            tokenizer = root / "assets" / "qwen2-tokenizer"
            tokenizer.mkdir(parents=True)
            (tokenizer / "vocab.json").write_text("{}", encoding="utf-8")
            with (identity("0.5.26"), patch.object(latent_node, "find_executable", return_value=exe),
                  patch.object(latent_node, "find_h3_library", return_value=exe),
                  patch.object(latent_node.folder_paths, "get_temp_directory", return_value=temp),
                  patch.object(latent_node.folder_paths, "get_full_path_or_raise", return_value=str(exe)),
                  patch.object(latent_node, "resolve_weight", return_value=exe),
                  patch.object(latent_node, "try_resident_task", side_effect=render) as resident,
                  patch.object(latent_node, "run_output_process") as retry):
                with self.assertRaises(RuntimeError) as caught:
                    latent_node.generate_latent(*args, cfg=3.0, negative_prompt="", host_options={"spectral": "on:0.3"})
                self.assertIs(caught.exception, error)
                resident.assert_called_once()
                retry.assert_not_called()

    def test_cli_and_resident_image_pass_cfg_and_prompt_unchanged(self):
        model = dict(checkpoint="h3", text_encoder="text", image_vae="2d", steps=0, sampler="lcm", vram_budget="8gb")
        for negative in ("", " ", "blur"):
            settings = {"cfg": 2.0, "negative_prompt": negative}
            with self.subTest(negative=negative), identity("0.5.26"):
                opts = media.runtime_values(settings, h3=True)
                self.assertEqual((opts["cfg"], opts.get("prompt-neg", "")), ("2.0", negative))
                job = image_node.still_job(Path("tela.dll"), Path("tokenizer"), settings, [], "a cat", 64, 32, 1,
                                           model, progress_file=Path("progress.json"))
                self.assertEqual((job["cfg"], job["negative_prompt"]), (2.0, negative))


if __name__ == "__main__":
    unittest.main()
