# ComfyUI-Mie-Tela

<img align="right" src="assets/icon.png" alt="ComfyUI-Mie-Tela 图标" width="96">

[Tela 官方项目](https://github.com/sfumato-ai/tela) · [Tela v0.6.1 发布页](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1)

**插件版本 0.28.0** · 2026-12-26

[English](README.md) | [简体中文](README_CN.md)

**快速导航**　[视频教程](#视频教程) · [功能介绍](#核心功能) · [效果展示](#实测作品) · [模型配置](#h3-视频模型配置) · [工作流入门](#从哪份工作流开始) · [更新历史](#更新历史) · [常见问题](#常见问题)

**安装与更新**　[Windows](#windows-安装) · [Linux](#linux-安装) · [FFmpeg](#检查和安装-ffmpeg) · [更新 Tela](#更新-tela) · [模型文件位置](#模型文件)

**进阶用法**　[采样设置](#采样设置) · [频谱追踪实测](#spectral-实测效果) · [RefMod](#制作和复用-refmod) · [分段续接](#从上一段的视频-latent-续写) · [两阶段接线](#两阶段接线) · [多模型与独立超分](#更多模型与独立超分)

## 插件实现了什么

在 ComfyUI 中使用 Tela 官方运行时生成有声视频、编辑图片、替换视频角色，或放大已有图片和视频。

**Windows 和 Linux 推荐 [Tela v0.6.1](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1)**（默认 cu128，可选 cu134）。新安装和 **Update Tela** 均使用这个推荐版本。更新插件会保留已安装的运行时。

**已有用户**可以在 **Tela Check Runtime → Update Tela** 升级。v0.5.26 仍可手动安装，部分 32 GB 机器使用该版时曾在采样结束后遇到[系统内存检查失败](https://github.com/sfumato-ai/tela/issues/497)。v0.6.1 已在 Windows 和 WSL2（45.84 GiB 内存）上用默认 One Shot 完成 498 帧原生放大，未验证 32 GB 实机。需要复现旧结果时可继续使用原运行时。[支持版本](runtime_release.json)

## 视频教程

| 期数 | 主要内容 | 哔哩哔哩 | YouTube |
|:---:|---|---|---|
| 1 | 安装插件，用 MiniMax H3 生成视频，了解低显存设置 | [中文](https://www.bilibili.com/video/BV1CDCgzcEHv/) | [中文](https://www.youtube.com/watch?v=C1kYB9bPqlE) · [英文](https://www.youtube.com/watch?v=NV93OD3LEsg) |
| 2 | 多音频参考、实时预览与显存预算 | [中文](https://www.bilibili.com/video/BV1tJCFzrEoU/) | [中文](https://www.youtube.com/watch?v=8KVbnMqsgRg) · [英文](https://www.youtube.com/watch?v=CyyQUMOqUro) |
| 3 | 原生放大、视频续接、模型常驻与 H3 Image | [中文](https://www.bilibili.com/video/BV16wUAzEEkV/) | [中文](https://www.youtube.com/watch?v=EVbWjGI65pE) · [英文](https://www.youtube.com/watch?v=pDAgbCgXZ3w) |
| 4 | RefMod、Latent 存取、Plato Key、Viggle 换角、Ideogram 4.6 与视频超分 | [中文](https://www.bilibili.com/video/BV1VJUUzeEUK/) | [中文](https://www.youtube.com/watch?v=IkqoDBMAZIE) |

## 更新历史

### 0.28.0 更新 · Tela v0.6.1、二阶段 Spark 预热与视频历史加噪

更新插件并重启 ComfyUI，已有安装会保留当前运行时。要使用新增的预热和加噪选项，请通过 **Tela Check Runtime → Update Tela** 升级至 v0.6.1。

- **Tela v0.6.1** 支持单独设置原生放大和 RefVSR 的[二阶段 Spark 预热](example_workflows/Tela%20Native%20Upscale%20Stage%202%20Spark%20V2.json)。在高级选项里选择 Custom 即可覆盖全局比例，0 表示二阶段不预热。两个比例都未指定时，新版对 M+N（含 Pika 4+2）默认跳过二阶段预热。需要复现旧设置时请保留之前的运行时。
- **[Prefix Noise 视频历史加噪](example_workflows/Tela%20Prefix%20Noise%20V2.json)** 可在 H3 续接时扰动历史画面输入，也支持带遮罩的回放采样。重叠长度和音频遮罩保持原样。示例用 0.05，设为 0 关闭。在插件支持的版本中，这两项新设置需要 Tela v0.6.1。旧工作流不下发这两个参数。

- **[Tela Runtime Settings](#主机内存与性能提示) 新增 One Shot**。长视频或原生放大时系统内存紧张，可以选 `on`，让 Tela 在编码完成后释放 H3 文本编码器。旧工作流沿用运行时默认行为。

- **修复手机竖拍视频画面错乱**。这类视频通常横着存储，另带 90° 或 270° 的旋转标记。**Viggle Remake**、**RefVSR Video**、**Video Upscaler**、**Create RefMod**、**H3 Canvas** 和旧版 **Tela Render** 现在会把转正的无损临时副本交给 Tela。副本包含整段视频，1080p、30 fps 每分钟约占 1–4 GB，较长的视频建议先剪短。旧版本用这类视频做的 RefMod 需要重新制作。
- **H3 Canvas** 和 **Tela Face Detection** 直接接入 VIDEO 时，改为按播放器显示的方向读取，包括带 180° 标记的视频。**Tela Face Blend** 使用同样的画面。按显示画面做的遮罩现在能对上。已有工作流照常打开。如果之前为此旋转过遮罩或成片，或对调过 latent 的宽高，请改回来。

<details>
<summary>历史更新记录 · 0.27.0 至 0.18.0</summary>

### 0.27.0 更新 · 多视频参考、独立声样与模型常驻

更新插件并重启 ComfyUI 即可，已有工作流无需改线。使用 Tela v0.5.25 的用户可以继续使用当前运行时。

| 你想做什么 | 从这里开始 |
|---|---|
| 从一段视频取人物和动作，从另一段取场景 | [双视频参考 V2](example_workflows/Tela%20Ref2VA%20Two%20Reference%20Videos%20V2.json)。在提示词里写清每段提供什么。示例将 **Video Megapixels** 设为每路 0.23 MP，所有视频共用这个设置。节点默认值仍为 0。 |
| 给多个角色提供声样 | [四份声样 V2](example_workflows/Tela%20Ref2VA%20Four%20Voices%20V2.json)。**Video Audio** 选 Include 时，带音轨的视频先占用音频编号。模型有时会把声样分给其他角色。 |

- **Ref2VA References V2** 最多接 16 段参考视频和 16 份独立声样。独立二采和 Segment Sampler 也能使用多路参考。V1 的接口保持不变。[参考素材与编号](#连接多个-lora-和参考素材)
- **减少参考视频的内存占用**。长视频优先读取生成所需的片段。多路文件视频在二采和续接回放时按需解码，选择 Include 时会先读取伴音。Viggle 新增 **Guide Megapixels**，可单独调整引导视频的读取面积，成片尺寸不变。
- **取消后继续使用已加载的模型**。使用 Automatic 和 Tela v0.5.22 及以上版本时，首次取消会尝试保留常驻进程，再次取消或超时会关闭它。同名模型文件大小或修改时间变化后，下次实际采样会重载权重。Windows 关闭 ComfyUI 时也会清理命令行渲染进程。[模型驻留](#模型驻留)
- **采样与进度**。V2 和 Segment Sampler 新增七种采样器，包括 `res_multistep` 和 `dpmpp_2m`。独立二采和续接回放可显示采样进度。模型完全驻留显存时，进度和预览跟随实际完成的步数更新。[采样设置](#采样设置)
- **安装与诊断**。Tela 和 FFmpeg 下载支持 `GITHUB_ENDPOINT` 镜像。磁盘空间或写入权限不足时会直接报错。修复了导入无效压缩包后界面可能一直等待的问题。Check Runtime 详情会同时显示插件及运行时版本。
- **其他变化**。补充 21 个节点的说明和动态控件名称。启用 ComfyUI 的 `--disable-metadata` 后，支持该选项的 Tela 命令行视频输出不再写入提示词、参数和模型路径。

### 0.26.1 更新 · 自动修脸与人物参考

- [查看四份 FaceFix 工作流和参数对比](#facefix)。单人镜头可用 YOLO 自动检测，也可加人物照引导五官、用 SAM 3 跟踪人脸，或继续使用手动遮罩。
- **Tela Face Detection** 提供修复范围预览。YOLO 工作流在全片没有可修复人脸时跳过 H3。**Tela Face Blend** 支持保护遮罩，并在跟踪中断附近渐退。
- **Tela H3 Canvas** 新增 **FaceFix Megapixels**，控制局部推理面积。旧工作流保持自动（0），新示例使用 1.25 MP。

更新插件后重启 ComfyUI 即可，推荐运行时仍为 Tela v0.5.25。只有使用自动检测或跟踪示例时才需另备相应模型。已在 Windows V9、RTX 5080、Tela v0.5.25 cu128 实测。

### 0.26.0 更新 · ControlNet、视频续接与参考素材控制

感谢 [@chobitsnerv](https://github.com/chobitsnerv) 在 [PR #46](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/pull/46) 中贡献这六项功能。已有工作流可继续使用原来的接线和默认值。已安装推荐运行时 **Tela v0.5.25** 的用户，更新插件并重启 ComfyUI 即可使用以下示例。

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 让画面跟随深度、姿态或边缘 | [ControlNet V2](example_workflows/Tela%20ControlNet%20V2.json) · 将 H3 ControlNet 权重放入 `models/model_patches`，在 **Tela ControlNet Settings** 中设置强度和生效区间。用于 FL2VA 和 Ref2VA 的 V2 一采，需要 Tela v0.5.20+。 |
| 从已有视频继续生成 | [Extend V2](example_workflows/Tela%20Extend%20V2.json) · 用 **Tela Extend Settings** 选取片头或片尾。锁定画面和声音时可用 39、90、141 等帧数。想让模型参考动作而不锁定原帧，可打开 `soft`。需要 Tela v0.5.22+。 |
| 分别控制每张参考图 | [Ref2VA Picture Settings V2](example_workflows/Tela%20Ref2VA%20Picture%20Settings%20V2.json) · 每张图可单独设置 **Size**。只想借用光线或氛围时，可开启 **Prompt Only**，让该图只进入文本编码器。此选项需要 Tela v0.5.20+。 |
| 只保留原声中的一段 | 在 V2 采样器的高级选项中选择 **Audio Mode**。接入 **Keep Audio** 后，在 References 节点的高级选项中设置 **Lock Start / End (s)**。整条音轨仍作为生成参考。局部锁定需要 Tela v0.5.19+，搭配原生放大或 RefVSR 时需要 v0.5.26。 |
| 调整 Spark 分窗采样 | 打开 **Tela Window Settings** 的高级选项。**Reblock Reuse** 设为 `on` 时沿用上一个稀疏步的分块顺序，`off` 时每步重新计算，`default` 交给 Tela 决定。需要 Tela v0.5.20+。 |
| 调整显存使用和计算精度 | 将 **Tela Tuning Settings** 串入 `options`，按需调整 CUDA Graph、QKV 分块、解码精度、参考缓存等[九项设置](#性能与精度调优)。默认不传额外参数。 |

**本地验证** · Windows V9、RTX 5080 16 GB、Tela v0.5.25 cu128。FL2VA 和 Ref2VA 均用 Union 2.0 INT8 跑通深度视频控制。另已验证 39 帧 `soft` 续接配合 Pika 4+2 原生放大，以及 INT8 视频 VAE 的 `int8:bf16` 解码。52 份示例保存重开后 API 输入一致。姿态、边缘控制和 Viggle 的 Reblock Reuse 未单独实测。

### 0.25.1 更新 · H3 Canvas 局部重绘与 FaceFix 修脸

- **Tela H3 Canvas** 支持[图片](example_workflows/Tela%20H3%20Image%20Canvas%20V2.json)和[视频](example_workflows/Tela%20Ref2VA%20Video%20Canvas%20V2.json)局部重绘。开启 **FaceFix** 后，Tela 在遮罩周围裁切、修复，再贴回原画面。需要自行提供遮罩。见 [FaceFix 三档强度对比](#facefix) 和[接线说明](#用-h3-canvas-局部重绘)。
- V2 视频采样器在 `empty latent` 模式下可以直接设置宽、高和帧数。旧工作流已连接的 `samples` 仍决定尺寸，无需重新接线。

### 0.25.0 更新 · Tela v0.5.26 适配

- **按需试用 v0.5.26**。从[Tela v0.5.26](https://github.com/sfumato-ai/tela/releases/tag/v0.5.26) 下载对应系统和 CUDA 构建的官方包，在 **Tela Check Runtime → Update Tela → Import archive** 导入并确认。普通更新不会升级到 0.5.26，也不会把已选用的 0.5.26 降级。cu128 离线包支持无后缀和带 `-cu128` 的文件名。
- **Spectral**。Tela v0.5.26 将自动模式的 `delta` 限制在 (0, 0.25]。插件原样传递该值，由 Tela 校验并返回错误。上游同时[调整了自动模式（`on`/`speed`）下 Spectral 配合 LCM 的尾段策略](https://github.com/sfumato-ai/tela/pull/477)，这些模式下 Spectral + LCM（含 `pika_6`）同种子的输出可能与 v0.5.25 不同；固定调度不受影响。插件未复测。
- **CFG**。Tela v0.5.26 要求 CFG 大于 1 时提供负面提示词。插件把参数交给当前运行时处理，保留其原始报错。
- **Tela Native Upscale Settings** 新增 `same_size` 模式，不加载放大模型，按当前尺寸精修 latent；新增可选的 `refine_steps`（`denoise`、`same_size`）和 `refine_sampler`（`denoise`、`same_size`、`M+N`），用于精修阶段。**Tela RefVSR Settings** 新增 `refine_sampler`。这些都需要 v0.5.26，旧运行时会提示升级。已保存的工作流原样加载。
- **两阶段渲染只有一条进度条。** 在 v0.5.26 上，原生采样器按 Tela 的加权进度区间汇报，放大后的精修阶段接着同一条进度条，不再从头开始。
- **推荐版本暂时保留在 0.5.25**。部分 32 GB 内存的 Windows 机器在使用 0.5.26 时，采样完成后可能因系统内存预留检查而无法解码。上游反馈见 [#497](https://github.com/sfumato-ai/tela/issues/497) · [#501](https://github.com/sfumato-ai/tela/issues/501) · [#502](https://github.com/sfumato-ai/tela/issues/502)。**RelayVSR** 还改为[逐帧流式写入视频](https://github.com/sfumato-ai/tela/pull/489)，不再整段驻留内存。放大后的视频在源音轨编码适合 MP4（AAC、MP3、ALAC、AC3、E-AC3、Opus）时原样保留音轨，并裁到视频与音频中较短的一方；其他音轨仍编码为 AAC 192k。节点无变化。
- **H3 Image V2 共用 H3 常驻进程。** **Model Residency** 为 Automatic 时，模型配置一致且显存允许的连续出图复用已加载的模型，不再每张图单独启动 `tela render`。没有接 Tela Runtime Settings 的 H3 Image V2 工作流同样如此，出图后常驻进程和权重继续保留；要恢复以前每张图单独启动进程的方式，请串入 Tela Runtime Settings 并把 Model Residency 设为 Release After Run。没有常驻进程时（Release After Run 且无运行中的进程、不支持常驻的环境），关闭预览的渲染沿用 `tela render`，开启 Live Preview 仍走一次性原生进程；旧版 Tela Image 节点始终使用 CLI。已保存的工作流无需改动。
- **只释放 Tela 任务需要的显存（可选）。** 开启 **Tela Runtime Settings → 高级选项 → Keep ComfyUI Models** 后，若 **VRAM Budget** 为显式数值，插件在 Tela 启动前只请求 ComfyUI 释放该预算加 2 GiB 余量，放得下的 ComfyUI 模型继续留在显存中供后续节点使用。默认关闭，预算为 `auto` 时不生效，旧工作流行为不变。**Tela Check Runtime** 新增 `Resident workers` 一行，显示常驻进程的 park 与关闭次数和最近一次让位事件。详见[模型驻留](#模型驻留)。

### 0.24.8 更新 · 取消运行时下载

在 **Update Tela** 中等待连接或下载时，可以点击 **Cancel download（取消下载）**。服务器会停止传输、清理临时文件并保留当前运行时。取消完成后可以重试，或用 **Import archive** 导入本地压缩包。下载完成进入校验后，取消按钮会消失。无需升级 Tela 运行时。[#35](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/35)

### 0.24.7 更新 · 修复示例工作流的复制粘贴报错

修复了[两阶段采样 V2](example_workflows/Tela%20H3%20Two%20Stage%20V2.json) 等 42 份示例中粘贴节点时报错的问题（[#33](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/33)）。更新插件后，请**从模板库重新打开示例**。已另存的旧工作流不会自动更新。如需保留自己的改动，请先备份 JSON，再仅删除值为 `null` 的 `slot_index` 字段，保留所有数字编号，包括 `0`。无需升级 Tela 运行时。

### 0.24.6 更新 · 直接从 output 读取存档续接

新增 **Tela Load Latent From Output 🐑**，可直接读取 ComfyUI 的 `output` 目录及子目录中的 latent。使用新版 [FL2VA](example_workflows/Tela%20Segment%20Save%20and%20Resume.json) 或 [Ref2VA RefMod](example_workflows/Tela%20Ref2VA%20RefMod%20Save%20and%20Resume.json) 示例时，点击一次 **Refresh Latents**，再选择同一次生成的画面和声音文件即可续接。[查看操作步骤](#保存后再续接)

### 0.24.5 更新 · 小型编码器与模型配置指南

**Tela H3 Models** 和 **Tela H3 Image Options** 新增可选的 [Plato Key](#使用小型-qwen3-vl-编码器)。使用 Tela v0.5.25，可在原生生成、独立二采和分段续接中搭配小型 Qwen3-VL。旧工作流默认关闭投影，无需改线。

新增[一采示例](example_workflows/Tela%20FL2VA%20Plato%20Key%20V2.json)、[独立二采示例](example_workflows/Tela%20H3%20Plato%20Key%20Two%20Stage%20V2.json)和[五档模型配置](#h3-视频模型配置)。**需要准确复述台词时建议保留 H3 32B。** 白猫实测中，三种小型编码器搭配 Plato Key 均出现了中英文错读。

### 0.24.4 更新 · 可选是否使用参考视频的伴音

[Ref2VA 视频伴音示例](example_workflows/Tela%20Ref2VA%20Video%20Audio%20V2.json)使用 **Tela Ref2VA References V2**。**Video Audio** 默认选 **Ignore**，换视频时第一份独立声样始终是 `<Audio 1>`。选 **Include** 可将伴音也用作参考。只要视频有音轨，即使整轨静音也会占用 `<Audio 1>`，第一份声样顺延到 `<Audio 2>`。旧工作流保留原有行为。

### 0.24.3 更新 · Ref2VA 音频编号与 H3 Image 预览

- 修复 [#19](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/19)。有声参考视频搭配 2–3 份声样时，支持多声样的续接回放与原生一采使用相同编号。视频伴音是 `<Audio 1>`，声样从 `<Audio 2>` 开始。沿用一采提示词即可。若曾为旧版回放单独调低声样编号，请恢复一采编号。
- [H3 Image V2](example_workflows/Tela%20H3%20Image.json) 支持采样预览。在 **Tela Preview Settings** 打开 **Live Preview** 即可查看。

### 0.24.2 更新 · RefMod 存档续接与 H3 Image 示例

- 新增 [Ref2VA RefMod 存档与续接](example_workflows/Tela%20Ref2VA%20RefMod%20Save%20and%20Resume.json)。两段共用同一份角色图和声样。保存视频和音频 latent 后，即使重启 ComfyUI，也能从这对存档继续生成。
- 四份 H3 Image 示例统一使用 LCM 和 2048 × 2048 分辨率。可以先[生成人像](example_workflows/Tela%20H3%20Image.json)，再[让同一人物出现在新场景里](example_workflows/Tela%20H3%20Image%20Reference.json)。节点默认值和已保存的工作流保持不变。

### 0.24.1 更新 · RefMod 制作与复用

- [制作 RefMod](example_workflows/Tela%20Create%20RefMod.json) 将图片、视频画面和声音保存为可复用的参考文件。
- [Tela RefMod Options](#制作和复用-refmod) 显示每份文件的图片、音频和视频数量及合计。旧工作流无需重新接线。
- Ref2VA [独立二采](example_workflows/Tela%20Ref2VA%20RefMod%20Two%20Stage%20V2.json)和分段续接也可复用 RefMod。

### 0.24.0 更新 · Tela v0.5.25 适配

- 旧工作流沿用原有设置。[上游调整了分块注意力的计算方式](https://github.com/sfumato-ai/tela/pull/458)，修复了 Spark 和 Spectral 同时启用时可能出现的嗡鸣。升级后相同种子的生成结果可能发生变化。
- **Tela Runtime Settings → 高级选项 → Strict Fastpath** 用于诊断。日常使用保持 `default` 即可继承环境设置。Tela v0.5.25 起，选择 `on` 会让 Tela 在出现性能警告时将任务判为失败，`off` 可显式关闭环境变量 `TELA_STRICT_FASTPATH` 开启的诊断。使用旧运行时请保持 `default`。
- Tela 在自身和 ComfyUI 的模型目录中未找到模型时，可以[只读查询 Hugging Face Hub 缓存](https://github.com/sfumato-ai/tela/pull/462)。插件下拉框仍列出 ComfyUI 模型并传递明确路径。如需禁用 Tela 的缓存查找，可设置 `HF_HUB_CACHE=off`。

**0.23.2 修复** · 安装 FFmpeg 或 Tela 时，如果 Windows 拒绝移动目录，插件会先重试，再复制并逐个校验文件。插件目录只读时，参见 [Issue #17](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/17) 的手动安装说明。

**0.23.1 更新** · [新增六组实测作品](#实测作品)，包括四条 H3 视频和两组 Ideogram 原图与结果对照。节点和工作流保持不变。

### 0.23.0 更新 · Tela v0.5.24 的五份新工作流

先在 **Tela Check Runtime → Update Tela** 更新运行时，再在加载节点中选择自己的素材。五份示例均已在 Windows cu128 实跑。旧工作流的 Spectral 固定调度无需修改，已在 Windows 和 Ubuntu WSL2 的 cu128、cu134 四种组合下验证。

**Spectral 接线提示**　Tela v0.5.24 只在 H3 上支持 Spectral。使用 RefVSR、其他原生潜空间放大或 Ideogram Canvas 时，请断开 Spectral 或设为 `off`。使用 Spectral 时，窗口和引导节点可以保留默认设置。

- [Ref2VA Spectral Speed](example_workflows/Tela%20Ref2VA%20Spectral%20Speed%20Pika%20V2.json) 仅当密集参考行占总行数至少 [10%](https://github.com/sfumato-ai/tela/blob/v0.5.24/native/src/models/h3/dit_spectral.cpp#L230) 时，Tela 才会在低分辨率步骤额外缩小参考图或引导视频。参考较少时，`speed` 和 `on` 可能表现相同。`speed fixed` 可指定切换步数。
- [LiteCa](example_workflows/Tela%20LiteCa%20V2.json) 需要 **Tela v0.5.24 或更高版本**。在 **Tela Step Cache Settings** 选择 `liteca`。示例使用基础模型和 Euler 20 步。上游推荐至少 10 步的确定性采样，LCM 等随机采样器会跳过 LiteCa。
- [Ideogram Canvas](example_workflows/Tela%20Ideogram%20Canvas%20V2.json) 可用白色遮罩局部重绘，也可断开遮罩对整图做图生图。画布决定尺寸，额外的参考图单独接入。
- [RefVSR 放大已有视频](example_workflows/Tela%20RefVSR%20Video%20V2.json) 和 [Ref2VA 生成并放大](example_workflows/Tela%20Ref2VA%20RefVSR%20V2.json) 都要配套使用 [TaoMate-RefVSR](https://huggingface.co/TaoLiveAIGC/TaoMate-RefVSR) 的两个文件。将 `adapter.safetensors` 放入 `models/loras/TaoMate-RefVSR/`，将 `upsampler.safetensors` 放入 `models/latent_upscale_models/TaoMate-RefVSR/`。RefVSR Settings 的 1 或 2 步只控制放大后的精修，原来的 Pika 4+2 仍用 Native Upscale Settings。RefVSR 的精修步默认由 Tela 用 Euler 执行；Tela v0.5.26 起，RefVSR Settings 可选的 `refine_sampler` 可改为其他求解器，`same` 即保持该默认。

**Tela Video Encoding Options** 控制 Tela 直接写出的视频，可选择 `auto`、`h264_nvenc` 或 `libx264`。H3 采样器输出图像帧，后面的 ComfyUI 保存节点自行决定编码。

### 0.22.1 更新 · 复用 RefMod 参考素材

[Tela RefMod Options](example_workflows/Tela%20Ref2VA%20RefMod%20V2.json) 让 Ref2VA 在不锁帧的情况下复用参考素材。可以选择多个文件，分别设置强度和副本数，也可以接入 MiniMaxH3Mod 加载器，或将两种方式叠加。

### 0.22.0 更新 · 媒体工具与节点控件

- [Tela Check Runtime](#检查和安装-ffmpeg) 分别检查 FFmpeg 和 FFprobe。支持的平台可在线安装，也可导入离线包，插件会校验安装包。
- Viggle 新增尺寸模式和逐图钉帧控件。Ideogram 切换尺寸模式后，保存并重载工作流仍保留参考图连线。
- 新版 Runtime Settings、Upscaler Options 和 Ref2VA Frame Pins 提供数值控件和下拉菜单。已保存的工作流沿用原节点和参数。

如果开发版工作流在丢失参考图连线后已经保存，请手动补回连线，或打开连线完整的副本。例如 Viggle 提示 `Picture 3 has no reference image` 时，接回第 3 张图。如果只需要两张图，将 **Picture Count** 调到 2 即可。

### 0.21.0 更新 · H3 频谱追踪

新增 H3 频谱追踪。[工作流和接线](#h3-频谱追踪) · [实测效果](#spectral-实测效果)

### 0.20.1 更新 · 多模型与独立超分

本版新增 10 份[示例工作流](example_workflows)。升级后请重启 ComfyUI 并刷新浏览器。已有 H3 工作流无需重新接线。

- **Ideogram 4.6**　从文字海报、单图编辑或[三图合成](example_workflows/Tela%20Ideogram%20Multi-Image%20Composition.json)开始。三图示例把空房间、沙发和茶几分别接入，按图号描述物体位置。
- **RelayVSR 和 SeedVR2**　每个模型各有一份图片放大和一份视频放大示例，默认 2 倍。图片先等比缩放到 1 MP。若要从原始尺寸放大，请旁路 Resize Image/Mask。
- **FastH3 Omni 和 Viggle Remake**　用 Ref2VA V2 跑 FastH3 Omni 八步生成。用 Viggle Swap 替换视频角色，或用 Viggle Edit 将首帧的修改应用到后续画面。
- **V2 接线**　将 Tela Runtime Settings 和模型专用选项节点通过 `options` 串联，再接入执行节点。模型权重需另行下载，运行前请替换示例中的占位素材。

### 0.19.5 更新 · Linux 运行时修复

Linux x86_64 下，cu128 和 cu134 的 Tela 0.5.20、0.5.22 现在分别安装到独立目录。更新插件后重启 ComfyUI。如果 0.19.4 把官方 0.5.22 包放进了 0.5.20 目录，插件会核对可执行文件和动态库，目标目录不存在时自动恢复。已有副本会保留，请勿手动删除旧目录。

打开 **Tela Check Runtime** 查看实际版本。要升级到当前推荐版本，请选择 **Update Tela**。

### 0.19.4 更新 · Tela 0.5.22 适配

- **Tela Runtime Settings**　GPU Limit 选 `default` 沿用运行时设置，选 `Custom` 后用滑块调整到 10–100%。100 表示明确请求全速。Text Refiner Residency 选择 host 时，将 H3 的文本精炼模块和条件投影放在系统内存。
- **Tela Guidance Settings**　接到 V2 采样器的 Options。一采可设置 CFG、负面提示词、Guidance 和 SLG。在 Tela v0.5.26 及以上版本中，CFG 大于 1.0 时负面提示词不能为空，由 Tela 校验。独立二采和续接回放暂未接入这组设置。
- **TAEH3 Native**　将 `taeh3.safetensors` 或 `taeh3_decoder_int8.safetensors` 放入 `models/vae_approx`，开启 Live Preview 并选择该解码器。Frames 控制预览帧数，Playback FPS 控制播放速度。原 CPU 解码器保持可选。
- [更新运行时](https://github.com/sfumato-ai/tela/releases/tag/v0.5.22) 后，原生 M+N 在放大时延续音频采样状态。插件支持 GB 和 GiB 两种诊断单位，并在任务结束时转发 Tela 的警告和预览信息。

### 0.19.3 更新

- **Check Runtime** 只显示检测结果。**Update Tela** 集中提供普通升级、导入官方压缩包和选择本机程序三种方式，面板统一使用英文并说明各自的适用场景。
- 安装、导入、启用本机程序或回滚前，先核对当前版本和目标版本。点击 **Cancel** 或 3 分钟内未确认，原运行时保持不变。升级插件后请重启 ComfyUI 并刷新浏览器，加载新版确认面板。

### 0.19.2 更新

- **Tela Check Runtime 🐑** 支持[导入官方压缩包或选择本机程序](#使用本地运行时)。选择保存在服务器上，重启后仍然生效。
- Windows 和 Linux 的 ARM64 用户可手动指定版本和 ABI 符合清单的自编译运行时。ARM64 尚未实机验证，自动安装仍仅限 x86_64。

### 0.19.1 更新

- **Tela Check Runtime 🐑** 会显示当前环境是否支持模型常驻，退回单次进程时也会说明原因。ComfyUI 显存管理接口新增可选参数时仍可使用常驻。
- 改进 Windows 临时文件释放和采样进度更新。独立二采的命令行和原生接口共用同一套参数，保留 LoRA 顺序。

### 0.19.0 更新

- **Tela Add LoRA 🐑** 选完文件后自动增加下一行。每个 LoRA 可单独选择应用模式，权重范围扩大到 −10 至 10。设为 `0` 可暂时停用，选 `none` 可删除该行。
- [Ref2VA 全能参考 V2](example_workflows/Tela%20Ref2VA%20Sampler%20V2.json) 演示如何在一个节点中叠加 Pika 和角色替换 LoRA。旧工作流的 `stack` 串联方式仍然可用。

### 0.18.2 更新

- 视频示例默认 0.5 MP、每段 5 秒。可在左侧改比例和秒数。按 H3 规则，5 秒生成 124 帧。推荐用 Pika 4+2 原生放大。
- 音频 latent 步数与 Tela 和 ComfyUI 一致，按最接近的 40 Hz 时间步计算。124 帧可直接复用 207 步原生音频，避免多余的 Audio VAE 编码。续接回放解码后会裁去超出画面时长的音频。
- Tela 可读取旧版向下取整的 AV 存档。外部存档工具需要兼容两种步数，例如 124 帧的旧存档为 206 步，新结果为 207 步。

### 0.18.0 新功能

- **[LoRA 自动选择](#连接多个-lora-和参考素材)** 根据每一阶段的主模型选择 `fold` 或 `branch`，也可为每个 LoRA 单独指定模式。
- **[Preload Codecs](#主机内存与性能提示)** 可让 Tela 把文本编码器和 VAE 保留在系统内存中，方便连续生成。
- **[RAM Budget](#主机内存与性能提示)** 可单独设置系统内存预算，与显存预算 **VRAM Budget** 搭配使用。
- **[性能诊断](#主机内存与性能提示)** 在 ComfyUI 日志中显示文件映射量、编码器换出次数和调优建议。
- **[示例工作流](#示例工作流)** 中的 LoRA 节点均已改用 `auto`，你保存过的工作流仍沿用原设置。

[查看 Windows 实测与设置建议](#windows-实测与设置建议)

</details>

## 实测作品

### FaceFix

**想保留原片表情，先用默认重绘。有同一人物的清晰照片，想让五官更接近角色设定，可以试人物参考。** 两份工作流都从原视频检测人脸，并保留原声。

| 选项 | [默认重绘 · YOLO FaceFix](example_workflows/Tela%20Ref2VA%20FaceFix%20YOLO%20V2.json) | [参考图修脸 · Portrait FaceFix](example_workflows/Tela%20Ref2VA%20FaceFix%20Portrait%20V2.json) |
|---|---|---|
| 输入 | 原视频 | 原视频 + 同一人物的清晰单人照 |
| Ref2VA References | 不接参考图 | 照片缩放到 1 MP，接入 Picture 1。提示词用 `<Picture 1>` 指定人物 |
| Canvas → `denoise` | **0.30，实际 1 步** | **0.50，实际 2 步** |
| FaceFix / FaceFix Megapixels | 开启 / 1.25 MP | 开启 / 1.25 MP |
| Grow Mask / Feather Mask | 2 px / 4 px | 2 px / 4 px |
| 采样器 / LoRA | `pika_6` / Pika Ref2VA，权重 1.0 | `pika_6` / Pika Ref2VA，权重 1.0 |

**只在 Tela H3 Canvas 调整重绘强度。** 两份示例的采样器都保持 `denoise=1`、`steps=6`。Canvas 的降噪强度决定实际执行几步。参考图能引导五官，不能保证身份或口型不变。如果眼形、笑容变化太大，保留参考图，把 Canvas 降到 0.30。

**怎样接线**

1. 安装 [Impact Pack](https://github.com/ltdrdata/ComfyUI-Impact-Pack) 和 [Impact Subpack](https://github.com/ltdrdata/ComfyUI-Impact-Subpack)，将 [face_yolov8m.pt](https://huggingface.co/Bingsu/adetailer/blob/main/face_yolov8m.pt) 放进 `models/ultralytics/bbox/`。
2. 选择恒定 24 fps、宽高均为 32 倍数的单人视频，检查绿色预览是否覆盖目标人脸。人物参考版另选一张能看清整张脸的照片。首尾帧和钉帧保持断开。
3. 原声直连 Create Video，采样器的 Audio Mode 为 `none`。两份示例均使用 `Pad Last Frame & Trim` 补尾裁回、VRAM Budget `8gb` 和 `Release After Run`。

**重绘强度对比**

以下对比固定了参考图和种子，使用早期 YOLO 原型生成的遮罩。原片为 1536 × 2816、56 帧。每行从左到右为原片、0.30（1 步）、0.50（2 步）、0.65（3 步）。注意第二排的笑容和眼形，0.65 时脸形也有明显变化。

![同一人物两个时刻的面部特写，依次对比原片和三档 FaceFix 降噪强度](assets/facefix-denoise.png)

[查看四栏动态对比](assets/facefix-denoise.webp)

<details>
<summary>其他遮罩来源与高级设置</summary>

- [SAM 3 跟踪修脸](example_workflows/Tela%20Ref2VA%20FaceFix%20SAM3%20V2.json) 使用 ComfyUI 原生 SAM3 Video Track 和 `models/checkpoints/sam3.1_multiplex_fp16.safetensors`，无需 Impact。用 `human face` 跟踪一个目标，检查白色区域。若遮罩为空，请先调整提示词或阈值。
- [手动修脸](example_workflows/Tela%20Ref2VA%20FaceFix%20V2.json) 接单张或逐帧 MASK，无需检测模型。
- 给这两种流程加人物参考时，复制人物参考示例的加载图片和缩放节点，接到 Picture 1，再复制提示词。
- Canvas 高级选项中的 **FaceFix Megapixels** 控制整段遮罩联合裁切框的推理面积。0 沿用自动策略，关闭 FaceFix 时忽略。目标面积小于裁切框时可能缩小，成片尺寸不变。

**Tela Face Detection** 接收 IMAGE、图像批次或 VIDEO 和外部 BBOX_DETECTOR。视频中连续两帧检测到相近的单张脸才开始跟踪，最多插值两帧。锁定后遇到多人或连续漏检三帧会结束轨迹。同位置换人仍可能误跟，建议按镜头拆分。绿色预览最多展示八帧。只运行预览可跳过采样。

YOLO 示例用 `has_face` 在全片无有效人脸时直接输出原画。可选 `protect` 接白色保护遮罩。将 `track` 和修复结果接到 **Tela Face Blend**，在跟踪缺口附近渐退，并在贴回时应用一次保护权重。只接检测节点的 MASK 不会保留局部保护。长视频的全尺寸遮罩和画面会占用较多系统内存。

同一素材的 379 帧完整视频也在 RTX 5080 16 GB、Tela v0.5.25 上一次跑完。画布保持原尺寸，修复区域为 832 × 864。实测设置为 VRAM Budget 8gb、RAM Budget Custom 8 GB、Release After Run。Tela 将部分权重转到磁盘，8 GB 是权重调度预算，整条工作流仍会占用更多内存。

</details>

### Viggle 与 FastH3

**[Viggle Remake Swap · 视频换角](example_workflows/Tela%20Viggle%20Remake%20Swap.json)**

![左侧是原始舞蹈，右侧是跟着相同动作跳舞的灰猫](assets/viggle-swap.webp)

左边是驱动视频，右边是生成结果。把视频和灰猫参考图接到 Viggle Remake，选择 `swap`。可以对照交叉步、挥手和抬脚时机，也可以观察蓝拖鞋和钥匙串能否一直跟住角色。输出为 512 × 896、124 帧。

| [Viggle Edit · 更换道具](example_workflows/Tela%20Viggle%20Remake%20Edit.json) | [FastH3 Omni · 参考图生视频](example_workflows/Tela%20FastH3%20Omni%20V2.json) |
|---|---|
| ![左侧原片为黄杯，右侧编辑后为蓝底白花杯](assets/viggle-edit.webp) | ![小机器人在雏菊丛中伸手接住萤火虫](assets/fasth3-firefly.webp) |
| 用 [Ideogram 4.6](example_workflows/Tela%20Ideogram%20Image%20Edit.json) 把首帧的黄杯改成蓝底白花杯，再把编辑图钉在第 0 帧。举杯时蓝色保留，白花的数量和位置有变化。 | 先用 [H3 Image Edit](example_workflows/Tela%20H3%20Image%20Edit.json) 将日景改为月夜，再把夜景图接到 Ref2VA V2。FastH3 Omni 用 Euler 8 步生成小机器人追逐萤火虫的动作。 |

### H3 · 参考生成、分段续接与放大

| [RefMod · 复用已保存的参考](example_workflows/Tela%20Ref2VA%20RefMod%20V2.json) | [Ref2VA + RefVSR · 生成并放大](example_workflows/Tela%20Ref2VA%20RefVSR%20V2.json) |
|---|---|
| [![白猫从放映机旁转向镜头说话，点击听原声](assets/examples/refmod-cinema.webp)](assets/examples/refmod-cinema.mp4) | ![白裙女子转身走向阳光下的庭院](assets/examples/refvsr-garden.webp) |
| 一张白猫图和一段声样打包成同一份 RefMod。Pika 6 一采后，[独立二采](example_workflows/Tela%20Ref2VA%20RefMod%20Two%20Stage%20V2.json)放大至 1920 × 1088，保留一采原声。<br>[听一采原声](assets/examples/refmod-cinema.mp4) · [提示词](assets/examples/refmod-cinema.txt) · [制作方法](#制作和复用-refmod) | Ref2VA 用 Euler 20 步生成 960 × 544 的庭院画面，再由 RefVSR 在同一次任务中放大到 1920 × 1088，以 0.5 的降噪强度精修两步。 |
| **[Segment · 三段音画续接](example_workflows/Tela%20Segment%20Continuation.json)** | **[独立二采 · 放大并精修已有 latent](example_workflows/Tela%20H3%20Two%20Stage%20V2.json)** |
| ![背绿色书包的男孩走过摆满面包和甜甜圈的柜台](assets/examples/segment-bakery.webp) | ![窗台上的狸花猫从窗外转头看向镜头](assets/examples/two-stage-cat.webp) |
| 可以跟着男孩的脚步，看柜台上的面包如何逐渐换成甜甜圈。后两段各继承上一段末尾 39 帧的画面和对应音频。拼接后为 672 × 384、294 帧，共 12.25 秒。 | 先用 Ref2VA 和 Pika 6 生成猫咪，再用 LMS 放大 latent，交给独立的 FL2VA 采样器以 0.2 的降噪强度跑 Euler 3 步。本次缩短了测试时长，输出为 1344 × 768、56 帧。 |

### Ideogram 4.6 · 单图编辑与多图合成

| 工作流 | 输入图 | 实测结果 |
|---|:---:|:---:|
| [单图编辑](example_workflows/Tela%20Ideogram%20Image%20Edit.json)<br>更换纸杯颜色和图案<br>736 × 736 | <img src="assets/examples/cup-input.webp" alt="咖啡店里，女孩手持纯黄色纸杯" width="290"> | <img src="assets/examples/cup-ideogram.webp" alt="纸杯改为蓝底白色雏菊图案，这张图也用于上方 Viggle Edit 的首帧" width="290"> |
| [多图合成](example_workflows/Tela%20Ideogram%20Multi-Image%20Composition.json)<br>用三张图布置客厅<br>1344 × 768 | <img src="assets/examples/room-input.webp" alt="空房间" width="180"><br><img src="assets/examples/sofa-input.webp" alt="皮沙发" width="88"> <img src="assets/examples/table-input.webp" alt="橡木桌" width="88"> | <img src="assets/examples/room-composite.webp" alt="沙发靠右墙摆放，木桌放在地毯上的客厅" width="406"> |

以上均为本地实跑结果，视频预览已缩小并转为 12 fps 无声循环动图。链接指向示例工作流，运行时请换成自己的素材和提示词。部分实测调整了尺寸、时长或放大模型，具体设置见各条说明。

## 核心功能

- **Ideogram 4.6** 支持文字海报、单图编辑和多图合成。
- **RelayVSR 与 SeedVR2** 可独立放大图片和视频。
- **FastH3 Omni 与 Viggle Remake** 支持参考图生成有声视频、视频换角和视频编辑。
- **FL2VA 有声视频生成** 支持文生视频、图生视频和首尾帧控制。
- **Ref2VA 全能参考** 最多可接 9 张参考图、16 路引导视频和 16 路独立参考音频。
- **[RefMod 角色复用](#制作和复用-refmod)** 把图片、视频或声音编码到文件中。选文件后可查看各类素材数量，一采和独立二采都能使用同一份参考。
- **多帧钉帧** 可在 Ref2VA 中指定帧号，用参考图控制关键时刻的画面。
- **加速 LoRA** 支持 Pika 六步采样。一个 **Tela Add LoRA** 节点就能叠加多个 LoRA，分别设置权重和应用方式。
- **原生放大与二采放大** 可在采样中途放大，也可放大 AV Latent 后换模型二采。
- **长视频生成** 支持自动或手动分窗，也可逐段更换提示词，续接上一段的画面和声音。
- **自定义采样** 可为 Tela 支持的采样算法接入 ComfyUI 采样器、调度器和自定义 `SIGMAS`。
- **性能调优** 支持 Spark-H3 注意力优化、模型常驻，以及独立的显存和系统内存预算。
- **实时预览** 可在一采过程中查看单帧画面或连续多帧动作。
- **MiniMax H3 Image** 支持文生图和按指令编辑已有图片。

[查看完整功能与运行时版本要求](#功能与版本支持)

### 从哪份工作流开始？

还没下载权重？先按[模型配置](#h3-视频模型配置)选一套，再看[文件放置位置](#模型文件)。

**第一次试跑，建议用 [FL2VA V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json)。** 选好本机模型和 Pika FL2VA LoRA，输入提示词即可用 `pika_6` 六步生成 960 × 544、124 帧的有声视频，无需外部素材。想提高分辨率，推荐用同一份 LoRA 跑 **Pika 4+2 原生放大**。

在左侧 **视频规格** 里设置画面比例、百万像素和每段时长。宽高对齐倍数保持 32。默认 **0.5 MP**，横版一采为 960 × 544，竖版为 544 × 960。输入 **5 秒**，按 24 fps 和 H3 帧数规则向上对齐到 124 帧（约 5.17 秒）。如果缺少 `ResolutionSelector` 等原生节点，请更新 ComfyUI。

除 H3 Image Canvas V2 和 Ref2VA Picture Settings V2 外，示例中的外部图片先经过 **Resize Image/Mask**，默认用 `area` 等比缩放到 **1 MP**。小图也会放大。要保留原始输入尺寸，可旁路该节点。图片超分的倍率以缩放后的尺寸为准。

**基础视频生成**

| 目标 | 工作流 | 怎么用 |
| --- | --- | --- |
| 文生视频 | FL2VA [V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) · [V1](example_workflows/Tela%20FL2VA%20Sampler.json) | 留空首尾帧，直接输入提示词。 |
| 查看采样预览、调整显存预算 | FL2VA 预览 [V2](example_workflows/Tela%20FL2VA%20Preview%20and%20VRAM%20Budget%20V2.json) | 沿用基础示例的 Pika 六步设置，按显卡容量调整显存预算。 |
| 使用 CFG、负面提示词和分层引导 | [Guidance Settings V2](example_workflows/Tela%20Guidance%20Settings%20V2.json) | 基础模型、Euler 20 步、CFG 3、zero-star。 |
| 图生视频、首尾帧生视频 | [FL2VA V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) | 沿用文生视频工作流。将加载的图片接到 **Tela FL2VA References** 的 **First Frame**，需要指定结尾时再接 **Last Frame**。 |
| 全能参考生视频 | Ref2VA [V2](example_workflows/Tela%20Ref2VA%20Sampler%20V2.json) · [V1](example_workflows/Tela%20Ref2VA%20Sampler.json) | 示例接了两张图、一个引导视频和一条 **Keep Audio** 音轨。换成自己的素材，断开不用的输入，并同步修改提示词中的参考编号。 |
| 跟随深度或姿态视频 | [ControlNet V2](example_workflows/Tela%20ControlNet%20V2.json) | 把 H3 ControlNet 放进 `models/model_patches`，控制视频接到 Tela ControlNet Settings。示例全程生效，强度为 1。 |

**单段视频放大**

打开 [Tela Pika Native Upscale V2（推荐 4+2）](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json)，在 **Tela Native Upscale Settings** 切换下表前四种模式即可。主采样器保持 `empty latent` 和 `denoise = 1`。原生放大需要 Tela v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 或 v0.6.1，两个阶段共用主模型和 LoRA。

| 目标 | 模式或工作流 | 关键设置 |
| --- | --- | --- |
| 日常生成，先看原尺寸效果 | `off` | 用 Pika 跑完六步，按基础画布尺寸输出。 |
| **快速生成高分辨率视频** | **`M+N`，默认 4+2** | 低分辨率采样 4 步，LMS 潜空间放大 2 倍，再采样 2 步。也可试 5+1。 |
| 完整一采后再放大精修 | `denoise` | 先跑完低分辨率六步，放大后用 `refine_denoise` 控制精修强度，建议从 `0.2` 开始。 |
| 不放大，按当前尺寸精修 | `same_size` | 需要 Tela v0.5.26 或更高版本。先跑完全部步数，再按同尺寸用 `refine_denoise` 精修，不加载放大模型。可选的 `refine_steps` 和 `refine_sampler` 覆盖精修阶段。 |
| 使用 Turbo 加速 LoRA | [Tela Native Upscale V2（Turbo 3+1）](example_workflows/Tela%20Native%20Upscale%20V2.json) | Turbo 8 步 LoRA 搭配 Euler，示例用 3+1，实际采样 4 步。 |
| 换模型或 LoRA，或复用已有的一采结果 | [独立二采 V2](example_workflows/Tela%20H3%20Two%20Stage%20V2.json) | 替换参考图。Pika Ref2VA 一采后放大 AV Latent，再用 TaoMate FL2VA 二采，保留一采音轨。 |

**多段续接**

| 目标 | 工作流 | 关键设置 |
| --- | --- | --- |
| 换提示词，延续上一段的动作或声音 | [三段续接](example_workflows/Tela%20Segment%20Continuation.json) | Pika 6 步。左侧橙色节点同时控制两处接缝。默认音画一起续接，重叠 39 帧。 |
| 先看片，再从磁盘续接下一段 | [保存与续接](example_workflows/Tela%20Segment%20Save%20and%20Resume.json) | 先运行 A，确认后加载两份 latent，只运行 B。可重启后继续。[操作步骤](#保存后再续接) |
| 放大多段视频，独立选择二采模型和 LoRA | [三段续接与独立二采](example_workflows/Tela%20Segment%20Two%20Stage.json) | Pika 6 步一采，TaoMate 3 步二采，保留一采原音。 |
| 用上一段末尾的几张图约束下一段 | [Ref2VA 多帧钉帧](example_workflows/Tela%20Ref2VA%20Frame%20Pins%20V2.json) | 从图片批次尾部取 N 帧，约束下一段开头的 N 帧。参考视频接口仍可另接素材。 |
| 从已有片段的末尾继续生成 | [Extend V2](example_workflows/Tela%20Extend%20V2.json) | 在 **加载视频** 中选择片段。Tela Extend Settings 把它的最后 39 帧锁定在新片段开头，其余画面由提示词生成。 |

单段原生放大和两份三段续接示例都无需外部素材。**分窗**处理同一次生成里的长视频，**续接**让你按段换提示词。两种方式的重叠参数分别设置。

**视频后处理与图片生成**

| 目标 | 工作流 | 怎么用 |
| --- | --- | --- |
| 缓解颜色漂移、柔化过锐纹理 | [Color Match 与 H3 Soft](example_workflows/Tela%20Color%20Match%20and%20H3%20Soft.json) | 加载自己的视频，两个节点可以单独使用。无需 Tela 运行时或模型。 |
| 文生图 | [H3 Image](example_workflows/Tela%20H3%20Image.json) | 生成窗边人像。默认 LCM、2048 × 2048，`Steps = 0` 使用模型内置调度。 |
| 参考图生成新场景 | [H3 Image Reference](example_workflows/Tela%20H3%20Image%20Reference.json) | 加载上面的人像，用描述性提示词让画中人在陶艺工作室端起茶杯。 |
| 按指令编辑图片 | [H3 Image Edit](example_workflows/Tela%20H3%20Image%20Edit.json) | 加载原图，用 `<Picture 1>` 指代它。示例把蓝色茶壶改成亮红色。 |

### 更多模型与独立超分

**V2 接线**　以文生图为例，连接 **Tela Runtime Settings → Tela Ideogram Options → Tela Ideogram Image V2 → Save Image**。前两段线都是 `options`，最后一段是 `IMAGE`。Runtime Settings 可省略，也可以放在模型选项后面。同一套运行设置可以分给多个分支，每个分支使用一种模型选项。串联多个模型选项时，最后一个生效。

| 模型选项节点 | 执行节点 | 用途 |
| --- | --- | --- |
| Tela Ideogram Options | Tela Ideogram Image V2 | 主模型、编码器、VAE、Snapback 和可选 LoRA。提示词、尺寸和步数在执行节点。 |
| Tela H3 Image Options | Tela H3 Image V2 | 选择 H3 图片模型、编码器、图片和视频 VAE，按需接入 LoRA。 |
| Tela Upscaler Options | Tela Image Upscaler V2 / Tela Video Upscaler V2 | 图片、视频可共用配置。数值选 `default` 沿用 Tela 默认值，选 `Custom` 后单独设置，种子和噪声可明确设为 0。SeedVR2 的 Batch 可选 `auto` 或自定义 1、5、9、13 等帧数。 |
| Tela Viggle Options | Tela Viggle Remake V2 | 选择模型、Swap 或 Edit、钉帧和时间表。视频及图片接执行节点。 |

这五个执行节点都可通过 Runtime Settings 传递显存预算、内存预算、GPU Limit 和 Preload Codecs。H3 Image 与 Viggle 还可传入 Attention、Text Refiner Residency 和 Guidance Settings。Viggle 可接 Window Settings，强制单窗时要指定帧数。各参数的实际效果取决于 Tela。FastH3 继续使用原来的 Ref2VA V2 接线。

Ideogram、放大器和 Viggle 每次单独启动 Tela 命令行进程，不使用 H3 的常驻策略、TileShare、采样预览或原生潜空间放大，V9 上切换到此类任务会释放空闲的 H3 常驻进程（开启 Keep ComfyUI Models 且预算为显式数值时改为 park，进程及其主机内存保留，见模型驻留）。H3 Image V2 则在 Model Residency 允许时使用 H3 常驻进程渲染。没有常驻进程时（Release After Run 且无运行中的进程、不支持常驻的环境），关闭预览的渲染沿用 `tela render`，开启 Live Preview 仍走一次性原生进程；旧版 Tela Image 节点始终使用 CLI。视频输出文件保留给下游和缓存使用，临时输入会清理。旧单节点工作流可继续加载。

下面的示例默认使用 Tela **v0.6.1**。升级插件后重启 ComfyUI，旧 H3 工作流保留原有接线。使用旧运行时的用户可以在 **Tela Check Runtime → Update Tela** 更新。模型需要单独下载，请遵循各模型的访问和许可条件。示例中的图片、视频文件名是占位符，运行前用加载节点选择自己的素材。

| 目标 | 示例 | 设置 |
| --- | --- | --- |
| 生成文字海报 | [Ideogram 文生图](example_workflows/Tela%20Ideogram%20Text%20to%20Image.json) | 选主模型、文本编码器、VAE。示例使用 12 步，填 0 沿用模型默认值。 |
| 编辑单张图片 | [Ideogram 4.6 单图编辑](example_workflows/Tela%20Ideogram%20Image%20Edit.json) | 使用 match first picture 和 Snapback on。修改提示词即可替换海报标题。 |
| 多图合成一张图 | [Ideogram 4.6 多图生成](example_workflows/Tela%20Ideogram%20Multi-Image%20Composition.json) | 依次加载空房间、沙发、茶几，每路独立缩放到 1 MP。示例使用 custom 1344 × 768 和 Snapback off。更换图片时，按输入顺序改写提示词。 |
| 放大单张或一批图片 | [RelayVSR 图片放大](example_workflows/Tela%20RelayVSR%20Image%20Upscaler.json) · [SeedVR2 图片放大](example_workflows/Tela%20SeedVR2%20Image%20Upscaler.json) | 两份示例都先缩放到 1 MP，再放大 2 倍。要按原图尺寸放大，请旁路 Resize Image/Mask。IMAGE 批次按顺序逐张处理。 |
| 放大已有视频 | [RelayVSR 视频放大](example_workflows/Tela%20RelayVSR%20Video%20Upscaler.json) · [SeedVR2 视频放大](example_workflows/Tela%20SeedVR2%20Video%20Upscaler.json) | 两份示例都对整段视频做 2 倍放大。使用 H3 或 VHS 帧序列时，先接 Create Video，填写实际帧率并按需接入音轨。 |
| 参考图生成有声视频 | [FastH3 Omni V2](example_workflows/Tela%20FastH3%20Omni%20V2.json) | 使用 Ref2VA V2 一采，Euler 8 步、视频偏移 6、音频偏移 3。无需加速 LoRA。 |
| 视频换角或编辑 | [Viggle Swap](example_workflows/Tela%20Viggle%20Remake%20Swap.json) · [Viggle Edit](example_workflows/Tela%20Viggle%20Remake%20Edit.json) | 选择对应的完整模型和任务。先接视频，再接图片。Picture Count 按图片批次展开后的总张数设置。仅钉第二张图时，打开 Pin Picture 2，将 Frame 2 设为 0。示例为 22 帧小样，按素材调整尺寸和帧数。 |

**Viggle 输出尺寸**　Swap 和 Edit 默认使用 `Megapixels`，按输入视频的比例以 0.5 MP 为目标计算尺寸。`Match Source` 将源视频宽高就近对齐到 32 的倍数。`Custom` 可单独设置宽高，步长为 32。旧图的空尺寸对应 `Tela Default`，保留 Tela 的默认行为。旧 API 和外接的 `size` 字符串仍有效。新 API 使用 `size_mode` 搭配 `megapixels` 或 `width`、`height`。

**Viggle 源视频**　Frames 填 0 时，Tela 使用整段视频，按 24 fps 计，并缩短到 17 × n + 5 帧。高级选项里的 `Guide Megapixels` 设置 Tela 读取源视频时的像素面积，填 0 则按输出尺寸读取。面积越小，计算量越小。[上游测试](https://github.com/sfumato-ai/tela/blob/v0.5.25/README.md#8--viggle-remake-character-swap--video-editing)中，输出 0.57 MP、按 0.28 MP 读取时，耗时由 89.0 秒降到 64.5 秒（RTX 3090，90 帧）。插件未复测。

**Viggle 钉帧**　Picture Count 为 0 时不显示钉帧行。按所有图片批次展开后的顺序计数，填到需要钉帧的最后一张图即可。图片编号从 1 开始，视频帧号从 0 开始。

**模型放置**　以下路径相对于 ComfyUI 的 models 目录。支持子目录和额外模型目录，名称不同可在下拉框中重新选择。

- [Ideogram 4.6 dev](https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy) 使用 `diffusion_models/Ideogram-4.6/ideogram_4.6_int8_convrot.safetensors`、`text_encoders/qwen3vl_8b_int8_convrot.safetensors` 和 `vae/Ideogram-4.6/flux2-vae.safetensors`。官方标注非商业许可。参考图按插口顺序传入，每个批次内再按帧序展开。LoRA 的 auto 省略应用模式，由 Tela 决定。编辑时 match first picture 忽略节点宽高。
- [SeedVR2](https://huggingface.co/Comfy-Org/SeedVR2) 选内嵌正负条件的主模型，如 `diffusion_models/SeedVR2/seedvr2_3b_int8_convrot.safetensors`，配 `vae/seedvr2_ema_vae_fp16.safetensors` 或已有的 `SEEDVR2/ema_vae_fp16.safetensors`。旧插件把条件分开放在两个 .pt 文件里的模型无法直接使用。旧文件请保留给原工作流。
- [RelayVSR](https://huggingface.co/Comfy-Org/RelayVSR) 的主模型放在 `diffusion_models/RelayVSR`，Flash 解码器放在 `vae/RelayVSR`。x2 用 `relayvsr_x2_lightx2v_int8_convrot` 和 `relayvsr_flash_vae_x2_fp32`，x4 用 `relayvsr_x4_int8_convrot` 和 `relayvsr_flash_vae_x4_fp32`。
- FastH3 使用 `fasth3_omniref_8step_pruned_int8_convrot.safetensors`。[Viggle Remake](https://huggingface.co/Viggle/Viggle-Remake/tree/main/int8) 使用 `viggle_remake_swap_pruned_int8_convrot` 或 `viggle_remake_edit_pruned_int8_convrot`。主模型放在 `diffusion_models/MiniMax-H3`，复用 H3 的 32B 编码器与视频、音频 VAE。Edit 默认使用官方六步时间表，可在 Tela Viggle Options 接入 `SIGMAS` 覆盖默认调度。

**超分设置**　切换 family 时请同时选择匹配的主模型、解码器和倍率。支持从 upscale_models、diffusion_models、vae 与 SEEDVR2 选取对应文件。空白字段省略，0 会传给 Tela。SeedVR2 的 batch 和 tile 填 0 表示自动，color_fix 选 off 关闭校色。RelayVSR 的 detail 可以为 0。视频节点按整段调用，未裁切的文件直接传入，来自组件的帧和音频，以及带 90° 或 270° 旋转标记的手机视频，会写入临时文件。视频文件直传时，Tela 0.5.22 可能重编码音频，改变变帧率素材的帧数和时长。经 Create Video 组装时，组件只提供一个帧率，无法还原原片的逐帧时间戳。即使是恒帧率视频，也建议在需要精确对齐时核对输出音轨的起止时间。H3 的 M+N 原生放大仍在采样过程中执行。

**视频文件中的提示词与路径**　Tela 会把提示词、设置和模型文件的完整路径写进 Tela Render、Viggle、RefVSR Video 和视频放大节点输出的视频，Save Video 保存时会保留这些文字。Tela v0.5.20 及更早版本不会写入。启动 ComfyUI 时加上 `--disable-metadata` 即可不写入。此时 ComfyUI 保存的图片和视频中也不再包含工作流，以后无法从这些文件载入工作流。

### 功能与版本支持

<!-- 更新运行时验收范围或采样功能时，同步更新两份 README 的快照日期和能力表。 -->

| 插件功能 | 适用流程 | Tela 运行时要求 |
| --- | --- | --- |
| **Ideogram、像素超分、FastH3 Omni 和 Viggle Remake** | 独立 CLI 节点，FastH3 沿用 Ref2VA V2 | Windows cu128 已实测 v0.5.22 |
| **H3 频谱追踪** | FL2VA、Ref2VA 和 H3 Image 通过设置节点控制采样分辨率。 | v0.5.23 · Windows cu128 三种路径均实测，cu134 实测 FL2VA 预览与 Segment 首段 |
| **MiniMax H3 Image 图片生成与编辑** | 支持文生图和参考图指令编辑。`Steps = 0` 使用模型内置调度。 | Windows 已实测 v0.5.20 和 v0.5.22 的文生图与编辑 |
| **FL2VA 文生视频和首尾帧生视频，Ref2VA 全能参考** | 一采。Ref2VA 可接参考图、一路参考视频或图片序列，以及一路独立参考音频。 | 所有已验收版本 |
| **Ref2VA 首尾帧锁定** | 一采和二采均可锁定任一端，并保留最多 9 张普通参考图。 | 一采单独锁帧需要 v0.5.1 或更新版本。与普通参考图混用需要 v0.5.8 或更新版本。 |
| **[Ref2VA 多帧钉帧](#ref2va-多帧钉帧)** | V2 一采。指定参考图约束哪些成片帧，可同时接普通参考图和参考视频。 | 已用 v0.5.19 在 Windows 实测 |
| **逐张参考图的 Size 和 Prompt Only** | 使用 **Tela Ref2VA References V2** 的一采。二采和续接段沿用 Prompt Only，忽略 Size。 | Size 支持所有已验收版本。Prompt Only 需要 v0.5.20 或更新版本 |
| **两路及以上独立参考音频** | Ref2VA 一采，**Tela Ref2VA References V2** 最多接 16 路。断开 Keep Audio 后，Tela 可以根据多段参考生成音轨。 | v0.5.8 或更新的已验收版本（ABI 5） |
| **Audio Mode 与局部音频锁定** | 一采。在 V2 采样节点上选择生成音频、固定音轨或静音，也可只保留固定音轨的一段。 | Audio Mode 支持所有已验收版本。锁定时间需要 v0.5.19 或更新版本 |
| **两段及以上参考视频** | Ref2VA 一采，**Tela Ref2VA References V2** 最多接 16 段。 | v0.5.1 或更新的已验收版本（ABI 4 或 5） |
| **参考视频的像素面积** | 一采和二采，在 **Tela Ref2VA References V2** 的高级选项里设置 **Video Megapixels**。 | 一采需要 v0.5.1 或更新的已验收版本（ABI 4 或 5） |
| **加速 LoRA 与 AV Latent 二阶段放大** | 支持 Pika 六步和多 LoRA 独立调权重。`auto` 按主模型选择 `fold` 或 `branch`。放大一采视频 latent，同时把一采音频带入二采。 | 所有已验收版本 |
| **[主机内存与性能提示](#主机内存与性能提示)** | V2 可预加载文本编码器和 VAE、设置系统内存预算。采样日志提示权重映射、文本编码器换出和 LoRA 性能。 | 预加载支持所有已验收版本。自定义 RAM 预算需要 v0.5.16 或更新的已适配版本。 |
| **原生放大** | FL2VA / Ref2VA V2 从 `empty latent` 起步。使用 H3 3D-Conv 放大，前后共用模型和 LoRA。 | v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 和 v0.6.1 |
| **[Segment Sampler 音画续接](SEGMENT_API.md)** | 连接上一段 AV Latent，选择 `audio_video`，一次渲染续接画面与声音。动态遮罩或独立的续接模型仍先生成音轨。 | v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 和 v0.6.1 单次渲染，v0.5.19 分两次渲染 |
| **[模型常驻](#模型驻留)** | 模型配置相同且显存充足时，连续出片、H3 Image V2 连续出图或从一采切到二采都能复用已加载的权重。ComfyUI 需要显存时，Tela 会让出空间。驻留策略随工作流保存。 | v0.5.19、v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 或 v0.6.1（ABI 5）及兼容的 ComfyUI 显存管理 |
| **采样器、调度器与自定义 `SIGMAS`** | V2 和 Segment Sampler 可直接选 Tela 的任一采样器或 `pika_6` 预设。多窗运行时，`res_multistep`、`er_sde` 和 `dpmpp` 系列选 `pin`。 | `euler`、`lcm`、`piflow` 和 `pika_6`：所有已验收版本。`res_2s`：v0.5.19 或更新版本。其余：v0.5.8 或更新版本（ABI 5） |
| **显存预算与 Spark-H3 注意力优化** | 用于一采和二采。显存预算默认 `auto`，V2 可选档位，也可选 `Custom` 设为 7230 MB。 | 所有已验收版本 |
| **[性能与精度调优](#性能与精度调优)** | 所有带 `options` 的渲染节点。Reference Tokens 在二采不起作用。 | 所有已验收版本。需要更新版本的取值见表中说明 |
| **分窗设置与强制单窗** | 用于一采。V2 可设窗口长度、重叠、混合模式、RoPE、Warm-up、Carry 和 Reblock Reuse。 | Warm-up 和自定义 Carry 需要 v0.5.1 或更新的已验收版本（ABI 4 或 5）。Reblock Reuse 需要 v0.5.20 或更新版本 |
| **实时预览** | 用于一采。V2 可设刷新间隔、长边、帧数、播放帧率和预览解码器。 | v0.5.1 或更新的已验收版本（ABI 4 或 5） |
| **Extend 续接** | V2 一采。Tela Extend Settings 把片段的尾部或头部锁定在指定输出帧，也可以用 `soft` 只做引导。 | v0.5.22 或更新的已验收版本（ABI 5） |
| **ControlNet（结构控制）** | V2 一采。Tela ControlNet Settings 让画面跟随深度、姿态或边缘的视频或图片。 | v0.5.20 或更新的已验收版本（ABI 5） |
| **INT8 TileShare** | 用于一采的 Tela 原生视频解码。 | 仅 v0.4.8（ABI 2） |

V2 的选项始终可见。所选功能需要更新的运行时，执行采样时会提示所需版本。打开 **Tela Check Runtime 🐑**，点击 **Update Tela** 即可安装已验收的升级版本。当前运行时不支持 TileShare 时，可以关闭它。如果上一版是已安装的 v0.4.8，也可以通过运行时检查节点回退。

[Windows 安装](#windows-安装) · [Linux 安装](#linux-安装) · [示例工作流](#示例工作流)

## V2 采样节点和设置

### 用 H3 Canvas 局部重绘

- **视频修脸** · [默认重绘](example_workflows/Tela%20Ref2VA%20FaceFix%20YOLO%20V2.json) 使用 Canvas 降噪 0.30（1 步），[参考图修脸](example_workflows/Tela%20Ref2VA%20FaceFix%20Portrait%20V2.json) 使用 0.50（2 步）。[查看参数与效果对比](#facefix)。
- [图片局部重绘](example_workflows/Tela%20H3%20Image%20Canvas%20V2.json) · 加载原图，在加载图像节点的遮罩编辑器中涂出要修改的区域，写出修改后的画面。选好 Image VAE 和 Video VAE。整图编辑时断开 MASK。
- [视频局部重绘](example_workflows/Tela%20Ref2VA%20Video%20Canvas%20V2.json) · 载入恒定 24 fps 原片和同步灰度遮罩视频，也可以接一张 MASK。白色重绘，黑色保护。示例将原声直连到 Create Video。人脸移动时应提供逐帧跟随的遮罩。**FaceFix** 根据整段遮罩确定一个固定裁切框，在框内重绘后贴回原片。它本身不检测或跟踪人物。

宽高都应为 32 的倍数。视频用 5 + 17n 帧，或选择 **Pad Last Frame & Trim**，重复最后一帧和遮罩，输出时裁回原长度。只在 Canvas 调整 **denoise**，采样器的 denoise 保持 1。尺寸取自画布。手机竖拍的视频，尺寸和遮罩都以竖直画面为准。使用 **empty latent** 和 **images** 输出。贴回后的完整画面没有对应的视频或音画 latent，不能直接用于二采。

不接 Canvas 时，V2 视频采样器可以在 samples 留空时直接设置宽、高、帧数。接入 latent 后以其尺寸为准。选择 **input latent** 仍须连接 samples。

**旧工作流可以直接使用。** 已保存的 Tela Runtime Settings、Tela Upscaler Options 和 Tela Ref2VA Frame Pins 保留原来的控件和接线，即使显示旧版标记也能继续运行。新建节点和本版模板使用新控件。API 调用方可以继续用原节点 ID，使用新控件时对应的 ID 为 `MieTelaRuntimeSettingsV2`、`MieTelaUpscalerOptionsV2` 和 `MieTelaRef2VAFramePinsV2`。

**Tela FL2VA Sampler V2** 和 **Tela Ref2VA Sampler V2** 把采样起点、种子、步数、采样器、调度器和降噪留在采样节点上。音视频 Shift 在高级设置里，自定义 **SIGMAS** 和 **KSamplerSelect** 可以直接接入。

[![V2 两阶段工作流，包含一采设置链、Ref2VA 一采、AV Latent 放大、FL2VA 二采和视频保存](assets/tela-h3-two-stage-v2.png)](assets/tela-h3-two-stage-v2.png)

图中先用 **Pika Ref2VA** 一采，再放大 **AV Latent**，最后用 **TaoMate FL2VA** 从 `input latent` 开始二采。**Create Video** 将二采画面和一采音轨合成视频。导入后可替换成自己的参考图。 [打开 V2 两阶段示例](example_workflows/Tela%20H3%20Two%20Stage%20V2.json)

**AV Latent 音轨**　通常直接复用 Tela 返回的音频 latent。普通生成需要组装 AV Latent 时，如果运行时没有读取接口（`getter_unavailable`）或成功返回空值（`empty_result`），日志会记录原因，随后用所选 Audio VAE 编码 PCM。读取失败或返回损坏的数据会报错。Keep Audio 和局部锁定仍使用最终音轨。

### V1 与 V2 的区别

| | 原版采样节点（V1） | V2 采样节点 |
| --- | --- | --- |
| **模型与参考素材** | 在采样节点选择模型文件，参考素材直接接入。 | 接入 **Tela H3 Models**，按需再接 **Tela FL2VA References** 或 **Tela Ref2VA References**。 |
| **运行设置** | 显存预算、注意力模式、强制单窗和预览都在采样节点里。 | 通过 **Options** 接入可复用的运行、分窗和预览设置。**Tela Window Settings** 还能调整窗口长度、重叠帧数和混合模式。 |
| **工作流怎么选** | 已保存的 V1 工作流可以继续使用原来的节点和连线。 | 新建工作流时，如果要复用模型、素材或设置，可以从 V2 示例开始。 |

在 **Tela H3 Models** 里选择与采样节点匹配的 **主模型（FL2VA / Ref2VA）**、**文本编码器（Qwen3-VL）**、处理画面帧的 **视频 VAE（H3）** 和处理音轨的 **音频 VAE（H3）**，按需接入 LoRA 链。使用 H3 32B 编码器时，**Plato Key** 保持 `none`。采样节点接入 H3 latent 和字符串提示词。

截图中，一采按 **Runtime → Window → Preview → Options** 串联。可以按需接入其中任意几组设置。**Options** 留空时沿用默认值。

| 设置节点 | 参数 |
| --- | --- |
| **Tela Runtime Settings** | 显存预算、注意力模式、INT8 TileShare、模型驻留、编解码器预加载、系统内存预算，以及高级选项中的 One Shot 和 Keep ComfyUI Models。 |
| **Tela Tuning Settings** | CUDA Graph、QKV Chunk、Spark Tuning、Block Reuse、精度和参考 token 选项。详见[性能与精度调优](#性能与精度调优)。 |
| **Tela Spectral Settings** | 将自动或固定的分辨率调度接到 H3 视频或图像节点的 `options`。 |
| **Tela Native Upscale Settings** | 接到 V2 采样器的 `options`。控制放大模型、倍率、放大前后步数或细化降噪。输出尺寸对齐到 32 的倍数。Tela v0.5.26 起可选 `same_size` 同尺寸精修（不需要放大模型），以及覆盖精修阶段的 `refine_steps` 和 `refine_sampler`。Tela v0.6.1 起可用 Stage 2 Spark Warmup 单独设置二阶段预热比例。 |
| **Tela Window Settings** | 一采的窗口长度、重叠帧数、混合模式、RoPE、预热步数、继承帧数、强制单窗和 Reblock Reuse。长度和重叠量填 `0` 时由 Tela 决定。`warmup` 和自定义继承帧数需要 Tela v0.5.1 或更新版本。`res_multistep`、`er_sde` 和 `dpmpp` 系列分窗时请选择 `pin`。**Reblock Reuse** 用于 Spark 注意力，`on` 沿用上一个稀疏步的分块顺序，`off` 每步重新计算。窗口较小时 Tela 使用密集注意力，这个选项不起作用。 |
| **Tela Extend Settings** | 设置要续接的片段、取尾部还是头部、锚点长度（`17 × n + 5` 帧，连同音轨锁定时为 39、90、141……）、锁定到哪个输出帧、是否连同音轨锁定、是否用 `soft` 只做引导。Tela 会把锚点缩放并裁切到成片尺寸，成片宽高比请与原片一致。录屏和部分手机的素材是可变帧率，请先转成固定帧率：ComfyUI 按平均帧率给出画面，锚点的画面和声音会错开。接入 H3 Canvas 时，Tela 只接受 `soft` 锚点，并请关闭 FaceFix：FaceFix 只渲染遮罩周围的区域，锚点却会用整幅画面去引导它。要把原片接在新片段前面，请将原片的图像和音频作为 A、采样节点的输出作为 B 接入 **Tela Join H3 Segments**，再用整数节点把锚点长度接到 `overlap_frames`。拼接时，原片须为 24 fps，尺寸与成片相同，并带有音轨。锁定锚点不支持的长度和位置由 Tela 报错说明。 |
| **[Tela Prefix Noise Options](example_workflows/Tela%20Prefix%20Noise%20V2.json)** | Tela v0.6.1。接在 Extend 或 Segment 的 options 链上。范围 0–0.5，示例为 0.05。只对模型看到的视频历史加噪，锁定区域仍保留原值。0 关闭此选项，包括上游节点已设置的值。 |
| **Tela ControlNet Settings** | 设置控制视频或图片、`models/model_patches` 中的 ControlNet 文件、强度和生效的采样区间。IMAGE 批次按 24 fps 计，其他帧率请接 VIDEO。需要剪枝过的 INT8 或 BF16 H3 主模型。INT8 Union v2 文件约多占 4.3 GB 显存（上游公布）。Window Frames 保持 0，Force Single Pass 保持关闭，因为 Tela 不接受 ControlNet 与窗口长度同用，也不支持与 H3 Canvas 同用。Tela 提示需要分窗时，请减少帧数、缩小尺寸或提高 VRAM Budget。 |
| **Tela Preview Settings** | 默认关闭。开启一采预览后可设置间隔、尺寸、动画和解码器。 |

**为每个窗口写提示词**　一采较长、由 Tela 分成多个窗口采样时，每个窗口可以使用不同的内容。各段之间写 `||`，两侧都要有空格或换行。第一段用于第一个窗口。窗口多于段数时，剩余窗口沿用最后一段。窗口少于段数时，多出的段落不会使用。请同时设置 **Window Frames**，否则窗口数由 Tela 根据空闲显存决定。有两个或更多窗口时，控制台以 `windows=` 显示窗口数，与段数不一致时会给出警告。只有一个窗口时，整段文字连同 `||` 作为一条提示词，控制台也没有 `windows=`。提示词既没有 `||` 也没有换行时，两侧带空格的 `|` 同样会分段，除非 **Window RoPE** 设为 `global`。

## 成片调色与柔化

[后处理示例](example_workflows/Tela%20Color%20Match%20and%20H3%20Soft.json) 中请把 `tela_input.mp4` 换成自己的视频。画面依次经过 **Tela Color Match 🐑** 和 **Tela H3 Soft 🐑**，帧率和音轨直接传给 Create Video。保存会重新编码。两个节点只处理 `IMAGE`，也能用于其他模型生成的画面。

已有续接流程可以在 **统一 VAE Decode → Color Match → H3 Soft → Create Video** 中使用它们。Anchor 在采样时约束 latent，两个新节点只调整解码后的画面。尽量一次送入按时间排列的完整镜头，拆成多批会重置历史。处理时分块计算，但长视频的完整输入和输出仍会占用内存。

- **Color Match** 默认参考每个镜头的前 12 帧，最多保留镜头前半段不变。根据前后各 12 帧（`smoothing`）的 RGB 均值和标准差缓慢修正后续画面。默认强度 0.5，设为 0 关闭。外接 `reference` 时，取参考批次开头的 `reference_frames` 帧作为所有镜头的共同目标，单张图也可以。自动切镜检测会在画面突变时重置平滑和自动参考，可能误判闪光或剧烈运动。刻意变光或构图变化大时可降低强度。
- **H3 Soft** 参考 [OpenJutsu](https://github.com/D3voz/openjutsu/blob/main/lib/color.ts) 的 H3 soft 预设。先降低高频细节对比度，再混合 Reinhard 色调映射。效果参考 [Image Detail Contrast](https://github.com/D3voz/comfyui-image-detail-contrast) 和 [Orion4D FXMax](https://github.com/orion4d/Orion4D_FXMax)，无需另装这两个插件。两个强度默认均为 0.2。`detail_softening` 设为 0 保留原有细节，`tone_strength` 设为 0 关闭调色层。高级设置中的曝光、对比度和饱和度只影响调色层。

## 制作和复用 RefMod

RefMod 保存参考素材的潜空间数据。正向提示词仍负责指定角色、场景、动作和对白。图片与音色合包时，可用 `<Picture 1>` 描述角色外形，用 `<Audio 1>` 指定声音。

- [制作 RefMod](example_workflows/Tela%20Create%20RefMod.json) 可独立运行。换成自己的图片、视频或声音，断开不用的输入。图片按接口和批次顺序打包。视频只取画面，帧批次按 24 fps 处理。要保留视频里的音色，请另接音频。图片和视频需要 Video VAE，音频需要 Audio VAE。只制作参考无需主模型、文本编码器或提示词。
  - 设置文件名，运行后保存到 `ComfyUI/models/refmods/`。同名文件会自动加 `_001` 等后缀，`filename` 输出实际文件名。`retention` 随文件保存，默认 1。高级选项可调整参考像素、视频帧数和音频时长（默认最多 30 秒）。
  - 同一工作流中可将 **Tela Create RefMod** 的 `options` 直连 Ref2VA。要分别控制外形和声样的权重，分两次保存，再在 **Tela RefMod Options** 中分别选取。不要同时加载包含它们的合包。
- [Ref2VA 复用 RefMod V2](example_workflows/Tela%20Ref2VA%20RefMod%20V2.json) 可以直接复用已保存的图片、视频或音频参考，无需锁定首尾帧。刷新模型列表后在 **Tela RefMod Options** 里选文件。示例未附带权重，请选择自己的参考并修改电车提示词。
  - 选择文件会自动新增一行，选 `none` 删除该行。`strength` 为 0–1，0 跳过该行。`copies` 为 1–10，增加副本也会增加参考 token 数。
  - 节点底部显示每个文件内的图片、音频和视频数量。多文件时按行列出并合计，只统计本节点选中的文件内容，不按强度或副本数调整，也不包含上游输入。文件由接线决定时显示 `Linked input`，无法读取时显示 `Unavailable`。有未知项时不显示合计数值。统计无需运行采样器，不改变工作流参数。
  - 可选接入 [MiniMaxH3Mod](https://github.com/Luisacaotica/ComfyUI-MiniMaxH3Mod) 的 **Load H3 RefMods** 或 **Load H3 RefMod Axis**，将 `mods` 连到 `refmods`。每个节点先追加加载器选中的成员，再追加本地文件。同一参考接两次会叠加。直接选文件无需安装第三方插件。
  - 将 `options` 接到 **Tela Ref2VA Sampler V2** 或 Ref2VA 模式的 **Tela Segment Sampler**。一采和原生放大由 Tela 直接读取文件。独立二采（`input latent`）和续接回放由插件把 RefMod 追加在普通参考之后，打包进 H3 请求。音频 RefMod 只提供参考，不会替换原音轨。FL2VA 不支持 RefMod。旧版 **Persona Pack** 仍只在带锁帧的一采生效。
- [Ref2VA RefMod 独立二采 V2](example_workflows/Tela%20Ref2VA%20RefMod%20Two%20Stage%20V2.json) 将**同一个 RefMod Options 输出接到两个采样器**。一采用 Pika 6，LMS 将 AV latent 的宽高各放大两倍，二采用 Ref2VA、Euler 3 步、降噪 0.2 精修画面。合成视频时保留一采原音轨。想单独调二采强度，从 Preview Settings 另接一个 RefMod Options 到二采。串联两个 RefMod 节点会叠加参考。

### 怎么看一个 RefMod 里有哪些素材？

白猫放映室只用了 **一个文件**。选中后，节点底部显示 `Picture × 1 · Audio × 1 · Video × 0`。没有接其他参考时，提示词中的 `<Picture 1>` 对应白猫图片，`<Audio 1>` 对应声样。提示词还要写明由谁说话，以及具体台词。

下图另加了一个视频文件和一个音色文件，演示多文件统计。第二行的 `copies` 设为 2，文件里仍然只有一段视频，因此合计为 **1 张图、2 段音频、1 段视频**。

<img src="assets/examples/refmod-files.png" width="424" alt="Tela RefMod Options 中三个文件的图片、音频、视频数量与合计">

**一个文件可以包含多项素材。** [Tela v0.5.25 的 v5 组合包](https://github.com/sfumato-ai/tela/blob/v0.5.25/docs/cli.md#reusable-latent-modules-tela-refmod--refmod)最多容纳 256 项。节点可以继续添加文件，实际消耗随参考内容和副本数增加。混用普通参考和多个 RefMod 时，表格只统计本节点选中的文件，不能直接当作整条工作流的提示词编号。

## Ref2VA 多帧钉帧

把 **Tela Ref2VA Frame Pins** 接到 **Tela Ref2VA References** 的 **Frame Pins** 插口，并将 **Tela Ref2VA Sampler V2** 的 **Start From** 设为 `empty latent`。`Consecutive` 只需设置起始帧，三张图从 0 开始就会依次钉在第 0、1、2 帧。`Custom` 可按批次顺序指定不连续的帧号，例如 `0,12,24`。不同来源、尺寸各异的单图可以通过串联多个 Frame Pins 节点接入。所有帧号必须在成片范围内，且不能与其他钉帧或首尾帧重复。

**分段续接只需在 Tela Ref2VA Tail Pins 上设置一次 `overlap_frames`（重叠帧数 N）。** 默认 3，可改为 1、5 等，设为 0 可对比直接拼接。节点按 A 段的实际长度取最后 N 帧，引导 B 段的第 0 至 N−1 帧。把同一节点的 **Overlap Frames** 输出接到 **Tela Join H3 Segments**，它会保留 A 的全部画面，再接上 B 去掉重叠后的画面，音频按 24 fps 同步裁切。N 最多等于 A 的帧数，并且要给 B 至少留一帧。更改 H3 段长后无需重算裁切位置。

将示例中的猫图换成自己的参考图，也可以在 **Reference Video** 插口额外接入环境或运镜参考。钉帧提供画面和运动线索，接缝的视觉效果和音轨是否顺畅取决于两段的实际输出。[打开可配置的 V2 分段续接工作流](example_workflows/Tela%20Ref2VA%20Frame%20Pins%20V2.json)

## 从上一段的视频 latent 续写

将上一段采样器的 **Video Latent** 或 **AV Latent** 接到 **Tela Prepare Continuation 🐑**。选择要保留的历史帧数（5、22、39……）和要新增的帧数（17 的正整数倍）。例如，22 帧历史加 221 帧新内容，会生成 243 帧的目标段。把 **samples** 接到 **Tela Ref2VA Sampler** 的 `input latent`，使用新段提示词，新增画面从噪声生成时将降噪设为 1。把 **overlap_frames** 接到 **Tela Join H3 Segments**，最终只追加新增的 221 帧。下一段始终从本条链刚采样出的 latent 取历史。

时间遮罩在采样时保护已有的视频 latent。独立解码两个段时，即使重叠 latent 相同，像素也可能因视频 VAE 的时间上下文发生变化。若需要本段对白，将同画幅、同总帧数、含该段声音的 **AV Latent** 接到可选的 **target_av**。续写会保留其中的音频；不接时输出静音。仅有角色参考音频时，可先用该段提示词和参考素材生成带声的 AV Latent，再把它用于续写。原有普通 latent 的二采保持原用法。

分段二采时，把上一段**二采完成的 Video Latent** 接到 **previous**，把当前段**一采放大后的 AV Latent** 接到 **target_av**。打开 **keep_target_video**，将输出接入 FL2VA 或 Ref2VA 采样器，选择 `input latent`。二采会锁住重叠部分，其余帧从一采放大的画面继续细化。拼接时裁掉重复的历史，再统一解码。

要让视频 VAE 在接点两侧都看到前后画面，可以先拼视频 latent 再统一解码。保留 A 段全部 latent，用 **LatentCut** 沿 `t` 轴去掉 B 段已重叠的开头，用 **LatentConcat** 沿 `t` 轴追加新部分，后面的段按同样方式追加。历史为 N 个像素帧时，跳过 `2 + 5 × ((N − 5) / 17)` 个 latent 时间步。例如 22 帧对应 7 步。最后用 **VAE Decode** 解码整条时间轴，配上 **Tela Join H3 Segments** 拼好的音轨。使用 Tela v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 和 v0.6.1 的 INT8 权重时，原生一采可选 INT8 ConvRot 视频 VAE，续写和最终解码可单独选择 ComfyUI 支持的 FP16 视频 VAE。

## 什么时候用 Tela Segment Sampler 🐑

直接生成视频时，使用 **Tela FL2VA Sampler** 或 **Tela Ref2VA Sampler**。V1 和 V2 都会解码出 `images`，同时返回 `audio`、`video_latent` 和 `av_latent`。画面帧和音轨可以直接接 **Create Video**。

**Tela Segment Sampler** 在同一个节点内选择 FL2VA 或 Ref2VA，使用 V2 的模型、参考和设置节点。它跳过成片画面解码，输出 `video_latent`、`audio`、`av_latent` 和 `render_calls`。需要分段续接时，接入同阶段上一段的 `previous` 并设置 `history_frames`。输出保留重叠区，由后续节点统一裁切、解码和组装。

[打开两段续接示例「屋顶追蝶」](example_workflows/Tela%20Segment%20Sampler.json)。无需外部素材。选好本机模型和 8 步 LoRA，使用 FP16 视频 VAE 解码。两个 FL2VA 采样器各生成 124 帧，A 的 `av_latent` 接到 B 的 `previous`。左侧的整数同时控制 B 继承的帧数和 **Tela Join H3 Segments** 裁掉的帧数。默认 22 帧，输出 226 帧、24 fps 的 MP4，约 9.42 秒。可改为 5、39 等有效值。

**只续画面。** B 段默认使用 `video_only`。把 A 的视频或 AV latent 接到 B 的 `previous`。使用 Tela v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 和 v0.6.1、共用模型、漂移控制为 `off` 或 `anchor` 且不接 Keep Audio 时，B 自动用一次渲染续画面并生成新声音。重叠区使用 Audio VAE 编码的静音，拼接时仍需裁掉。对白按新增帧数安排。

旧工作流无需改线。旧运行时、不同的续接模型或 Keep Audio 仍会先准备固定音轨再续画面，动态遮罩仍逐步回放。普通续接的生成方式已改变，即使种子相同，重新生成的音画也可能与旧版不同。

**音画续接**。把 A 的 `av_latent` 接到 B 的 `previous`，选择 `audio_video`，建议先试 39 帧（1.625 秒）。Tela v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 和 v0.6.1 在一次渲染中保留重叠区的音视频 latent，并一起生成后续音画。`audio_only` 仅继承声音。两者都需要 A 的 AV，不接 Keep Audio。重叠区 latent 一致仍可能听到接缝，建议回听对白和音乐。二采沿用本段一采音轨。

**Ref2VA 角色音色。** 有参考图片或视频时，单次续接可接多段声样，通过 V2 参考节点最多 16 段，`audio_only` 也支持。音画续接建议共用一套模型配置。即使 `continuation_model` 只更换视频 VAE，也会触发分开采样。成片解码仍可单独选 VAE。v0.5.19、独立续接模型或动态遮罩使用固定音轨继承声音，这时不能再接独立声样。

如果要先审一采、稍后再放大，使用 H3 Engine 或自己的保存节点存下未裁切的 AV Latent 和原始音轨。二采时将放大后的 AV Latent 接到 `samples`，将原始音轨接到 `original_audio`，选择 `input latent`。详见[单段接口与输出顺序](SEGMENT_API.md)。

**长镜头的明暗和纹理漂移（实验）**。在一采续接段的高级选项中选择 `drift_control`。默认 `off` 沿用旧工作流。先试 `anchor`，将第一段的 `video_latent` 或 `av_latent` 接到后面各段的 `anchor_latent`，`previous` 仍接各自的上一段。它逐渐调整新增画面的 latent 统计量，不增加渲染次数。强度过高可能变暗或出现颗粒。

`dynamic` 按 Euler 的每一步调整历史遮罩，`dynamic_anchor` 再叠加上述约束。两者均可能改变背景内容，8 步续接在两个版本均需 9 次原生调用。首段和二采保持 `off`。详见[适用范围与代价](SEGMENT_API.md#drift_control)。

**多段共用设置**。三段示例使用 **Tela Continuation Settings 🐑**，接入共用画布后同时控制 B、C 两段的模式、重叠帧数、漂移校正和裁切。各段的 `previous` 接紧邻的上一段，`anchor_latent` 可一直连接 A 段。一采漂移校正只接 B、C。独立二采沿用相同的续接模式和重叠帧数。只需要共享漂移模式和强度时，也可以使用 **Tela Drift Control 🐑**。

### 保存后再续接

**使用 RefMod 时选 [Ref2VA 存档与续接](example_workflows/Tela%20Ref2VA%20RefMod%20Save%20and%20Resume.json)**。两段共用一份 RefMod。选择自己的角色图音合包，修改两段提示词。第 2 步从 `latents/Tela/RefMod/` 选择 `Cinema_A_video_*.latent` 和 `Cinema_A_audio_*.latent`。FL2VA 示例不支持 RefMod。

[FL2VA 保存与续接](example_workflows/Tela%20Segment%20Save%20and%20Resume.json) 和 Ref2VA 示例都用原生 Save Latent 保存，再从 ComfyUI 的 `output` 直接读取。**左侧共用设置保持开启，每次只开 A、B 中的一组**。示例使用 Pika 6 步，每段 124 帧。

1. **运行 A 并看片。** B 默认静音。选好本机模型与解码器后运行，检查 A 的 MP4。工作流用 Separate AV Latent 拆分画面和声音，分别交给 Save Latent 保存。
2. **切换到 B 并选择存档。** 框选 A 组全部节点按 `Ctrl+M` 静音，再用同样方法启用 B。在任一 **Tela Load Latent From Output 🐑** 上点击 **Refresh Latents**，两个列表都会更新。从 `latents/Tela/` 分别选择同一次运行的 `A_video_*.latent` 和 `A_audio_*.latent`。
3. **只运行 B。** 保持画布尺寸不变，修改 B 的提示词后运行。Concat AV Latent 将恢复的音画传给 B 的 `previous`。

从 `input` 根目录加载时，可将两个读取节点换成 ComfyUI 原生 **Load Latent**，接回原来的画面和声音端口。旧工作流仍可照常使用。

默认重叠 39 帧，拼接预览共 209 帧。B 同样会保存两份 latent。继续下一段时，换成这对文件并更新提示词，保持 A 静音。每次只拼接相邻两段。原生文件只保留两路张量，上一段的声音由音频 VAE 重新解码。如需原始 PCM，请另存音轨。

## 两阶段采样的注意力对比

两个 Tela 采样节点的一采、二采都可以在高级选项中设置 **Attention**。`default` 沿用运行时选择。Tela v0.5.1 在明确指定 checkpoint 时默认使用密集注意力。`dense` 明确关闭 Spark-H3，`spark` 在运行时满足条件时启用 Spark-H3。短序列仍可能走密集注意力。 [Tela 参数说明](https://github.com/sfumato-ai/tela/blob/v0.5.1/docs/cli.md#L714-L715)

**两阶段速度实测。** Windows V9、RTX 5080、Tela v0.5.1，Tela 显存预算为 8 GB。同一条 Ref2VA 工作流生成 107 帧、24 fps，先以 864 × 480 一采，再把 latent 放大到 1152 × 640 后二采。一采用 Pika Ref2VA 搭配 `pika_6`，二采用 TaoMate 搭配 Euler 3 步、降噪 0.2。两个采样节点都选表中的 Attention 档位。用两组种子配对测试，第二组互换运行顺序，表中是两组平均值。

| 注意力 | 一采 DiT | 二采 DiT | 整条工作流 |
| --- | ---: | ---: | ---: |
| `dense` | 29.3 秒 | 28.0 秒 | 118.0 秒 |
| `spark` | 28.4 秒 | 23.1 秒 | 102.3 秒 |

开启 Spark 后，**整条工作流平均省 15.7 秒，约 13%**。DiT 的提速在二采更明显，一采耗时在两组里有波动。

## 采样设置

FL2VA 和 Ref2VA 的一采、二采都可以独立选择采样器和调度器。新选项保持默认值时，已保存的工作流沿用原有设置。

| 采样器 | 推荐起点 | 取舍 |
| --- | --- | --- |
| `euler` | 基础 H3 生成，或对已有 latent 做低降噪二采。TaoMate 示例用 3 步、降噪 0.2。 | 适合作为通用起点。基础模型生成通常比搭配加速 LoRA 要多跑几步。 |
| `lcm` | 明确推荐 LCM 的加速 LoRA。 | 步数和日程按对应 LoRA 的建议设置。 |
| `pika_6` | 对应的 Pika FL2VA 或 Ref2VA LoRA。 | 固定的 LCM 六步预设，降噪 1.0。 |
| `piflow` | 支持 pi-H3 适配器。 | [Tela 的 pi-H3 示例](https://github.com/sfumato-ai/tela/blob/v0.5.1/docs/cli.md#L450-L465) |
| `res_multistep` | 匹配的加速 LoRA，例如 LightX2V Ref2V 四步版。ComfyUI 的 H3 视频模板大多也用它。 | 需要 Tela ABI 5 运行时。长片分成多个窗口时选 `pin`。 |
| `dpmpp_2m`、`res_2s`、`er_sde`、`euler_ancestral`、`dpmpp_2m_sde`、`dpmpp_3m_sde` | 明确推荐其中某个采样器的模型或 LoRA。 | `res_2s` 每步运行模型两次。`er_sde` 和 `dpmpp` 系列分成多个窗口时也要选 `pin`。[Tela 的采样器对照表](https://github.com/sfumato-ai/tela/blob/v0.5.25/docs/cli.md#L798-L816) |

**AnyFlow 2.0 LoRA** 有自己的采样日程，**Scheduler** 菜单里没有。请选择 `euler`，两项 Shift 保持默认值（视频 12、音频 3），再把 **Manual Sigmas（自定义 Sigmas）** 接到 **Sigmas**。T2VA LoRA 填 `1.0, 0.967742, 0.900000, 0.666667, 0.0`，Ref2VA LoRA 填 `1.0, 0.968944, 0.905660, 0.705882, 0.0`。数值取自 [Tela 的表格](https://github.com/sfumato-ai/tela/blob/v0.5.25/docs/cli.md#official-turbo--distiller-knots)。插件没有用这些 LoRA 实测过。

### H3 频谱追踪

用 **Tela Spectral Settings 🐑** 在采样前期降低潜空间分辨率，后期恢复到目标尺寸。需要 [Tela v0.5.23](https://github.com/sfumato-ai/tela/releases/tag/v0.5.23) 或更高版本。原有工作流不接这个节点就不会发送 `spectral` 参数。

- [FL2VA 文生视频](example_workflows/Tela%20FL2VA%20Spectral%20Pika%20V2.json) 和 [Ref2VA 单图参考](example_workflows/Tela%20Ref2VA%20Spectral%20Pika%20V2.json) 使用 Pika 六步、Spark 和自动频谱追踪。Ref2VA 运行前先选择自己的参考图。
- [Crush · Ref2VA 动作迁移](example_workflows/Tela%20Ref2VA%20Crush%20Spectral%20Pika%20V2.json) 使用 [Tela 官方场景](https://github.com/sfumato-ai/tela/blob/v0.5.23/docs/calibration/canonical_scenes.md#L47-L79)。将[角色图](https://huggingface.co/datasets/sfumato-ai/tela-showcase/resolve/main/canonical/refs/dama_sheet_final.png)和[驱动视频](https://huggingface.co/datasets/sfumato-ai/tela-showcase/resolve/main/canonical/guides/guide-crush-3s.mp4)存入 ComfyUI/input。视频提供动作、表情和口型，Keep Audio 保留原声。固定 736×1312、73 帧、种子 1489，切换 Spectral 的 on/off 即可对比。
- [H3 文生图](example_workflows/Tela%20H3%20Image%20Spectral%20V2.json) 将该节点串在 H3 Image Options 和 H3 Image V2 之间。

#### 如何接线

把 **Tela Spectral Settings 🐑** 串在 `options` 链中，接到 H3 的采样或图像节点。下面的模式对应 [Tela 的 spectral 参数](https://github.com/sfumato-ai/tela/blob/v0.5.24/docs/cli.md#L1101)。

| 模式 | 适用场景 | 设置 |
|---|---|---|
| `on` | 第一次使用，建议先从这里开始 | Tela 自动决定何时切换。`delta` 是噪声阈值，默认 0.01。`min_scale = 0` 采用 v0.5.23 默认的 0.65 倍边长，实际潜空间网格会对齐。Tela v0.5.26 起 `delta` 只接受 (0, 0.25]，由 Tela 校验 |
| `fixed` | 对比不同切换时机 | 例如 `0.65@0,1.0@2`。从第 0 步开始以 65% 的高和宽采样，从第 2 步起恢复全尺寸。六步采样中前两步低分辨率、后四步全尺寸 |
| `speed` / `speed fixed` | 自动或手动缩放参考 | 需要 v0.5.24 或更高版本。手动格式同 `fixed`，旧图的固定调度会按运行时自动转换参数写法。Tela v0.5.26 起 `speed` 的 `delta` 同样只接受 (0, 0.25] |
| `off` | 接线不变，做开关对照 | 显式向 Tela 发送 `spectral=off`。固定种子和生成后控制，再切换比较 |

**旧运行时请断开或旁路该节点。** 在 v0.5.20 和 v0.5.22 实测，三个模式都会返回 `unknown option 'spectral'`，包括 `off`。也可以先在 **Tela Check Runtime → Update Tela** 升级到 v0.6.1。

- **低分辨率起步还是原生放大？** Spectral 在同一次采样中调整计算尺度，不需要放大模型。要用 [Pika 4+2 原生放大](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json)，请使用独立示例。Tela 不允许两者同时开启。
- **二采与续接。** 建议只把 Spectral 接到一采或首段的 `options`。已实测 Segment Sampler 首段开启、后两段不接，三段音画续接成功。把 Spectral 传给带视频遮罩的续接段时，普通和动态遮罩均被 Tela 拒绝。
- **窗口与引导。** Window Settings 可保持自动（Window Frames 为 0，Force Single Pass 关闭）。指定正数帧数或打开 Force Single Pass 都会发送显式窗口长度，与 Spectral 冲突。自动模式下若实际分窗，Tela 也会拒绝。Guidance Settings 的默认 linear、SLG 关闭可以保留。zero-star、TCFG、非零 CFG Norm 或启用 SLG 会冲突。详见 [Tela 参数校验](https://github.com/sfumato-ai/tela/blob/v0.5.24/native/src/models/h3/options.cpp#L981-L1007) 和 [采样请求校验](https://github.com/sfumato-ai/tela/blob/v0.5.24/native/src/models/h3/dit_spectral.cpp#L160-L175)。插件原样传递选项并显示 Tela 的错误。

#### Spectral 实测效果

**左侧关闭，右侧开启** · Crush 动作迁移 · 固定种子 1489

![Crush 开关对照，左侧关闭，右侧开启](assets/spectral-crush.webp)

这组使用 [Sfumato AI 的原始提示词](https://huggingface.co/datasets/sfumato-ai/tela-showcase/blob/main/canonical/prompts/01_dama_crush_ref2va.txt)，沿用驱动视频原声。两边使用同一角色和动作参考，可以对比转头、眨眼和口型时机。动图为缩小的 12 fps 无声预览。

在 Windows V9、RTX 5080 16 GB、Tela v0.5.23 cu128 上，按 [Tela 的四个测试场景](https://github.com/sfumato-ai/tela/pull/289#issuecomment-7754227621) 运行 Ref2VA INT8 ConvRot、Pika Flex 权重 1、六步、Spark。每条 73 帧、24 fps。每组先预热，再固定输入与种子，开关各运行一次，交替先后顺序。

| 场景 | 输出尺寸 | DiT 去噪，关 → 开 | 整条工作流，关 → 开 |
|---|---|---|---|
| Crush | 736 × 1312 | 40.89 → 32.19 秒 | 53.42 → 40.52 秒 |
| Night Car | 1120 × 864 | 41.00 → 32.93 秒 | 48.00 → 43.35 秒 |
| Milan Café | 736 × 1024 | 20.31 → 16.41 秒 | 29.10 → 22.06 秒 |
| Cara Bed Whisper | 736 × 1312 | 34.95 → 30.89 秒 | 42.27 → 42.66 秒 |
| **四组合计** | | **137.15 → 112.42 秒（减少 18.0%）** | **172.79 → 148.59 秒（减少 14.0%）** |

DiT 一列更直接地反映去噪计算量。完整工作流还受模型加载、缓存、解码和保存影响。例如 Crush 关闭和开启时的加载时间分别为 4.06 秒和 0.87 秒。最后一组去噪更快，整条工作流却多用 0.39 秒。以上为本机单轮观察，固定种子也可能产生不同的动作、细节或生成音轨。

Windows cu134 另测了 FL2VA 的 **TAEH3 Native** 单帧与四帧动画预览，潜空间尺寸切换前后均能收到预览。 另用 Ubuntu WSL2、Linux cu128 和插件的原生 worker 完成 FL2VA 频谱追踪测试，输出 672 × 384、56 帧、32 kHz 双声道音频及音视频 latent。WSL2 测试直接调用 worker，未覆盖 Linux 下完整的 ComfyUI 安装和前端。

### 自定义调度和接线

- **Scheduler** 在采样节点的高级选项里。用匹配的加速 LoRA 时，建议先用 `default`。想换日程，可选 `simple`、`karras`、`exponential` 等 ComfyUI 调度器，无需再加载一份模型。
- **Sigmas** 可接 **Manual Sigmas（自定义 Sigmas）** 或其他兼容的 ComfyUI `SIGMAS` 输出。接线后，序列优先于 **Scheduler**、**Steps** 和 **Denoise**。序列应在 `[0, 1]` 内严格递减，并以 `0` 结束。
- **Sampler Override** 可接设为 `euler`、`lcm` 或 `res_multistep` 的 **KSamplerSelect**，接线后替代 **sampler** 菜单里的选择。V2 和 Segment Sampler 的菜单已有 `res_multistep`，只有 V1 需要这样接入。使用 Tela ABI 5 运行时时，可以用 `res_multistep` 搭配为它训练的 LoRA。它支持单窗和 `pin` 分窗，带参考视频的长片可能自动选到 `average`。遇到冲突时可以缩短片长、在显存足够时强制单窗，或切换至 Euler 等支持该模式的采样器。pi-H3 使用的 `piflow` 直接在 Tela 节点里选。[Tela 分窗和采样器说明](https://github.com/sfumato-ai/tela/blob/v0.5.8/docs/cli.md#long-videos--context-windows)
- **Audio Shift** 同时作用于一采和二采，默认值是 `3.0`。旧工作流缺少该字段时也使用 `3.0`。

### 实时预览和显存预算

- **H3 Image V2** 可在采样过程中显示预览。四份 [H3 Image 示例](example_workflows/Tela%20H3%20Image.json)均已接入 **Tela Preview Settings**，使用 Latent2RGB，长边 512 像素，刷新间隔 1 秒。已有的 H3 Image V2 工作流可将该节点串入 options，打开 **Live Preview**。帧数和播放帧率只对视频生效。最终成图仍由所选的 Image VAE 解码。
- 在 **Model Residency** 允许时，H3 Image V2 在 H3 常驻进程上渲染，连续出图不再每张重新加载模型，见[模型驻留](#模型驻留)。没有常驻进程时（Release After Run 且无运行中的进程、不支持常驻的环境），关闭预览的渲染沿用 `tela render`，开启 Live Preview 仍走一次性原生进程；旧版 Tela Image 节点始终使用 CLI。选择 TAEH3 Native 时，显存预算不足可能导致 Tela 跳过预览。Latent2RGB 无需额外权重。
- **视频采样**的 Live Preview 默认关闭。使用 Tela ABI 4 或 5 从 `empty latent` 开始采样时，打开它可显示**刷新间隔**（默认 1 秒）、**预览长边**（256 px）、**预览帧数**（1）和**预览解码器**。帧数大于 1 时会播放无声动画，并显示**播放帧率**（12 fps）。每次更新预览当前采样窗口。
- **Latent2RGB** 是默认预览解码器。把 `taeh3.safetensors` 放进 `models/vae_approx`，再从 **Preview Decoder** 选择它，即可在 CPU 上用 Tiny VAE 解码一小段预览。Tiny VAE 不可用时回退到 Latent2RGB。
- **VRAM Budget** 默认是 `auto`，也可选 `24gb` 和 `32gb`。V2 选择 `Custom` 后分别设置数值和单位，例如 `7230` 和 `MB`。V1 仍可填写 **Custom VRAM Budget**。Windows 上有工作流通过了 `3gb` 和 `4gb` 实测。低显存预算可能增加主机内存用量，本次 Linux RTX 3060 实例有 24 GiB 主机内存，`3gb` 测试时因主机内存不足中止。ComfyUI 的条件编码和 VAE 解码另有显存开销。

**安装要求**。Windows x64 或 Linux x86_64，需要支持 CUDA 的 NVIDIA 显卡和兼容驱动。 [Sfumato Tela 项目](https://github.com/sfumato-ai/tela)

### 模型驻留

点击 **Check Runtime** 查看 `Model residency`。`Available in Automatic mode` 表示允许跨任务复用模型，当前是否已有模型加载取决于任务和显存情况。`One-shot` 表示每次任务单独启动进程，括号内会说明原因。

每次渲染前，插件会检查 ComfyUI 已加载的模型，仅在常驻进程所在的 GPU 上腾出显存。采样器在同一段内复用 VAE，结束后释放本段持有的引用。插件不额外全局缓存文本编码器。

默认情况下，每次 Tela 任务前都会卸载全部 ComfyUI 模型，任务后 ComfyUI 再重新加载自己的 VAE 或文本编码器。设置了显式 **VRAM Budget** 时，可在 **Tela Runtime Settings** 的高级选项开启 **Keep ComfyUI Models**，只释放该预算加 2 GiB 余量：能与 Tela 共存的 ComfyUI 模型继续驻留。ComfyUI 先卸载自己的模型；仍然不足时（例如运行 Ideogram 等命令行节点），空闲的 H3 常驻进程才改为 park 而不是关闭。已 park 的常驻进程仍保留进程和转存到主机内存的权重，主机内存需同时容纳它和命令行进程；主机内存紧张时请选择 Release After Run。常驻进程处于热状态时，插件只请求 ComfyUI 释放 2 GiB 余量：进程仍保留权重，且本次任务要么除逐次渲染输入（首尾帧、RefMod、pins）外引擎选项完全相同，要么是两阶段采样器在同一 checkpoint、LoRA、显存 / 内存预算和 Text Refiner Residency 上的精修阶段。park、上一次任务开了 One Shot、更换 checkpoint / LoRA / 预算 / Text Refiner Residency，或在精修阶段之后再做生成（此时 Tela 要重新加载文本编码器和 VAE）都会重新请求完整预算（GPU 行为待实测）。Text Refiner Residency 选 host 时只作用于生成阶段，因此带该设置的两阶段工作流在精修阶段总是请求完整预算。预算为 `auto`、V1 节点，以及仍然完整卸载的 Create RefMod 不受此开关影响。H3 Image V2 在常驻进程、一次性进程和命令行回退三条路径上都遵循该开关。请选择足够覆盖任务的预算；开启后如果 Tela 报显存不足，请调高预算或关闭该开关。

使用 Tela v0.5.19、v0.5.20、v0.5.22、v0.5.23、v0.5.24、v0.5.25、v0.5.26 或 v0.6.1，且启用兼容的 ComfyUI 显存管理时，默认选项 **Automatic（自动）** 会在显存允许时保留视频采样和 H3 Image V2 的进程与模型。没有接 Tela Runtime Settings 的 H3 Image V2 工作流同样如此，出图后常驻进程和权重继续保留；要恢复以前每张图单独启动进程的方式，请串入 Tela Runtime Settings 并把 Model Residency 设为 Release After Run。**Release After Run（运行后释放）** 在每次采样结束时关闭进程。旧工作流中的 `Follow Server Default` 现在按 Automatic 执行。以前设置了 `MIE_TELA_RESIDENCY=release` 的用户，请在工作流中选择 Release After Run。

所选的模型文件大小或修改时间变化时，常驻进程会自动重启，例如重新训练 LoRA 并保存为同一个文件名之后。工作流没有任何改动时，ComfyUI 仍会直接返回缓存的结果，请同时更换种子。

采样时点 **Cancel（取消）**，Tela v0.5.22 及更新版本会停止渲染，常驻进程和已加载的模型都会保留。Tela 最多做完当前这一步就会停下。加载模型、LoRA 和文本编码器，编码参考素材，以及解码，则会先做完。如果 10 秒后 Tela 仍未停下，或者再点一次取消，插件会关闭该进程，下次采样重新加载模型。Release After Run 和更旧的 Tela 会立即关闭进程。要释放空闲进程占用的内存，请在 ComfyUI 中卸载模型。

ComfyUI 加载文本编码器、放大模型或 VAE 时可能需要回收显存。如果 Tela 在 15 秒内没有确认释放，插件会记录 `Could not park Tela after … s; closing worker` 并关闭该进程。下次采样会重新加载模型。看到这条警告时，先看任务最终是否成功。若每段都在等回收，可试用 **Release After Run**。

**Check Runtime** 还会输出 `Resident workers` 一行，统计本次 ComfyUI 会话中每个常驻进程 park 的次数、关闭的次数和原因，以及最近一次让位事件及其耗时。park 调用 Tela 的 `tela_free_vram`：引擎释放显存，但进程保留，下次采样时重新加载。ComfyUI 的显存申请只要空闲显存不够，无论申请多小都会让常驻进程 park，与 0.24.8 相同。**Details** 的最后一行是插件版本，反馈问题时请把 Details 一并复制。

V2 在 **Tela Runtime Settings** 里设置 **Model Residency**，将 **Options** 输出同时接给一采、二采。V1 在采样节点的高级选项内设置。选项随工作流保存。较旧的 Tela 或不兼容的 ComfyUI 显存管理沿用每次采样独立启动进程的方式。

ComfyUI 的「卸载所有模型和缓存」也会释放 Tela，当前工作流里没有 Tela 节点时同样生效。正在采样的任务会先完成并写出结果。直接申请 GPU 显存的第三方节点仍可能先遇到显存不足。Tela 释放后可重新排队。

### 主机内存与性能提示

展开 **Tela Runtime Settings** 的高级选项即可设置 **One Shot** 和 **Preload Codecs**。一采、二采可以共用同一条 `options`。

长视频或原生放大在采样、解码时系统内存紧张，可以试试 **One Shot → on**。Tela 会在各阶段用完权重后尽早释放，例如编码完成后释放 H3 文本编码器。即使选择 **Automatic** 常驻，下一次生成也可能需要重新加载权重。**Release After Run** 在整次任务结束后才关闭进程。只把 **Preload Codecs** 设为 `off`，无法保证为新提示词加载的文本编码器在编码后立即释放。

| 选项 | 使用建议 |
|---|---|
| **One Shot** | `default` 和旧工作流缺参时均不传此选项，沿用 Tela 默认行为。`on` 传入 `one-shot=on`，在 Tela 内优先于编解码器预加载。`off` 显式关闭 One Shot。仅影响 Tela 自己加载的模型。 |
| **Preload Codecs** | 一采和原生放大时，`default` 沿用 Tela 配置（含 `TELA_PRELOAD_CODECS`），`on` 请求 Tela 将自己的文本编码器和 VAE 留在系统内存，`off` 关闭预加载。这个开关不控制 ComfyUI 单独加载的编码器和 VAE。 |
| **RAM Budget** | `auto` 沿用 Tela 配置（含 `TELA_RAM_BUDGET`）。也可选 `Custom` 并设置 48 GB 或 49152 MB，为 Tela 提供系统内存预算。显存仍由 **VRAM Budget** 控制。请为 ComfyUI 和系统留出内存。 |
| **Keep ComfyUI Models** | 高级选项。关闭时沿用原行为，Tela 启动前卸载全部 ComfyUI 模型。开启并设置显式 **VRAM Budget** 时，只释放该预算加 2 GiB 余量，让 ComfyUI 的 VAE 和编码器尽量留在显存中。ComfyUI 先卸载自己的模型，仍然不足时空闲的 H3 常驻进程才会 park。已 park 的常驻进程仍保留进程和转存到主机内存的权重，主机内存需同时容纳它和命令行进程；主机内存紧张时请选择 Release After Run。预算为 `auto` 时不生效。 |

**独立二采（`input latent`）和续接中的采样回放（Replay）** 由 ComfyUI 负责文本编码等操作。Tela 的 **RAM Budget** 只对 Tela 自身生效，**Preload Codecs** 也无法让 ComfyUI 加载的文本编码器和 VAE 常驻内存。

从 0.18.1 起，采样回放会自动关闭 Tela 的预加载，即使环境变量已开启该选项。若仍使用 0.18.0 并遇到 [tokenizer not found](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/10)，可暂时把二采的 Preload Codecs 设为 `off`。

**Tela 写入的文件**　Tela 把编码过的提示词（最多 1 GiB）和转换后的文本编码器保存在 `~/.cache/tela`，通常位于系统盘。首次使用 `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` 渲染时，会多出约 15 GB 的转换副本，之后直接读取这份副本。系统内存不够时，Tela 还会通过其中的 `spill` 子目录读写权重。要换到其他磁盘，请在启动 ComfyUI 前设置 `TELA_CACHE`（整个目录）或 `TELA_SPILL_DIR`（仅 `spill`），并选择空间充足的高速磁盘。ComfyUI 关闭后可以删除该缓存，Tela 需要时会重新生成。

**阅读日志**　采样结束后查看 ComfyUI 控制台的 `Memory summary`。只显示该次运行中 Tela 实际报告的指标。

- `file-backed weights` 是映射到模型文件的权重量，实际读盘量取决于系统缓存。若模型盘持续繁忙且出现 `OFF(branch_lora)`，INT8 模型可将 **Tela Add LoRA** 设为 `auto` 再比较。新的示例已用 `auto`，旧工作流仍保留保存的模式。
- `text encoder evictions` 是文本编码器从显存换出的次数。预加载到系统内存后仍可能发生换出。若看到 `preload_codecs degraded to disk`，检查可用内存和预算。若看到 `heap_host_pageable`，主机到显卡的传输可能变慢，可关闭预加载再对照。

### 性能与精度调优

**Tela Tuning Settings** 可以再向 Tela 传递九个选项。把它接到 `options`，或与其他设置节点串联。每个控件默认 `default`，不传参数，由 Tela 决定。选中带数值的模式后会显示对应数值。除 CUDA Graph 外，选项生效后，同一种子的画面可能不同。

所有带 `options` 的渲染节点都会传递这些选项。模型不支持某个选项时，Tela 通常会报错说明。**Attention Precision** 对 Ideogram、RelayVSR 和 SeedVR2 不起作用，**Text Encoder Precision** 对 RelayVSR 和 SeedVR2 不起作用，这两种情况 Tela 不会提示。**Video Decoder Precision** 对 H3 Image V2 不起作用（它用图片 VAE 解码），也不影响 Segment Sampler 的画面（由 ComfyUI 解码）。二采重放已编码的参考，并由 ComfyUI 编码和解码，因此 **Reference Tokens**、解码器精度和文本编码器精度在二采不起作用。

| 控件 | Tela 参数 | 作用 |
|---|---|---|
| **CUDA Graph** | `--cuda-graph auto\|on\|off` | 将去噪步骤捕获为 CUDA Graph。开启与否输出相同。显存放不下全部 DiT block、需要流式加载时（16 GB 显卡通常如此），Tela 会关闭它，并在日志中写明 `cuda_graph=OFF(streamed_blocks)`。 |
| **QKV Chunk** | `--qkv-chunk auto\|off\|N` | 将注意力投影分块计算。Custom 填 64 的倍数。分块越小，长视频的显存峰值越低。 |
| **Spark Tuning** | `--spark-topk`、`--spark-warmup`、`--spark-min-rows` | 用于 Attention `spark`。Custom 同时传递三个值，初始为 Tela 的默认值 0.2、0.2 和 12288。 |
| **Block Reuse** | `--reuse on\|off`、`--reuse-blocks`、`--reuse-anchor`、`--reuse-schedule` | 跨步复用参考图、引导视频和参考音频的 KV，没有这些素材时不起作用。首帧和尾帧不算。Blocks 填 `0` 时沿用 Tela 的 60% DiT block。分窗渲染，或使用 Spectral、LiteCa 时，Tela 会跳过复用。 |
| **Attention Precision** | `--quant attn=fp8\|int8\|fp4` | Tela 会按显卡选择 `fp8` 或 `int8`。`fp4` 需要 Blackwell 显卡和 Tela v0.5.1 或更新版本。 |
| **Video Decoder Precision** | `--quant vae-video-dec=int8\|int8:bf16\|int4\|fp16` | 作用于所选视频 VAE。`int8`、`int8:bf16` 和 `int4` 需要 INT8 文件，`fp16` 需要 FP16 文件。`int4` 以解码质量换显存，需要 RTX 30 或 40 系显卡。需要 Tela v0.5.8 或更新版本，`fp16` 需要 v0.5.22。 |
| **Text Encoder Precision** | `--quant text=auto\|int8\|int4\|w4a8\|w4a16\|nvfp4\|nvfp4a8\|bf16` | Tela 会从所选文件读取精度，只在需要强制某条路径时设置。`w4a16` 需要 Tela v0.5.22 或更新版本，除 `int8` 和 `int4` 外的其他取值需要 v0.5.1。 |
| **Reference Tokens** | `--ref-tokens full\|codec\|pcrg` | 接入引导视频时剪枝参考 token：`codec` 作用于引导视频和参考图，`pcrg` 只作用于引导视频。`codec` 需要 Apply Mode 为 `ref` 的 CodecOPSD LoRA，`pcrg` 无需 LoRA，还会对全部 block 开启复用，并取代 Step Cache 的 `tea` 或 `taylor`；已设置复用或使用 LiteCa 时除外。分窗渲染时 Tela 会拒绝这两种模式。 |
| **Reference Cache** | `--ref-cache off\|auto\|dna` | 跨步缓存参考 token。缓存生效时作用于全部 block，Block Reuse 的设置不起作用。需要 Tela v0.5.1 或更新版本。分窗渲染，或使用 Spectral、LiteCa 时，Tela 会跳过缓存。 |

### Windows 实测与设置建议

**建议先用 LoRA `auto`、Preload Codecs `default`、RAM Budget `auto`。** 旧工作流如果保存了 `branch`，升级后要在 **Tela Add LoRA** 里手动改为 `auto` 才会启用自动选择。叠加多个 LoRA 时，任一保留的 `branch` 都可能让 INT8 融合优化保持关闭。

针对 [Issue #9](https://github.com/MieMieeeee/ComfyUI-Mie-Tela/issues/9)，我们在 Windows V9、RTX 5080 16 GB、Tela v0.5.20 cu128 上测试了水墨猫短片。使用 FL2VA Pruned INT8 ConvRot、Pika FL2VA（强度 1.0）、`pika_6`、种子 77、320 × 192、22 帧，显存预算为 `8gb`。

| 顺序 | LoRA | Preload Codecs | RAM Budget | 节点用时 | DiT 用时 | 运行情况 |
|---|---|---|---|---:|---:|---|
| 1 | `branch` | default | auto | 27.32 秒 | 17.8 秒 | 冷启动，映射权重 11.85 GiB |
| 2 | `auto → fold` | default | auto | 16.40 秒 | 4.3 秒 | 同一进程重新配置，映射权重 0 GiB |
| 3 | `auto → fold` | on | 56gb | 46.06 秒 | 14.9 秒 | 重新配置，出现 `heap_host_pageable` |
| 4 | `auto → fold` | on | 56gb | 12.79 秒 | 9.4 秒 | 更换提示词，复用引擎，仍出现该提示 |
| 5 | `auto → fold` | off | auto | 28.94 秒 | 4.4 秒 | 恢复原提示词，取消自定义内存预算 |
| 6 | `auto → fold` | default | auto | 7.73 秒 | 4.4 秒 | 恢复默认值 |

依次运行时，首次加载、引擎重配和缓存命中都会影响节点用时。第 2 次启用了 `quant_norm` 和 `swiglu_quant`，所以无法把时间差全部归因于磁盘。Windows 文件映射策略仍由 Tela 决定。**开启预加载不保证提速**，建议在同一设置下连续换提示词测试，并分别记录首次和后续用时。

同一种子下，`branch` 和 `fold` 的猫在片尾姿态略有不同。另一次对照中，`auto` 与手动 `fold` 生成的 22 帧逐像素一致。还用 TaoMate 验证了 Ref2VA 二采，并抽测了 Pika + Character Swap 双 LoRA、FL2V Turbo 和 Ref2V Turbo。这组数据仅覆盖 Windows。

## Windows 安装

1. 在 **Mie V9 启动器**或 **ComfyUI Manager** 里通过 Git URL 安装 [MieMieeeee/ComfyUI-Mie-Tela](https://github.com/MieMieeeee/ComfyUI-Mie-Tela.git)。管理器会执行插件的安装脚本。部分 Manager 设置会等到下次启动 ComfyUI 时执行。
2. 安装器会下载并校验已验收的 Windows x64 官方包，目前为 **v0.6.1（cu128）**。运行时按版本保存在插件内的 `.runtime/`。
3. 启动 ComfyUI，添加 **Tela Check Runtime 🐑**，点击 **Check Runtime**。节点在当前 ComfyUI 服务器上检查运行时文件，并试启动 Tela 验证 CUDA。缺少运行时时，打开 **Update Tela** 查看下载链接和安装指引。显示 **Runtime ready** 后，导入示例工作流并选择模型和参考素材。

手工安装时，把仓库克隆到 `ComfyUI/custom_nodes`，再用 ComfyUI 自带的 Python 在插件目录执行 `python install.py`。以下命令适用于标准 Windows 便携版，请在插件目录执行。

```powershell
..\..\..\python_embeded\python.exe install.py
```

### 自动下载太慢或失败

**GitHub 镜像**　启动 ComfyUI 前设置环境变量 `GITHUB_ENDPOINT`，例如 `https://gh-proxy.com/https://github.com`，Tela 和 FFmpeg 就会先从该镜像下载。镜像失败或文件不符时，插件改从 GitHub 重新下载。ComfyUI 日志会显示实际使用的服务器。ComfyUI-Manager 也读取这个变量，启动器可能已经设置。地址须以 `https://` 开头。镜像只是速度慢时不会自动切换。用 **Update Tela** 下载时，点击 **Cancel download（取消下载）** 即可停止。**Install FFmpeg** 和首次安装没有这个按钮，请直接关闭 ComfyUI 的控制台窗口。然后去掉该变量，重新启动 ComfyUI。也可以用 `HTTPS_PROXY` 设置 HTTP 代理。

1. 如果 Python 提示 TLS 证书错误或下载卡住，结束当前安装任务，下载当前插件支持的 `tela-windows-x86_64.zip`。文件名无 CUDA 后缀的归档就是 cu128 版；上游同时提供 `tela-windows-x86_64-cu128.zip`，两种文件名插件都能识别。夸克网盘会持续更新 Windows 和 Linux 的离线包。 [Tela v0.6.1 官方发布页](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1) · [夸克网盘离线包](https://pan.quark.cn/s/bdd6b7526ce2)
2. 保持 ZIP 原样，放到**插件根目录**，和 `install.py` 同级。之前的下载半成品无需手动清理。
3. 重启 ComfyUI。首次离线安装推荐用 **v0.6.1 cu128** 和上面的原始文件名。启动时按 SHA-256 识别清单中的包，已有可用的托管版本时会保留当前版本。已有安装要升级或切换到 cu134，请用 **Tela Check Runtime 🐑 → Update Tela**。

## Linux 安装

1. 通过 **ComfyUI Manager** 安装插件，或将仓库克隆到 `ComfyUI/custom_nodes`。手动安装时，激活 ComfyUI 使用的 Python 环境，再在插件目录执行 `python install.py`。
2. 首次安装会下载并校验 **Tela v0.6.1（cu128）**。离线安装时，将 v0.6.1 的 `tela-linux-x86_64.tar.gz`（或 `tela-linux-x86_64-cu128.tar.gz`）完整归档放到 `install.py` 同级目录，然后重启 ComfyUI。若 Python 环境下载时报 TLS 证书错误，也可按这个步骤离线安装。 [Tela v0.6.1 官方发布页](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1) · [夸克网盘离线包](https://pan.quark.cn/s/bdd6b7526ce2)
3. 添加 **Tela Check Runtime 🐑**，点击 **Check Runtime**。确认 CUDA 初始化成功后，再运行工作流。

### 使用本地运行时

**Check Runtime** 只检查当前环境。点击 **Update Tela**，按下面的说明选择安装方式。节点会显示当前版本和目标版本，确认后才会安装或切换。点击 **Cancel** 或 3 分钟内未确认，当前版本保持不变。选择保存在服务器上，不随工作流分享。

- **Install / update（普通升级）** 适合首次安装或日常升级。选择 CUDA 构建后，插件会自动下载并安装清单内推荐版本。连接或下载缓慢时，在发起更新的面板点击 **Cancel download（取消下载）**。取消完成后，当前运行时保持不变，临时下载会被清理。可重新下载或改用 **Import archive**。下载结束进入校验后，取消按钮会消失。

- **Import archive（导入压缩包）** 适用于 Windows x64 的 ZIP 和 Linux x86_64 的 TAR.GZ。可从局域网浏览器上传，选择与服务器系统匹配的[清单内官方包](runtime_release.json)。插件根据 SHA-256 识别版本和 CUDA 构建，验证通过后启用。浏览器选择的原文件保留。放在插件根目录供启动脚本使用的归档仍会在成功安装后清理。
- **Choose tela.exe / Choose tela（选择本机程序）** 适用于已经解压或自行编译的运行时。在服务器桌面通过 localhost 打开 ComfyUI，选取可信目录中的 `bin/tela.exe` 或 `bin/tela` 并确认。请保留原目录、动态库和 assets。插件会检查版本、ABI、资源和 CUDA。在 **Update Tela** 中点 **Disconnect（取消指定）** 可恢复自动选择，不删除本地文件。

无桌面环境或 Linux 缺少 Tk 时，在启动 ComfyUI 前设置 `TELA_EXECUTABLE` 指向可执行文件。这个环境变量优先于按钮选择。手动指定期间请自行更新运行时。

**ARM64 等架构仅支持尝试手动指定**。需要 Windows 或 Linux 下与本机 Python 进程架构匹配的原生库，以及清单认可的 Tela 版本和 ABI。自动安装仅提供 x86_64 包。ARM64 尚未实机验证。Windows 版 0.5.25、0.5.26 和 0.6.1 只需 `tela.dll` 作为 H3 引擎库，无需另找 `h3.dll`。

## 检查和安装 FFmpeg

工具已存在但无法启动时，支持的平台仍会显示安装和导入入口。若 Details 指向无效的 `TELA_FFMPEG` 或 `TELA_FFPROBE`，请先修正或取消该环境变量。插件会短暂缓存检查结果，文件变化或安装完成后会重新检查。更新时只自动清理带安装记录、文件完整且未经修改的旧版受管工具。

在 **Tela Check Runtime 🐑 → Check Runtime** 中分别查看 `ffmpeg` 和 `ffprobe`。绿色对勾表示工具能启动，Details 显示实际路径。缺少工具时仍可运行不依赖它们的工作流，`runtime_ready` 继续表示 Tela 引擎是否可用。排查首尾帧报错（例如 `ffprobe: CreateProcessW failed`）时，先补齐这两个工具，图生视频继续使用 `empty latent`。

缺少工具时，Windows 和 Linux x86_64 会提供两种安装方式。只在用户确认后安装，不随插件启动下载。

- **Install FFmpeg** 由 ComfyUI 服务器从 [FFmpeg-Builds](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-11-30-12-45) 下载固定版本。已有可用工具时无需安装。设置了 `GITHUB_ENDPOINT` 时，先从该[镜像](#自动下载太慢或失败)下载。
- **Import FFmpeg…** 在浏览器中选择与 **ComfyUI 服务器** 匹配的原包（[Windows ZIP](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-win64-gpl-8.1.zip) · [Linux TAR.XZ](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-linux64-gpl-8.1.tar.xz)）。保持压缩包原样，重新打包会导致 SHA-256 校验失败。此处只导入 FFmpeg，Tela 本体仍用 **Update Tela** 安装。

两种方式都会先校验 SHA-256，再验证两个程序。工具保存在插件的 `.runtime/ffmpeg/` 下，与 Tela 版本独立，不修改系统 PATH。也可手动将两个程序放进 `.runtime/ffmpeg/bin/`，Linux 需授予执行权限。查找时优先使用 `TELA_FFMPEG` 和 `TELA_FFPROBE` 指定的绝对路径，然后检查服务器 PATH、Tela 可执行文件所在目录和插件管理的目录。旧版 Tela 请保留工具标准文件名。手工修改系统环境变量后重启 ComfyUI。

如果 Windows 拒绝移动安装目录，插件会先重试，再将文件复制到新目录并逐个校验 SHA-256。此处理同时适用于 FFmpeg 和 Tela。若仍提示拒绝访问，请检查运行 ComfyUI 的账户是否有目录写入和删除权限。也可把原包中的 `ffmpeg.exe` 和 `ffprobe.exe` 直接放到插件的 `.runtime/ffmpeg/bin/`，再点 **Check Runtime**。若插件目录只读，可将工具放在本机其他目录，设置上述两个环境变量并重启 ComfyUI。

## 更新 Tela

Tela 从 v0.5.2 起更换了上游运行时许可，使用时请查看对应版本的条款。[Tela v0.5.1 许可](https://github.com/sfumato-ai/tela/blob/v0.5.1/LICENSE) · [Tela v0.5.8 BSL 1.1 许可](https://github.com/sfumato-ai/tela/blob/v0.5.8/LICENSE)

Windows 和 Linux 都可以通过 **Update Tela** 选择 CUDA 构建，默认沿用当前构建。首次安装使用 cu128。选择 cu134 需要 NVIDIA 驱动支持 CUDA 13.0 或以上（R580+）。插件会在下载前检测驱动，并在启用新运行时前验证 CUDA 能否初始化。离线更新 cu134 时，把对应平台的归档（`tela-windows-x86_64-cu134.zip` 或 `tela-linux-x86_64-cu134.tar.gz`）放到插件根目录，选择 cu134 后点 **Install / update**。 [官方安装包和驱动要求](https://github.com/sfumato-ai/tela/releases/tag/v0.6.1)

在 **Tela Check Runtime 🐑** 节点点 **Update Tela**，或在插件目录运行 `python install.py --update`，即可安装当前插件清单里对应平台和 CUDA 构建的推荐版本。ComfyUI Manager 日常更新插件时沿用当前仍在清单里的 Tela。切换运行时后，同一工作流会重新采样，固定种子的生成结果也可能变化。

如果新版跑某个工作流有问题，点 **Restore Previous Version** 恢复已安装的上一版本。这个选择会在重启后保留，下一次点 **Update Tela** 可以重新启用推荐版。更新过程中即使关掉浏览器，ComfyUI 服务器仍会继续处理。重新打开页面后点 **Check Runtime** 可查看进度或当前启用的版本。

如果已经下载了当前推荐版本的归档，可以放到插件根目录并点 **Update Tela**。文件的 SHA-256 和清单匹配后即可安装。清单外的归档原样保留。手动管理也可以解压清单内的官方包，并在启动 ComfyUI 前把 `TELA_EXECUTABLE` 指向其中的可执行文件。

### 确认采样实际使用的运行时

**Check Runtime** 显示采样使用的可执行文件路径。优先使用 `TELA_EXECUTABLE`，其次是按钮指定的本机程序。x86_64 上还会依次查找共享运行时、插件托管的 `.runtime/`、旧版本地目录和系统 `PATH`。共享目录可通过 `TELA_HOME` 指定，也可放在模型库旁的 `tela-runtime/`。例如，根目录的 `active.json` 写入 `{"active":"v0.5.20"}` 时，对应子目录为 `tela-v0.5.20/bin/`。

使用外部指定或共享运行时时，普通升级和回滚不可用。请在对应目录管理版本。命令行安装器只管理插件自己的副本。按名称查找 Persona Pack 时，插件读取 `TELA_MODELS/refmods/`，未设置该环境变量时读取 `~/.tela/models/refmods/`。

需要释放磁盘空间时，先关闭使用本插件的 ComfyUI 实例，在插件目录运行 `python install.py --cleanup` 查看候选目录。确认后运行 `python install.py --cleanup --apply`。清理会保留当前版本、回滚版本和每种 CUDA 构建已安装的最新版。仅清理有安装记录的旧版和安装器明确标记的解压残留，无法确认来源的目录会保留。

### Windows 验证

Tela v0.5.20 已在 Windows V9 上验证普通音画续接与动态遮罩。141 帧画布继承 39 帧时，普通音画续接只调用一次渲染，保留区内的视频和音频 latent 与前一段末尾逐值相同。

Tela v0.5.19 已在 Windows V9 通过 FL2VA、Ref2VA、两阶段采样和一采实时预览的 GPU 实测。Windows 的两个 CUDA 构建可以并存安装，通过 **Restore Previous Version** 切回之前的构建。

插件 v0.10.0 已在 Linux x86_64 的 ComfyUI V9 上通过 AV Latent 两阶段实测，使用 RTX 3080 和 Tela v0.5.8（cu128）。Ref2VA 一采输出 320 × 192，将 AV Latent 放大后由 FL2VA 二采输出 480 × 288。两个视频均为 22 帧、24 fps，解码后的 32 kHz PCM 音轨逐字节一致。

**Check Runtime** 会显示实际使用的可执行文件、共享库、ABI 和 CUDA 状态。旧工作流可以继续使用原来的接线和保存值。在 ABI 4 下，原先开启 `vae_tileshare` 的工作流使用标准 INT8 解码。

旧版 **Tela Render 🐑** 节点和 FL2VA 首尾帧读取也依赖 [FFmpeg 和 FFprobe](#检查和安装-ffmpeg)。

### Linux 实测 · RTX 3060 12 GB

在原生 Linux x86_64、ComfyUI V9（0.44.2）、24 GiB 系统内存上使用 **Tela v0.5.20 cu128，H3 ABI 5**。以实际导出的 MP4 核对帧数、画面和音轨。测试使用本机的模型路径，表中列出实际运行尺寸。两种 Linux 构建均在 WSL2 通过了校验和、解包、ABI 和 CLI 检查。以下 GPU 结果仅适用于 cu128。

| 工作流 | 采样设置 | 成片 |
| --- | --- | --- |
| 三段音画续接 | Pika 6，3 × 90 帧，每个接缝重叠 39 帧 | 384 × 224，192 帧，8 秒 |
| 只续声音、只续画面（分别测试） | Pika 6，3 × 56 帧，重叠 22 帧，运行后释放 | 320 × 192，124 帧，视频 5.167 秒，音频 5.142 秒 |
| 三段独立二采 | 同样的段长和重叠量，开启 `anchor`，TaoMate 3 步 | 768 × 448，192 帧，8 秒 |
| Turbo 原生放大 | `3+1`，384 × 224 起步 | 768 × 448，39 帧，1.625 秒 |
| Turbo 原生放大，大画幅 | `3+1`，960 × 544 起步 | 1920 × 1088，141 帧，5.875 秒 |
| Ref2VA 多帧钉帧 | 两段各 39 帧，重叠 3 帧 | 480 × 288，75 帧，3.125 秒 |

上表中 960 × 544 起步的 **Turbo 3+1** 示例在 ComfyUI 中的执行时间约 **7 分 15 秒**。每 2 秒采样一次，整卡显存最高读数为 **11,399 MiB**。这是单次实测，其他机器的速度和显存占用可能不同。

音画续接时每段一采只调用一次渲染。独立二采与对应的 `anchor` 一采使用同一份缓存，导出后解码为 32 kHz PCM，音轨逐字节一致。三段工作流使用同一份 INT8 ConvRot 视频 VAE。三段示例的默认尺寸更大，首次试跑可以先将共用画布设为 384 × 224、90 帧，独立二采时将三处放大节点都设为 768 × 448。

**短段的音频时长。** H3 音频 latent 每秒 40 步。24 fps 下的 56 帧落在 93⅓ 步，按 93 步生成时每段约少 8.3 毫秒。两项 56 帧测试的成片音轨都比画面短约 25 毫秒。需要严格对齐时，优先选 39、90、141 等同时满足 H3 帧数规则和 40 Hz 音频时间网格的段长。重叠量可从 39 帧开始试，需小于段长。

这台机器将模型放在本地磁盘，设置了 `H3_HOST_RAM_MB=18432` 和 `H3_HOST_PIN_LIMIT_MB=8192`。它们是本次云机的内存设置。系统内存紧张时，Tela 会从磁盘读取部分权重。若显存回收反复超时，请参阅[模型驻留](#模型驻留)。

## 节点

| 节点 | 用途 |
| --- | --- |
| **Tela Check Runtime 🐑** | 点击 **Check Runtime** 检查运行时文件、Tela 启动和 CUDA 初始化。 |
| **Tela H3 Image V2 🐑** | 连接 Tela H3 Image Options，将 `IMAGE` 输出接入 **保存图像**。旧版 Tela Image 仍可使用。 |
| **Tela Ideogram Image V2 🐑** | 连接 Tela Ideogram Options，按提示词生成图片、编辑单张图片或组合多张参考图。 |
| **Tela Image Upscaler V2 🐑** | 连接 Tela Upscaler Options，使用 RelayVSR 或 SeedVR2 放大 `IMAGE`，批次按顺序逐张处理。 |
| **Tela Video Upscaler V2 🐑** | 连接 Tela Upscaler Options，输入整段 `VIDEO`，输出接 **保存视频**。 |
| **Tela Viggle Remake V2 🐑** | 在 Tela Viggle Options 中选择 Swap 或 Edit，接入源视频和角色图或编辑后的首帧。 |
| **Tela FL2VA Sampler 🐑** | 文生视频及首尾帧生成。可按需接 `First Frame` 和 `Last Frame`。 |
| **Tela Ref2VA Sampler 🐑** | 全能参考。接入有序参考图、参考视频和参考音频。 |
| **Tela Create RefMod 🐑** | 把图片、视频画面和声音编码到 `models/refmods/`，也可通过 `options` 直接接入 Ref2VA。 |
| **Tela RefMod Options 🐑** | 查看每个文件的素材数量，分别调节强度和副本数。 |
| **Tela Segment Sampler 🐑** | 逐段采样，返回视频 latent、音频、AV latent 和渲染调用次数。保留重叠区，方便统一裁切和解码。 |
| **Tela Continuation Settings 🐑** | 从共用画布计算画面和音频裁切值，同时控制各段的续接模式、历史帧数和画面漂移校正。 |
| **Tela Extend Settings 🐑** | 从 VIDEO 或 IMAGE 批次截取锚点，经 `options` 传给 V2 采样器。串接的每个节点各加一个锚点。 |
| **Tela ControlNet Settings 🐑** | 把控制 VIDEO 或 IMAGE 和 H3 ControlNet 经 `options` 传给 V2 采样器。 |
| **Tela Add LoRA 🐑** | 选中一个文件后自动出现下一行。每行可独立设置权重（−10 至 10，默认 1）和应用方式。 |

两个采样器都支持 `empty latent` 一采和 `input latent` 二采。将解码后的 `IMAGE` 帧批次和 `AUDIO` 接入 **创建视频**，帧率设为 24，再接 **保存视频**。使用 VideoHelperSuite 时，把 **Video Combine** 的帧率设为 24，并打开 `save_output` 将成片保存到 ComfyUI 的输出目录。`video_latent` 可以接放大或下一阶段采样。

请分别选择模型、**Text Encoder**、**Video VAE** 和 **Audio VAE**。使用 `input latent` 时，Video VAE 需要能被 ComfyUI 加载。显存预算默认是 `auto`。

**INT8 TileShare** 可在 Tela v0.4.8（ABI 2）的 `empty latent` 模式下开启，默认关闭。开启后会改变相邻图块的处理方式，画面中可能出现块间接缝。使用 ABI 4 或 5 时，V2 会在提交采样时提示当前运行时不支持这个选项。原采样节点在这种情况下走标准 INT8 解码。

**Force Single Pass（强制不分段）** 默认关闭。在 `empty latent` 模式下开启后，Tela 会沿用所选显存预算，在一个窗口内采样整段视频。如果遇到显存不足，可以提高预算、降低分辨率或帧数，或者关闭此选项恢复自动分窗。控制台会显示分窗原因、窗口配置和逐窗提示词编码情况。

## 连接多个 LoRA 和参考素材

- **LoRA**。把 **Tela Add LoRA 🐑** 的输出接到 **Tela H3 Models**（V2）或 V1 采样器。在末尾空行继续选文件即可叠加，选 `none` 删除该行，权重设为 `0` 可暂停使用并保留设置。旧工作流仍可通过 `stack` 串联，先应用上游列表，再按本节点从上到下的顺序追加。不用 LoRA 时可留空 `lora_stack`。用 `pika_6` 时选择对应的 Pika FL2VA 或 Ref2VA LoRA。该预设固定为 6 步、降噪 1.0。
- **LoRA 应用方式**。新建节点默认用 `auto`。插件按每个阶段实际使用的主模型读取 Safetensors 文件头。识别到 INT8 或 BF16 时选 `fold`，预量化 INT4、NVFP4 或无法识别时选 `branch`。日志会显示每个自动选择的结果。一采、二采和图像生成都支持。已有工作流里手动选择的模式保持不变，参考专用 LoRA 请手动选 `ref`。
  - `fold` 在加载时合并权重，首次加载可能更慢，但能保留 [Tela 的 INT8 融合计算优化](https://github.com/sfumato-ai/tela/blob/v0.5.20/docs/cli.md#L592-L610)。`branch` 在推理时单独计算 LoRA。两种方式的输出可能有差异，复现旧结果时请保留原选项。
- **图片**。FL2VA 的 **First Frame** 和 **Last Frame** 分别指定片段的首帧和尾帧。Ref2VA 的 **Add Reference Picture** 每接一张就显示下一个插口，最多接 **9 张**。已接图片依次对应 `<Picture 1>`、`<Picture 2>` 等。
- **参考图尺寸与 Prompt Only**。**Tela Ref2VA References V2** 为每张已接入的参考图显示这些控件，用于 `empty latent` 模式。二采和 **Tela Segment Sampler** 的续接段沿用 **Prompt Only**，忽略 **Size**。`auto` 由 Tela 按成片面积缩放，`max` 的短边最多保留 2048 px，`custom` 用 **Megapixels** 指定面积，两者都不会放大图片。参考图越大，生成越慢。**Prompt Only** 只把图片送入文本编码器，提示词里要写明从图中取什么。需要 Tela v0.5.20 或更新版本。
- **参考视频和音频**。**Reference Video (Ref2VA)** 接收一段引导视频，提示词用 `<Video 1>` 指代。在 **Tela Ref2VA References V2** 上，接入后会显示更多插口，最多接 16 段，按插口顺序从 `<Video 2>` 继续编号，跳过未接的插口。请在提示词里写明每段视频提供什么，例如 `<Video 1>` 里的女子站在 `<Video 2>` 的街道上。只写编号时，成片可能只重复其中一段。每多接一段参考视频，耗时都会增加。`input latent` 模式下增加得更多，因为 ComfyUI 读取大视频时使用的尺寸比 Tela 更大。独立二采和续接回放会按需读取多路文件视频的画面。选择 **Include** 时会先读取各段伴音，可能增加读取时间。上游已解码的 `IMAGE` 批次或内存视频仍会占用内存。双视频示例把 **Video Megapixels** 设为每路 0.23 MP，减少编码时的画面数据量。接 `VIDEO` 时读取各自的帧率并转为 24 fps。用 VideoHelperSuite 将其他帧率的素材载入为 `IMAGE` 时，请把 **force_rate** 设为 24。**Reference Audio (Ref2VA)** 需搭配参考图或引导视频。接入第一份后会显示更多插口，**Tela Ref2VA References V2** 最多接 16 路独立参考音频，原版采样器和 **Tela Ref2VA References** 最多 3 路。从 `empty latent` 开始采样时，两路及以上需要 Tela ABI 5 运行时。
- **视频伴音**。在 **Tela Ref2VA References V2** 里将 **Video Audio** 设为 **Ignore** 时，独立声样始终从 `<Audio 1>` 开始。选 **Include** 且视频有音轨时，伴音占用 `<Audio 1>`，声样从 `<Audio 2>` 开始。视频没有音轨或接入 `IMAGE` 批次时，声样仍从 `<Audio 1>` 开始。接多段视频时，每段带音轨的视频按视频顺序各占一个编号，声样接在其后。想忽略其中一段的伴音，可将它的画面以 24 fps 的 `IMAGE` 批次接入。**Reference Audio** 标签仅表示独立声样的接线顺序。想在成片保留原声，可把 **Get Video Components** 的 **audio** 输出接到 **Keep Audio**。
- **参考视频的像素面积**。在 **Tela Ref2VA References V2** 的高级选项里用 **Video Megapixels** 设定模型读取全部参考视频时的像素面积。1 MP 是 1024 × 1024 像素，每段视频最多读取约 1 MP。`empty latent` 模式下，Tela 把每段视频缩放到该面积，较小的视频也会放大，0 表示 0.23。`input latent` 模式下，较大的视频先缩小到该面积，再交给 ComfyUI 编码，较小的视频保持原尺寸。设为 0 时尺寸由 ComfyUI 决定，短边最大 768 像素。例如 1080p 参考视频在 0 时按 1344 × 768 读取，在 0.23 时按 640 × 384 读取。
- **旧版参考输入**。原版采样器和 **Tela Ref2VA References** 只接一份独立声样时，该声样会替代视频伴音。接两到三份且有伴音时，声样排在伴音之后。
- **多份声样**。接两份及以上声样时，模型不会稳定地按提示词里的编号把声样分给对应角色。用 Tela v0.5.25 实测，四个人搭配四份声样时，每个人的声音都与外形相称，与提示词指定哪一份无关。只接一份时，说话人的音高通常会接近这份声样，但两者差别很大时做不到，例如让年轻女性用男低音。最看重某一份音色时，请只接那一份。
- **Ref2VA 锁定首尾帧**。原版采样节点可接 **First Frame (Ref2VA)** 或 **Last Frame (Ref2VA)**，V2 在 **Tela Ref2VA References** 里接 **First Frame** 和 **Last Frame**。`empty latent` 模式下，Tela 把首尾帧追加在普通参考图之后并钉在指定帧上。普通参考图最多 9 张，仍从 `<Picture 1>` 开始编号。可以继续接入引导视频，也可在 **Persona Pack** 填已有 RefMod 的名称或路径。一采单独锁帧需要 Tela v0.5.1 或更新版本，与普通参考图混用需要 v0.5.8 或更新版本。`input latent` 模式下，ComfyUI 把首尾帧作为 H3 引导帧加进参考条件。**Persona Pack** 仅用于带锁帧的一采。
- **Keep Audio**。FL2VA 和 Ref2VA 在 `empty latent` 模式下会使用这条固定音轨。使用多路独立参考来生成新音频时，请断开此插口。选用 `input latent` 时，两个采样节点都会忽略此插口。
- **Audio Mode**。用于 V2 采样节点的 `empty latent` 模式。`auto` 在接了 Keep Audio 时等于 `forced`，否则等于 `generate`。`none` 输出静音，并忽略所有参考音频。接了 Keep Audio 时，选 `generate` 或 `none` 会报错。`forced` 把 Keep Audio、一路 Reference Audio 或已包含的引导视频伴音（只接一段视频时）作为成片音轨。使用 H3 Canvas 时，请把原片的声音接到 Keep Audio。
- **Lock Start (s) 和 Lock End (s)**。在 **Tela FL2VA References** 或 **Tela Ref2VA References V2** 上设置，Tela 保留固定音轨的这一段，其余重新生成。整条音轨仍会作为参考，新生成的声音可能接近原声。两项都为 `0` 时保留整条音轨，仅终点为 `0` 时表示片尾。需要 Tela v0.5.19 或更新版本，与 **Tela Native Upscale Settings** 或 **Tela RefVSR Settings** 同用时需要 v0.5.26 或更高版本。独立二采会忽略这两个时间值。续接段使用音频历史时，两项都要设为 `0`。

原版采样器、**Tela Ref2VA References** 和 Tela v0.4.8 只支持一段引导视频。使用 Tela v0.4.8 或 v0.5.1 时，插件支持一段独立参考音频。

## H3 视频模型配置

只跑一采或 Tela 原生放大，优先选 **性价比**。要用同一套模型跑独立二采或多段续接，优先选 **推荐**。文生视频、首尾帧选 **FL2VA**，图片、视频或声样参考选 **Ref2VA**。只需下载工作流用到的主模型。

| 组合 | 视频主模型 | H3 文本编码器 | 含两份 VAE 的磁盘占用 | 适用场景 |
| --- | --- | --- | ---: | --- |
| **极小配置（实验性）** | Sfumato INT4 | Qwen3-VL-2B-Instruct BF16 + [Plato Key（2B Ridge）](#使用小型-qwen3-vl-编码器) | **约 19.9 GB** | 适合无需逐字对白的预览。白猫实测中英文均有错读，测试使用的是 INT8 主模型。此处 INT4 组合尚未整套实测。 |
| 最小配置 | Sfumato INT4 | 32B INT4 | 约 30.3 GB | 保留 32B 编码器，尽量减小下载量。适合原生一采和原生放大。 |
| **性价比** | Pruned INT8 ConvRot | 32B INT4 | **约 39.5 GB** | 使用示例主模型，适合有指定对白的原生生成和 Pika 4+2。 |
| **推荐** | Pruned INT8 ConvRot | 32B INT8 ConvRot | **约 51.9 GB** | 覆盖原生生成、独立二采和 Segment 续接，方便复用同一份编码器。 |
| 二采与续接省空间版 | Sfumato INT4 | 32B INT8 ConvRot | 约 42.7 GB | 保留 ComfyUI 可加载的编码器，缩小主模型。4 位主模型使用 `branch` LoRA。 |

五套均使用**完整版 INT8 ConvRot 视频 VAE + FP32 音频 VAE**。仅极小配置需要选择 2B Ridge 投影，其余四套的 Plato Key 均设为 `none`。

容量按一个主模型、一份编码器、3.17 GB 视频 VAE 和 0.61 GB 音频 VAE 估算。极小配置已计入 2B 编码器（约 4.26 GB）和投影文件（约 42 MB）。各档均不含 LoRA、放大模型和运行时。**这些是磁盘容量，不能据此判断显存下限。**

**独立二采和续接提醒**　Tela 可以直接读取 Sfumato 32B INT4 编码器。独立二采（`input latent`）和需要回放（Replay）的续接会调用 ComfyUI 编码，本地 V9 无法识别这份 INT4 编码器。使用「最小配置」或「性价比」时，可保留主模型，只把回放阶段的编码器换成 32B INT8 ConvRot。

[模型文件位置](#模型文件) · [其他量化格式与兼容性](#量化格式怎么选) · [实验性小编码器](#使用小型-qwen3-vl-编码器) · [返回顶部](#comfyui-mie-tela)

## 模型文件

节点会读取 ComfyUI 的模型目录，以及 `extra_model_paths.yaml` 里配置的外置模型目录。

FL2VA 和 Ref2VA 节点都需在 **Text Encoder**、**Video VAE** 和 **Audio VAE** 下拉框中选择已登记的权重文件（推荐文件名见下表）。二采（`input latent`）由 ComfyUI 编码参考素材和解码输出帧。两阶段示例的一采和二采共用一份 INT8 ConvRot Video VAE。如果 ComfyUI 在二采时加载失败，在二采节点里换成 `minimax_h3_video_vae_fp16.safetensors`。工作流里单独的 **VAE Decode** 使用它连接的 VAE。

| ComfyUI 目录 | 文件 |
| --- | --- |
| `diffusion_models` | INT8 选 `minimax_h3_fl2va_pruned_int8_convrot.safetensors` 或 `minimax_h3_ref2va_pruned_int8_convrot.safetensors`。 [Sfumato INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) 选 `tela-minimax-h3-fl2va-int4.safetensors` 或 `tela-minimax-h3-ref2va-int4.safetensors`。 |
| `text_encoders` | [32B INT8](https://huggingface.co/Comfy-Org/MiniMax-H3/tree/main/text_encoders) 用 `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`。[32B INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) 用 `tela-qwen3vl_32b_minimax_h3_int4.safetensors`。 |
| `vae` | `minimax_h3_video_vae_int8_convrot.safetensors`、`minimax_h3_audio_vae_fp32.safetensors`。 |
| `loras` | Pika 要与 FL2VA 或 Ref2VA 匹配。三段示例用 Pika FL2VA，独立二采另用 TaoMate。原生放大首选 Pika FL2VA（4+2），Turbo 3+1 示例使用 FL2VA Turbo 8。 |
| `latent_upscale_models` | 两阶段工作流使用 `minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors`。 |
| `model_patches` | Tela ControlNet Settings 使用 `minimax_h3_fun_controlnet_union_2.0_pruned_int8_convrot.safetensors`。 |

### 使用小型 Qwen3-VL 编码器

**实验选项，建议用于无需逐字对白的内容。** 在白猫放映室 Ref2VA 实测中，32B INT8 和 32B INT4 都读对了指定的中英文台词。2B、4B、8B 搭配 Tela Ridge 投影时，中文均未正确复述，英文也有吞音、错词或无意义发音。8B 换种子复测仍有错读。结果仅代表本组素材和提示词。

[Plato Key 示例](example_workflows/Tela%20FL2VA%20Plato%20Key%20V2.json)用小型编码器配合投影文件生成视频。投影将编码器的输出转换到 H3 所需的 5120 维。主模型和 VAE 沿用原来的选择。更换编码器后，同样的提示词和种子可能产生不同结果。

1. 把 [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct/tree/main) 的 `model.safetensors` 放到 `models/text_encoders/Qwen3-VL-2B-Instruct/`。
2. 从 [Tela 官方投影文件](https://huggingface.co/datasets/sfumato-ai/tela-showcase/tree/main/plato-keys/keys)下载 `qwen3vl_2b_to_h3_32b_ridge.safetensors` 放到 `models/plato_keys/`。外置模型库也可把 `plato_keys` 放在 `text_encoders` 旁边。
3. 刷新模型列表，在 **Tela H3 Models** 或 **Tela H3 Image Options** 中选择配套的 **Text Encoder** 和 **Plato Key**。使用 4B、8B 单文件编码器时，分别选对应的 4B、8B 投影。切回 32B 时选 `none`。

要复现小编码器二采示例，两阶段都选未量化的 **Qwen3-VL-2B-Instruct** 单文件和 **2B Ridge** 投影。也可以为每个阶段分别配对，使用 H3 32B 的阶段把 Plato Key 设为 `none`。

- **原生生成**由 Tela v0.5.25 或更高版本加载编码器和投影，适用于 FL2VA、Ref2VA、原生放大、RefVSR Video、H3 Image V2 和 Segment 首段。
- **回放（Replay）**沿用 ComfyUI 的 H3 分词与视觉编码。插件在构造请求前对最后一层输出做一次投影。投影文件中有视觉矩阵时，图片和视频标记使用该矩阵，声样保留原有编号。回放支持未量化的 Qwen3-VL 2B、4B、8B 单文件。INT8 ConvRot 等 Tela 专用量化小编码器仅适用于原生路径。配对不兼容时会报错，不会自动切换到 32B。

在 Windows V9、RTX 5080、Tela v0.5.25 cu128 上，2B 官方单文件、`qwen3vl_4b_int8_convrot.safetensors` 和 `qwen3vl_8b_int8_convrot.safetensors` 均已配合各自的 Ridge 投影完成 FL2VA 生成。示例使用单文件编码器，未验证 Hugging Face 分片目录。

同一环境下，**2B BF16 + Ridge** 已跑通独立二采放大 2 倍、同时输入图片、视频和声样的 Ref2VA 回放，以及继承 39 帧的两段音画续接。4B、8B 回放和 Procrustes 投影尚未在 GPU 上实测。

**实现参考与致谢**。回放适配复用 [ComfyUI 的 MiniMax H3 编码器](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/text_encoders/minimax.py)。Ridge 与 Procrustes 文件格式、视觉标记分流、对比度和首个标记替换参考 [Tela 的 Plato Key 实现](https://github.com/sfumato-ai/tela/blob/v0.5.25/native/src/models/common/plato_key.cpp)，取归一化前的隐藏状态参考 [Tela 的 Qwen3-VL 编码路径](https://github.com/sfumato-ai/tela/blob/v0.5.25/native/src/models/qwen3vl/qwen3vl.cpp#L2110-L2127)。调研还参考了 [ComfyUI-PlatoKeys](https://github.com/Nynxz/ComfyUI-PlatoKeys)、[ComfyUI-H3-Text-Encoders](https://github.com/alisson-anjos/ComfyUI-H3-Text-Encoders) 和 [ComfyUI-ClipProj](https://github.com/nicolab28/ComfyUI-ClipProj)。使用投影无需另装这些插件。

### 量化格式怎么选

下表列出各组件的文件大小和格式限制，沿用 **Tela v0.5.20** 的量化兼容性测试记录。体积按单个文件估算，单位为十进制 GB。整套搭配见 [H3 视频模型配置](#h3-视频模型配置)。

| 模型 | 最小版 | 推荐版 | 其他格式及限制 |
| --- | --- | --- | --- |
| FL2VA / Ref2VA 主模型 | Sfumato INT4，约 11.8 | Pruned INT8 ConvRot，20.97 | 支持匹配的 H3 BF16 和 Blackwell 专用 NVFP4（约 12.83）。 |
| H3 Image 主模型 | Sfumato INT4，约 11.79 | Pruned INT8 ConvRot，20.98 | 使用图片专用权重。另有 BF16 和 Blackwell NVFP4（约 12.84）。 |
| H3 专用 Qwen3-VL 32B 文本编码器 | INT4/W4A8，14.73 | INT8 ConvRot，27.14 | 支持匹配的 BF16 和 NVFP4/AWQ（15.69）。NVFP4 优先用于 Blackwell。 |
| 视频 VAE | 完整 INT8 ConvRot，2.81 / 3.17 | 同左 | 另有 FP16（5.21）。参考图需要编码器，纯解码权重不适用。 |
| 音频 VAE | 官方 FP32，0.61 | 同左 | 未确认可直接替换的 8 位或 4 位音频 VAE。 |
| 2D 图片 VAE | FP16，约 1.17 | MiniMax H3 Image FP16 | 上游还支持 [Ostris FP16](https://huggingface.co/ostris/ostris_h3_image_vae)。 |

Blackwell 用户还可选 NVFP4 主模型和 NVFP4 AWQ 编码器，加上两份 VAE 约占 32.3 GB。

- 4 位权重请选择 Tela 兼容的完整 [Sfumato INT4](https://huggingface.co/sfumato-ai/MiniMax-H3-INT4) 或 [NVFP4](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4) 文件。主模型自动识别，INT4 默认走 W4A8，NVFP4 主模型限 sm_120 / sm_121。预量化主模型的 LoRA 用 `branch`，不能用 `fold` 或 pi-H3 DWD 叠加。不能仅凭量化名称判断其他来源的文件兼容。
- **独立二采或分段续接**建议保留 INT8 ConvRot 文本编码器。Windows V9、RTX 5080 上，Sfumato INT4 主模型搭配 INT8 编码器通过了 FL2VA 和 Ref2VA 的 Pika 6 一采、39 帧音画续接和 TaoMate 二采。
- **双 INT4** 可用于上述两种一采、FL2VA 原生 3+1 放大、H3 图片编辑。独立二采和回放续接要由 ComfyUI 加载文本编码器。本次 V9 把 Sfumato INT4 编码器识别成了 Mistral，遇到分词器报错 `json.loads(None)` 可换回 INT8 编码器，主模型可继续用 INT4。
- **四位模型不可随意混用。** Tela 拒绝了实测的 ComfyUI Pruned NVFP4 和 W4A8 Mixed 视频主模型。在 RTX 5080 上，Comfy-Org 的 [NVFP4 AWQ 文本编码器](https://huggingface.co/Comfy-Org/MiniMax-H3/tree/main/text_encoders) 搭配 Sfumato INT4 主模型通过了两种视频一采、音画续接、独立二采和图片编辑。
- RTX 5080 上，[Sfumato FL2VA NVFP4](https://huggingface.co/sfumato-ai/MiniMax-H3-NVFP4) 配 NVFP4 AWQ 编码器也通过了 Pika 6 一采、音画续接和独立二采。Ref2VA 和 Image 的 NVFP4 主模型未在本轮实测。
- 完整 INT8 视频 VAE 有同名的 2.81 GB 和 3.17 GB 两版，任选一份。上方容量按 3.17 GB 计算。两版均通过图片编辑、原生放大、Ref2VA 续接和独立二采。视频 VAE 的 `int4` 是上游解码计算选项，可用 Tela Tuning Settings 的 **Video Decoder Precision** 选择，无需下载 INT4 视频 VAE。详见 [Tela 模型说明](https://github.com/sfumato-ai/tela/blob/v0.5.20/README.md)和 [CLI 参数](https://github.com/sfumato-ai/tela/blob/v0.5.20/docs/cli.md)。

## 示例工作流

建议从 V2 示例开始。FL2VA 和 Ref2VA 各保留一份 V1 基础示例，已保存的 V1 工作流仍可使用。示例中的 **Tela Add LoRA** 默认使用 `auto`。需要复现旧示例时，将对应 LoRA 的 **Apply Mode** 改回 `branch`。

### Tela v0.5.20 · 面包店快递员

两份三段示例默认只需要一份 **H3 INT8 ConvRot 视频 VAE**。左侧模型配置传递文件路径，右侧 `VAELoader` 用同一文件创建 ComfyUI 的 VAE 对象，在拼接后统一解码。如果更换文件，请同步修改一采、二采和右侧加载器。旧版 ComfyUI 若无法读取量化权重，可将解码器换为 FP16。二采的 3D-Conv 放大模型是另一种模型。

两份三段示例的一采都用 Pika FL2VA LoRA 和 `pika_6`（固定 6 步，降噪 1）。画面漂移控制可选 `off` 或 `anchor`。若要试用 `dynamic` 或 `dynamic_anchor`，请先换用适配 Euler 的 LoRA，并将 A、B、C 的一采一起切换到 Euler。

默认每段 124 帧对应 37 个视频 latent 时间步。B、C 分别跳过前 39 帧对应的 12 个时间步，只追加 25 个时间步（85 帧）。音频按 24 fps 换算，跳过 1.625 秒，保留约 3.542 秒。左侧控制节点会自动计算这些值。

- [三段续接](example_workflows/Tela%20Segment%20Continuation.json)默认使用 `audio_video`。在 **Tela Continuation Settings** 里改一次，B、C 两段一起切换。`video_only` 只续画面，`audio_only` 只续声音并忽略画面漂移控制。每段默认 124 帧，重叠 39 帧，成片 294 帧（12.25 秒）。改变重叠量时，视频和音频裁切跟随调整。
- [三段续接与独立二采](example_workflows/Tela%20Segment%20Two%20Stage.json)默认开启 `anchor`。二采使用 TaoMate 3 步，保留本段一采原音。三个放大节点都按左侧 **视频规格** 中的画布宽高自动放大两倍。
- [Pika 4+2 原生放大](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json)通过 **Tela Native Upscale Settings** 接到 V2 采样器的 `options`。选择 `M+N`，分别设置放大前后的步数。选择 `denoise` 时先按采样器设定完成一采，再用 `refine_denoise` 细化。`off` 按原尺寸生成。主采样器使用 `empty latent`，denoise 保持 1。两阶段共用主模型和 LoRA。

两种放大示例都需要在 `models/latent_upscale_models` 中选择 H3 3D-Conv 放大权重。已有 AV Latent 或需要更换二采模型时，使用独立二采流程。

**如何设置原生放大的步数？** [Pika 原生放大示例](example_workflows/Tela%20Pika%20Native%20Upscale%20V2.json) 默认使用 [LMS FP16](https://huggingface.co/Alissonerdx/Minimax-H3-ComfyUI/blob/main/docs/latent-upscaler.md)。把放大模型放到 `models/latent_upscale_models`，也可选择已有的 H3 3D-Conv 模型。加速 LoRA 仍需单独接入，与 FL2VA 或 Ref2VA 主模型匹配。

- `M+N` 用同一条时间表。先跑 `low_res_steps` 步，放大 latent，再跑 `high_res_steps` 步。两项均为正整数，合计替代采样器的 steps，最多 100 步。旧工作流的 `2+1`、`3+1` 已移除，请改选 `M+N`，分别填入 2 和 1 或 3 和 1。
- `pika_6` 选择默认调度器，总步数必须为 6，例如 4+2 或 5+1。用 Euler 等采样器外接 `SIGMAS` 时，需提供 M+N+1 个值，最后一个为 0。
- 高级参数 `split_sigma` 默认为 0，沿用原时间表。手动指定切换噪声会改写分界点并重新计算后半段，建议 Pika 和自定义时间表保留 0。
- [Stage 2 Spark Warmup](example_workflows/Tela%20Native%20Upscale%20Stage%202%20Spark%20V2.json) 适用于 Tela v0.6.1 的原生放大和 RefVSR。选 `default` 由 Tela 决定。选 `Custom` 后可设 0–1，0 表示跳过预热，1 表示整个二阶段都预热。一阶段沿用全局设置。
- `upscale_only` 完成原采样后只放大，不做高分辨率采样。`denoise` 完成原采样后放大并细化。`off` 关闭放大。
- `same_size`（Tela v0.5.26 起）完成原采样后按当前尺寸精修，不需要放大模型文件。`denoise` 和 `same_size` 下，`refine_steps` 大于 0 时精修阶段按该步数重新采样，`refine_sampler` 指定精修求解器；`refine_sampler` 也适用于 `M+N` 的高分辨率步骤。旧运行时会拒绝这些控件并提示升级。

**图片生成。** 在 **Tela H3 Image Options** 中选择 H3 Image 主模型、Qwen3-VL 文本编码器和 H3 2D 图像 VAE。示例使用 `minimax_h3_image_pruned_int8_convrot.safetensors`、`qwen3vl_32b_minimax_h3_int8_convrot.safetensors` 和 `minimax_h3_image_vae_fp16.safetensors`，输出 2048 × 2048，显存预算为 `8gb`，步数为 Auto。 [Tela H3 Image 工作流](example_workflows/Tela%20H3%20Image.json)

**[图像编辑工作流](example_workflows/Tela%20H3%20Image%20Edit.json)** 在文生图的三份模型之外，还需要完整的 H3 视频 VAE 编码参考图。请在 **Tela H3 Image Options** 的 **Image VAE** 下方，用 **Video VAE** 选择 INT8 ConvRot 或 FP16 文件，保留 **Image VAE** 的 2D 图片模型用于解码。纯文生图忽略 Video VAE。旧工作流缺少此选项时沿用 `auto`，由 Tela 在自己的模型目录查找。外置目录、子目录或改过文件名时建议手动选择。

在左侧 **加载图像** 中上传 [H3 Image Spectral V2](example_workflows/Tela%20H3%20Image%20Spectral%20V2.json) 生成的蓝茶壶，或换成自己的图片。按原图比例设置宽高，两个数都取 32 的倍数。示例使用 2048 × 2048，固定种子 314159。

> In `<Picture 1>`, change the teapot from blue to bright red. Keep everything else unchanged.

换图时，写清要改哪个对象、改成什么，以及需要保留什么。参考图按已连接的端口顺序编号，最多 9 张。节点会参考原图重新生成整张图片，没有使用遮罩，未指定的细节也可能变化。

[![ComfyUI 实测，左侧蓝茶壶原图、中间编辑指令、右侧红茶壶结果](assets/tela-h3-image-edit.png)](assets/tela-h3-image-edit.png)

### 视频采样示例

| 工作流 | 示例用途 |
| --- | --- |
| [FL2VA 生成 V2](example_workflows/Tela%20FL2VA%20Sampler%20V2.json) | 输入提示词生成并保存视频，可按需接入首帧或尾帧。 |
| [FL2VA 小型编码器 V2](example_workflows/Tela%20FL2VA%20Plato%20Key%20V2.json) | 用 Qwen3-VL 2B 和配套 Plato Key 运行 Pika 六步文生视频。 |
| [H3 小型编码器独立二采 V2](example_workflows/Tela%20H3%20Plato%20Key%20Two%20Stage%20V2.json) | Ref2VA 一采与 FL2VA 独立二采使用同一套未量化 2B 编码器和 Ridge 投影。 |
| [FL2VA 实时预览和显存预算 V2](example_workflows/Tela%20FL2VA%20Preview%20and%20VRAM%20Budget%20V2.json) | 自定义预算为 7230 MB，把 **Preview Frames** 设为大于 1 可预览动作。 |
| [Ref2VA 全能参考 V2](example_workflows/Tela%20Ref2VA%20Sampler%20V2.json) | 在一个节点中叠加 Pika 和角色替换 LoRA，接入双图、引导视频，并通过 **Keep Audio** 保留独立音轨。 |
| [Ref2VA 视频伴音 V2](example_workflows/Tela%20Ref2VA%20Video%20Audio%20V2.json) | 给引导视频搭配一份独立声样，切换仅参考画面和同时参考伴音两种用法。 |
| [Ref2VA 参考图设置 V2](example_workflows/Tela%20Ref2VA%20Picture%20Settings%20V2.json) | 为三张参考图分别设置：人物图用 `max`，场景图 0.5 MP，光线图开启 Prompt Only。需要 Tela v0.5.20 或更新版本。 |
| [Ref2VA 两段参考视频 V2](example_workflows/Tela%20Ref2VA%20Two%20Reference%20Videos%20V2.json) | 一段视频提供人物，另一段提供场景。 |
| [Ref2VA 三路参考音频 V2](example_workflows/Tela%20Ref2VA%20Three%20Audio%20References%20and%20Sampler%20Override%20V2.json) | 使用 `res_multistep`、自定义 SIGMAS 和匹配的 Ref2V 四步 LoRA。 |
| [Extend V2](example_workflows/Tela%20Extend%20V2.json) | 续接已加载的片段，最后 39 帧作为 124 帧 FL2VA 成片的开头。需要 Tela v0.5.22 或更新版本。 |
| [ControlNet V2](example_workflows/Tela%20ControlNet%20V2.json) | 用深度或姿态视频引导 124 帧 FL2VA 成片。需要 Tela v0.5.20 或更新版本。 |
| [Ref2VA 四份声样 V2](example_workflows/Tela%20Ref2VA%20Four%20Voices%20V2.json) | 给引导视频搭配四份独立声样，每个角色说一句台词。效果限制见[多份声样](#连接多个-lora-和参考素材)。 |
| [H3 两阶段放大 V2](example_workflows/Tela%20H3%20Two%20Stage%20V2.json) | Pika Ref2VA 一采，用 H3 3D 放大模型放大 AV Latent，再用 TaoMate FL2VA 二采。成片保留一采音轨。 |
| [Ref2VA 首尾帧两阶段放大 V2](example_workflows/Tela%20Ref2VA%20First%20and%20Last%20Frames%20Two%20Stage%20V2.json) | 两次采样都接两张参考图，首尾帧只在一采锁定。首尾帧自动按画布尺寸裁切。默认把 AV Latent 从 544 × 960 等比放大到 1088 × 1920 后二采，成片保留一采音轨。需要 Tela v0.5.8 或更新版本。 |

导入后请按本机环境选择模型文件和参考素材。修改输出规格时，宽高取 32 的倍数，帧数取 `17 × n + 5`。

### 两阶段接线

1. **一采**。把 **Empty MiniMax H3 AV Latent** 接入 **Tela Ref2VA Sampler V2 🐑**，将起点设为 `empty latent`。示例用 `pika_6`、降噪 1.0，并用 **Tela Add LoRA 🐑** 接入 Pika。
2. **二采**。把一采节点的 **AV Latent** 经 **MiniMax H3 Latent Upscale With Model** 接入 **Tela FL2VA Sampler V2 🐑**，将起点设为 `input latent`。放大节点会保留音频 latent，二采会固定这段音频来细化画面。示例用 Euler 3 步、降噪 0.2，并接入 TaoMate。将二采图像和一采原始的 **AUDIO** 接入 **Create Video** 合成。

首尾帧示例的两次采样都用 **Ref2VA**。导入后替换首帧、尾帧和两张参考图。二采的首尾帧插口留空，让片头、片尾与相邻帧的过渡更自然。V2 为两次采样各接一个 **Tela Ref2VA References** 节点。

## 常见问题

**刚安装，应该先下哪些模型？**

先选[一套视频模型](#h3-视频模型配置)。文生视频从 FL2VA 开始，只需一个主模型、一个文本编码器和两份 VAE。运行默认的 `pika_6` 示例还要配套的 Pika FL2VA LoRA。需要放大时再下载潜空间放大模型。

**为什么选了 5 秒，输出却是 124 帧？**

H3 视频帧数按 `5 + 17 × n` 对齐。24 fps 下 5 秒是 120 帧，示例向上取到 124 帧，约 5.17 秒。[工作流入门](#从哪份工作流开始)

**原生放大和独立二采怎么选？**

共用主模型和 LoRA 时，先试 Pika 4+2 原生放大。需要换模型、换 LoRA 或复用已保存的一采 latent 时，选[独立二采](#两阶段接线)。若 `input latent` 用 Sfumato 32B INT4 编码器时报分词器错误，先换成 32B INT8 ConvRot。

**有说话声却念不对台词怎么办？**

使用 [Plato Key](#使用小型-qwen3-vl-编码器) 时，先换回 H3 32B，并将 Plato Key 设为 `none`。如果角色用错声样，检查参考视频的 `Video Audio` 设置。选 `Include` 且视频有音轨时，即使音轨静音也会占用 `<Audio 1>`，第一份独立声样顺延到 `<Audio 2>`。每多一段带音轨的参考视频，声样再顺延一位。

**更新插件后，为什么 Tela 版本没变？**

插件升级会保留当前运行时。打开 **Tela Check Runtime → Update Tela**，确认要切换的版本。外置运行时请先[核对实际使用的路径](#确认采样实际使用的运行时)。

**显示 Runtime ready，为什么图生视频还报找不到 ffprobe？**

打开 **Check Runtime**，分别查看 `ffmpeg` 和 `ffprobe` 的状态。缺少工具时按 [FFmpeg 安装说明](#检查和安装-ffmpeg)补齐。图生视频继续选 `empty latent`。

[返回顶部](#comfyui-mie-tela)

## 开发验证

在插件目录运行 `python -m unittest discover -s tests -v`。
运行 `node tests/test_workflows.mjs` 可检查示例连线、V1 控件顺序迁移和图片节点的模型路径。

浏览器验证需要先启动已加载插件的独立 ComfyUI 实例。将下方地址换成该实例的地址。

```shell
python -m pip install playwright
python -m playwright install chromium
python tests/check_media_workflows.py http://127.0.0.1:18774
```

脚本会加载、保存并重载当前版本和 0.21.0 的 Viggle 与 Ideogram 模板，核对连线和 API 输入，不提交渲染。优先使用 Playwright 自带的 Chromium，启动失败时尝试系统 Chrome。如果 Git 历史缺少提交 `5799ce9`，在地址后追加 0.21.0 的 `example_workflows` 目录路径。
