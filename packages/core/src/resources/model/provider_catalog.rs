//! Built-in Provider templates and their public connection metadata.

pub(super) mod audited;
mod builtin;

use self::builtin::{builtin_provider_additional_endpoints, MODEL_PROVIDERS};
use crate::domain::types::{
    migrate_legacy_provider_endpoints, AuthRequirement, ModelProtocol, ModelProviderProtocolConfig,
};
use serde::ser::SerializeStruct;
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
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ModelProviderEndpointView {
    pub protocol: ModelProtocol,
    pub base_url: &'static str,
}

/// Display-only setup metadata. Account/region placeholders never become a
/// connection default or get persisted in a Provider instance.
#[derive(Debug, Clone, Serialize)]
pub struct ModelProviderSetupView {
    pub base_url_placeholder: &'static str,
    pub hint: &'static str,
}

fn provider_setup(id: &str) -> Option<ModelProviderSetupView> {
    let (base_url_placeholder, hint) = match id {
        "azure-openai" => ("https://<resource>.openai.azure.com/openai/v1", "azure"),
        "amazon-bedrock-mantle" => ("https://bedrock-mantle.<region>.api.aws/v1", "bedrock"),
        "amazon-bedrock" => ("https://bedrock-runtime.<region>.amazonaws.com", "bedrock-converse"),
        "cloudflare-workers-ai" => ("https://api.cloudflare.com/client/v4/accounts/<account-id>/ai/v1", "cloudflare"),
        "infomaniak-ai-services" => ("https://api.infomaniak.com/2/ai/<product_id>/openai/v1", "infomaniak"),
        "tinfoil-proxy" => ("http://127.0.0.1:3301/v1", "tinfoil"),
        "sakana-fugu" => ("https://<your-fugu-endpoint>", "sakana-fugu"),
        "iflytek-spark-classic" => ("https://spark-api-open.xf-yun.com/v1", "spark-classic"),
        "qiniu-ai" => ("https://api.qnaigc.com/v1", "qiniu-batch"),
        _ => return None,
    };
    Some(ModelProviderSetupView { base_url_placeholder, hint })
}

/// Official account access metadata, separate from inference endpoints and
/// stored credentials. A console is not advertised as a direct key page.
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

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelProviderLinks {
    docs_url: String,
    portal: ModelProviderPortalView,
}

static PROVIDER_LINKS: LazyLock<BTreeMap<String, ModelProviderLinks>> = LazyLock::new(|| {
    let mut links: BTreeMap<String, ModelProviderLinks> =
        serde_json::from_str(include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../data/provider-links.json"
        )))
        .expect("provider link catalog must be valid");
    for (id, entry) in audited::providers() {
        let previous = links.insert(
            id.to_string(),
            ModelProviderLinks {
                docs_url: entry.docs_url.to_string(),
                portal: ModelProviderPortalView {
                    url: entry.portal_url.unwrap_or(entry.docs_url).to_string(),
                    kind: if entry.portal_url.is_some() {
                        ModelProviderPortalKind::Console
                    } else {
                        ModelProviderPortalKind::Setup
                    },
                },
            },
        );
        assert!(previous.is_none(), "duplicate provider link: {id}");
    }
    for (id, entry) in &links {
        assert!(list_providers().iter().any(|provider| provider.id == id.as_str() && provider.category != "custom"),
            "unknown provider link: {id}");
        for value in [&entry.docs_url, &entry.portal.url] {
            let url = url::Url::parse(value).expect("provider links must be valid URLs");
            assert!(url.scheme() == "https" && url.host_str().is_some()
                && url.username().is_empty() && url.password().is_none(),
                "provider links must be credential-free HTTPS URLs: {id}");
        }
    }
    assert!(list_providers().iter().filter(|provider| provider.category != "custom")
        .all(|provider| links.contains_key(provider.id)), "provider link catalog must cover every built-in template");
    links
});

pub fn provider_docs_url(id: &str) -> Option<&'static str> {
    PROVIDER_LINKS.get(id).map(|links| links.docs_url.as_str())
}

pub fn provider_portal(id: &str) -> Option<&'static ModelProviderPortalView> {
    PROVIDER_LINKS.get(id).map(|links| &links.portal)
}

impl Serialize for ModelProviderView {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        let (base_url, protocols) =
            provider_template_connection(self).map_err(serde::ser::Error::custom)?;
        let auth = provider_template_auth_override(self.id);
        let mut view = serializer.serialize_struct("ModelProviderView", 12 + usize::from(auth.is_some()))?;
        view.serialize_field("id", self.id)?;
        view.serialize_field("name", self.name)?;
        view.serialize_field("docs_url", &provider_docs_url(self.id))?;
        view.serialize_field("portal", &provider_portal(self.id))?;
        view.serialize_field("default_base_url", &self.default_base_url)?;
        view.serialize_field("default_protocol", &self.default_protocol)?;
        view.serialize_field(
            "additional_endpoints",
            provider_additional_endpoints(self.id),
        )?;
        view.serialize_field("base_url", &base_url)?;
        view.serialize_field("protocols", &protocols)?;
        if let Some(auth) = auth {
            view.serialize_field("default_auth_requirement", &auth)?;
        }
        view.serialize_field("category", self.category)?;
        view.serialize_field("setup", &provider_setup(self.id))?;
        view.serialize_field(
            "model_discovery_supported",
            &model_discovery_supported(self.id),
        )?;
        view.end()
    }
}

fn provider_template_auth_override(id: &str) -> Option<AuthRequirement> {
    match id {
        "ollama" | "lm-studio" | "vllm" | "bilibili-index-translate" | "blockrun" => Some(AuthRequirement::None),
        "custom" | "ovhcloud" => Some(AuthRequirement::Optional),
        _ => None,
    }
}

fn provider_template_path_override(id: &str) -> Option<&'static str> {
    match id {
        "free-ai-full" => Some("/chat/"),
        _ => audited::get(id).and_then(|entry| entry.endpoint_path),
    }
}

fn provider_template_connection(
    provider: &ModelProviderView,
) -> Result<
    (
        Option<String>,
        BTreeMap<ModelProtocol, ModelProviderProtocolConfig>,
    ),
    String,
> {
    let Some(default_base_url) = provider.default_base_url else {
        return Ok((
            None,
            if provider.id == "sakana-fugu" {
                [
                    (ModelProtocol::OpenaiResponses, "/v1/responses"),
                    (ModelProtocol::OpenaiCompletions, "/v1/chat/completions"),
                    (ModelProtocol::AnthropicMessages, "/v1/messages"),
                ]
                .into_iter()
                .map(|(protocol, path)| (protocol, ModelProviderProtocolConfig { endpoint_path: path.into() }))
                .collect()
            } else if matches!(provider.id, "azure-openai" | "cloudflare-workers-ai") {
                [ModelProtocol::OpenaiResponses, ModelProtocol::OpenaiCompletions]
                    .into_iter()
                    .map(|protocol| {
                        let endpoint_path = protocol.default_endpoint_path().into();
                        (protocol, ModelProviderProtocolConfig { endpoint_path })
                    })
                    .collect()
            } else {
                BTreeMap::from([(
                    provider.default_protocol.clone(),
                    ModelProviderProtocolConfig {
                        endpoint_path: provider.default_protocol.default_endpoint_path().into(),
                    },
                )])
            },
        ));
    };
    let mut legacy = BTreeMap::from([(
        provider.default_protocol.clone(),
        default_base_url.to_string(),
    )]);
    legacy.extend(
        provider_additional_endpoints(provider.id)
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url.to_string())),
    );
    let (base_url, mut protocols) = migrate_legacy_provider_endpoints(provider.name, &legacy)?;
    if let Some(path) = provider_template_path_override(provider.id) {
        let route = protocols.get_mut(&provider.default_protocol).expect("registered default protocol");
        let prefix = route.endpoint_path.strip_suffix(provider.default_protocol.default_endpoint_path())
            .expect("template route ends in its protocol's default suffix");
        route.endpoint_path = format!("{prefix}{path}");
    }
    Ok((Some(base_url), protocols))
}

pub fn provider_additional_endpoints(id: &str) -> &'static [ModelProviderEndpointView] {
    audited::get(id)
        .map(|entry| entry.additional_endpoints.as_slice())
        .unwrap_or_else(|| builtin_provider_additional_endpoints(id))
}

pub fn list_providers() -> &'static [ModelProviderView] {
    static PROVIDERS: LazyLock<Vec<ModelProviderView>> = LazyLock::new(|| {
        let mut providers = MODEL_PROVIDERS.to_vec();
        providers.extend(audited::providers().values().map(|entry| entry.template()));
        providers
    });
    &PROVIDERS
}

pub(super) fn provider_display_name(provider: &str) -> String {
    list_providers()
        .iter()
        .find(|candidate| candidate.id == provider)
        .map(|candidate| candidate.name.to_string())
        .unwrap_or_else(|| {
            provider
                .split(['-', '_'])
                .filter(|part| !part.is_empty())
                .map(|part| {
                    let mut chars = part.chars();
                    chars
                        .next()
                        .map(|first| first.to_uppercase().collect::<String>() + chars.as_str())
                        .unwrap_or_default()
                })
                .collect::<Vec<_>>()
                .join(" ")
        })
}

pub(super) fn model_discovery_supported(provider_type: &str) -> bool {
    if let Some(entry) = audited::get(provider_type) {
        return entry.live_models || !entry.models.is_empty();
    }
    // Chat API compatibility does not imply a Models API. Azure model names
    // are deployment aliases, not entries in the public model catalog.
    !matches!(provider_type,
        "amazon-bedrock" | "github-models" | "azure-openai" | "perplexity" | "volcengine" | "volcengine-coding-plan"
        | "baidu-qianfan" | "baidu-qianfan-coding-plan" | "zhipuai"
        | "stepfun" | "stepfun-global"
        | "featherless-ai" | "upstage" | "ai21" | "byteplus"
        | "tencent-tokenhub-cn" | "tencent-tokenhub-global" | "iflytek-spark-x2" | "nscale" | "tinfoil-proxy"
        | "infini-ai" | "302-ai" | "portkey" | "helicone" | "ant-ling" | "antdigital-dtmaas"
        | "inworld")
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
    if let Some(provider) = list_providers().iter().find(|provider| {
        let Some((base, path)) = provider.default_base_url.zip(provider_template_path_override(provider.id))
            else { return false; };
        format!("{base}{path}").trim_end_matches('/').eq_ignore_ascii_case(normalized)
    }) {
        return provider.id.into();
    }
    // Match the complete reviewed endpoint or request URL, not an arbitrary
    // host/path prefix. Shared PAYG/plan URLs deliberately prefer the neutral
    // PAYG template. Dedicated plan hosts map to that plan.
    let matches_endpoint = |endpoint: &str, protocol: &ModelProtocol| {
        endpoint.eq_ignore_ascii_case(normalized)
            || format!("{endpoint}{}", protocol.default_endpoint_path())
                .eq_ignore_ascii_case(normalized)
    };
    if let Some(provider) = list_providers().iter().find(|provider| {
        provider
            .default_base_url
            .is_some_and(|endpoint| matches_endpoint(endpoint, &provider.default_protocol))
            || provider_additional_endpoints(provider.id)
                .iter()
                .any(|endpoint| matches_endpoint(endpoint.base_url, &endpoint.protocol))
    }) {
        return provider.id.to_string();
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
    // API, docs, and the portal share inference.debian.net. Only /v1 is the
    // OpenAI-compatible proxy. The site, /doc, and /auth/login stay custom.
    // api.scaleway.ai stays scaleway.
    if host == "inference.debian.net" && in_path("/v1") {
        return "debian-inference-portal".into();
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
