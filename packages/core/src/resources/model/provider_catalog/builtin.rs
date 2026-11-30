//! Provider presets and alternate endpoints maintained in code.

use super::{ModelProviderEndpointView, ModelProviderView};
use crate::domain::types::ModelProtocol;

pub(super) fn builtin_provider_additional_endpoints(id: &str) -> &'static [ModelProviderEndpointView] {
    use ModelProtocol::{AnthropicMessages, GeminiGenerateContent, OpenaiCompletions, OpenaiResponses};

    match id {
        "sarvam" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.sarvam.ai/v2",
        }],
        "sakana-ai" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.sakana.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.sakana.ai",
            },
        ],
        "qianwen-ai" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://maas.qianwenaiapi.com/compatible-mode/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://maas.qianwenaiapi.com/apps/anthropic",
            },
        ],
        "gmi-cloud" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.gmi-serving.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.gmi-serving.com",
            },
        ],
        "infini-ai" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://cloud.infini-ai.com/maas",
        }],
        "aihubmix" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://aihubmix.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://aihubmix.com",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://aihubmix.com/gemini/v1beta",
            },
        ],
        "opencode-zen" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://opencode.ai/inference/openai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://opencode.ai/inference/anthropic",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://opencode.ai/inference/google/v1beta",
            },
        ],
        "opencode-go" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://opencode.ai/inference/go/openai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://opencode.ai/inference/go/anthropic",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://opencode.ai/inference/go/google/v1beta",
            },
        ],
        "nanogpt" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.nano-gpt.com/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.nano-gpt.com/api",
            },
        ],
        "synthetic" => &[
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.synthetic.new/anthropic",
            },
        ],
        "venice" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.venice.ai/api/v1",
            },
        ],
        "ovhcloud" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            },
        ],
        "upstage" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.upstage.ai/v1",
            },
        ],
        "zenmux" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://zenmux.ai/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://zenmux.ai/api/anthropic",
            },
        ],
        "byteplus" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://ark.ap-southeast.bytepluses.com/api/v3",
            },
        ],
        "longcat" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.longcat.chat/openai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.longcat.chat/anthropic",
            },
        ],
        "iflytek-spark-x2" => &[
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://spark-api-open.xf-yun.com/anthropic/agent",
            },
        ],
        "tencent-tokenhub-cn" => &[
            ModelProviderEndpointView { protocol: OpenaiResponses, base_url: "https://tokenhub.tencentmaas.com/v1" },
            ModelProviderEndpointView { protocol: AnthropicMessages, base_url: "https://tokenhub.tencentmaas.com" },
        ],
        "tencent-tokenhub-global" => &[
            ModelProviderEndpointView { protocol: OpenaiResponses, base_url: "https://tokenhub-intl.tencentcloudmaas.com/v1" },
            ModelProviderEndpointView { protocol: AnthropicMessages, base_url: "https://tokenhub-intl.tencentcloudmaas.com" },
        ],
        "ollama-cloud" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://ollama.com/v1",
            },
        ],
        "vercel-ai-gateway" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://ai-gateway.vercel.sh/v1",
        }],
        "routeway" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://api.routeway.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.routeway.ai",
            },
        ],
        "infron" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://llm.onerouter.pro/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://llm.onerouter.pro",
            },
        ],
        "apinex" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.apinex.bond",
        }],
        "tokenharbor" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://tokenharbor.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://tokenharbor.ai",
            },
        ],
        "iteracompute" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.iteracompute.com/v1",
        }],
        "munito" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://api.munito.ai/inference/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.munito.ai/inference",
            },
        ],
        "ppq" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://api.ppq.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.ppq.ai",
            },
        ],
        "river" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://api.river.ai/v1",
        }],
        "trustedrouter" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://api.trustedrouter.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.trustedrouter.com",
            },
        ],
        "unorouter" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.unorouter.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.unorouter.com",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://api.unorouter.com/v1beta",
            },
        ],
        "orcarouter" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.orcarouter.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.orcarouter.ai",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://api.orcarouter.ai/v1beta",
            },
        ],
        "constellation-gate" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://gateway.constellationgate.ai",
        }],
        "coralbricks" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://inference.coralbricks.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://inference.coralbricks.ai",
            },
        ],
        "agnes-ai" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://apihub.agnes-ai.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://apihub.agnes-ai.com",
            },
        ],
        "agnes-ai-cn" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.agnes-ai.cn/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.agnes-ai.cn",
            },
        ],
        "meta" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://api.meta.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.meta.ai",
            },
        ],
        "maximo-ai" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.maximoai.co/v1",
        }],
        "krafton-raon" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://raon-api.krafton.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://raon-api.krafton.ai",
            },
        ],
        "ant-ling" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.ant-ling.com/anthropic",
        }],
        "antdigital-dtmaas" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://maas-api.antdigital.com/v1",
        }],
        "atria" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://api.atria-asi.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.atria-asi.ai",
            },
        ],
        "unisound" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://maas-api.unisound.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://maas-api.unisound.com/anthropic",
            },
        ],
        "bilibili-index-translate" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://index-translate.bilibili.com/v1",
        }],
        "sensenova" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://token.sensenova.cn/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://token.sensenova.cn",
            },
        ],
        "akashml" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.akashml.com/anthropic",
        }],
        "0g-private-computer" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://router-api.0g.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://router-api.0g.ai",
            },
        ],
        "gonkarouter" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.gonkarouter.io",
        }],
        "anyrouter" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://anyrouter.dev/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://anyrouter.dev/api",
            },
        ],
        "minimax" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.minimax.io/anthropic",
        }],
        "minimax-cn" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.minimax.cn/anthropic",
        }],
        "volcengine" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://ark.cn-beijing.volces.com/api/v3",
        }],
        "volcengine-coding-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://ark.cn-beijing.volces.com/api/coding",
        }],
        "baidu-qianfan-coding-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://qianfan.baidubce.com/anthropic/coding",
        }],
        "google" => &[
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://generativelanguage.googleapis.com/v1beta",
            },
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
            },
        ],
        "zai-coding-plan" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.z.ai/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.z.ai/api/anthropic",
            },
        ],
        "zhipuai-coding-plan" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://open.bigmodel.cn/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://open.bigmodel.cn/api/anthropic",
            },
        ],
        "alibaba-coding-plan-cn" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic",
        }],
        "alibaba-coding-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://coding-intl.dashscope.aliyuncs.com/apps/anthropic",
        }],
        "alibaba-token-plan-cn" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic",
        }],
        "alibaba-token-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic",
        }],
        "xiaomi-token-plan-cn" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://token-plan-cn.xiaomimimo.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://token-plan-cn.xiaomimimo.com/anthropic",
            },
        ],
        "xiaomi-token-plan-sgp" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://token-plan-sgp.xiaomimimo.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://token-plan-sgp.xiaomimimo.com/anthropic",
            },
        ],
        "xiaomi-token-plan-ams" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://token-plan-ams.xiaomimimo.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://token-plan-ams.xiaomimimo.com/anthropic",
            },
        ],
        "kimi-for-coding" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.kimi.com/coding/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.kimi.com/coding",
            },
        ],
        "kimi-for-coding-global" => &[
            ModelProviderEndpointView { protocol: OpenaiResponses, base_url: "https://api.kimi.ai/coding/v1" },
            ModelProviderEndpointView { protocol: AnthropicMessages, base_url: "https://api.kimi.ai/coding" },
        ],
        "minimax-coding-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.minimax.io/anthropic",
        }],
        "minimax-cn-coding-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.minimax.cn/anthropic",
        }],
        "stepfun-step-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.stepfun.com/step_plan",
        }],
        "stepfun-ai-step-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.stepfun.ai/step_plan",
        }],
        "tencent-coding-plan" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.lkeap.cloud.tencent.com/coding/anthropic",
        }],
        "tencent-token-plan" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://tokenhub.tencentmaas.com/plan/v3",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://tokenhub.tencentmaas.com/plan/anthropic",
            },
        ],
        "tencent-token-plan-global" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://tokenhub-intl.tencentcloudmaas.com/plan/v3",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://tokenhub-intl.tencentcloudmaas.com/plan/anthropic",
            },
        ],
        "scnet" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.scnet.cn/api/llm/anthropic",
        }],
        "oxion-ai" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://oxionai.com",
        }],
        "larprouter" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://lutheos.com",
        }],
        "stark-relay" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://starkrelay.bond/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://starkrelay.bond",
            },
        ],
        "mango-inference" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.mangoboost.io",
        }],
        "darkbloom" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.darkbloom.dev/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.darkbloom.dev",
            },
        ],
        "inworld" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.inworld.ai/v1",
        }],
        "amd-token-factory" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://developer.amd.com.cn/radeon/api",
        }],
        "subq" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.subq.ai/v1",
        }],
        "intern-inkstone" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://discovery-api.intern-ai.org.cn/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://discovery-api.intern-ai.org.cn",
            },
        ],
        "decuff" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.decuff.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.decuff.ai",
            },
        ],
        "token360" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.token360.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.token360.ai",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://api.token360.ai/v1beta",
            },
        ],
        "xkiro" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.xkiro.com",
        }],
        "optracloud" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.optracloud.com",
        }],
        "ifm" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.ifm.ai/v1",
        }],
        "edenai" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.edenai.run/v3",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.edenai.run/v3",
            },
        ],
        "freeinference" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://freeinference.org/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://freeinference.org/anthropic",
            },
        ],
        "nararouter" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://router.bynara.id/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://router.bynara.id",
            },
        ],
        "zro" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://zro.moonmath.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://zro.moonmath.ai",
            },
        ],
        "nodecode" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.nodecode.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.nodecode.ai",
            },
        ],
        "edgeone-makers" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://ai-gateway.edgeone.link",
        }],
        "sailresearch" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.sailresearch.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.sailresearch.com",
            },
        ],
        "anyapi" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.anyapi.ai",
        }],
        "inferbase" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.inferbase.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.inferbase.ai",
            },
        ],
        "itzi" => &[
            ModelProviderEndpointView {
                protocol: OpenaiCompletions,
                base_url: "https://itzi.app/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://itzi.app",
            },
        ],
        "gonka-broker" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://proxy.gonkabroker.com",
        }],
        "stepfun" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.stepfun.com/v1",
        }],
        "moonshotai" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.moonshot.ai/v1",
        }],
        "deepseek" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.deepseek.com",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.deepseek.com/anthropic",
            },
        ],
        "xiaomi" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.xiaomimimo.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.xiaomimimo.com/anthropic",
            },
        ],
        "sambanova" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.sambanova.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.sambanova.ai",
            },
        ],
        "fireworks" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.fireworks.ai/inference",
        }],
        "baseten" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://inference.baseten.co/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://inference.baseten.co",
            },
        ],
        // These templates default to Responses. Chat Completions stays available
        // on the same documented base and does not replace that default.
        "openrouter" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://openrouter.ai/api/v1",
        }],
        "openai" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://api.openai.com/v1",
        }],
        "poe" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://api.poe.com/v1",
        }],
        "nebius" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://api.tokenfactory.nebius.com/v1",
        }],
        "requesty" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://router.requesty.ai/v1",
        }],
        "huggingface" => &[ModelProviderEndpointView {
            protocol: OpenaiCompletions,
            base_url: "https://router.huggingface.co/v1",
        }],
        "bazaarlink" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.bazaarlink.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.bazaarlink.ai",
            },
        ],
        "novai" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://aiapi-pro.com/v1",
        }],
        "dahl-inference" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://inference.dahl.global/v1",
        }],
        "runcrate" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.runcrate.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.runcrate.ai",
            },
        ],
        "bytez" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.bytez.com/models/v2/openai/v1",
        }],
        "vectoree" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://vectoree.ai/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://vectoree.ai/api",
            },
        ],
        "onysoft" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.onysoft.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.onysoft.com",
            },
        ],
        "coarena" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://coarena.ai/api/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://coarena.ai/api",
            },
        ],
        "twigpine-opengateway" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.twigpine.com",
        }],
        "hiapi" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.hiapi.ai/v1",
        }],
        "maritaca" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://chat.maritaca.ai/api/v1",
        }],
        "crowllm" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://crowllm.com",
        }],
        "respan" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://gateway.respan.ai",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://gateway.respan.ai",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://gateway.respan.ai/v1beta",
            },
        ],
        "cheapllm-shop" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://cheapllm.shop/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://cheapllm.shop",
            },
        ],
        "powertokens" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.powertokens.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.powertokens.ai",
            },
        ],
        "puter" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.puter.com/puterai/anthropic",
        }],
        "ucloud-modelverse" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.modelverse.cn/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.modelverse.cn",
            },
            ModelProviderEndpointView {
                protocol: GeminiGenerateContent,
                base_url: "https://api.modelverse.cn/v1beta",
            },
        ],
        "moss" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.mosi.cn/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.mosi.cn",
            },
        ],
        "minekuai" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://minekuai.cn/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://minekuai.cn",
            },
        ],
        "radium" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.radium.cloud",
        }],
        "logfare" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://logfare.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://logfare.ai",
            },
        ],
        "synap" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://synap402.com",
        }],
        "flonno" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://www.flonno.com",
        }],
        "fumolab" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://capi.fumolab.ai/api/fusion/v1",
        }],
        "amd-token-lab" => &[ModelProviderEndpointView {
            protocol: AnthropicMessages,
            base_url: "https://api.tokenlab.amd.com",
        }],
        "mara" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.cloud.mara.com/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.cloud.mara.com",
            },
        ],
        "openference" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.openference.com/v1",
        }],
        "sakura-ai-engine" => &[ModelProviderEndpointView {
            protocol: OpenaiResponses,
            base_url: "https://api.ai.sakura.ad.jp/v1",
        }],
        "arena-api" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.arena.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.arena.ai",
            },
        ],
        // Chat Completions and Responses share the /v1 base. The Anthropic
        // client appends /v1/messages, so Messages stays on the origin.
        "infercom" => &[
            ModelProviderEndpointView {
                protocol: OpenaiResponses,
                base_url: "https://api.infercom.ai/v1",
            },
            ModelProviderEndpointView {
                protocol: AnthropicMessages,
                base_url: "https://api.infercom.ai",
            },
        ],
        _ => &[],
    }
}

// Plan-specific endpoints and their official references are audited in
// `packages/core/src/resources/model/PROVIDER_SOURCES.md`.
pub(super) const MODEL_PROVIDERS: &[ModelProviderView] = &[
    ModelProviderView {
        id: "portkey",
        name: "Portkey",
        default_base_url: Some("https://api.portkey.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "helicone",
        name: "Helicone AI Gateway",
        default_base_url: Some("https://ai-gateway.helicone.ai"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ppio",
        name: "PPIO",
        default_base_url: Some("https://api.ppio.com/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "infini-ai",
        name: "Infini AI GenStudio",
        default_base_url: Some("https://cloud.infini-ai.com/maas/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "aihubmix",
        name: "AIHubMix",
        default_base_url: Some("https://aihubmix.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "302-ai",
        name: "302.AI",
        default_base_url: Some("https://api.302ai.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "opencode-zen",
        name: "OpenCode Zen",
        default_base_url: Some("https://opencode.ai/inference/openai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "opencode-go",
        name: "OpenCode Go",
        default_base_url: Some("https://opencode.ai/inference/go/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "kilo-gateway",
        name: "Kilo Gateway",
        default_base_url: Some("https://ai-gateway.kilo.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "nanogpt",
        name: "NanoGPT",
        default_base_url: Some("https://api.nano-gpt.com/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "synthetic",
        name: "Synthetic",
        default_base_url: Some("https://api.synthetic.new/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "chutes",
        name: "Chutes",
        default_base_url: Some("https://llm.chutes.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "featherless-ai",
        name: "Featherless AI",
        default_base_url: Some("https://api.featherless.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "venice",
        name: "Venice",
        default_base_url: Some("https://api.venice.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "friendli",
        name: "FriendliAI",
        default_base_url: Some("https://api.friendli.ai/serverless/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "inference-net",
        name: "Inference.net",
        default_base_url: Some("https://api.inference.net/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ovhcloud",
        name: "OVHcloud AI Endpoints",
        default_base_url: Some("https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "upstage",
        name: "Upstage",
        default_base_url: Some("https://api.upstage.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "ai21",
        name: "AI21 Labs",
        default_base_url: Some("https://api.ai21.com/studio/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "zenmux",
        name: "ZenMux",
        default_base_url: Some("https://zenmux.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "byteplus",
        name: "BytePlus ModelArk",
        default_base_url: Some("https://ark.ap-southeast.bytepluses.com/api/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tencent-tokenhub-cn",
        name: "Tencent TokenHub (China)",
        default_base_url: Some("https://tokenhub.tencentmaas.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tencent-tokenhub-global",
        name: "Tencent TokenHub (Global)",
        default_base_url: Some("https://tokenhub-intl.tencentcloudmaas.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tencent-hunyuan-legacy",
        name: "Tencent Hunyuan (Legacy)",
        default_base_url: Some("https://api.hunyuan.cloud.tencent.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "longcat",
        name: "LongCat",
        default_base_url: Some("https://api.longcat.chat/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "iflytek-spark-x2",
        name: "iFLYTEK Spark X2",
        default_base_url: Some("https://spark-api-open.xf-yun.com/agent/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "iflytek-spark-classic",
        name: "iFLYTEK Spark Classic",
        default_base_url: Some("https://spark-api-open.xf-yun.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "nscale",
        name: "Nscale",
        default_base_url: Some("https://inference.api.nscale.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "io-net",
        name: "io.net",
        default_base_url: Some("https://api.intelligence.io.solutions/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "inception",
        name: "Inception",
        default_base_url: Some("https://api.inceptionlabs.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "agnes-ai",
        name: "Agnes AI",
        default_base_url: Some("https://apihub.agnes-ai.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "agnes-ai-cn",
        name: "Agnes AI (China)",
        default_base_url: Some("https://api.agnes-ai.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "meta",
        name: "Meta Model API",
        default_base_url: Some("https://api.meta.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "maximo-ai",
        name: "Maximo AI",
        default_base_url: Some("https://api.maximoai.co/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "krafton-raon",
        name: "KRAFTON Raon",
        default_base_url: Some("https://raon-api.krafton.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "ollama-cloud",
        name: "Ollama Cloud",
        default_base_url: Some("https://ollama.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tinfoil-proxy",
        name: "Tinfoil Proxy",
        default_base_url: Some("http://127.0.0.1:3301/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "local",
    },
    ModelProviderView {
        id: "vercel-ai-gateway",
        name: "Vercel AI Gateway",
        default_base_url: Some("https://ai-gateway.vercel.sh/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "routeway",
        name: "Routeway",
        default_base_url: Some("https://api.routeway.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "infron",
        name: "Infron",
        default_base_url: Some("https://llm.onerouter.pro/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "apinex",
        name: "APInex",
        default_base_url: Some("https://api.apinex.bond/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "tokenharbor",
        name: "Token Harbor",
        default_base_url: Some("https://tokenharbor.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "flock",
        name: "FLock API Platform",
        default_base_url: Some("https://api.flock.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "codecraft",
        name: "CodeCraft API",
        default_base_url: Some("https://codecraftapi.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "beatapi",
        name: "BeatAPI",
        default_base_url: Some("https://api.beatapi.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "experiential-labs",
        name: "Experiential Labs",
        default_base_url: Some("https://api.experientiallabs.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "runanywhere",
        name: "RunAnywhere",
        default_base_url: Some("https://inference.runanywhere.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "coralbricks",
        name: "Coral Bricks",
        default_base_url: Some("https://inference.coralbricks.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "clean-apis",
        name: "Clean APIs",
        default_base_url: Some("https://cleanapis.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "dolphin",
        name: "Dolphin AI",
        default_base_url: Some("https://lighthouse.dphn.ai/run/text-v/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "iteracompute",
        name: "IteraCompute",
        default_base_url: Some("https://api.iteracompute.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "llmtr",
        name: "LLMTR",
        default_base_url: Some("https://llmtr.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "munito",
        name: "Munito",
        default_base_url: Some("https://api.munito.ai/inference/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "nous-portal",
        name: "Nous Portal",
        default_base_url: Some("https://inference-api.nousresearch.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ppq",
        name: "PayPerQ",
        default_base_url: Some("https://api.ppq.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "river",
        name: "River AI",
        default_base_url: Some("https://api.river.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "trustedrouter",
        name: "TrustedRouter",
        default_base_url: Some("https://api.trustedrouter.com/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "unorouter",
        name: "UnoRouter",
        default_base_url: Some("https://api.unorouter.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "orcarouter",
        name: "OrcaRouter",
        default_base_url: Some("https://api.orcarouter.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "fikra",
        name: "Fikra API",
        default_base_url: Some("https://api.fikraapi.co.ke/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "constellation-gate",
        name: "Constellation Gate",
        default_base_url: Some("https://gateway.constellationgate.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ant-ling",
        name: "Ant Ling (蚂蚁百灵)",
        default_base_url: Some("https://api.ant-ling.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "antdigital-dtmaas",
        name: "Ant Digital DTMaaS (蚂蚁数科)",
        default_base_url: Some("https://maas-api.antdigital.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "unisound",
        name: "Unisound MaaS (云知声)",
        default_base_url: Some("https://maas-api.unisound.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "bilibili-index-translate",
        name: "Bilibili Index-Translate (哔哩哔哩)",
        default_base_url: Some("https://index-translate.bilibili.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "sensenova",
        name: "SenseNova Token Plan (商汤日日新)",
        default_base_url: Some("https://token.sensenova.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "akashml",
        name: "AkashML",
        default_base_url: Some("https://api.akashml.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "indicstack",
        name: "IndicStack",
        default_base_url: Some("https://api.indicstack.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "0g-private-computer",
        name: "0G Private Computer",
        default_base_url: Some("https://router-api.0g.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "gonkarouter",
        name: "GonkaRouter",
        default_base_url: Some("https://api.gonkarouter.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "runinfra",
        name: "RunInfra",
        default_base_url: Some("https://api.runinfra.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "nomask",
        name: "NoMask",
        default_base_url: Some("https://nomask.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "anyrouter",
        name: "AnyRouter",
        default_base_url: Some("https://anyrouter.dev/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "yeta",
        name: "Yeta",
        default_base_url: Some("https://platform.yeta.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "scnet",
        name: "SCNet (超算互联网)",
        default_base_url: Some("https://api.scnet.cn/api/llm/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "oxion-ai",
        name: "Oxion AI",
        default_base_url: Some("https://oxionai.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "inferx",
        name: "InferX",
        default_base_url: Some("https://model.inferx.net/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "blazerail",
        name: "BlazeRail",
        default_base_url: Some("https://api.blazerail.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "larprouter",
        name: "Lutheos",
        default_base_url: Some("https://lutheos.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "stark-relay",
        name: "Stark Relay",
        default_base_url: Some("https://starkrelay.bond/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "pojiaai",
        name: "Pojia AI",
        default_base_url: Some("https://api.pojia.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "mango-inference",
        name: "Mango Inference",
        default_base_url: Some("https://api.mangoboost.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "darkbloom",
        name: "Darkbloom",
        default_base_url: Some("https://api.darkbloom.dev/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "scaledown",
        name: "ScaleDown",
        default_base_url: Some("https://api.scaledown.xyz/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "empero",
        name: "Empero",
        default_base_url: Some("https://free.empero.org/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "inworld",
        name: "Inworld",
        default_base_url: Some("https://api.inworld.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "amd-token-factory",
        name: "AMD Token Factory",
        default_base_url: Some("https://developer.amd.com.cn/radeon/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "subq",
        name: "SubQ",
        default_base_url: Some("https://api.subq.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "whatstoken",
        name: "WhatsToken.AI",
        default_base_url: Some("https://www.whatstoken.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "intern-inkstone",
        name: "Intern InkStone (书生·端砚)",
        default_base_url: Some("https://discovery-api.intern-ai.org.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "swarms",
        name: "Swarms",
        default_base_url: Some("https://api.swarms.world/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "decuff",
        name: "decuff",
        default_base_url: Some("https://api.decuff.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "helmholtz-blablador",
        name: "Helmholtz Blablador",
        default_base_url: Some("https://api.blablador.fz-juelich.de/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "token360",
        name: "Token360",
        default_base_url: Some("https://api.token360.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "asi-cloud",
        name: "ASI:Cloud",
        default_base_url: Some("https://inference.asicloud.cudos.org/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "xkiro",
        name: "xKiro",
        default_base_url: Some("https://api.xkiro.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "optracloud",
        name: "OptraCloud",
        default_base_url: Some("https://api.optracloud.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "edenai",
        name: "Eden AI",
        default_base_url: Some("https://api.edenai.run/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "nararouter",
        name: "NaraRouter",
        default_base_url: Some("https://router.bynara.id/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "zro",
        name: "Zro",
        default_base_url: Some("https://zro.moonmath.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "llm7",
        name: "LLM7.io",
        default_base_url: Some("https://api.llm7.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "edgeone-makers",
        name: "EdgeOne Makers Models",
        default_base_url: Some("https://ai-gateway.edgeone.link/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "nodecode",
        name: "Nodecode",
        default_base_url: Some("https://api.nodecode.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "freeinference",
        name: "FreeInference",
        default_base_url: Some("https://freeinference.org/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ifm",
        name: "IFM",
        default_base_url: Some("https://api.ifm.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "exaone",
        name: "EXAONE API Platform",
        default_base_url: Some("https://api.exaone.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "sailresearch",
        name: "Sail Research",
        default_base_url: Some("https://api.sailresearch.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "vllm-semantic-router",
        name: "vLLM Semantic Router",
        default_base_url: Some("https://app.vllm-sr.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "fortytwo-engine",
        name: "Fortytwo Engine",
        default_base_url: Some("https://api.fortytwo.network/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "anyapi",
        name: "AnyAPI",
        default_base_url: Some("https://api.anyapi.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "inferbase",
        name: "Inferbase",
        default_base_url: Some("https://api.inferbase.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "opentyphoon",
        name: "OpenTyphoon",
        default_base_url: Some("https://api.opentyphoon.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "regolo",
        name: "Regolo",
        default_base_url: Some("https://api.regolo.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "itzi",
        name: "Itzi",
        default_base_url: Some("https://itzi.app/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "gonka-broker",
        name: "Gonka Broker",
        default_base_url: Some("https://proxy.gonkabroker.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "bazaarlink",
        name: "BazaarLink",
        default_base_url: Some("https://api.bazaarlink.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "novai",
        name: "NovAI",
        default_base_url: Some("https://aiapi-pro.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "dahl-inference",
        name: "Dahl Inference",
        default_base_url: Some("https://inference.dahl.global/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "meganova",
        name: "MegaNova AI",
        default_base_url: Some("https://api.meganova.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "runcrate",
        name: "Runcrate",
        default_base_url: Some("https://api.runcrate.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "moark",
        name: "模力方舟（Moark）",
        default_base_url: Some("https://api.moark.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "bytez",
        name: "Bytez",
        default_base_url: Some("https://api.bytez.com/models/v2/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "llmkiwi",
        name: "LLM.kiwi",
        default_base_url: Some("https://api.llm.kiwi/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "sea-lion",
        name: "SEA-LION（AI Singapore）",
        default_base_url: Some("https://api.sea-lion.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "aion-labs",
        name: "Aion Labs",
        default_base_url: Some("https://api.aionlabs.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "publicai",
        name: "Public AI",
        default_base_url: Some("https://api.publicai.co/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "kiosapi",
        name: "Kiosapi.id",
        default_base_url: Some("https://api.kiosapi.id/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "simplellm",
        name: "SimpleLLM",
        default_base_url: Some("https://api.simplellm.eu/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "helyx-ai",
        name: "Helyx AI",
        default_base_url: Some("https://helyxai.space/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "hyperbolic",
        name: "Hyperbolic",
        default_base_url: Some("https://api.hyperbolic.ai/inference/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "vectoree",
        name: "Vectoree",
        default_base_url: Some("https://vectoree.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "onysoft",
        name: "Onysoft",
        default_base_url: Some("https://api.onysoft.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "coarena",
        name: "Coarena",
        default_base_url: Some("https://coarena.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "twigpine-opengateway",
        name: "Twigpine OpenGateway",
        default_base_url: Some("https://api.twigpine.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "hiapi",
        name: "HiAPI",
        default_base_url: Some("https://api.hiapi.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "maritaca",
        name: "Maritaca AI",
        default_base_url: Some("https://chat.maritaca.ai/api"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "crowllm",
        name: "CrowLLM",
        default_base_url: Some("https://crowllm.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "respan",
        name: "Respan",
        default_base_url: Some("https://gateway.respan.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "hetzner-experiments",
        name: "Hetzner Experiments Inference",
        default_base_url: Some("https://inference.hetzner.com/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "cheapllm-shop",
        name: "cheapllm.shop",
        default_base_url: Some("https://cheapllm.shop/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "powertokens",
        name: "PowerTokens",
        default_base_url: Some("https://api.powertokens.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "free-ai",
        name: "Free.ai",
        default_base_url: Some("https://api.free.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "free-ai-full",
        name: "Free.ai Full API",
        default_base_url: Some("https://api.free.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "suanli-maas",
        name: "共绩算力 MaaS",
        default_base_url: Some("https://api.suanli.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "botscanner",
        name: "Botscanner (AutoBench Router)",
        default_base_url: Some("https://api.autobench.org/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "cucloud",
        name: "联通云 Token Plan",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "puter",
        name: "Puter AI Gateway",
        default_base_url: Some("https://api.puter.com/puterai/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ucloud-modelverse",
        name: "UCloud 星图 AstraFlow（ModelVerse）",
        default_base_url: Some("https://api.modelverse.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "moss",
        name: "MOSS API",
        default_base_url: Some("https://api.mosi.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "minekuai",
        name: "麦块云",
        default_base_url: Some("https://minekuai.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "radium",
        name: "Radium",
        default_base_url: Some("https://api.radium.cloud/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "logfare",
        name: "Logfare",
        default_base_url: Some("https://logfare.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "synap",
        name: "Synap",
        default_base_url: Some("https://synap402.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "flonno",
        name: "Flonno",
        default_base_url: Some("https://www.flonno.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "fumolab",
        name: "FUMO Lab",
        default_base_url: Some("https://capi.fumolab.ai/api/fusion/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "plamo",
        name: "PLaMo",
        default_base_url: Some("https://api.platform.preferredai.jp/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "amd-token-lab",
        name: "AMD Token Lab",
        default_base_url: Some("https://api.tokenlab.amd.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "telnyx",
        name: "Telnyx Inference",
        default_base_url: Some("https://api.telnyx.com/v2/ai/openai"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ecloud-moma",
        name: "移动云 MoMA",
        default_base_url: Some("https://moma.cmecloud.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "mara",
        name: "MARA Cloud",
        default_base_url: Some("https://api.cloud.mara.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "kyrune",
        name: "Kyrune",
        default_base_url: Some("https://kyrune.com/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "merkium",
        name: "Merkium",
        default_base_url: Some("https://chat.merkium.nl/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "packetai",
        name: "packet.ai Token Factory",
        default_base_url: Some("https://api.packet.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "baichuan",
        name: "百川大模型",
        default_base_url: Some("https://api.baichuan-ai.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "axforge",
        name: "AxForge",
        default_base_url: Some("https://api.axforge.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "openference",
        name: "Openference",
        default_base_url: Some("https://api.openference.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ai-horde",
        name: "AI Horde",
        default_base_url: Some("https://oai.aihorde.net/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "sakura-ai-engine",
        name: "さくらのAI Engine",
        default_base_url: Some("https://api.ai.sakura.ad.jp/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "arena-api",
        name: "Arena API",
        default_base_url: Some("https://api.arena.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "blockrun",
        name: "BlockRun Free",
        default_base_url: Some("https://blockrun.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "infomaniak-ai-services",
        name: "Infomaniak AI Services",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "sarvam",
        name: "Sarvam AI",
        default_base_url: Some("https://api.sarvam.ai/v2"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "qianwen-ai",
        name: "千问AI平台",
        default_base_url: Some("https://maas.qianwenaiapi.com/compatible-mode/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "sakana-ai",
        name: "Sakana AI",
        default_base_url: Some("https://api.sakana.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "sakana-fugu",
        name: "Sakana Fugu (Custom Endpoint)",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "google-vertex-express",
        name: "Google Vertex AI Express",
        default_base_url: Some("https://aiplatform.googleapis.com/v1/publishers/google"),
        default_protocol: ModelProtocol::GeminiGenerateContent,
        category: "official",
    },
    ModelProviderView {
        id: "esa-eve",
        name: "ESA EVE",
        default_base_url: Some("https://eve-chat.chat/api/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "infercom",
        name: "Infercom",
        default_base_url: Some("https://api.infercom.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "azure-openai",
        name: "Azure OpenAI",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "amazon-bedrock-mantle",
        name: "Amazon Bedrock Mantle",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "amazon-bedrock",
        name: "Amazon Bedrock",
        default_base_url: None,
        default_protocol: ModelProtocol::AwsBedrockConverse,
        category: "official",
    },
    ModelProviderView {
        id: "cloudflare-workers-ai",
        name: "Cloudflare Workers AI",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "deepinfra",
        name: "DeepInfra",
        default_base_url: Some("https://api.deepinfra.com/v1/openai"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "gmi-cloud",
        name: "GMI Cloud",
        default_base_url: Some("https://api.gmi-serving.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "sambanova",
        name: "SambaNova",
        default_base_url: Some("https://api.sambanova.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "perplexity",
        name: "Perplexity Sonar",
        default_base_url: Some("https://api.perplexity.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "volcengine",
        name: "Volcengine Ark (火山方舟)",
        default_base_url: Some("https://ark.cn-beijing.volces.com/api/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "volcengine-coding-plan",
        name: "Volcengine Coding Plan (火山方舟)",
        default_base_url: Some("https://ark.cn-beijing.volces.com/api/coding/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "baidu-qianfan",
        name: "Baidu Qianfan (百度千帆)",
        default_base_url: Some("https://qianfan.baidubce.com/v2"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "baidu-qianfan-coding-plan",
        name: "Baidu Qianfan Coding Plan (百度千帆)",
        default_base_url: Some("https://qianfan.baidubce.com/v2/coding"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "minimax",
        name: "MiniMax (Global)",
        default_base_url: Some("https://api.minimax.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "minimax-cn",
        name: "MiniMax (China)",
        default_base_url: Some("https://api.minimax.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "stepfun",
        name: "StepFun (China)",
        default_base_url: Some("https://api.stepfun.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "stepfun-global",
        name: "StepFun (Global)",
        default_base_url: Some("https://api.stepfun.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "zhipuai",
        name: "Zhipu AI (智谱)",
        default_base_url: Some("https://open.bigmodel.cn/api/paas/v4"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "moonshotai-cn",
        name: "Moonshot AI (China)",
        default_base_url: Some("https://api.moonshot.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "alibaba-international",
        name: "Alibaba Cloud (Singapore)",
        default_base_url: Some("https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "siliconflow-cn",
        name: "SiliconFlow (China)",
        default_base_url: Some("https://api.siliconflow.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "openrouter",
        name: "OpenRouter",
        default_base_url: Some("https://openrouter.ai/api/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "anthropic",
        name: "Anthropic",
        default_base_url: Some("https://api.anthropic.com"),
        default_protocol: ModelProtocol::AnthropicMessages,
        category: "official",
    },
    ModelProviderView {
        id: "openai",
        name: "OpenAI",
        default_base_url: Some("https://api.openai.com/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "google",
        name: "Google AI Studio",
        default_base_url: Some("https://generativelanguage.googleapis.com/v1beta"),
        default_protocol: ModelProtocol::GeminiInteractions,
        category: "official",
    },
    ModelProviderView {
        id: "xai",
        name: "xAI",
        default_base_url: Some("https://api.x.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "mistral",
        name: "Mistral AI",
        default_base_url: Some("https://api.mistral.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "sarashina",
        name: "Sarashina",
        default_base_url: Some("https://api.sarashina.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "liquid-ai",
        name: "Liquid AI",
        default_base_url: Some("https://api.liquid.ai/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "atria",
        name: "Atria",
        default_base_url: Some("https://api.atria-asi.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "official",
    },
    ModelProviderView {
        id: "cohere",
        name: "Cohere",
        default_base_url: Some("https://api.cohere.ai/compatibility/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "deepseek",
        name: "DeepSeek",
        default_base_url: Some("https://api.deepseek.com"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "groq",
        name: "Groq",
        default_base_url: Some("https://api.groq.com/openai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "alibaba",
        name: "Alibaba Cloud",
        default_base_url: Some("https://dashscope.aliyuncs.com/compatible-mode/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "alibaba-coding-plan-cn",
        name: "Alibaba Coding Plan (China)",
        default_base_url: Some("https://coding.dashscope.aliyuncs.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "alibaba-coding-plan",
        name: "Alibaba Coding Plan (Global)",
        default_base_url: Some("https://coding-intl.dashscope.aliyuncs.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "alibaba-token-plan-cn",
        name: "Alibaba Token Plan (China)",
        default_base_url: Some(
            "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
        ),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "alibaba-token-plan",
        name: "Alibaba Token Plan (Global)",
        default_base_url: Some(
            "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
        ),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "xiaomi",
        name: "Xiaomi MiMo",
        default_base_url: Some("https://api.xiaomimimo.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "xiaomi-token-plan-cn",
        name: "Xiaomi MiMo Token Plan (China)",
        default_base_url: Some("https://token-plan-cn.xiaomimimo.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "xiaomi-token-plan-sgp",
        name: "Xiaomi MiMo Token Plan (Singapore)",
        default_base_url: Some("https://token-plan-sgp.xiaomimimo.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "xiaomi-token-plan-ams",
        name: "Xiaomi MiMo Token Plan (Europe)",
        default_base_url: Some("https://token-plan-ams.xiaomimimo.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "moonshotai",
        name: "Moonshot AI",
        default_base_url: Some("https://api.moonshot.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "kimi-for-coding",
        name: "Kimi Code Membership",
        default_base_url: Some("https://api.kimi.com/coding/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "kimi-for-coding-global",
        name: "Kimi For Coding (Global)",
        default_base_url: Some("https://api.kimi.ai/coding/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "zai",
        name: "Z.AI",
        default_base_url: Some("https://api.z.ai/api/paas/v4"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "zai-coding-plan",
        name: "Z.AI Coding Plan",
        default_base_url: Some("https://api.z.ai/api/coding/paas/v4"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "zhipuai-coding-plan",
        name: "Zhipu AI Coding Plan (China)",
        default_base_url: Some("https://open.bigmodel.cn/api/coding/paas/v4"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "minimax-coding-plan",
        name: "MiniMax M Plan (Global)",
        default_base_url: Some("https://api.minimax.io/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "minimax-cn-coding-plan",
        name: "MiniMax M Plan (China)",
        default_base_url: Some("https://api.minimax.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "stepfun-step-plan",
        name: "StepFun Step Plan (China)",
        default_base_url: Some("https://api.stepfun.com/step_plan/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "stepfun-ai-step-plan",
        name: "StepFun Step Plan (Global)",
        default_base_url: Some("https://api.stepfun.ai/step_plan/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tencent-coding-plan",
        name: "Tencent Cloud Coding Plan (China)",
        default_base_url: Some("https://api.lkeap.cloud.tencent.com/coding/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tencent-token-plan",
        name: "Tencent Cloud Token Plan (China)",
        default_base_url: Some("https://tokenhub.tencentmaas.com/plan/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "tencent-token-plan-global",
        name: "Tencent Cloud Token Plan (Global)",
        default_base_url: Some("https://tokenhub-intl.tencentcloudmaas.com/plan/v3"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "nvidia",
        name: "NVIDIA NIM",
        default_base_url: Some("https://integrate.api.nvidia.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "cerebras",
        name: "Cerebras",
        default_base_url: Some("https://api.cerebras.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "official",
    },
    ModelProviderView {
        id: "siliconflow",
        name: "SiliconFlow",
        default_base_url: Some("https://api.siliconflow.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "together",
        name: "Together AI",
        default_base_url: Some("https://api.together.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "fireworks",
        name: "Fireworks AI",
        default_base_url: Some("https://api.fireworks.ai/inference/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "poe",
        name: "Poe",
        default_base_url: Some("https://api.poe.com/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "huggingface",
        name: "Hugging Face",
        default_base_url: Some("https://router.huggingface.co/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "novita-ai",
        name: "Novita AI",
        default_base_url: Some("https://api.novita.ai/openai"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "qiniu-ai",
        name: "Qiniu AI",
        default_base_url: Some("https://api.qnaigc.com/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "digitalocean",
        name: "DigitalOcean Inference",
        default_base_url: Some("https://inference.do-ai.run/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "modelscope",
        name: "ModelScope",
        default_base_url: Some("https://api-inference.modelscope.cn/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "scaleway",
        name: "Scaleway Generative APIs",
        default_base_url: Some("https://api.scaleway.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "nebius",
        name: "Nebius Token Factory",
        default_base_url: Some("https://api.tokenfactory.nebius.com/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "requesty",
        name: "Requesty",
        default_base_url: Some("https://router.requesty.ai/v1"),
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "gateway",
    },
    ModelProviderView {
        id: "baseten",
        name: "Baseten",
        default_base_url: Some("https://inference.baseten.co/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "wandb",
        name: "Weights & Biases (CoreWeave)",
        default_base_url: Some("https://api.inference.wandb.ai/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "gateway",
    },
    ModelProviderView {
        id: "ollama",
        name: "Ollama",
        default_base_url: Some("http://localhost:11434/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "local",
    },
    ModelProviderView {
        id: "lm-studio",
        name: "LM Studio",
        default_base_url: Some("http://localhost:1234/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "local",
    },
    ModelProviderView {
        id: "vllm",
        name: "vLLM",
        default_base_url: Some("http://localhost:8000/v1"),
        default_protocol: ModelProtocol::OpenaiCompletions,
        category: "local",
    },
    ModelProviderView {
        id: "custom",
        name: "Custom Provider",
        default_base_url: None,
        default_protocol: ModelProtocol::OpenaiResponses,
        category: "custom",
    },
];
