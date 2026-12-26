# ComfyUI-Mie-Tela

<img align="right" src="assets/icon.png" alt="ComfyUI-Mie-Tela icon" width="96">

[Tela upstream project](https://github.com/sfumato-ai/tela) · [Tela v0.6.1 release](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1)

**Plugin version 0.28.0** · 2026-12-26

[English](README.md) | [简体中文](README_CN.md)

**Quick links**　[Video tutorials](#video-tutorials) · [Features](#key-features) · [Generated examples](#generated-examples) · [Model configurations](#h3-video-model-configurations) · [Starter workflows](#which-workflow-should-i-start-with) · [Release history](#release-history) · [FAQ](#faq)

**Setup**　[Windows](#install-on-windows) · [Linux](#install-on-linux) · [FFmpeg](#check-and-install-ffmpeg) · [Update Tela](#update-tela) · [Model folders](#model-files)

**Guides**　[Sampling](#sampling-settings) · [Spectral results](#spectral-performance-and-visual-comparison) · [RefMod](#create-and-reuse-a-refmod) · [Continuation](#continue-from-a-sampled-video-latent) · [Two-stage wiring](#two-stage-wiring) · [More models and standalone upscaling](#more-models-and-standalone-upscaling)

## What this plugin implements

Use the official Tela runtime in ComfyUI to generate videos with audio, edit images, replace a subject in a clip, or upscale existing images and videos.

**Recommended runtime for Windows and Linux: [Tela v0.6.1](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1)** (cu128 by default, cu134 optional). Fresh installs and **Update Tela** use this recommendation. Updating the plugin keeps your installed runtime.

**Existing users** can upgrade through **Tela Check Runtime → Update Tela**. Manual selection of v0.5.26 is still available. Some 32 GB systems hit a [host memory check after sampling](https://github.com/sfumato-ai/tela/issues/497) on that version. We completed a 498-frame native upscale on v0.6.1 with One Shot at its default on Windows and in WSL2 (45.84 GiB guest RAM). A physical 32 GB machine remains untested. Keep your previous runtime if you need to reproduce an earlier result. [Runtime catalog](runtime_release.json)

## Video tutorials

| Part | Topic | YouTube | Bilibili |
|:---:|---|---|---|
| 1 | Install the plugin and run MiniMax H3 with limited VRAM | [English](https://www.youtube.com/watch?v=NV93OD3LEsg) · [Chinese](https://www.youtube.com/watch?v=C1kYB9bPqlE) | [Chinese](https://www.bilibili.com/video/BV1CDCgzcEHv/) |
| 2 | Multiple audio references, live preview and VRAM budgets | [English](https://www.youtube.com/watch?v=CyyQUMOqUro) · [Chinese](https://www.youtube.com/watch?v=8KVbnMqsgRg) | [Chinese](https://www.bilibili.com/video/BV1tJCFzrEoU/) |
| 3 | Native upscaling, video continuation, model residency and H3 Image | [English](https://www.youtube.com/watch?v=pDAgbCgXZ3w) · [Chinese](https://www.youtube.com/watch?v=EVbWjGI65pE) | [Chinese](https://www.bilibili.com/video/BV16wUAzEEkV/) |
| 4 | RefMod, saving and loading latents, Plato Key, Viggle character swaps, Ideogram 4.6 and video upscaling | [Chinese](https://www.youtube.com/watch?v=IkqoDBMAZIE) | [Chinese](https://www.bilibili.com/video/BV1VJUUzeEUK/) |

## Release history

### Changes in 0.28.0 · Tela v0.6.1, Spark warmup and Prefix Noise

Update the plugin and restart ComfyUI. Existing installations keep their current runtime. To use Stage 2 Spark Warmup and Prefix Noise, upgrade to v0.6.1 through **Tela Check Runtime → Update Tela**.

- **Tela v0.6.1** adds [Stage 2 Spark Warmup](example_workflows/Tela%20Native%20Upscale%20Stage%202%20Spark%20V2.json) for Native Upscale and RefVSR. Under Advanced, choose Custom to override the global ratio for the second pass only. Zero skips warmup. With neither setting specified, Tela now skips second-pass warmup for M+N, including Pika 4+2. Keep your previous runtime to reproduce earlier settings.
- **[Prefix Noise](example_workflows/Tela%20Prefix%20Noise%20V2.json)** lets H3 perturb video history during continuation, including masked Replay. It leaves overlap length and audio masking unchanged. Try 0.05, or set 0 to turn it off. Both new controls require Tela v0.6.1 in the supported runtime list. Existing workflows send neither option.

- **One Shot** in [Tela Runtime Settings](#host-memory-and-performance-tips) lets Tela release the H3 text encoder after encoding. Try `on` when a long video or native upscale runs low on system RAM. Existing workflows keep the runtime default.

- **Vertical phone videos are no longer scrambled.** Phones often store them sideways with a 90° or 270° rotation tag. **Viggle Remake**, **RefVSR Video**, **Video Upscaler**, **Create RefMod**, **H3 Canvas** and the legacy **Tela Render** now give Tela a temporary upright copy. It is lossless and covers the whole clip, about 1 to 4 GB per minute of 1080p at 30 fps, so trim long clips first. Recreate RefMods that earlier versions made from such clips.
- **H3 Canvas** and **Tela Face Detection** now read a directly connected VIDEO the way a player shows it, including clips tagged with 180°. **Tela Face Blend** uses the same picture. Masks made from the upright frames now fit. Saved workflows open unchanged. If yours rotates the mask or the result, or swaps the latent's width and height, to work around this, undo that.

<details>
<summary>Earlier releases · 0.27.0 through 0.18.0</summary>

### Changes in 0.27.0 · Multiple reference videos, voices and model residency

Update the plugin and restart ComfyUI. Existing workflows keep their connections. If you already use Tela v0.5.25, keep that runtime.

| Goal | Start here |
|---|---|
| Take a person and motion from one video and the setting from another | [Two reference videos V2](example_workflows/Tela%20Ref2VA%20Two%20Reference%20Videos%20V2.json). Describe what each clip contributes. The example sets **Video Megapixels** to 0.23 MP per clip. All clips share this setting. The node default remains 0. |
| Supply voice samples for several characters | [Four voices V2](example_workflows/Tela%20Ref2VA%20Four%20Voices%20V2.json). With **Video Audio** set to Include, video soundtracks take the first audio numbers. The model can still assign a voice to the wrong character. |

- **Ref2VA References V2** accepts up to 16 guide videos and 16 standalone audio clips. Independent refinement and Segment Sampler can also use multiple references. V1 sockets are unchanged. [Reference numbering](#connect-references-and-loras)
- **Lower memory use for video references.** Long files are read up to the requested duration with a short margin when possible. Refinement and continuation replay read frames from multiple file-backed guides on demand. Include reads their soundtracks first. Viggle's new **Guide Megapixels** setting controls input processing size without changing output dimensions.
- **Keep models loaded after cancellation.** With Automatic residency and Tela v0.5.22 or later, the first cancellation tries to retain the worker. A second cancellation or timeout closes it. Changing a model file's size or modification time reloads the weights on the next actual render. On Windows, command-line renders also exit with ComfyUI. [Model residency](#model-residency)
- **Sampling and progress.** V2 and Segment Sampler add seven samplers, including `res_multistep` and `dpmpp_2m`. Refinement and continuation replay show sampling progress. When all blocks fit in VRAM, progress and previews follow completed GPU steps. [Sampling settings](#sampling-settings)
- **Installation and diagnostics.** Tela and FFmpeg downloads support a `GITHUB_ENDPOINT` mirror. Disk space and write permission errors stop the download. Invalid archive imports now report the failure even if a delayed progress update arrives. Check Runtime shows both plugin and runtime versions.
- **Other changes.** Added descriptions for 21 nodes and clearer labels for dynamic controls. With ComfyUI's `--disable-metadata`, supported Tela CLI video outputs omit prompts, settings and model paths.

### Changes in 0.26.1 · FaceFix with automatic masks and portrait guidance

- [Compare the four FaceFix workflows](#facefix). Use YOLO for a single face, add a portrait to guide facial features, track a face with SAM 3 or supply your own mask.
- **Tela Face Detection** previews the edit area. The YOLO workflows skip H3 if no face needs editing. **Tela Face Blend** applies optional protection and fades the repair near tracking gaps.
- **FaceFix Megapixels** in Tela H3 Canvas sets the crop’s processing area. Existing workflows keep Auto (0). The new examples use 1.25 MP.

Update the plugin and restart ComfyUI. Tela v0.5.25 remains recommended. Only the new detection and tracking examples need extra models. Tested on Windows V9 with an RTX 5080 and Tela v0.5.25 cu128.

### Changes in 0.26.0 · ControlNet, video extension and reference controls

Thanks to [@chobitsnerv](https://github.com/chobitsnerv) for contributing these six features in [PR #46](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/pull/46). Existing workflows keep their wiring and defaults. If you already have the recommended **Tela v0.5.25** runtime, update the plugin and restart ComfyUI to use the examples below.

| Goal | Where to start |
| --- | --- |
| Follow depth, pose or edges | [ControlNet V2](example_workflows/Tela%20ControlNet%20V2.json) · Put the H3 ControlNet weights in `models/model_patches`. Set strength and the active step range in **Tela ControlNet Settings**. Works on the first pass of FL2VA and Ref2VA V2 with Tela v0.5.20+. |
| Continue an existing clip | [Extend V2](example_workflows/Tela%20Extend%20V2.json) · Select the head or tail in **Tela Extend Settings**. Use 39, 90 or 141 frames to lock both picture and sound. Turn on `soft` to guide motion without locking the original frames. Requires Tela v0.5.22+. |
| Adjust each reference picture | [Ref2VA Picture Settings V2](example_workflows/Tela%20Ref2VA%20Picture%20Settings%20V2.json) · Set **Size** per picture. For lighting or mood, enable **Prompt Only** to send that picture only to the text encoder. This option requires Tela v0.5.20+. |
| Keep part of a soundtrack | Select **Audio Mode** under Advanced on the V2 sampler. Connect **Keep Audio** and set **Lock Start / End (s)** under Advanced on the References node. Tela still uses the entire track as a reference. Partial locks require Tela v0.5.19+, or v0.5.26 with native upscaling or RefVSR. |
| Tune windowed Spark sampling | Under Advanced in **Tela Window Settings**, set **Reblock Reuse** to `on` to reuse the previous sparse step’s block order, or `off` to recompute it each step. Leave it at `default` to let Tela decide. Requires Tela v0.5.20+. |
| Adjust memory use and precision | Connect **Tela Tuning Settings** to `options` for [nine controls](#performance-and-precision-tuning), including CUDA Graph, QKV chunks, decoder precision and reference caching. The defaults send no extra parameters. |

**Local verification** · Windows V9, RTX 5080 16 GB, Tela v0.5.25 cu128. We tested depth video control with Union 2.0 INT8 on FL2VA and Ref2VA, a 39-frame `soft` anchor with Pika 4+2 native upscaling, and `int8:bf16` decoding with an INT8 video VAE. All 52 examples retained their API inputs after saving and reopening. Pose, Canny and Reblock Reuse in Viggle were not tested separately.

### Changes in 0.25.1 · H3 Canvas and FaceFix

- **Tela H3 Canvas** edits selected regions in [images](example_workflows/Tela%20H3%20Image%20Canvas%20V2.json) and [videos](example_workflows/Tela%20Ref2VA%20Video%20Canvas%20V2.json). Enable **FaceFix** to render a crop around your mask and blend it back into the source. See the [three-way denoise comparison](#facefix) and [wiring guide](#edit-pixels-with-h3-canvas).
- V2 video samplers now accept width, height and frame count directly in `empty latent` mode. Existing workflows still use the dimensions from a connected `samples` input.

### Changes in 0.25.0 · Tela v0.5.26 compatibility

- **To try v0.5.26**, download the official archive for your OS and CUDA build from [Tela v0.5.26](https://github.com/sfumato-ai/tela/releases/tag/v0.5.26), then use **Tela Check Runtime → Update Tela → Import archive** and confirm. Regular updates will neither install v0.5.26 nor downgrade it if you selected it. Both cu128 archive names are supported, with or without the `-cu128` suffix.
- **Spectral**. Tela v0.5.26 limits automatic `delta` to (0, 0.25]. The plugin passes the value through and surfaces Tela’s own errors. Upstream also [changed the Spectral LCM tail policy](https://github.com/sfumato-ai/tela/pull/477) for automatic (`on`/`speed`) schedules; Spectral + LCM renders such as `pika_6` in those modes may differ from v0.5.25 at the same seed. Fixed schedules keep the previous tail. Not re-verified by the plugin.
- **CFG**. Tela v0.5.26 requires a negative prompt when CFG exceeds 1. The plugin passes the settings to the selected runtime and preserves its diagnostics.
- **Tela Native Upscale Settings** adds the mode `same_size`, which refines the latent at its current size without an upscaler file, plus the optional `refine_steps` (`denoise`, `same_size`) and `refine_sampler` (`denoise`, `same_size`, `M+N`) for the refine pass. **Tela RefVSR Settings** adds `refine_sampler`. These require v0.5.26 and are rejected with an upgrade hint on older runtimes. Saved workflows load unchanged.
- **One progress bar for two-stage renders.** On v0.5.26 the native sampler follows Tela's weighted progress bands, so the upscaled refine pass continues the same bar instead of restarting it.
- **Why v0.5.25 remains recommended.** On some Windows systems with 32 GB of RAM, the v0.5.26 host RAM check can stop decoding after sampling finishes. See [#497](https://github.com/sfumato-ai/tela/issues/497) · [#501](https://github.com/sfumato-ai/tela/issues/501) · [#502](https://github.com/sfumato-ai/tela/issues/502). **RelayVSR** also [streams frames to the video writer](https://github.com/sfumato-ai/tela/pull/489) instead of holding the whole clip. Upscaled videos keep the source audio stream unchanged when its codec fits MP4 (AAC, MP3, ALAC, AC3, E-AC3, Opus) and are trimmed to the shorter of video and audio; other tracks are still encoded as AAC 192k. No node changes.
- **H3 Image V2 shares the resident H3 worker.** With **Model Residency** at Automatic, consecutive stills reuse the loaded model when the model configuration matches and VRAM allows, instead of starting a `tela render` process per image. This also applies to H3 Image V2 graphs without a Tela Runtime Settings node, which now keep the worker and its weights loaded after the still; to get the previous one-process-per-image behaviour, chain Tela Runtime Settings with Model Residency = Release After Run. Without a resident worker (Release After Run with no running worker, unsupported environments) a plain render keeps the `tela render` CLI path and Live Preview keeps its one-shot native worker; the original Tela Image node always uses the CLI. Saved workflows need no changes.
- **Free only the VRAM a Tela job needs (opt-in).** **Tela Runtime Settings → Advanced → Keep ComfyUI Models** asks ComfyUI to free just the explicit **VRAM Budget** plus 2 GiB of headroom before Tela starts, so ComfyUI models that still fit stay loaded for the following steps. It is off by default and ignored with an `auto` budget, so existing workflows behave as before. **Tela Check Runtime** adds a `Resident workers` line with park and close counts and the latest memory event. See [Model residency](#model-residency).

### Changes in 0.24.8 · Cancel a runtime download

Click **Cancel download** in **Update Tela** while the server is connecting or downloading. The server stops the transfer, removes the partial file and keeps the current runtime. You can then retry or use **Import archive**. The button disappears when verification begins. No Tela runtime update is required. [#35](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/35)

### Changes in 0.24.7 · Copy and paste in example workflows

Fixed a paste error in [H3 Two Stage V2](example_workflows/Tela%20H3%20Two%20Stage%20V2.json) and 41 other examples ([#33](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/33)). After updating the plugin, **reopen the example from Templates**. Previously saved copies keep their original JSON. To repair a customized copy, back it up and remove only the `slot_index` fields whose value is `null`. Keep all numbered slots, including `0`. No Tela runtime update is required.

### Changes in 0.24.6 · Resume directly from output

**Tela Load Latent From Output 🐑** reads saved latents directly from ComfyUI’s `output` folder and its subfolders. In the updated [FL2VA](example_workflows/Tela%20Segment%20Save%20and%20Resume.json) and [Ref2VA RefMod](example_workflows/Tela%20Ref2VA%20RefMod%20Save%20and%20Resume.json) examples, click **Refresh Latents** once and choose the video and audio files from the same take. [Save and resume instructions](#save-and-resume)

### Changes in 0.24.5 · Small encoders and model configurations

**Tela H3 Models** and **Tela H3 Image Options** now accept an optional [Plato Key](#using-a-smaller-qwen3-vl-encoder). With Tela v0.5.25, you can use a smaller Qwen3-VL encoder for native generation, independent refinement and Segment continuation. Existing workflows keep projection disabled and need no rewiring.

Try the new [first-pass](example_workflows/Tela%20FL2VA%20Plato%20Key%20V2.json) and [two-stage](example_workflows/Tela%20H3%20Plato%20Key%20Two%20Stage%20V2.json) examples or compare [five model configurations](#h3-video-model-configurations). **Keep H3 32B for scripted dialogue.** In our White Cat tests, all three smaller encoders with Plato Key misread words in both Mandarin and English.

### Changes in 0.24.4 · Choose whether to use guide audio

In [Ref2VA Video Audio V2](example_workflows/Tela%20Ref2VA%20Video%20Audio%20V2.json), **Tela Ref2VA References V2 → Video Audio** defaults to **Ignore**. Your first voice clip stays `<Audio 1>` when you swap videos. Choose **Include** to use the video's audio as a reference. If the video has an audio track, even a silent one, it takes `<Audio 1>` and your first voice moves to `<Audio 2>`. Saved workflows keep their original behavior.

### Changes in 0.24.3 · Ref2VA audio numbering and H3 Image previews

- Fixed [#19](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/19). With a guide soundtrack and two or three standalone clips, supported Ref2VA continuations now use the same audio tags as native generation. The soundtrack is `<Audio 1>` and the clips start at `<Audio 2>`. Keep the original prompt. If you lowered clip numbers specifically for Replay, restore the original numbers.
- [H3 Image V2](example_workflows/Tela%20H3%20Image.json) now shows sampling previews when you enable **Live Preview** in **Tela Preview Settings**.

### Changes in 0.24.2 · Resume with a RefMod and try H3 Image with LCM

- [Ref2VA RefMod Save and Resume](example_workflows/Tela%20Ref2VA%20RefMod%20Save%20and%20Resume.json) uses the same character and voice references in both segments. Save the video and audio latents, restart ComfyUI and continue from the saved pair.
- The four H3 Image examples now use LCM at 2048 × 2048. Try [generating a portrait](example_workflows/Tela%20H3%20Image.json) and [placing the same person in a new scene](example_workflows/Tela%20H3%20Image%20Reference.json). Node defaults and saved workflows are unchanged.

### Changes in 0.24.1 · Create and reuse RefMods

- [Create RefMod](example_workflows/Tela%20Create%20RefMod.json) saves pictures, video frames and audio in a reusable reference file.
- [Tela RefMod Options](#create-and-reuse-a-refmod) shows picture, audio and video counts per file and in total. Existing workflows keep their connections.
- Ref2VA now accepts RefMods for [independent refinement](example_workflows/Tela%20Ref2VA%20RefMod%20Two%20Stage%20V2.json) and segment continuation.

### Changes in 0.24.0 · Tela v0.5.25 compatibility

- Existing workflows keep their settings. [Tela changed how chunked attention is calculated](https://github.com/sfumato-ai/tela/pull/458), including a fix for buzzing with Spark and Spectral. The same seed may produce different results after upgrading.
- **Tela Runtime Settings → Advanced → Strict Fastpath** is for diagnostics. Leave it at `default` to inherit the environment. With v0.5.25+, `on` turns Tela performance warnings into render errors and `off` overrides `TELA_STRICT_FASTPATH`. Leave it at `default` with older runtimes.
- Tela can now [read the Hugging Face Hub cache](https://github.com/sfumato-ai/tela/pull/462) after searching the Tela and ComfyUI model directories. Model selectors still list ComfyUI files and pass explicit paths. Set `HF_HUB_CACHE=off` to disable this fallback in Tela.

**Fixed in 0.23.2** · When Windows blocks a folder move during FFmpeg or Tela installation, the plugin retries, then copies and verifies each file. [Issue #17](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/17) includes manual setup instructions for read-only folders.

**New in 0.23.1** · [Six more examples](#generated-examples) show four H3 videos and two Ideogram edits with their input images. Nodes and workflows are unchanged.

### Changes in 0.23.0 · Five new workflows for Tela v0.5.24

Upgrade via **Tela Check Runtime → Update Tela**. Select your own files in the loader nodes. All five examples ran on Windows cu128. We also verified saved Spectral fixed schedules on Windows and Ubuntu under WSL2 with both cu128 and cu134. Existing workflows need no schedule edits.

**Using Spectral**　Tela v0.5.24 supports Spectral only on H3. Disconnect Spectral or set it to `off` for RefVSR, other native latent upscaling or Ideogram Canvas. With Spectral enabled, you can keep the window and guidance nodes at their defaults.

- [Ref2VA Spectral Speed](example_workflows/Tela%20Ref2VA%20Spectral%20Speed%20Pika%20V2.json) also scales reference images and guide videos during coarse steps when dense reference rows account for at least [10%](https://github.com/sfumato-ai/tela/blob/v0.5.24/native/src/models/h3/dit_spectral.cpp#L230) of all rows. With fewer references, `speed` and `on` may behave identically. Choose `speed fixed` for a manual schedule.
- [LiteCa](example_workflows/Tela%20LiteCa%20V2.json) requires **Tela v0.5.24 or later**. Select `liteca` in **Tela Step Cache Settings**. The example uses a base model with 20 Euler steps. Tela recommends deterministic schedules of at least 10 steps and bypasses LiteCa for stochastic samplers such as LCM.
- [Ideogram Canvas](example_workflows/Tela%20Ideogram%20Canvas%20V2.json) repaints the white mask region. Disconnect the mask to edit the entire image. The canvas determines the size. Additional reference pictures have separate inputs.
- [RefVSR for an existing video](example_workflows/Tela%20RefVSR%20Video%20V2.json) and [Ref2VA generation with RefVSR](example_workflows/Tela%20Ref2VA%20RefVSR%20V2.json) both require the paired [TaoMate-RefVSR weights](https://huggingface.co/TaoLiveAIGC/TaoMate-RefVSR). Put `adapter.safetensors` in `models/loras/TaoMate-RefVSR/` and `upsampler.safetensors` in `models/latent_upscale_models/TaoMate-RefVSR/`. The one or two steps in RefVSR Settings control only refinement after upscaling. Keep Native Upscale Settings for Pika 4+2. Tela runs the RefVSR refinement steps with Euler unless the optional `refine_sampler` in RefVSR Settings (Tela v0.5.26) picks another solver; `same` keeps that default.

**Tela Video Encoding Options** selects `auto`, `h264_nvenc` or `libx264` for video files written directly by Tela. H3 samplers return image frames, so the downstream ComfyUI save node handles encoding.

### Changes in 0.22.1 · RefMod references

[Tela RefMod Options](example_workflows/Tela%20Ref2VA%20RefMod%20V2.json) adds saved references to Ref2VA generation without locking frames. Select multiple files with independent strength and copy counts, connect a MiniMaxH3Mod loader, or combine both.

### Changes in 0.22.0 · Media tools and node controls

- [Tela Check Runtime](#check-and-install-ffmpeg) checks FFmpeg and FFprobe separately. On supported systems, you can install them online or import a verified archive.
- Viggle now offers size presets and individual picture pins. Ideogram keeps reference connections when you switch sizes and reload a workflow.
- New Runtime Settings, Upscaler Options and Ref2VA Frame Pins nodes use numeric controls and menus. Existing workflows retain their original nodes and settings.

If you saved a development build's workflow after a reference link disappeared, reconnect the missing image or open an intact copy. For example, if Viggle reports `Picture 3 has no reference image`, reconnect the third image or reduce **Picture Count** to 2 if you only need two.

### Changes in 0.21.0 · H3 spectral tracing

Added H3 spectral tracing. [Workflows and wiring](#h3-spectral-tracing) · [Test results](#spectral-performance-and-visual-comparison)

### Changes in 0.20.1 · More models and standalone upscaling

This release adds 10 [example workflows](example_workflows). Restart ComfyUI and refresh your browser after updating. Existing H3 workflows keep their wiring.

- **Ideogram 4.6**　Start with a poster, a single-image edit or [three-image composition](example_workflows/Tela%20Ideogram%20Multi-Image%20Composition.json). The composition example takes separate images of a room, sofa and coffee table. The prompt refers to each by number to place the furniture.
- **RelayVSR and SeedVR2**　Each model has separate image and video workflows set to 2×. The image workflows resize to 1 MP first. Bypass Resize Image/Mask to upscale from the original dimensions.
- **FastH3 Omni and Viggle Remake**　Run FastH3 Omni in eight steps with Ref2VA V2. Use Viggle Swap to replace a subject or Viggle Edit to carry a first-frame edit through a clip.
- **V2 wiring**　Chain Tela Runtime Settings and the model options through `options`, then connect the render node. Download the weights separately and replace placeholder media before running.

### Changes in 0.19.5 · Linux runtime recovery

Linux x86_64 now keeps Tela 0.5.20 and 0.5.22 in separate directories for both cu128 and cu134. After updating the plugin, restart ComfyUI. If 0.19.4 placed an official 0.5.22 package in the 0.5.20 directory, the plugin checks both binaries and recovers the installation when the destination is free. Existing copies are preserved. Do not delete the old directory manually.

Open **Tela Check Runtime** to verify the active version. Select **Update Tela** to install the current recommended runtime.

### Changes in 0.19.4 · Tela 0.5.22 support

- **Tela Runtime Settings** lets you choose `default` for GPU Limit or select `Custom` and move the slider between 10% and 100%. Use 100 to request full speed. Text Refiner Residency set to host places the text refiner and conditioning projection in system RAM.
- Connect **Tela Guidance Settings** to Options on a V2 sampler to use CFG, a negative prompt, guidance stages and SLG during generation. On Tela v0.5.26 or later a CFG above 1.0 needs a non-empty negative prompt. Tela validates this combination. Separate refinement and continuation replay do not implement these settings.
- **TAEH3 Native** uses `taeh3.safetensors` or `taeh3_decoder_int8.safetensors` in `models/vae_approx`. Enable Live Preview and select the decoder. Frames sets the preview frame count. Playback FPS controls animation playback. The CPU decoder remains available.
- [Tela 0.5.22](https://github.com/sfumato-ai/tela/releases/tag/v0.5.22) carries the audio sampling state across the M+N upscale boundary. The plugin accepts both GB and GiB in diagnostic reports and forwards Tela warnings and preview messages when a job finishes.

### Changes in 0.19.3

- **Check Runtime** only shows diagnostic results. **Update Tela** explains when to use a regular update, import an official archive or select a local executable. All controls now use English.
- Review the current and target versions before installing, importing, activating a local build or rolling back. Cancelling or letting the three-minute prompt expire keeps the current runtime. Restart ComfyUI and refresh your browser after updating the plugin to load the confirmation panel.

### Changes in 0.19.2

- **Tela Check Runtime 🐑** can [import an official archive or select a trusted local executable](#use-a-local-runtime). The selection stays on the server and survives restarts.
- Windows and Linux users on ARM64 can try a self-built runtime with an approved version and ABI. ARM64 hardware testing is pending. Automatic installation remains x86_64 only.

### Changes in 0.19.1

- **Tela Check Runtime 🐑** now shows whether the environment supports model residency and explains one-shot fallback. The memory hook accepts additional optional ComfyUI parameters.
- Improved temporary file cleanup and progress updates on Windows. Native and CLI replay now share one set of options and preserve LoRA order.

### Changes in 0.19.0

- **Tela Add LoRA 🐑** adds a new row when you select a file. Each adapter has its own application mode and a strength from −10 to 10. Set the strength to `0` to mute a row or select `none` to remove it.
- [Ref2VA multimodal references V2](example_workflows/Tela%20Ref2VA%20Sampler%20V2.json) shows how to combine Pika and a character swap LoRA in one node. Existing workflows that chain nodes through `stack` still work.

### Changes in 0.18.2

- Video examples start at 0.5 MP and 5 seconds per segment. Set the ratio and duration on the left. H3 rounds 5 seconds up to 124 frames. For native upscaling, start with Pika 4+2.
- Audio latents now use the nearest 40 Hz tick, matching Tela and ComfyUI. A 124-frame clip reuses all 207 native audio steps without an extra Audio VAE encode. Continuation replay trims decoded audio that extends past the video.
- Tela still reads AV latents saved with the old rounding rule. External archive tools should accept both lengths, e.g. 206 steps for a legacy 124-frame take and 207 for a new one.

### New in 0.18.0

- **[Automatic LoRA mode](#connect-references-and-loras)** chooses `fold` or `branch` for each stage’s checkpoint. You can override each LoRA individually.
- **[Preload Codecs](#host-memory-and-performance-tips)** lets Tela keep its text encoder and VAEs in system RAM between renders.
- **[RAM Budget](#host-memory-and-performance-tips)** sets a system memory budget independently of **VRAM Budget**.
- **[Performance diagnostics](#host-memory-and-performance-tips)** show file-backed weights, encoder evictions and tuning suggestions in the ComfyUI log.
- **[Example workflows](#example-workflows)** now use `auto` on all LoRA nodes. Your saved workflows keep their selected modes.

[Windows results and recommendations](#windows-results-and-recommendations)

</details>

## Generated examples

### FaceFix

**Start with the default repair to preserve the original expression. Choose Portrait FaceFix if you have a clear photo of the same person and want it to guide facial features.** Both workflows detect the face in the video and keep the source audio.

| Setting | [Default repair · YOLO FaceFix](example_workflows/Tela%20Ref2VA%20FaceFix%20YOLO%20V2.json) | [Photo-guided repair · Portrait FaceFix](example_workflows/Tela%20Ref2VA%20FaceFix%20Portrait%20V2.json) |
|---|---|---|
| Input | Source video | Source video and a clear solo portrait |
| Ref2VA References | Leave pictures disconnected | Resize the portrait to 1 MP, connect it to Picture 1 and refer to `<Picture 1>` in the prompt |
| Canvas → `denoise` | **0.30, 1 active step** | **0.50, 2 active steps** |
| FaceFix / FaceFix Megapixels | On / 1.25 MP | On / 1.25 MP |
| Grow Mask / Feather Mask | 2 px / 4 px | 2 px / 4 px |
| Sampler / LoRA | `pika_6` / Pika Ref2VA at 1.0 | `pika_6` / Pika Ref2VA at 1.0 |

**Adjust repair strength on Tela H3 Canvas only.** Leave the sampler at `denoise=1` and `steps=6`. Canvas denoise determines how many steps run. A portrait can guide facial features without guaranteeing identity or lip sync. If the eyes or smile change too much, keep the portrait connected and lower Canvas denoise to 0.30.

**Setup**

1. Install [Impact Pack](https://github.com/ltdrdata/ComfyUI-Impact-Pack) and [Impact Subpack](https://github.com/ltdrdata/ComfyUI-Impact-Subpack). Place [face_yolov8m.pt](https://huggingface.co/Bingsu/adetailer/blob/main/face_yolov8m.pt) in `models/ultralytics/bbox/`.
2. Choose a single-person clip at a constant 24 fps with both dimensions divisible by 32. Check that the green preview covers the face. For Portrait FaceFix, also select a photo showing the whole face. Leave frame locks and pins disconnected.
3. The original audio goes directly to Create Video. Both examples use Audio Mode `none`, `Pad Last Frame & Trim`, VRAM Budget `8gb` and `Release After Run`.

**Compare repair strengths**

The comparison below holds the reference photo and seed constant. It uses 56 frames at 1536 × 2816 with masks from an early YOLO prototype. Each row shows the source, 0.30 (1 step), 0.50 (2 steps) and 0.65 (3 steps), left to right. Compare the eyes and smile in the second row. At 0.65, the face shape also changes noticeably.

![Two close-ups comparing the source with FaceFix at denoise 0.30, 0.50 and 0.65](assets/facefix-denoise.png)

[Watch the four clips side by side](assets/facefix-denoise.webp)

<details>
<summary>Other mask sources and advanced settings</summary>

- [SAM 3 FaceFix](example_workflows/Tela%20Ref2VA%20FaceFix%20SAM3%20V2.json) uses native ComfyUI SAM3 Video Track and `models/checkpoints/sam3.1_multiplex_fp16.safetensors`. No Impact dependency. Track one target with `human face` and inspect the white area. If the mask is empty, adjust the prompt or threshold first.
- [Manual FaceFix](example_workflows/Tela%20Ref2VA%20FaceFix%20V2.json) accepts one MASK or a mask per frame. No detection model required.
- To add a portrait to either workflow, copy the Load Image and Resize Image/Mask nodes from Portrait FaceFix, connect the resized photo to Picture 1 and copy the prompt.
- **FaceFix Megapixels** in the advanced Canvas controls sets the target area for the crop covering all masks in the clip. Zero keeps Auto. FaceFix off ignores it. A target smaller than the crop can downscale it. The final dimensions stay unchanged.

**Tela Face Detection** takes an IMAGE, image batch or VIDEO and an external BBOX_DETECTOR. Video tracking starts with two matching single-face detections and interpolates gaps of up to two frames. Multiple faces or three consecutive misses end an established track. Another person in the same position can be mistaken for the subject. Split at cuts. Run just the green preview to inspect up to eight samples without sampling H3.

The YOLO workflow uses `has_face` to bypass sampling when the whole clip has no editable face. Optionally connect a white protection mask to `protect`. Connect `track` and the repaired frames to **Tela Face Blend** to fade near gaps and apply protection once at the end. The detection MASK alone does not apply partial protection. Full-size masks and images can use substantial system RAM on long clips.

We also processed all 379 frames in one run on an RTX 5080 16 GB with Tela v0.5.25. Tela rendered an 832 × 864 crop at source resolution. We used VRAM Budget 8gb, RAM Budget Custom 8 GB and Release After Run. Tela streamed some weights from disk. The 8 GB RAM setting guides weight placement and the full workflow uses additional memory.

</details>

### Viggle and FastH3

**[Viggle Remake Swap · Replace a character](example_workflows/Tela%20Viggle%20Remake%20Swap.json)**

![Original dance on the left and a grey tabby following the same choreography on the right](assets/viggle-swap.webp)

The source clip is on the left. The result on the right uses the same clip and a tabby reference image with Viggle Remake set to `swap`. Compare the timing of the crossed steps, hand gestures and raised feet. Watch how the slippers and keys move with the cat. The output is 512 × 896, 124 frames.

| [Viggle Edit · Replace a prop](example_workflows/Tela%20Viggle%20Remake%20Edit.json) | [FastH3 Omni · Animate a reference](example_workflows/Tela%20FastH3%20Omni%20V2.json) |
|---|---|
| ![Original yellow cup on the left and edited blue cup with white flowers on the right](assets/viggle-edit.webp) | ![A small robot reaches for a firefly in a field of daisies](assets/fasth3-firefly.webp) |
| [Ideogram 4.6](example_workflows/Tela%20Ideogram%20Image%20Edit.json) changed the yellow cup in the first frame to a blue cup with white flowers. Viggle Edit used that image as a pin at frame 0. The cup stays blue as it moves, though the flower pattern changes. | [H3 Image Edit](example_workflows/Tela%20H3%20Image%20Edit.json) turned a daytime scene into a moonlit meadow. Ref2VA V2 used the edited image with FastH3 Omni and eight Euler steps to animate the robot chasing a firefly. |

### H3 · References, continuation and upscaling

| [RefMod · Reuse a saved reference](example_workflows/Tela%20Ref2VA%20RefMod%20V2.json) | [Ref2VA + RefVSR · Generate and upscale](example_workflows/Tela%20Ref2VA%20RefVSR%20V2.json) |
|---|---|
| [![The kitten turns from the projector and speaks. Click to hear her voice.](assets/examples/refmod-cinema.webp)](assets/examples/refmod-cinema.mp4) | ![A woman in a white dress turns and walks toward a sunlit courtyard](assets/examples/refvsr-garden.webp) |
| One RefMod contains a kitten picture and a voice clip. [Separate refinement](example_workflows/Tela%20Ref2VA%20RefMod%20Two%20Stage%20V2.json) upscaled the Pika 6 result to 1920 × 1088 and kept the first-pass audio.<br>[First pass with sound](assets/examples/refmod-cinema.mp4) · [Prompt](assets/examples/refmod-cinema.txt) · [Setup](#create-and-reuse-a-refmod) | Ref2VA generated the courtyard at 960 × 544 in 20 Euler steps. In the same task, RefVSR doubled the resolution to 1920 × 1088 and refined the result for two steps at denoise 0.5. |
| **[Segment · Continue across three clips](example_workflows/Tela%20Segment%20Continuation.json)** | **[Two Stage · Refine an existing latent](example_workflows/Tela%20H3%20Two%20Stage%20V2.json)** |
| ![A boy with a green backpack walks past rows of bread and doughnuts](assets/examples/segment-bakery.webp) | ![A tabby turns from the window to look at the camera](assets/examples/two-stage-cat.webp) |
| Follow the boy’s stride as the bakery display changes. Each continuation reused 39 frames of video and audio history. The assembled clip runs for 294 frames (12.25 s) at 672 × 384. | Ref2VA generated the cat with Pika 6. The LMS upscaler enlarged the latent, then a separate FL2VA sampler ran three Euler steps at denoise 0.2. This shorter test produced 56 frames at 1344 × 768. |

### Ideogram 4.6 · From references to a finished image

| Workflow | Input images | Result |
|---|:---:|:---:|
| [Image Edit](example_workflows/Tela%20Ideogram%20Image%20Edit.json)<br>Change the cup’s color and pattern<br>736 × 736 | <img src="assets/examples/cup-input.webp" alt="A woman holding a plain yellow cup in a café" width="290"> | <img src="assets/examples/cup-ideogram.webp" alt="The same café scene with a blue cup and a white daisy, used as the first frame for Viggle Edit above" width="290"> |
| [Multi-Image Composition](example_workflows/Tela%20Ideogram%20Multi-Image%20Composition.json)<br>Furnish an empty room<br>1344 × 768 | <img src="assets/examples/room-input.webp" alt="Empty room" width="180"><br><img src="assets/examples/sofa-input.webp" alt="Leather sofa" width="88"> <img src="assets/examples/table-input.webp" alt="Oak table" width="88"> | <img src="assets/examples/room-composite.webp" alt="Furnished room with the sofa along the right wall and the table on a rug" width="406"> |

All previews come from local runs. Videos are downscaled, silent loops at 12 fps. The links open workflow templates. Use your own inputs and prompts. The runs shown here also used custom sizes, durations or upscalers where noted.

## Key Features

- **Ideogram 4.6** for typography, single-picture edits and multi-picture composition.
- **RelayVSR and SeedVR2** for standalone image and video upscaling.
- **FastH3 Omni and Viggle Remake** for reference video generation, subject replacement and video edits.
- **FL2VA** generates video with audio from text, a starting image or a pair of first and last frames.
- **Ref2VA** combines up to nine reference images, 16 guide videos and 16 independent audio references.
- **[RefMod](#create-and-reuse-a-refmod)** saves encoded pictures, video and audio. Inspect file contents before sampling and reuse the same references for generation and refinement.
- **Frame pins** guide specific moments in a Ref2VA clip with images placed at chosen frame numbers.
- **Acceleration LoRAs** support six-step Pika sampling. Stack multiple adapters in one **Tela Add LoRA** node with independent strengths and application modes.
- **Native and two-stage upscaling** let you upscale mid-sample or pass an upscaled AV Latent to a second model.
- **Long video generation** supports automatic or manual windows and audio-video continuation with a new prompt per segment.
- **Custom sampling** accepts ComfyUI samplers, schedulers and custom `SIGMAS` for supported Tela solvers.
- **Performance controls** include Spark-H3 attention, model residency and separate VRAM and system RAM budgets.
- **Live preview** shows one frame or a sequence of frames during first-pass sampling.
- **MiniMax H3 Image** generates images from text and edits existing images with instructions.

[Full capability matrix and runtime requirements](#capability-matrix)

### Which workflow should I start with?

Before downloading weights, [choose a model configuration](#h3-video-model-configurations) and check the [model folders](#model-files).

**Start with [FL2VA V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) for a first test.** Select your models and the Pika FL2VA LoRA, then enter a prompt. The `pika_6` preset generates a 960 × 544 video with 124 frames and audio in six steps. No input media is required. For higher resolution, use the same LoRA with **Pika 4+2 native upscaling**.

In H3 sampler examples, **Video Settings** on the left controls aspect ratio, megapixels and duration per segment. Keep the multiple at 32. At **0.5 MP**, landscape starts at 960 × 544 and portrait at 544 × 960. **5 seconds** at 24 fps rounds up to 124 frames (about 5.17 s) on the H3 frame grid. If a core node such as `ResolutionSelector` is missing, update ComfyUI.

Except in H3 Image Canvas V2 and Ref2VA Picture Settings V2, each image loaded in the examples passes through **Resize Image/Mask**. By default it uses `area` to scale the image to **1 MP** while preserving its aspect ratio. This also enlarges smaller images. Bypass the node to keep the original input dimensions. Image upscaling factors apply to the resized input.

**Basic video generation**

| Goal | Workflow | How to use it |
| --- | --- | --- |
| Generate video from text | FL2VA [V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) · [V1](example_workflows/Tela%20FL2VA%20Sampler.json) | Leave both frame inputs disconnected and enter a prompt. |
| Preview sampling and adjust VRAM usage | FL2VA preview [V2](example_workflows/Tela%20FL2VA%20Preview%20and%20VRAM%20Budget%20V2.json) | Keep the same six-step Pika settings and adjust the VRAM budget for your GPU. |
| Use CFG, a negative prompt and skip-layer guidance | [Guidance Settings V2](example_workflows/Tela%20Guidance%20Settings%20V2.json) | Base model, 20 Euler steps, CFG 3 and zero-star. |
| Animate a still or set the first and last frames | [FL2VA V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) | Use the same text-to-video workflow. Connect an image to **First Frame** on **Tela FL2VA References**. Connect a second image to **Last Frame** to specify the ending. |
| Generate video with multiple references | Ref2VA [V2](example_workflows/Tela%20Ref2VA%20Sampler%20V2.json) · [V1](example_workflows/Tela%20Ref2VA%20Sampler.json) | The example connects two images, a guide video and a soundtrack through **Keep Audio**. Replace the media, disconnect unused inputs and update the reference numbers in the prompt. |
| Follow a depth or pose clip | [ControlNet V2](example_workflows/Tela%20ControlNet%20V2.json) | Put an H3 ControlNet in `models/model_patches` and connect the control clip to Tela ControlNet Settings. The example controls the whole schedule at strength 1. |

**Upscaling a single clip**

Open [Tela Pika Native Upscale V2 (recommended 4+2)](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json) and switch between the first four modes below in **Tela Native Upscale Settings**. Leave the main sampler at `empty latent` and `denoise = 1`. Native upscaling requires Tela v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 or v0.6.1 and uses the same checkpoint and LoRAs for both stages.

| Goal | Mode or workflow | Key settings |
| --- | --- | --- |
| Preview the clip at the original resolution | `off` | Run all six Pika steps at the base canvas size. |
| **Generate a high-resolution clip quickly** | **`M+N`, default 4+2** | Run four steps at low resolution, upscale the latent 2× with LMS, then run two more steps. You can also try 5+1. |
| Finish the first pass before upscaling and refining | `denoise` | Complete all six steps at low resolution. Adjust `refine_denoise` for the high-resolution pass, starting at `0.2`. |
| Refine at the current size without upscaler weights | `same_size` | Requires Tela v0.5.26 or later. Complete the schedule, then refine the latent at the same resolution with `refine_denoise`. The optional `refine_steps` and `refine_sampler` override the refine pass. |
| Use the Turbo LoRA | [Tela Native Upscale V2 (Turbo 3+1)](example_workflows/Tela%20Native%20Upscale%20V2.json) | The example pairs the Turbo 8-step LoRA with Euler and runs 3+1 for four steps in total. |
| Switch checkpoints or LoRAs, or reuse a first pass | [Separate refinement V2](example_workflows/Tela%20H3%20Two%20Stage%20V2.json) | Replace the reference image. Run Pika Ref2VA, upscale the AV latent, then refine with TaoMate FL2VA while keeping the first-pass audio. |

**Continuing across segments**

| Goal | Workflow | Key settings |
| --- | --- | --- |
| Change prompts while continuing motion or sound | [Three-segment continuation](example_workflows/Tela%20Segment%20Continuation.json) | Pika 6. The orange node controls both joins. By default, each join carries 39 frames of video and the corresponding audio. |
| Review a segment before continuing from disk | [Save and resume](example_workflows/Tela%20Segment%20Save%20and%20Resume.json) | Run A, review the preview, then load both latents and run only B. This works across restarts. [Instructions](#save-and-resume) |
| Upscale several segments with a different model or LoRA | [Three segments with separate refinement](example_workflows/Tela%20Segment%20Two%20Stage.json) | Run six Pika steps, then three TaoMate steps. Keep the first-pass audio. |
| Guide a new segment with the last few frames of a clip | [Ref2VA frame pins](example_workflows/Tela%20Ref2VA%20Frame%20Pins%20V2.json) | Pin the last N images in a batch to the first N frames of the next clip. The reference video input stays available. |
| Continue a finished clip from its last frames | [Extend V2](example_workflows/Tela%20Extend%20V2.json) | Choose the clip in **Load Video**. Tela Extend Settings locks its last 39 frames at the start of the new clip and the prompt drives the rest. |

Native upscale and both three-segment examples need no external media. **Windowing** divides one long generation into shorter windows. **Continuation** lets you change the prompt between segments. Each has its own overlap setting.

**Video post-processing and image generation**

| Goal | Workflow | How to use it |
| --- | --- | --- |
| Correct color drift or soften detail | [Color Match and H3 Soft](example_workflows/Tela%20Color%20Match%20and%20H3%20Soft.json) | Choose your video and use one or both filters. No Tela runtime or weights required. |
| Generate an image from text | [H3 Image](example_workflows/Tela%20H3%20Image.json) | Create a window-lit portrait at 2048 × 2048 with LCM. `Steps = 0` uses the native schedule. |
| Use a reference in a new scene | [H3 Image Reference](example_workflows/Tela%20H3%20Image%20Reference.json) | Load that portrait and describe the subject holding a cup in a pottery studio. |
| Edit an image with instructions | [H3 Image Edit](example_workflows/Tela%20H3%20Image%20Edit.json) | Load the original as `<Picture 1>`. The example turns a blue teapot bright red. |

### More models and standalone upscaling

**V2 wiring**　For text to image, connect **Tela Runtime Settings → Tela Ideogram Options → Tela Ideogram Image V2 → Save Image**. The first two links carry `options`. The last carries `IMAGE`. Runtime Settings is optional and can also follow the model options. Share runtime settings across branches and choose one model configuration per branch. Chaining two model configurations selects the last one.

| Model options | Render node | Controls |
| --- | --- | --- |
| Tela Ideogram Options | Tela Ideogram Image V2 | Checkpoint, encoder, VAE, Snapback and optional LoRAs. Set prompt, size and steps on the render node. |
| Tela H3 Image Options | Tela H3 Image V2 | H3 image checkpoint, encoder, image and video VAEs, optional LoRAs. |
| Tela Upscaler Options | Tela Image Upscaler V2 / Tela Video Upscaler V2 | Share one configuration between stills and clips. Choose `default` to let Tela decide or `Custom` to set a number, including zero for seed or noise. SeedVR2 Batch accepts `auto` or 1, 5, 9, 13, … frames. |
| Tela Viggle Options | Tela Viggle Remake V2 | Weights, Swap or Edit, pins and schedule. Connect media to the render node. |

All five render nodes can forward VRAM and RAM budgets, GPU Limit and Preload Codecs from Runtime Settings. H3 Image and Viggle can also forward Attention, Text Refiner Residency and Guidance Settings. Viggle accepts Window Settings. Set Frames explicitly for Force Single Pass. Tela determines the effect of each flag. FastH3 keeps the existing Ref2VA V2 wiring.

Ideogram, the upscalers and Viggle launch separate CLI processes. H3 model residency, TileShare, live previews and native latent upscaling do not apply to them, and on V9 switching to these tasks releases idle H3 workers (with Keep ComfyUI Models on and an explicit VRAM Budget they are parked instead and keep their host memory; see Model residency). H3 Image V2 instead renders on the resident H3 worker when Model Residency allows it. Without a resident worker (Release After Run with no running worker, unsupported environments) a plain render keeps the `tela render` CLI path and Live Preview keeps its one-shot native worker; the original Tela Image node always uses the CLI. Video output files remain available to downstream nodes and the cache. Temporary inputs are cleaned up. Existing single-node workflows still load.

These examples default to **Tela v0.6.1**. Restart ComfyUI after upgrading the plugin. Existing H3 graphs keep their connections. Use **Tela Check Runtime → Update Tela** for an older managed runtime. Download the weights separately under each model's access and license terms. Replace example image and video filenames with your own inputs before running.

| Goal | Workflow | Settings |
| --- | --- | --- |
| Make a typography poster | [Ideogram text to image](example_workflows/Tela%20Ideogram%20Text%20to%20Image.json) | Select the model, text encoder and VAE. The example uses 12 steps. Set 0 to use the model default. |
| Edit one picture | [Ideogram 4.6 image edit](example_workflows/Tela%20Ideogram%20Image%20Edit.json) | Use match first picture with Snapback on. Edit the prompt to replace the poster title. |
| Combine multiple pictures | [Ideogram 4.6 multi-image composition](example_workflows/Tela%20Ideogram%20Multi-Image%20Composition.json) | Load an empty room, sofa and coffee table in order. Each input is resized to 1 MP. The example uses custom size at 1344 × 768 with Snapback off. Describe replacement images in input order. |
| Upscale pictures | [RelayVSR image upscaler](example_workflows/Tela%20RelayVSR%20Image%20Upscaler.json) · [SeedVR2 image upscaler](example_workflows/Tela%20SeedVR2%20Image%20Upscaler.json) | Both examples resize to 1 MP before 2× upscaling. Bypass Resize Image/Mask to start from the original dimensions. IMAGE batches run one picture at a time. |
| Upscale videos | [RelayVSR video upscaler](example_workflows/Tela%20RelayVSR%20Video%20Upscaler.json) · [SeedVR2 video upscaler](example_workflows/Tela%20SeedVR2%20Video%20Upscaler.json) | Both examples upscale the full clip by 2×. For H3 or VHS frames, first use Create Video with the actual frame rate and optional audio. |
| Animate a reference with sound | [FastH3 Omni V2](example_workflows/Tela%20FastH3%20Omni%20V2.json) | Ref2VA V2 first pass, Euler, 8 steps, video shift 6, audio shift 3. No acceleration LoRA needed. |
| Replace a subject or edit a clip | [Viggle Swap](example_workflows/Tela%20Viggle%20Remake%20Swap.json) · [Viggle Edit](example_workflows/Tela%20Viggle%20Remake%20Edit.json) | Match the full checkpoint to the task. Connect video first, then pictures. Set Picture Count to the total number of images across batches. To pin only the second picture at frame zero, enable Pin Picture 2 and set Frame 2 to 0. Adjust the 22-frame sample and size for your footage. |

**Viggle output size**　Swap and Edit default to `Megapixels`, targeting 0.5 MP at the source video's aspect ratio. `Match Source` rounds each source dimension to the nearest multiple of 32. `Custom` sets width and height in steps of 32. Old blank sizes use `Tela Default`. Existing API prompts and linked `size` strings still work. New API prompts use `size_mode` with `megapixels` or `width` and `height`.

**Viggle source video**　With Frames at 0, Tela uses the whole clip at 24 fps, shortened to 17 × n + 5 frames. `Guide Megapixels`, under Advanced, sets the pixel area at which Tela reads the clip. Leave it at 0 to read the clip at the output size. A smaller area means less work: in [Tela's own test](https://github.com/sfumato-ai/tela/blob/v0.5.25/README.md#8--viggle-remake-character-swap--video-editing), a 0.57 MP result took 64.5 s instead of 89.0 s with a 0.28 MP guide (RTX 3090, 90 frames). The plugin has not repeated this test.

**Viggle pins**　Leave Picture Count at 0 to hide the pin rows. Count images across all batches up to the last picture you want to pin. Picture numbering starts at 1 and video frame numbering starts at 0.

**Where to put weights**　Paths below are relative to ComfyUI's models directory. Subfolders and extra model roots work. Select your own names in the dropdowns.

- [Ideogram 4.6 dev](https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy) uses `diffusion_models/Ideogram-4.6/ideogram_4.6_int8_convrot.safetensors`, `text_encoders/qwen3vl_8b_int8_convrot.safetensors` and `vae/Ideogram-4.6/flux2-vae.safetensors`. The publisher lists a non-commercial license. References follow socket order, then batch order. LoRA auto delegates the mode to Tela. Match first picture ignores the width and height fields.
- [SeedVR2](https://huggingface.co/Comfy-Org/SeedVR2) requires embedded positive and negative conditioning. Try `diffusion_models/SeedVR2/seedvr2_3b_int8_convrot.safetensors` with `vae/seedvr2_ema_vae_fp16.safetensors` or an existing `SEEDVR2/ema_vae_fp16.safetensors`. Older checkpoints with separate .pt embeddings cannot be used directly. Keep those files for existing workflows.
- [RelayVSR](https://huggingface.co/Comfy-Org/RelayVSR) uses `diffusion_models/RelayVSR` for weights and `vae/RelayVSR` for Flash decoders. Pair `relayvsr_x2_lightx2v_int8_convrot` with `relayvsr_flash_vae_x2_fp32`, or `relayvsr_x4_int8_convrot` with `relayvsr_flash_vae_x4_fp32`.
- FastH3 uses `fasth3_omniref_8step_pruned_int8_convrot.safetensors`. [Viggle Remake](https://huggingface.co/Viggle/Viggle-Remake/tree/main/int8) uses `viggle_remake_swap_pruned_int8_convrot` or `viggle_remake_edit_pruned_int8_convrot`. Put these in `diffusion_models/MiniMax-H3` and reuse the H3 32B encoder and video and audio VAEs. Edit uses the official six-step schedule unless you connect `SIGMAS` to Tela Viggle Options.

**Upscaler settings**　When changing family, select the matching weights, decoder and scale. Pick files from upscale_models, diffusion_models, vae and SEEDVR2. Blank fields are omitted. Zero is explicit. SeedVR2 uses 0 for automatic batch and tile, and off disables color correction. RelayVSR accepts detail 0. The video node sends a whole clip, passing unedited local files directly and writing temporary files for components and for phone clips with a 90° or 270° rotation tag. With direct file input, Tela 0.5.22 may re-encode audio and change frame counts and duration on variable-frame-rate clips. Create Video supplies a single frame rate, so it cannot restore the original per-frame timestamps. For precise sync, check audio start and end times even on constant-frame-rate clips. Native H3 M+N upscaling still runs during sampling.

**Prompts and paths in video files**　Tela writes the prompt, the settings and the full paths of your model files into every video from Tela Render, Viggle, RefVSR Video and the video upscaler. Save Video keeps this text. Tela v0.5.20 and older never write it. Start ComfyUI with `--disable-metadata` to leave it out. ComfyUI then also saves no workflow in your images and videos, so you cannot load it from these files later.

### Capability matrix

<!-- Update the snapshot date and capability table in both README files when runtime approvals or sampler support change. -->

| Plugin capability | Where it applies | Tela runtime requirement |
| --- | --- | --- |
| **Ideogram, pixel upscaling, FastH3 Omni and Viggle Remake** | Standalone CLI nodes and existing Ref2VA V2 for FastH3 | Tested on Windows cu128 with v0.5.22 |
| **H3 spectral tracing** | Schedule sampling resolution for FL2VA, Ref2VA and H3 Image. | v0.5.23 · All three tested on Windows cu128. FL2VA preview and the first segment also tested on cu134 |
| **MiniMax H3 Image** | Generate images from text or edit a reference by prompt. `Steps = 0` uses the checkpoint's native schedule. | Both tested on Windows with v0.5.20 and v0.5.22 |
| **FL2VA text-to-video and first/last-frame animation, Ref2VA multimodal references** | First pass. Ref2VA accepts reference images, one reference video or image sequence, and one standalone audio track with all approved runtimes. | All approved runtimes |
| **Ref2VA first- and last-frame locks** | First pass and refinement. Lock either end while keeping up to nine ordinary reference pictures. | First-pass locks require v0.5.1 or newer. Combining locks with ordinary references in the first pass requires v0.5.8 or newer. |
| **[Ref2VA frame pins](#ref2va-frame-pins)** | V2 first pass. Guide specific output frames alongside ordinary images and a reference video. | Tested on Windows with v0.5.19 |
| **Size and Prompt Only per reference picture** | First pass with **Tela Ref2VA References V2**. Refinement and continued segments keep Prompt Only and ignore Size. | Size: all approved runtimes. Prompt Only: v0.5.20 or newer |
| **Two or more standalone audio references** | First-pass Ref2VA, up to 16 clips on **Tela Ref2VA References V2**. Disconnect Keep Audio to generate sound from multiple reference tracks. | v0.5.8 or newer approved runtime (ABI 5) |
| **Audio Mode and partial audio locks** | First pass. Choose generated, fixed or no audio on the V2 samplers, or keep only part of a fixed soundtrack. | Audio Mode: all approved runtimes. Lock times: v0.5.19 or newer |
| **Two or more reference videos** | First-pass Ref2VA, up to 16 clips on **Tela Ref2VA References V2**. | v0.5.1 or newer approved runtime (ABI 4 or 5) |
| **Reference video size** | First pass and refinement. Set **Video Megapixels** under Advanced on **Tela Ref2VA References V2**. | The first pass requires v0.5.1 or newer approved runtime (ABI 4 or 5). |
| **Acceleration LoRAs and AV Latent upscaling** | Stack LoRAs with individual strengths. `auto` picks `fold` or `branch` per checkpoint. Use six-step Pika or refine an upscaled video latent with first-stage audio. | All approved runtimes |
| **[Host memory and performance tips](#host-memory-and-performance-tips)** | V2 supports codec preloading and a system RAM budget. Sampler logs explain mapped weights, text encoder evictions and LoRA performance. | Preloading works on approved runtimes. Custom RAM budgets require an approved release from v0.5.16 onward. |
| **Native upscale** | Start FL2VA or Ref2VA V2 from `empty latent`. H3 3D-Conv upscales the latent. Both stages share the model and LoRAs. | v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 and v0.6.1 |
| **[Segment Sampler audio and video continuation](SEGMENT_API.md)** | Connect the previous AV latent and select `audio_video` to continue both streams together. Dynamic masks and separate replay models still generate audio first. | One render on v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 and v0.6.1, two on v0.5.19 |
| **[Model residency](#model-residency)** | Reuse loaded model weights across video jobs, H3 Image V2 stills and between the first pass and refinement when their model configurations match and VRAM allows. Tela releases VRAM when ComfyUI needs it. The policy is saved with the workflow. | v0.5.19, v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 or v0.6.1 (ABI 5) and compatible ComfyUI memory management |
| **Sampler, scheduler, and custom `SIGMAS`** | Select any Tela sampler or the `pika_6` preset on V2 and Segment Sampler. With multiple windows, use `pin` for `res_multistep`, `er_sde` and the `dpmpp` samplers. | `euler`, `lcm`, `piflow` and `pika_6`: all approved runtimes. `res_2s`: v0.5.19 or newer. Others: v0.5.8 or newer (ABI 5) |
| **VRAM budget and Spark-H3 attention** | First pass and refinement. The default VRAM budget is `auto`. V2 offers presets and a `Custom` mode for values such as 7230 MB. | All approved runtimes |
| **[Performance and precision tuning](#performance-and-precision-tuning)** | All render nodes with `options`. Reference Tokens do nothing in refinement. | All approved runtimes. The table names the values that need a newer version |
| **Window settings and Force Single Pass** | First pass. V2 exposes length, overlap, blend, RoPE, warm-up, carry and Reblock Reuse. | Warm-up and custom carry require v0.5.1 or newer approved runtime (ABI 4 or 5). Reblock Reuse requires v0.5.20 or newer |
| **Live Preview** | First pass. V2 exposes refresh interval, long edge, frame count, playback FPS and preview decoder. | v0.5.1 or newer approved runtime (ABI 4 or 5) |
| **Extend** | V2 first pass. Tela Extend Settings locks the tail or head of a clip at an output frame, or guides with `soft`. | v0.5.22 or newer approved runtime (ABI 5) |
| **ControlNet (structure control)** | V2 first pass. Tela ControlNet Settings makes the render follow a depth, pose or Canny clip or image. | v0.5.20 or newer approved runtime (ABI 5) |
| **INT8 TileShare** | First-pass native video decoding. | v0.4.8 only (ABI 2) |

V2 keeps options available regardless of the active Tela version. If a selected feature requires a newer runtime, the sampler reports the requirement when it runs. Open **Tela Check Runtime 🐑** and click **Update Tela** to install an approved upgrade. If TileShare is unavailable, turn it off or restore v0.4.8 if it is the installed previous runtime.

[Windows install](#install-on-windows) · [Linux install](#install-on-linux) · [Example workflows](#example-workflows)

## V2 samplers and settings

### Edit pixels with H3 Canvas

- **Video FaceFix** · [Default repair](example_workflows/Tela%20Ref2VA%20FaceFix%20YOLO%20V2.json) uses Canvas denoise 0.30 (1 step). [Portrait repair](example_workflows/Tela%20Ref2VA%20FaceFix%20Portrait%20V2.json) uses 0.50 (2 steps). [Compare settings and results](#facefix).
- [Image Canvas](example_workflows/Tela%20H3%20Image%20Canvas%20V2.json) · Choose a source image, paint the area in Load Image’s mask editor and describe the result. Select both Image VAE and Video VAE. Disconnect MASK for a full edit.
- [Video Canvas](example_workflows/Tela%20Ref2VA%20Video%20Canvas%20V2.json) · Load a constant 24 fps clip and a synchronized grayscale mask video or connect a single MASK. White edits, black protects. The example sends the original sound directly to Create Video. Use a matching mask for moving faces. **FaceFix** renders one fixed crop around the mask across the clip and blends it back. It does not detect or track people.

Both dimensions must be multiples of 32. Use 5 + 17n video frames or choose **Pad Last Frame & Trim** to repeat the last frame and mask, then trim the output. Adjust **denoise** on Canvas and leave sampler denoise at 1. Canvas supplies the size. For a vertical phone video, the size and the mask follow the upright picture. Use **empty latent** and the **images** output. The composited pixels have no matching full-frame video or AV latent for Replay.

Without Canvas, the V2 video samplers can start from width, height and length when samples is disconnected. A connected latent takes precedence. **input latent** still requires samples.

**Saved workflows keep their original controls and connections.** Existing Tela Runtime Settings, Tela Upscaler Options and Tela Ref2VA Frame Pins nodes still run even if ComfyUI marks them as deprecated. Newly added nodes and current templates use the updated controls. API clients can keep the original IDs or use `MieTelaRuntimeSettingsV2`, `MieTelaUpscalerOptionsV2` and `MieTelaRef2VAFramePinsV2` for the new inputs.

Set the start mode, seed, steps, sampler, scheduler and denoise on **Tela FL2VA Sampler V2** or **Tela Ref2VA Sampler V2**. Video and audio shifts are advanced controls. Connect custom **SIGMAS** or **KSamplerSelect** directly to the sampler.

[![V2 workflow with chained settings, Ref2VA generation, AV Latent upscaling, FL2VA refinement and video saving](assets/tela-h3-two-stage-v2.png)](assets/tela-h3-two-stage-v2.png)

The example generates with **Pika Ref2VA**, upscales the **AV Latent**, and refines the picture with **TaoMate FL2VA** using `input latent`. **Create Video** combines the refined frames with the first-pass audio. Replace the example reference image with your own. [Open the V2 two-stage workflow](example_workflows/Tela%20H3%20Two%20Stage%20V2.json)

**AV Latent audio** uses Tela’s audio latent when available. During generation, the log identifies a missing getter (`getter_unavailable`) or a successful empty result (`empty_result`) before the selected Audio VAE encodes PCM. A failed read or malformed latent raises an error. Keep Audio and partial audio locks still use the final track.

### V1 and V2 at a glance

| | Original samplers (V1) | V2 samplers |
| --- | --- | --- |
| **Models and references** | Choose model files on the sampler and connect reference media directly. | Connect **Tela H3 Models** and, when needed, the matching **Tela FL2VA References** or **Tela Ref2VA References** node. |
| **Runtime settings** | VRAM, attention, Force Single Pass and preview controls are on the sampler. | Connect reusable **Runtime**, **Window** and **Preview** settings through **Options**. **Window Settings** also exposes window length, overlap and blending. |
| **Saved workflows** | Existing V1 workflows continue to use their saved nodes and connections. | Use the V2 example as a starting point for new workflows with reusable settings. |

In **Tela H3 Models**, choose the **Main Model (FL2VA / Ref2VA)** that matches the connected sampler, the **Text Encoder (Qwen3-VL)**, the **Video VAE (H3)** for frames and the **Audio VAE (H3)** for sound. Leave **Plato Key** at `none` for H3 32B. Connect a LoRA stack if needed. The sampler takes a string prompt and an H3 latent.

The screenshot shows **Runtime → Window → Preview → Options** on the first pass. You can connect any combination of these settings. Leave **Options** disconnected to use the defaults.

| Settings node | Controls |
| --- | --- |
| **Tela Runtime Settings** | VRAM budget, attention, INT8 TileShare, model residency, codec preloading, system RAM budget and, under Advanced, One Shot and Keep ComfyUI Models. |
| **Tela Tuning Settings** | CUDA Graph, QKV Chunk, Spark Tuning, Block Reuse, precision and reference token options. See [Performance and precision tuning](#performance-and-precision-tuning). |
| **Tela Spectral Settings** | Connect automatic or fixed resolution scheduling to the H3 video or image node’s `options` input. |
| **Tela Native Upscale Settings** | Connect to the V2 sampler’s `options` input to set the upscale model, scale, steps before and after upscaling, or refinement denoise. Output dimensions are rounded to multiples of 32. With Tela v0.5.26 or later, `same_size` refines without upscaler weights, and `refine_steps` and `refine_sampler` override the refine pass. On Tela v0.6.1 or later, Stage 2 Spark Warmup sets a separate warmup ratio for the second pass. |
| **Tela Window Settings** | First-pass window length, overlap, blend, RoPE, warm-up, carry, Force Single Pass and Reblock Reuse. Length and overlap `0` let Tela choose. `warmup` and custom carry require Tela v0.5.1 or newer. Use `pin` with `res_multistep`, `er_sde` and the `dpmpp` samplers when generating across multiple windows. **Reblock Reuse** applies to Spark attention: `on` reuses the block order of the previous sparse step, `off` computes it at every step. Small windows use dense attention and are not affected. |
| **Tela Extend Settings** | The clip to continue, which end to use, the anchor length (`17 × n + 5` frames; 39, 90, 141… when its soundtrack is locked too), its output frame, soundtrack locking and `soft` guidance. Tela scales and crops the anchor to the render size, so choose a size with the shape of the source. Convert a clip with a variable frame rate, which screen recorders and some phones make, to a constant one first: ComfyUI hands it over at its average rate, and the anchor's pictures and sound would drift apart. With an H3 Canvas, Tela takes only a `soft` anchor. Leave FaceFix off for it: FaceFix renders just the area around the mask, and the anchor would guide it with the whole picture. To put the source in front of the new clip, connect its images and audio as A and the sampler's as B to **Tela Join H3 Segments**, and an integer node with the anchor length to `overlap_frames`. For this, the source must be 24 fps, in the render size and have sound. Tela reports lengths and positions that a locked anchor cannot take. |
| **[Tela Prefix Noise Options](example_workflows/Tela%20Prefix%20Noise%20V2.json)** | Tela v0.6.1. Add to the options chain for Extend or Segment. Select 0–0.5 (example 0.05) to perturb the video history seen by the model. Locked output retains its original values. Zero clears an earlier setting in the chain. |
| **Tela ControlNet Settings** | The control clip or image, the ControlNet file from `models/model_patches`, its strength and the share of the schedule where it acts. An IMAGE batch counts as 24 fps; connect a VIDEO for another rate. Needs a pruned INT8 or BF16 H3 checkpoint. The INT8 Union v2 file adds about 4.3 GB of VRAM (upstream figure). Leave Window Frames at 0 and Force Single Pass off, because Tela refuses a window length with a ControlNet. It does not take an H3 Canvas with one either. If Tela asks for windows, use fewer frames, a smaller size or a higher VRAM Budget. |
| **Tela Preview Settings** | Enable the first-pass preview to reveal its refresh interval, size, animation and decoder controls. Defaults to off. |

**A prompt for each window.** When Tela samples a long first pass in several windows, each window can have its own text. Write `||` between the parts, with a space or a line break on both sides. The first part goes to the first window. With more windows than parts, the last part repeats. With fewer, the extra parts are dropped. Set **Window Frames** as well, because Tela otherwise chooses the number of windows from the free VRAM. With two or more windows, the console shows their number as `windows=` and warns if it differs from the number of parts. In a single window the whole text is one prompt, `||` included, and there is no `windows=` line. A prompt without `||` and without line breaks is also split at `|` with a space on both sides, unless **Window RoPE** is `global`.

## Color matching and detail softening

In the [post-processing example](example_workflows/Tela%20Color%20Match%20and%20H3%20Soft.json), replace `tela_input.mp4` with your video. The frames pass through **Tela Color Match 🐑** and **Tela H3 Soft 🐑**. Audio and FPS go straight to Create Video. Saving re-encodes the video. Both nodes accept ordinary `IMAGE` batches from any model.

For continuation, use **VAE Decode → Color Match → H3 Soft → Create Video** after joining the latents. Anchor adjusts latents during sampling. These filters work on decoded frames. Feed a complete shot in chronological order because separate batches restart the history. Processing uses chunks, but the full input and output still need memory.

- **Color Match** protects the opening 12 frames of each shot by default, capped at half the shot. It adjusts subsequent frames toward the opening RGB means and standard deviations. The smoothing radius is 12 frames on either side. Default strength is 0.5. Set it to 0 to bypass. An optional `reference` still or the first `reference_frames` frames of an external batch provide a fixed target across shots. Cut detection resets smoothing and automatic references. Flashes or rapid motion can trigger false cuts. Lower the strength for deliberate lighting or framing changes.
- **H3 Soft** follows the [OpenJutsu H3 soft preset](https://github.com/D3voz/openjutsu/blob/main/lib/color.ts). It reduces high-frequency contrast, then blends in a Reinhard tone curve. Both strengths default to 0.2. Set `detail_softening` to 0 to preserve detail or `tone_strength` to 0 to disable grading. Advanced exposure, contrast and saturation apply only to the tone layer. The effects follow [Image Detail Contrast](https://github.com/D3voz/comfyui-image-detail-contrast) and [Orion4D FXMax](https://github.com/orion4d/Orion4D_FXMax) without requiring either extension.

## Create and reuse a RefMod

A RefMod stores encoded reference material. Use a positive prompt to describe the character, scene, action and dialogue. For an image and voice bundle, identify the character with `<Picture 1>` and assign the voice with `<Audio 1>`.

- [Create RefMod](example_workflows/Tela%20Create%20RefMod.json) runs on its own. Choose your own images, video or audio and disconnect unused inputs. Images are packed in socket and batch order. Video contributes visuals only. Frame batches run at 24 fps. Connect audio separately for the voice. Select a Video VAE for visuals and an Audio VAE for sound. Creating a reference needs no main model, text encoder or prompt.
  - Set a filename and run to save under `ComfyUI/models/refmods/`. Existing names receive a suffix such as `_001`. The `filename` output gives the actual name. The file stores `retention` (default 1). Advanced controls set reference megapixels, maximum video frames and maximum audio duration (30 seconds by default).
  - Connect **Tela Create RefMod** directly to Ref2VA via `options` to use the new reference immediately. For independent strengths, save the visual and voice separately and select both in **Tela RefMod Options**. Avoid loading the combined bundle as well.
- [Ref2VA RefMod V2](example_workflows/Tela%20Ref2VA%20RefMod%20V2.json) reuses saved image, video and audio references without frame locks. Refresh the model list and select a file in **Tela RefMod Options**. Bring your own RefMod and replace the tram in the example prompt.
  - Selecting a file adds a row. Choose `none` to remove it. Set `strength` from 0 to 1 (0 skips the row) and `copies` from 1 to 10. Each copy uses more reference tokens.
  - The node shows picture, audio and video counts for each selected file and totals for multiple files. Counts describe file contents before strength or copies and exclude upstream references. A connected filename shows `Linked input`. Unreadable files show `Unavailable`. Totals stay blank if any count is unknown. This read-only display works before sampling and leaves workflow inputs unchanged.
  - Optionally connect the `mods` output of [MiniMaxH3Mod](https://github.com/Luisacaotica/ComfyUI-MiniMaxH3Mod) **Load H3 RefMods** or **Load H3 RefMod Axis** to `refmods`. Each node appends the loader's selected members first, followed by its own files. Duplicate references stack. Direct file selection works without the third-party plugin.
  - Connect `options` to **Tela Ref2VA Sampler V2** or **Tela Segment Sampler** in Ref2VA mode. Tela reads the files directly for generation and native upscale. For `input latent` refinement and continuation replay, the plugin appends the RefMod blocks after the regular references in the packed H3 request. An audio RefMod is a reference, not a replacement soundtrack. FL2VA does not accept RefMods. Legacy **Persona Pack** still applies only to generation with locked frames.
- [Ref2VA RefMod Two Stage V2](example_workflows/Tela%20Ref2VA%20RefMod%20Two%20Stage%20V2.json) connects **one RefMod Options output to both samplers**. Pika 6 generates the first pass. LMS doubles the spatial dimensions of the AV latent, then Ref2VA refines the video with three Euler steps at denoise 0.2. Create Video keeps the original first-pass audio. To change only the second pass, branch a separate RefMod Options from Preview Settings. Chaining two RefMod nodes stacks the references.

### Reading the file counts

White Cat Cinema uses **one file**. Selecting it shows `Picture × 1 · Audio × 1 · Video × 0`. With no other references connected, `<Picture 1>` refers to the kitten and `<Audio 1>` to her voice. The prompt assigns that voice to the speaker and supplies the dialogue.

The screenshot adds a video file and a separate voice file to demonstrate the table. Row 2 has `copies` set to 2, but the file still contains one video. The three files contain **one picture, two audio clips and one video** in total.

<img src="assets/examples/refmod-files.png" width="424" alt="Tela RefMod Options showing picture, audio and video counts for three files and their totals">

**A single file can hold multiple references.** A [v5 bundle in Tela v0.5.25](https://github.com/sfumato-ai/tela/blob/v0.5.25/docs/cli.md#reusable-latent-modules-tela-refmod--refmod) can hold up to 256 items. You can add more files to the node. Each reference and copy uses context. When mixing ordinary references and RefMods, use the table as a local inventory only. It does not assign prompt indices across the workflow.

## Ref2VA frame pins

Connect **Tela Ref2VA Frame Pins** to **Frame Pins** on **Tela Ref2VA References** and use **Tela Ref2VA Sampler V2** with **Start From** set to `empty latent`. Choose `Consecutive` and set Start Frame to 0 to pin a batch of three images to frames 0, 1 and 2. Choose `Custom` to supply one index per image, such as `0,12,24`. Chain multiple Frame Pins nodes to combine individual images of different sizes. Each index must be within the output frame count and unique across Frame Pins, First Frame and Last Frame.

**Set `overlap_frames` once on Tela Ref2VA Tail Pins.** The default is 3. Try 1 or 5, or use 0 to compare a straight cut. With an overlap of N frames, the node takes the last N frames of the actual segment A and guides frames 0 through N−1 of B. Connect its **Overlap Frames** output to **Tela Join H3 Segments** to keep all of A and append B after the overlap, trimming audio on the same 24 fps timeline. N must fit within A and leave at least one frame of B. You can change the H3 segment length without recalculating the cuts.

Replace the example cat image with your own reference. The **Reference Video** input remains available for an environment or camera guide. Frame pins guide appearance and motion. The quality of the visual and audio join depends on the generated clips. [Open the configurable V2 segment continuation workflow](example_workflows/Tela%20Ref2VA%20Frame%20Pins%20V2.json)

## Continue from a sampled video latent

Connect the preceding shot's **Video Latent** or **AV Latent** to **Tela Prepare Continuation 🐑**. Choose the history length (5, 22, 39, … pixel frames) and the number of new frames (a positive multiple of 17). For example, 22 history frames plus 221 new frames makes a 243-frame shot. Connect **samples** to **Tela Ref2VA Sampler**, select `input latent`, and enter the next shot's prompt. Use denoise 1 to generate the new portion from noise. Connect **overlap_frames** to **Tela Join H3 Segments** to append only the 221 new frames. Feed each new shot's sampled latent into the following continuation.

The temporal mask protects existing video latents during sampling. The video VAE can decode identical overlap latents into slightly different pixels when each shot is decoded separately. For dialogue, connect an optional **target_av** containing the complete target shot's audio, with the same canvas and total frame count. Replay preserves that audio. A video-only continuation produces silence. If you have voice references, you can first generate an AV latent from the new shot's prompt and references, then use its audio for continuation. Existing unmasked refinement workflows retain their usual behavior.

For a segmented second pass, connect the preceding shot's **refined Video Latent** to **previous** and the current shot's **upscaled AV Latent** to **target_av**. Enable **keep_target_video** and feed the result to the FL2VA or Ref2VA sampler in `input latent` mode. The mask locks the overlap during refinement, while the remaining frames start from the upscaled first pass. Trim the duplicate history before decoding the joined video.

To give the video VAE temporal context on both sides of each join, concatenate the video latents before decoding. Keep all of shot A. Use **LatentCut** on the `t` axis to skip the overlapping prefix of shot B, then append its new portion with **LatentConcat** on `t`. Repeat for subsequent shots. For N history frames, skip `2 + 5 × ((N − 5) / 17)` latent time steps. A 22-frame overlap uses 7 steps. Run **VAE Decode** on the full timeline and use the audio output of **Tela Join H3 Segments**. With Tela v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 and v0.6.1 INT8 weights, use an INT8 ConvRot video VAE for native first-pass rendering. Continuation and final decoding can use a separate ComfyUI-compatible FP16 video VAE.

## When to use Tela Segment Sampler 🐑

For direct video output, choose **Tela FL2VA Sampler** or **Tela Ref2VA Sampler**. Both V1 and V2 decode `images` and return `audio`, `video_latent` and `av_latent`. Connect the frames and audio to **Create Video**.

**Tela Segment Sampler** lets you select FL2VA or Ref2VA with V2 model, reference and settings nodes. It skips final video decoding and returns `video_latent`, `audio`, `av_latent` and `render_calls`. For continuation, connect `previous` from the same sampling stage and set `history_frames`. The output includes the overlap for downstream trimming, decoding and assembly.

[Open the two-segment Rooftop Chase example](example_workflows/Tela%20Segment%20Sampler.json). Select your local FL2VA weights, 8-step LoRA and FP16 video VAE for decoding. No source footage is needed. Both segments run for 124 frames. A’s `av_latent` feeds B’s `previous`. One integer controls both the history in B and the trim in **Tela Join H3 Segments**. The default 22-frame overlap gives a 226-frame MP4 at 24 fps (9.42 seconds). Try 5 or 39 frames to compare.

**Continue motion with fresh audio.** B defaults to `video_only`. Connect A’s video or AV latent to B’s `previous`. With Tela v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 and v0.6.1, shared model settings, drift control set to `off` or `anchor`, and Keep Audio disconnected, B automatically generates picture and sound in one render. The Audio VAE encodes silence for the overlap. Trim the overlap when joining and plan dialogue for the remaining frames.

Existing workflows need no rewiring. Older runtimes, different continuation models and Keep Audio still use a fixed soundtrack before the masked picture pass. Dynamic masks still run step by step. The new sampling path can produce different results with the same seed.

**Continue picture and sound.** Connect A’s `av_latent` to B’s `previous`, select `audio_video` and try 39 frames (1.625 s). Tela v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 and v0.6.1 lock the overlapping video and audio latents and generate the rest in one render. Use `audio_only` for a new picture with continuing sound. Both require the previous AV latent. Leave Keep Audio disconnected. Listen for changes in dialogue and music even when the latent overlap is exact. Refinement keeps this segment’s first-pass audio.

**Ref2VA voice references.** With a picture or guide video, single-render continuation accepts several voice clips, up to 16 through the V2 references node, including in `audio_only`. Keep the same model settings for `audio_video`. Changing just the video VAE in `continuation_model` switches to a separate pass. You can still choose a different VAE for final decoding. On v0.5.19, with a separate continuation model, or with dynamic masks, audio history uses a fixed track and cannot share that input with voice references.

To review a first pass and upscale later, use H3 Engine or a separate storage node to save the untrimmed AV latent and original audio. For refinement, connect the upscaled AV latent to `samples` and the original audio to `original_audio`, then select `input latent`. See the [segment interface and output order](SEGMENT_API.md).

**Experimental drift control.** For a continuous shot, try `drift_control = anchor` under advanced options on first-pass continuations. Connect the first segment’s video or AV latent to each `anchor_latent`. Keep `previous` wired to the immediate predecessor. This gradually adjusts latent statistics in newly generated frames without extra renders. High strength can darken faces or add texture artifacts. Existing workflows default to `off`.

`dynamic` varies the history mask at each Euler step. `dynamic_anchor` also matches the first segment’s statistics. Both can change background details and cost nine native calls for an eight-step continuation on either version. Leave the opening segment and refinement on `off`. See [segment settings and cost](SEGMENT_API.md#drift_control).

**Share settings across segments.** The three-segment examples connect the shared canvas to **Tela Continuation Settings 🐑**. This controls the continuation mode, overlap, drift correction and trims for B and C. Each `previous` receives the immediately preceding segment. Both `anchor_latent` inputs can stay wired to A. Apply drift correction only to the first pass of B and C. Separate refinement uses the same continuation mode and overlap. To share only drift mode and strength, use **Tela Drift Control 🐑**.

### Save and resume

**For RefMods, use [Ref2VA Save and Resume](example_workflows/Tela%20Ref2VA%20RefMod%20Save%20and%20Resume.json)**. Both segments share one RefMod. Select your own image and voice bundle and adapt both prompts. In step 2, select `Cinema_A_video_*.latent` and `Cinema_A_audio_*.latent` under `latents/Tela/RefMod/`. The FL2VA example does not support RefMods.

[FL2VA Save and Resume](example_workflows/Tela%20Segment%20Save%20and%20Resume.json) and the Ref2VA example use the built-in Save Latent nodes and read directly from ComfyUI’s `output` folder. **Keep the shared settings on the left enabled and run only one group at a time.** Both examples use six Pika steps and 124 frames per segment.

1. **Run A and review the MP4.** B starts muted. Choose your local weights and matching decoders. Separate AV Latent splits the result into video and audio, then two Save Latent nodes write the files.
2. **Switch to B and choose a take.** Box-select all nodes in A and press `Ctrl+M` to mute them. Repeat for B to enable it. Click **Refresh Latents** on either **Tela Load Latent From Output 🐑** node to update both lists. Select the matching `A_video_*.latent` and `A_audio_*.latent` under `latents/Tela/`.
3. **Run only B.** Keep the canvas dimensions unchanged, edit B’s prompt and run. Concat AV Latent feeds the restored pair into B’s `previous` input.

For files in the root of `input`, replace both loaders with ComfyUI’s built-in **Load Latent** nodes and reconnect the same video and audio ports. Existing workflows still work as saved.

The default 39-frame overlap gives a 209-frame preview. B saves its own pair of latents. To continue again, select that pair, update the prompt and leave A muted. Each preview joins only the last two segments. The files store the two tensors. The audio VAE decodes the previous soundtrack again, so save the original audio separately if you need the exact PCM.

## Attention in two-stage workflows

The advanced **Attention** control is available on both Tela samplers, for generation and latent refinement. `default` leaves the choice to Tela. With an explicit checkpoint, Tela v0.5.1 uses dense attention by default. `dense` explicitly disables Spark-H3, and `spark` enables it where the runtime can use it. Short sequences can still run with dense attention. [Tela CLI reference](https://github.com/sfumato-ai/tela/blob/v0.5.1/docs/cli.md#L714-L715)

**Two-stage speed test.** Windows V9, RTX 5080, Tela v0.5.1 and an 8 GB Tela budget. The same Ref2VA workflow generated 107 frames at 24 fps, then upscaled the 864 × 480 latent to 1152 × 640. Stage 1 used Pika Ref2VA with `pika_6`. Stage 2 used TaoMate with Euler, 3 steps and 0.2 denoise. Both stages used the attention mode shown. The table averages two seed pairs, with the run order reversed for the second pair.

| Attention | Stage 1 DiT | Stage 2 DiT | Full workflow |
| --- | ---: | ---: | ---: |
| `dense` | 29.3 s | 28.0 s | 118.0 s |
| `spark` | 28.4 s | 23.1 s | 102.3 s |

Spark saved **15.7 seconds on average, about 13% end to end**. Stage 2 showed the larger DiT improvement. Stage 1 timings varied across the two pairs.

## Sampling settings

FL2VA and Ref2VA let you choose the sampler and scheduler independently for generation and latent refinement. Existing workflows keep their saved settings when the new controls are left at their defaults.

| Sampler | Good starting point | Trade-off |
| --- | --- | --- |
| `euler` | Base H3 generation or partial refinement. The TaoMate example uses 3 steps and 0.2 denoise in the second pass. | Most flexible starting point. Base generation generally takes more steps than a matching acceleration adapter. |
| `lcm` | An adapter that calls for LCM. | Use the step count and sigmas recommended for the adapter. |
| `pika_6` | The matching Pika FL2VA or Ref2VA LoRA. | Fixed LCM preset with 6 steps and 1.0 denoise. |
| `piflow` | Supported for pi-H3 adapters. | [Tela pi-H3 example](https://github.com/sfumato-ai/tela/blob/v0.5.1/docs/cli.md#L450-L465) |
| `res_multistep` | A matching adapter such as LightX2V Ref2V 4-step. Most H3 video templates in ComfyUI use it too. | Needs a Tela ABI 5 runtime. Use `pin` when a clip is split into several windows. |
| `dpmpp_2m`, `res_2s`, `er_sde`, `euler_ancestral`, `dpmpp_2m_sde`, `dpmpp_3m_sde` | A model or adapter that recommends one of them. | `res_2s` runs the model twice per step. `er_sde` and the `dpmpp` samplers also need `pin` with several windows. [Tela's sampler table](https://github.com/sfumato-ai/tela/blob/v0.5.25/docs/cli.md#L798-L816) |

**AnyFlow 2.0 LoRAs** have a schedule of their own, which the **Scheduler** menu does not contain. Select `euler`, keep both shifts at their defaults (video 12, audio 3) and connect **Manual Sigmas** to **Sigmas**. Enter `1.0, 0.967742, 0.900000, 0.666667, 0.0` for the T2VA LoRA and `1.0, 0.968944, 0.905660, 0.705882, 0.0` for the Ref2VA LoRA. The values come from [Tela's table](https://github.com/sfumato-ai/tela/blob/v0.5.25/docs/cli.md#official-turbo--distiller-knots). The plugin was not tested with these LoRAs.

### H3 spectral tracing

**Tela Spectral Settings 🐑** starts sampling at lower latent resolution and returns to the target size for later steps. It requires [Tela v0.5.23](https://github.com/sfumato-ai/tela/releases/tag/v0.5.23) or later. Existing workflows without this node omit the `spectral` parameter.

- [FL2VA text to video](example_workflows/Tela%20FL2VA%20Spectral%20Pika%20V2.json) and [Ref2VA with one picture](example_workflows/Tela%20Ref2VA%20Spectral%20Pika%20V2.json) use six-step Pika, Spark and automatic spectral tracing. Choose a reference image before running Ref2VA.
- [Crush · Ref2VA motion transfer](example_workflows/Tela%20Ref2VA%20Crush%20Spectral%20Pika%20V2.json) uses [Tela’s official scene](https://github.com/sfumato-ai/tela/blob/v0.5.23/docs/calibration/canonical_scenes.md#L47-L79). Save the [character sheet](https://huggingface.co/datasets/sfumato-ai/tela-showcase/resolve/main/canonical/refs/dama_sheet_final.png) and [guide video](https://huggingface.co/datasets/sfumato-ai/tela-showcase/resolve/main/canonical/guides/guide-crush-3s.mp4) in ComfyUI/input. The clip supplies motion and lip sync. Keep Audio preserves its soundtrack. Toggle Spectral on/off with seed 1489 at 736×1312, 73 frames.
- [H3 text to image](example_workflows/Tela%20H3%20Image%20Spectral%20V2.json) connects the node between H3 Image Options and H3 Image V2.

#### Wiring and modes

Chain **Tela Spectral Settings 🐑** through `options` to the H3 sampler or image node. The modes map to [Tela’s spectral option](https://github.com/sfumato-ai/tela/blob/v0.5.24/docs/cli.md#L1101).

| Mode | When to use it | Settings |
|---|---|---|
| `on` | Start here for automatic scaling | Tela decides when to switch. The noise threshold `delta` defaults to 0.01. With `min_scale = 0`, v0.5.23 starts at its default of 0.65 per side, rounded to the latent grid. Tela v0.5.26 or later limits `delta` to (0, 0.25]. Tela validates the value |
| `fixed` | Compare different switch points | Try `0.65@0,1.0@2`. Steps start at 0. The first two steps run at 65% of the target width and height. The remaining four steps of a six-step run use full resolution |
| `speed` / `speed fixed` | Automatic or manual reference scaling | Requires v0.5.24 or later. Use the same schedule format as `fixed`. Saved fixed schedules are translated for the selected runtime. Tela v0.5.26 or later also limits `delta` for `speed` to (0, 0.25]. |
| `off` | Compare runs without rewiring | Explicitly sends `spectral=off`. Fix the seed and set control after generation to fixed before comparing |

**Disconnect or bypass the node on older runtimes.** In tests on v0.5.20 and v0.5.22, all three modes returned `unknown option 'spectral'`, including `off`. You can also upgrade to v0.6.1 via **Tela Check Runtime → Update Tela**.

- **Spectral or native upscaling?** Spectral adjusts the compute resolution during sampling without an upscaler model. For [Pika 4+2 native upscaling](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json), use the separate example. Tela rejects the two together.
- **Refinement and continuation.** Connect Spectral only to the first pass or first segment. A three-segment audio and video continuation ran successfully with Spectral on the first segment and disconnected on the next two. Tela rejected both regular and dynamic video masks when Spectral was also connected to a continuation segment.
- **Windowing and guidance.** Leave Window Frames at 0 and Force Single Pass off. A positive frame count or Force Single Pass sends an explicit window length, which conflicts with Spectral. Tela also rejects automatic windowing if the render actually uses multiple windows. You can keep the default linear guidance with SLG off. Zero-star, TCFG, positive CFG Norm strength and active SLG conflict with Spectral. See [Tela’s option checks](https://github.com/sfumato-ai/tela/blob/v0.5.24/native/src/models/h3/options.cpp#L981-L1007) and [request checks](https://github.com/sfumato-ai/tela/blob/v0.5.24/native/src/models/h3/dit_spectral.cpp#L160-L175). The plugin passes the settings through and reports Tela’s errors.

#### Spectral performance and visual comparison

**Left · Spectral off &nbsp; | &nbsp; Right · Spectral on** · Crush motion transfer · Fixed seed 1489

![Crush with spectral tracing disabled on the left and enabled on the right](assets/spectral-crush.webp)

This example uses [Sfumato AI’s original prompt](https://huggingface.co/datasets/sfumato-ai/tela-showcase/blob/main/canonical/prompts/01_dama_crush_ref2va.txt) unchanged and keeps the guide soundtrack. Compare the timing of the head turns, blinks and lip movements with the same character and motion references. The downscaled 12 fps preview is silent.

We ran [Tela’s four test scenes](https://github.com/sfumato-ai/tela/pull/289#issuecomment-7754227621) on Windows V9 with an RTX 5080 16 GB and Tela v0.5.23 cu128. Each clip used Ref2VA INT8 ConvRot, Pika Flex at strength 1, six steps, Spark, 73 frames and 24 fps. After warming up each scene we fixed the inputs and seed, ran each setting once and alternated which setting ran first.

| Scene | Output | DiT denoising, off → on | Full workflow, off → on |
|---|---|---|---|
| Crush | 736 × 1312 | 40.89 → 32.19 s | 53.42 → 40.52 s |
| Night Car | 1120 × 864 | 41.00 → 32.93 s | 48.00 → 43.35 s |
| Milan Café | 736 × 1024 | 20.31 → 16.41 s | 29.10 → 22.06 s |
| Cara Bed Whisper | 736 × 1312 | 34.95 → 30.89 s | 42.27 → 42.66 s |
| **Combined** | | **137.15 → 112.42 s (18.0% less time)** | **172.79 → 148.59 s (14.0% less time)** |

DiT time isolates denoising more closely. Full workflow times include loading, cache effects, decoding and saving. For example, loading alone took 4.06 s with Spectral off and 0.87 s with it on for Crush. The last scene finished denoising sooner but took 0.39 s longer overall. These measurements cover a single run per setting on this machine. Motion, details and generated audio can change even at a fixed seed.

Separate FL2VA tests on Windows cu134 received **TAEH3 Native** still and four-frame animated previews before and after the latent resolution changed. A separate Ubuntu WSL2 test ran FL2VA with spectral tracing through the plugin’s native worker and Linux cu128. It returned 56 frames at 672 × 384, 32 kHz stereo audio, and both video and audio latents. This worker test did not cover a full Linux ComfyUI installation or UI.

### Custom scheduler and connections

- **Scheduler** is in the sampler’s advanced controls. Start with `default` for a matching acceleration adapter. Choose a ComfyUI scheduler such as `simple`, `karras`, or `exponential` to try another schedule without loading a second model.
- **Sigmas** accepts **Manual Sigmas** or any compatible ComfyUI `SIGMAS` output. The input overrides **Scheduler**, **Steps**, and **Denoise**. Use a strictly decreasing sequence in `[0, 1]` that ends at `0`.
- **Sampler Override** accepts **KSamplerSelect** set to `euler`, `lcm`, or `res_multistep` and replaces the choice in the **sampler** menu. V2 and Segment Sampler list `res_multistep` in that menu, so only V1 needs the override for it. Use `res_multistep` with a Tela ABI 5 runtime and a LoRA trained with that sampler. It supports single-pass and `pin` windowing. A long guided render may select `average` automatically. Use a shorter clip, a single pass that fits in VRAM, or a supported sampler such as Euler. Select `piflow` directly in the Tela node for pi-H3. [Tela sampler and windowing reference](https://github.com/sfumato-ai/tela/blob/v0.5.8/docs/cli.md#long-videos--context-windows)
- **Audio Shift** applies to generation and latent refinement. Its default is `3.0`, including when a saved workflow has no Audio Shift input.

### Live preview and VRAM

- **H3 Image V2** shows a still while sampling. In the four [H3 Image examples](example_workflows/Tela%20H3%20Image.json), **Tela Preview Settings** enables Latent2RGB with a 512 px long edge and a 1 s refresh interval. Add this node anywhere in the options chain of an existing H3 Image V2 workflow and enable **Live Preview** to try it. Frames and Playback FPS only affect video. The final image still comes from the selected Image VAE.
- When **Model Residency** allows it, H3 Image V2 renders on the resident H3 worker, so consecutive stills skip reloading the model; see [Model residency](#model-residency). Without a resident worker (Release After Run with no running worker, unsupported environments) a plain render keeps the `tela render` CLI path and Live Preview keeps its one-shot native worker; the original Tela Image node always uses the CLI. Native TAEH3 can skip previews if its VRAM budget is too small. Latent2RGB needs no extra weights.

- **Video sampling** defaults to Live Preview off. Enable it in `empty latent` mode on Tela ABI 4 or 5 to show **Preview Refresh Interval** (default 1 s), **Preview Long Edge** (256 px), **Preview Frames** (1), and **Preview Decoder**. Set **Preview Frames** above 1 to play a silent animated preview and reveal **Preview Playback FPS** (12). Each update previews the current sampling window.
- **Latent2RGB** is the default preview decoder. For a short CPU-decoded preview with the Tiny VAE, place `taeh3.safetensors` in `models/vae_approx` and select it under **Preview Decoder**. The decoder falls back to Latent2RGB when the Tiny VAE is unavailable.
- **VRAM Budget** defaults to `auto` and offers `24gb` and `32gb`. In V2, choose `Custom` and set the amount and unit separately, for example `7230` and `MB`. V1 retains the **Custom VRAM Budget** text field. Selected Windows jobs passed at `3gb` or `4gb`. Lower VRAM budgets can increase system RAM use. The `3gb` test on an RTX 3060 Linux instance with 24 GiB of system RAM ran out of system memory. ComfyUI's reference encoding and VAE decoding have their own memory use.

**System requirements.** Windows x64 or Linux x86_64 with a CUDA-capable NVIDIA GPU and compatible driver. [Sfumato Tela project](https://github.com/sfumato-ai/tela)

### Model residency

Click **Check Runtime** and look for `Model residency`. `Available in Automatic mode` means the worker can reuse models between jobs. Whether a model is currently loaded depends on previous jobs and available memory. `One-shot` means each job starts a separate process. The reason appears in parentheses.

Before each render the plugin checks for loaded ComfyUI models and frees memory on the resident worker’s GPU. The sampler reuses VAEs within a segment, then releases its local references. The plugin does not keep a global copy of the text encoder.

By default every ComfyUI model is unloaded before a Tela job, and ComfyUI reloads its VAE or text encoder afterwards. With an explicit **VRAM Budget**, enable **Keep ComfyUI Models** under the advanced controls of **Tela Runtime Settings** to free only that budget plus 2 GiB of headroom. ComfyUI models that fit beside Tela stay loaded. ComfyUI's own unloading runs first; an idle resident H3 worker is parked, rather than closed, only if ComfyUI is still short, for example when a CLI node such as Ideogram runs. The parked worker keeps its process and the weights it moved to host memory, so the host must hold it alongside the CLI process; choose Release After Run on hosts with little RAM. On a warm resident worker the plugin only asks ComfyUI for the 2 GiB headroom: the worker still holds its weights, and the job either uses the same engine options apart from the per-render inputs (first/last frame, RefMod, pins) or is the refine pass of a two-stage sampler with the same checkpoint, LoRAs, VRAM and RAM budgets and Text Refiner Residency. After a park, a job with One Shot on, a change of checkpoint, LoRAs, a budget or Text Refiner Residency, or a generation that follows a refine pass (Tela reloads its text encoder and VAEs then), it asks for the full budget again (not yet GPU-tested). Text Refiner Residency set to host applies to the generation stage only, so a two-stage workflow using it always gets the full-budget request on its refine pass. The switch has no effect with an `auto` budget, on V1 nodes, or on Create RefMod, which keeps the full unload. H3 Image V2 honours it on the resident worker and on its one-shot and CLI fallbacks. Choose a budget that covers the job: if Tela reports an out-of-memory error with the switch on, raise the budget or turn it off.

For Tela v0.5.19, v0.5.20, v0.5.22, v0.5.23, v0.5.24, v0.5.25, v0.5.26 or v0.6.1 with a compatible ComfyUI memory manager, **Automatic** (default) keeps the worker and model of the video samplers and of H3 Image V2 between jobs when VRAM permits. This also applies to H3 Image V2 graphs without a Tela Runtime Settings node, which keep the worker and its weights loaded after the still; to get the previous one-process-per-image behaviour, chain Tela Runtime Settings with Model Residency = Release After Run. **Release After Run** closes the worker after each sample. Older workflows using `Follow Server Default` now use Automatic. If you previously set `MIE_TELA_RESIDENCY=release`, select Release After Run in the workflow.

The worker restarts by itself when the size or modification time of a selected model file has changed, for example after you trained a LoRA again under the same name. ComfyUI itself still returns its cached result for an unchanged workflow, so change the seed as well.

**Cancel** stops a running sample and keeps the resident worker with its models when Tela is v0.5.22 or newer. Tela stops within the current step. Loading the checkpoint, LoRAs and text encoder, encoding references and decoding finish first. If Tela is still busy after 10 seconds, or if you press Cancel again, the plugin closes the worker, and the next sample loads the models again. Release After Run and older runtimes close it right away. Unload the models in ComfyUI to free the memory of an idle worker.

ComfyUI may reclaim VRAM to load the text encoder, upscaler or VAE. If Tela does not confirm release within 15 seconds, the plugin logs `Could not park Tela after … s; closing worker` and shuts down the worker. The next sample reloads the model. Check the final job status if you see this warning. If each segment waits for memory reclamation, try **Release After Run**.

**Check Runtime** also prints a `Resident workers` line for this ComfyUI session: how often each worker parked, how often it was closed and why, and the latest memory event with its duration. Parking sends Tela's `tela_free_vram`: the engine gives up its VRAM, but the process stays alive and reloads on the next sample. Any ComfyUI request that free VRAM cannot satisfy parks the worker, whatever its size, as in 0.24.8. The last line of **Details** is the plugin version. Copy Details into your bug reports.

For V2, set **Model Residency** on **Tela Runtime Settings** and connect its **Options** output to both sampler stages. V1 exposes it under the sampler's advanced controls. The selection is saved with the workflow. Older runtimes and unsupported ComfyUI memory managers use one process per sample.

ComfyUI's **Unload Models and Execution Cache** also releases the plugin's worker, regardless of the open workflow. A running sample finishes and saves its output before the worker exits. Third-party nodes that allocate GPU memory outside ComfyUI may still report an out-of-memory error before Tela can release. You can queue the workflow again after the release.

### Host memory and performance tips

In **Tela Runtime Settings**, expand the advanced controls for **One Shot** and **Preload Codecs**. Both stages can share the same `options` chain.

For long videos or native upscaling, try **One Shot → on** if system RAM runs low during sampling or decoding. Tela can release stage weights as it finishes using them, including the H3 text encoder after encoding. This can reduce reuse across renders even with **Automatic** residency. **Release After Run** ends the worker after the whole job finishes. **Preload Codecs → off** alone does not guarantee that an encoder loaded for a new prompt will be released after encoding.

| Option | When to use it |
|---|---|
| **One Shot** | `default` omits the option, including in older workflows. `on` sends `one-shot=on` and takes precedence over codec preloading in Tela. `off` explicitly disables One Shot. This setting only affects models loaded by Tela. |
| **Preload Codecs** | For generation and native upscaling, `default` respects Tela’s configuration, including `TELA_PRELOAD_CODECS`. Select `on` to ask Tela to retain its text encoder and VAEs in system RAM. Select `off` to disable preloading. ComfyUI manages its own encoders and VAEs separately. |
| **RAM Budget** | `auto` respects Tela’s configuration, including `TELA_RAM_BUDGET`. Choose `Custom` and select 48 GB or 49152 MB to set a system memory budget for Tela. Leave memory for ComfyUI and the OS. **VRAM Budget** controls GPU memory separately. |
| **Keep ComfyUI Models** | Advanced. Off keeps the previous behaviour: every ComfyUI model is unloaded before Tela starts. On, together with an explicit **VRAM Budget**, frees only that budget plus 2 GiB of headroom so ComfyUI's VAE and encoders can stay loaded. ComfyUI's own models yield first; an idle resident H3 worker is parked only if ComfyUI is still short. The parked worker keeps its process and the weights it moved to host memory, so the host must hold it alongside the CLI process; choose Release After Run on hosts with little RAM. Ignored with an `auto` budget. |

**Independent refinement (`input latent`) and replay during continuation** rely on ComfyUI for text encoding and other operations. **RAM Budget** applies only to Tela. **Preload Codecs** cannot keep the text encoder or VAEs loaded by ComfyUI resident in system RAM.

Since 0.18.1, replay automatically disables Tela codec preloading even when the environment enables it. If you see [tokenizer not found](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/10) on 0.18.0, set Preload Codecs to `off` for refinement until you update.

**Files Tela writes.** Tela keeps encoded prompts (up to 1 GiB) and converted text encoders in `~/.cache/tela`, normally on the system drive. The first render with `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` adds a converted copy of about 15 GB, which later runs load instead. If system RAM is too small for a job, Tela also streams weights through the subfolder `spill`. To use another drive, set `TELA_CACHE` for the whole folder or `TELA_SPILL_DIR` for the spill files before you start ComfyUI. Choose a fast drive with enough free space. You can delete the cache while ComfyUI is closed. Tela creates it again when needed.

**Reading the logs.** After sampling, check the ComfyUI console for `Memory summary`. It shows only the metrics Tela reported for that run.

- `file-backed weights` measures weights mapped from the model file. Actual disk reads depend on the OS cache. If disk activity stays high and you see `OFF(branch_lora)` on INT8, try `auto` in **Tela Add LoRA**. The bundled examples now use `auto`. Previously saved workflows retain their choices.
- `text encoder evictions` counts evictions from GPU memory. These can happen even when the encoder stays in host RAM. If you see `preload_codecs degraded to disk`, check available memory and RAM Budget. If you see `heap_host_pageable`, GPU transfers may slow down. Try disabling preloading and compare render times.

### Performance and precision tuning

**Tela Tuning Settings** passes nine more options to Tela. Connect it to `options` or chain it with the other settings nodes. Each control starts at `default`, which sends nothing and leaves the choice to Tela. A mode with numbers shows them when you select it. Except for CUDA Graph, an option that takes effect can give a different picture at the same seed.

Every render node with an `options` input passes them on. If a model does not take an option, Tela usually says so. **Attention Precision** has no effect on Ideogram, RelayVSR and SeedVR2, and **Text Encoder Precision** none on RelayVSR and SeedVR2; Tela does not report either. **Video Decoder Precision** has no effect on H3 Image V2, which decodes with its Image VAE, or on the picture of the Segment Sampler, which ComfyUI decodes. Refinement replays the encoded references and uses ComfyUI to encode and decode, so **Reference Tokens** and the decoder and text precision do nothing there.

| Control | Tela option | What it does |
|---|---|---|
| **CUDA Graph** | `--cuda-graph auto\|on\|off` | Captures the denoising step as a CUDA graph. The output is the same with and without it. Tela turns it off while it streams DiT blocks, which is usual on 16 GB cards, and logs `cuda_graph=OFF(streamed_blocks)`. |
| **QKV Chunk** | `--qkv-chunk auto\|off\|N` | Splits the attention projection into chunks. Custom takes a multiple of 64 rows. Smaller chunks lower the VRAM peak on long clips. |
| **Spark Tuning** | `--spark-topk`, `--spark-warmup`, `--spark-min-rows` | For Attention `spark`. Custom sends all three values and starts at Tela's defaults of 0.2, 0.2 and 12288. |
| **Block Reuse** | `--reuse on\|off`, `--reuse-blocks`, `--reuse-anchor`, `--reuse-schedule` | Reuses the KV of reference pictures, the guide video and reference audio across steps, so it changes nothing without them. First and Last Frame do not count. Blocks `0` keeps Tela's 60% of the DiT blocks. Tela skips the reuse in windowed renders and with Spectral or LiteCa. |
| **Attention Precision** | `--quant attn=fp8\|int8\|fp4` | Tela picks `fp8` or `int8` for the GPU. `fp4` needs a Blackwell GPU and Tela v0.5.1 or newer. |
| **Video Decoder Precision** | `--quant vae-video-dec=int8\|int8:bf16\|int4\|fp16` | For the selected Video VAE. `int8`, `int8:bf16` and `int4` need the INT8 file, `fp16` the FP16 file. `int4` trades decode quality for VRAM and needs an RTX 30 or 40 GPU. Needs Tela v0.5.8 or newer, `fp16` v0.5.22. |
| **Text Encoder Precision** | `--quant text=auto\|int8\|int4\|w4a8\|w4a16\|nvfp4\|nvfp4a8\|bf16` | Tela reads the precision from the selected file. Set it only to force a path. `w4a16` needs Tela v0.5.22 or newer, all others except `int8` and `int4` v0.5.1. |
| **Reference Tokens** | `--ref-tokens full\|codec\|pcrg` | With a guide video, prunes reference tokens: `codec` those of the video and the reference pictures, `pcrg` those of the video only. `codec` needs the CodecOPSD LoRA with Apply Mode `ref`. `pcrg` needs no LoRA. It also turns on the reuse for all blocks, in place of Step Cache `tea` or `taylor`, unless a reuse is already set or Step Cache is `liteca`. Tela rejects both in windowed renders. |
| **Reference Cache** | `--ref-cache off\|auto\|dna` | Caches the reference tokens across steps. While it is active, it covers all blocks and the Block Reuse settings have no effect. Needs Tela v0.5.1 or newer. Tela skips the cache in windowed renders and with Spectral or LiteCa. |

### Windows results and recommendations

**Start with LoRA `auto`, Preload Codecs `default` and RAM Budget `auto`.** If an older workflow saved `branch`, select `auto` in **Tela Add LoRA** to opt in. With stacked LoRAs, even one remaining `branch` adapter can keep the fused INT8 kernels disabled.

To investigate [Issue #9](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/9), we rendered a short ink-wash kitten clip on Windows V9 with an RTX 5080 16 GB and Tela v0.5.20 cu128. We used FL2VA Pruned INT8 ConvRot, Pika FL2VA at strength 1.0, `pika_6`, seed 77, 320 × 192, 22 frames and an `8gb` VRAM budget.

| Run | LoRA | Preload Codecs | RAM Budget | Node time | DiT time | Observations |
|---|---|---|---|---:|---:|---|
| 1 | `branch` | default | auto | 27.32 s | 17.8 s | Cold start, 11.85 GiB of file-backed weights |
| 2 | `auto → fold` | default | auto | 16.40 s | 4.3 s | Reconfigured in the same process, 0 GiB of file-backed weights |
| 3 | `auto → fold` | on | 56gb | 46.06 s | 14.9 s | Reconfigured, reported `heap_host_pageable` |
| 4 | `auto → fold` | on | 56gb | 12.79 s | 9.4 s | Changed prompt, reused engine, same warning |
| 5 | `auto → fold` | off | auto | 28.94 s | 4.4 s | Restored the original prompt and removed the custom RAM budget |
| 6 | `auto → fold` | default | auto | 7.73 s | 4.4 s | Restored defaults |

These runs were sequential. Loading, reconfiguration and cache hits affect node time. Run 2 also enabled `quant_norm` and `swiglu_quant`, so disk activity alone cannot explain the difference. Tela still controls file mapping on Windows. **Preloading can slow down a render.** Compare several prompts with each configuration and record startup and subsequent runs separately.

With the same seed, the kitten’s final pose differed slightly between `branch` and `fold`. In a separate comparison, `auto` and manual `fold` produced pixel-identical results across 22 frames. We also verified Ref2VA refinement with TaoMate and tested Pika + Character Swap together, FL2V Turbo and Ref2V Turbo. These results cover Windows only.

## Install on Windows

1. In the **Mie V9 launcher** or **ComfyUI Manager**, install from the Git URL [MieMieeeee/ComfyUI-Mie-Tela](https://github.com/MieMieeeee/ComfyUI-Mie-Tela.git). The manager runs the plugin’s install script. Depending on your Manager settings, it may run during the next ComfyUI startup.
2. The installer downloads and verifies the approved official Windows x64 package, currently **v0.6.1 (cu128)**. Installed runtimes are stored by version under `.runtime/`.
3. Start ComfyUI, add **Tela Check Runtime 🐑**, and click **Check Runtime**. The node checks the installed files and launches Tela to verify CUDA on the current ComfyUI server. If the runtime is missing, open **Update Tela** for download and installation options. When it reports **Runtime ready**, import an example workflow and select your models and references.

For a manual Git installation, clone the plugin into `ComfyUI/custom_nodes` and run `python install.py` from the plugin folder using ComfyUI’s Python. For a standard Windows portable layout, use the following command from the plugin folder.

```powershell
..\..\..\python_embeded\python.exe install.py
```

### If the automatic download is slow or fails

**GitHub mirror**　Set the environment variable `GITHUB_ENDPOINT` before you start ComfyUI, for example to `https://gh-proxy.com/https://github.com`. Tela and FFmpeg downloads then try this mirror first. If it fails or delivers a different file, the plugin starts again from GitHub. The ComfyUI log shows which server is used. ComfyUI-Manager reads the same variable, and a launcher may already set it. The address must start with `https://`. A mirror that is only slow is not skipped. To stop an **Update Tela** download, click **Cancel download**. **Install FFmpeg** and the first installation have no such button, so close the ComfyUI console window instead. Then start ComfyUI without the variable. You can also set an HTTP proxy with `HTTPS_PROXY`.

1. If Python reports a TLS error or the download stalls, end the current attempt and download `tela-windows-x86_64.zip` for a version supported by your installed plugin. The unsuffixed archive is the cu128 build; Tela also publishes it as `tela-windows-x86_64-cu128.zip`, and the plugin accepts either name. The Quark Drive mirror is updated with new Windows and Linux packages. [Tela v0.6.1 release](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1) · [Quark Drive offline packages](https://pan.quark.cn/s/bdd6b7526ce2)
2. Place the intact ZIP in the **plugin root**, next to `install.py`. Leave files from the failed attempt alone.
3. Restart ComfyUI. For a first offline installation, use **v0.6.1 cu128** with the exact filename above. Startup checks the archive against approved SHA-256 hashes and keeps an existing working managed installation. To upgrade or switch to cu134, use **Tela Check Runtime 🐑 → Update Tela**.

## Install on Linux

1. Install the plugin with **ComfyUI Manager** or clone it into `ComfyUI/custom_nodes`. For a manual installation, activate ComfyUI’s Python environment and run `python install.py` from the plugin directory.
2. A fresh installation downloads and verifies **Tela v0.6.1 (cu128)**. For offline installation, place the v0.6.1 `tela-linux-x86_64.tar.gz` (or `tela-linux-x86_64-cu128.tar.gz`) archive intact next to `install.py` and restart ComfyUI. Use the same offline steps if your Python environment reports a TLS certificate error. [Tela v0.6.1 official release](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1) · [Quark Drive offline packages](https://pan.quark.cn/s/bdd6b7526ce2)
3. Add **Tela Check Runtime 🐑** and click **Check Runtime** to verify CUDA before running a workflow.

### Use a local runtime

**Check Runtime** only checks the current environment. Open **Update Tela** to choose an installation method. Review the current and target versions before confirming. Select **Cancel** or let the 3-minute prompt expire to keep the current runtime. Selections stay on the server and are not shared with workflows.

- **Install / update** downloads the recommended version for your selected CUDA build. If the connection or download stalls, click **Cancel download** in the panel that started it. After cancellation, the server removes the partial download and keeps your current runtime. Retry or use **Import archive**. Cancellation is available until the download finishes and verification starts.

- **Import archive** uploads an official Windows x64 ZIP or Linux x86_64 TAR.GZ from your browser, including over LAN. Choose a [listed package](runtime_release.json) for the server OS. SHA-256 identifies the version and CUDA build. The plugin verifies the runtime before activating it. The original browser file is preserved. The startup installer still removes archives it consumes from the plugin folder after a successful install.
- **Choose tela.exe** on Windows or **Choose tela** on Linux uses an extracted or self-built runtime in place. Open ComfyUI via localhost on the server desktop. Choose a trusted `bin/tela.exe` or `bin/tela` and confirm. Keep the directory, libraries and assets in place. The plugin checks version, ABI, assets and CUDA. **Disconnect** restores automatic selection without deleting files.

For headless servers or Linux without Tk, set `TELA_EXECUTABLE` to the executable before starting ComfyUI. It takes precedence over the picker. Manage updates yourself while a manual runtime is selected.

**ARM64 and other architectures are experimental and manual only.** Windows and Linux builds must match a listed version and ABI, and the native library must match the Python process architecture. Automatic installation remains x86_64 only. ARM64 hardware has not been tested. On Windows, Tela 0.5.25, 0.5.26 and 0.6.1 use `tela.dll` for H3 and do not require `h3.dll`.

## Check and install FFmpeg

Install and import remain available on supported platforms if an existing tool fails to start. If Details reports an invalid `TELA_FFMPEG` or `TELA_FFPROBE` override, fix or unset it first. Probe results are briefly cached and refreshed when files change or installation finishes. Updates only clean up intact, unmodified older builds with a plugin installation record.

Open **Tela Check Runtime 🐑 → Check Runtime** to check `ffmpeg` and `ffprobe` individually. A check mark means the program starts. Details lists its path. Missing tools do not block workflows that can run without them. The `runtime_ready` output still describes the Tela engine. If a first or last frame fails with `ffprobe: CreateProcessW failed`, install both tools and keep `empty latent` for image-to-video generation.

When tools are missing on Windows or Linux x86_64, choose one of the following actions. Installation requires confirmation. No FFmpeg download runs at startup.

- **Install FFmpeg** downloads the pinned [FFmpeg-Builds release](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-11-30-12-45) on the ComfyUI server. Skip this if both tools work. If `GITHUB_ENDPOINT` is set, that [mirror](#if-the-automatic-download-is-slow-or-fails) is tried first.
- **Import FFmpeg…** uploads an original archive from your browser. Match the **ComfyUI server** platform ([Windows ZIP](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-win64-gpl-8.1.zip) · [Linux TAR.XZ](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-linux64-gpl-8.1.tar.xz)). Repacking changes the SHA-256 digest. Use **Update Tela** separately to install the Tela runtime.

Both paths verify SHA-256 and test both tools before installing under the plugin’s `.runtime/ffmpeg/` directory. The tools survive Tela version changes and leave the system PATH untouched. For manual setup, place both binaries in `.runtime/ffmpeg/bin/` and grant execute permission on Linux. The plugin checks absolute `TELA_FFMPEG` and `TELA_FFPROBE` overrides first, followed by the server PATH, the Tela executable directory and plugin-managed tools. Keep the standard filenames for older Tela builds. Restart ComfyUI after changing system environment variables manually.

If Windows blocks a directory move, the installer retries, then copies the files into a new directory and verifies each SHA-256 checksum. This applies to both FFmpeg and Tela. If access is still denied, check that the ComfyUI account can write and delete files there. You can also copy `ffmpeg.exe` and `ffprobe.exe` from the archive directly into the plugin’s `.runtime/ffmpeg/bin/` folder and click **Check Runtime**. For a read-only plugin folder, use a local directory, set the two overrides above and restart ComfyUI.

## Update Tela

The upstream runtime changed its license in Tela v0.5.2. See the terms for the version you run. [Tela v0.5.1 license](https://github.com/sfumato-ai/tela/blob/v0.5.1/LICENSE) · [Tela v0.5.8 BSL 1.1 license](https://github.com/sfumato-ai/tela/blob/v0.5.8/LICENSE)

On Windows and Linux, **Update Tela** lets you select a CUDA build and defaults to the active one. New installations start with cu128. To select cu134, the NVIDIA driver must report CUDA 13.0 or later (R580+). The plugin checks the driver before downloading and verifies that the new runtime can initialize CUDA before activating it. For an offline cu134 update, place the matching archive in the plugin root (`tela-windows-x86_64-cu134.zip` or `tela-linux-x86_64-cu134.tar.gz`), select cu134 and click **Install / update**. [Official Tela archives and driver requirements](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1)

Click **Update Tela** in **Tela Check Runtime 🐑**, or run `python install.py --update` from the plugin directory, to install the recommended release for your platform in the plugin manifest. Routine ComfyUI Manager updates keep the selected runtime while it remains approved. Switching runtime versions causes workflows to rerun and can change the result for a fixed seed.

Click **Restore Previous Version** if a workflow stops working after an update. The selection persists after restart, and **Update Tela** can activate the recommended version again. ComfyUI continues an update if you close the browser. Reopen the page and click **Check Runtime** to see the progress or active version.

If you already have the recommended archive, place it next to `install.py` and click **Update Tela**. The installer reuses the file when its SHA-256 matches the manifest. Archives outside the manifest stay in place. To manage Tela manually, extract an approved official package and set `TELA_EXECUTABLE` to its executable before starting ComfyUI.

### Which runtime does the sampler use?

**Check Runtime** shows the executable used for sampling. The plugin checks `TELA_EXECUTABLE` first, then the local picker selection. On x86_64 it next checks a shared installation, the managed `.runtime/` directory, the legacy local installation and finally `PATH`. Set `TELA_HOME` to a shared root or place `tela-runtime/` beside the model library. For example, an `active.json` containing `{"active":"v0.5.20"}` selects the `tela-v0.5.20/bin/` subdirectory.

Regular updates and rollback are unavailable for explicit and shared installations. Manage those versions at their source. The command-line installer only manages the plugin's own copy. Named Persona Packs are read from `TELA_MODELS/refmods/`, defaulting to `~/.tela/models/refmods/` when the variable is unset.

To reclaim disk space, close all ComfyUI instances using this plugin. In the plugin directory, run `python install.py --cleanup` to preview candidates. Review the list before running `python install.py --cleanup --apply`. Cleanup keeps the active and rollback versions and the newest installed version of each CUDA build. It removes only retired installations with matching records and extraction leftovers marked by the installer. Unrecognized folders stay in place.

### Windows validation

Windows V9 GPU tests on Tela v0.5.20 covered joint continuation and dynamic masks. With 39 history frames in a 141-frame canvas, joint continuation used one render and both latent prefixes matched the previous segment’s tails exactly.

Tela v0.5.19 passed Windows V9 GPU tests for FL2VA, Ref2VA, two-stage sampling, and first-stage live previews. Both Windows CUDA builds can be installed side by side and restored through **Restore Previous Version**.

On Linux x86_64, plugin v0.10.0 passed the AV Latent two-stage test on ComfyUI V9 with an RTX 3080 and Tela v0.5.8 (cu128). Ref2VA generated a 320 × 192 clip, and FL2VA refined the upscaled AV Latent at 480 × 288. Both clips had 22 frames at 24 fps, and their decoded 32 kHz PCM audio matched byte for byte.

**Check Runtime** reports the active executable, library, ABI, and CUDA status. Saved workflows keep their connections and values. On ABI 4, workflows with `vae_tileshare` enabled use standard INT8 decode.

The legacy **Tela Render 🐑** node and FL2VA first/last frame loading also require [FFmpeg and FFprobe](#check-and-install-ffmpeg).

### Linux GPU tests · RTX 3060 12 GB

Tested **Tela v0.5.20 cu128, H3 ABI 5** on native Linux x86_64 with ComfyUI V9 (0.44.2) and 24 GiB of system RAM. We selected local model paths and checked the exported MP4s for frame count, video and audio. The table lists the actual test sizes. Both Linux builds passed checksum, extraction, ABI and CLI checks under WSL2. The GPU results below cover cu128 only.

| Workflow | Settings | Output |
| --- | --- | --- |
| Three segments with audio and video continuation | Pika 6, three 90-frame segments, 39-frame overlap at each join | 384 × 224, 192 frames, 8 s |
| Audio-only and video-only continuation (separate runs) | Pika 6, three 56-frame segments, 22-frame overlap, Release After Run | 320 × 192, 124 frames, 5.167 s video and 5.142 s audio |
| Three segments with separate refinement | Same lengths and overlaps, `anchor` enabled, three TaoMate steps | 768 × 448, 192 frames, 8 s |
| Turbo native upscale | `3+1` starting at 384 × 224 | 768 × 448, 39 frames, 1.625 s |
| Turbo native upscale, larger canvas | `3+1` starting at 960 × 544 | 1920 × 1088, 141 frames, 5.875 s |
| Ref2VA frame pins | Two 39-frame segments with a three-frame overlap | 480 × 288, 75 frames, 3.125 s |

ComfyUI ran the **Turbo 3+1** example starting at 960 × 544 in about **7 min 15 s**. The highest reading for total GPU memory use was **11,399 MiB**, sampled every two seconds. These are results from one run. Speed and memory use vary by system.

Audio and video continuation took one render per first-pass segment. We exported the first pass from the same `anchor` cache used for refinement. The two soundtracks matched byte for byte after decoding to 32 kHz PCM. Both three-segment workflows used one INT8 ConvRot Video VAE file. Their default canvases are larger. To reproduce the smaller test, set the shared canvas to 384 × 224 and 90 frames. For separate refinement, also set all three upscale nodes to 768 × 448.

**Audio duration in short segments.** H3 uses 40 audio latent steps per second. At 24 fps, 56 frames span 93⅓ steps. Using 93 steps shortens the audio by about 8.3 ms per segment. Both 56-frame tests produced a soundtrack about 25 ms shorter than the video. For precise timing, choose segment lengths such as 39, 90 or 141 frames that fit both the H3 video grid and the 40 Hz audio grid. Try a 39-frame overlap when the segment is longer than 39 frames.

The test machine stored weights on local disk and used `H3_HOST_RAM_MB=18432` and `H3_HOST_PIN_LIMIT_MB=8192`. Tela may stream some weights from disk when system memory is tight. See [Model residency](#model-residency) if VRAM release repeatedly times out.

## Nodes

| Node | Use |
| --- | --- |
| **Tela Check Runtime 🐑** | Click **Check Runtime** to check the installed files, launch Tela, and verify CUDA. |
| **Tela H3 Image V2 🐑** | Connect Tela H3 Image Options and send the `IMAGE` output to **Save Image**. The original Tela Image node remains available. |
| **Tela Ideogram Image V2 🐑** | Connect Tela Ideogram Options to generate an image, edit one picture or combine several references. |
| **Tela Image Upscaler V2 🐑** | Connect Tela Upscaler Options to upscale `IMAGE` inputs with RelayVSR or SeedVR2. Batches run one image at a time. |
| **Tela Video Upscaler V2 🐑** | Connect Tela Upscaler Options and a full `VIDEO` clip, then send the output to **Save Video**. |
| **Tela Viggle Remake V2 🐑** | Choose Swap or Edit in Tela Viggle Options. Connect a source clip and a character picture or edited first frame. |
| **Tela FL2VA Sampler 🐑** | Text-to-video and keyframe generation. Connect an optional `First Frame` or `Last Frame`. |
| **Tela Ref2VA Sampler 🐑** | Multimodal reference-to-video. Connect ordered reference images, a guide video, and reference audio. |
| **Tela Create RefMod 🐑** | Save pictures, video frames and audio under `models/refmods/` or connect `options` directly to Ref2VA. |
| **Tela RefMod Options 🐑** | Inspect file contents and set strength and copies for each file. |
| **Tela Segment Sampler 🐑** | Returns video latent, audio, AV latent and the render call count. The output retains the overlap for trimming and decoding after assembly. |
| **Tela Continuation Settings 🐑** | Calculates both trims from the shared canvas. Controls continuation mode, history length and drift correction across segments. |
| **Tela Extend Settings 🐑** | Cuts an anchor from a VIDEO or IMAGE batch and passes it to the V2 samplers through `options`. Each chained node adds one anchor. |
| **Tela ControlNet Settings 🐑** | Passes a control VIDEO or IMAGE and an H3 ControlNet to the V2 samplers through `options`. |
| **Tela Add LoRA 🐑** | Selecting a file adds another row. Each row has its own strength (−10 to 10, default 1) and application mode. |

Both samplers support `empty latent` for generation and `input latent` for refinement. Connect the decoded `IMAGE` frames and `AUDIO` to **Create Video** at 24 fps, then connect it to **Save Video**. With VideoHelperSuite, set **Video Combine** to 24 fps and enable `save_output` to save to ComfyUI’s output folder. Use `video_latent` for upscaling or another sampling stage.

Select a model, a **Text Encoder**, a **Video VAE**, and an **Audio VAE**. For `input latent`, select a Video VAE that ComfyUI can load. The default VRAM budget is `auto`.

**INT8 TileShare** is available in `empty latent` mode on Tela v0.4.8 (ABI 2). It defaults to off. Enabling it changes how Tela processes neighboring tiles and may make tile boundaries visible. With an ABI 4 or 5 runtime, V2 reports the unsupported selection at sampling time. The original samplers use the standard INT8 decoder in this case.

**Force Single Pass** defaults to off. Enable it in `empty latent` mode to sample the entire clip in one window at the selected VRAM budget. If the render runs out of VRAM, raise the budget, reduce the resolution or frame count, or turn this option off to allow automatic windowing. The console logs report when Tela switches to windows and whether it used separate prompts.

## Connect references and LoRAs

- **LoRA**. Connect **Tela Add LoRA 🐑** to **Tela H3 Models** (V2) or the V1 sampler. Select another file in the last empty row to add it. Choose `none` to remove a row or set its strength to `0` to mute it without losing its settings. Existing chains still work. The node appends its rows in order after the incoming `stack`. Leave `lora_stack` empty to skip LoRAs. For `pika_6`, select the matching Pika FL2VA or Ref2VA adapter. This preset fixes the step count at 6 and denoise at 1.0.
- **LoRA application mode**. New nodes default to `auto`. For each stage, the plugin reads the base checkpoint’s Safetensors header and selects `fold` for recognized INT8 or BF16 models and `branch` for prequantized INT4, NVFP4 or unknown formats. It logs each automatic choice. This works for generation, refinement and still images. Saved manual choices stay unchanged. Select `ref` explicitly for reference-only adapters.
  - `fold` merges weights at load time. It can increase startup time but keeps [Tela’s fused INT8 kernels](https://github.com/sfumato-ai/tela/blob/v0.5.20/docs/cli.md#L592-L610) available. `branch` computes the LoRA separately during inference. The two modes can produce different results, so keep the original mode when reproducing a previous render.
- **Images**. FL2VA uses **First Frame** and **Last Frame** for the opening and closing frames. In Ref2VA, connect **Add Reference Picture** to reveal the next socket, up to **nine** images. Connected images are numbered from `<Picture 1>` onward.
- **Picture size and Prompt Only**. **Tela Ref2VA References V2** shows these controls for each connected picture and uses them in `empty latent` mode. Refinement passes and continued segments of **Tela Segment Sampler** keep **Prompt Only** but ignore **Size**. `auto` lets Tela fit the picture to the render area, `max` keeps up to 2048 px on the short edge, and `custom` sets the area in **Megapixels**. Neither `max` nor `custom` enlarges a picture. Larger references take longer to render. **Prompt Only** shows the picture to the text encoder only, so describe in the prompt what to take from it. It requires Tela v0.5.20 or newer.
- **Video and audio**. **Reference Video (Ref2VA)** takes a guide, referenced as `<Video 1>`. On **Tela Ref2VA References V2** it reveals sockets for more, up to 16 videos. They continue with `<Video 2>` in socket order, and empty sockets are skipped. Describe in the prompt what to take from each video, such as the woman of `<Video 1>` on the street of `<Video 2>`. With the numbers alone, the result may only repeat one of them. Every further video takes additional time, more so in `input latent` mode, where ComfyUI reads large videos at a larger size than Tela. During refinement and continuation replay, ComfyUI reads frames from multiple file-backed guides on demand. **Include** reads their soundtracks first, which can take extra time. Upstream `IMAGE` batches and in-memory videos still occupy RAM. The two-video example sets **Video Megapixels** to 0.23 MP per guide to reduce the amount of data to encode. The sampler reads the frame rate from each `VIDEO` input and converts the guide to 24 fps. For VideoHelperSuite `IMAGE` batches, set **force_rate** to 24 when loading footage at another frame rate. **Reference Audio (Ref2VA)** requires a picture or guide video. Connect the first clip to reveal sockets for more: up to 16 standalone references on **Tela Ref2VA References V2**, up to three on the original sampler and **Tela Ref2VA References**. In `empty latent` mode, two or more clips need a Tela ABI 5 runtime.
- **Video Audio**. On **Tela Ref2VA References V2**, **Ignore** always starts standalone voices at `<Audio 1>`. **Include** counts an existing audio track as `<Audio 1>` and starts voices at `<Audio 2>`. With no audio track or an `IMAGE` batch, voices still start at `<Audio 1>`. With several videos, each one that has an audio track takes the next number in video order, and the voices follow. To leave out the sound of one video, connect its frames as an `IMAGE` batch at 24 fps. **Reference Audio** labels count connected clips only. To keep the original soundtrack in the output, connect **Get Video Components → audio** to **Keep Audio**.
- **Video Megapixels**. Under Advanced on **Tela Ref2VA References V2**, this sets the pixel area at which the model reads all reference videos. 1 MP is 1024 × 1024 pixels, and the model reads at most about 1 MP per video. In `empty latent` mode, Tela scales every video to this area, smaller ones too. 0 means 0.23. In `input latent` mode, larger videos shrink to this area before ComfyUI encodes them, and smaller ones keep their size. 0 leaves the size to ComfyUI, with a short edge of up to 768 pixels. A 1080p video, for example, is read at 1344 × 768 with 0 and at 640 × 384 with 0.23.
- **Legacy references**. On the original sampler and **Tela Ref2VA References**, one voice replaces the guide soundtrack. Two or three voices follow it when present.
- **Several voices**. With two or more voice clips, the model does not reliably give a character the voice that the prompt names. In our tests with Tela v0.5.25, four people with four clips kept voices that fit their looks, whichever clip the prompt named. A single clip usually brought the speaker's pitch close to its own. It did not when the two were far apart, for example with a bass voice for a young woman. If one voice matters most, connect only that clip.
- **Ref2VA frame locks**. Connect **First Frame (Ref2VA)** or **Last Frame (Ref2VA)** on the original sampler, or **First Frame** and **Last Frame** on **Tela Ref2VA References** for V2. In `empty latent` mode, Tela pins the supplied endpoints after the ordinary reference pictures. The nine-picture limit applies to ordinary references, and their `<Picture 1>` onward numbering stays the same. You can also connect a guide video or select an existing **Persona Pack** by name or path. First-pass frame locks require Tela v0.5.1 or newer. Use v0.5.8 or newer to combine them with ordinary reference pictures in the first pass. In `input latent` mode, ComfyUI adds the endpoints as H3 guides alongside the ordinary references. **Persona Pack** applies only to first-pass generation with frame locks.
- **Keep Audio**. In `empty latent` mode, both FL2VA and Ref2VA use this socket for a fixed soundtrack. Disconnect it to generate audio from multiple standalone references. In `input latent` mode, both samplers ignore this socket.
- **Audio Mode**. On the V2 samplers in `empty latent` mode, `auto` is `forced` with Keep Audio and `generate` without it. `none` returns silence and ignores all audio references. With Keep Audio connected, `generate` and `none` stop with an error. `forced` uses Keep Audio, one Reference Audio clip or, with only one guide video, its included soundtrack as the output track. With an H3 Canvas, connect the clip's sound to Keep Audio.
- **Lock Start (s) and Lock End (s)**. On **Tela FL2VA References** and **Tela Ref2VA References V2**, Tela keeps this part of the fixed soundtrack and generates the rest. The whole track stays a reference, so the new sound can be close to the original. Leave both at `0` to keep the whole track. An end of `0` alone means the end of the clip. Requires Tela v0.5.19 or newer. Together with **Tela Native Upscale Settings** or **Tela RefVSR Settings**, Tela v0.5.26 or later. An independent input latent pass ignores both times. Leave both at `0` for continuation with audio history.

The original sampler and **Tela Ref2VA References** accept one guide video, and so does Tela v0.4.8. Tela v0.4.8 and v0.5.1 support one standalone reference clip through the plugin.

## H3 video model configurations

Start with **Best value** for native generation or upscaling. Choose **Recommended** to reuse one encoder across generation, independent refinement and continuation. Pick **FL2VA** for text or first/last frames and **Ref2VA** for picture, video or voice references. Download only the checkpoints your workflow uses.

| Configuration | Video checkpoint | H3 text encoder | Disk space with both VAEs | Best for |
| --- | --- | --- | ---: | --- |
| **Ultra-compact (experimental)** | Sfumato INT4 | Qwen3-VL-2B-Instruct BF16 + [Plato Key (2B Ridge)](#using-a-smaller-qwen3-vl-encoder) | **~19.9 GB** | For previews without scripted dialogue. The 2B encoder missed both Mandarin and English lines in our White Cat test with an INT8 checkpoint. We have not tested this 2B pairing with an INT4 checkpoint. |
| Minimum | Sfumato INT4 | 32B INT4 | ~30.3 GB | Smallest download with a 32B encoder for native generation and upscaling. |
| **Best value** | Pruned INT8 ConvRot | 32B INT4 | **~39.5 GB** | The example checkpoint for native generation with scripted dialogue and Pika 4+2. |
| **Recommended** | Pruned INT8 ConvRot | 32B INT8 ConvRot | **~51.9 GB** | One encoder for native generation, independent refinement and Segment continuation. |
| Compact Replay | Sfumato INT4 | 32B INT8 ConvRot | ~42.7 GB | Keep a ComfyUI-compatible encoder and save space on the checkpoint. Use `branch` LoRAs with the 4-bit checkpoint. |

All five use the **full INT8 ConvRot Video VAE and FP32 Audio VAE**. Select the 2B Ridge key only for Ultra-compact. Leave Plato Key at `none` for the other four configurations.

Each estimate includes one checkpoint, one encoder, a 3.17 GB Video VAE and a 0.61 GB Audio VAE. The Ultra-compact total includes the 2B encoder (~4.26 GB) and projection file (~42 MB). LoRAs, upscalers and the runtime are extra. **Disk size does not predict minimum VRAM.**

**Independent refinement and continuation.** Tela reads the Sfumato 32B INT4 encoder directly. Independent refinement (`input latent`) and continuations that use Replay rely on ComfyUI for encoding. Our V9 installation could not identify this INT4 encoder. With Minimum or Best value, keep the checkpoint and switch only the Replay encoder to 32B INT8 ConvRot.

[Model folders](#model-files) · [Other formats and compatibility](#choosing-weight-formats) · [Experimental small encoders](#using-a-smaller-qwen3-vl-encoder) · [Back to top](#comfyui-mie-tela)

## Model files

The nodes use ComfyUI’s model folders and any extra folders defined in `extra_model_paths.yaml`.

Both samplers let you select registered weights under **Text Encoder**, **Video VAE**, and **Audio VAE** using the recommended filenames below. In `input latent` mode, ComfyUI encodes references and decodes output frames. The two-stage example uses the same INT8 ConvRot Video VAE for both passes. If ComfyUI fails to load it during refinement, select `minimax_h3_video_vae_fp16.safetensors` in the second sampler. A separate **VAE Decode** node uses the VAE connected to it.

| ComfyUI folder | File |
| --- | --- |
| `diffusion_models` | For INT8, use `minimax_h3_fl2va_pruned_int8_convrot.safetensors` or `minimax_h3_ref2va_pruned_int8_convrot.safetensors`. For [Sfumato INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4), use `tela-minimax-h3-fl2va-int4.safetensors` or `tela-minimax-h3-ref2va-int4.safetensors`. |
| `text_encoders` | [32B INT8](https://huggingface.co/Comfy-Org/MiniMax-H3/tree/main/text_encoders) uses `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`. [32B INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) uses `tela-qwen3vl_32b_minimax_h3_int4.safetensors`. |
| `vae` | `minimax_h3_video_vae_int8_convrot.safetensors` and `minimax_h3_audio_vae_fp32.safetensors`. |
| `loras` | Match Pika to FL2VA or Ref2VA. The three-segment examples use Pika FL2VA, with TaoMate for separate refinement. For native upscaling, start with Pika FL2VA (4+2). The Turbo 3+1 example uses FL2VA Turbo 8. |
| `latent_upscale_models` | `minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors` for the two-stage workflow. |
| `model_patches` | `minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors` for Tela ControlNet Settings. |

### Using a smaller Qwen3-VL encoder

**Experimental. Best for scenes without scripted dialogue.** In our White Cat Cinema Ref2VA test, both 32B INT8 and 32B INT4 reproduced the Mandarin and English lines correctly. With Tela Ridge projections, the 2B, 4B and 8B encoders all missed the Mandarin line and produced omissions, wrong words or unintelligible sounds in English. The 8B errors persisted with a second seed. These observations apply to the tested references and prompts.

The [Plato Key example](example_workflows/Tela%20FL2VA%20Plato%20Key%20V2.json) pairs a smaller encoder with a projection that maps its output to the 5120 dimensions H3 expects. Keep your main checkpoint and VAEs. Changing encoders can change the result at the same prompt and seed.

1. Place `model.safetensors` from [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct/tree/main) in `models/text_encoders/Qwen3-VL-2B-Instruct/`.
2. Download `qwen3vl_2b_to_h3_32b_ridge.safetensors` from [Tela's projection files](https://huggingface.co/datasets/sfumato-ai/tela-showcase/tree/main/plato-keys/keys) into `models/plato_keys/`. Shared model libraries can place `plato_keys` alongside `text_encoders`.
3. Refresh the model list and select the matching **Text Encoder** and **Plato Key** in **Tela H3 Models** or **Tela H3 Image Options**. For single-file 4B or 8B encoders use the corresponding 4B or 8B key. Switch back to `none` for 32B.

To reproduce the small-encoder refinement example, select the unquantized, single-file **Qwen3-VL-2B-Instruct** and its **2B Ridge** key in both stages. You can also choose each stage's pair independently. For a 32B stage, leave its key at `none`.

- **Native generation** uses Tela v0.5.25 or newer for FL2VA, Ref2VA, native upscaling, RefVSR Video, H3 Image V2 and the first segment. Tela loads the key and encoder.
- **Replay** uses ComfyUI's H3 tokenizer and vision encoder. The plugin projects the last hidden states once, before building the request. Picture and video tokens use the key's vision projection when present. Audio references keep their numbered labels. Replay accepts unquantized single-file Qwen3-VL donors (2B, 4B or 8B). Tela-specific quantized donors such as INT8 ConvRot only work on the native path. An incompatible pair stops the job without switching to 32B.

Verified FL2VA on Windows V9 with an RTX 5080 and Tela v0.5.25 cu128 using the official single-file 2B model, `qwen3vl_4b_int8_convrot.safetensors` and `qwen3vl_8b_int8_convrot.safetensors`, each with its matching Ridge projection. The selectors use single files. Hugging Face shard directories were not tested.

On the same machine, **2B BF16 + Ridge** completed independent 2× refinement, Ref2VA Replay with a picture, video and voice sample, and two-segment audio/video continuation with 39 frames of history. The 4B and 8B Replay paths and Procrustes weights have not been GPU-tested.

**Implementation credits.** The Replay adapter uses [ComfyUI's MiniMax H3 encoder](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/text_encoders/minimax.py). We followed [Tela's Plato Key implementation](https://github.com/sfumato-ai/tela/blob/v0.5.25/native/src/models/common/plato_key.cpp) for Ridge and Procrustes layouts, vision routing, contrast and the first-token sink, and [Tela's Qwen3-VL path](https://github.com/sfumato-ai/tela/blob/v0.5.25/native/src/models/qwen3vl/qwen3vl.cpp#L2110-L2127) for the pre-normalization hidden states. We also consulted [ComfyUI-PlatoKeys](https://github.com/Nynxz/ComfyUI-PlatoKeys), [ComfyUI-H3-Text-Encoders](https://github.com/alisson-anjos/ComfyUI-H3-Text-Encoders) and [ComfyUI-ClipProj](https://github.com/nicolab28/ComfyUI-ClipProj). No additional custom nodes are required for projection.

### Choosing weight formats

The per-file sizes and format limits below come from the **Tela v0.5.20** compatibility tests. Sizes are approximate decimal GB. See [H3 video model configurations](#h3-video-model-configurations) for complete sets.

| Component | Smallest option | Recommended | Other formats and limits |
| --- | --- | --- | --- |
| FL2VA / Ref2VA checkpoint | Sfumato INT4, ~11.8 | Pruned INT8 ConvRot, 20.97 | Compatible H3 BF16 and Blackwell NVFP4 (~12.83) are also supported. |
| H3 Image checkpoint | Sfumato INT4, ~11.79 | Pruned INT8 ConvRot, 20.98 | Use image-specific weights. BF16 and Blackwell NVFP4 (~12.84) are also available. |
| H3 Qwen3-VL 32B text encoder | INT4/W4A8, 14.73 | INT8 ConvRot, 27.14 | Compatible BF16 and NVFP4/AWQ (15.69) are supported. Prefer Blackwell for NVFP4. |
| Video VAE | Full INT8 ConvRot, 2.81 / 3.17 | Same | FP16 (5.21) is an alternative. Decoder-only files cannot encode references. |
| Audio VAE | Official FP32, 0.61 | Same | No verified 8-bit or 4-bit replacement. |
| 2D image VAE | FP16, ~1.17 | MiniMax H3 Image FP16 | Tela also supports [Ostris FP16](https://huggingface.co/ostris/ostris_h3_image_vae). |

On Blackwell, an NVFP4 checkpoint and an NVFP4 AWQ encoder take about 32.3 GB including both VAEs.

- For 4-bit models, choose complete Tela-compatible [Sfumato INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) or [NVFP4](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4) checkpoints. Tela detects the format automatically. INT4 defaults to W4A8. NVFP4 checkpoints require sm_120 / sm_121. Use `branch` LoRAs on prequantized checkpoints. Neither `fold` nor pi-H3 DWD overlays work on them. A matching bit depth alone does not establish compatibility.
- **For independent refinement or segment continuation**, keep the INT8 ConvRot text encoder. On Windows V9 with an RTX 5080, Sfumato INT4 checkpoints with this encoder passed Pika 6 generation, 39-frame audio/video continuation and TaoMate refinement for both FL2VA and Ref2VA.
- **An INT4 checkpoint and INT4 encoder** worked together for both first passes, FL2VA native 3+1 upscale and H3 image editing. ComfyUI loads the encoder for independent refinement and replay-based continuation. Our V9 build misidentified the Sfumato INT4 encoder as Mistral. If you see `json.loads(None)`, switch the encoder to INT8 and keep the INT4 checkpoint.
- **Check the 4-bit layout.** Tela rejected the ComfyUI Pruned NVFP4 and W4A8 Mixed video checkpoints we tested. On the RTX 5080, the [Comfy-Org NVFP4 AWQ text encoder](https://huggingface.co/Comfy-Org/MiniMax-H3/tree/main/text_encoders) with Sfumato INT4 checkpoints passed both video first passes, audio/video continuation, independent refinement and image editing.
- On the RTX 5080, the [Sfumato FL2VA NVFP4 checkpoint](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4) and NVFP4 AWQ encoder also passed Pika 6 generation, audio/video continuation and independent refinement. We did not test NVFP4 Ref2VA or Image checkpoints.
- The 2.81 GB and 3.17 GB full INT8 video VAEs share a filename. Choose one. Both passed image editing, native upscale, Ref2VA continuation and independent refinement. Size estimates above use the 3.17 GB file. The upstream video VAE `int4` setting controls decoder computation. **Video Decoder Precision** on Tela Tuning Settings selects it and requires no separate INT4 VAE. See the [Tela weight guide](https://github.com/sfumato-ai/tela/blob/v0.5.20/README.md) and [CLI options](https://github.com/sfumato-ai/tela/blob/v0.5.20/docs/cli.md).

## Example workflows

Start with the V2 examples. One V1 starter workflow remains for each of FL2VA and Ref2VA. Saved V1 workflows still work. All **Tela Add LoRA** nodes in the examples use `auto`. To reproduce an earlier example, set **Apply Mode** back to `branch` on the corresponding LoRAs.

### Tela v0.5.20 · Bakery courier

Both three-segment examples use one **H3 INT8 ConvRot Video VAE** file. The model settings pass its path to Tela. On the right, `VAELoader` opens the same file for ComfyUI to decode the joined video latent. If you change the filename, update both passes and the loader. Older ComfyUI builds that cannot read the quantized VAE can use FP16 for decoding. The 3D-Conv upscaler is a separate model.

Both three-segment examples pair the Pika FL2VA LoRA with `pika_6` for the first pass (six steps, denoise 1). Use `off` or `anchor` for drift control. To try `dynamic` or `dynamic_anchor`, select an Euler-compatible LoRA and switch all three first-pass samplers to Euler.

Each 124-frame segment spans 37 video latent time steps. B and C each skip 12 steps for the 39-frame overlap and append the remaining 25 steps (85 frames). At 24 fps, each audio trim skips 1.625 seconds and keeps about 3.542 seconds. The settings node on the left calculates both trims.

- [Three-segment continuation](example_workflows/Tela%20Segment%20Continuation.json) defaults to `audio_video`. Change **Tela Continuation Settings** once for both B and C. Use `video_only` to continue motion or `audio_only` to continue sound with fresh pictures and no drift controls. Three 124-frame segments with 39-frame overlaps yield 294 frames (12.25 s). Video and audio trims follow the overlap.
- [Three segments with separate refinement](example_workflows/Tela%20Segment%20Two%20Stage.json) starts with `anchor`. The three-step TaoMate pass keeps each segment’s original audio. All three upscale nodes automatically double the width and height selected in **Video Settings**.
- [Pika 4+2 native upscaling](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json) connects **Tela Native Upscale Settings** to the V2 sampler’s `options`. Select `M+N` to set the step counts before and after upscaling. Mode `denoise` completes the sampler’s full schedule before refining at `refine_denoise`. Set `off` to render at the original size. Use `empty latent` and leave the sampler’s denoise at 1. Both stages share the model and LoRAs.

Both upscale examples need H3 3D-Conv weights under `models/latent_upscale_models`. Use separate refinement to reuse a saved AV latent or switch models between passes.

**What controls the native step count?** The [Pika native upscale workflow](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json) uses [LMS FP16](https://huggingface.co/Alissonerdx/Minimax-H3-ComfyUI/blob/main/docs/latent-upscaler.md). Put the weights in `models/latent_upscale_models` or select another compatible H3 3D-Conv upscaler. Connect a separate acceleration LoRA matching the FL2VA or Ref2VA checkpoint.

- `M+N` splits one schedule. Run `low_res_steps`, upscale the latent, then run `high_res_steps`. Both counts must be positive integers. Their sum replaces the sampler's steps, up to 100. For older workflows using the removed `2+1` or `3+1` presets, select `M+N` and enter 2 and 1 or 3 and 1 respectively.
- For `pika_6`, keep the default scheduler and choose six steps in total, such as 4+2 or 5+1. For a custom `SIGMAS` input with Euler or another compatible sampler, provide M+N+1 values ending at zero.
- The advanced `split_sigma` setting defaults to 0, preserving the schedule. A manual value changes the transition and rebuilds the remaining schedule. Leave it at 0 for Pika or custom sigmas.
- [Stage 2 Spark Warmup](example_workflows/Tela%20Native%20Upscale%20Stage%202%20Spark%20V2.json) applies to native upscaling and RefVSR on Tela v0.6.1. Choose `default` to let Tela decide, or `Custom` for a ratio from 0 (skip warmup) to 1 (warm up for the entire second pass). The first pass keeps the global setting.
- `upscale_only` finishes sampling and upscales without further sampling. `denoise` adds refinement after the full schedule and upscale. `off` disables upscaling.
- `same_size` (Tela v0.5.26 or later) refines after the full schedule at the current size and needs no upscaler file. For `denoise` and `same_size`, `refine_steps` above 0 resamples the refine pass with that many steps, and `refine_sampler` picks its solver. `refine_sampler` also applies to the high-resolution steps of `M+N`. Older runtimes reject these controls with an upgrade hint.

**Images.** In **Tela H3 Image Options**, choose the H3 Image diffusion model, the Qwen3-VL text encoder and the H3 2D Image VAE. The example uses `minimax_h3_image_pruned_int8_convrot.safetensors`, `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` and `minimax_h3_image_vae_fp16.safetensors`. It renders at 2048 × 2048 with an `8gb` VRAM budget and Auto steps. [Tela H3 Image workflow](example_workflows/Tela%20H3%20Image.json)

**[Image editing workflow](example_workflows/Tela%20H3%20Image%20Edit.json)** also needs a full H3 video VAE to encode references. In **Tela H3 Image Options**, set **Video VAE** directly below **Image VAE** to INT8 ConvRot or FP16. Keep the 2D **Image VAE** for decoding. Text-only generation ignores Video VAE. Older workflows default to `auto`, which uses Tela's own model lookup. Select the file explicitly for custom folders or renamed files.

In **Load Image** on the left, upload the blue teapot from [H3 Image Spectral V2](example_workflows/Tela%20H3%20Image%20Spectral%20V2.json) or choose your own photo. Match its aspect ratio using multiples of 32 for both dimensions. The example uses 2048 × 2048 and a fixed seed of 314159.

> In `<Picture 1>`, change the teapot from blue to bright red. Keep everything else unchanged.

For your own image, describe the object, the change and what to preserve. The node numbers up to nine pictures in connected socket order. It regenerates the entire image using the reference, so details outside the requested edit can also change.

[![The loaded blue teapot, Tela Image edit prompt and red teapot result in ComfyUI](assets/tela-h3-image-edit.png)](assets/tela-h3-image-edit.png)

### Video sampling examples

| Workflow | What it demonstrates |
| --- | --- |
| [FL2VA generation V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) | Generate and save a clip from text. Connect a first or last frame if needed. |
| [FL2VA Plato Key V2](example_workflows/Tela%20FL2VA%20Plato%20Key%20V2.json) | Generate video with Qwen3-VL 2B, its matching Plato Key and Pika in six steps. |
| [H3 Plato Key Two Stage V2](example_workflows/Tela%20H3%20Plato%20Key%20Two%20Stage%20V2.json) | Use the same unquantized 2B donor and Ridge key for Ref2VA generation and independent FL2VA refinement. |
| [FL2VA live preview and VRAM budget V2](example_workflows/Tela%20FL2VA%20Preview%20and%20VRAM%20Budget%20V2.json) | Try the custom budget of 7230 MB. Set **Preview Frames** above 1 for an animated preview. |
| [Ref2VA multimodal references V2](example_workflows/Tela%20Ref2VA%20Sampler%20V2.json) | Stack Pika and a character swap LoRA in one node. Connect two images, a guide video and a soundtrack through **Keep Audio**. |
| [Ref2VA Video Audio V2](example_workflows/Tela%20Ref2VA%20Video%20Audio%20V2.json) | Pair a guide video with a voice clip. Switch between frames alone and frames with the guide soundtrack. |
| [Ref2VA Picture Settings V2](example_workflows/Tela%20Ref2VA%20Picture%20Settings%20V2.json) | Give three reference pictures different settings: Size `max` for a person, 0.5 MP for the place, Prompt Only for the light. Requires Tela v0.5.20 or newer. |
| [Ref2VA with two reference videos V2](example_workflows/Tela%20Ref2VA%20Two%20Reference%20Videos%20V2.json) | Take the person from one video and the place from another. |
| [Ref2VA with three audio references V2](example_workflows/Tela%20Ref2VA%20Three%20Audio%20References%20and%20Sampler%20Override%20V2.json) | Use `res_multistep`, custom SIGMAS and the matching Ref2V four-step LoRA. |
| [Extend V2](example_workflows/Tela%20Extend%20V2.json) | Continue a loaded clip. Its last 39 frames open a 124-frame FL2VA render. Requires Tela v0.5.22 or newer. |
| [ControlNet V2](example_workflows/Tela%20ControlNet%20V2.json) | Guide a 124-frame FL2VA render with a depth or pose clip. Requires Tela v0.5.20 or newer. |
| [Ref2VA with four voices V2](example_workflows/Tela%20Ref2VA%20Four%20Voices%20V2.json) | Pair a guide video with four voice clips and give each character one line of dialogue. See the limits under [Several voices](#connect-references-and-loras). |
| [H3 two-stage upscaling V2](example_workflows/Tela%20H3%20Two%20Stage%20V2.json) | Run Pika Ref2VA, upscale the AV Latent with the H3 3D upscaler and refine with TaoMate FL2VA. The final video keeps the first-pass audio. |
| [Ref2VA first and last frames with two-stage upscaling V2](example_workflows/Tela%20Ref2VA%20First%20and%20Last%20Frames%20Two%20Stage%20V2.json) | Use two picture references in both passes and lock the first and last frames in Stage 1. The first and last frame crops follow the canvas. Upscale the AV Latent from 544 × 960 to 1088 × 1920 before refinement, keeping the first-pass audio. Requires Tela v0.5.8 or newer. |

After importing, select the model files and reference media available on your machine. For a new video size, use dimensions divisible by 32 and a frame count of `17 × n + 5`.

### Two-stage wiring

1. **Stage 1.** Connect **Empty MiniMax H3 AV Latent** to **Tela Ref2VA Sampler V2 🐑** and select `empty latent`. The example uses `pika_6`, denoise 1.0, and an external Pika LoRA.
2. **Stage 2.** Connect the first sampler's **AV Latent** through **MiniMax H3 Latent Upscale With Model** to **Tela FL2VA Sampler V2 🐑** with `input latent`. The upscaler carries the audio latent through, and Stage 2 keeps it fixed while refining the picture. The example uses Euler with 3 steps, denoise 0.2, and an external TaoMate LoRA. In **Create Video**, connect the Stage 2 images and the first sampler's original **AUDIO** output.

The first-and-last-frame example uses **Ref2VA** for both passes. Replace the two endpoint images and the two reference pictures. Leave the first and last frame inputs disconnected in Stage 2 for a smoother transition between the endpoints and adjacent frames. In V2, use a separate **Tela Ref2VA References** node for each pass.

## FAQ

**Which models should I download first?**

Choose [one H3 video configuration](#h3-video-model-configurations). For text-to-video, start with one FL2VA checkpoint, a text encoder and both VAEs. The default `pika_6` example also needs the matching Pika FL2VA LoRA. Add a latent upscaler when you want to upscale.

**Why does a five-second clip have 124 frames?**

H3 video lengths follow `5 + 17 × n`. At 24 fps, five seconds gives 120 frames. The [starter workflows](#which-workflow-should-i-start-with) round up to 124 frames, about 5.17 seconds.

**Should I use native upscaling or independent refinement?**

Try native Pika 4+2 when both stages share a checkpoint and LoRA. Choose [independent refinement](#two-stage-wiring) to switch models or LoRAs or reuse a saved first-pass latent. If `input latent` gives a tokenizer error with the Sfumato 32B INT4 encoder, switch to 32B INT8 ConvRot.

**Why does the character speak but miss the scripted line?**

If you use [Plato Key](#using-a-smaller-qwen3-vl-encoder), try H3 32B with the key set to `none`. If the voice belongs to the wrong character, check `Video Audio`. With `Include`, a video audio track takes `<Audio 1>` even if silent. The first standalone voice moves to `<Audio 2>`, and one further for each additional video with an audio track.

**Why did the Tela version stay the same after updating the plugin?**

Plugin updates keep your current runtime. Open **Tela Check Runtime → Update Tela** and confirm the target version. For an external runtime, [check the active path](#which-runtime-does-the-sampler-use) first.

**Why is ffprobe missing when the status says Runtime ready?**

Open **Check Runtime** and check `ffmpeg` and `ffprobe` separately. [Install the missing tools](#check-and-install-ffmpeg) and keep `empty latent` selected for image-to-video.

[Back to top](#comfyui-mie-tela)

## Development checks

Run `python -m unittest discover -s tests -v` from the plugin root.
Run `node tests/test_workflows.mjs` to check example links, V1 widget migration and image model paths.

For browser checks, start an isolated ComfyUI instance with this plugin. Replace the URL below with its address.

```shell
python -m pip install playwright
python -m playwright install chromium
python tests/check_media_workflows.py http://127.0.0.1:18774
```

The script loads, saves and reloads current and 0.21.0 Viggle and Ideogram templates, checking links and API inputs without submitting a render. It tries Playwright Chromium first, then system Chrome. If Git history lacks commit `5799ce9`, pass the 0.21.0 `example_workflows` directory after the URL.
