from comfy_api.latest import ComfyExtension

from .color_nodes import TelaColorMatch, TelaH3Soft
from .image_node import TelaImage
from .ideogram_node import TelaIdeogramImage
from .upscaler import TelaImageUpscaler, TelaVideoUpscaler
from .viggle_node import TelaViggleRemake
from .media_v2 import (
    TelaIdeogramOptions, TelaH3ImageOptions, TelaViggleOptions, TelaUpscalerOptions, TelaUpscalerOptionsV2,
    TelaIdeogramImageV2, TelaH3ImageV2, TelaViggleRemakeV2, TelaImageUpscalerV2, TelaVideoUpscalerV2,
)
from .latent_node import TelaPikaLatent
from .av_latent import TelaLoadAVLatent, TelaSaveAVLatent
from .output_latent import TelaLoadLatentFromOutput
from .legacy_controls import upgrade_prompt
from .segment_node import TelaContinuationSettings, TelaDriftControl, TelaSegmentCache, TelaSegmentSamplerV1
from .nodes import TelaAddLoRA, TelaRender, register_plato_keys
from .refine_node import TelaRefineLatent
from .runtime_node import TelaCheckRuntime, register_routes
from .residency import register_lifecycle
from .sampler_node import TelaFL2VASampler, TelaH3Sampler, TelaRef2VASampler
from .sampler_v2 import (
    TelaNativeUpscaleSettings, TelaSpectralSettings,
    TelaRuntimeSettingsV2, TelaRef2VAFramePinsV2,
    TelaFL2VAReferences, TelaFL2VASamplerV2, TelaGuidanceSettings, TelaH3Models, TelaPreviewSettings, TelaRef2VAFramePins, TelaRef2VAReferences, TelaRef2VAReferencesV2,
    TelaJoinH3Segments, TelaPrepareContinuation, TelaRef2VASamplerV2, TelaRef2VATailPins, TelaRuntimeSettings, TelaWindowPrompts, TelaWindowSettings,
)

from .refmod_options import TelaRefModOptions, register_refmods
from .create_refmod import TelaCreateRefMod
from .sampler_v2 import TelaStepCacheSettings
from .media_v2 import TelaIdeogramCanvasV2
from .refvsr_node import TelaRefVSRSettings, TelaRefVSRVideo, TelaVideoEncodingOptions
from .dub_node import TelaDubVideo

WEB_DIRECTORY = "./js"


class TelaExtension(ComfyExtension):
    async def on_load(self):
        from server import PromptServer

        register_refmods()
        register_plato_keys()
        register_routes()
        server = getattr(PromptServer, "instance", None)
        if server is not None:
            register_lifecycle(server)
            if hasattr(server, "add_on_prompt_handler") and not getattr(server, "_mie_tela_controls", False):
                server.add_on_prompt_handler(upgrade_prompt)
                server._mie_tela_controls = True

    async def get_node_list(self):
        return [TelaFL2VASampler, TelaRef2VASampler, TelaCheckRuntime, TelaAddLoRA,
                TelaRender, TelaH3Sampler, TelaPikaLatent, TelaRefineLatent, TelaImage,
                TelaFL2VASamplerV2, TelaRef2VASamplerV2, TelaH3Models,
                TelaRuntimeSettingsV2, TelaUpscalerOptionsV2, TelaRef2VAFramePinsV2,
                TelaRuntimeSettings, TelaWindowSettings, TelaWindowPrompts, TelaPreviewSettings, TelaGuidanceSettings, TelaSpectralSettings,
                TelaFL2VAReferences, TelaRefModOptions, TelaCreateRefMod,
                TelaStepCacheSettings, TelaIdeogramCanvasV2, TelaRefVSRSettings, TelaRefVSRVideo, TelaDubVideo, TelaVideoEncodingOptions,
                TelaRef2VAReferencesV2, TelaRef2VAReferences, TelaRef2VAFramePins, TelaRef2VATailPins, TelaJoinH3Segments,
                TelaPrepareContinuation, TelaSegmentSamplerV1, TelaDriftControl, TelaLoadLatentFromOutput,
                TelaSaveAVLatent, TelaLoadAVLatent,
                TelaContinuationSettings, TelaSegmentCache, TelaNativeUpscaleSettings, TelaColorMatch, TelaH3Soft,
                TelaIdeogramImage, TelaImageUpscaler, TelaVideoUpscaler, TelaViggleRemake,
                TelaIdeogramOptions, TelaH3ImageOptions, TelaViggleOptions, TelaUpscalerOptions,
                TelaIdeogramImageV2, TelaH3ImageV2, TelaViggleRemakeV2, TelaImageUpscalerV2, TelaVideoUpscalerV2]


async def comfy_entrypoint():
    return TelaExtension()
