# Mie-Tela 单段接口 V1

供 H3 Engine 和其他 ComfyUI 调度器调用。节点 ID 为 `MieTelaSegmentSamplerV1`，显示名为 Tela Segment Sampler 🐑。无需 H3 Engine、剧本或素材库。不接收项目路径，不读写检查点，不解码成片画面，不裁掉重叠区。参考图与视频作为条件时仍可能需要 VAE 编码。

## 能力检测

**Plato Key** 属于 `MieTelaH3Models`，可通过该节点的 `input.optional.plato_key` 检测。省略或选 `none` 时沿用原模型参数。原生首段由 Tela 投影，独立二采和续接回放由插件在 ComfyUI 中投影。建议共用未量化 Qwen3-VL-2B-Instruct 单文件与 2B Ridge。原生首段若使用 Tela 专用量化小编码器，画面续接请为 `continuation_model` 单独指定未量化小编码器与配套投影，或 H3 32B 与 `none`。分别配置两个模型会影响单次回放的适用条件。存档或缓存应将编码器与投影文件一并纳入条件标识。

查询实际运行实例的 `GET /object_info/MieTelaSegmentSamplerV1`。建议同时核对 ID、输入和输出顺序。请直接检查单段节点，避免依赖旧整片节点的注册状态。

```python
def accepts_segment_v1(object_info):
    spec = object_info.get("MieTelaSegmentSamplerV1", {})
    ports = spec.get("input", {})
    required = ports.get("required", {})
    optional = ports.get("optional", {})
    return (
        list(spec.get("output", ())) == ["LATENT", "AUDIO", "LATENT", "INT"]
        and list(spec.get("output_name", ())) == ["video_latent", "audio", "av_latent", "render_calls"]
        and {"model", "mode", "samples", "prompt", "start_from", "sampler", "steps", "denoise", "seed"} <= required.keys()
        and {"previous", "history_frames", "original_audio", "continuation_model", "references", "options"} <= optional.keys()
    )
```

## 调用

通过 ComfyUI 节点或 GraphBuilder 传值，避免跨仓导入 Python 源码。`model` 由 `MieTelaH3Models` 输出，包含主模型、编码器、两个 VAE 及可选 LoRA。`references` 接对应的 `MieTelaRef2VAReferences` 或 `MieTelaFL2VAReferences`。调度端先按当前幕清单选好素材顺序。`options` 沿用 Tela 设置节点。两阶段可分别设置模型、LoRA、参考组、种子、步数、denoise、scheduler、video_shift、audio_shift、sigmas 和 sampler_override。

| 请求 | samples 与历史输入 | 正常执行时底层采样数 |
|---|---|---:|
| 一采硬切 | `empty latent`，空 H3 画布，`history_frames=0`，不接 previous | 1 |
| 一采只续画面 | `video_only`，接上一段一采视频或 AV | v0.5.20、v0.5.22 或更新版本普通续接为 1，固定音轨路径为 2 |
| 一采音画续接 | `audio_video`，接上一段 AV。普通续接同时遮罩音画历史 | v0.5.20、v0.5.22 或更新版本为 1，v0.5.19 为 2 |
| 一采只续声音 | `audio_only`，接上一段 AV，局部锁定声音并生成新画面 | 1 |
| 二采硬切 | `input latent`，接本幕一采 AV 或放大后的 AV，接 original_audio | 1 |
| 二采只续画面 | `input latent`，本幕放大 AV，接上一段二采视频或 AV、history_frames 和 original_audio | 1 |

`previous` 与当前阶段的画布尺寸一致。历史帧长取 5、22、39…，必须能从前段取足且留出至少 17 帧新增画面。画布总长为 `5 + 17k`，包含重叠区。已手工准备带时间遮罩的输入时，选择 `input latent` 且不再接 previous。多帧 Pins 不与历史遮罩混用。

### continuation_mode（可选，追加在原输入末尾）

- `video_only` 为默认值。只继承画面，不读取上一段声音。普通一采使用 Audio VAE 编码等长静音，锁定重叠区的音频 latent，在新增区生成声音，降低首句落入裁切区的风险。
- `audio_video` 使用上一段 `av_latent` 中的画面和声音历史。
- `audio_only` 使用上一段 `av_latent` 中的声音历史，当前段不锁画面。

Tela v0.5.20、v0.5.22 或更新版本的单次续接使用 `audio=generate` 和 `decode=off`，调用一次 `tela_render`。从 `tela_get_audio_latent` 复制已还原缩放的音频 latent，再直接用 Audio VAE 解码，避免逐段归一化改变响度。39 帧历史对应 12 个视频时间步和 65 个音频时间步。两路历史按 latent 对齐，独立解码后 PCM 边界可能有差异。需要生成音频时不要接 Keep Audio。

**自动选择执行方式。** `video_only` 在运行时支持回放音频、未接 Keep Audio、模型配置相同且漂移控制为 `off` 或 `anchor` 时一次生成。旧运行时、回放能力探测失败、不同的续接模型或 Keep Audio 会沿用固定音轨路径。动态遮罩仍逐步回放。采样开始后若出错，直接报告错误，不自动重跑。

**接入 H3 Engine。** 保留硬切、只续画面、只续声音、音画续接四种剪点语义。只续画面始终传 `video_only`，无需根据运行时切换参数或拆成两个节点。实际调用次数读取 `render_calls`。旧图无需改线，但相同种子的结果可能变化。生成新版本时建议把插件版本、运行时版本、模式和历史长度纳入采样缓存键，保留已确认的存档。

**多声样。** Ref2VA 使用参考图或参考视频时，三种单次续接路径均可带多段独立声样，按 `reference_audio`、`additional_reference_audio` 的 `audio_0`、`audio_1`……编号。`MieTelaRef2VAReferencesV2` 最多 16 段，`MieTelaRef2VAReferences` 最多 3 段。只传本段发言角色的声样。普通音画续接请省略 `continuation_model`，仅更改 video_vae 也会触发双模型路径。最终解码可以单独选择 VAE。

**参考视频伴音（0.24.4 起）。** `MieTelaRef2VAReferencesV2` 的 `video_audio` 下拉框接受 `Ignore`（默认）或 `Include`，对应 `references` 字典里的 `include_guide_audio` 布尔值。设为 `false` 时仅使用视频画面。设为 `true` 且视频有音轨时，包括静音轨，伴音占用 `<Audio 1>`，独立声样从 `<Audio 2>` 开始。忽略伴音、没有音轨或输入为 `IMAGE` 批次时，独立声样从 `<Audio 1>` 开始。历史音轨不参与参考编号。

**多段参考视频。** `MieTelaRef2VAReferencesV2` 除 `reference_video` 外，还接受 `additional_reference_videos` 的 `video_0` 至 `video_14`，共 16 段，类型均为 `VIDEO` 或 24 fps 的 `IMAGE` 批次。按这个顺序跳过未接入的插口，依次对应 `<Video 1>`、`<Video 2>`……。`video_audio` 作用于全部视频。设为 `Include` 时，每段带音轨的视频按视频顺序各占一个 `<Audio N>`，独立声样接在其后。一采、二采和三种续接模式都使用全部参考视频。一采接两段及以上时需要 Tela v0.5.1 或更新版本。

**参考视频的像素面积。** `MieTelaRef2VAReferencesV2` 的 `video_megapixels` 是浮点数，默认 0，作用于全部参考视频。一采由 Tela 把视频缩放到该面积。二采和续接回放只缩小较大的视频，不放大。设为 0 时，一采使用 Tela 默认的 0.23，二采和续接回放的尺寸由 ComfyUI 决定。一采设为其他值时需要 Tela v0.5.1 或更新版本。

**旧版编号（省略 `include_guide_audio`）。** 原生生成和支持多声样的 Replay 共用编号规则。按插口顺序跳过未接入的声样。仅一份独立声样会替代视频伴音，使用 `<Audio 1>`。若有两份及以上独立声样且参考视频带伴音，伴音占 `<Audio 1>`，第一份声样从 `<Audio 2>` 开始。没有视频伴音时，声样从 `<Audio 1>` 开始。历史音轨不占参考编号。旧版若为 Replay 单独减过一，请移除该偏移。普通独立二采同样接受多份独立声样，编号规则相同。

Tela v0.5.19 使用普通渲染的局部音频锁定。39 帧对应 1.625 秒、65 个音频时间步、12 个视频时间步。先传入前一段最后 52,000 个 32 kHz 采样点并指定 `audio=forced:0ms-1625ms`，取回整段 PCM。音画续接再按视频遮罩回放，保留这条 PCM。直接连接时 AV 的内部元数据可复用原波形。仅保存两路张量的旧存档，以及结尾的声音被剪掉、接长或换掉的 AV，会先用 Audio VAE 解码，波形可能有损。B 段不能同时使用 Keep Audio 或额外独立音频参考。音画续接指定不同的 `continuation_model` 时，即使使用 v0.5.20、v0.5.22 或更新版本也保留此路径，确保两套模型分别生效。

首段和硬切不传 previous，history_frames 为 0，模式保持默认。二采传原始音轨和本段放大 AV，沿用一采的续接模式。`audio_only` 直接细化当前段画面，组装时画面单独解码，裁掉本段开头的重叠时长后硬切。其余续接模式只锁定画面前缀，可以按时间轴拼接去重后的视频 latent。音频按同一剪点去重。90 帧接 90 帧、重叠 39 帧应交付 141 帧。

```python
first = graph.node("MieTelaSegmentSamplerV1", "take_A",
                   model=ref_model, mode="Ref2VA", prompt=prompt, samples=empty_av,
                   references=refs, start_from="empty latent", sampler="pika_6",
                   steps=6, denoise=1.0, seed=seed)
# 分别保存 first.out(2) 和 first.out(1)。下一次任务可用磁盘加载节点代替 first。
scaled = graph.node("MiniMaxH3LatentUpscaleWithModel", "scale_A",
                    model=upscaler, samples=loaded_av, width=1920, height=1088)
second = graph.node("MieTelaSegmentSamplerV1", "refine_A",
                    model=fl_model, mode="FL2VA", prompt=prompt, samples=scaled.out(0),
                    original_audio=loaded_pcm, start_from="input latent", sampler="euler",
                    steps=3, denoise=0.2, seed=seed)
```

恢复任务中只创建读取、放大、二采和交付节点。避免把初次生成或全片资产集合连接到恢复路径。没有历史需求时，不要为了排序把上一幕作为 previous 传入。

### drift_control

可选的共享节点 `MieTelaDriftControl` 接受 `drift_control` 和 `anchor_strength`，依次输出 COMBO 和 FLOAT。可以把多个一采续接节点的这两个值分别接到同一节点的输出 0 和 1。独立参数及旧工作流仍然有效。共享节点不接收模型、素材或历史数据。

可选的实验功能。旧图缺省为 `off`，上表调用次数不变。通过 `input.optional.drift_control` 查询支持的模式。启用时只用于 `empty latent` 一采的画面或音画续接，要求 `previous`、有效的 `history_frames`、denoise 1 且不传自定义 sigmas。开场、硬切、仅音频续接、二采均保持关闭。

| 模式 | 使用方法 | 一采续接调用次数 |
|---|---|---:|
| `anchor` | 保持画面历史硬锁，新增画面逐渐匹配第一段各 latent 通道的均值与标准差 | v0.5.20、v0.5.22 或更新版本普通画面或音画续接为 1，固定音轨路径为 2 |
| `dynamic` | 对临时历史按相邻 sigma 比值调节遮罩，最后最多四个时间步逐步减到 0 | 1 + steps |
| `dynamic_anchor` | 动态遮罩后再调整新增画面 | 1 + steps |

两种带 anchor 的模式都要求 `anchor_latent` 接本镜头第一段的同尺寸视频或 AV latent，长度应超过历史帧数。统计时跳过参考段开头与历史等长的区间。新增区间前 10 个 latent 时间步逐步增加到 `anchor_strength`（0–1，默认 0.25）。不改写原有历史或音频。强度过高可能使人脸偏暗、运动边缘出现颗粒。有意变光、换景时建议保持关闭。

动态模式仅支持 Euler，至少 2 步，不接 sampler_override，需要固定音轨的回放路径。逐步回放会增加耗时且可能漏掉提示词指定的物体。v0.5.20、v0.5.22 或更新版本也会先生成固定音轨，再逐步回放。输出 `render_calls` 计入各步。两项都只在单条 FL2VA 场景做过实机对照。

## 输出与持久化

| 索引 | 输出 | 约定 |
|---:|---|---|
| 0 | `video_latent` | LATENT 的 samples 为 `[1,24,T,H/16,W/16]`。原始帧数 F，`T = 2 + 5 × ((F - 5) // 17)`。 |
| 1 | `audio` | 未裁切 AUDIO，含 `waveform [1,C,N]` 和整数 `sample_rate`。二采传入 original_audio 时原样返回。 |
| 2 | `av_latent` | LATENT 的 samples 为 ComfyUI NestedTensor，依次为视频张量和 `[1,32,2,round(F*5/3)]` 音频张量。视频和 0 号输出共享数据。 |
| 3 | `render_calls` | 本次结果创建时的采样调用数，denoise 为 0 且无自定义 sigmas 时为 0。ComfyUI 命中缓存后会复用旧值，本次新增调用数须结合执行事件判断。 |

检查点保存未裁切的两路张量、原始 PCM 和采样率。可从 `av_latent["samples"].tensors` 分取两路，恢复时用 `{"samples": NestedTensor((video, audio_latent))}`。同时记录帧数、画布、历史、模型与素材指纹。不要把重叠头部、已裁切音轨或前段遮罩重复带入下一阶段。

普通首段及固定音轨路径的 AV 中的音频由 PCM 经 Audio VAE 编码，不能标成运行时原始去噪音频。要逐样本保留声音，请在二采提供匹配的 AV 和 `original_audio`。后者仅负责传回原始波形，不参与降噪或替换 AV 条件。未提供时从输入音频 latent 解码。只有视频 latent 则回退到静音。H3 负责核对版本、时长和素材归属，按整体时间轴处理裁切与取整。

## 工作流迁移

旧的实验性整片编排节点已移除。已有的普通 FL2VA、Ref2VA 和手动续接节点保持原来的接线。需要逐幕执行剧本时，由 H3 Engine 或其他调度器负责素材分配、保存、恢复和整片组装。旧实验图需用归档版本打开，不能仅替换单一节点 ID。
