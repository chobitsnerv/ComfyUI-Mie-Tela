"""H3 Image V2 on the resident Tela worker: CLI parity, engine reuse, progress and fallbacks."""

from contextlib import ExitStack, contextmanager, nullcontext
import ctypes as c
from io import BytesIO, StringIO
import json
import pathlib
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
import torch

from _comfy_stubs import load_plugin_module

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import latent_worker


backend = load_plugin_module("backend")
cli_media = load_plugin_module("cli_media")
image_node = load_plugin_module("image_node")
residency = load_plugin_module("residency")

STILL_OPTIONS = ["checkpoint=h3-image.safetensors", "text-encoder=qwen3vl.safetensors", "image-vae=image-vae.safetensors",
                 "sampler=lcm", "audio=none", "vram-budget=8gb", "lora=none"]
TRANSPORT_FLAGS = {"--prompt", "--width", "--height", "--seed", "--cfg", "--prompt-neg", "--preview", "-o", "--ref"}


def copy_to(pointer, structure):
    c.memmove(pointer, c.byref(structure), c.sizeof(structure))
    return 0


def fake_library(rgb, fps=0):
    """A Tela library that opens one engine and returns `rgb` as the rendered still."""
    library = Mock()
    library.h3_open.return_value = 4242
    library.h3_set.return_value = 0
    library.h3_free_vram.return_value = 0
    library.h3_progress_event_bytes.return_value = c.sizeof(latent_worker.ProgressEvent)
    spec = latent_worker.OutputSpec(fps=fps, family=b"h3", latent_c=24)
    result = latent_worker.Outputs(frames=rgb.ctypes.data_as(latent_worker.RGB), frame_count=1,
                                   width=rgb.shape[1], height=rgb.shape[0])
    library.h3_get_output_spec.side_effect = lambda engine, pointer: copy_to(pointer, spec)
    library.h3_render.side_effect = lambda engine, inputs, pointer: copy_to(pointer, result)
    library._keep = (spec, result)
    return library


def still_job(index, directory, **overrides):
    job = dict(library="tela.dll", prompt=f"portrait {index}", seed=index, references=[], width=64, height=32,
               frames=1, image_options=list(STILL_OPTIONS), vram_budget="8gb", device=0,
               progress_file=str(directory / f"progress-{index}.json"))
    job.update(overrides)
    return job


def cli_pairs(command):
    """key=value options of a `tela render` command, without the transport flags."""
    pairs = []
    tokens = command[2:]
    for index in range(0, len(tokens), 2):
        flag, value = tokens[index], tokens[index + 1]
        if flag not in TRANSPORT_FLAGS:
            pairs.append(f"{flag[2:]}={value}")
    return pairs


class StillWorkerTest(unittest.TestCase):
    @contextmanager
    def fake_session_loader(self, library):
        with ExitStack() as stack:
            stack.enter_context(patch.object(latent_worker, "dll_search_path", return_value=nullcontext()))
            stack.enter_context(patch.object(latent_worker, "load_engine_library", return_value=library))
            stack.enter_context(patch.object(latent_worker, "bind", return_value=(5, latent_worker.InputsV5)))
            yield

    def test_still_options_follow_the_node_and_need_abi4(self):
        job = still_job(0, pathlib.Path("."))
        self.assertTrue(latent_worker.is_still(job))
        self.assertFalse(latent_worker.is_still({"sampler": "euler", "knots": "1,0"}))
        self.assertEqual(latent_worker.still_options(job, 5), [*STILL_OPTIONS, "preview=off"])
        native = dict(job, live_preview={"frames": 1, "native_path": "taeh3.safetensors"})
        self.assertEqual(latent_worker.still_options(native, 4)[-1], "preview=taeh3.safetensors:fps=24")
        with self.assertRaisesRegex(ValueError, "ABI 4.*Tela Check Runtime.*Update Tela"):
            latent_worker.still_options(job, 2)

    def test_consecutive_stills_reuse_the_engine_until_the_model_changes(self):
        rgb = np.full((32, 64, 3), (200, 100, 50), dtype=np.uint8)
        library = fake_library(rgb)
        with (tempfile.TemporaryDirectory() as tmp, self.fake_session_loader(library),
              patch("sys.stderr", new_callable=StringIO) as stderr):
            root = pathlib.Path(tmp)
            with latent_worker.EngineSession() as session:
                for index in range(2):
                    output = root / f"still-{index}.png"
                    latent_worker.render(still_job(index, root), str(output), session)
                    with Image.open(output) as image:
                        np.testing.assert_array_equal(np.asarray(image), rgb)
                log = stderr.getvalue()
                self.assertEqual(log.count("tela_worker engine=open"), 1)
                self.assertEqual(log.count("tela_worker engine=reused"), 1)
                self.assertNotIn("engine=updated", log)
                library.h3_open.assert_called_once()
                library.h3_set.assert_not_called()
                self.assertEqual(session.options, [*STILL_OPTIONS, "preview=off", "device=0"])
                # A different model configuration updates the same engine instead of opening another one.
                changed = still_job(2, root, image_options=[*STILL_OPTIONS[1:], "checkpoint=other.safetensors"])
                latent_worker.render(changed, str(root / "still-2.png"), session)
            self.assertEqual(stderr.getvalue().count("tela_worker engine=updated"), 1)
            library.h3_open.assert_called_once()
            self.assertEqual(list(library.h3_set.call_args.args[1])[:2], [b"reset", STILL_OPTIONS[1].encode()])
            library.h3_close.assert_called_once_with(4242)

    def test_plain_still_renders_with_preview_off_and_reports_progress(self):
        rgb = np.full((32, 64, 3), (16, 32, 64), dtype=np.uint8)
        library = fake_library(rgb)
        session = Mock()
        session.load.return_value = library, 5, latent_worker.InputsV5
        callbacks = []
        wrap = latent_worker.PROGRESS_FN
        with (tempfile.TemporaryDirectory() as tmp, patch("sys.stderr", new_callable=StringIO),
              patch.object(latent_worker, "PROGRESS_FN", side_effect=lambda fn: callbacks.append(fn) or wrap(fn))):
            root = pathlib.Path(tmp)
            output = root / "still.png"
            job = still_job(0, root)
            del job["device"]
            latent_worker.render(job, str(output), session)
            session.configure.assert_called_once_with([*STILL_OPTIONS, "preview=off"])
            self.assertEqual(library.h3_set_progress.call_count, 2)
            with Image.open(output) as image:
                np.testing.assert_array_equal(np.asarray(image), rgb)
            on_progress, = callbacks
            on_progress(None, c.pointer(latent_worker.ProgressPrefix(stage=2, step=0, steps=4, block=0, blocks=1)))
            on_progress(None, c.pointer(latent_worker.ProgressPrefix(stage=4, step=1, steps=4, block=0, blocks=1)))
            self.assertEqual(json.loads(pathlib.Path(job["progress_file"]).read_text()),
                             {"value": 21, "max": 42, "stage": "sample"})

    def test_still_accepts_the_output_spec_of_image_and_video_checkpoints(self):
        rgb = np.full((32, 64, 3), (1, 2, 3), dtype=np.uint8)
        with tempfile.TemporaryDirectory() as tmp, patch("sys.stderr", new_callable=StringIO):
            root = pathlib.Path(tmp)
            job = still_job(0, root)
            del job["device"]
            # An image-only checkpoint reports no frame rate; a video checkpoint reports 24 fps and still
            # renders one frame through the image VAE. Anything else is not an H3 still engine.
            for fps, accepted in ((0, True), (24, True), (30, False)):
                with self.subTest(fps=fps):
                    library = fake_library(rgb, fps=fps)
                    session = Mock()
                    session.load.return_value = library, 5, latent_worker.InputsV5
                    output = root / f"still-{fps}.png"
                    if accepted:
                        latent_worker.render(job, str(output), session)
                        with Image.open(output) as image:
                            np.testing.assert_array_equal(np.asarray(image), rgb)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "did not report the expected MiniMax H3 output spec"):
                            latent_worker.render(job, str(output), session)
                        library.h3_render.assert_not_called()

    def render_message(self, root, index):
        config = root / f"image-{index}.json"
        job = still_job(index, root)
        del job["device"]
        config.write_text(json.dumps(job), encoding="utf-8")
        return dict(operation="render", response=str(root / f"response-{index}.json"), config=str(config),
                    output=str(root / f"still-{index}.png"), device=0)

    @contextmanager
    def worker_loop(self, library, messages):
        # Windows reads stdin directly. Linux adds a reader thread that, at EOF, kills its own process group
        # when the worker leads it (a dead ComfyUI parent); a foreign group id keeps the test process alive.
        with (self.fake_session_loader(library), patch("sys.stderr", new_callable=StringIO) as stderr,
              patch.object(latent_worker.os, "getpgrp", create=True, return_value=-1),
              patch.object(latent_worker.os, "killpg", create=True) as killpg):
            stdin = SimpleNamespace(buffer=BytesIO("".join(json.dumps(m) + "\n" for m in messages).encode("utf-8")))
            with patch.object(sys, "stdin", stdin):
                latent_worker.serve_worker()
            killpg.assert_not_called()
            yield stderr.getvalue()

    def test_worker_loop_renders_two_stills_on_one_engine(self):
        rgb = np.full((32, 64, 3), (90, 60, 30), dtype=np.uint8)
        library = fake_library(rgb)
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            messages = [self.render_message(root, 0), self.render_message(root, 1),
                        dict(operation="stop", response=str(root / "stop.json"))]
            with self.worker_loop(library, messages) as log:
                for index in range(2):
                    self.assertEqual(json.loads((root / f"response-{index}.json").read_text("utf-8")), {"ok": True})
                    with Image.open(root / f"still-{index}.png") as image:
                        np.testing.assert_array_equal(np.asarray(image), rgb)
                self.assertEqual((log.count("engine=open"), log.count("engine=reused")), (1, 1))
                library.h3_open.assert_called_once()
                library.h3_set.assert_not_called()

    def test_worker_loop_parks_and_reuses_the_engine(self):
        rgb = np.full((32, 64, 3), (7, 8, 9), dtype=np.uint8)
        library = fake_library(rgb)
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            messages = [self.render_message(root, 0), dict(operation="park", response=str(root / "park.json")),
                        self.render_message(root, 1), dict(operation="stop", response=str(root / "stop.json"))]
            with self.worker_loop(library, messages) as log:
                self.assertEqual(json.loads((root / "park.json").read_text("utf-8")), {"ok": True})
                # Parking is Tela's tela_free_vram on the open engine: the engine object and the process stay,
                # so the next still of the same configuration reuses it instead of opening another engine.
                library.h3_free_vram.assert_called_once_with(4242)
                library.h3_open.assert_called_once()
                library.h3_set.assert_not_called()
                self.assertEqual((log.count("engine=open"), log.count("engine=reused")), (1, 1))
                for index in range(2):
                    self.assertEqual(json.loads((root / f"response-{index}.json").read_text("utf-8")), {"ok": True})
                    with Image.open(root / f"still-{index}.png") as image:
                        np.testing.assert_array_equal(np.asarray(image), rgb)
                library.h3_close.assert_called_once_with(4242)
                self.assertFalse((root / "stop.json").exists())

    def test_worker_loop_reports_a_failed_park_and_stops(self):
        rgb = np.full((32, 64, 3), (7, 8, 9), dtype=np.uint8)
        library = fake_library(rgb)
        library.h3_free_vram.return_value = 1
        library.h3_error.return_value = b"eviction failed"
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            messages = [self.render_message(root, 0), dict(operation="park", response=str(root / "park.json")),
                        self.render_message(root, 1), dict(operation="stop", response=str(root / "stop.json"))]
            with self.worker_loop(library, messages) as log:
                self.assertEqual(json.loads((root / "park.json").read_text("utf-8")),
                                 {"ok": False, "message": "eviction failed"})
                self.assertIn("eviction failed", log)
                # The worker closes its engine and leaves; the parent closes the process and reloads next time.
                library.h3_close.assert_called_once_with(4242)
                self.assertTrue((root / "still-0.png").exists())
                self.assertFalse((root / "still-1.png").exists())
                self.assertFalse((root / "response-1.json").exists())
                library.h3_render.assert_called_once()


class StillNodeTest(unittest.TestCase):
    ARGS = ("image model", "encoder", "image vae", "a cat", 512, 512, 0, 1, "euler", "8gb")

    @contextmanager
    def node_environment(self):
        """A runtime folder with the bundled tokenizer, a task folder and a stubbed executable."""
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = pathlib.Path(tmp)
            (root / "task").mkdir()
            tokenizer = root / "assets/qwen2-tokenizer"
            tokenizer.mkdir(parents=True)
            (tokenizer / "vocab.json").touch()
            for target, value in (("find_executable", root / "tela"), ("find_h3_library", root / "tela.dll"),
                                  ("runtime_root", root), ("allocate_comfy_task_directory", root / "task"),
                                  ("tela_subprocess_env", {}), ("load_still", torch.zeros((1, 8, 8, 3)))):
                stack.enter_context(patch.object(image_node, target, return_value=value))
            stack.enter_context(patch.object(image_node.folder_paths, "get_full_path_or_raise", side_effect=lambda _, f: f))
            yield root

    def test_still_job_sends_the_same_options_as_the_cli_command(self):
        loras = (backend.LoRA(pathlib.Path("style.safetensors"), 0.6, "fold"),
                 backend.LoRA(pathlib.Path("face.safetensors"), 1.0, "branch"))
        model = dict(checkpoint=pathlib.Path("h3-image.safetensors"), text_encoder=pathlib.Path("qwen3vl.safetensors"),
                     image_vae=pathlib.Path("image-vae.safetensors"), video_vae=pathlib.Path("video-vae.safetensors"),
                     steps=0, sampler="lcm", vram_budget="8gb", extra_loras=loras, plato_key=pathlib.Path("key-8b.safetensors"))
        settings = dict(cfg=2.5, negative_prompt="blur", spectral="on", gpu_limit="75%", residency_policy="Automatic",
                        preview_size=512, attention_mode="spark", refiner_residency="host")
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp) / "inputs-1"
            work.mkdir()
            references = [work / "ref-1.png", work / "ref-2.png"]
            for steps in (0, 6):
                with self.subTest(steps=steps):
                    current = dict(model, steps=steps)
                    command = image_node.image_command(
                        executable=pathlib.Path("tela"), prompt_file=work / "prompt.txt", output=pathlib.Path("tela.png"),
                        width=1024, height=768, seed=7, reference_images=references,
                        runtime_args=cli_media.runtime_args(settings, h3=True, work=work), **current)
                    job = image_node.still_job(pathlib.Path("tela.dll"), pathlib.Path("assets/qwen2-tokenizer"), settings,
                                               references, "a cat", 1024, 768, 7, current, progress_file=work / "progress.json")
                    native = [option for option in job["image_options"] if not option.startswith("tokenizer=")]
                    self.assertEqual(cli_pairs(command), native)
                    self.assertEqual(any(option.startswith("steps=") for option in native), steps == 6)
                    self.assertIn("plato-key=key-8b.safetensors", native)
                    self.assertIn("video-vae=video-vae.safetensors", native)
                    self.assertEqual([option for option in native if option.startswith("lora=")],
                                     ["lora=none", "lora=style.safetensors:0.6:fold", "lora=face.safetensors:1:branch"])
                    self.assertEqual(native[-4:], ["spectral=on", "gpu-limit=75", "spark=on", "refiner-residency=host"])
                    # The remaining CLI flags become fields of the native inputs.
                    self.assertEqual(command[command.index("--cfg") + 1], "2.5")
                    self.assertEqual(job["cfg"], 2.5)
                    self.assertEqual((work / "negative.txt").read_text("utf-8"), job["negative_prompt"])
                    self.assertEqual(job["negative_prompt"], "blur")
                    self.assertEqual((job["width"], job["height"], job["seed"], job["frames"]), (1024, 768, 7, 1))
                    self.assertEqual(job["references"], [str(path) for path in references])
                    self.assertEqual(command[command.index("--preview") + 1], "off")
                    self.assertEqual(latent_worker.still_options(job, 5)[-1], "preview=off")
                    self.assertNotIn("live_preview", job)
                    self.assertNotIn("residency-policy=Automatic", native)

    def test_still_job_drops_the_cli_only_video_encoding_options(self):
        model = dict(checkpoint=pathlib.Path("h3-image.safetensors"), text_encoder=pathlib.Path("qwen3vl.safetensors"),
                     image_vae=pathlib.Path("image-vae.safetensors"), video_vae=None, steps=0, sampler="lcm",
                     vram_budget="8gb", extra_loras=(), plato_key=None)
        settings = dict(video_codec="h264_nvenc", video_preset="p4", gpu_limit="60", refiner_residency="host")
        with tempfile.TemporaryDirectory() as tmp:
            work = pathlib.Path(tmp)
            # Tela Video Encoding Options stay on the CLI command, which writes MP4 files...
            flags = cli_media.runtime_args(settings, h3=True, work=work)
            self.assertEqual(flags[flags.index("--video-codec") + 1], "h264_nvenc")
            self.assertEqual(flags[flags.index("--video-preset") + 1], "p4")
            # ...but never reach the worker, whose engine parser rejects unknown keys and whose still is a PNG.
            job = image_node.still_job(pathlib.Path("tela.dll"), pathlib.Path("tok"), settings, [], "a cat", 64, 32, 1, model,
                                       progress_file=work / "progress.json")
            self.assertFalse(any(option.startswith(("video-codec=", "video-preset=")) for option in job["image_options"]))
            for option in ("gpu-limit=60", "refiner-residency=host", "vram-budget=8gb", "tokenizer=tok"):
                self.assertIn(option, job["image_options"])

    def test_h3_image_v2_renders_on_the_resident_worker_with_the_chained_handoff(self):
        media_v2 = load_plugin_module("media_v2")
        sampler_v2 = load_plugin_module("sampler_v2")
        options = media_v2.TelaH3ImageOptions.execute(checkpoint="image model", text_encoder="encoder",
                                                      image_vae="image vae").args[0]
        inputs = dict(prompt="a cat", width=512, height=512, steps=0, seed=1, sampler="euler")
        jobs = []

        def resident(executable, library, config, output, manager, description, **kwargs):
            jobs.append(json.loads(pathlib.Path(config).read_text("utf-8")))
            return True

        with (self.node_environment() as root,
              patch.object(residency, "try_resident_task", side_effect=resident) as attempt,
              patch.object(image_node, "run_output_process") as run,
              patch.object(image_node, "prepare_vram_for_subprocess") as prepare):
            # Without Tela Runtime Settings the V2 wrapper still passes (empty) runtime options: the resident
            # worker is tried with the Automatic policy and the node's default 8gb budget.
            media_v2.TelaH3ImageV2.execute(options, **inputs)
            attempt.assert_called_once()
            self.assertEqual(attempt.call_args.args[3], root / "task" / "tela.png")
            self.assertEqual(attempt.call_args.args[4], image_node.model_management)
            kwargs = attempt.call_args.kwargs
            self.assertEqual((kwargs["residency_policy"], kwargs["vram_budget"], kwargs["keep_comfy_models"]),
                             ("Automatic", "8gb", False))
            self.assertIn("vram-budget=8gb", jobs[-1]["image_options"])
            self.assertEqual(jobs[-1]["prompt"], "a cat")
            run.assert_not_called()
            prepare.assert_not_called()
            # A chained Tela Runtime Settings forwards its budget, switch and policy to the worker.
            chained = sampler_v2.TelaRuntimeSettingsV2.execute(
                options=options, vram_budget={"vram_budget": "Custom", "amount": 7230, "unit": "MB"},
                keep_comfy_models=True, residency_policy="Release After Run").args[0]
            media_v2.TelaH3ImageV2.execute(chained, **inputs)
            self.assertEqual(attempt.call_count, 2)
            kwargs = attempt.call_args.kwargs
            self.assertEqual((kwargs["residency_policy"], kwargs["vram_budget"], kwargs["keep_comfy_models"]),
                             ("Release After Run", "7230mb", True))
            self.assertIn("vram-budget=7230mb", jobs[-1]["image_options"])
            run.assert_not_called()
            prepare.assert_not_called()

    def test_v2_still_tries_the_resident_worker_before_the_cli(self):
        captured = {}

        def resident(executable, library, config, output, manager, description, **kwargs):
            captured.update(job=json.loads(pathlib.Path(config).read_text("utf-8")), kwargs=kwargs,
                            args=(executable, library, output, description))
            return captured["result"]

        with (self.node_environment() as root,
              patch.object(image_node, "prepare_vram_for_subprocess") as prepare,
              patch.object(image_node, "run_output_process") as run,
              patch.object(residency, "try_resident_task", side_effect=resident) as attempt):
            captured["result"] = True
            image_node.TelaImage.execute(*self.ARGS, runtime_options={"residency_policy": "Release After Run", "gpu_limit": "60"})
            attempt.assert_called_once()
            self.assertEqual(captured["args"], (root / "tela", root / "tela.dll", root / "task" / "tela.png", "a rendered still"))
            self.assertEqual(captured["kwargs"]["residency_policy"], "Release After Run")
            # The worker frees VRAM for this job's own budget; the switch is off for chains without it.
            self.assertEqual(captured["kwargs"]["vram_budget"], "8gb")
            self.assertIs(captured["kwargs"]["keep_comfy_models"], False)
            self.assertIsNone(captured["kwargs"]["preview_file"])
            self.assertIsNone(captured["kwargs"]["on_media"])
            self.assertEqual(captured["kwargs"]["progress_file"].name, "progress.json")
            job = captured["job"]
            self.assertNotIn("live_preview", job)
            self.assertEqual((job["frames"], job["prompt"], job["cfg"], job["negative_prompt"]), (1, "a cat", 1.0, ""))
            self.assertEqual(job["library"], str(root / "tela.dll"))
            for option in ("gpu-limit=60", "audio=none", "sampler=euler", "vram-budget=8gb", "lora=none",
                           f"tokenizer={root / 'assets' / 'qwen2-tokenizer'}"):
                self.assertIn(option, job["image_options"])
            self.assertFalse(any(option.startswith(("steps=", "video-vae=")) for option in job["image_options"]))
            # The worker frees VRAM under its own claim; the node must not evict it first.
            run.assert_not_called()
            prepare.assert_not_called()

            captured["result"] = False
            image_node.TelaImage.execute(*self.ARGS, runtime_options={"gpu_limit": "60", "keep_comfy_models": True})
            self.assertEqual(captured["kwargs"]["residency_policy"], "Automatic")
            self.assertIs(captured["kwargs"]["keep_comfy_models"], True)
            run.assert_called_once()
            # The CLI fallback honours Keep ComfyUI Models like the other CLI render nodes.
            prepare.assert_called_once_with(image_node.model_management, vram_budget="8gb", keep_comfy_models=True)
            command = run.call_args.args[0]
            self.assertEqual(command[:2], [str(root / "tela"), "render"])
            self.assertEqual(command[command.index("--gpu-limit") + 1], "60")
            self.assertEqual(run.call_args.kwargs["cwd"], root / "task")
            self.assertEqual(run.call_args.args[1], root / "task" / "tela.png")

            # The original Tela Image node has no Runtime Settings and keeps the CLI.
            attempt.reset_mock()
            run.reset_mock()
            prepare.reset_mock()
            image_node.TelaImage.execute(*self.ARGS)
            attempt.assert_not_called()
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][:2], [str(root / "tela"), "render"])
            prepare.assert_called_once_with(image_node.model_management, vram_budget="8gb", keep_comfy_models=False)

    def test_missing_library_or_tokenizer_keeps_the_cli_unless_a_preview_is_requested(self):
        with (self.node_environment() as root,
              patch.object(image_node, "prepare_vram_for_subprocess"),
              patch.object(image_node, "run_output_process") as run,
              patch.object(residency, "try_resident_task") as attempt):
            with patch.object(image_node, "find_h3_library", side_effect=FileNotFoundError("no tela.dll")):
                image_node.TelaImage.execute(*self.ARGS, runtime_options={})
                self.assertEqual(run.call_args.args[0][:2], [str(root / "tela"), "render"])
                with self.assertRaisesRegex(FileNotFoundError, "no tela.dll"):
                    image_node.TelaImage.execute(*self.ARGS, runtime_options={"live_preview": True})
            (root / "assets/qwen2-tokenizer/vocab.json").unlink()
            run.reset_mock()
            image_node.TelaImage.execute(*self.ARGS, runtime_options={})
            self.assertEqual(run.call_args.args[0][:2], [str(root / "tela"), "render"])
            with self.assertRaisesRegex(FileNotFoundError, "tokenizer"):
                image_node.TelaImage.execute(*self.ARGS, runtime_options={"live_preview": True})
            attempt.assert_not_called()
            self.assertFalse((root / "task" / "tela.png").exists())


if __name__ == "__main__":
    unittest.main()
