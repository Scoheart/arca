//! Provider templates projected from the shared Models.dev catalog.

use crate::domain::types::{AuthRequirement, ModelProtocol, ModelProviderProtocolConfig};
use serde::{Deserialize, Serialize, Serializer};
use std::collections::BTreeMap;
use std::sync::LazyLock;

#[derive(Debug, Clone)]
pub struct ModelProviderView {
    pub id: &'static str,
    pub name: &'static str,
    pub default_base_url: Option<&'static str>,
    pub default_protocol: ModelProtocol,
    pub category: &'static str,
    template: &'static ProviderTemplate,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ModelProviderEndpointView {
    pub protocol: ModelProtocol,
    pub base_url: String,
}

/// Display-only hints for account, region and other private configuration.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ModelProviderSetupView {
    pub base_url_placeholder: String,
    pub hint: String,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ModelProviderPortalView {
    pub url: String,
    pub kind: ModelProviderPortalKind,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum ModelProviderPortalKind {
    ApiKey,
    Console,
    Setup,
}

#[derive(Debug, Deserialize, Serialize)]
struct ProviderTemplate {
    id: String,
    catalog_id: String,
    name: String,
    aliases: Vec<String>,
    docs_url: Option<String>,
    portal: Option<ModelProviderPortalView>,
    default_base_url: Option<String>,
    default_protocol: ModelProtocol,
    additional_endpoints: Vec<ModelProviderEndpointView>,
    base_url: Option<String>,
    protocols: BTreeMap<ModelProtocol, ModelProviderProtocolConfig>,
    #[serde(skip_serializing_if = "Option::is_none")]
    default_auth_requirement: Option<AuthRequirement>,
    category: String,
    setup: Option<ModelProviderSetupView>,
    model_discovery_supported: bool,
    #[serde(skip_serializing)]
    discovery: DiscoveryMode,
}

#[derive(Debug, Clone, Copy, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub(super) enum DiscoveryMode {
    Live,
    Static,
    Manual,
}

#[derive(Deserialize)]
struct ProviderCatalog {
    providers: Vec<ProviderTemplate>,
}

static CATALOG: LazyLock<ProviderCatalog> = LazyLock::new(|| {
    serde_json::from_str(include_str!(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../data/provider-templates.json"
    )))
    .expect("the generated provider templates must be valid")
});

pub fn list_providers() -> &'static [ModelProviderView] {
    static PROVIDERS: LazyLock<Vec<ModelProviderView>> = LazyLock::new(|| {
        CATALOG.providers.iter().map(|template| ModelProviderView {
            id: &template.id,
            name: &template.name,
            default_base_url: template.default_base_url.as_deref(),
            default_protocol: template.default_protocol.clone(),
            category: &template.category,
            template,
        }).collect()
    });
    &PROVIDERS
}

fn provider_template(id: &str) -> Option<&'static ProviderTemplate> {
    static BY_ID: LazyLock<BTreeMap<&str, &ProviderTemplate>> = LazyLock::new(|| {
        let mut index: BTreeMap<_, _> = CATALOG.providers.iter()
            .map(|provider| (provider.id.as_str(), provider))
            .collect();
        for provider in &CATALOG.providers {
            index.entry(provider.catalog_id.as_str()).or_insert(provider);
        }
        index
    });
    BY_ID.get(id).copied()
}

pub(super) fn provider_kind(id: &str) -> &str {
    provider_template(id).map_or(id, |provider| provider.id.as_str())
}

pub fn provider_docs_url(id: &str) -> Option<&'static str> {
    provider_template(id)?.docs_url.as_deref()
}

pub fn provider_portal(id: &str) -> Option<&'static ModelProviderPortalView> {
    provider_template(id)?.portal.as_ref()
}

impl Serialize for ModelProviderView {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        self.template.serialize(serializer)
    }
}

pub fn provider_additional_endpoints(id: &str) -> &'static [ModelProviderEndpointView] {
    provider_template(id).map_or(&[], |provider| provider.additional_endpoints.as_slice())
}

pub(super) fn provider_display_name(provider: &str) -> String {
    provider_template(provider).map(|entry| entry.name.clone()).unwrap_or_else(|| {
        provider.split(['-', '_']).filter(|part| !part.is_empty()).map(|part| {
            let mut chars = part.chars();
            chars.next().map(|first| {
                first.to_uppercase().collect::<String>() + chars.as_str()
            }).unwrap_or_default()
        }).collect::<Vec<_>>().join(" ")
    })
}

pub(super) fn discovery_mode(provider: &str) -> DiscoveryMode {
    provider_template(provider).map_or(DiscoveryMode::Live, |template| template.discovery)
}

pub(super) fn model_discovery_supported(provider: &str) -> bool {
    discovery_mode(provider) != DiscoveryMode::Manual
}

pub(super) fn normalize_slug(value: &str) -> String {
    let mut slug = String::new();
    let mut pending_separator = false;
    for byte in value.bytes() {
        if byte.is_ascii_alphanumeric() {
            if pending_separator && !slug.is_empty() {
                slug.push('-');
            }
            slug.push((byte as char).to_ascii_lowercase());
            pending_separator = false;
        } else {
            pending_separator = true;
        }
    }
    slug.trim_matches('-').to_string()
}

pub fn infer_provider(base_url: &str) -> String {
    let normalized = base_url.trim().trim_end_matches('/');
    let matching = |provider: &&ModelProviderView| {
        let template = provider.template;
        if let Some(base) = &template.base_url {
            if template.protocols.values().any(|route| {
                format!("{base}{}", route.endpoint_path).trim_end_matches('/')
                    .eq_ignore_ascii_case(normalized)
            }) {
                return true;
            }
        }
        provider.default_base_url.is_some_and(|base| base.eq_ignore_ascii_case(normalized))
            || template.additional_endpoints.iter()
                .any(|endpoint| endpoint.base_url.eq_ignore_ascii_case(normalized))
    };
    if let Some(provider) = list_providers().iter().filter(matching).min_by_key(|provider| {
        // When a plan reuses the regular endpoint, prefer the regular template.
        (provider.id.contains("-plan"), provider.id)
    }) {
        return provider.id.into();
    }

    let parsed = url::Url::parse(normalized).ok();
    let host = parsed.as_ref()
        .and_then(|url| url.host_str().map(str::to_ascii_lowercase))
        .unwrap_or_default();
    let path = parsed.as_ref().map(|url| url.path()).unwrap_or("");
    let in_path = |prefix: &str| path == prefix || path.starts_with(&format!("{prefix}/"));
    if host == "blockrun.ai" && in_path("/api/v1") {
        return "blockrun".into();
    }
    // The marketing site and the Roleplay API share kyrune.com. Only /api is the API.
    if host == "kyrune.com" && in_path("/api") {
        return "kyrune".into();
    }
    if host == "maas.qianwenaiapi.com"
        && (in_path("/compatible-mode/v1") || in_path("/apps/anthropic"))
    {
        return "qianwen-ai".into();
    }
    if host == "aiplatform.googleapis.com" && in_path("/v1/publishers/google") {
        return "google-vertex-express".into();
    }
    if host == "eve-chat.chat" && in_path("/api/v1") {
        return "esa-eve".into();
    }
    if host == "api.infomaniak.com" {
        let parts: Vec<_> = path.trim_matches('/').split('/').collect();
        if matches!(parts.as_slice(), ["2", "ai", product, "openai", "v1", ..]
            if product.parse::<u64>().is_ok_and(|id| id > 0))
        {
            return "infomaniak-ai-services".into();
        }
    }
    if host.starts_with("bedrock-runtime.")
        && (host.ends_with(".amazonaws.com") || host.ends_with(".amazonaws.com.cn")) {
        return "amazon-bedrock".into();
    }
    if (host.ends_with(".openai.azure.com") || host.ends_with(".services.ai.azure.com"))
        && in_path("/openai/v1")
    {
        return "azure-openai".into();
    }
    if host.starts_with("bedrock-mantle.") && host.ends_with(".api.aws")
        && in_path("/v1")
    {
        return "amazon-bedrock-mantle".into();
    }
    if host == "api.cloudflare.com" {
        let parts: Vec<_> = path.trim_matches('/').split('/').collect();
        if parts.len() >= 6 && parts[..3] == ["client", "v4", "accounts"]
            && !parts[3].is_empty() && parts[4..6] == ["ai", "v1"]
        {
            return "cloudflare-workers-ai".into();
        }
    }
    // OpenCode Zen and Go share opencode.ai. Match the current inference paths
    // and the previous /zen aliases before any single-host fallback.
    if host == "opencode.ai" {
        if in_path("/inference/go") || in_path("/zen/go") {
            return "opencode-go".into();
        }
        if in_path("/inference") || in_path("/zen") {
            return "opencode-zen".into();
        }
    }
    // Token Plan moved to tokenhub.tencentmaas.com. The old lkeap host is shared
    // with Coding Plan, and the new host is shared with TokenHub pay-as-you-go,
    // so only the /plan prefix selects this template.
    if host == "api.lkeap.cloud.tencent.com" && in_path("/plan") {
        return "tencent-token-plan".into();
    }
    if host == "tokenhub.tencentmaas.com" && in_path("/plan") {
        return "tencent-token-plan".into();
    }
    // Chat inference is only under /inference. /v1 on this host is the GPU API.
    if host == "api.hyperbolic.ai" && in_path("/inference") {
        return "hyperbolic".into();
    }
    // The gateway is /api/v1. The same host is the marketing site, and bare /v1 is not the API.
    if host == "vectoree.ai" && in_path("/api") {
        return "vectoree".into();
    }
    // The gateway is /api/v1. The same host is the marketing site, and bare /v1 is not the API.
    if host == "coarena.ai" && in_path("/api") {
        return "coarena".into();
    }
    // Chat Completions are under /api with no /v1. Responses are under /api/v1.
    // The same host is the web chat, so the site root is not the API.
    if host == "chat.maritaca.ai" && in_path("/api") {
        return "maritaca".into();
    }
    // OpenAI-shaped calls are under /v1. The Anthropic base is the origin and is
    // matched as that exact endpoint. The same host is the marketing site.
    if host == "crowllm.com" && in_path("/v1") {
        return "crowllm".into();
    }
    // The AI gateway is /puterai/openai and /puterai/anthropic. The same host
    // serves the rest of the Puter API, so other paths stay custom.
    if host == "api.puter.com" && (in_path("/puterai/openai") || in_path("/puterai/anthropic")) {
        return "puter".into();
    }
    // OpenAI-compatible inference is under /v2/ai. The same host serves the
    // rest of the Telnyx API, so voice, messaging, and other paths stay custom.
    if host == "api.telnyx.com" && in_path("/v2/ai") {
        return "telnyx".into();
    }
    match host.as_str() {
        "openrouter.ai" | "api.openrouter.ai" => "openrouter",
        "api.anthropic.com" => "anthropic",
        "api.openai.com" => "openai",
        "generativelanguage.googleapis.com" => "google",
        "api.x.ai" => "xai",
        "api.mistral.ai" => "mistral",
        "api.sarashina.ai" => "sarashina",
        "inference.liquid.ai" | "api.liquid.ai" => "liquid-ai",
        "api.atria-asi.ai" => "atria",
        "api.cohere.ai" => "cohere",
        "api.deepseek.com" => "deepseek",
        "api.groq.com" => "groq",
        "api.poe.com" => "poe",
        "api.novita.ai" => "novita-ai",
        "api.qnaigc.com" => "qiniu-ai",
        "integrate.api.nvidia.com" => "nvidia",
        "inference.do-ai.run" => "digitalocean",
        "models.github.ai" => "github-models",
        "router.huggingface.co" => "huggingface",
        "api.moonshot.ai" => "moonshotai",
        "api.moonshot.cn" => "moonshotai-cn",
        "api.minimax.io" => "minimax",
        "api.minimax.cn" => "minimax-cn",
        "api.stepfun.com" => "stepfun",
        "api.stepfun.ai" => "stepfun-global",
        "open.bigmodel.cn" => "zhipuai",
        "api.deepinfra.com" => "deepinfra",
        "ai-gateway.vercel.sh" => "vercel-ai-gateway",
        "api.kilo.ai" | "ai-gateway.kilo.ai" => "kilo-gateway",
        "api.routeway.ai" => "routeway",
        "llm.onerouter.pro" => "infron",
        "api.apinex.bond" => "apinex",
        "tokenharbor.ai" => "tokenharbor",
        "api.flock.io" => "flock",
        "codecraftapi.com" => "codecraft",
        "api.beatapi.io" => "beatapi",
        "api.experientiallabs.ai" => "experiential-labs",
        "inference.runanywhere.ai" => "runanywhere",
        "inference.coralbricks.ai" => "coralbricks",
        "apihub.agnes-ai.com" => "agnes-ai",
        "api.agnes-ai.cn" => "agnes-ai-cn",
        "api.meta.ai" => "meta",
        "api.maximoai.co" => "maximo-ai",
        "raon-api.krafton.ai" => "krafton-raon",
        "cleanapis.com" => "clean-apis",
        "lighthouse.dphn.ai" => "dolphin",
        "api.iteracompute.com" => "iteracompute",
        "llmtr.com" => "llmtr",
        "api.munito.ai" | "api.eu.munito.ai" | "api.us.munito.ai" => "munito",
        "inference-api.nousresearch.com" => "nous-portal",
        "api.ppq.ai" => "ppq",
        "api.river.ai" => "river",
        "api.trustedrouter.com" => "trustedrouter",
        "api.unorouter.com" => "unorouter",
        "api.orcarouter.ai" => "orcarouter",
        "api.fikraapi.co.ke" => "fikra",
        "gateway.constellationgate.ai" => "constellation-gate",
        "api.ant-ling.com" => "ant-ling",
        "maas-api.antdigital.com" => "antdigital-dtmaas",
        "maas-api.unisound.com" => "unisound",
        "index-translate.bilibili.com" => "bilibili-index-translate",
        "token.sensenova.cn" => "sensenova",
        "api.akashml.com" => "akashml",
        "api.indicstack.ai" => "indicstack",
        "router-api.0g.ai" => "0g-private-computer",
        "api.gonkarouter.io" => "gonkarouter",
        "api.runinfra.ai" => "runinfra",
        "nomask.ai" => "nomask",
        "anyrouter.dev" => "anyrouter",
        "platform.yeta.ai" => "yeta",
        "api.scnet.cn" => "scnet",
        "oxionai.com" => "oxion-ai",
        "model.inferx.net" => "inferx",
        "api.blazerail.com" => "blazerail",
        "larprouter.com" | "lutheos.com" => "larprouter",
        "starkrelay.bond" => "stark-relay",
        "cloud.infini-ai.com" => "infini-ai",
        "api.pojia.ai" => "pojiaai",
        "api.mangoboost.io" => "mango-inference",
        "api.darkbloom.dev" => "darkbloom",
        "api.scaledown.xyz" => "scaledown",
        "free.empero.org" => "empero",
        "api.inworld.ai" => "inworld",
        "api.subq.ai" => "subq",
        "www.whatstoken.ai" => "whatstoken",
        "discovery-api.intern-ai.org.cn" => "intern-inkstone",
        "api.swarms.world" => "swarms",
        "api.decuff.ai" => "decuff",
        "api.blablador.fz-juelich.de" => "helmholtz-blablador",
        "api.token360.ai" => "token360",
        "zro.moonmath.ai" => "zro",
        "inference.asicloud.cudos.org" => "asi-cloud",
        "api.xkiro.com" => "xkiro",
        "api.optracloud.com" => "optracloud",
        "api.edenai.run" => "edenai",
        "router.bynara.id" => "nararouter",
        "api.llm7.io" => "llm7",
        "api.nodecode.ai" => "nodecode",
        "freeinference.org" => "freeinference",
        "api.ifm.ai" => "ifm",
        "api.exaone.ai" => "exaone",
        "ai-gateway.edgeone.link" => "edgeone-makers",
        "api.sailresearch.com" => "sailresearch",
        "app.vllm-sr.ai" => "vllm-semantic-router",
        "api.fortytwo.network" => "fortytwo-engine",
        "api.anyapi.ai" => "anyapi",
        "api.inferbase.ai" => "inferbase",
        "api.opentyphoon.ai" => "opentyphoon",
        "api.regolo.ai" => "regolo",
        "itzi.app" => "itzi",
        "proxy.gonkabroker.com" => "gonka-broker",
        "api.bazaarlink.ai" => "bazaarlink",
        "aiapi-pro.com" => "novai",
        "inference.dahl.global" => "dahl-inference",
        "api.meganova.ai" => "meganova",
        "api.runcrate.ai" => "runcrate",
        "api.moark.com" => "moark",
        "api.bytez.com" => "bytez",
        "api.llm.kiwi" => "llmkiwi",
        "api.sea-lion.ai" => "sea-lion",
        "api.aionlabs.ai" => "aion-labs",
        "api.publicai.co" => "publicai",
        "api.kiosapi.id" => "kiosapi",
        "api.simplellm.eu" => "simplellm",
        "helyxai.space" => "helyx-ai",
        "api.onysoft.com" => "onysoft",
        "api.twigpine.com" => "twigpine-opengateway",
        "api.hiapi.ai" => "hiapi",
        "gateway.respan.ai" | "api.respan.ai" => "respan",
        "inference.hetzner.com" => "hetzner-experiments",
        "cheapllm.shop" => "cheapllm-shop",
        "api.powertokens.ai" => "powertokens",
        "api.free.ai" => "free-ai",
        "api.suanli.cn" => "suanli-maas",
        "api.autobench.org" => "botscanner",
        // Quick-start API hosts for UCloud ModelVerse. deepseek.modelverse.cn
        // answers the same catalog and is not in that table, so it stays custom.
        "api.modelverse.cn"
        | "api.umodelverse.ai"
        | "api-cn-wlcb.modelverse.cn"
        | "api-cn-sh2.modelverse.cn"
        | "api-us-ca.umodelverse.ai"
        | "api-sg.umodelverse.ai"
        | "api-ge-fra.umodelverse.ai" => "ucloud-modelverse",
        "api.mosi.cn" => "moss",
        // Docs, keys, and the product page share this host with the API.
        "minekuai.cn" => "minekuai",
        "api.radium.cloud" => "radium",
        // Docs, registration, and the product page share this host with the API.
        // api.logfare.ai is not an official API host.
        "logfare.ai" => "logfare",
        // Docs, keys, and the product page share these hosts with the API.
        // www.synap402.com and linkrra.com answered GET /v1/models and are not reviewed hosts.
        "synap402.com" | "synap.linkrra.com" => "synap",
        // Docs, keys, signup, and the product page share www.flonno.com with the API.
        // flonno.com redirects to www.flonno.com.
        "www.flonno.com" | "flonno.com" => "flonno",
        // The documented API host is capi.fumolab.ai. fumolab.ai and www.fumolab.ai
        // are the website. api.fumolab.ai is not a documented API host.
        "capi.fumolab.ai" => "fumolab",
        // Chat Completions live on this host. docs.plamo.preferredai.jp,
        // plamo.preferredai.jp, and console.platform.preferredai.jp do not.
        "api.platform.preferredai.jp" => "plamo",
        // Distinct from developer.amd.com.cn, which is AMD Token Factory and is
        // matched by its /radeon/api path. notebooks.amd.com is the sign-in portal.
        "api.tokenlab.amd.com" => "amd-token-lab",
        // The inference host. ecloud.10086.cn is the portal and stays custom.
        "moma.cmecloud.cn" => "ecloud-moma",
        "api.sarvam.ai" => "sarvam",
        "api.sakana.ai" => "sakana-ai",
        // The API host and the plans/keys host. api.sambanova.ai stays sambanova.
        "api.cloud.mara.com" | "cloud.mara.com" => "mara",
        // Chat and the console share this host. www.merkium.nl is the docs site.
        "chat.merkium.nl" => "merkium",
        // Token Factory only. dash.packet.ai is the console. packet.ai is the product site.
        // developer.amd.com.cn stays amd-token-factory through its /radeon/api path.
        "api.packet.ai" => "packetai",
        // Dialogue API only. platform.baichuan-ai.com is the console and stays custom.
        "api.baichuan-ai.com" => "baichuan",
        // Serverless inference only. axforge.ai, dev.axforge.ai, and console.axforge.ai stay custom.
        "api.axforge.ai" => "axforge",
        // Chat and Responses live here. openference.com is the site and stays custom.
        "api.openference.com" => "openference",
        // OpenAI-compatible chat only. aihorde.net is the native async API and the site.
        "oai.aihorde.net" => "ai-horde",
        // Sakura AI Engine inference. The manual and product hosts stay custom.
        "api.ai.sakura.ad.jp" => "sakura-ai-engine",
        // Arena API. platform.arena.ai and arena.ai are the console and chat site.
        "api.arena.ai" => "arena-api",
        "api.sambanova.ai" => "sambanova",
        "api.gmi-serving.com" => "gmi-cloud",
        "api.perplexity.ai" => "perplexity",
        "ark.cn-beijing.volces.com" => "volcengine",
        "qianfan.baidubce.com" => "baidu-qianfan",
        "api.z.ai" => "zai",
        "api-inference.modelscope.cn" => "modelscope",
        "api.scaleway.ai" => "scaleway",
        "api.tokenfactory.nebius.com" => "nebius",
        "router.requesty.ai" => "requesty",
        "inference.baseten.co" => "baseten",
        "api.inference.wandb.ai" => "wandb",
        "api.siliconflow.cn" => "siliconflow-cn",
        "api.siliconflow.com" => "siliconflow",
        "api.together.xyz" | "api.together.ai" => "together",
        "api.fireworks.ai" => "fireworks",
        "api.cerebras.ai" => "cerebras",
        "dashscope.aliyuncs.com" => "alibaba",
        "dashscope-intl.aliyuncs.com" => "alibaba-international",
        "api.xiaomimimo.com" => "xiaomi",
        "token-plan-cn.xiaomimimo.com" => "xiaomi-token-plan-cn",
        "token-plan-sgp.xiaomimimo.com" => "xiaomi-token-plan-sgp",
        "token-plan-ams.xiaomimimo.com" => "xiaomi-token-plan-ams",
        "api.kimi.ai" if in_path("/coding") => "kimi-for-coding-global",
        "localhost" | "127.0.0.1" | "::1" => match url::Url::parse(base_url)
            .ok()
            .and_then(|url| url.port_or_known_default())
        {
            Some(11434) => "ollama",
            Some(1234) => "lm-studio",
            Some(8000) => "vllm",
            _ => "local",
        },
        _ => "custom",
    }
    .to_string()
}

pub fn infer_model_vendor(provider: &str, model: &str) -> Option<String> {
    let candidate = model
        .split_once('/')
        .map(|(vendor, _)| vendor)
        .unwrap_or(provider);
    let candidate = normalize_slug(candidate);
    (!candidate.is_empty() && candidate != "custom" && candidate != "local").then_some(candidate)
}
