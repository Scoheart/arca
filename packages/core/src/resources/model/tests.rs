use super::*;

#[test]
fn new_protocols_do_not_bypass_native_agent_boundaries() {
    for agent in ["claude-code", "codex", "pi", "grok-build", "factory-droid",
        "qoder-desktop", "qoder-cli", "qwen-code", "crush", "hermes", "goose", "zcode"] {
        assert!(ensure_supported(agent, &ModelProtocol::GeminiInteractions).is_err(), "{agent}");
        assert!(ensure_supported(agent, &ModelProtocol::AwsBedrockConverse).is_err(), "{agent}");
    }
    for agent in ["opencode", "opencode-desktop", "kilo-code", "kilo-desktop"] {
        assert!(ensure_supported(agent, &ModelProtocol::AwsBedrockConverse).is_ok());
        assert!(ensure_supported(agent, &ModelProtocol::GeminiInteractions).is_err());
    }
}

#[test]
fn new_native_templates_preserve_distinct_routes_and_regional_setup() {
    let google = list_providers().iter().find(|provider| provider.id == "google").unwrap();
    let value = serde_json::to_value(google).unwrap();
    assert_eq!(value["protocols"]["gemini-interactions"]["endpoint_path"], "/v1beta/interactions");
    assert_eq!(value["protocols"]["gemini-generate-content"]["endpoint_path"], "/v1beta/models/{model}:generateContent");
    assert_eq!(value["protocols"]["openai-completions"]["endpoint_path"], "/v1beta/openai/chat/completions");
    let bedrock = list_providers().iter().find(|provider| provider.id == "amazon-bedrock").unwrap();
    let value = serde_json::to_value(bedrock).unwrap();
    assert!(value["base_url"].is_null());
    assert_eq!(value["protocols"]["aws-bedrock-converse"]["endpoint_path"], "/model/{model}/converse");
    assert_eq!(value["model_discovery_supported"], false);
    assert_eq!(infer_provider("https://bedrock-runtime.eu-west-1.amazonaws.com"), "amazon-bedrock");
    assert_eq!(infer_provider("https://bedrock-runtime.eu-west-1.amazonaws.com.evil.test"), "custom");
}
use crate::domain::assets::ApiKeyDelivery;
use crate::testenv::TestHome;
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

fn protocol(endpoint_path: &str) -> ModelProviderProtocolConfig {
    ModelProviderProtocolConfig {
        endpoint_path: endpoint_path.into(),
    }
}

#[test]
fn provider_base_url_and_endpoint_path_join_without_double_slashes() {
    assert_eq!(
        full_request_url(" https://gateway.example.com/api/v2/ ", "responses").unwrap(),
        "https://gateway.example.com/api/v2/responses"
    );
    assert_eq!(
        full_request_url("https://gateway.example.com/api/v2", "/tenant/v1/messages").unwrap(),
        "https://gateway.example.com/api/v2/tenant/v1/messages"
    );
    assert_eq!(
        full_request_url(
            "http://127.0.0.1:18080/v1beta",
            "/models/{model}:generateContent"
        )
        .unwrap(),
        "http://127.0.0.1:18080/v1beta/models/{model}:generateContent"
    );
}

#[test]
fn endpoint_path_validation_rejects_absolute_and_traversal_inputs() {
    for invalid in [
        "",
        "https://other.example/v1/messages",
        "//other.example/v1/messages",
        "/v1/with space/messages",
        "/v1/messages#fragment",
        "/v1/messages?mode=fast",
        "/v1/../messages",
        "/v1/%2e%2e/messages",
        "/v1/%2e%2e%2fmessages",
        r"\v1\messages",
    ] {
        assert!(
            normalize_endpoint_path(invalid).is_err(),
            "accepted invalid Endpoint Path: {invalid}"
        );
    }
    assert_eq!(
        normalize_endpoint_path("tenant/v1/responses").unwrap(),
        "/tenant/v1/responses"
    );
}

#[test]
fn agent_materialization_preserves_compatible_request_targets_and_blocks_others() {
    let mut profile = responses_profile();
    profile.base_url = "https://gateway.example.test".into();
    profile.endpoint_path = "/tenant/v1/responses".into();

    let materialized = materialize_profile_for_agent("codex", &profile).unwrap();
    assert_eq!(
        materialized.base_url,
        "https://gateway.example.test/tenant/v1"
    );
    assert!(materialized.endpoint_path.is_empty());
    assert_eq!(
        format!(
            "{}{}",
            materialized.base_url,
            profile.protocol.default_endpoint_path()
        ),
        full_request_url(&profile.base_url, &profile.endpoint_path).unwrap()
    );

    profile.endpoint_path = "/tenant/invoke".into();
    let error = materialize_profile_for_agent("codex", &profile).unwrap_err();
    assert!(
        error.starts_with("model_endpoint_path_unsupported:"),
        "{error}"
    );
}

#[test]
fn gemini_native_profile_materializes_for_open_code_without_changing_its_target() {
    let _home = TestHome::new("model-gemini-opencode");
    let profile = ModelProfile {
        id: "local-gemini".into(),
        provider_id: Some("local-gemini-provider".into()),
        name: "Local Gemini".into(),
        provider: "custom".into(),
        model_vendor: Some("google".into()),
        native_ids: Default::default(),
        protocol: ModelProtocol::GeminiGenerateContent,
        base_url: "http://127.0.0.1:18080/v1beta".into(),
        endpoint_path: "/models/{model}:generateContent".into(),
        model: "gemini-2.5-pro".into(),
        env_key: Some("GEMINI_API_KEY".into()),
        context_window: None,
        max_output_tokens: None,
        reasoning: Some(true),
    };
    save_profile(profile.clone(), None).unwrap();
    mutate_settings(|settings| {
        let mut selection = settings.model_selection("opencode");
        selection.default_delivery = ApiKeyDelivery::Auto;
        settings.set_model_selection("opencode", selection);
    })
    .unwrap();

    apply_profile("opencode", &profile.id).unwrap();

    let stored = profile_for_apply(&profile.id).unwrap();
    let materialized = materialize_profile_for_agent("opencode", &stored).unwrap();
    assert_eq!(materialized.base_url, profile.base_url);
    assert!(materialized.endpoint_path.is_empty());
    assert_eq!(
        observe_profile("opencode", &stored).unwrap(),
        ModelObservedState::Synced
    );
    assert!(ensure_supported("opencode", &profile.protocol).is_ok());
    assert!(ensure_supported("kilo-code", &profile.protocol).is_ok());
    assert!(ensure_supported("pi", &profile.protocol).is_err());
}

#[test]
fn provider_cannot_disable_a_protocol_used_by_a_named_model() {
    let provider = ModelProviderConfig {
        id: "team-provider".into(),
        name: "Team Provider".into(),
        provider: "custom".into(),
        base_url: "https://gateway.example.test".into(),
        model_catalog_url: None,
        portal_url: None,
        protocols: BTreeMap::from([(
            ModelProtocol::OpenaiResponses,
            protocol("/v1/responses"),
        )]),
        auth_requirement: crate::domain::types::AuthRequirement::Optional,
        credential: None,
    };
    let mut profile = anthropic_profile();
    profile.provider_id = Some(provider.id.clone());
    let settings = crate::settings::Settings {
        model_profiles: Some(BTreeMap::from([(profile.id.clone(), profile)])),
        ..Default::default()
    };

    let error = provider_profiles(&settings, &provider).unwrap_err();
    assert_eq!(
        error,
        "model_provider_protocol_in_use: cannot disable protocols used by Models: Team Anthropic"
    );
}

#[test]
fn provider_allows_multiple_protocols_to_share_one_endpoint_path() {
    let provider = ModelProviderConfig {
        id: "shared-path-provider".into(),
        name: "Shared Path Provider".into(),
        provider: "custom".into(),
        base_url: "https://gateway.example.test/api/v2/".into(),
        model_catalog_url: None,
        portal_url: None,
        protocols: BTreeMap::from([
            (
                ModelProtocol::AnthropicMessages,
                protocol("/unified/invoke"),
            ),
            (ModelProtocol::OpenaiResponses, protocol("/unified/invoke")),
        ]),
        auth_requirement: crate::domain::types::AuthRequirement::Optional,
        credential: None,
    };

    validate_provider_config(&provider).unwrap();
    for protocol in provider.protocols.values() {
        assert_eq!(
            full_request_url(&provider.base_url, &protocol.endpoint_path).unwrap(),
            "https://gateway.example.test/api/v2/unified/invoke"
        );
    }
}

#[test]
fn account_templates_never_persist_display_placeholders() {
    for id in ["azure-openai", "amazon-bedrock-mantle", "cloudflare-workers-ai"] {
        let template = list_providers().iter().find(|p| p.id == id).unwrap();
        let value = serde_json::to_value(template).unwrap();
        assert!(value["base_url"].is_null());
        assert!(value["default_base_url"].is_null());
        let placeholder = value["setup"]["base_url_placeholder"].as_str().unwrap();
        assert!(normalize_provider_base_url(placeholder).is_err());
    }
    assert!(normalize_provider_base_url("https://api.cloudflare.com/accounts/%3Caccount%3E/ai/v1").is_err());
    let azure = list_providers().iter().find(|p| p.id == "azure-openai").unwrap();
    let value = serde_json::to_value(azure).unwrap();
    assert_eq!(value["protocols"]["openai-responses"]["endpoint_path"], "/responses");
    assert_eq!(value["protocols"]["openai-completions"]["endpoint_path"], "/chat/completions");
    let cloudflare = list_providers().iter().find(|p| p.id == "cloudflare-workers-ai").unwrap();
    let value = serde_json::to_value(cloudflare).unwrap();
    assert_eq!(value["protocols"]["openai-completions"]["endpoint_path"], "/chat/completions");
    assert_eq!(value["protocols"]["openai-responses"]["endpoint_path"], "/responses");
}

#[test]
fn infers_regions_full_requests_and_distinct_coding_plans_without_guessing_auth() {
    for (url, expected) in [
        ("https://resource.openai.azure.com/openai/v1", "azure-openai"),
        ("https://resource.services.ai.azure.com/openai/v1/responses", "azure-openai"),
        ("https://bedrock-mantle.us-east-1.api.aws/v1/responses", "amazon-bedrock-mantle"),
        ("https://api.cloudflare.com/client/v4/accounts/tenant/ai/v1", "cloudflare-workers-ai"),
        ("https://api.cloudflare.com/client/v4/accounts/tenant/ai/v1/chat/completions", "cloudflare-workers-ai"),
        ("https://api.siliconflow.cn/v1/chat/completions", "siliconflow-cn"),
        ("https://api.minimax.io/v1", "minimax"),
        ("https://api.minimax.cn/anthropic/v1/messages", "minimax-cn"),
        ("https://api.routeway.ai/v1/responses", "routeway"),
        ("https://api.routeway.ai/v1/chat/completions", "routeway"),
        ("https://api.routeway.ai/v1/messages", "routeway"),
        ("https://api.gmi-serving.com/v1", "gmi-cloud"),
        ("https://api.gmi-serving.com/v1/chat/completions", "gmi-cloud"),
        ("https://api.gmi-serving.com/v1/responses", "gmi-cloud"),
        ("https://api.gmi-serving.com/v1/messages", "gmi-cloud"),
        ("https://api.gmi-serving.com.evil.test/v1", "custom"),
        ("https://llm.onerouter.pro/v1/responses", "infron"),
        ("https://llm.onerouter.pro/v1/chat/completions", "infron"),
        ("https://llm.onerouter.pro/v1/messages", "infron"),
        ("https://api.apinex.bond/v1/chat/completions", "apinex"),
        ("https://api.apinex.bond/v1/messages", "apinex"),
        ("https://tokenharbor.ai/v1/responses", "tokenharbor"),
        ("https://tokenharbor.ai/v1/chat/completions", "tokenharbor"),
        ("https://tokenharbor.ai/v1/messages", "tokenharbor"),
        ("https://api.flock.io/v1", "flock"),
        ("https://api.flock.io/v1/chat/completions", "flock"),
        ("https://api.flock.io.evil.test/v1", "custom"),
        ("https://codecraftapi.com/v1", "codecraft"),
        ("https://codecraftapi.com/v1/chat/completions", "codecraft"),
        ("https://codecraftapi.com.evil.test/v1", "custom"),
        ("https://api.beatapi.io/v1", "beatapi"),
        ("https://api.beatapi.io/v1/chat/completions", "beatapi"),
        ("https://api.beatapi.io.evil.test/v1", "custom"),
        ("https://api.experientiallabs.ai/v1", "experiential-labs"),
        ("https://api.experientiallabs.ai/v1/chat/completions", "experiential-labs"),
        ("https://api.experientiallabs.ai.evil.test/v1", "custom"),
        ("https://inference.runanywhere.ai/v1", "runanywhere"),
        ("https://inference.runanywhere.ai/v1/chat/completions", "runanywhere"),
        ("https://runanywhere.ai/v1", "custom"),
        ("https://console.runanywhere.ai/v1", "custom"),
        ("https://inference.runanywhere.ai.evil.test/v1", "custom"),
        ("https://inference.coralbricks.ai/v1", "coralbricks"),
        ("https://inference.coralbricks.ai/v1/chat/completions", "coralbricks"),
        ("https://inference.coralbricks.ai/v1/responses", "coralbricks"),
        ("https://inference.coralbricks.ai/v1/messages", "coralbricks"),
        ("https://www.coralbricks.ai/v1", "custom"),
        ("https://coralbricks.ai/v1", "custom"),
        ("https://inference.coralbricks.ai.evil.test/v1", "custom"),
        ("https://apihub.agnes-ai.com/v1", "agnes-ai"),
        ("https://apihub.agnes-ai.com/v1/chat/completions", "agnes-ai"),
        ("https://apihub.agnes-ai.com/v1/responses", "agnes-ai"),
        ("https://apihub.agnes-ai.com/v1/messages", "agnes-ai"),
        ("https://agnes-ai.com/v1", "custom"),
        ("https://platform.agnes-ai.com/v1", "custom"),
        ("https://wiki.agnes-ai.com/v1", "custom"),
        ("https://apihub.agnes-ai.com.evil.test/v1", "custom"),
        ("https://apihub.agnes-ai.co/v1", "custom"),
        ("https://api.agnes-ai.cn/v1", "agnes-ai-cn"),
        ("https://api.agnes-ai.cn/v1/chat/completions", "agnes-ai-cn"),
        ("https://api.agnes-ai.cn/v1/messages", "agnes-ai-cn"),
        ("https://platform.agnes-ai.cn/v1", "custom"),
        ("https://api.agnes-ai.cn.evil.test/v1", "custom"),
        ("https://api.meta.ai/v1", "meta"),
        ("https://api.meta.ai", "meta"),
        ("https://api.meta.ai/v1/responses", "meta"),
        ("https://api.meta.ai/v1/chat/completions", "meta"),
        ("https://api.meta.ai/v1/messages", "meta"),
        ("https://meta.ai/v1", "custom"),
        ("https://dev.meta.ai/v1", "custom"),
        ("https://www.meta.ai/v1", "custom"),
        ("https://api.meta.ai.evil.test/v1", "custom"),
        ("https://api.meta.com/v1", "custom"),
        ("https://api.maximoai.co/v1", "maximo-ai"),
        ("https://api.maximoai.co", "maximo-ai"),
        ("https://api.maximoai.co/v1/chat/completions", "maximo-ai"),
        ("https://api.maximoai.co/v1/responses", "maximo-ai"),
        ("https://maximoai.co/v1", "custom"),
        ("https://www.maximoai.co/v1", "custom"),
        ("https://api.maximoai.co.evil.test/v1", "custom"),
        ("https://raon-api.krafton.ai/v1", "krafton-raon"),
        ("https://raon-api.krafton.ai", "krafton-raon"),
        ("https://raon-api.krafton.ai/v1/chat/completions", "krafton-raon"),
        ("https://raon-api.krafton.ai/v1/responses", "krafton-raon"),
        ("https://raon-api.krafton.ai/v1/messages", "krafton-raon"),
        ("https://raon-api.krafton.ai/v1/models", "krafton-raon"),
        ("https://krafton.ai/v1", "custom"),
        ("https://raon-console.krafton.ai/v1", "custom"),
        ("https://raon-mini.krafton.ai/v1", "custom"),
        ("https://raon-api.krafton.ai.evil.test/v1", "custom"),
        ("https://api.sarashina.ai/v1", "sarashina"),
        ("https://api.sarashina.ai/v1/chat/completions", "sarashina"),
        ("https://api.sarashina.ai.evil.test/v1", "custom"),
        ("https://inference.liquid.ai/v1", "liquid-ai"),
        ("https://inference.liquid.ai/v1/chat/completions", "liquid-ai"),
        ("https://inference.liquid.ai.evil.test/v1", "custom"),
        ("https://api.atria-asi.ai/v1", "atria"),
        ("https://api.atria-asi.ai/v1/responses", "atria"),
        ("https://api.atria-asi.ai/v1/chat/completions", "atria"),
        ("https://api.atria-asi.ai/v1/messages", "atria"),
        ("https://atria-asi.ai/v1", "custom"),
        ("https://api.atria-asi.ai.evil.test/v1", "custom"),
        ("https://cleanapis.com/v1/chat/completions", "clean-apis"),
        ("https://lighthouse.dphn.ai/run/text-v/v1/chat/completions", "dolphin"),
        ("https://api.iteracompute.com/v1/responses", "iteracompute"),
        ("https://api.iteracompute.com/v1/chat/completions", "iteracompute"),
        ("https://llmtr.com/v1/chat/completions", "llmtr"),
        ("https://api.munito.ai/inference/v1/responses", "munito"),
        ("https://api.munito.ai/inference/v1/chat/completions", "munito"),
        ("https://api.munito.ai/inference/v1/messages", "munito"),
        ("https://api.eu.munito.ai/inference/v1", "munito"),
        ("https://api.us.munito.ai/inference/v1", "munito"),
        ("https://inference-api.nousresearch.com/v1/chat/completions", "nous-portal"),
        ("https://api.ppq.ai/v1/responses", "ppq"),
        ("https://api.ppq.ai/v1/chat/completions", "ppq"),
        ("https://api.ppq.ai/v1/messages", "ppq"),
        ("https://api.river.ai/v1/responses", "river"),
        ("https://api.river.ai/v1/chat/completions", "river"),
        ("https://api.trustedrouter.com/v1/responses", "trustedrouter"),
        ("https://api.trustedrouter.com/v1/chat/completions", "trustedrouter"),
        ("https://api.trustedrouter.com/v1/messages", "trustedrouter"),
        ("https://trustedrouter.com/v1", "custom"),
        ("https://api.unorouter.com/v1/chat/completions", "unorouter"),
        ("https://api.unorouter.com/v1/responses", "unorouter"),
        ("https://api.unorouter.com/v1/messages", "unorouter"),
        ("https://api.unorouter.com/v1beta/models/gemini-4-flash:generateContent", "unorouter"),
        ("https://unorouter.com/v1", "custom"),
        ("https://api.unorouter.com.evil.test/v1", "custom"),
        ("https://api.orcarouter.ai/v1", "orcarouter"),
        ("https://api.orcarouter.ai", "orcarouter"),
        ("https://api.orcarouter.ai/v1/chat/completions", "orcarouter"),
        ("https://api.orcarouter.ai/v1/responses", "orcarouter"),
        ("https://api.orcarouter.ai/v1/messages", "orcarouter"),
        ("https://api.orcarouter.ai/v1beta/models/google/gemini-2.5-flash:generateContent", "orcarouter"),
        ("https://orcarouter.ai/v1", "custom"),
        ("https://www.orcarouter.ai/v1", "custom"),
        ("https://docs.orcarouter.ai/v1", "custom"),
        ("https://api.orcarouter.ai.evil.test/v1", "custom"),
        ("https://api.fikraapi.co.ke/v1", "fikra"),
        ("https://api.fikraapi.co.ke", "fikra"),
        ("https://api.fikraapi.co.ke/v1/chat/completions", "fikra"),
        ("https://api.fikraapi.co.ke/v1/models", "fikra"),
        ("https://fikraapi.co.ke/v1", "custom"),
        ("https://www.fikraapi.co.ke/v1", "custom"),
        ("https://docs.fikraapi.co.ke/v1", "custom"),
        ("https://api.fikraapi.co.ke.evil.test/v1", "custom"),
        ("https://gateway.constellationgate.ai/v1", "constellation-gate"),
        ("https://gateway.constellationgate.ai", "constellation-gate"),
        ("https://gateway.constellationgate.ai/v1/chat/completions", "constellation-gate"),
        ("https://gateway.constellationgate.ai/v1/messages", "constellation-gate"),
        ("https://gateway.constellationgate.ai/v1/models", "constellation-gate"),
        ("https://constellationgate.ai/v1", "custom"),
        ("https://app.constellationgate.ai/v1", "custom"),
        ("https://api.constellationgate.ai/v1", "custom"),
        ("https://docs.constellationgate.ai/v1", "custom"),
        ("https://gateway.constellationgate.ai.evil.test/v1", "custom"),
        ("https://api.ant-ling.com/v1/chat/completions", "ant-ling"),
        ("https://api.ant-ling.com/anthropic/v1/messages", "ant-ling"),
        ("https://maas-api.antdigital.com/v1/chat/completions", "antdigital-dtmaas"),
        ("https://maas-api.antdigital.com/v1/responses", "antdigital-dtmaas"),
        ("https://maas-api.unisound.com/v1/chat/completions", "unisound"),
        ("https://maas-api.unisound.com/v1/responses", "unisound"),
        ("https://maas-api.unisound.com/anthropic/v1/messages", "unisound"),
        ("https://maas-api.unisound.com.evil.test/v1", "custom"),
        ("https://index-translate.bilibili.com/v1", "bilibili-index-translate"),
        ("https://index-translate.bilibili.com/v1/chat/completions", "bilibili-index-translate"),
        ("https://index-translate.bilibili.com/v1/responses", "bilibili-index-translate"),
        ("https://bilibili.com/v1", "custom"),
        ("https://www.bilibili.com/v1", "custom"),
        ("https://index-translate.bilibili.com.evil.test/v1", "custom"),
        ("https://token.sensenova.cn/v1", "sensenova"),
        ("https://token.sensenova.cn", "sensenova"),
        ("https://token.sensenova.cn/v1/chat/completions", "sensenova"),
        ("https://token.sensenova.cn/v1/responses", "sensenova"),
        ("https://token.sensenova.cn/v1/messages", "sensenova"),
        ("https://sensenova.cn/v1", "custom"),
        ("https://www.sensenova.cn/v1", "custom"),
        ("https://platform.sensenova.cn/v1", "custom"),
        ("https://token.sensenova.cn.evil.test/v1", "custom"),
        ("https://api.akashml.com/v1", "akashml"),
        ("https://api.akashml.com", "akashml"),
        ("https://api.akashml.com/v1/chat/completions", "akashml"),
        ("https://api.akashml.com/v1/models", "akashml"),
        ("https://api.akashml.com/anthropic", "akashml"),
        ("https://api.akashml.com/anthropic/v1/messages", "akashml"),
        ("https://akashml.com/v1", "custom"),
        ("https://www.akashml.com/v1", "custom"),
        ("https://playground.akashml.com/v1", "custom"),
        ("https://api.akashml.com.evil.test/v1", "custom"),
        ("https://api.indicstack.ai/v1", "indicstack"),
        ("https://api.indicstack.ai", "indicstack"),
        ("https://api.indicstack.ai/v1/chat/completions", "indicstack"),
        ("https://indicstack.ai/v1", "custom"),
        ("https://www.indicstack.ai/v1", "custom"),
        ("https://console.indicstack.ai/v1", "custom"),
        ("https://api.indicstack.ai.evil.test/v1", "custom"),
        ("https://router-api.0g.ai/v1", "0g-private-computer"),
        ("https://router-api.0g.ai", "0g-private-computer"),
        ("https://router-api.0g.ai/v1/chat/completions", "0g-private-computer"),
        ("https://router-api.0g.ai/v1/responses", "0g-private-computer"),
        ("https://router-api.0g.ai/v1/messages", "0g-private-computer"),
        ("https://router-api.0g.ai/v1/models", "0g-private-computer"),
        ("https://0g.ai/v1", "custom"),
        ("https://pc.0g.ai/v1", "custom"),
        ("https://router-api-testnet.integratenetwork.work/v1", "custom"),
        ("https://router-api.0g.ai.evil.test/v1", "custom"),
        ("https://api.gonkarouter.io/v1", "gonkarouter"),
        ("https://api.gonkarouter.io", "gonkarouter"),
        ("https://api.gonkarouter.io/v1/chat/completions", "gonkarouter"),
        ("https://api.gonkarouter.io/v1/messages", "gonkarouter"),
        ("https://api.gonkarouter.io/v1/models", "gonkarouter"),
        ("https://gonkarouter.io/v1", "custom"),
        ("https://www.gonkarouter.io/v1", "custom"),
        ("https://api.gonkarouter.io.evil.test/v1", "custom"),
        ("https://api.runinfra.ai/v1", "runinfra"),
        ("https://api.runinfra.ai", "runinfra"),
        ("https://api.runinfra.ai/v1/chat/completions", "runinfra"),
        ("https://api.runinfra.ai/v1/models", "runinfra"),
        ("https://runinfra.ai/v1", "custom"),
        ("https://www.runinfra.ai/v1", "custom"),
        ("https://api.runinfra.ai.evil.test/v1", "custom"),
        ("https://nomask.ai/api/v1", "nomask"),
        ("https://nomask.ai/api/v1/chat/completions", "nomask"),
        ("https://nomask.ai/api/v1/models", "nomask"),
        ("https://nomask.ai/v1", "nomask"),
        ("https://www.nomask.ai/v1", "custom"),
        ("https://nomask.ai.evil.test/v1", "custom"),
        ("https://anyrouter.dev/api/v1", "anyrouter"),
        ("https://anyrouter.dev/api/v1/chat/completions", "anyrouter"),
        ("https://anyrouter.dev/api/v1/responses", "anyrouter"),
        ("https://anyrouter.dev/api/v1/models", "anyrouter"),
        ("https://anyrouter.dev/api", "anyrouter"),
        ("https://anyrouter.dev/api/v1/messages", "anyrouter"),
        ("https://www.anyrouter.dev/api/v1", "custom"),
        ("https://anyrouter.dev.evil.test/api/v1", "custom"),
        ("https://platform.yeta.ai/v1", "yeta"),
        ("https://platform.yeta.ai/v1/chat/completions", "yeta"),
        ("https://platform.yeta.ai/v1/models", "yeta"),
        ("https://yeta.ai/v1", "custom"),
        ("https://www.yeta.ai/v1", "custom"),
        ("https://platform.yeta.ai.evil.test/v1", "custom"),
        ("https://api.scnet.cn/api/llm/v1", "scnet"),
        ("https://api.scnet.cn/api/llm/v1/chat/completions", "scnet"),
        ("https://api.scnet.cn/api/llm/v1/models", "scnet"),
        ("https://api.scnet.cn/api/llm/anthropic", "scnet"),
        ("https://api.scnet.cn/api/llm/anthropic/v1/messages", "scnet"),
        ("https://api.scnet.cn", "scnet"),
        ("https://www.scnet.cn/ui/mall", "custom"),
        ("https://www.scnet.cn/ui/console", "custom"),
        ("https://scnet.cn/api/llm/v1", "custom"),
        ("https://api.scnet.cn.evil.test/api/llm/v1", "custom"),
        ("https://oxionai.com/v1", "oxion-ai"),
        ("https://oxionai.com/v1/chat/completions", "oxion-ai"),
        ("https://oxionai.com/v1/models", "oxion-ai"),
        ("https://oxionai.com", "oxion-ai"),
        ("https://oxionai.com/v1/messages", "oxion-ai"),
        ("https://www.oxionai.com/v1", "custom"),
        ("https://oxionai.com.evil.test/v1", "custom"),
        ("https://model.inferx.net/v1", "inferx"),
        ("https://model.inferx.net/v1/chat/completions", "inferx"),
        ("https://model.inferx.net/v1/models", "inferx"),
        ("https://model.inferx.net/endpoints/v1", "inferx"),
        ("https://model.inferx.net/endpoints/v1/chat/completions", "inferx"),
        ("https://model.inferx.net/endpoints/v1/models", "inferx"),
        (
            "https://model.inferx.net/funccall/example/endpoints/Agents-A1/v1/chat/completions",
            "inferx",
        ),
        ("https://model.inferx.net", "inferx"),
        ("https://inferx.net/v1", "custom"),
        ("https://www.inferx.net/v1", "custom"),
        ("https://model.inferx.net.evil.test/v1", "custom"),
        ("https://api.blazerail.com/v1", "blazerail"),
        ("https://api.blazerail.com/v1/chat/completions", "blazerail"),
        ("https://api.blazerail.com/v1/models", "blazerail"),
        ("https://api.blazerail.com", "blazerail"),
        ("https://www.blazerail.com/v1", "custom"),
        ("https://blazerail.com/v1", "custom"),
        ("https://api.blazerail.com.evil.test/v1", "custom"),
        ("https://larprouter.com/v1", "larprouter"),
        ("https://larprouter.com/v1/chat/completions", "larprouter"),
        ("https://larprouter.com/v1/models", "larprouter"),
        ("https://larprouter.com", "larprouter"),
        ("https://larprouter.com/v1/messages", "larprouter"),
        ("https://www.larprouter.com/v1", "custom"),
        ("https://larprouter.com.evil.test/v1", "custom"),
        ("https://starkrelay.bond/v1", "stark-relay"),
        ("https://starkrelay.bond/v1/chat/completions", "stark-relay"),
        ("https://starkrelay.bond/v1/responses", "stark-relay"),
        ("https://starkrelay.bond/v1/models", "stark-relay"),
        ("https://starkrelay.bond", "stark-relay"),
        ("https://starkrelay.bond/v1/messages", "stark-relay"),
        ("https://www.starkrelay.bond/v1", "custom"),
        ("https://starkrelay.bond.evil.test/v1", "custom"),
        ("https://cloud.infini-ai.com/maas/v1/models", "infini-ai"),
        ("https://cloud.infini-ai.com/iam/secret/key", "infini-ai"),
        ("https://docs.infini-ai.com/gen-studio/api/get-started/", "custom"),
        ("https://www.infini-ai.com/v1", "custom"),
        ("https://cloud.infini-ai.com.evil.test/maas/v1", "custom"),
        ("https://api.pojia.ai/v1", "pojiaai"),
        ("https://api.pojia.ai/v1/chat/completions", "pojiaai"),
        ("https://api.pojia.ai/v1/models", "pojiaai"),
        ("https://pojia.ai/v1", "custom"),
        ("https://pojia.ai/keys", "custom"),
        ("https://pojia.org/v1", "custom"),
        ("https://api.pojia.ai.evil.test/v1", "custom"),
        ("https://api.mangoboost.io/v1", "mango-inference"),
        ("https://api.mangoboost.io/v1/chat/completions", "mango-inference"),
        ("https://api.mangoboost.io/v1/models", "mango-inference"),
        ("https://api.mangoboost.io", "mango-inference"),
        ("https://api.mangoboost.io/v1/messages", "mango-inference"),
        ("https://inference.mangoboost.io/v1", "custom"),
        ("https://api.mangoboost.io.evil.test/v1", "custom"),
        ("https://api.darkbloom.dev/v1", "darkbloom"),
        ("https://api.darkbloom.dev/v1/chat/completions", "darkbloom"),
        ("https://api.darkbloom.dev/v1/responses", "darkbloom"),
        ("https://api.darkbloom.dev/v1/models", "darkbloom"),
        ("https://console.darkbloom.dev/v1", "custom"),
        ("https://docs.darkbloom.dev/v1", "custom"),
        ("https://api.darkbloom.dev.evil.test/v1", "custom"),
        ("https://api.scaledown.xyz/v1", "scaledown"),
        ("https://api.scaledown.xyz/v1/chat/completions", "scaledown"),
        ("https://api.scaledown.xyz/v1/models", "scaledown"),
        ("https://api.scaledown.ai/v1", "custom"),
        ("https://scaledown.ai/v1", "custom"),
        ("https://api.scaledown.xyz.evil.test/v1", "custom"),
        ("https://free.empero.org/v1", "empero"),
        ("https://free.empero.org/v1/chat/completions", "empero"),
        ("https://free.empero.org/v1/models", "empero"),
        ("https://empero.org/v1", "custom"),
        ("https://free.empero.org.evil.test/v1", "custom"),
        ("https://api.inworld.ai/v1", "inworld"),
        ("https://api.inworld.ai/v1/chat/completions", "inworld"),
        ("https://api.inworld.ai/v1/responses", "inworld"),
        ("https://platform.inworld.ai/v1", "custom"),
        ("https://docs.inworld.ai/v1", "custom"),
        ("https://api.inworld.ai.evil.test/v1", "custom"),
        ("https://developer.amd.com.cn/radeon/api/v1", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/api/v1/chat/completions", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/api", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/api/v1/messages", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/tokenfactory", "custom"),
        ("https://developer.amd.com/radeon/api/v1", "custom"),
        ("https://developer.amd.com.cn.evil.test/radeon/api/v1", "custom"),
        ("https://api.subq.ai/v1", "subq"),
        ("https://api.subq.ai/v1/chat/completions", "subq"),
        ("https://api.subq.ai/v1/responses", "subq"),
        ("https://api.subq.ai/v1/models", "subq"),
        ("https://subq.ai/v1", "custom"),
        ("https://docs.subq.ai/v1", "custom"),
        ("https://api.subq.ai.evil.test/v1", "custom"),
        ("https://www.whatstoken.ai/v1", "whatstoken"),
        ("https://www.whatstoken.ai/v1/chat/completions", "whatstoken"),
        ("https://www.whatstoken.ai/v1/models", "whatstoken"),
        ("https://whatstoken.ai/v1", "custom"),
        ("https://api.whatstoken.ai/v1", "custom"),
        ("https://www.whatstoken.ai.evil.test/v1", "custom"),
        ("https://discovery-api.intern-ai.org.cn/v1", "intern-inkstone"),
        ("https://discovery-api.intern-ai.org.cn/v1/chat/completions", "intern-inkstone"),
        ("https://discovery-api.intern-ai.org.cn/v1/responses", "intern-inkstone"),
        ("https://discovery-api.intern-ai.org.cn", "intern-inkstone"),
        ("https://discovery-api.intern-ai.org.cn/v1/messages", "intern-inkstone"),
        ("https://discovery.intern-ai.org.cn/token-plan/home", "custom"),
        ("https://chat.intern-ai.org.cn/api/v1", "custom"),
        ("https://discovery-api.intern-ai.org.cn.evil.test/v1", "custom"),
        ("https://api.swarms.world/v1", "swarms"),
        ("https://api.swarms.world/v1/chat/completions", "swarms"),
        ("https://api.swarms.world/v1/models", "swarms"),
        ("https://swarms.world/v1", "custom"),
        ("https://api.swarms.ai/v1", "custom"),
        ("https://api.swarms.world.evil.test/v1", "custom"),
        ("https://api.decuff.ai/v1", "decuff"),
        ("https://api.decuff.ai/v1/chat/completions", "decuff"),
        ("https://api.decuff.ai/v1/responses", "decuff"),
        ("https://api.decuff.ai/v1/models", "decuff"),
        ("https://api.decuff.ai", "decuff"),
        ("https://api.decuff.ai/v1/messages", "decuff"),
        ("https://decuff.ai/v1", "custom"),
        ("https://decuff.ai/account", "custom"),
        ("https://decuff.ai/docs", "custom"),
        ("https://www.decuff.ai/v1", "custom"),
        ("https://api.decuffed.com/v1", "custom"),
        ("https://api.decuff.ai.evil.test/v1", "custom"),
        ("https://api.blablador.fz-juelich.de/v1", "helmholtz-blablador"),
        ("https://api.blablador.fz-juelich.de/v1/chat/completions", "helmholtz-blablador"),
        ("https://api.blablador.fz-juelich.de/v1/models", "helmholtz-blablador"),
        ("https://blablador.fz-juelich.de/v1", "custom"),
        ("http://blablador.fz-juelich.de", "custom"),
        ("https://www.blablador.fz-juelich.de/v1", "custom"),
        ("https://api.blablador.fz-juelich.de.evil.test/v1", "custom"),
        ("https://api.token360.ai/v1", "token360"),
        ("https://api.token360.ai/v1/chat/completions", "token360"),
        ("https://api.token360.ai/v1/responses", "token360"),
        ("https://api.token360.ai/v1/models", "token360"),
        ("https://api.token360.ai", "token360"),
        ("https://api.token360.ai/v1/messages", "token360"),
        ("https://api.token360.ai/v1beta", "token360"),
        ("https://api.token360.ai/v1beta/models/gemini-2.5-flash:generateContent", "token360"),
        ("https://www.token360.ai/en-US", "custom"),
        ("https://token360.ai/v1", "custom"),
        ("https://admin.token360.ai/api-keys", "custom"),
        ("https://api.token360.ai.evil.test/v1", "custom"),
        ("https://inference.asicloud.cudos.org/v1", "asi-cloud"),
        ("https://inference.asicloud.cudos.org/v1/chat/completions", "asi-cloud"),
        ("https://inference.asicloud.cudos.org/v1/models", "asi-cloud"),
        ("https://asicloud.cudos.org/", "custom"),
        ("https://llm.a.singularitycompute.com/v1", "custom"),
        ("https://llm.a.singularitycompute.com/v1/chat/completions", "custom"),
        ("https://llm.a.singularitycompute.com/v1/systemone", "custom"),
        ("https://singularitycompute.com/v1", "custom"),
        ("https://www.singularitycompute.com/v1", "custom"),
        ("https://a.singularitycompute.com/v1", "custom"),
        ("https://llm.singularitycompute.com/v1", "custom"),
        ("https://inference.asicloud.cudos.org.evil.test/v1", "custom"),
        ("https://api.xkiro.com/v1", "xkiro"),
        ("https://api.xkiro.com/v1/chat/completions", "xkiro"),
        ("https://api.xkiro.com/v1/models", "xkiro"),
        ("https://api.xkiro.com", "xkiro"),
        ("https://api.xkiro.com/v1/messages", "xkiro"),
        ("https://api.xkiro.com/v1/responses", "xkiro"),
        ("https://api.xkiro.com/v1beta/models/gemini-2.5-flash:generateContent", "xkiro"),
        ("https://xkiro.com/v1", "custom"),
        ("https://xkiro.com/v1/models", "custom"),
        ("https://xkiro.com/v1/chat/completions", "custom"),
        ("https://xkiro.com/register", "custom"),
        ("https://xkiro.com/dashboard/api/keys", "custom"),
        ("https://www.xkiro.com/v1", "custom"),
        ("https://docs.xkiro.com/", "custom"),
        ("https://docs.xkiro.com/api/chat-completions/", "custom"),
        ("https://app.xkiro.com/v1", "custom"),
        ("https://xtrouter.com/", "custom"),
        ("https://api.xtrouter.com/v1", "custom"),
        ("https://cdn.xtrouter.com/tag-images/kimi-icon.svg", "custom"),
        ("https://api.xkiro.ai/v1", "custom"),
        ("https://api.xkiro.com.evil.test/v1", "custom"),
        ("https://api.edenai.run/v3", "edenai"),
        ("https://api.edenai.run/v3/chat/completions", "edenai"),
        ("https://api.edenai.run/v3/responses", "edenai"),
        ("https://api.edenai.run/v3/models", "edenai"),
        ("https://api.edenai.run", "edenai"),
        ("https://api.edenai.run/v3/v1/messages", "edenai"),
        ("https://www.edenai.co/docs/", "custom"),
        ("https://edenai.co/", "custom"),
        ("https://docs.edenai.co/", "custom"),
        ("https://app.edenai.run/settings/api-keys", "custom"),
        ("https://api.eu.edenai.run/v3", "custom"),
        ("https://api.eu.edenai.run/v3/models", "custom"),
        ("https://mcp.edenai.run/mcp", "custom"),
        ("https://edenai.run/v3", "custom"),
        ("https://www.edenai.run/v3", "custom"),
        ("https://api.edenai.co/v3", "custom"),
        ("https://api.edenai.run.evil.test/v3", "custom"),
        ("https://router.bynara.id/v1", "nararouter"),
        ("https://router.bynara.id/v1/chat/completions", "nararouter"),
        ("https://router.bynara.id/v1/responses", "nararouter"),
        ("https://router.bynara.id/v1/models", "nararouter"),
        ("https://router.bynara.id", "nararouter"),
        ("https://router.bynara.id/v1/messages", "nararouter"),
        ("https://router.bynara.id/register", "nararouter"),
        ("https://router.bynara.id/docs", "nararouter"),
        ("https://www.router.bynara.id/v1", "custom"),
        ("https://bynara.id/pricing", "custom"),
        ("https://bynara.id/v1", "custom"),
        ("https://api.bynara.id/v1", "custom"),
        ("https://api-images.bynara.id/v1/images/generations", "custom"),
        ("https://router.bynara.web.id/v1", "custom"),
        ("https://router.bynara.id.evil.test/v1", "custom"),
        ("https://zro.moonmath.ai/v1", "zro"),
        ("https://zro.moonmath.ai/v1/chat/completions", "zro"),
        ("https://zro.moonmath.ai/v1/responses", "zro"),
        ("https://zro.moonmath.ai/v1/models", "zro"),
        ("https://zro.moonmath.ai", "zro"),
        ("https://zro.moonmath.ai/v1/messages", "zro"),
        ("https://zro.moonmath.ai/sign-in", "zro"),
        ("https://www.zro.moonmath.ai/v1", "custom"),
        ("https://moonmath.ai/v1", "custom"),
        ("https://moonmath.ai/v1/models", "custom"),
        ("https://api.moonmath.ai/v1", "custom"),
        ("https://zro.moonmath.ai.evil.test/v1", "custom"),
        ("https://llm.a.singularitycompute.com.evil.test/v1", "custom"),
        ("https://api.llm7.io/v1", "llm7"),
        ("https://api.llm7.io/v1/chat/completions", "llm7"),
        ("https://api.llm7.io/v1/models", "llm7"),
        ("https://api.llm7.io", "llm7"),
        ("https://api.llm7.io/v1/messages", "llm7"),
        ("https://api.llm7.io/v1/responses", "llm7"),
        ("https://api.llm7.io/v1beta/models/gemini-2.5-flash:generateContent", "llm7"),
        ("https://llm7.io/v1", "custom"),
        ("https://www.llm7.io/v1", "custom"),
        ("https://dash.llm7.io/", "custom"),
        ("https://dash.llm7.io/#/api-keys", "custom"),
        ("https://docs.llm7.io/", "custom"),
        ("https://api.llm7.io.evil.test/v1", "custom"),
        ("https://api.nodecode.ai/v1", "nodecode"),
        ("https://api.nodecode.ai/v1/chat/completions", "nodecode"),
        ("https://api.nodecode.ai/v1/responses", "nodecode"),
        ("https://api.nodecode.ai/v1/models", "nodecode"),
        ("https://api.nodecode.ai", "nodecode"),
        ("https://api.nodecode.ai/v1/messages", "nodecode"),
        ("https://api.nodecode.ai/v1/images/generations", "nodecode"),
        ("https://nodecode.ai/", "custom"),
        ("https://nodecode.ai/docs/models", "custom"),
        ("https://nodecode.ai/pricing", "custom"),
        ("https://nodecode.ai/account/keys", "custom"),
        ("https://www.nodecode.ai/", "custom"),
        ("https://docs.nodecode.ai/", "custom"),
        ("https://app.nodecode.ai/", "custom"),
        ("https://dash.nodecode.ai/", "custom"),
        ("https://console.nodecode.ai/", "custom"),
        ("https://account.nodecode.ai/", "custom"),
        ("https://www.api.nodecode.ai/v1", "custom"),
        ("https://api.nodecode.com/v1", "custom"),
        ("https://nodecode.com/", "custom"),
        ("https://www.nodecode.com/", "custom"),
        ("https://api.nodecode.ai.evil.test/v1", "custom"),
        ("https://freeinference.org/v1", "freeinference"),
        ("https://freeinference.org/v1/chat/completions", "freeinference"),
        ("https://freeinference.org/v1/responses", "freeinference"),
        ("https://freeinference.org/v1/models", "freeinference"),
        ("https://freeinference.org", "freeinference"),
        ("https://freeinference.org/anthropic/v1/messages", "freeinference"),
        ("https://freeinference.org/signup", "freeinference"),
        ("https://freeinference.org/dashboard/keys", "freeinference"),
        ("https://doc.freeinference.org/quickstart", "custom"),
        ("https://www.freeinference.org/v1", "custom"),
        ("https://api.freeinference.org/v1", "custom"),
        ("https://agents.freeinference.org/", "custom"),
        ("https://status.freeinference.org/", "custom"),
        ("https://openinfra.freeinference.org/", "custom"),
        ("https://data.freeinference.org/", "custom"),
        ("https://docs.freeinference.org/v1", "custom"),
        ("https://freeinference.org.evil.test/v1", "custom"),
        ("https://api.optracloud.com/v1", "optracloud"),
        ("https://api.optracloud.com/v1/chat/completions", "optracloud"),
        ("https://api.optracloud.com/v1/models", "optracloud"),
        ("https://api.optracloud.com", "optracloud"),
        ("https://api.optracloud.com/v1/messages", "optracloud"),
        ("https://api.optracloud.com/v1/responses", "optracloud"),
        ("https://api.optracloud.com/v1beta/models/optra-coder:generateContent", "optracloud"),
        ("https://api.optracloud.com/portal/login", "optracloud"),
        ("https://api.optracloud.com/portal/apikeys", "optracloud"),
        ("https://optracloud.com/v1", "custom"),
        ("https://optracloud.com/docs.html", "custom"),
        ("https://optracloud.com/free.html", "custom"),
        ("https://optracloud.com/portal/apikeys", "custom"),
        ("https://optracloud.com/portal/join", "custom"),
        ("https://www.optracloud.com/v1", "custom"),
        ("https://www.optracloud.com/v1/models", "custom"),
        ("https://portal.optracloud.com/v1", "custom"),
        ("https://you.optracloud.com/v1", "custom"),
        ("https://docs.optracloud.com/v1", "custom"),
        ("https://api.optracloud.ai/v1", "custom"),
        ("https://optracloud.ai/v1", "custom"),
        ("https://globussoft.com/v1", "custom"),
        ("https://www.globussoft.com/v1", "custom"),
        ("https://api.optracloud.com.evil.test/v1", "custom"),
        ("https://api.ifm.ai/v1", "ifm"),
        ("https://api.ifm.ai/v1/chat/completions", "ifm"),
        ("https://api.ifm.ai/v1/responses", "ifm"),
        ("https://api.ifm.ai/v1/models", "ifm"),
        ("https://api.ifm.ai", "ifm"),
        ("https://api.ifm.ai/v1/messages", "ifm"),
        ("https://api.ifm.ai/v1/audio/transcriptions", "ifm"),
        ("https://docs.ifm.ai/docs/quickstart.md", "custom"),
        ("https://platform.ifm.ai/api-keys", "custom"),
        ("https://ifm.ai/", "custom"),
        ("https://www.ifm.ai/v1", "custom"),
        ("https://console.ifm.ai/", "custom"),
        ("https://chat.ifm.ai/v1/models", "custom"),
        ("https://ifm.mbzuai.ac.ae/", "custom"),
        ("https://mbzuai.ac.ae/", "custom"),
        ("https://app.ifm.ai/v1", "custom"),
        ("https://api.ifm.com/v1", "custom"),
        ("https://api.ifm.ai.evil.test/v1", "custom"),
        ("https://api.exaone.ai/v1", "exaone"),
        ("https://api.exaone.ai/v1/chat/completions", "exaone"),
        ("https://api.exaone.ai/v1/models", "exaone"),
        ("https://api.exaone.ai", "exaone"),
        ("https://api.exaone.ai/v1/tabular/classification", "exaone"),
        ("https://api.exaone.ai/v1/responses", "exaone"),
        ("https://api.exaone.ai/v1/messages", "exaone"),
        ("https://docs.exaone.ai/en/docs/k-exaone-2.5", "custom"),
        ("https://docs.exaone.ai/en/docs/changelog", "custom"),
        ("https://id.exaone.ai/mypage", "custom"),
        ("https://id.exaone.ai/login", "custom"),
        ("https://showroom.exaone.ai/", "custom"),
        ("https://asset-showroom.exaone.ai/image/showroom-logo.png", "custom"),
        ("https://www.exaone.ai/v1", "custom"),
        ("https://exaone.ai/", "custom"),
        ("https://console.exaone.ai/", "custom"),
        ("https://platform.exaone.ai/", "custom"),
        ("https://app.exaone.ai/", "custom"),
        ("https://api.exaone.com/v1", "custom"),
        ("https://api.exaone.ai.evil.test/v1", "custom"),
        ("https://ai-gateway.edgeone.link/v1", "edgeone-makers"),
        ("https://ai-gateway.edgeone.link/v1/chat/completions", "edgeone-makers"),
        ("https://ai-gateway.edgeone.link", "edgeone-makers"),
        ("https://ai-gateway.edgeone.link/v1/messages", "edgeone-makers"),
        ("https://ai-gateway.edgeone.link/v1/models", "edgeone-makers"),
        ("https://ai-gateway.edgeone.link/v1/responses", "edgeone-makers"),
        ("https://makers.edgeone.link/document/makers-models-integration", "custom"),
        ("https://pages.edgeone.ai/document/makers-models-integration", "custom"),
        ("https://pages.edgeone.ai/zh/use-cases/free-llm-api", "custom"),
        ("https://edgeone.ai/makers/new", "custom"),
        ("https://console.tencentcloud.com/edgeone/makers", "custom"),
        ("https://www.ai-gateway.edgeone.link/v1", "custom"),
        ("https://ai-gateway.edgeone.ai/v1", "custom"),
        ("https://gateway.edgeone.link/v1", "custom"),
        ("https://ai-gateway.edgeone.link.evil.test/v1", "custom"),
        ("https://api.sailresearch.com/v1", "sailresearch"),
        ("https://api.sailresearch.com/v1/chat/completions", "sailresearch"),
        ("https://api.sailresearch.com/v1/responses", "sailresearch"),
        ("https://api.sailresearch.com/v1/models", "sailresearch"),
        ("https://api.sailresearch.com", "sailresearch"),
        ("https://api.sailresearch.com/v1/messages", "sailresearch"),
        ("https://www.sailresearch.com/", "custom"),
        ("https://sailresearch.com/", "custom"),
        ("https://docs.sailresearch.com/", "custom"),
        ("https://app.sailresearch.com/sign-up", "custom"),
        ("https://www.api.sailresearch.com/v1", "custom"),
        ("https://api.sailresearch.com.evil.test/v1", "custom"),
        ("https://app.vllm-sr.ai/v1", "vllm-semantic-router"),
        ("https://app.vllm-sr.ai/v1/chat/completions", "vllm-semantic-router"),
        ("https://app.vllm-sr.ai/v1/models", "vllm-semantic-router"),
        ("https://app.vllm-sr.ai", "vllm-semantic-router"),
        ("https://app.vllm-sr.ai/docs", "vllm-semantic-router"),
        ("https://app.vllm-sr.ai/v1/responses", "vllm-semantic-router"),
        ("https://app.vllm-sr.ai/v1/messages", "vllm-semantic-router"),
        ("https://decision.vllm-sr.ai/v1", "custom"),
        ("https://decision.vllm-sr.ai/v1/chat/completions", "custom"),
        ("https://decision.vllm-sr.ai/v1/models", "custom"),
        ("https://vllm-sr.ai/v1", "custom"),
        ("https://www.vllm-sr.ai/", "custom"),
        ("https://www.vllm-sr.ai/v1/models", "custom"),
        ("https://mom.vllm-sr.ai/v1", "custom"),
        ("https://pytorch.vllm-sr.ai/v1/chat/completions", "custom"),
        ("https://docs.vllm-sr.ai/v1", "custom"),
        ("https://api.vllm-sr.ai/v1", "custom"),
        ("https://www.app.vllm-sr.ai/v1", "custom"),
        ("https://app.vllm-sr.ai.evil.test/v1", "custom"),
        ("https://api.fortytwo.network/v1", "fortytwo-engine"),
        ("https://api.fortytwo.network/v1/chat/completions", "fortytwo-engine"),
        ("https://api.fortytwo.network/v1/models", "fortytwo-engine"),
        ("https://api.fortytwo.network", "fortytwo-engine"),
        ("https://engine.fortytwo.network/", "custom"),
        ("https://engine.fortytwo.network/v1/models", "custom"),
        ("https://docs.fortytwo.network/docs/quickstart", "custom"),
        ("https://platform.fortytwo.network/api-keys", "custom"),
        ("https://fortytwo.network/", "custom"),
        ("https://www.fortytwo.network/", "custom"),
        ("https://www.api.fortytwo.network/v1", "custom"),
        ("https://api.fortytwo.ai/v1", "custom"),
        ("https://api.fortytwo.network.evil.test/v1", "custom"),
        ("https://api.anyapi.ai/v1", "anyapi"),
        ("https://api.anyapi.ai/v1/chat/completions", "anyapi"),
        ("https://api.anyapi.ai/v1/models", "anyapi"),
        ("https://api.anyapi.ai", "anyapi"),
        ("https://api.anyapi.ai/v1/messages", "anyapi"),
        ("https://docs.anyapi.ai/get-started/quick-start", "custom"),
        ("https://anyapi.ai/pricing", "custom"),
        ("https://www.anyapi.ai/v1", "custom"),
        ("https://dash.anyapi.ai/?page=api-keys", "custom"),
        ("https://www.api.anyapi.ai/v1", "custom"),
        ("https://api.anyapi.com/v1", "custom"),
        ("https://api.anyapi.ai.evil.test/v1", "custom"),
        ("https://api.inferbase.ai/v1", "inferbase"),
        ("https://api.inferbase.ai/v1/chat/completions", "inferbase"),
        ("https://api.inferbase.ai/v1/responses", "inferbase"),
        ("https://api.inferbase.ai/v1/messages", "inferbase"),
        ("https://api.inferbase.ai/v1/models", "inferbase"),
        ("https://api.inferbase.ai", "inferbase"),
        ("https://api.inferbase.ai/api/v1/inference", "inferbase"),
        ("https://inferbase.ai/v1", "custom"),
        ("https://inferbase.ai/register", "custom"),
        ("https://inferbase.ai/docs/api", "custom"),
        ("https://www.inferbase.ai/v1", "custom"),
        ("https://www.api.inferbase.ai/v1", "custom"),
        ("https://api.inferbase.ai.evil.test/v1", "custom"),
        ("https://api.opentyphoon.ai/v1", "opentyphoon"),
        ("https://api.opentyphoon.ai/v1/chat/completions", "opentyphoon"),
        ("https://api.opentyphoon.ai/v1/models", "opentyphoon"),
        ("https://api.opentyphoon.ai", "opentyphoon"),
        ("https://opentyphoon.ai/", "custom"),
        ("https://www.opentyphoon.ai/v1", "custom"),
        ("https://docs.opentyphoon.ai/en/api-reference/", "custom"),
        ("https://playground.opentyphoon.ai/api-key", "custom"),
        ("https://www.api.opentyphoon.ai/v1", "custom"),
        ("https://api.opentyphoon.ai.evil.test/v1", "custom"),
        ("https://api.regolo.ai/v1", "regolo"),
        ("https://api.regolo.ai/v1/chat/completions", "regolo"),
        ("https://api.regolo.ai/v1/models", "regolo"),
        ("https://api.regolo.ai", "regolo"),
        ("https://regolo.ai/pricing/", "custom"),
        ("https://www.regolo.ai/v1", "custom"),
        ("https://dashboard.regolo.ai/", "custom"),
        ("https://docs.regolo.ai/getting-started/quick-start/", "custom"),
        ("https://docs.api.regolo.ai/", "custom"),
        ("https://www.api.regolo.ai/v1", "custom"),
        ("https://api.regolo.ai.evil.test/v1", "custom"),
        ("https://itzi.app/v1", "itzi"),
        ("https://itzi.app/v1/responses", "itzi"),
        ("https://itzi.app/v1/chat/completions", "itzi"),
        ("https://itzi.app/v1/messages", "itzi"),
        ("https://itzi.app/v1/models", "itzi"),
        ("https://itzi.app", "itzi"),
        ("https://itzi.app/developers", "itzi"),
        ("https://itzi.app/free-deepseek", "itzi"),
        ("https://itzi.app/app/api", "itzi"),
        ("https://www.itzi.app/v1", "custom"),
        ("https://api.itzi.app/v1", "custom"),
        ("https://itzi.com/v1", "custom"),
        ("https://itzi.app.evil.test/v1", "custom"),
        ("https://api.deepseek.com/v1", "deepseek"),
        ("https://api.deepseek.com/v1/chat/completions", "deepseek"),
        ("https://proxy.gonkabroker.com/v1", "gonka-broker"),
        ("https://proxy.gonkabroker.com/v1/chat/completions", "gonka-broker"),
        ("https://proxy.gonkabroker.com/v1/messages", "gonka-broker"),
        ("https://proxy.gonkabroker.com/v1/models", "gonka-broker"),
        ("https://proxy.gonkabroker.com", "gonka-broker"),
        ("https://api.gonkarouter.io/v1", "gonkarouter"),
        ("https://gonkabroker.com/free-llm-api/", "custom"),
        ("https://www.gonkabroker.com/v1", "custom"),
        ("https://app.gonkabroker.com/signup", "custom"),
        ("https://docs.gonkabroker.com/reference/api-compatibility/", "custom"),
        ("https://www.proxy.gonkabroker.com/v1", "custom"),
        ("https://api.gonkabroker.com/v1", "custom"),
        ("https://proxy.gonkabroker.com.evil.test/v1", "custom"),
        ("https://ark.cn-beijing.volces.com/api/coding/v3/chat/completions", "volcengine-coding-plan"),
        ("https://qianfan.baidubce.com/anthropic/coding/v1/messages", "baidu-qianfan-coding-plan"),
        ("https://aiplatform.googleapis.com/v1", "custom"),
        ("https://resource.openai.azure.com.evil.test/openai/v1", "custom"),
        ("https://api.cloudflare.com/client/v4/zones/tenant/ai/v1", "custom"),
        ("https://api.bazaarlink.ai/v1", "bazaarlink"),
        ("https://api.bazaarlink.ai/v1/chat/completions", "bazaarlink"),
        ("https://api.bazaarlink.ai/v1/responses", "bazaarlink"),
        ("https://api.bazaarlink.ai/v1/messages", "bazaarlink"),
        ("https://api.bazaarlink.ai/v1/models", "bazaarlink"),
        ("https://api.bazaarlink.ai", "bazaarlink"),
        ("https://bazaarlink.ai/api/v1", "custom"),
        ("https://bazaarlink.ai/api", "custom"),
        ("https://bazaarlink.ai/en/docs", "custom"),
        ("https://bazaarlink.ai/keys", "custom"),
        ("https://bazaarlink.ai/free", "custom"),
        ("https://www.bazaarlink.ai/v1", "custom"),
        ("https://www.api.bazaarlink.ai/v1", "custom"),
        ("https://api.bazaarlink.com/v1", "custom"),
        ("https://api.bazaarlink.ai.evil.test/v1", "custom"),
        ("https://aiapi-pro.com/v1", "novai"),
        ("https://aiapi-pro.com/v1/chat/completions", "novai"),
        ("https://aiapi-pro.com/v1/responses", "novai"),
        ("https://aiapi-pro.com/v1/models", "novai"),
        ("https://aiapi-pro.com", "novai"),
        ("https://aiapi-pro.com/docs", "novai"),
        ("https://aiapi-pro.com/dashboard", "novai"),
        ("https://www.aiapi-pro.com/v1", "custom"),
        ("https://api.aiapi-pro.com/v1", "custom"),
        ("https://aiapi-pro.ai/v1", "custom"),
        ("https://aiapi-pro.com.evil.test/v1", "custom"),
        ("https://inference.dahl.global/v1", "dahl-inference"),
        ("https://inference.dahl.global/v1/chat/completions", "dahl-inference"),
        ("https://inference.dahl.global/v1/responses", "dahl-inference"),
        ("https://inference.dahl.global/v1/models", "dahl-inference"),
        ("https://inference.dahl.global", "dahl-inference"),
        ("https://inference.dahl.global/docs/api/", "dahl-inference"),
        ("https://inference.dahl.global/account", "dahl-inference"),
        ("https://dahl.global/v1", "custom"),
        ("https://www.dahl.global/v1", "custom"),
        ("https://www.inference.dahl.global/v1", "custom"),
        ("https://api.dahl.global/v1", "custom"),
        ("https://inference.dahl.com/v1", "custom"),
        ("https://inference.dahl.global.evil.test/v1", "custom"),
        ("https://api.meganova.ai/v1", "meganova"),
        ("https://api.meganova.ai/v1/chat/completions", "meganova"),
        ("https://api.meganova.ai/v1/models", "meganova"),
        ("https://api.meganova.ai", "meganova"),
        ("https://meganova.ai/v1", "custom"),
        ("https://www.meganova.ai/v1", "custom"),
        ("https://docs.meganova.ai/api-reference/inference-models", "custom"),
        ("https://console.meganova.ai/api-keys", "custom"),
        ("https://www.api.meganova.ai/v1", "custom"),
        ("https://api.meganova.com/v1", "custom"),
        ("https://api.meganova.ai.evil.test/v1", "custom"),
        ("https://api.runcrate.ai/v1", "runcrate"),
        ("https://api.runcrate.ai/v1/chat/completions", "runcrate"),
        ("https://api.runcrate.ai/v1/responses", "runcrate"),
        ("https://api.runcrate.ai/v1/messages", "runcrate"),
        ("https://api.runcrate.ai/v1/models", "runcrate"),
        ("https://api.runcrate.ai", "runcrate"),
        ("https://www.runcrate.ai/v1", "custom"),
        ("https://www.runcrate.ai/api/v1", "custom"),
        ("https://www.runcrate.ai/docs/getting-started/quickstart", "custom"),
        ("https://www.runcrate.ai/dashboard/api-keys", "custom"),
        ("https://runcrate.ai/v1", "custom"),
        ("https://www.api.runcrate.ai/v1", "custom"),
        ("https://api.runcrate.com/v1", "custom"),
        ("https://api.runcrate.ai.evil.test/v1", "custom"),
        ("https://api.moark.com/v1", "moark"),
        ("https://api.moark.com/v1/chat/completions", "moark"),
        ("https://api.moark.com/v1/models", "moark"),
        ("https://api.moark.com", "moark"),
        ("https://moark.com/v1", "custom"),
        ("https://moark.com/anthropic", "custom"),
        ("https://moark.com/anthropic/v1/messages", "custom"),
        ("https://moark.com/docs/FAQ", "custom"),
        ("https://moark.com/settings/access-token", "custom"),
        ("https://www.moark.com/v1", "custom"),
        ("https://www.api.moark.com/v1", "custom"),
        ("https://api.moark.ai/v1", "custom"),
        ("https://api.moark.com.evil.test/v1", "custom"),
        ("https://api.bytez.com/models/v2/openai/v1", "bytez"),
        ("https://api.bytez.com/models/v2/openai/v1/chat/completions", "bytez"),
        ("https://api.bytez.com/models/v2/openai/v1/responses", "bytez"),
        ("https://api.bytez.com/models/v2/openai/v1/models", "bytez"),
        ("https://api.bytez.com", "bytez"),
        ("https://api.bytez.com/v1/chat/completions", "bytez"),
        ("https://bytez.com/api", "custom"),
        ("https://bytez.com/v1", "custom"),
        ("https://docs.bytez.com/model-api/docs/billing", "custom"),
        ("https://www.bytez.com/v1", "custom"),
        ("https://www.api.bytez.com/v1", "custom"),
        ("https://api.bytez.ai/v1", "custom"),
        ("https://api.bytez.com.evil.test/v1", "custom"),
        ("https://api.llm.kiwi/v1", "llmkiwi"),
        ("https://api.llm.kiwi/v1/chat/completions", "llmkiwi"),
        ("https://api.llm.kiwi/v1/models", "llmkiwi"),
        ("https://api.llm.kiwi", "llmkiwi"),
        ("https://llm.kiwi/v1", "custom"),
        ("https://llm.kiwi/dashboard", "custom"),
        ("https://docs.llm.kiwi/quickstart", "custom"),
        ("https://www.llm.kiwi/v1", "custom"),
        ("https://www.api.llm.kiwi/v1", "custom"),
        ("https://api.llm.kiwi.com/v1", "custom"),
        ("https://api.llm.kiwi.evil.test/v1", "custom"),
        ("https://api.sea-lion.ai/v1", "sea-lion"),
        ("https://api.sea-lion.ai/v1/chat/completions", "sea-lion"),
        ("https://api.sea-lion.ai/v1/models", "sea-lion"),
        ("https://api.sea-lion.ai", "sea-lion"),
        ("https://sea-lion.ai/v1", "custom"),
        ("https://docs.sea-lion.ai/guides/inferencing/api", "custom"),
        ("https://playground.sea-lion.ai/api-keys", "custom"),
        ("https://www.sea-lion.ai/v1", "custom"),
        ("https://www.api.sea-lion.ai/v1", "custom"),
        ("https://api.sea-lion.com/v1", "custom"),
        ("https://api.sea-lion.ai.evil.test/v1", "custom"),
        ("https://api.aionlabs.ai/v1", "aion-labs"),
        ("https://api.aionlabs.ai/v1/chat/completions", "aion-labs"),
        ("https://api.aionlabs.ai/v1/models", "aion-labs"),
        ("https://api.aionlabs.ai", "aion-labs"),
        ("https://www.aionlabs.ai/v1", "custom"),
        ("https://www.aionlabs.ai/docs/quickstart/", "custom"),
        ("https://www.aionlabs.ai/app/api-keys/", "custom"),
        ("https://aionlabs.ai/v1", "custom"),
        ("https://www.api.aionlabs.ai/v1", "custom"),
        ("https://api.aionlabs.com/v1", "custom"),
        ("https://api.aionlabs.ai.evil.test/v1", "custom"),
        ("https://api.publicai.co/v1", "publicai"),
        ("https://api.publicai.co/v1/chat/completions", "publicai"),
        ("https://api.publicai.co/v1/models", "publicai"),
        ("https://api.publicai.co", "publicai"),
        ("https://platform.publicai.co/docs", "custom"),
        ("https://platform.publicai.co/settings/api-keys", "custom"),
        ("https://publicai.co/v1", "custom"),
        ("https://www.publicai.co/v1", "custom"),
        ("https://www.api.publicai.co/v1", "custom"),
        ("https://api.publicai.com/v1", "custom"),
        ("https://api.publicai.co.evil.test/v1", "custom"),
        ("https://api.kiosapi.id/v1", "kiosapi"),
        ("https://api.kiosapi.id/v1/chat/completions", "kiosapi"),
        ("https://api.kiosapi.id/v1/models", "kiosapi"),
        ("https://api.kiosapi.id", "kiosapi"),
        ("https://kiosapi.id/v1", "custom"),
        ("https://kiosapi.id/docs", "custom"),
        ("https://kiosapi.id/dashboard/keys", "custom"),
        ("https://www.kiosapi.id/v1", "custom"),
        ("https://www.api.kiosapi.id/v1", "custom"),
        ("https://api.kiosapi.com/v1", "custom"),
        ("https://api.kiosapi.id.evil.test/v1", "custom"),
        ("https://api.simplellm.eu/v1", "simplellm"),
        ("https://api.simplellm.eu/v1/chat/completions", "simplellm"),
        ("https://api.simplellm.eu/v1/models", "simplellm"),
        ("https://api.simplellm.eu", "simplellm"),
        ("https://simplellm.eu/v1", "custom"),
        ("https://simplellm.eu/api/models", "custom"),
        ("https://simplellm.eu/docs/quickstart.html", "custom"),
        ("https://app.simplellm.eu/keys", "custom"),
        ("https://www.simplellm.eu/v1", "custom"),
        ("https://www.api.simplellm.eu/v1", "custom"),
        ("https://api.simplellm.com/v1", "custom"),
        ("https://api.simplellm.eu.evil.test/v1", "custom"),
        ("https://helyxai.space/v1", "helyx-ai"),
        ("https://helyxai.space/v1/chat/completions", "helyx-ai"),
        ("https://helyxai.space/v1/models", "helyx-ai"),
        ("https://helyxai.space", "helyx-ai"),
        ("https://helyxai.space/docs", "helyx-ai"),
        ("https://helyxai.space/dashboard", "helyx-ai"),
        ("https://www.helyxai.space/v1", "custom"),
        ("https://api.helyxai.space/v1", "custom"),
        ("https://helyxai.com/v1", "custom"),
        ("https://helyxai.space.evil.test/v1", "custom"),
        ("https://api.hyperbolic.ai/inference/v1", "hyperbolic"),
        ("https://api.hyperbolic.ai/inference/v1/chat/completions", "hyperbolic"),
        ("https://api.hyperbolic.ai/inference/v1/models", "hyperbolic"),
        ("https://api.hyperbolic.ai/inference", "hyperbolic"),
        ("https://api.hyperbolic.ai/v1", "custom"),
        ("https://api.hyperbolic.ai/v1/models", "custom"),
        ("https://api.hyperbolic.ai/v1/chat/completions", "custom"),
        ("https://api.hyperbolic.ai/v2/openapi.json", "custom"),
        ("https://api.hyperbolic.ai", "custom"),
        ("https://api.hyperbolic.ai/inference-v1", "custom"),
        ("https://api.hyperbolic.xyz/v1", "custom"),
        ("https://api.hyperbolic.xyz/inference/v1", "custom"),
        ("https://api.hyperbolic.xyz/inference/v1/models", "custom"),
        ("https://app.hyperbolic.ai/settings/api-keys", "custom"),
        ("https://hyperbolic.ai/docs/inference/overview", "custom"),
        ("https://www.hyperbolic.ai/docs/inference/overview", "custom"),
        ("https://www.api.hyperbolic.ai/inference/v1", "custom"),
        ("https://api.hyperbolic.com/inference/v1", "custom"),
        ("https://api.hyperbolic.ai.evil.test/inference/v1", "custom"),
        ("https://vectoree.ai/api/v1", "vectoree"),
        ("https://vectoree.ai/api/v1/chat/completions", "vectoree"),
        ("https://vectoree.ai/api/v1/responses", "vectoree"),
        ("https://vectoree.ai/api/v1/messages", "vectoree"),
        ("https://vectoree.ai/api/v1/models", "vectoree"),
        ("https://vectoree.ai/api", "vectoree"),
        ("https://vectoree.ai/v1", "custom"),
        ("https://vectoree.ai/v1/models", "custom"),
        ("https://vectoree.ai", "custom"),
        ("https://vectoree.ai/dashboard/api-keys", "custom"),
        ("https://docs.vectoree.ai/models", "custom"),
        ("https://www.vectoree.ai/api/v1", "custom"),
        ("https://api.vectoree.ai/v1", "custom"),
        ("https://vectoree.com/api/v1", "custom"),
        ("https://vectoree.ai.evil.test/api/v1", "custom"),
        ("https://api.onysoft.com/v1", "onysoft"),
        ("https://api.onysoft.com/v1/chat/completions", "onysoft"),
        ("https://api.onysoft.com/v1/responses", "onysoft"),
        ("https://api.onysoft.com/v1/messages", "onysoft"),
        ("https://api.onysoft.com/v1/models", "onysoft"),
        ("https://api.onysoft.com", "onysoft"),
        ("https://api.onysoft.com/docs", "onysoft"),
        ("https://api.onysoft.com/login", "onysoft"),
        ("https://api.onysoft.com/dashboard/api-keys", "onysoft"),
        ("https://onysoft.com/v1", "custom"),
        ("https://www.onysoft.com/", "custom"),
        ("https://www.api.onysoft.com/v1", "custom"),
        ("https://api.onysoft.ai/v1", "custom"),
        ("https://api.onysoft.com.evil.test/v1", "custom"),
        ("https://coarena.ai/api/v1", "coarena"),
        ("https://coarena.ai/api/v1/chat/completions", "coarena"),
        ("https://coarena.ai/api/v1/responses", "coarena"),
        ("https://coarena.ai/api/v1/messages", "coarena"),
        ("https://coarena.ai/api/v1/models", "coarena"),
        ("https://coarena.ai/api", "coarena"),
        ("https://coarena.ai/v1", "custom"),
        ("https://coarena.ai/v1/models", "custom"),
        ("https://coarena.ai", "custom"),
        ("https://coarena.ai/docs", "custom"),
        ("https://coarena.ai/developers", "custom"),
        ("https://coarena.ai/account/api/keys", "custom"),
        ("https://www.coarena.ai/api/v1", "custom"),
        ("https://api.coarena.ai/v1", "custom"),
        ("https://coarena.com/api/v1", "custom"),
        ("https://coarena.ai.evil.test/api/v1", "custom"),
        ("https://api.twigpine.com/v1", "twigpine-opengateway"),
        ("https://api.twigpine.com/v1/chat/completions", "twigpine-opengateway"),
        ("https://api.twigpine.com/v1/messages", "twigpine-opengateway"),
        ("https://api.twigpine.com/v1/models", "twigpine-opengateway"),
        ("https://api.twigpine.com", "twigpine-opengateway"),
        ("https://twigpine.com/v1", "custom"),
        ("https://twigpine.com/opengateway/docs", "custom"),
        ("https://twigpine.com/console/gateway", "custom"),
        ("https://www.twigpine.com/v1", "custom"),
        ("https://www.api.twigpine.com/v1", "custom"),
        ("https://api.twigpine.ai/v1", "custom"),
        ("https://api.gitlawb.com/v1", "custom"),
        ("https://api.twigpine.com.evil.test/v1", "custom"),
        ("https://api.hiapi.ai/v1", "hiapi"),
        ("https://api.hiapi.ai/v1/chat/completions", "hiapi"),
        ("https://api.hiapi.ai/v1/responses", "hiapi"),
        ("https://api.hiapi.ai/v1/models", "hiapi"),
        ("https://api.hiapi.ai", "hiapi"),
        ("https://hiapi.ai/docs/text-api/chat-completions/", "custom"),
        ("https://hiapi.ai/en", "custom"),
        ("https://www.hiapi.ai/en", "custom"),
        ("https://console.hiapi.ai/en/dashboard/api-keys", "custom"),
        ("https://www.api.hiapi.ai/v1", "custom"),
        ("https://api.hiapi.com/v1", "custom"),
        ("https://api.hiapi.ai.evil.test/v1", "custom"),
        ("https://chat.maritaca.ai/api", "maritaca"),
        ("https://chat.maritaca.ai/api/chat/completions", "maritaca"),
        ("https://chat.maritaca.ai/api/v1", "maritaca"),
        ("https://chat.maritaca.ai/api/v1/responses", "maritaca"),
        ("https://chat.maritaca.ai/api/models", "maritaca"),
        ("https://chat.maritaca.ai", "custom"),
        ("https://chat.maritaca.ai/docs", "custom"),
        ("https://docs.maritaca.ai/en/s5-quick-start", "custom"),
        ("https://plataforma.maritaca.ai/chaves-de-api", "custom"),
        ("https://maritaca.ai/", "custom"),
        ("https://www.maritaca.ai/", "custom"),
        ("https://www.chat.maritaca.ai/api", "custom"),
        ("https://api.maritaca.ai/api", "custom"),
        ("https://chat.maritaca.com/api", "custom"),
        ("https://chat.maritaca.ai.evil.test/api", "custom"),
        ("https://crowllm.com/v1", "crowllm"),
        ("https://crowllm.com/v1/chat/completions", "crowllm"),
        ("https://crowllm.com/v1/models", "crowllm"),
        ("https://crowllm.com/v1/messages", "crowllm"),
        ("https://crowllm.com/v1/responses", "crowllm"),
        ("https://crowllm.com", "crowllm"),
        ("https://crowllm.com/docs", "custom"),
        ("https://crowllm.com/console", "custom"),
        ("https://crowllm.com/llms.txt", "custom"),
        ("https://crowllm.com/models", "custom"),
        ("https://crowllm.com/v1beta", "custom"),
        ("https://crowllm.com/v1beta/models/gemma-4-31b-it:free:generateContent", "custom"),
        ("https://www.crowllm.com/v1", "custom"),
        ("https://api.crowllm.com/v1", "custom"),
        ("https://crowllm.ai/v1", "custom"),
        ("https://crowllm.com.evil.test/v1", "custom"),
        ("https://gateway.respan.ai/v1", "respan"),
        ("https://gateway.respan.ai/v1/chat/completions", "respan"),
        ("https://gateway.respan.ai/v1/models", "respan"),
        ("https://gateway.respan.ai/chat/completions", "respan"),
        ("https://gateway.respan.ai/responses", "respan"),
        ("https://gateway.respan.ai/v1/responses", "respan"),
        ("https://gateway.respan.ai/v1/messages", "respan"),
        ("https://gateway.respan.ai", "respan"),
        ("https://gateway.respan.ai/v1beta", "respan"),
        ("https://gateway.respan.ai/v1beta/models/gemini-2.5-flash:generateContent", "respan"),
        ("https://api.respan.ai/api", "respan"),
        ("https://api.respan.ai/api/chat/completions", "respan"),
        ("https://api.respan.ai/api/models", "respan"),
        ("https://api.respan.ai/api/responses", "respan"),
        ("https://api.respan.ai", "respan"),
        ("https://www.respan.ai/docs/ai-gateway/quickstart", "custom"),
        ("https://respan.ai/", "custom"),
        ("https://platform.respan.ai/platform/gateway/api-keys", "custom"),
        ("https://www.gateway.respan.ai/v1", "custom"),
        ("https://www.api.respan.ai/api", "custom"),
        ("https://api.respan.com/api", "custom"),
        ("https://api.keywordsai.co/api", "custom"),
        ("https://gateway.respan.ai.evil.test/v1", "custom"),
        ("https://api.respan.ai.evil.test/api", "custom"),
        ("https://inference.hetzner.com/api/v1", "hetzner-experiments"),
        ("https://inference.hetzner.com/api/v1/chat/completions", "hetzner-experiments"),
        ("https://inference.hetzner.com/api/v1/models", "hetzner-experiments"),
        ("https://inference.hetzner.com/v1/models", "hetzner-experiments"),
        ("https://inference.hetzner.com", "hetzner-experiments"),
        ("https://experiments.hetzner.com/", "custom"),
        ("https://community.hetzner.com/tutorials/opencode-with-hetzner-inference-api-systemd-sandbox/", "custom"),
        ("https://www.hetzner.com/blog/inference-experiment/", "custom"),
        ("https://www.inference.hetzner.com/api/v1", "custom"),
        ("https://api.hetzner.com/v1", "custom"),
        ("https://console.hetzner.com/", "custom"),
        ("https://inference.hetzner.com.evil.test/api/v1", "custom"),
        ("https://cheapllm.shop/v1", "cheapllm-shop"),
        ("https://cheapllm.shop/v1/chat/completions", "cheapllm-shop"),
        ("https://cheapllm.shop/v1/models", "cheapllm-shop"),
        ("https://cheapllm.shop/v1/responses", "cheapllm-shop"),
        ("https://cheapllm.shop/v1/messages", "cheapllm-shop"),
        ("https://cheapllm.shop", "cheapllm-shop"),
        ("https://cheapllm.shop/docs", "cheapllm-shop"),
        ("https://cheapllm.shop/signup", "cheapllm-shop"),
        ("https://cheapllm.shop/login", "cheapllm-shop"),
        ("https://cheapllm.shop/dashboard", "cheapllm-shop"),
        ("https://www.cheapllm.shop/v1", "custom"),
        ("https://api.cheapllm.shop/v1", "custom"),
        ("https://cheapllm.com/v1", "custom"),
        ("https://cheapllm.shop.evil.test/v1", "custom"),
        ("https://api.powertokens.ai/v1", "powertokens"),
        ("https://api.powertokens.ai/v1/chat/completions", "powertokens"),
        ("https://api.powertokens.ai/v1/models", "powertokens"),
        ("https://api.powertokens.ai/v1/responses", "powertokens"),
        ("https://api.powertokens.ai/v1/messages", "powertokens"),
        ("https://api.powertokens.ai", "powertokens"),
        ("https://api.powertokens.ai/v1beta/models/glm-4.7-flash:generateContent", "powertokens"),
        ("https://docs.powertokens.ai/en/guides/api-key-and-model-call", "custom"),
        ("https://docs.powertokens.ai/en/ecosystem-tools/text-model-protocols", "custom"),
        ("https://powertokens.ai/api-keys", "custom"),
        ("https://powertokens.ai/models/glm-4.7-flash", "custom"),
        ("https://www.powertokens.ai/en/api-keys", "custom"),
        ("https://www.api.powertokens.ai/v1", "custom"),
        ("https://api.powertokens.com/v1", "custom"),
        ("https://api.powertokens.ai.evil.test/v1", "custom"),
        ("https://api.free.ai/v1", "free-ai"),
        ("https://api.free.ai/v1/chat/completions", "free-ai"),
        ("https://api.free.ai/v1/chat/", "free-ai-full"),
        ("https://api.free.ai/v1/models", "free-ai"),
        ("https://api.free.ai/v1/responses", "free-ai"),
        ("https://api.free.ai/v1/messages", "free-ai"),
        ("https://api.free.ai", "free-ai"),
        ("https://api.free.ai/v1beta/models/qwen7b:generateContent", "free-ai"),
        ("https://free.ai/api/", "custom"),
        ("https://free.ai/docs/", "custom"),
        ("https://free.ai/account/?tab=api", "custom"),
        ("https://free.ai/signup/", "custom"),
        ("https://free.ai/v1/models", "custom"),
        ("https://www.free.ai/api/", "custom"),
        ("https://www.api.free.ai/v1", "custom"),
        ("https://api.free.com/v1", "custom"),
        ("https://api.free.ai.evil.test/v1", "custom"),
        ("https://api.suanli.cn/v1", "suanli-maas"),
        ("https://api.suanli.cn/v1/chat/completions", "suanli-maas"),
        ("https://api.suanli.cn/v1/models", "suanli-maas"),
        ("https://api.suanli.cn/v1/responses", "suanli-maas"),
        ("https://api.suanli.cn/v1/messages", "suanli-maas"),
        ("https://api.suanli.cn", "suanli-maas"),
        ("https://api.suanli.cn/v1beta/models/deepseek/deepseek-v4-flash:generateContent", "suanli-maas"),
        ("https://www.suanli.cn/docs/large-model-cloud-service/quickstart/cqsrwzrbsim4idkkjbxcdux4nfg/", "custom"),
        ("https://suanli.cn/product/token/", "custom"),
        ("https://suanli.cn/price/", "custom"),
        ("https://console.suanli.cn/models", "custom"),
        ("https://gongjiyun.com/", "custom"),
        ("https://suanli.cn/v1/models", "custom"),
        ("https://www.api.suanli.cn/v1", "custom"),
        ("https://api.suanli.com/v1", "custom"),
        ("https://api.gongjiyun.com/v1/models", "custom"),
        ("https://api.suanli.cn.evil.test/v1", "custom"),
        ("https://api.autobench.org/v1", "botscanner"),
        ("https://api.autobench.org/v1/chat/completions", "botscanner"),
        ("https://api.autobench.org/v1/models", "botscanner"),
        ("https://api.autobench.org/v1/responses", "botscanner"),
        ("https://api.autobench.org/v1/messages", "botscanner"),
        ("https://api.autobench.org", "botscanner"),
        ("https://api.autobench.org/openapi.json", "botscanner"),
        ("https://api.autobench.org/v1beta/models/autobench/beta-cost:generateContent", "botscanner"),
        ("https://botscanner.ai/faq", "custom"),
        ("https://botscanner.ai/api-keys", "custom"),
        ("https://botscanner.ai/", "custom"),
        ("https://botscanner.ai/about", "custom"),
        ("https://botscanner.ai/models", "custom"),
        ("https://www.botscanner.ai/", "custom"),
        ("https://botscanner.autobench.org/", "custom"),
        ("https://autobench.org/", "custom"),
        ("https://www.autobench.org/", "custom"),
        ("https://www.api.autobench.org/v1", "custom"),
        ("https://api.autobench.com/v1", "custom"),
        ("https://api.botscanner.ai/v1/models", "custom"),
        ("https://api.autobench.org.evil.test/v1", "custom"),
        ("https://www.cucloud.cn/", "custom"),
        ("https://www.cucloud.cn/product/tokenplan.html", "custom"),
        ("https://www.cucloud.cn/bwnnov.html", "custom"),
        ("https://cucloud.cn/", "custom"),
        ("https://console.cucloud.cn/", "custom"),
        ("https://console.cucloud.cn/console/cuig/onDemandBuy", "custom"),
        ("https://gateway.cucloud.cn/", "custom"),
        ("https://aigw.cucloud.cn/v1", "custom"),
        ("https://aigw.cucloud.cn/v1/chat/completions", "custom"),
        ("https://aigw.cucloud.cn/v1/models", "custom"),
        ("https://aigw-gzgy2.cucloud.cn/v1", "custom"),
        ("https://aigw-gzgy2.cucloud.cn/v1/chat/completions", "custom"),
        ("https://aigw-gzgy2.cucloud.cn/v1/models", "custom"),
        ("https://www.aigw.cucloud.cn/v1", "custom"),
        ("https://api.cucloud.cn/v1", "custom"),
        ("https://api.cucloud.com/v1", "custom"),
        ("https://aigw.cucloud.cn.evil.test/v1", "custom"),
        ("https://maas-api.ai-yuanjing.com/", "custom"),
        ("https://maas-api.ai-yuanjing.com/v1", "custom"),
        ("https://maas-api.ai-yuanjing.com/v1/chat/completions", "custom"),
        ("https://maas-api.ai-yuanjing.com/v1/models", "custom"),
        ("https://www.ai-yuanjing.com/", "custom"),
        ("https://ai-yuanjing.com/v1", "custom"),
        ("https://maas-api.ai-yuanjing.com.evil.test/v1", "custom"),
        ("https://api.puter.com/puterai/openai/v1", "puter"),
        ("https://api.puter.com/puterai/openai/v1/", "puter"),
        ("https://api.puter.com/puterai/openai/v1/chat/completions", "puter"),
        ("https://api.puter.com/puterai/openai/v1/models", "puter"),
        ("https://api.puter.com/puterai/openai/v1/responses", "puter"),
        ("https://api.puter.com/puterai/openai/v1/messages", "puter"),
        ("https://api.puter.com/puterai/openai", "puter"),
        ("https://api.puter.com/puterai/openai/v1beta/models/gemini-3.5-flash-lite:generateContent", "puter"),
        ("https://api.puter.com/puterai/anthropic", "puter"),
        ("https://api.puter.com/puterai/anthropic/", "puter"),
        ("https://api.puter.com/puterai/anthropic/v1", "puter"),
        ("https://api.puter.com/puterai/anthropic/v1/messages", "puter"),
        ("https://api.puter.com/", "custom"),
        ("https://api.puter.com/v1", "custom"),
        ("https://api.puter.com/v1/chat/completions", "custom"),
        ("https://api.puter.com/puterai", "custom"),
        ("https://api.puter.com/puterai/gemini", "custom"),
        ("https://api.puter.com/puterai/openai-compat/v1", "custom"),
        ("https://api.puter.com/puterai/anthropic-messages/v1/messages", "custom"),
        ("https://puter.com/", "custom"),
        ("https://puter.com/dashboard", "custom"),
        ("https://developer.puter.com/", "custom"),
        ("https://developer.puter.com/tutorials/use-openai-sdk-with-puter/", "custom"),
        ("https://developer.puter.com/ai/models/", "custom"),
        ("https://docs.puter.com/", "custom"),
        ("https://docs.puter.com/rate-limits-and-quotas/", "custom"),
        ("https://www.puter.com/", "custom"),
        ("https://www.api.puter.com/puterai/openai/v1", "custom"),
        ("https://api.puter.ai/puterai/openai/v1", "custom"),
        ("https://api.puter.com.evil.test/puterai/openai/v1", "custom"),
        ("https://api.modelverse.cn/v1", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1/", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1/chat/completions", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1/models", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1/responses", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1/response", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1/messages", "ucloud-modelverse"),
        ("https://api.modelverse.cn", "ucloud-modelverse"),
        ("https://api.modelverse.cn/", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1beta", "ucloud-modelverse"),
        ("https://api.modelverse.cn/v1beta/models/deepseek-v4.1-flash-1017:generateContent", "ucloud-modelverse"),
        ("https://api.umodelverse.ai/v1", "ucloud-modelverse"),
        ("https://api.umodelverse.ai/v1/chat/completions", "ucloud-modelverse"),
        ("https://api.umodelverse.ai/v1/models", "ucloud-modelverse"),
        ("https://api.umodelverse.ai/v1/responses", "ucloud-modelverse"),
        ("https://api.umodelverse.ai/v1/messages", "ucloud-modelverse"),
        ("https://api-cn-wlcb.modelverse.cn/v1", "ucloud-modelverse"),
        ("https://api-cn-wlcb.modelverse.cn/v1/chat/completions", "ucloud-modelverse"),
        ("https://api-cn-wlcb.modelverse.cn/v1/models", "ucloud-modelverse"),
        ("https://api-cn-sh2.modelverse.cn/v1", "ucloud-modelverse"),
        ("https://api-cn-sh2.modelverse.cn/v1/chat/completions", "ucloud-modelverse"),
        ("https://api-cn-sh2.modelverse.cn/v1/models", "ucloud-modelverse"),
        ("https://api-us-ca.umodelverse.ai/v1", "ucloud-modelverse"),
        ("https://api-us-ca.umodelverse.ai/v1/chat/completions", "ucloud-modelverse"),
        ("https://api-us-ca.umodelverse.ai/v1/models", "ucloud-modelverse"),
        ("https://api-sg.umodelverse.ai/v1", "ucloud-modelverse"),
        ("https://api-sg.umodelverse.ai/v1/chat/completions", "ucloud-modelverse"),
        ("https://api-sg.umodelverse.ai/v1/models", "ucloud-modelverse"),
        ("https://api-sg.umodelverse.ai/v1beta/models/glm-5.3:generateContent", "ucloud-modelverse"),
        ("https://api-ge-fra.umodelverse.ai/v1", "ucloud-modelverse"),
        ("https://api-ge-fra.umodelverse.ai/v1/chat/completions", "ucloud-modelverse"),
        ("https://api-ge-fra.umodelverse.ai/v1/models", "ucloud-modelverse"),
        ("https://api-ge-fra.umodelverse.ai/", "ucloud-modelverse"),
        ("https://deepseek.modelverse.cn/v1", "custom"),
        ("https://deepseek.modelverse.cn/v1/models", "custom"),
        ("https://deepseek.modelverse.cn/v1/chat/completions", "custom"),
        ("https://www.modelverse.cn/v1", "custom"),
        ("https://modelverse.cn/v1", "custom"),
        ("https://api.modelverse.com/v1", "custom"),
        ("https://api.umodelverse.com/v1", "custom"),
        ("https://umodelverse.ai/v1", "custom"),
        ("https://www.api.modelverse.cn/v1", "custom"),
        ("https://api.modelverse.ai/v1", "custom"),
        ("https://notapi.modelverse.cn/v1", "custom"),
        ("https://api.modelverse.cn.evil.test/v1", "custom"),
        ("https://api-cn-wlcb.modelverse.com/v1", "custom"),
        ("https://api-cn-wlcb.umodelverse.ai/v1", "custom"),
        ("https://astraflow.ucloud.cn/docs/modelverse/quick-start", "custom"),
        ("https://astraflow.ucloud.cn/modelverse/prices", "custom"),
        ("https://console.ucloud.cn/modelverse/experience/api-keys", "custom"),
        ("https://www.ucloud.cn/site/active/astraflow", "custom"),
        ("https://www.ucloud.cn/", "custom"),
        ("https://api.mosi.cn/v1", "moss"),
        ("https://api.mosi.cn/v1/", "moss"),
        ("https://api.mosi.cn/v1/chat/completions", "moss"),
        ("https://api.mosi.cn/v1/models", "moss"),
        ("https://api.mosi.cn/v1/responses", "moss"),
        ("https://api.mosi.cn/v1/messages", "moss"),
        ("https://api.mosi.cn", "moss"),
        ("https://api.mosi.cn/", "moss"),
        ("https://api.mosi.cn/v1beta/models/nex-n2.6:generateContent", "moss"),
        ("https://platform.mosi.cn/docs/models/nex", "custom"),
        ("https://platform.mosi.cn/docs/getting-started/quickstart", "custom"),
        ("https://platform.mosi.cn/app/api-keys", "custom"),
        ("https://platform.mosi.cn/v1/models", "custom"),
        ("https://www.moss.cn/", "custom"),
        ("https://moss.cn/", "custom"),
        ("https://mosi.cn/v1", "custom"),
        ("https://www.api.mosi.cn/v1", "custom"),
        ("https://api.mosi.com/v1", "custom"),
        ("https://api.mosi.cn.evil.test/v1", "custom"),
        ("https://minekuai.cn/v1", "minekuai"),
        ("https://minekuai.cn/v1/", "minekuai"),
        ("https://minekuai.cn/v1/chat/completions", "minekuai"),
        ("https://minekuai.cn/v1/models", "minekuai"),
        ("https://minekuai.cn/v1/responses", "minekuai"),
        ("https://minekuai.cn/v1/messages", "minekuai"),
        ("https://minekuai.cn", "minekuai"),
        ("https://minekuai.cn/", "minekuai"),
        ("https://minekuai.cn/api-docs", "minekuai"),
        ("https://minekuai.cn/api-keys", "minekuai"),
        ("https://minekuai.cn/llm", "minekuai"),
        ("https://minekuai.cn/legal/terms", "minekuai"),
        ("https://minekuai.cn/app/llm/models/public", "minekuai"),
        ("https://minekuai.cn/v1beta/models/deepseek-flash:generateContent", "minekuai"),
        ("https://www.minekuai.cn/v1", "custom"),
        ("https://api.minekuai.cn/v1", "custom"),
        ("https://api.minekuai.cn/v1/models", "custom"),
        ("https://minekuai.com/v1", "custom"),
        ("https://minekuai.cn.evil.test/v1", "custom"),
        ("https://api.radium.cloud/v1", "radium"),
        ("https://api.radium.cloud/v1/", "radium"),
        ("https://api.radium.cloud/v1/chat/completions", "radium"),
        ("https://api.radium.cloud/v1/models", "radium"),
        ("https://api.radium.cloud/v1/responses", "radium"),
        ("https://api.radium.cloud/v1/messages", "radium"),
        ("https://api.radium.cloud", "radium"),
        ("https://api.radium.cloud/", "radium"),
        ("https://api.radium.cloud/v1beta/models/hal-1.0:generateContent", "radium"),
        ("https://docs.radium.cloud/quickstart", "custom"),
        ("https://docs.radium.cloud/guides/provenance", "custom"),
        ("https://docs.radium.cloud/v1/models", "custom"),
        ("https://deploy.radium.cloud/keys", "custom"),
        ("https://deploy.radium.cloud/v1/models", "custom"),
        ("https://radium.cloud/", "custom"),
        ("https://radium.cloud/pricing", "custom"),
        ("https://radium.cloud/faq", "custom"),
        ("https://radium.cloud/legal/terms-of-service", "custom"),
        ("https://radium.cloud/v1/models", "custom"),
        ("https://www.radium.cloud/", "custom"),
        ("https://www.api.radium.cloud/v1", "custom"),
        ("https://api.radium.com/v1", "custom"),
        ("https://api.radium.ai/v1", "custom"),
        ("https://radium.ai/v1", "custom"),
        ("https://api.radium.cloud.evil.test/v1", "custom"),
        ("https://logfare.ai/v1", "logfare"),
        ("https://logfare.ai/v1/", "logfare"),
        ("https://logfare.ai/v1/chat/completions", "logfare"),
        ("https://logfare.ai/v1/models", "logfare"),
        ("https://logfare.ai/v1/responses", "logfare"),
        ("https://logfare.ai/v1/messages", "logfare"),
        ("https://logfare.ai", "logfare"),
        ("https://logfare.ai/", "logfare"),
        ("https://logfare.ai/docs", "logfare"),
        ("https://logfare.ai/register", "logfare"),
        ("https://logfare.ai/tos", "logfare"),
        ("https://logfare.ai/privacy", "logfare"),
        ("https://logfare.ai/models", "logfare"),
        ("https://logfare.ai/consent", "logfare"),
        ("https://logfare.ai/llms.txt", "logfare"),
        ("https://logfare.ai/v1beta/models/qwen-3.8-27b:generateContent", "logfare"),
        ("https://www.logfare.ai/v1", "custom"),
        ("https://api.logfare.ai/v1", "custom"),
        ("https://api.logfare.ai/v1/models", "custom"),
        ("https://logfare.com/v1", "custom"),
        ("https://logfare.com/v1/models", "custom"),
        ("https://logfare.ai.evil.test/v1", "custom"),
        ("https://synap402.com/v1", "synap"),
        ("https://synap402.com/v1/", "synap"),
        ("https://synap402.com/v1/chat/completions", "synap"),
        ("https://synap402.com/v1/models", "synap"),
        ("https://synap402.com/v1/responses", "synap"),
        ("https://synap402.com/v1/messages", "synap"),
        ("https://synap402.com", "synap"),
        ("https://synap402.com/", "synap"),
        ("https://synap402.com/docs", "synap"),
        ("https://synap402.com/account.html", "synap"),
        ("https://synap402.com/free.html", "synap"),
        ("https://synap402.com/pricing.html", "synap"),
        ("https://synap402.com/terms.html", "synap"),
        ("https://synap402.com/privacy.html", "synap"),
        ("https://synap402.com/llms.txt", "synap"),
        ("https://synap402.com/openapi.json", "synap"),
        ("https://synap402.com/guides/claude-code.html", "synap"),
        ("https://synap402.com/.well-known/x402", "synap"),
        ("https://synap402.com/v1beta/models/qwen3-coder-30b:generateContent", "synap"),
        ("https://synap.linkrra.com/v1", "synap"),
        ("https://synap.linkrra.com/v1/", "synap"),
        ("https://synap.linkrra.com/v1/chat/completions", "synap"),
        ("https://synap.linkrra.com/v1/models", "synap"),
        ("https://synap.linkrra.com/v1/responses", "synap"),
        ("https://synap.linkrra.com/v1/messages", "synap"),
        ("https://synap.linkrra.com", "synap"),
        ("https://synap.linkrra.com/", "synap"),
        ("https://synap.linkrra.com/docs", "synap"),
        ("https://synap.linkrra.com/v1beta/models/qwen3-coder-30b:generateContent", "synap"),
        ("https://www.synap402.com/v1", "custom"),
        ("https://www.synap402.com/v1/models", "custom"),
        ("https://api.synap402.com/v1", "custom"),
        ("https://api.synap402.com/v1/models", "custom"),
        ("https://synap.com/v1", "custom"),
        ("https://synap.com/v1/models", "custom"),
        ("https://synap.ai/v1", "custom"),
        ("https://linkrra.com/v1", "custom"),
        ("https://linkrra.com/v1/models", "custom"),
        ("https://www.synap.linkrra.com/v1", "custom"),
        ("https://pool.linkrra.com/v1", "custom"),
        ("https://synap402.com.evil.test/v1", "custom"),
        ("https://synap.linkrra.com.evil.test/v1", "custom"),
        ("https://www.flonno.com/v1", "flonno"),
        ("https://www.flonno.com/v1/", "flonno"),
        ("https://www.flonno.com/v1/chat/completions", "flonno"),
        ("https://www.flonno.com/v1/models", "flonno"),
        ("https://www.flonno.com/v1/responses", "flonno"),
        ("https://www.flonno.com/v1/messages", "flonno"),
        ("https://www.flonno.com", "flonno"),
        ("https://www.flonno.com/", "flonno"),
        ("https://www.flonno.com/docs", "flonno"),
        ("https://www.flonno.com/dashboard", "flonno"),
        ("https://www.flonno.com/dashboard/keys", "flonno"),
        ("https://www.flonno.com/sign-up", "flonno"),
        ("https://www.flonno.com/pricing", "flonno"),
        ("https://www.flonno.com/terms", "flonno"),
        ("https://www.flonno.com/privacy", "flonno"),
        ("https://www.flonno.com/legal", "flonno"),
        ("https://www.flonno.com/llms.txt", "flonno"),
        ("https://www.flonno.com/integrations/openapi.json", "flonno"),
        ("https://www.flonno.com/models/qwen3-8-flash-27b", "flonno"),
        ("https://www.flonno.com/coding-agents", "flonno"),
        ("https://www.flonno.com/status", "flonno"),
        ("https://www.flonno.com/v1beta/models/qwen3.8-27b:generateContent", "flonno"),
        ("https://flonno.com/v1", "flonno"),
        ("https://flonno.com/v1/", "flonno"),
        ("https://flonno.com/v1/chat/completions", "flonno"),
        ("https://flonno.com/v1/models", "flonno"),
        ("https://flonno.com/v1/responses", "flonno"),
        ("https://flonno.com/v1/messages", "flonno"),
        ("https://flonno.com", "flonno"),
        ("https://flonno.com/", "flonno"),
        ("https://flonno.com/docs", "flonno"),
        ("https://flonno.com/dashboard/keys", "flonno"),
        ("https://api.flonno.com/v1", "custom"),
        ("https://api.flonno.com/v1/models", "custom"),
        ("https://flonno.ai/v1", "custom"),
        ("https://flonno.ai/v1/models", "custom"),
        ("https://www.flonno.ai/v1", "custom"),
        ("https://flonno.io/v1", "custom"),
        ("https://www.flonno.com.evil.test/v1", "custom"),
        ("https://flonno.com.evil.test/v1", "custom"),
        ("https://capi.fumolab.ai/api/fusion/v1", "fumolab"),
        ("https://capi.fumolab.ai/api/fusion/v1/", "fumolab"),
        ("https://capi.fumolab.ai/api/fusion/v1/chat/completions", "fumolab"),
        ("https://capi.fumolab.ai/api/fusion/v1/models", "fumolab"),
        ("https://capi.fumolab.ai/api/fusion/v1/responses", "fumolab"),
        ("https://capi.fumolab.ai/api/fusion/v1/messages", "fumolab"),
        ("https://capi.fumolab.ai", "fumolab"),
        ("https://capi.fumolab.ai/", "fumolab"),
        ("https://capi.fumolab.ai/en/", "fumolab"),
        ("https://fumolab.ai/en/", "custom"),
        ("https://fumolab.ai/en/docs/getting-started/", "custom"),
        ("https://fumolab.ai/en/docs/api/", "custom"),
        ("https://fumolab.ai/en/dashboard/api-keys/", "custom"),
        ("https://fumolab.ai/en/register/", "custom"),
        ("https://www.fumolab.ai/en/", "custom"),
        ("https://www.fumolab.ai/", "custom"),
        ("https://api.fumolab.ai/api/fusion/v1", "custom"),
        ("https://api.fumolab.ai/api/fusion/v1/models", "custom"),
        ("https://api.fumolab.ai/v1", "custom"),
        ("https://capi.fumolab.ai.evil.test/api/fusion/v1", "custom"),
        ("https://capi.fumolab.ai.evil.test/v1", "custom"),
        ("https://api.platform.preferredai.jp/v1", "plamo"),
        ("https://api.platform.preferredai.jp/v1/", "plamo"),
        ("https://api.platform.preferredai.jp/v1/chat/completions", "plamo"),
        ("https://api.platform.preferredai.jp/v1/models", "plamo"),
        ("https://api.platform.preferredai.jp/v1/responses", "plamo"),
        ("https://api.platform.preferredai.jp", "plamo"),
        ("https://api.platform.preferredai.jp/", "plamo"),
        ("https://docs.plamo.preferredai.jp/en/api", "custom"),
        ("https://docs.plamo.preferredai.jp/ja/api", "custom"),
        ("https://plamo.preferredai.jp/api", "custom"),
        ("https://console.platform.preferredai.jp", "custom"),
        ("https://console.platform.preferredai.jp/", "custom"),
        ("https://platform.preferredai.jp/v1", "custom"),
        ("https://api.platform.preferredai.jp.evil.test/v1", "custom"),
        ("https://api.tokenlab.amd.com/v1", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/v1/", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/v1/chat/completions", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/v1/models", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/v1/messages", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/v1/responses", "amd-token-lab"),
        ("https://api.tokenlab.amd.com", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/", "amd-token-lab"),
        ("https://api.tokenlab.amd.com/messages", "amd-token-lab"),
        ("https://developer.amd.com.cn/radeon/api/v1", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/api/v1/chat/completions", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/api", "amd-token-factory"),
        ("https://developer.amd.com.cn/radeon/api/v1/messages", "amd-token-factory"),
        ("https://developer.amd.com.cn", "custom"),
        ("https://developer.amd.com.cn/", "custom"),
        ("https://developer.amd.com/ai-developer-program/", "custom"),
        ("https://developer.amd.com/radeon/api/v1", "custom"),
        ("https://notebooks.amd.com/tokenlab", "custom"),
        ("https://notebooks.amd.com/", "custom"),
        ("https://tokenlab.amd.com/v1", "custom"),
        ("https://api.tokenlab.amd.com.cn/v1", "custom"),
        ("https://api.tokenlab.amd.com.evil.test/v1", "custom"),
        ("https://api.telnyx.com/v2/ai/openai", "telnyx"),
        ("https://api.telnyx.com/v2/ai/openai/", "telnyx"),
        ("https://api.telnyx.com/v2/ai/openai/chat/completions", "telnyx"),
        ("https://api.telnyx.com/v2/ai/openai/models", "telnyx"),
        ("https://api.telnyx.com/v2/ai/openai/embeddings", "telnyx"),
        ("https://api.telnyx.com/v2/ai", "telnyx"),
        ("https://api.telnyx.com/v2/ai/", "telnyx"),
        ("https://api.telnyx.com", "custom"),
        ("https://api.telnyx.com/", "custom"),
        ("https://api.telnyx.com/v2", "custom"),
        ("https://api.telnyx.com/v2/messages", "custom"),
        ("https://developers.telnyx.com/docs/inference/getting-started", "custom"),
        ("https://portal.telnyx.com/", "custom"),
        ("https://telnyx.com/sign-up", "custom"),
        ("https://api.telnyx.com.evil.test/v2/ai/openai", "custom"),
        ("https://moma.cmecloud.cn/v1", "ecloud-moma"),
        ("https://moma.cmecloud.cn/v1/", "ecloud-moma"),
        ("https://moma.cmecloud.cn/v1/chat/completions", "ecloud-moma"),
        ("https://moma.cmecloud.cn/v1/models", "ecloud-moma"),
        ("https://moma.cmecloud.cn/v1/responses", "ecloud-moma"),
        ("https://moma.cmecloud.cn/v1/messages", "ecloud-moma"),
        ("https://moma.cmecloud.cn", "ecloud-moma"),
        ("https://moma.cmecloud.cn/", "ecloud-moma"),
        ("https://ecloud.10086.cn/", "custom"),
        ("https://ecloud.10086.cn/op-help-center/doc/article/92837", "custom"),
        ("https://cmecloud.cn/v1", "custom"),
        ("https://moma.cmecloud.cn.evil.test/v1", "custom"),
        ("https://api.cloud.mara.com/v1", "mara"),
        ("https://api.cloud.mara.com/v1/", "mara"),
        ("https://api.cloud.mara.com/v1/chat/completions", "mara"),
        ("https://api.cloud.mara.com/v1/models", "mara"),
        ("https://api.cloud.mara.com/v1/responses", "mara"),
        ("https://api.cloud.mara.com/v1/messages", "mara"),
        ("https://api.cloud.mara.com", "mara"),
        ("https://api.cloud.mara.com/", "mara"),
        ("https://api.cloud.mara.com/messages", "mara"),
        ("https://cloud.mara.com/plans", "mara"),
        ("https://cloud.mara.com/apis", "mara"),
        ("https://cloud.mara.com", "mara"),
        ("https://cloud.mara.com/", "mara"),
        ("https://api.sambanova.ai/v1", "sambanova"),
        ("https://api.sambanova.ai/v1/chat/completions", "sambanova"),
        ("https://api.sambanova.ai", "sambanova"),
        ("https://cloud.sambanova.ai/apis", "custom"),
        ("https://api.infercom.ai/v1", "infercom"),
        ("https://api.infercom.ai/v1/", "infercom"),
        ("https://api.infercom.ai/v1/chat/completions", "infercom"),
        ("https://api.infercom.ai/v1/models", "infercom"),
        ("https://api.infercom.ai/v1/responses", "infercom"),
        ("https://api.infercom.ai/v1/messages", "infercom"),
        ("https://api.infercom.ai", "infercom"),
        ("https://api.infercom.ai/", "infercom"),
        ("https://api.infercom.ai/messages", "infercom"),
        ("https://cloud.infercom.ai/apis", "custom"),
        ("https://cloud.infercom.ai/plans", "custom"),
        ("https://cloud.infercom.ai", "custom"),
        ("https://docs.infercom.ai/en/get-started/api-keys-urls", "custom"),
        ("https://infercom.ai/legal/", "custom"),
        ("https://www.infercom.ai/", "custom"),
        ("https://api.infercom.ai.evil.test/v1", "custom"),
        ("https://www.mara.com/legal/ai-policies", "custom"),
        ("https://mara.com/", "custom"),
        ("https://snova.ai/", "custom"),
        ("https://api.cloud.mara.com.evil.test/v1", "custom"),
        ("https://cloud.mara.com.evil.test/plans", "custom"),
        ("https://kyrune.com/api/v1", "kyrune"),
        ("https://kyrune.com/api/v1/", "kyrune"),
        ("https://kyrune.com/api/v1/chat/completions", "kyrune"),
        ("https://kyrune.com/api/v1/models", "kyrune"),
        ("https://kyrune.com/api", "kyrune"),
        ("https://kyrune.com/api/", "kyrune"),
        ("https://kyrune.com/", "custom"),
        ("https://kyrune.com/pricing", "custom"),
        ("https://kyrune.com/docs", "custom"),
        ("https://www.kyrune.com/api/v1", "custom"),
        ("https://kyrune.com.evil.test/api/v1", "custom"),
        ("https://chat.merkium.nl/api/v1", "merkium"),
        ("https://chat.merkium.nl/api/v1/", "merkium"),
        ("https://chat.merkium.nl/api/v1/chat/completions", "merkium"),
        ("https://chat.merkium.nl/api/v1/models", "merkium"),
        ("https://chat.merkium.nl/", "merkium"),
        ("https://www.merkium.nl/docs", "custom"),
        ("https://www.merkium.nl/docs/pricing", "custom"),
        ("https://merkium.nl/api/v1", "custom"),
        ("https://chat.merkium.nl.evil.test/api/v1", "custom"),
        ("https://api.packet.ai/v1", "packetai"),
        ("https://api.packet.ai/v1/", "packetai"),
        ("https://api.packet.ai/v1/chat/completions", "packetai"),
        ("https://api.packet.ai/v1/models", "packetai"),
        ("https://api.packet.ai/", "packetai"),
        ("https://dash.packet.ai/", "custom"),
        ("https://dash.packet.ai/docs/token-factory-quickstart", "custom"),
        ("https://packet.ai/token-factory-free", "custom"),
        ("https://packet.ai/terms", "custom"),
        ("https://www.packet.ai/", "custom"),
        ("https://api.packet.com/v1", "custom"),
        ("https://api.packet.ai.evil.test/v1", "custom"),
        ("https://api.baichuan-ai.com/v1", "baichuan"),
        ("https://api.baichuan-ai.com/v1/", "baichuan"),
        ("https://api.baichuan-ai.com/v1/chat/completions", "baichuan"),
        ("https://api.baichuan-ai.com/v1/models", "baichuan"),
        ("https://api.baichuan-ai.com/", "baichuan"),
        ("https://platform.baichuan-ai.com/", "custom"),
        ("https://platform.baichuan-ai.com/docs/api", "custom"),
        ("https://platform.baichuan-ai.com/prices", "custom"),
        ("https://www.baichuan-ai.com/", "custom"),
        ("https://api.baichuan-ai.com.evil.test/v1", "custom"),
        ("https://api.axforge.ai/v1", "axforge"),
        ("https://api.axforge.ai/v1/", "axforge"),
        ("https://api.axforge.ai/v1/chat/completions", "axforge"),
        ("https://api.axforge.ai/v1/models", "axforge"),
        ("https://api.axforge.ai/v1/public/models", "axforge"),
        ("https://api.axforge.ai/", "axforge"),
        ("https://axforge.ai/pricing/", "custom"),
        ("https://dev.axforge.ai/docs/quickstart/", "custom"),
        ("https://console.axforge.ai/keys", "custom"),
        ("https://catalog.axforge.ai/models/", "custom"),
        ("https://api.axforge.ai.evil.test/v1", "custom"),
        ("https://api.openference.com/v1", "openference"),
        ("https://api.openference.com/v1/", "openference"),
        ("https://api.openference.com/v1/chat/completions", "openference"),
        ("https://api.openference.com/v1/responses", "openference"),
        ("https://api.openference.com/v1/models", "openference"),
        ("https://api.openference.com/", "openference"),
        ("https://openference.com/pricing", "custom"),
        ("https://docs.openference.com/quickstart", "custom"),
        ("https://api.openference.com.evil.test/v1", "custom"),
        ("https://oai.aihorde.net/v1", "ai-horde"),
        ("https://oai.aihorde.net/v1/", "ai-horde"),
        ("https://oai.aihorde.net/v1/chat/completions", "ai-horde"),
        ("https://oai.aihorde.net/v1/models", "ai-horde"),
        ("https://oai.aihorde.net/", "ai-horde"),
        ("https://aihorde.net/", "custom"),
        ("https://aihorde.net/api/", "custom"),
        ("https://oai.aihorde.net.evil.test/v1", "custom"),
        ("https://api.ai.sakura.ad.jp/v1", "sakura-ai-engine"),
        ("https://api.ai.sakura.ad.jp/v1/", "sakura-ai-engine"),
        ("https://api.ai.sakura.ad.jp/v1/chat/completions", "sakura-ai-engine"),
        ("https://api.ai.sakura.ad.jp/v1/responses", "sakura-ai-engine"),
        ("https://api.ai.sakura.ad.jp/v1/models", "sakura-ai-engine"),
        ("https://api.ai.sakura.ad.jp/", "sakura-ai-engine"),
        ("https://ai.sakura.ad.jp/sakura-ai/ai-engine/", "custom"),
        ("https://manual.sakura.ad.jp/cloud/ai-engine/02-howto.html", "custom"),
        ("https://api.ai.sakura.ad.jp.evil.test/v1", "custom"),
        ("https://api.arena.ai/v1", "arena-api"),
        ("https://api.arena.ai/v1/", "arena-api"),
        ("https://api.arena.ai/v1/chat/completions", "arena-api"),
        ("https://api.arena.ai/v1/responses", "arena-api"),
        ("https://api.arena.ai/v1/messages", "arena-api"),
        ("https://api.arena.ai/v1/models", "arena-api"),
        ("https://api.arena.ai/", "arena-api"),
        ("https://platform.arena.ai/docs/api", "custom"),
        ("https://platform.arena.ai/dashboard/keys", "custom"),
        ("https://arena.ai/", "custom"),
        ("https://api.arena.ai.evil.test/v1", "custom"),
    ] {
        assert_eq!(infer_provider(url), expected, "{url}");
    }
}

#[test]
fn audited_hosted_provider_templates_build_chat_connections() {
    for (id, base, path, protocol, auth) in [
        ("blockrun", "https://blockrun.ai/api/v1", "/chat/completions", "openai-completions", "none"),
        ("sarvam", "https://api.sarvam.ai/v2", "/responses", "openai-responses", "required"),
        ("qianwen-ai", "https://maas.qianwenaiapi.com", "/compatible-mode/v1/chat/completions", "openai-completions", "required"),
        ("sakana-ai", "https://api.sakana.ai", "/v1/chat/completions", "openai-completions", "required"),
        ("google-vertex-express", "https://aiplatform.googleapis.com/v1/publishers/google", "/models/{model}:generateContent", "gemini-generate-content", "required"),
        ("esa-eve", "https://eve-chat.chat/api/v1", "/chat/completions", "openai-completions", "required"),
    ] {
        let template = list_providers().iter().find(|template| template.id == id).expect(id);
        let json = serde_json::to_value(template).unwrap();
        assert_eq!(json["base_url"], base, "{id}");
        assert_eq!(json["protocols"][protocol]["endpoint_path"], path, "{id}");
        assert_eq!(json["default_auth_requirement"].as_str().unwrap_or("required"), auth, "{id}");
    }
    let template = list_providers().iter().find(|template| template.id == "infomaniak-ai-services")
        .expect("Infomaniak template");
    let json = serde_json::to_value(template).unwrap();
    assert!(json["base_url"].is_null());
    assert_eq!(json["setup"]["base_url_placeholder"], "https://api.infomaniak.com/2/ai/<product_id>/openai/v1");
    assert!(json.get("default_auth_requirement").is_none());
    assert_eq!(infer_provider("https://api.infomaniak.com/2/ai/123/openai/v1"), template.id);
    assert_eq!(infer_provider("https://api.infomaniak.com/2/ai/123/openai/v1/chat/completions"), template.id);
    assert_eq!(infer_provider("https://api.infomaniak.com/2/ai/invalid/openai/v1"), "custom");
    assert_eq!(infer_provider("https://api.infomaniak.com.evil.test/2/ai/123/openai/v1"), "custom");
    assert_eq!(infer_provider("https://aiplatform.googleapis.com/v1/projects/demo/locations/us-central1"), "custom");
    assert_eq!(infer_provider("https://api.blockrun.ai/v1"), "custom");
    assert_eq!(infer_provider("https://blockrun.ai/api/v1/models"), "blockrun");
    assert_eq!(infer_provider("https://blockrun.ai.evil.test/api/v1"), "custom");

    let ovhcloud = list_providers().iter().find(|template| template.id == "ovhcloud").unwrap();
    assert_eq!(serde_json::to_value(ovhcloud).unwrap()["default_auth_requirement"], "optional");

    let mut provider = openrouter_provider("blockrun-free", "BlockRun Free");
    provider.provider = "blockrun".into();
    provider.base_url = "https://blockrun.ai/api/v1".into();
    provider.auth_requirement = AuthRequirement::Required;
    assert!(validate_provider_config(&provider).unwrap_err().contains("anonymous API"));
    provider.auth_requirement = AuthRequirement::None;
    provider.credential = None;
    assert!(validate_provider_config(&provider).is_ok());
}

#[test]
fn provider_endpoints_are_valid_and_only_reviewed_plans_share_urls() {
    let mut ids = BTreeSet::new();
    let mut endpoints = BTreeSet::new();
    for provider in list_providers() {
        assert!(
            ids.insert(provider.id),
            "duplicate provider id: {}",
            provider.id
        );
        let Some(default_base_url) = provider.default_base_url else {
            continue;
        };
        assert!(
            endpoints.insert((default_base_url, provider.default_protocol.clone()))
                || matches!(provider.id, "minimax-coding-plan" | "minimax-cn-coding-plan"),
            "duplicate provider endpoint: {default_base_url}"
        );
        assert!(
            !default_base_url.ends_with('/'),
            "provider default must not end with a slash: {default_base_url}"
        );
        let parsed = url::Url::parse(default_base_url).unwrap_or_else(|error| {
            panic!("invalid provider default {default_base_url}: {error}")
        });
        let expected_scheme = if provider.category == "local" {
            "http"
        } else {
            "https"
        };
        assert_eq!(parsed.scheme(), expected_scheme);
        let inferred = match provider.id {
            "minimax-coding-plan" => "minimax",
            "minimax-cn-coding-plan" => "minimax-cn",
            id => id,
        };
        assert_eq!(infer_provider(default_base_url), inferred);

        for endpoint in provider_additional_endpoints(provider.id) {
            assert_ne!(endpoint.protocol, provider.default_protocol);
            assert!(
                endpoints.insert((endpoint.base_url, endpoint.protocol.clone()))
                    || matches!(provider.id, "minimax-coding-plan" | "minimax-cn-coding-plan"),
                "duplicate provider endpoint: {}",
                endpoint.base_url
            );
            assert!(
                !endpoint.base_url.ends_with('/'),
                "provider endpoint must not end with a slash: {}",
                endpoint.base_url
            );
            let parsed = url::Url::parse(endpoint.base_url).unwrap_or_else(|error| {
                panic!("invalid provider endpoint {}: {error}", endpoint.base_url)
            });
            assert_eq!(parsed.scheme(), expected_scheme);
            assert_eq!(infer_provider(endpoint.base_url), inferred);
        }
    }

    assert!(list_providers().iter().all(|provider| matches!(
        provider.category,
        "official" | "gateway" | "local" | "custom"
    )));
    assert!(list_providers()
        .iter()
        .all(|provider| provider.id != "local" && provider.name != "Local endpoint"));
    let endpointless = list_providers()
        .iter()
        .filter(|provider| provider.default_base_url.is_none())
        .collect::<Vec<_>>();
    assert_eq!(endpointless.iter().map(|p| p.id).collect::<BTreeSet<_>>(),
        BTreeSet::from(["azure-openai", "amazon-bedrock", "amazon-bedrock-mantle", "cloudflare-workers-ai", "cucloud", "infomaniak-ai-services", "custom"]));
    let audited: Vec<Value> = serde_json::from_str(include_str!(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../data/audited-model-providers.json"
    )))
    .unwrap();
    for provider in audited {
        let id = provider["id"].as_str().expect("audited provider ID");
        assert!(ids.contains(id), "missing audited provider: {id}");
    }
    assert!(!list_providers().iter().any(|p| p.id == "github-models"));
    let openrouter = list_providers()
        .iter()
        .find(|provider| provider.id == "openrouter")
        .unwrap();
    let serialized = serde_json::to_value(openrouter).unwrap();
    assert_eq!(serialized["base_url"], "https://openrouter.ai/api/v1");
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/responses"
    );
    let google = list_providers()
        .iter()
        .find(|provider| provider.id == "google")
        .unwrap();
    let serialized = serde_json::to_value(google).unwrap();
    assert_eq!(
        google.default_protocol,
        ModelProtocol::GeminiInteractions
    );
    assert_eq!(
        serialized["base_url"],
        "https://generativelanguage.googleapis.com"
    );
    assert_eq!(
        serialized["protocols"]["gemini-generate-content"]["endpoint_path"],
        "/v1beta/models/{model}:generateContent"
    );
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1beta/openai/chat/completions"
    );

    for id in [
        "zai-coding-plan",
        "zhipuai-coding-plan",
        "alibaba-coding-plan-cn",
        "alibaba-coding-plan",
        "alibaba-token-plan-cn",
        "alibaba-token-plan",
        "xiaomi-token-plan-cn",
        "xiaomi-token-plan-sgp",
        "xiaomi-token-plan-ams",
        "kimi-for-coding",
        "minimax-coding-plan",
        "minimax-cn-coding-plan",
        "stepfun-step-plan",
        "stepfun-ai-step-plan",
        "tencent-coding-plan",
        "tencent-token-plan",
        "tencent-token-plan-global",
    ] {
        assert!(
            provider_additional_endpoints(id)
                .iter()
                .any(|endpoint| endpoint.protocol == ModelProtocol::AnthropicMessages),
            "{id} should include its Anthropic-compatible endpoint"
        );
    }
    for (id, count) in [
        ("zai-coding-plan", 2),
        ("zhipuai-coding-plan", 2),
        ("alibaba-coding-plan-cn", 1),
        ("alibaba-coding-plan", 1),
        ("alibaba-token-plan-cn", 1),
        ("alibaba-token-plan", 1),
        ("xiaomi-token-plan-cn", 2),
        ("xiaomi-token-plan-sgp", 2),
        ("xiaomi-token-plan-ams", 2),
        ("kimi-for-coding", 2),
        ("minimax-coding-plan", 1),
        ("minimax-cn-coding-plan", 1),
        ("stepfun-step-plan", 1),
        ("stepfun-ai-step-plan", 1),
        ("tencent-coding-plan", 1),
        ("tencent-token-plan", 2),
        ("tencent-token-plan-global", 2),
    ] {
        assert_eq!(provider_additional_endpoints(id).len(), count, "{id}");
        if count == 2 {
            assert!(
                provider_additional_endpoints(id)
                    .iter()
                    .any(|endpoint| endpoint.protocol == ModelProtocol::OpenaiResponses),
                "{id} should include Responses"
            );
        }
    }
    let alibaba_plan = list_providers()
        .iter()
        .find(|provider| provider.id == "alibaba-token-plan")
        .unwrap();
    let serialized = serde_json::to_value(alibaba_plan).unwrap();
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic"
    );
    assert_eq!(
        serialized["base_url"],
        "https://token-plan.ap-southeast-1.maas.aliyuncs.com"
    );
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/compatible-mode/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/apps/anthropic/v1/messages"
    );
    let scnet = list_providers()
        .iter()
        .find(|provider| provider.id == "scnet")
        .unwrap();
    let serialized = serde_json::to_value(scnet).unwrap();
    assert_eq!(scnet.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(serialized["base_url"], "https://api.scnet.cn");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/api/llm/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/api/llm/anthropic/v1/messages"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.scnet.cn/api/llm/anthropic"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    let oxion = list_providers()
        .iter()
        .find(|provider| provider.id == "oxion-ai")
        .unwrap();
    let serialized = serde_json::to_value(oxion).unwrap();
    assert_eq!(oxion.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(oxion.default_base_url, Some("https://oxionai.com/v1"));
    assert_eq!(serialized["base_url"], "https://oxionai.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://oxionai.com"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    let inferx = list_providers()
        .iter()
        .find(|provider| provider.id == "inferx")
        .unwrap();
    let serialized = serde_json::to_value(inferx).unwrap();
    assert_eq!(inferx.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(inferx.category, "gateway");
    assert_eq!(inferx.default_base_url, Some("https://model.inferx.net/v1"));
    assert_eq!(serialized["base_url"], "https://model.inferx.net/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("openai-responses").is_none());
    let blazerail = list_providers()
        .iter()
        .find(|provider| provider.id == "blazerail")
        .unwrap();
    let serialized = serde_json::to_value(blazerail).unwrap();
    assert_eq!(blazerail.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(blazerail.category, "gateway");
    assert_eq!(blazerail.default_base_url, Some("https://api.blazerail.com/v1"));
    assert_eq!(serialized["base_url"], "https://api.blazerail.com/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert_eq!(serialized["docs_url"], "https://www.blazerail.com/docs");
    assert_eq!(
        serialized["portal"]["url"],
        "https://www.blazerail.com/dashboard/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
    let larprouter = list_providers()
        .iter()
        .find(|provider| provider.id == "larprouter")
        .unwrap();
    let serialized = serde_json::to_value(larprouter).unwrap();
    assert_eq!(larprouter.name, "Lutheos");
    assert_eq!(larprouter.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(larprouter.category, "gateway");
    assert_eq!(larprouter.default_base_url, Some("https://lutheos.com/v1"));
    assert_eq!(serialized["base_url"], "https://lutheos.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://lutheos.com"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    let stark_relay = list_providers()
        .iter()
        .find(|provider| provider.id == "stark-relay")
        .unwrap();
    let serialized = serde_json::to_value(stark_relay).unwrap();
    assert_eq!(stark_relay.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(stark_relay.category, "gateway");
    assert_eq!(stark_relay.default_base_url, Some("https://starkrelay.bond/v1"));
    assert_eq!(serialized["base_url"], "https://starkrelay.bond");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://starkrelay.bond/v1"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "openai-responses"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://starkrelay.bond"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["protocol"],
        "anthropic-messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());

    let mango = list_providers()
        .iter()
        .find(|provider| provider.id == "mango-inference")
        .unwrap();
    let serialized = serde_json::to_value(mango).unwrap();
    assert_eq!(serialized["base_url"], "https://api.mangoboost.io");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    let amd = list_providers()
        .iter()
        .find(|provider| provider.id == "amd-token-factory")
        .unwrap();
    let serialized = serde_json::to_value(amd).unwrap();
    assert_eq!(serialized["base_url"], "https://developer.amd.com.cn");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/radeon/api/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/radeon/api/v1/messages"
    );
    let subq = list_providers()
        .iter()
        .find(|provider| provider.id == "subq")
        .unwrap();
    let serialized = serde_json::to_value(subq).unwrap();
    assert_eq!(serialized["base_url"], "https://api.subq.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/responses"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    let inworld = list_providers()
        .iter()
        .find(|provider| provider.id == "inworld")
        .unwrap();
    let serialized = serde_json::to_value(inworld).unwrap();
    assert_eq!(serialized["model_discovery_supported"], false);
    let decuff = list_providers()
        .iter()
        .find(|provider| provider.id == "decuff")
        .unwrap();
    let serialized = serde_json::to_value(decuff).unwrap();
    assert_eq!(decuff.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(decuff.category, "gateway");
    assert_eq!(decuff.default_base_url, Some("https://api.decuff.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.decuff.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.decuff.ai/v1"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "openai-responses"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://api.decuff.ai"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["protocol"],
        "anthropic-messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://decuff.ai/docs");
    assert_eq!(serialized["portal"]["url"], "https://decuff.ai/account");
    assert_eq!(serialized["portal"]["kind"], "console");
    let blablador = list_providers()
        .iter()
        .find(|provider| provider.id == "helmholtz-blablador")
        .unwrap();
    let serialized = serde_json::to_value(blablador).unwrap();
    assert_eq!(blablador.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(blablador.category, "gateway");
    assert_eq!(
        blablador.default_base_url,
        Some("https://api.blablador.fz-juelich.de/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.blablador.fz-juelich.de/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://sdlaml.pages.jsc.fz-juelich.de/ai/guides/blablador_api_access/"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://codebase.helmholtz.cloud/-/user_settings/personal_access_tokens"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let token360 = list_providers()
        .iter()
        .find(|provider| provider.id == "token360")
        .unwrap();
    let serialized = serde_json::to_value(token360).unwrap();
    assert_eq!(token360.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(token360.category, "gateway");
    assert_eq!(
        token360.default_base_url,
        Some("https://api.token360.ai/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.token360.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["protocols"]["gemini-generate-content"]["endpoint_path"],
        "/v1beta/models/{model}:generateContent"
    );
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.token360.ai/v1"
    );
    assert_eq!(serialized["additional_endpoints"][0]["protocol"], "openai-responses");
    assert_eq!(serialized["additional_endpoints"][1]["base_url"], "https://api.token360.ai");
    assert_eq!(serialized["additional_endpoints"][1]["protocol"], "anthropic-messages");
    assert_eq!(
        serialized["additional_endpoints"][2]["base_url"],
        "https://api.token360.ai/v1beta"
    );
    assert_eq!(
        serialized["additional_endpoints"][2]["protocol"],
        "gemini-generate-content"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://www.token360.ai/en-US/docs/api-reference/overview"
    );
    assert_eq!(serialized["portal"]["url"], "https://www.token360.ai/en-US");
    assert_eq!(serialized["portal"]["kind"], "console");

    let asi_cloud = list_providers()
        .iter()
        .find(|provider| provider.id == "asi-cloud")
        .unwrap();
    let serialized = serde_json::to_value(asi_cloud).unwrap();
    assert_eq!(asi_cloud.name, "ASI:Cloud");
    assert_eq!(asi_cloud.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(asi_cloud.category, "gateway");
    assert_eq!(
        asi_cloud.default_base_url,
        Some("https://inference.asicloud.cudos.org/v1")
    );
    assert_eq!(serialized["base_url"], "https://inference.asicloud.cudos.org/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.cudos.org/docs/asi-cloud/inference/quickstart"
    );
    assert_eq!(serialized["portal"]["url"], "https://asicloud.cudos.org/");
    assert_eq!(serialized["portal"]["kind"], "console");

    let nararouter = list_providers()
        .iter()
        .find(|provider| provider.id == "nararouter")
        .unwrap();
    let serialized = serde_json::to_value(nararouter).unwrap();
    assert_eq!(nararouter.name, "NaraRouter");
    assert_eq!(nararouter.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(nararouter.category, "gateway");
    assert_eq!(nararouter.default_base_url, Some("https://router.bynara.id/v1"));
    assert_eq!(serialized["base_url"], "https://router.bynara.id");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://router.bynara.id/v1"
    );
    assert_eq!(serialized["additional_endpoints"][0]["protocol"], "openai-responses");
    assert_eq!(serialized["additional_endpoints"][1]["base_url"], "https://router.bynara.id");
    assert_eq!(serialized["additional_endpoints"][1]["protocol"], "anthropic-messages");
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://router.bynara.id/docs");
    assert_eq!(serialized["portal"]["url"], "https://router.bynara.id/register");
    assert_eq!(serialized["portal"]["kind"], "console");

    let zro = list_providers()
        .iter()
        .find(|provider| provider.id == "zro")
        .unwrap();
    let serialized = serde_json::to_value(zro).unwrap();
    assert_eq!(zro.name, "Zro");
    assert_eq!(zro.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(zro.category, "gateway");
    assert_eq!(zro.default_base_url, Some("https://zro.moonmath.ai/v1"));
    assert_eq!(serialized["base_url"], "https://zro.moonmath.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://zro.moonmath.ai/v1"
    );
    assert_eq!(serialized["additional_endpoints"][0]["protocol"], "openai-responses");
    assert_eq!(serialized["additional_endpoints"][1]["base_url"], "https://zro.moonmath.ai");
    assert_eq!(serialized["additional_endpoints"][1]["protocol"], "anthropic-messages");
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://zro.moonmath.ai/docs/quickstart");
    assert_eq!(serialized["portal"]["url"], "https://zro.moonmath.ai/sign-in");
    assert_eq!(serialized["portal"]["kind"], "console");

    let llm7 = list_providers()
        .iter()
        .find(|provider| provider.id == "llm7")
        .unwrap();
    let serialized = serde_json::to_value(llm7).unwrap();
    assert_eq!(llm7.name, "LLM7.io");
    assert_eq!(llm7.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(llm7.category, "gateway");
    assert_eq!(llm7.default_base_url, Some("https://api.llm7.io/v1"));
    assert_eq!(serialized["base_url"], "https://api.llm7.io/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.llm7.io/api-reference/introduction"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://dash.llm7.io/#/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
    let edgeone_makers = list_providers()
        .iter()
        .find(|provider| provider.id == "edgeone-makers")
        .unwrap();
    let serialized = serde_json::to_value(edgeone_makers).unwrap();
    assert_eq!(edgeone_makers.name, "EdgeOne Makers Models");
    assert_eq!(edgeone_makers.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(edgeone_makers.category, "gateway");
    assert_eq!(
        edgeone_makers.default_base_url,
        Some("https://ai-gateway.edgeone.link/v1")
    );
    assert_eq!(serialized["base_url"], "https://ai-gateway.edgeone.link");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://ai-gateway.edgeone.link"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(
        serialized["additional_endpoints"].as_array().map(|endpoints| endpoints.len()),
        Some(1)
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://pages.edgeone.ai/document/makers-models-integration"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://console.tencentcloud.com/edgeone/makers"
    );
    assert_eq!(serialized["portal"]["kind"], "console");

    let xkiro = list_providers()
        .iter()
        .find(|provider| provider.id == "xkiro")
        .unwrap();
    let serialized = serde_json::to_value(xkiro).unwrap();
    assert_eq!(xkiro.name, "xKiro");
    assert_eq!(xkiro.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(xkiro.category, "gateway");
    assert_eq!(xkiro.default_base_url, Some("https://api.xkiro.com/v1"));
    assert_eq!(serialized["base_url"], "https://api.xkiro.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_some());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.xkiro.com"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(
        serialized["additional_endpoints"]
            .as_array()
            .map(|endpoints| endpoints.len()),
        Some(1)
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.xkiro.com/api/chat-completions/"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://xkiro.com/dashboard/api/keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let freeinference = list_providers()
        .iter()
        .find(|provider| provider.id == "freeinference")
        .unwrap();
    let serialized = serde_json::to_value(freeinference).unwrap();
    assert_eq!(freeinference.name, "FreeInference");
    assert_eq!(freeinference.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(freeinference.category, "gateway");
    assert_eq!(
        freeinference.default_base_url,
        Some("https://freeinference.org/v1")
    );
    assert_eq!(serialized["base_url"], "https://freeinference.org");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/anthropic/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://freeinference.org/v1"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "openai-responses"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://freeinference.org/anthropic"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://doc.freeinference.org/quickstart"
    );
    assert_eq!(serialized["portal"]["url"], "https://freeinference.org/signup");
    assert_eq!(serialized["portal"]["kind"], "console");

    let ifm = list_providers()
        .iter()
        .find(|provider| provider.id == "ifm")
        .unwrap();
    let serialized = serde_json::to_value(ifm).unwrap();
    assert_eq!(ifm.name, "IFM");
    assert_eq!(ifm.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(ifm.category, "official");
    assert_eq!(ifm.default_base_url, Some("https://api.ifm.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.ifm.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/responses"
    );
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.ifm.ai/v1"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "openai-responses"
    );
    assert_eq!(
        serialized["additional_endpoints"].as_array().map(|endpoints| endpoints.len()),
        Some(1)
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://docs.ifm.ai/docs/quickstart.md");
    assert_eq!(serialized["portal"]["url"], "https://platform.ifm.ai/api-keys");
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let exaone = list_providers()
        .iter()
        .find(|provider| provider.id == "exaone")
        .unwrap();
    let serialized = serde_json::to_value(exaone).unwrap();
    assert_eq!(exaone.name, "EXAONE API Platform");
    assert_eq!(exaone.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(exaone.category, "official");
    assert_eq!(exaone.default_base_url, Some("https://api.exaone.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.exaone.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.exaone.ai/en/docs/k-exaone-2.5"
    );
    assert_eq!(serialized["portal"]["url"], "https://id.exaone.ai/mypage");
    assert_eq!(serialized["portal"]["kind"], "console");

    let vllm_semantic_router = list_providers()
        .iter()
        .find(|provider| provider.id == "vllm-semantic-router")
        .unwrap();
    let serialized = serde_json::to_value(vllm_semantic_router).unwrap();
    assert_eq!(vllm_semantic_router.name, "vLLM Semantic Router");
    assert_eq!(
        vllm_semantic_router.default_protocol,
        ModelProtocol::OpenaiCompletions
    );
    assert_eq!(vllm_semantic_router.category, "gateway");
    assert_eq!(
        vllm_semantic_router.default_base_url,
        Some("https://app.vllm-sr.ai/v1")
    );
    assert_eq!(serialized["base_url"], "https://app.vllm-sr.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://app.vllm-sr.ai/docs");
    assert_eq!(serialized["portal"]["url"], "https://app.vllm-sr.ai");
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let fortytwo = list_providers()
        .iter()
        .find(|provider| provider.id == "fortytwo-engine")
        .unwrap();
    let serialized = serde_json::to_value(fortytwo).unwrap();
    assert_eq!(fortytwo.name, "Fortytwo Engine");
    assert_eq!(fortytwo.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(fortytwo.category, "gateway");
    assert_eq!(
        fortytwo.default_base_url,
        Some("https://api.fortytwo.network/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.fortytwo.network/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.fortytwo.network/docs/quickstart"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://platform.fortytwo.network/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let anyapi = list_providers()
        .iter()
        .find(|provider| provider.id == "anyapi")
        .unwrap();
    let serialized = serde_json::to_value(anyapi).unwrap();
    assert_eq!(anyapi.name, "AnyAPI");
    assert_eq!(anyapi.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(anyapi.category, "gateway");
    assert_eq!(anyapi.default_base_url, Some("https://api.anyapi.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.anyapi.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.anyapi.ai"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.anyapi.ai/get-started/quick-start"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://dash.anyapi.ai/?page=api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let inferbase = list_providers()
        .iter()
        .find(|provider| provider.id == "inferbase")
        .unwrap();
    let serialized = serde_json::to_value(inferbase).unwrap();
    assert_eq!(inferbase.name, "Inferbase");
    assert_eq!(inferbase.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(inferbase.category, "gateway");
    assert_eq!(
        inferbase.default_base_url,
        Some("https://api.inferbase.ai/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.inferbase.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.inferbase.ai/v1"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "openai-responses"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://api.inferbase.ai"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://inferbase.ai/docs/api");
    assert_eq!(serialized["portal"]["url"], "https://inferbase.ai/register");
    assert_eq!(serialized["portal"]["kind"], "console");

    let opentyphoon = list_providers()
        .iter()
        .find(|provider| provider.id == "opentyphoon")
        .unwrap();
    let serialized = serde_json::to_value(opentyphoon).unwrap();
    assert_eq!(opentyphoon.name, "OpenTyphoon");
    assert_eq!(opentyphoon.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(opentyphoon.category, "official");
    assert_eq!(
        opentyphoon.default_base_url,
        Some("https://api.opentyphoon.ai/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.opentyphoon.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.opentyphoon.ai/en/api-reference/"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://playground.opentyphoon.ai/api-key"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let regolo = list_providers()
        .iter()
        .find(|provider| provider.id == "regolo")
        .unwrap();
    let serialized = serde_json::to_value(regolo).unwrap();
    assert_eq!(regolo.name, "Regolo");
    assert_eq!(regolo.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(regolo.category, "gateway");
    assert_eq!(regolo.default_base_url, Some("https://api.regolo.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.regolo.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["additional_endpoints"]
        .as_array()
        .is_some_and(|endpoints| endpoints.is_empty()));
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.regolo.ai/getting-started/quick-start/"
    );
    assert_eq!(serialized["portal"]["url"], "https://dashboard.regolo.ai");
    assert_eq!(serialized["portal"]["kind"], "console");

    let itzi = list_providers()
        .iter()
        .find(|provider| provider.id == "itzi")
        .unwrap();
    let serialized = serde_json::to_value(itzi).unwrap();
    assert_eq!(itzi.name, "Itzi");
    assert_eq!(itzi.default_protocol, ModelProtocol::OpenaiResponses);
    assert_eq!(itzi.category, "gateway");
    assert_eq!(itzi.default_base_url, Some("https://itzi.app/v1"));
    assert_eq!(serialized["base_url"], "https://itzi.app");
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://itzi.app/v1"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "openai-completions"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://itzi.app"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://itzi.app/developers");
    assert_eq!(serialized["portal"]["url"], "https://itzi.app/app/api");
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let gonka_broker = list_providers()
        .iter()
        .find(|provider| provider.id == "gonka-broker")
        .unwrap();
    let serialized = serde_json::to_value(gonka_broker).unwrap();
    assert_eq!(gonka_broker.name, "Gonka Broker");
    assert_eq!(gonka_broker.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(gonka_broker.category, "gateway");
    assert_eq!(
        gonka_broker.default_base_url,
        Some("https://proxy.gonkabroker.com/v1")
    );
    assert_eq!(serialized["base_url"], "https://proxy.gonkabroker.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://proxy.gonkabroker.com"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.gonkabroker.com/reference/api-compatibility/"
    );
    assert_eq!(serialized["portal"]["url"], "https://app.gonkabroker.com");
    assert_eq!(serialized["portal"]["kind"], "console");

    let edenai = list_providers()
        .iter()
        .find(|provider| provider.id == "edenai")
        .unwrap();
    let serialized = serde_json::to_value(edenai).unwrap();
    assert_eq!(edenai.name, "Eden AI");
    assert_eq!(edenai.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(edenai.category, "gateway");
    assert_eq!(edenai.default_base_url, Some("https://api.edenai.run/v3"));
    assert_eq!(serialized["base_url"], "https://api.edenai.run/v3");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.edenai.run/v3"
    );
    assert_eq!(serialized["additional_endpoints"][0]["protocol"], "openai-responses");
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://api.edenai.run/v3"
    );
    assert_eq!(serialized["additional_endpoints"][1]["protocol"], "anthropic-messages");
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://www.edenai.co/docs/v3/llms/chat-completions"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://app.edenai.run/settings/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let nodecode = list_providers()
        .iter()
        .find(|provider| provider.id == "nodecode")
        .unwrap();
    let serialized = serde_json::to_value(nodecode).unwrap();
    assert_eq!(nodecode.name, "Nodecode");
    assert_eq!(nodecode.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(nodecode.category, "gateway");
    assert_eq!(nodecode.default_base_url, Some("https://api.nodecode.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.nodecode.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.nodecode.ai/v1"
    );
    assert_eq!(serialized["additional_endpoints"][0]["protocol"], "openai-responses");
    assert_eq!(serialized["additional_endpoints"][1]["base_url"], "https://api.nodecode.ai");
    assert_eq!(serialized["additional_endpoints"][1]["protocol"], "anthropic-messages");
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://nodecode.ai/docs/models");
    assert_eq!(serialized["portal"]["url"], "https://nodecode.ai/account/keys");
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let optracloud = list_providers()
        .iter()
        .find(|provider| provider.id == "optracloud")
        .unwrap();
    let serialized = serde_json::to_value(optracloud).unwrap();
    assert_eq!(optracloud.name, "OptraCloud");
    assert_eq!(optracloud.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(optracloud.category, "gateway");
    assert_eq!(
        optracloud.default_base_url,
        Some("https://api.optracloud.com/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.optracloud.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.optracloud.com"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(
        serialized["additional_endpoints"].as_array().map(|endpoints| endpoints.len()),
        Some(1)
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://optracloud.com/docs.html");
    assert_eq!(
        serialized["portal"]["url"],
        "https://optracloud.com/portal/apikeys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");

    let sailresearch = list_providers()
        .iter()
        .find(|provider| provider.id == "sailresearch")
        .unwrap();
    let serialized = serde_json::to_value(sailresearch).unwrap();
    assert_eq!(sailresearch.name, "Sail Research");
    assert_eq!(sailresearch.default_protocol, ModelProtocol::OpenaiCompletions);
    assert_eq!(sailresearch.category, "gateway");
    assert_eq!(
        sailresearch.default_base_url,
        Some("https://api.sailresearch.com/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.sailresearch.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.sailresearch.com/v1"
    );
    assert_eq!(serialized["additional_endpoints"][0]["protocol"], "openai-responses");
    assert_eq!(
        serialized["additional_endpoints"][1]["base_url"],
        "https://api.sailresearch.com"
    );
    assert_eq!(
        serialized["additional_endpoints"][1]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.sailresearch.com/quickstart"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://app.sailresearch.com/sign-up"
    );
    assert_eq!(serialized["portal"]["kind"], "console");

    for id in ["poe", "huggingface", "nebius", "requesty"] {
        assert_eq!(
            list_providers()
                .iter()
                .find(|provider| provider.id == id)
                .map(|provider| &provider.default_protocol),
            Some(&ModelProtocol::OpenaiResponses),
            "{id} should start with its documented Responses API"
        );
    }
    for id in [
        "novita-ai",
        "qiniu-ai",
        "nvidia",
        "digitalocean",
        "moonshotai",
        "zai",
        "modelscope",
        "scaleway",
        "baseten",
        "wandb",
    ] {
        assert_eq!(
            list_providers()
                .iter()
                .find(|provider| provider.id == id)
                .map(|provider| &provider.default_protocol),
            Some(&ModelProtocol::OpenaiCompletions),
            "{id} should start with its documented Chat Completions API"
        );
    }
}

fn anthropic_profile() -> ModelProfile {
    ModelProfile {
        id: "team-anthropic".into(),
        provider_id: None,
        name: "Team Anthropic".into(),
        provider: "custom".into(),
        model_vendor: Some("anthropic".into()),
        native_ids: Default::default(),
        protocol: ModelProtocol::AnthropicMessages,
        base_url: "https://gateway.example.test/anthropic".into(),
        endpoint_path: String::new(),
        model: "claude-sonnet-custom".into(),
        env_key: None,
        context_window: Some(200_000),
        max_output_tokens: Some(16_384),
        reasoning: Some(true),
    }
}

fn responses_profile() -> ModelProfile {
    ModelProfile {
        id: "team-openai".into(),
        provider_id: None,
        name: "Team OpenAI".into(),
        provider: "custom".into(),
        model_vendor: Some("openai".into()),
        native_ids: Default::default(),
        protocol: ModelProtocol::OpenaiResponses,
        base_url: "https://gateway.example.test/v1".into(),
        endpoint_path: String::new(),
        model: "gpt-custom".into(),
        env_key: None,
        context_window: Some(128_000),
        max_output_tokens: Some(16_000),
        reasoning: Some(true),
    }
}

#[test]
fn provider_metadata_reports_a_saved_revision_without_reading_its_secret() {
    let _home = TestHome::new("provider-presence-only");
    let mut profile = responses_profile();
    profile.provider_id = Some("presence-provider".into());
    save_profile(profile.clone(), Some("fixture-provider-key".into())).unwrap();

    let read_failure = set_test_credential_read_error();
    assert!(read_credential_checked(&profile.id).is_err());
    assert!(list_provider_instances().iter().any(|view| {
        view.provider.id == "presence-provider" && view.credential_saved
    }));
    assert!(list_profiles().iter().any(|view| {
        view.profile.id == profile.id && view.credential_saved
    }));
    drop(read_failure);
    assert_eq!(
        read_credential_checked(&profile.id).unwrap().as_deref(),
        Some(b"fixture-provider-key".as_slice())
    );
}

fn pi_profile(id: &str, model: &str, name: &str) -> ModelProfile {
    let mut profile = responses_profile();
    profile.id = id.into();
    profile.model = model.into();
    profile.name = name.into();
    profile.provider_id = Some("openrouter-provider".into());
    profile.native_ids.insert("pi".into(), "openrouter".into());
    profile
}

fn openrouter_provider(id: &str, name: &str) -> ModelProviderConfig {
    ModelProviderConfig {
        id: id.into(),
        name: name.into(),
        provider: "openrouter".into(),
        base_url: "https://openrouter.ai/api/v1".into(),
        model_catalog_url: None,
        portal_url: None,
        protocols: BTreeMap::from([(ModelProtocol::OpenaiResponses, protocol("/responses"))]),
        auth_requirement: crate::domain::types::AuthRequirement::Optional,
        credential: None,
    }
}

#[cfg(unix)]
#[test]
fn opencode_agent_store_delivery_updates_model_and_private_agent_store() {
    use std::os::unix::fs::PermissionsExt;

    let _home = TestHome::new("opencode-agent-store");
    let mut provider = openrouter_provider("max-ai", "Max AI");
    provider.auth_requirement = AuthRequirement::Required;
    let mut profile = responses_profile();
    profile.id = "max-ai-model".into();
    profile.provider_id = Some(provider.id.clone());
    profile.provider = provider.provider.clone();
    profile.base_url = provider.base_url.clone();
    profile.endpoint_path = "/responses".into();
    save_provider_bundle(
        provider.clone(),
        BTreeMap::from([(profile.id.clone(), profile.clone())]),
    )
    .unwrap();
    test_set_profile_credential(&profile.id, "opencode-private-secret").unwrap();
    mutate_settings(|settings| {
        let mut selection = settings.model_selection("opencode");
        selection.default_delivery = ApiKeyDelivery::Auto;
        settings.set_model_selection("opencode", selection);
    })
    .unwrap();

    apply_profile("opencode", &profile.id).unwrap();

    let model_config =
        fs::read_to_string(home().join(".config/opencode/opencode.json")).unwrap();
    let native_id = adapters::native_provider_id("opencode", &profile);
    assert!(model_config.contains(&native_id));
    assert!(!model_config.contains("opencode-private-secret"));
    let auth_path = home().join(".local/share/opencode/auth.json");
    let auth: Value = serde_json::from_str(&fs::read_to_string(&auth_path).unwrap()).unwrap();
    assert_eq!(auth[&native_id]["type"], "api");
    assert_eq!(auth[&native_id]["key"], "opencode-private-secret");
    assert_eq!(
        fs::metadata(auth_path).unwrap().permissions().mode() & 0o777,
        0o600
    );

    let backups = home().join(".arca/backups");
    if backups.exists() {
        for entry in fs::read_dir(backups).unwrap().flatten() {
            if entry.path().is_file() {
                assert!(!fs::read_to_string(entry.path())
                    .unwrap_or_default()
                    .contains("opencode-private-secret"));
            }
        }
    }
}

#[test]
#[cfg(unix)]
fn opencode_plaintext_delivery_uses_the_provider_revision() {
    use crate::domain::assets::{
        ApiKeyDelivery, ModelAgentSelection, ModelConsumptionRecord, ModelCredentialPolicy,
    };
    use std::os::unix::fs::PermissionsExt;

    let _home = TestHome::new("provider-owned-credential");
    let mut provider = openrouter_provider("provider-owned", "Provider Owned");
    provider.auth_requirement = AuthRequirement::Required;
    let mut profile = responses_profile();
    profile.id = "provider-owned-model".into();
    profile.provider_id = Some(provider.id.clone());
    profile.provider = provider.provider.clone();
    profile.base_url = provider.base_url.clone();
    profile.endpoint_path = "/responses".into();
    save_provider_bundle(
        provider.clone(),
        BTreeMap::from([(profile.id.clone(), profile.clone())]),
    )
    .unwrap();
    test_set_profile_credential(&profile.id, "provider-owned-secret").unwrap();
    mutate_settings(|settings| {
        settings.set_model_selection(
            "opencode",
            ModelAgentSelection {
                profiles: BTreeMap::from([(
                    profile.id.clone(),
                    ModelConsumptionRecord {
                        profile_id: profile.id.clone(),
                        enabled: true,
                        credential: ModelCredentialPolicy {
                            delivery: ApiKeyDelivery::Plaintext,
                            ..Default::default()
                        },
                        last_selected_at: None,
                    },
                )]),
                active_profile_id: Some(profile.id.clone()),
                ..Default::default()
            },
        );
    })
    .unwrap();

    apply_profile("opencode", &profile.id).unwrap();

    let model_path = home().join(".config/opencode/opencode.json");
    let model_config = fs::read_to_string(&model_path).unwrap();
    assert!(model_config.contains("provider-owned-secret"));
    assert_eq!(
        fs::metadata(model_path).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(!home().join(".local/share/opencode/auth.json").exists());
}

#[test]
fn required_provider_without_a_credential_blocks_agent_configuration() {
    let _home = TestHome::new("required-missing-key");
    let mut provider = openrouter_provider("missing-provider", "Missing Provider");
    provider.auth_requirement = AuthRequirement::Required;
    let mut profile = responses_profile();
    profile.id = "missing-key-model".into();
    profile.provider_id = Some(provider.id.clone());
    profile.provider = provider.provider.clone();
    profile.base_url = provider.base_url.clone();
    profile.endpoint_path = "/responses".into();
    save_provider_bundle(
        provider,
        BTreeMap::from([(profile.id.clone(), profile.clone())]),
    )
    .unwrap();

    let error = apply_profile("codex", &profile.id).unwrap_err();
    assert!(error.starts_with("credential_missing:"));
    assert!(!home().join(".codex/config.toml").exists());
}

#[test]
fn provider_models_share_a_credential_revision_and_deletion_preserves_it() {
    let _home = TestHome::new("model-provider-shared-revision");
    let provider_id = "team-provider";
    let mut first = responses_profile();
    first.provider_id = Some(provider_id.into());
    let mut second = anthropic_profile();
    second.provider_id = Some(provider_id.into());

    save_profile(first.clone(), Some("shared-secret".into())).unwrap();
    save_profile(second.clone(), None).unwrap();
    let settings = load_settings();
    let reference = profile_credential_ref(&settings, &first.id).unwrap().clone();
    assert_eq!(
        profile_credential_ref(&settings, &second.id),
        Some(&reference)
    );
    assert_eq!(reference.store_id, "keychain");

    delete_profile(&first.id).unwrap();
    assert_eq!(
        read_credential_checked(&second.id).unwrap().as_deref(),
        Some(b"shared-secret".as_slice())
    );
    delete_profile(&second.id).unwrap();
    delete_provider(provider_id).unwrap();
    let settings = load_settings();
    assert!(!settings.model_providers.unwrap_or_default().contains_key(provider_id));
    assert_eq!(
        credential_store::read(&credential_store::keychain_store(), &reference)
            .unwrap()
            .as_slice(),
        b"shared-secret"
    );
}

#[test]
fn provider_credential_reveal_is_scoped_to_configured_providers() {
    let _home = TestHome::new("model-provider-credential-reveal");
    let mut provider = openrouter_provider("team-provider", "Team Provider");
    let store = credential_store::keychain_store();
    provider.credential = Some(credential_service::create_revision(
        &store,
        &Uuid::new_v4().to_string(),
        &provider.id,
        &provider.name,
        b"saved-test-value",
    ).unwrap());
    let unmanaged = credential_service::create_revision(
        &store,
        &Uuid::new_v4().to_string(),
        "unmanaged-provider",
        "Unmanaged Provider",
        b"unmanaged-test-value",
    ).unwrap();
    save_provider_bundle(provider.clone(), BTreeMap::new()).unwrap();

    assert_eq!(
        reveal_provider_credential(&provider.id).unwrap(),
        "saved-test-value"
    );
    assert_eq!(
        credential_store::read(&store, &unmanaged).unwrap().as_slice(),
        b"unmanaged-test-value"
    );
    let error = reveal_provider_credential("unmanaged-provider").unwrap_err();
    assert!(error.starts_with("model_provider_not_found:"), "{error}");

    let provider_id = provider.id.clone();
    provider.credential = None;
    save_provider_bundle(provider, BTreeMap::new()).unwrap();
    let missing = reveal_provider_credential(&provider_id).unwrap_err();
    assert!(missing.starts_with("model_provider_credential_missing:"), "{missing}");
}

#[test]
fn one_provider_rejects_duplicate_model_ids() {
    let provider = ModelProviderConfig {
        id: "team-provider".into(),
        name: "Team Provider".into(),
        provider: "custom".into(),
        base_url: "https://gateway.example.test".into(),
        model_catalog_url: None,
        portal_url: None,
        protocols: BTreeMap::from([(
            ModelProtocol::OpenaiResponses,
            protocol("/v1/responses"),
        )]),
        auth_requirement: crate::domain::types::AuthRequirement::Optional,
        credential: None,
    };
    let mut existing = responses_profile();
    existing.provider_id = Some(provider.id.clone());
    let settings = crate::settings::Settings {
        version: Some(3),
        model_providers: Some(BTreeMap::from([(provider.id.clone(), provider)])),
        model_profiles: Some(BTreeMap::from([(existing.id.clone(), existing.clone())])),
        ..Default::default()
    };
    let mut duplicate = existing;
    duplicate.id.clear();
    duplicate.name = "Another Display Name".into();

    let error = prepare_profile_draft(&settings, None, duplicate).unwrap_err();
    assert!(error.starts_with("asset_identity_conflict:"), "{error}");
}

#[test]
fn ordinary_profile_edit_can_switch_provider_relationships() {
    let _home = TestHome::new("model-switch-provider");
    let first_provider = ModelProviderConfig {
        id: "first-provider".into(),
        name: "First Provider".into(),
        provider: "custom".into(),
        base_url: "https://first.example.test".into(),
        model_catalog_url: None,
        portal_url: None,
        protocols: BTreeMap::from([(
            ModelProtocol::OpenaiResponses,
            protocol("/v1/responses"),
        )]),
        auth_requirement: crate::domain::types::AuthRequirement::Optional,
        credential: None,
    };
    let second_provider = ModelProviderConfig {
        id: "second-provider".into(),
        name: "Second Provider".into(),
        provider: "openrouter".into(),
        base_url: "https://second.example.test".into(),
        model_catalog_url: None,
        portal_url: None,
        protocols: BTreeMap::from([(
            ModelProtocol::OpenaiResponses,
            protocol("/v1/responses"),
        )]),
        auth_requirement: crate::domain::types::AuthRequirement::Optional,
        credential: None,
    };
    save_provider_bundle(first_provider.clone(), BTreeMap::new()).unwrap();
    save_provider_bundle(second_provider.clone(), BTreeMap::new()).unwrap();
    let mut profile = responses_profile();
    profile.provider_id = Some(first_provider.id.clone());
    save_profile(profile.clone(), None).unwrap();

    profile.provider_id = Some(second_provider.id.clone());
    let profile_id = profile.id.clone();
    let switched = prepare_profile_draft(&load_settings(), Some(&profile_id), profile).unwrap();
    assert_eq!(
        switched.provider_id.as_deref(),
        Some(second_provider.id.as_str())
    );
    assert_eq!(switched.provider, second_provider.provider);
    assert_eq!(switched.base_url, second_provider.base_url);
    assert_eq!(
        switched.endpoint_path,
        second_provider.protocols[&ModelProtocol::OpenaiResponses].endpoint_path
    );
    assert!(switched.env_key.is_none());
}

#[test]
fn public_model_writer_waits_for_the_settings_filesystem_lock() {
    let _home = TestHome::new("model-public-writer-lock");
    let settings_guard = acquire_settings_lock(&settings_file()).unwrap();
    let profile = responses_profile();
    let (started_tx, started_rx) = mpsc::channel();
    let (done_tx, done_rx) = mpsc::channel();

    let writer = thread::spawn(move || {
        started_tx.send(()).unwrap();
        let result = save_profile(profile, None);
        done_tx.send(result).unwrap();
    });
    started_rx.recv_timeout(Duration::from_secs(1)).unwrap();
    assert!(
        done_rx.recv_timeout(Duration::from_millis(150)).is_err(),
        "public Model writer bypassed the settings filesystem lock"
    );

    drop(settings_guard);
    let result = done_rx.recv_timeout(Duration::from_secs(2)).unwrap();
    assert!(result.is_ok(), "{result:?}");
    writer.join().unwrap();
    assert!(list_profiles()
        .iter()
        .any(|profile| profile.profile.id == "team-openai"));
}

#[test]
fn profile_metadata_never_serializes_a_credential() {
    let profile = responses_profile();
    let json = serde_json::to_string(&profile).unwrap();
    assert!(!json.contains("credential"));
    assert!(!json.contains("api_key"));
}

#[test]
fn ordinary_profile_creation_cannot_inject_an_agent_native_identity() {
    let settings = crate::settings::Settings::default();
    let mut draft = responses_profile();
    draft.id.clear();
    draft
        .native_ids
        .insert("goose".into(), "../../unexpected".into());

    let error = prepare_profile_draft(&settings, None, draft).unwrap_err();

    assert_eq!(
        error,
        "invalid_asset: Agent-native identities require explicit adoption"
    );
}

#[test]
fn ordinary_profile_edit_preserves_the_adopted_native_identity() {
    let mut settings = crate::settings::Settings::default();
    let mut adopted = responses_profile();
    adopted
        .native_ids
        .insert("codex".into(), "legacy-provider".into());
    settings
        .model_profiles
        .get_or_insert_default()
        .insert(adopted.id.clone(), adopted.clone());
    let mut edited = adopted.clone();
    edited.model = "gpt-custom-new".into();
    edited
        .native_ids
        .insert("codex".into(), "redirected-provider".into());

    let prepared = prepare_profile_draft(&settings, Some(&adopted.id), edited).unwrap();

    assert_eq!(prepared.native_ids, adopted.native_ids);
    assert_eq!(prepared.model, "gpt-custom-new");
}

#[test]
fn empty_test_home_has_no_installed_models() {
    let _home = TestHome::new("model-empty-installation-probes");
    let installed = list_agents()
        .into_iter()
        .filter(|agent| agent.installed)
        .map(|agent| agent.id)
        .collect::<Vec<_>>();
    assert!(
        installed.is_empty(),
        "isolated Model probes inherited system installations: {installed:?}"
    );
}

#[test]
fn system_model_app_probes_use_the_test_root() {
    let home = TestHome::new("model-system-app-probes");
    let fixture = "/Applications/Arca Model Probe Fixture.app";
    assert!(!agent_installed(&[], &[], &[fixture]));
    fs::create_dir_all(crate::paths::system_probe_path(fixture)).unwrap();
    assert!(agent_installed(&[], &[], &[fixture]));

    fs::create_dir_all(crate::paths::system_probe_path("/Applications/ZCode.app")).unwrap();
    assert!(
        list_agents()
            .into_iter()
            .find(|agent| agent.id == "zcode")
            .unwrap()
            .installed
    );

    fs::create_dir_all(home.home.join("Applications/Fixture.app")).unwrap();
    assert!(agent_installed(&[], &[], &["~/Applications/Fixture.app"]));
}

#[test]
fn system_model_command_probes_use_the_test_root() {
    let home = TestHome::new("model-system-command-probes");
    let name = "arca-model-probe-fixture";
    assert!(!command_exists(&[name]));
    for directory in ["/opt/homebrew/bin", "/usr/local/bin"] {
        let path = crate::paths::system_probe_path(directory).join(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, "fixture metadata only").unwrap();
        assert!(command_exists(&[name]), "{directory}");
        let absolute = format!("{directory}/{name}");
        assert!(command_exists(&[&absolute]), "{absolute}");
        fs::remove_file(path).unwrap();
    }
    fs::write(home.home.join("bin/path-model-probe-fixture"), "fixture metadata only").unwrap();
    assert!(command_exists(&["path-model-probe-fixture"]));
}

#[test]
fn detects_agent_from_existing_config_without_shell_path() {
    let th = TestHome::new("model-agent-detect");
    fs::create_dir_all(th.home.join(".pi/agent")).unwrap();
    assert!(agent_installed(&[], &[".pi/agent"], &[]));
}

#[test]
fn editing_profile_metadata_preserves_desired_assignments() {
    let _th = TestHome::new("model-profile-edit");
    let profile = responses_profile();
    save_profile(profile.clone(), None).unwrap();
    mutate_settings(|settings| {
        settings
            .model_assignments
            .get_or_insert_with(BTreeMap::new)
            .insert("codex".into(), profile.id.clone());
    })
    .unwrap();

    let mut changed = profile;
    changed.model = "gpt-custom-new".into();
    save_profile(changed, None).unwrap();

    assert_eq!(
        load_settings()
            .model_assignments
            .unwrap_or_default()
            .get("codex")
            .map(String::as_str),
        Some("team-openai")
    );
}

#[test]
fn clearing_pi_does_not_create_a_missing_counterpart_file() {
    let th = TestHome::new("model-pi-clear-one-file");
    let models_path = th.home.join(".pi/agent/models.json");
    let settings_path = th.home.join(".pi/agent/settings.json");
    fs::create_dir_all(models_path.parent().unwrap()).unwrap();
    fs::write(
        &models_path,
        r#"{"providers":{"openrouter":{"baseUrl":"https://gateway.example.test/v1","api":"openai-responses","models":[{"id":"gpt-custom","name":"Team OpenAI"}]}}}"#,
    )
    .unwrap();

    clear_pi(
        &models_path,
        &settings_path,
        &pi_profile("team-openai", "gpt-custom", "Team OpenAI"),
        true,
    )
    .unwrap();

    assert!(models_path.exists());
    let models: Value =
        serde_json::from_str(&fs::read_to_string(&models_path).unwrap()).unwrap();
    assert!(models["providers"].as_object().unwrap().is_empty());
    assert!(!settings_path.exists());
}

#[test]
fn clearing_all_pi_models_removes_managed_and_external_entries() {
    let th = TestHome::new("model-pi-clear-all");
    let models_path = th.home.join(".pi/agent/models.json");
    let settings_path = th.home.join(".pi/agent/settings.json");
    fs::create_dir_all(models_path.parent().unwrap()).unwrap();
    fs::write(
        &models_path,
        r#"{
  "keep": { "theme": "dark" },
  "providers": {
    "arca-owned": { "models": [{ "id": "owned" }] },
    "manual": { "models": [{ "id": "external" }] }
  }
}"#,
    )
    .unwrap();
    fs::write(
        &settings_path,
        r#"{"theme":"dark","defaultProvider":"manual","defaultModel":"external"}"#,
    )
    .unwrap();

    clear_all_configured_models("pi").unwrap();

    let models: Value =
        serde_json::from_str(&fs::read_to_string(models_path).unwrap()).unwrap();
    let settings: Value =
        serde_json::from_str(&fs::read_to_string(settings_path).unwrap()).unwrap();
    assert_eq!(models["providers"], serde_json::json!({}));
    assert_eq!(models["keep"]["theme"], "dark");
    assert!(settings.get("defaultProvider").is_none());
    assert!(settings.get("defaultModel").is_none());
    assert_eq!(settings["theme"], "dark");
    assert!(!agent_has_configured_models("pi").unwrap());
}

#[test]
fn claude_patch_preserves_jsonc_and_unrelated_settings() {
    let th = TestHome::new("model-claude");
    let path = th.home.join(".claude/settings.json");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        r#"{
  // keep this comment
  "permissions": { "allow": ["Bash(git:*)"] },
  "model": "old",
  "env": {
    "KEEP_ME": "yes",
    "ANTHROPIC_AUTH_TOKEN": "old-secret"
  }
}"#,
    )
    .unwrap();

    let (_, content) = prepare_claude(&path, &anthropic_profile(), true).unwrap();
    assert!(content.contains("keep this comment"));
    assert!(content.contains("KEEP_ME"));
    assert!(content.contains("permissions"));
    assert!(!content.contains("old-secret"));
    assert!(content.contains("apiKeyHelper"));
    assert!(content.contains("claude-sonnet-custom"));
}

#[test]
fn claude_refuses_to_override_cloud_provider_routing() {
    let th = TestHome::new("model-claude-cloud");
    let path = th.home.join(".claude/settings.json");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    let original = r#"{"env":{"CLAUDE_CODE_USE_BEDROCK":"1"}}"#;
    fs::write(&path, original).unwrap();
    assert!(prepare_claude(&path, &anthropic_profile(), true).is_err());
    assert_eq!(fs::read_to_string(path).unwrap(), original);
}

#[test]
fn codex_patch_preserves_mcp_and_other_provider_tables() {
    let th = TestHome::new("model-codex");
    let path = th.home.join(".codex/config.toml");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        r#"# keep this comment
model = "old"

[mcp_servers.github]
url = "https://example.test/mcp"

[model_providers.existing]
name = "Existing"
base_url = "https://existing.test/v1"
wire_api = "responses"
"#,
    )
    .unwrap();

    let (_, content) = prepare_codex(&path, &responses_profile(), true).unwrap();
    assert!(content.contains("keep this comment"));
    assert!(content.contains("mcp_servers.github"));
    assert!(content.contains("model_providers.existing"));
    assert!(content.contains("model_providers.arca_7465616d2d6f70656e6169"));
    let document = content.parse::<Document>().unwrap();
    let auth = &document["model_providers"]["arca_7465616d2d6f70656e6169"]["auth"];
    let command = auth["command"].as_str().unwrap();
    assert!(Path::new(command).is_absolute());
    assert_eq!(Path::new(command).file_name().unwrap(), "arca");
    let args: Vec<_> = auth["args"].as_array().unwrap().iter()
        .map(|argument| argument.as_str().unwrap())
        .collect();
    assert_eq!(args, ["credential", "resolve", "--agent", "codex", "--profile", "team-openai"]);
}

#[test]
fn pi_patch_accepts_jsonc_and_preserves_other_providers() {
    let th = TestHome::new("model-pi");
    let path = th.home.join(".pi/agent/models.json");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        r#"{
  // user provider
  "providers": {
    "local": { "baseUrl": "http://localhost:8080", "models": [], },
  },
}"#,
    )
    .unwrap();

    let profile = pi_profile("team-openai", "gpt-custom", "Team OpenAI");
    let (_, content) = prepare_pi_models(&path, &profile, true).unwrap();
    assert!(content.contains("user provider"));
    assert!(content.contains("\"local\""));
    assert!(content.contains("\"openrouter\""));
    assert!(content.contains("'credential' 'resolve' '--agent' 'pi' '--profile' 'team-openai'"));
}

#[test]
fn pi_generated_provider_id_uses_arca_provider_name_and_disambiguates_collisions() {
    let mut profile = responses_profile();
    profile.provider_id = Some("openrouter-provider".into());
    let settings = crate::settings::Settings {
        model_providers: Some(BTreeMap::from([
            (
                "openrouter-provider".into(),
                openrouter_provider("openrouter-provider", "Open Router"),
            ),
            (
                "other-provider".into(),
                openrouter_provider("other-provider", "Open-Router"),
            ),
        ])),
        ..Default::default()
    };

    assert_eq!(
        generated_pi_provider_id(&settings, &profile),
        "arca_open-router-openrouter-provider"
    );

    let settings = crate::settings::Settings {
        model_providers: Some(BTreeMap::from([(
            "openrouter-provider".into(),
            openrouter_provider("openrouter-provider", "OpenRouter"),
        )])),
        ..Default::default()
    };
    assert_eq!(
        generated_pi_provider_id(&settings, &profile),
        "arca_openrouter"
    );
}

#[test]
fn pi_materialization_preserves_an_explicit_adopted_native_provider_id() {
    let mut profile = responses_profile();
    profile
        .native_ids
        .insert("pi".into(), "my-existing-provider".into());

    let materialized = materialize_profile_for_agent("pi", &profile).unwrap();

    assert_eq!(
        materialized.native_ids.get("pi").map(String::as_str),
        Some("my-existing-provider")
    );
}

#[test]
fn pi_active_model_observation_uses_provider_and_model_identity() {
    let th = TestHome::new("model-pi-active-shared-provider");
    let settings_path = th.home.join(".pi/agent/settings.json");
    fs::create_dir_all(settings_path.parent().unwrap()).unwrap();
    fs::write(
        &settings_path,
        r#"{"defaultProvider":"arca_openrouter","defaultModel":"second-model"}"#,
    )
    .unwrap();
    let provider = openrouter_provider("openrouter-provider", "OpenRouter");
    let mut first = responses_profile();
    first.id = "first".into();
    first.model = "first-model".into();
    first.provider_id = Some(provider.id.clone());
    let mut second = responses_profile();
    second.id = "second".into();
    second.model = "second-model".into();
    second.provider_id = Some(provider.id.clone());
    let settings = crate::settings::Settings {
        model_providers: Some(BTreeMap::from([(provider.id.clone(), provider)])),
        model_profiles: Some(BTreeMap::from([
            (first.id.clone(), first),
            (second.id.clone(), second),
        ])),
        ..Default::default()
    };

    assert_eq!(
        observe_active_model_for_settings(&settings, "pi"),
        ObservedActiveModel::Managed("second".into())
    );
}

#[test]
fn pi_patch_preserves_comments_and_unknown_fields_inside_a_shared_provider() {
    let th = TestHome::new("model-pi-preserve-shared-provider");
    let path = th.home.join(".pi/agent/models.json");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        r#"{
  "providers": {
    "openrouter": {
      // keep provider comment
      "baseUrl": "https://gateway.example.test/v1",
      "api": "openai-responses",
      "policy": "keep-provider-field",
      "models": [{
        // keep model comment
        "id": "gpt-custom",
        "name": "Old Name",
        "custom": "keep-model-field"
      }]
    }
  }
}"#,
    )
    .unwrap();

    let profile = pi_profile("team-openai", "gpt-custom", "Team OpenAI");
    let (_, content) = prepare_pi_models(&path, &profile, false).unwrap();

    assert!(content.contains("keep provider comment"));
    assert!(content.contains("keep model comment"));
    assert!(content.contains("keep-provider-field"));
    assert!(content.contains("keep-model-field"));
    assert!(content.contains("Team OpenAI"));
}

#[test]
fn pi_provider_keeps_sibling_models_when_upserting_and_clearing_one_profile() {
    let th = TestHome::new("model-pi-shared-provider");
    let path = th.home.join(".pi/agent/models.json");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    let first = pi_profile("first", "first-model", "First");
    let second = pi_profile("second", "second-model", "Second");

    let (_, first_content) = prepare_pi_models(&path, &first, false).unwrap();
    fs::write(&path, first_content).unwrap();
    let (_, second_content) = prepare_pi_models(&path, &second, false).unwrap();
    fs::write(&path, second_content).unwrap();

    let models: Value = serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap();
    assert_eq!(
        models["providers"]["openrouter"]["models"]
            .as_array()
            .unwrap()
            .len(),
        2
    );

    let (_, cleared) = prepare_clear_pi_models(&path, &first).unwrap();
    let models: Value = serde_json::from_str(&cleared).unwrap();
    assert_eq!(
        models["providers"]["openrouter"]["models"],
        serde_json::json!([{ "id": "second-model", "name": "Second", "input": ["text"], "reasoning": true, "contextWindow": 128000, "maxTokens": 16000 }])
    );
}

#[test]
fn pi_backup_profile_does_not_change_external_defaults() {
    let th = TestHome::new("model-pi-backup");
    let models_path = th.home.join(".pi/agent/models.json");
    let settings_path = th.home.join(".pi/agent/settings.json");
    fs::create_dir_all(models_path.parent().unwrap()).unwrap();
    fs::write(
        &settings_path,
        r#"{"defaultProvider":"external","defaultModel":"external-model","keep":true}"#,
    )
    .unwrap();
    let before = fs::read_to_string(&settings_path).unwrap();

    let result = apply_pi(
        &models_path,
        &settings_path,
        &pi_profile("team-openai", "gpt-custom", "Team OpenAI"),
        Some(format!("!{}", profile_credential_shell_command("pi", &responses_profile()))),
        false,
    )
    .unwrap();

    assert_eq!(fs::read_to_string(&settings_path).unwrap(), before);
    assert!(fs::read_to_string(&models_path)
        .unwrap()
        .contains("\"openrouter\""));
    assert_eq!(result.files, vec![models_path.display().to_string()]);
    assert!(result.message.contains("without changing the default"));
}

#[test]
fn qoder_desktop_and_cli_are_managed_while_ide_keeps_its_guide() {
    let _home = TestHome::new("qoder-model-guides");
    let agents = list_agents();
    for (id, name, docs) in [
        ("qoder", "Qoder", QODER_DOCS),
    ] {
        let agent = agents.iter().find(|agent| agent.id == id).unwrap();
        assert_eq!(agent.name, name);
        assert_eq!(agent.docs, docs);
        assert_eq!(agent.mode, "guided");
        assert!(agent.config_paths.is_empty());
        assert!(agent.credential_capabilities.native_sources.is_empty());
        assert!(!agent.credential_capabilities.plaintext);
        assert!(!agent.credential_capabilities.agent_store);
        for protocol in [ModelProtocol::OpenaiCompletions, ModelProtocol::AnthropicMessages] {
            assert!(ensure_supported(id, &protocol).is_err());
        }
    }
    let cli = agents.iter().find(|agent| agent.id == "qoder-cli").unwrap();
    assert_eq!(cli.mode, "managed");
    assert_eq!(cli.config_paths, vec!["~/.qoder/settings.json"]);
    assert!(cli.supports_multiple && cli.supports_global_selection);
    assert_eq!(cli.credential_capabilities.native_sources, vec!["env"]);
    assert!(!cli.credential_capabilities.plaintext);
    assert!(credential::select_delivery("qoder-cli", &ApiKeyDelivery::Command).is_err());
    assert_eq!(
        credential::select_delivery("qoder-cli", &ApiKeyDelivery::Auto).unwrap(),
        credential::PreparedCredentialRoute::NativeEnvReference
    );
    for protocol in [ModelProtocol::OpenaiCompletions, ModelProtocol::OpenaiResponses, ModelProtocol::AnthropicMessages] {
        assert!(ensure_supported("qoder-cli", &protocol).is_ok());
    }
    assert!(ensure_supported("qoder-cli", &ModelProtocol::GeminiGenerateContent).is_err());
    let desktop = agents.iter().find(|agent| agent.id == "qoder-desktop").unwrap();
    assert!(desktop.note.contains("0.1.8"));
    assert_eq!(desktop.mode, "managed");
    assert_eq!(desktop.config_paths, vec!["~/.qoder/settings.json"]);
    assert!(desktop.supports_multiple);
    assert!(!desktop.supports_global_selection);
    assert!(desktop.credential_capabilities.plaintext);
    assert_eq!(desktop.credential_capabilities.native_sources, vec!["env"]);
    for protocol in [ModelProtocol::OpenaiCompletions, ModelProtocol::OpenaiResponses, ModelProtocol::AnthropicMessages] {
        assert!(ensure_supported("qoder-desktop", &protocol).is_ok());
    }
    assert!(ensure_supported("qoder-desktop", &ModelProtocol::GeminiGenerateContent).is_err());
}

#[test]
fn qoder_clear_all_blocks_shared_consumers_but_allows_separate_config_paths() {
    let _home = TestHome::new("qoder-shared-clear");
    let mut settings = crate::settings::Settings::default();
    settings.model_assignments = Some(BTreeMap::from([("qoder-desktop".into(), "fixture".into())]));
    assert!(guard_shared_model_clear(&settings, "qoder-cli").is_err());
    settings.agent_config_paths = Some(BTreeMap::from([("qoder-cli".into(), crate::settings::AgentConfigPathOverride {
        model_paths: Some(vec!["~/.qoder-cli-isolated/settings.json".into()]),
        ..Default::default()
    })]));
    assert!(guard_shared_model_clear(&settings, "qoder-cli").is_ok());
}

#[test]
fn protocol_matrix_rejects_incompatible_assignments() {
    assert!(ensure_supported("claude-code", &ModelProtocol::OpenaiResponses).is_err());
    assert!(ensure_supported("codex", &ModelProtocol::AnthropicMessages).is_err());
    assert!(ensure_supported("pi", &ModelProtocol::AnthropicMessages).is_ok());
    assert!(ensure_supported("qoder", &ModelProtocol::OpenaiResponses).is_err());
    assert!(ensure_supported("grok-build", &ModelProtocol::AnthropicMessages).is_ok());
    assert!(ensure_supported("grok-build", &ModelProtocol::OpenaiResponses).is_ok());
    assert!(ensure_supported("grok-build", &ModelProtocol::OpenaiCompletions).is_ok());
}

#[test]
fn grok_build_is_a_managed_three_protocol_target() {
    let _th = TestHome::new("model-grok-build");
    let agents = list_agents();
    let grok = agents
        .iter()
        .find(|agent| agent.id == "grok-build")
        .expect("Grok Build model target");
    assert_eq!(grok.mode, "managed");
    assert_eq!(grok.config_path, "~/.grok/config.toml");
    assert_eq!(grok.supported_protocols.len(), 3);
    assert!(grok.docs.starts_with("https://docs.x.ai/build/settings"));
}

#[test]
fn grok_build_patch_preserves_unrelated_config_and_uses_env_key() {
    let th = TestHome::new("model-grok-build-patch");
    let path = th.home.join(".grok/config.toml");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        r#"# keep Grok settings
[models]
default = "private"
web_search = "grok-4.5"

[model.private]
model = "private-model"
base_url = "https://private.invalid/v1"
api_backend = "responses"

[mcp_servers.keep]
command = "keep-mcp"

[permission]
allow = ["Read(**)"]

[ui]
max_thoughts_width = 120
fork_secondary_model = "private-fork"
"#,
    )
    .unwrap();
    let mut profile = responses_profile();
    profile.provider_id = Some("grok-provider".into());
    profile.env_key = Some("TEAM_OPENAI_API_KEY".into());

    let (_, content) = prepare_grok_build(&path, &profile).unwrap();

    assert!(content.contains("keep Grok settings"));
    assert!(content.contains("web_search = \"grok-4.5\""));
    assert!(content.contains("model.private"));
    assert!(content.contains("mcp_servers.keep"));
    assert!(content.contains("permission"));
    assert!(content.contains("default = \"arca_7465616d2d6f70656e6169\""));
    assert!(content.contains("model.arca_7465616d2d6f70656e6169"));
    assert!(content.contains("api_backend = \"responses\""));
    assert!(content.contains("env_key = \"TEAM_OPENAI_API_KEY\""));
    assert!(content.contains("fork_secondary_model = \"private-fork\""));
    assert!(content.contains("max_thoughts_width = 120"));
    assert!(content.contains("context_window = 128000"));
    assert!(content.contains("max_completion_tokens = 16000"));
    assert!(!content.contains("api_key ="));
}

#[test]
fn grok_build_apply_and_clear_manage_only_the_arca_model() {
    let th = TestHome::new("model-grok-build-apply");
    let path = th.home.join(".grok/config.toml");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        "[models]\nweb_search = \"grok-4.5\"\n\n[model.private]\nmodel = \"keep\"\n",
    )
    .unwrap();
    let mut profile = responses_profile();
    profile.provider_id = Some("grok-provider".into());
    profile.env_key = Some("TEAM_OPENAI_API_KEY".into());
    save_profile(profile.clone(), None).unwrap();

    apply_profile("grok-build", &profile.id).unwrap();
    assert_eq!(
        load_settings()
            .model_assignments
            .as_ref()
            .and_then(|assignments| assignments.get("grok-build"))
            .map(String::as_str),
        Some(profile.id.as_str())
    );
    assert_eq!(
        observe_profile("grok-build", &profile).unwrap(),
        ModelObservedState::Synced
    );

    clear_profile("grok-build", &profile.id).unwrap();
    let content = fs::read_to_string(path).unwrap();
    assert!(content.contains("model.private"));
    assert!(content.contains("web_search = \"grok-4.5\""));
    assert!(!content.contains("arca_7465616d2d6f70656e6169"));
    assert!(!content.contains("fork_secondary_model"));
}

#[test]
fn grok_build_resolves_a_provider_revision_at_launch_from_an_env_reference() {
    let _home = TestHome::new("model-grok-build-managed-env");
    let profile = responses_profile();
    save_profile(profile.clone(), Some("grok-fixture-secret".into())).unwrap();

    apply_profile("grok-build", &profile.id).unwrap();
    let saved = profile_for_apply(&profile.id).unwrap();
    let env_name = managed_env_name(&saved);
    let config = fs::read_to_string(config_path(".grok/config.toml")).unwrap();
    assert!(config.contains(&format!("env_key = \"{env_name}\"")));
    assert!(!config.contains("grok-fixture-secret"));
    assert_eq!(
        resolve_agent_launch_credentials("grok-build").unwrap().get(&env_name)
            .map(|key| key.as_str()),
        Some("grok-fixture-secret")
    );
}

#[test]
fn grok_build_reports_an_unmanaged_current_model_as_external() {
    let th = TestHome::new("model-grok-build-external");
    let path = th.home.join(".grok/config.toml");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        "[models]\ndefault = \"private\"\n\n[model.private]\nmodel = \"private-model\"\n",
    )
    .unwrap();

    assert_eq!(
        observe_external_model("grok-build").unwrap(),
        ExternalModelObservedState::Present
    );
}

#[test]
fn model_profile_rejects_invalid_environment_variable_name() {
    let mut profile = responses_profile();
    profile.env_key = Some("not-valid-key".into());
    assert!(validate_profile(&profile).is_err());
}

#[test]
fn kimi_clients_expose_native_model_guides_without_credential_writers() {
    let _home = TestHome::new("kimi-model-guides");
    let agents = list_agents();
    for id in ["kimi-code", "kimi-code-desktop"] {
        let agent = agents.iter().find(|agent| agent.id == id).unwrap();
        assert_eq!(agent.mode, "guided");
        assert_eq!(agent.storage_authority, ModelStorageAuthority::Guided);
        assert_eq!(agent.config_paths, vec!["~/.kimi-code/config.toml"]);
        assert!(agent.assigned_profiles.is_empty());
        assert!(agent.credential_capabilities.native_sources.is_empty());
        assert!(!agent.credential_capabilities.plaintext);
        assert!(!agent.credential_capabilities.credential_command);
        for protocol in &agent.supported_protocols {
            assert!(ensure_supported(id, protocol).is_err());
        }
    }
}

#[test]
fn warp_model_guide_keeps_native_settings_and_credentials_out_of_writers() {
    let th = TestHome::new("warp-model-guide");
    let config = th.home.join(".warp/settings.toml");
    fs::create_dir_all(config.parent().unwrap()).unwrap();
    let original = "# Native settings must not be adopted\n[appearance]\ntheme = 'dark'\n";
    fs::write(&config, original).unwrap();
    let app = crate::paths::system_probe_path("/Applications/Warp.app/Contents/Info.plist");
    fs::create_dir_all(app.parent().unwrap()).unwrap();
    fs::write(&app, b"isolated-install-probe").unwrap();

    let agent = list_agents().into_iter().find(|agent| agent.id == "warp").unwrap();
    assert!(agent.installed);
    assert_eq!(agent.name, "Warp");
    assert_eq!(agent.mode, "guided");
    assert_eq!(agent.storage_authority, ModelStorageAuthority::Guided);
    assert!(agent.supports_multiple);
    assert!(!agent.supports_global_selection);
    assert!(agent.config_paths.is_empty());
    assert!(default_config_paths("warp").is_none());
    assert!(agent.assigned_profiles.is_empty());
    assert!(agent.active_profile.is_none());
    assert_eq!(agent.supported_protocols, vec![ModelProtocol::OpenaiCompletions]);
    assert!(agent.docs.ends_with("/agents/inference/custom-inference-endpoint/"));
    assert!(agent.credential_capabilities.native_sources.is_empty());
    assert!(!agent.credential_capabilities.agent_store);
    assert!(!agent.credential_capabilities.plaintext);
    assert!(!agent.credential_capabilities.credential_command);
    assert!(credential::select_delivery("warp", &ApiKeyDelivery::Auto).is_err());
    for protocol in [ModelProtocol::OpenaiCompletions, ModelProtocol::OpenaiResponses,
        ModelProtocol::AnthropicMessages, ModelProtocol::GeminiGenerateContent,
        ModelProtocol::GeminiInteractions, ModelProtocol::AwsBedrockConverse] {
        assert!(ensure_supported("warp", &protocol).unwrap_err().contains("inference endpoint"));
    }
    assert_eq!(fs::read_to_string(&config).unwrap(), original);
}

#[test]
fn minimax_code_is_a_guided_three_protocol_target() {
    let _th = TestHome::new("model-minimax-code");
    let agents = list_agents();
    let minimax = agents
        .iter()
        .find(|agent| agent.id == "minimax-code")
        .expect("MiniMax Code model target");
    assert_eq!(minimax.mode, "guided");
    assert_eq!(minimax.config_path, "~/.mavis/config.yaml");
    assert_eq!(minimax.supported_protocols.len(), 3);
    assert!(minimax.docs.contains("agent.minimax.io/download"));
    assert!(ensure_supported("minimax-code", &ModelProtocol::OpenaiResponses).is_err());
}

#[test]
fn isolated_apply_preserves_codex_mcp_and_records_assignment() {
    let th = TestHome::new("model-codex-apply");
    let path = th.home.join(".codex/config.toml");
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(
        &path,
        r#"model = "old"

[mcp_servers.keep]
url = "https://example.test/mcp"
"#,
    )
    .unwrap();
    save_profile(responses_profile(), None).unwrap();

    let result = apply_profile("codex", "team-openai").unwrap();

    assert_eq!(result.files, vec![path.display().to_string()]);
    let content = fs::read_to_string(&path).unwrap();
    assert!(content.contains("mcp_servers.keep"));
    assert!(content.contains("model_providers.arca_7465616d2d6f70656e6169"));
    assert!(!content.contains("find-generic-password"));
    assert_eq!(
        load_settings()
            .model_assignments
            .unwrap()
            .get("codex")
            .map(String::as_str),
        Some("team-openai")
    );
    assert!(fs::read_dir(th.home.join(".arca/backups"))
        .unwrap()
        .next()
        .is_some());
}

#[test]
fn pi_transaction_rolls_back_first_file_when_second_changed() {
    let th = TestHome::new("model-pi-rollback");
    let models = th.home.join("models.json");
    let settings = th.home.join("settings.json");
    fs::write(&models, "models-old").unwrap();
    fs::write(&settings, "settings-newer").unwrap();

    let error = write_pi_transaction(
        &models,
        Some("models-old"),
        "models-arca",
        &settings,
        Some("settings-old"),
        "settings-arca",
    )
    .unwrap_err();

    assert!(error.contains("rolled back"));
    assert_eq!(fs::read_to_string(models).unwrap(), "models-old");
    assert_eq!(fs::read_to_string(settings).unwrap(), "settings-newer");
}

#[test]
fn codex_provider_ids_do_not_collapse_profile_punctuation() {
    assert_ne!(arca_profile_id("a-b"), arca_profile_id("a_b"));
    assert_ne!(arca_profile_id("a.b"), arca_profile_id("a_b"));
}

#[test]
fn generated_opencode_provider_id_always_has_arca_prefix_and_bounded_ascii() {
    let long_name = "通义千问 ".to_string() + &"a".repeat(200);
    let mut provider = openrouter_provider("provider-1", &long_name);
    provider.provider = "dashscope".into();
    let mut profile = responses_profile();
    profile.provider_id = Some(provider.id.clone());
    let settings = crate::settings::Settings {
        model_providers: Some(BTreeMap::from([(provider.id.clone(), provider)])),
        ..Default::default()
    };

    let generated = generated_open_code_provider_id(&settings, &profile);
    assert!(generated.starts_with("arca_"), "{generated}");
    assert!(generated.is_ascii(), "{generated}");
    assert!(generated.len() <= 128, "len={} for {generated}", generated.len());

    let mut cjk_only_provider = openrouter_provider("provider-2", "通义千问");
    cjk_only_provider.provider = "自定义".into();
    let mut cjk_profile = responses_profile();
    cjk_profile.id = "custom-cjk-id-测试".into();
    cjk_profile.provider_id = Some(cjk_only_provider.id.clone());
    let cjk_settings = crate::settings::Settings {
        model_providers: Some(BTreeMap::from([(
            cjk_only_provider.id.clone(),
            cjk_only_provider,
        )])),
        ..Default::default()
    };
    let cjk_id = generated_open_code_provider_id(&cjk_settings, &cjk_profile);
    assert!(cjk_id.starts_with("arca_"), "{cjk_id}");
    assert!(cjk_id.is_ascii(), "{cjk_id}");
    assert!(cjk_id.len() <= 128, "len={} for {cjk_id}", cjk_id.len());

    let mut adopted = responses_profile();
    adopted
        .native_ids
        .insert("opencode".into(), "my-custom-provider".into());
    let preserved = materialize_profile_for_agent("opencode", &adopted).unwrap();
    assert_eq!(
        preserved.native_ids.get("opencode").map(String::as_str),
        Some("my-custom-provider")
    );
}

#[test]
fn private_transaction_keychain_snapshot_round_trips_without_plaintext_payload() {
    let home = TestHome::new("private-transaction-keychain-roundtrip");
    let operation_id = "11111111-1111-4111-8111-111111111111";
    let path = home
        .home
        .join("Library/Application Support/Claude-3p/configLibrary/private-profile.json");
    let sentinel = b"{\n  \"inferenceGatewayApiKey\": \"PRIVATE-SNAPSHOT-SENTINEL\"\n}\n";
    let content_hash = hex::encode(Sha256::digest(sentinel));

    let subject = persist_private_file_snapshot(operation_id, &path, sentinel).unwrap();
    let stored = read_credential_service_checked(&subject).unwrap().unwrap();
    assert!(!stored
        .windows(b"PRIVATE-SNAPSHOT-SENTINEL".len())
        .any(|window| window == b"PRIVATE-SNAPSHOT-SENTINEL"));
    assert!(!stored.contains(&b'\n'));

    let restored = load_private_file_snapshot(operation_id, &path, &content_hash)
        .unwrap()
        .unwrap();
    assert_eq!(restored.as_slice(), sentinel);
    clear_private_file_snapshot(operation_id, &path).unwrap();
    assert!(!private_file_snapshot_exists(operation_id, &path));
}

#[test]
fn private_transaction_production_credential_backend_is_compile_time_gated() {
    let source = include_str!("mod.rs");
    let declaration = source
        .find("static TEST_CREDENTIALS")
        .expect("test credential backend declaration");
    let cfg_prefix = &source[declaration.saturating_sub(160)..declaration];

    assert!(
        cfg_prefix.contains("cfg(any(test, debug_assertions))"),
        "the in-memory credential map must be absent from optimized release artifacts"
    );
    assert!(
        !include_str!("../../../Cargo.toml").contains("test-credential-backend"),
        "a production-selectable Cargo feature must not enable the fake credential backend"
    );
}

#[test]
fn private_transaction_keychain_snapshot_rejects_corrupt_or_rebound_payload() {
    let home = TestHome::new("private-transaction-keychain-binding");
    let operation_id = "22222222-2222-4222-8222-222222222222";
    let first = home.home.join("first-private.json");
    let second = home.home.join("second-private.json");
    let sentinel = b"PRIVATE-SNAPSHOT-SENTINEL";
    let content_hash = hex::encode(Sha256::digest(sentinel));
    let first_subject = persist_private_file_snapshot(operation_id, &first, sentinel).unwrap();
    let payload = read_credential_service_checked(&first_subject).unwrap().unwrap();
    let second_subject = private_file_snapshot_subject(operation_id, &second);
    set_credential_service(&second_subject, &payload).unwrap();

    let rebound = load_private_file_snapshot(operation_id, &second, &content_hash).unwrap_err();
    assert!(
        rebound.starts_with("private_file_snapshot_invalid:"),
        "{rebound}"
    );
    assert!(!rebound.contains("PRIVATE-SNAPSHOT-SENTINEL"));

    set_credential_service(&first_subject, b"not-a-valid-private-snapshot").unwrap();
    let corrupt = load_private_file_snapshot(operation_id, &first, &content_hash).unwrap_err();
    assert!(
        corrupt.starts_with("private_file_snapshot_invalid:"),
        "{corrupt}"
    );
    assert!(!corrupt.contains("PRIVATE-SNAPSHOT-SENTINEL"));
    clear_private_file_snapshot(operation_id, &first).unwrap();
    clear_private_file_snapshot(operation_id, &second).unwrap();
}

#[test]
fn opencode_desktop_supports_models_and_guards_the_shared_registry() {
    let _home = TestHome::new("opencode-desktop-capability");
    let agents = list_agents();
    let desktop = agents.iter().find(|agent| agent.id == "opencode-desktop").unwrap();
    assert_eq!(desktop.mode, "managed");
    assert!(desktop.supports_multiple && desktop.supports_global_selection);
    assert_eq!(desktop.config_paths, vec!["~/.config/opencode/opencode.json"]);
    assert_eq!(desktop.supported_protocols.len(), 5);
    assert_eq!(
        credential::select_delivery("opencode-desktop", &ApiKeyDelivery::Auto).unwrap(),
        credential::PreparedCredentialRoute::OpenCodeAuthStore
    );
    for (agent, sibling) in [("opencode", "opencode-desktop"), ("opencode-desktop", "opencode")] {
        let mut settings = crate::settings::Settings::default();
        settings.model_assignments = Some(BTreeMap::from([(sibling.into(), "fixture".into())]));
        assert!(guard_shared_model_clear(&settings, agent).unwrap_err().starts_with("opencode_shared_registry:"));
        settings.agent_config_paths = Some(BTreeMap::from([(agent.into(), crate::settings::AgentConfigPathOverride {
            model_paths: Some(vec!["~/.isolated/opencode.json".into()]),
            ..Default::default()
        })]));
        assert!(guard_shared_model_clear(&settings, agent).is_ok());
    }
}

#[test]
fn kilo_desktop_has_separate_config_and_reference_only_credentials() {
    let _home = TestHome::new("kilo-desktop-capability");
    let agents = list_agents();
    let desktop = agents.iter().find(|agent| agent.id == "kilo-desktop").unwrap();
    assert_eq!(desktop.mode, "managed");
    assert!(desktop.supports_multiple && !desktop.supports_global_selection);
    assert_ne!(desktop.config_paths, default_config_paths("kilo-code").unwrap());
    assert_eq!(desktop.config_path, crate::agents::builtin_agents()["kilo-desktop"].global.clone().unwrap());
    assert!(!desktop.credential_capabilities.plaintext);
    assert_eq!(desktop.credential_capabilities.native_sources, vec!["env", "file"]);
    let mut settings = crate::settings::Settings::default();
    settings.model_assignments = Some(BTreeMap::from([("kilo-code".into(), "fixture".into())]));
    assert!(guard_shared_model_clear(&settings, "kilo-desktop").is_ok());
    settings.agent_config_paths = Some(BTreeMap::from([("kilo-desktop".into(), crate::settings::AgentConfigPathOverride {
        model_paths: default_config_paths("kilo-code"), ..Default::default()
    })]));
    assert!(guard_shared_model_clear(&settings, "kilo-desktop").unwrap_err().starts_with("kilo_shared_registry:"));
}

#[test]
fn moved_provider_hosts_keep_old_inference_and_reject_lookalikes() {
    for (url, expected) in [
        ("https://opencode.ai/inference/openai/v1", "opencode-zen"),
        ("https://opencode.ai/inference/openai/v1/responses", "opencode-zen"),
        ("https://opencode.ai/inference/anthropic/v1/messages", "opencode-zen"),
        ("https://opencode.ai/inference/google/v1beta/models/gemini-4-argon:generateContent", "opencode-zen"),
        ("https://opencode.ai/zen/v1", "opencode-zen"),
        ("https://opencode.ai/inference/go/openai/v1", "opencode-go"),
        ("https://opencode.ai/inference/go/openai/v1/chat/completions", "opencode-go"),
        ("https://opencode.ai/zen/go/v1", "opencode-go"),
        ("https://ai-gateway.kilo.ai/api/v1", "kilo-gateway"),
        ("https://ai-gateway.kilo.ai/api/v1/chat/completions", "kilo-gateway"),
        ("https://api.kilo.ai/api/gateway", "kilo-gateway"),
        ("https://lutheos.com/v1", "larprouter"),
        ("https://lutheos.com/v1/messages", "larprouter"),
        ("https://larprouter.com/v1", "larprouter"),
        ("https://api.perplexity.ai/v1", "perplexity"),
        ("https://api.perplexity.ai/v1/responses", "perplexity"),
        ("https://api.perplexity.ai", "perplexity"),
        ("https://api.liquid.ai/openai/v1", "liquid-ai"),
        ("https://api.liquid.ai/openai/v1/chat/completions", "liquid-ai"),
        ("https://inference.liquid.ai/v1", "liquid-ai"),
        ("https://tokenhub.tencentmaas.com/plan/v3", "tencent-token-plan"),
        ("https://tokenhub.tencentmaas.com/plan/v3/responses", "tencent-token-plan"),
        ("https://tokenhub.tencentmaas.com/plan/anthropic/v1/messages", "tencent-token-plan"),
        ("https://api.lkeap.cloud.tencent.com/plan/v3", "tencent-token-plan"),
        ("https://api.lkeap.cloud.tencent.com/coding/v3", "tencent-coding-plan"),
        ("https://tokenhub.tencentmaas.com/v1", "tencent-tokenhub-cn"),
        ("https://api.together.ai/v1", "together"),
        ("https://api.together.ai/v1/chat/completions", "together"),
        ("https://api.together.xyz/v1", "together"),
        ("https://api.gmi-serving.com/v1/models", "gmi-cloud"),
        ("https://token-plan-cn.xiaomimimo.com/v1", "xiaomi-token-plan-cn"),
        ("https://token-plan-cn.xiaomimimo.com/v1/models", "xiaomi-token-plan-cn"),
        ("https://token-plan-sgp.xiaomimimo.com/other", "xiaomi-token-plan-sgp"),
        ("https://token-plan-ams.xiaomimimo.com/v1", "xiaomi-token-plan-ams"),
        ("https://api.xiaomimimo.com/v1/models", "xiaomi"),
        ("https://api.kimi.ai/coding/v1", "kimi-for-coding-global"),
        ("https://api.kimi.ai/coding/v1/responses", "kimi-for-coding-global"),
        ("https://api.kimi.com/coding/v1", "kimi-for-coding"),
        ("https://opencode.ai/docs/console/models/", "custom"),
        ("https://opencode.ai.evil.test/inference/openai/v1", "custom"),
        ("https://ai-gateway.kilo.ai.evil.test/api/v1", "custom"),
        ("https://api.kilo.ai.evil.test/api/gateway", "custom"),
        ("https://kilo.ai/docs/gateway", "custom"),
        ("https://www.lutheos.com/v1", "custom"),
        ("https://lutheos.com.evil.test/v1", "custom"),
        ("https://api.perplexity.ai.evil.test/v1", "custom"),
        ("https://docs.perplexity.ai/docs/agent-api/openai-compatibility", "custom"),
        ("https://api.liquid.ai.evil.test/openai/v1", "custom"),
        ("https://docs.liquid.ai/api/quickstart", "custom"),
        ("https://tokenhub.tencentmaas.com.evil.test/plan/v3", "custom"),
        ("https://api.lkeap.cloud.tencent.com.evil.test/plan/v3", "custom"),
        ("https://api.together.ai.evil.test/v1", "custom"),
        ("https://docs.together.ai/docs/quickstart", "custom"),
        ("https://api.gmi-serving.com.evil.test/v1", "custom"),
        ("https://docs.gmicloud.ai/inference-engine/api-reference/llm-api-reference", "custom"),
        ("https://token-plan-cn.xiaomimimo.com.evil.test/v1", "custom"),
        ("https://api.kimi.ai.evil.test/coding/v1", "custom"),
        ("https://www.kimi.ai/coding/v1", "custom"),
        ("https://api.moonshot.ai/v1", "moonshotai"),
    ] {
        assert_eq!(infer_provider(url), expected, "{url}");
    }
}

#[test]
fn thirteen_provider_templates_match_reviewed_connections() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    struct Extra {
        protocol: ModelProtocol,
        base_url: &'static str,
    }
    struct Expect {
        id: &'static str,
        name: &'static str,
        category: &'static str,
        default_base_url: &'static str,
        base_url: &'static str,
        completions: &'static str,
        responses: Option<&'static str>,
        messages: Option<&'static str>,
        docs_url: &'static str,
        portal_url: &'static str,
        portal_kind: &'static str,
        extras: Vec<Extra>,
    }

    let cases = [
        Expect {
            id: "bazaarlink",
            name: "BazaarLink",
            category: "gateway",
            default_base_url: "https://api.bazaarlink.ai/v1",
            base_url: "https://api.bazaarlink.ai",
            completions: "/v1/chat/completions",
            responses: Some("/v1/responses"),
            messages: Some("/v1/messages"),
            docs_url: "https://bazaarlink.ai/en/docs",
            portal_url: "https://bazaarlink.ai/keys",
            portal_kind: "api-key",
            extras: vec![
                Extra { protocol: OpenaiResponses, base_url: "https://api.bazaarlink.ai/v1" },
                Extra { protocol: AnthropicMessages, base_url: "https://api.bazaarlink.ai" },
            ],
        },
        Expect {
            id: "novai",
            name: "NovAI",
            category: "gateway",
            default_base_url: "https://aiapi-pro.com/v1",
            base_url: "https://aiapi-pro.com/v1",
            completions: "/chat/completions",
            responses: Some("/responses"),
            messages: None,
            docs_url: "https://aiapi-pro.com/docs",
            portal_url: "https://aiapi-pro.com/dashboard",
            portal_kind: "console",
            extras: vec![Extra { protocol: OpenaiResponses, base_url: "https://aiapi-pro.com/v1" }],
        },
        Expect {
            id: "dahl-inference",
            name: "Dahl Inference",
            category: "gateway",
            default_base_url: "https://inference.dahl.global/v1",
            base_url: "https://inference.dahl.global/v1",
            completions: "/chat/completions",
            responses: Some("/responses"),
            messages: None,
            docs_url: "https://inference.dahl.global/docs/api/",
            portal_url: "https://inference.dahl.global/account",
            portal_kind: "console",
            extras: vec![Extra {
                protocol: OpenaiResponses,
                base_url: "https://inference.dahl.global/v1",
            }],
        },
        Expect {
            id: "meganova",
            name: "MegaNova AI",
            category: "gateway",
            default_base_url: "https://api.meganova.ai/v1",
            base_url: "https://api.meganova.ai/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://docs.meganova.ai/api-reference/inference-models",
            portal_url: "https://console.meganova.ai/api-keys",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "runcrate",
            name: "Runcrate",
            category: "gateway",
            default_base_url: "https://api.runcrate.ai/v1",
            base_url: "https://api.runcrate.ai",
            completions: "/v1/chat/completions",
            responses: Some("/v1/responses"),
            messages: Some("/v1/messages"),
            docs_url: "https://www.runcrate.ai/docs/getting-started/quickstart",
            portal_url: "https://www.runcrate.ai/dashboard/api-keys",
            portal_kind: "api-key",
            extras: vec![
                Extra { protocol: OpenaiResponses, base_url: "https://api.runcrate.ai/v1" },
                Extra { protocol: AnthropicMessages, base_url: "https://api.runcrate.ai" },
            ],
        },
        Expect {
            id: "moark",
            name: "模力方舟（Moark）",
            category: "gateway",
            default_base_url: "https://api.moark.com/v1",
            base_url: "https://api.moark.com/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://moark.com/docs/FAQ",
            portal_url: "https://moark.com/settings/access-token",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "bytez",
            name: "Bytez",
            category: "gateway",
            default_base_url: "https://api.bytez.com/models/v2/openai/v1",
            base_url: "https://api.bytez.com/models/v2/openai/v1",
            completions: "/chat/completions",
            responses: Some("/responses"),
            messages: None,
            docs_url: "https://docs.bytez.com/http-reference/examples/openai-compliant/chatCompletionsExample",
            portal_url: "https://bytez.com/api",
            portal_kind: "api-key",
            extras: vec![Extra {
                protocol: OpenaiResponses,
                base_url: "https://api.bytez.com/models/v2/openai/v1",
            }],
        },
        Expect {
            id: "llmkiwi",
            name: "LLM.kiwi",
            category: "gateway",
            default_base_url: "https://api.llm.kiwi/v1",
            base_url: "https://api.llm.kiwi/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://docs.llm.kiwi/quickstart",
            portal_url: "https://llm.kiwi/dashboard",
            portal_kind: "console",
            extras: vec![],
        },
        Expect {
            id: "sea-lion",
            name: "SEA-LION（AI Singapore）",
            category: "official",
            default_base_url: "https://api.sea-lion.ai/v1",
            base_url: "https://api.sea-lion.ai/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://docs.sea-lion.ai/guides/inferencing/api",
            portal_url: "https://playground.sea-lion.ai/api-keys",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "aion-labs",
            name: "Aion Labs",
            category: "official",
            default_base_url: "https://api.aionlabs.ai/v1",
            base_url: "https://api.aionlabs.ai/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://www.aionlabs.ai/docs/quickstart/",
            portal_url: "https://www.aionlabs.ai/app/api-keys/",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "publicai",
            name: "Public AI",
            category: "gateway",
            default_base_url: "https://api.publicai.co/v1",
            base_url: "https://api.publicai.co/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://platform.publicai.co/docs",
            portal_url: "https://platform.publicai.co/settings/api-keys",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "kiosapi",
            name: "Kiosapi.id",
            category: "gateway",
            default_base_url: "https://api.kiosapi.id/v1",
            base_url: "https://api.kiosapi.id/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://kiosapi.id/docs",
            portal_url: "https://kiosapi.id/dashboard/keys",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "simplellm",
            name: "SimpleLLM",
            category: "gateway",
            default_base_url: "https://api.simplellm.eu/v1",
            base_url: "https://api.simplellm.eu/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://simplellm.eu/docs/quickstart.html",
            portal_url: "https://app.simplellm.eu/keys",
            portal_kind: "api-key",
            extras: vec![],
        },
    ];

    let linked = list_providers()
        .iter()
        .filter(|provider| provider_docs_url(provider.id).is_some())
        .count();
    assert_eq!(linked, list_providers().len() - 1);
    assert!(provider_docs_url("custom").is_none());

    for expect in cases {
        let provider = list_providers()
            .iter()
            .find(|provider| provider.id == expect.id)
            .unwrap_or_else(|| panic!("missing {}", expect.id));
        let serialized = serde_json::to_value(provider).unwrap();
        assert_eq!(provider.name, expect.name, "{}", expect.id);
        assert_eq!(provider.default_protocol, OpenaiCompletions, "{}", expect.id);
        assert_eq!(provider.category, expect.category, "{}", expect.id);
        assert_eq!(provider.default_base_url, Some(expect.default_base_url), "{}", expect.id);
        assert_eq!(serialized["base_url"], expect.base_url, "{}", expect.id);
        assert_eq!(
            serialized["protocols"]["openai-completions"]["endpoint_path"],
            expect.completions,
            "{}",
            expect.id
        );
        match expect.responses {
            Some(path) => assert_eq!(
                serialized["protocols"]["openai-responses"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("openai-responses").is_none(), "{}", expect.id),
        }
        match expect.messages {
            Some(path) => assert_eq!(
                serialized["protocols"]["anthropic-messages"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("anthropic-messages").is_none(), "{}", expect.id),
        }
        assert!(serialized["protocols"].get("gemini-generate-content").is_none(), "{}", expect.id);
        assert!(serialized["protocols"].get("gemini-interactions").is_none(), "{}", expect.id);
        let extras = provider_additional_endpoints(expect.id);
        assert_eq!(extras.len(), expect.extras.len(), "{}", expect.id);
        for (actual, expected) in extras.iter().zip(expect.extras.iter()) {
            assert_eq!(actual.protocol, expected.protocol, "{}", expect.id);
            assert_eq!(actual.base_url, expected.base_url, "{}", expect.id);
        }
        assert_eq!(serialized["model_discovery_supported"], true, "{}", expect.id);
        assert_eq!(serialized["docs_url"], expect.docs_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["url"], expect.portal_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["kind"], expect.portal_kind, "{}", expect.id);
    }
}

#[test]
fn three_provider_templates_match_reviewed_connections() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    struct Extra {
        protocol: ModelProtocol,
        base_url: &'static str,
    }
    struct Expect {
        id: &'static str,
        name: &'static str,
        category: &'static str,
        default_base_url: &'static str,
        base_url: &'static str,
        completions: &'static str,
        responses: Option<&'static str>,
        messages: Option<&'static str>,
        docs_url: &'static str,
        portal_url: &'static str,
        portal_kind: &'static str,
        extras: Vec<Extra>,
    }

    let cases = [
        Expect {
            id: "helyx-ai",
            name: "Helyx AI",
            category: "gateway",
            default_base_url: "https://helyxai.space/v1",
            base_url: "https://helyxai.space/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://helyxai.space/docs",
            portal_url: "https://helyxai.space/dashboard",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "hyperbolic",
            name: "Hyperbolic",
            category: "gateway",
            default_base_url: "https://api.hyperbolic.ai/inference/v1",
            base_url: "https://api.hyperbolic.ai/inference/v1",
            completions: "/chat/completions",
            responses: None,
            messages: None,
            docs_url: "https://hyperbolic.ai/docs/inference/overview",
            portal_url: "https://app.hyperbolic.ai/settings/api-keys",
            portal_kind: "api-key",
            extras: vec![],
        },
        Expect {
            id: "vectoree",
            name: "Vectoree",
            category: "gateway",
            default_base_url: "https://vectoree.ai/api/v1",
            base_url: "https://vectoree.ai",
            completions: "/api/v1/chat/completions",
            responses: Some("/api/v1/responses"),
            messages: Some("/api/v1/messages"),
            docs_url: "https://docs.vectoree.ai/models",
            portal_url: "https://vectoree.ai/dashboard/api-keys",
            portal_kind: "api-key",
            extras: vec![
                Extra { protocol: OpenaiResponses, base_url: "https://vectoree.ai/api/v1" },
                Extra { protocol: AnthropicMessages, base_url: "https://vectoree.ai/api" },
            ],
        },
    ];

    for expect in cases {
        let provider = list_providers()
            .iter()
            .find(|provider| provider.id == expect.id)
            .unwrap_or_else(|| panic!("missing {}", expect.id));
        let serialized = serde_json::to_value(provider).unwrap();
        assert_eq!(provider.name, expect.name, "{}", expect.id);
        assert_eq!(provider.default_protocol, OpenaiCompletions, "{}", expect.id);
        assert_eq!(provider.category, expect.category, "{}", expect.id);
        assert_eq!(provider.default_base_url, Some(expect.default_base_url), "{}", expect.id);
        assert_eq!(serialized["base_url"], expect.base_url, "{}", expect.id);
        assert_eq!(
            serialized["protocols"]["openai-completions"]["endpoint_path"],
            expect.completions,
            "{}",
            expect.id
        );
        match expect.responses {
            Some(path) => assert_eq!(
                serialized["protocols"]["openai-responses"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("openai-responses").is_none(), "{}", expect.id),
        }
        match expect.messages {
            Some(path) => assert_eq!(
                serialized["protocols"]["anthropic-messages"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("anthropic-messages").is_none(), "{}", expect.id),
        }
        assert!(serialized["protocols"].get("gemini-generate-content").is_none(), "{}", expect.id);
        assert!(serialized["protocols"].get("gemini-interactions").is_none(), "{}", expect.id);
        let extras = provider_additional_endpoints(expect.id);
        assert_eq!(extras.len(), expect.extras.len(), "{}", expect.id);
        for (actual, expected) in extras.iter().zip(expect.extras.iter()) {
            assert_eq!(actual.protocol, expected.protocol, "{}", expect.id);
            assert_eq!(actual.base_url, expected.base_url, "{}", expect.id);
        }
        assert_eq!(serialized["model_discovery_supported"], true, "{}", expect.id);
        assert_eq!(serialized["docs_url"], expect.docs_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["url"], expect.portal_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["kind"], expect.portal_kind, "{}", expect.id);
    }
}

#[test]
fn four_provider_templates_match_reviewed_connections() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    struct Extra {
        protocol: ModelProtocol,
        base_url: &'static str,
    }
    struct Expect {
        id: &'static str,
        name: &'static str,
        category: &'static str,
        default_base_url: &'static str,
        base_url: &'static str,
        completions: &'static str,
        responses: Option<&'static str>,
        messages: Option<&'static str>,
        docs_url: &'static str,
        portal_url: &'static str,
        portal_kind: &'static str,
        extras: Vec<Extra>,
    }

    let cases = [
        Expect {
            id: "onysoft",
            name: "Onysoft",
            category: "gateway",
            default_base_url: "https://api.onysoft.com/v1",
            base_url: "https://api.onysoft.com",
            completions: "/v1/chat/completions",
            responses: Some("/v1/responses"),
            messages: Some("/v1/messages"),
            docs_url: "https://api.onysoft.com/docs",
            portal_url: "https://api.onysoft.com/login",
            portal_kind: "api-key",
            extras: vec![
                Extra { protocol: OpenaiResponses, base_url: "https://api.onysoft.com/v1" },
                Extra { protocol: AnthropicMessages, base_url: "https://api.onysoft.com" },
            ],
        },
        Expect {
            id: "coarena",
            name: "Coarena",
            category: "gateway",
            default_base_url: "https://coarena.ai/api/v1",
            base_url: "https://coarena.ai",
            completions: "/api/v1/chat/completions",
            responses: Some("/api/v1/responses"),
            messages: Some("/api/v1/messages"),
            docs_url: "https://coarena.ai/docs",
            portal_url: "https://coarena.ai/account/api/keys",
            portal_kind: "api-key",
            extras: vec![
                Extra { protocol: OpenaiResponses, base_url: "https://coarena.ai/api/v1" },
                Extra { protocol: AnthropicMessages, base_url: "https://coarena.ai/api" },
            ],
        },
        Expect {
            id: "twigpine-opengateway",
            name: "Twigpine OpenGateway",
            category: "gateway",
            default_base_url: "https://api.twigpine.com/v1",
            base_url: "https://api.twigpine.com",
            completions: "/v1/chat/completions",
            responses: None,
            messages: Some("/v1/messages"),
            docs_url: "https://twigpine.com/opengateway/docs",
            portal_url: "https://twigpine.com/console/gateway",
            portal_kind: "api-key",
            extras: vec![Extra {
                protocol: AnthropicMessages,
                base_url: "https://api.twigpine.com",
            }],
        },
        Expect {
            id: "hiapi",
            name: "HiAPI",
            category: "gateway",
            default_base_url: "https://api.hiapi.ai/v1",
            base_url: "https://api.hiapi.ai/v1",
            completions: "/chat/completions",
            responses: Some("/responses"),
            messages: None,
            docs_url: "https://hiapi.ai/docs/text-api/chat-completions/",
            portal_url: "https://console.hiapi.ai/en/dashboard/api-keys",
            portal_kind: "api-key",
            extras: vec![Extra {
                protocol: OpenaiResponses,
                base_url: "https://api.hiapi.ai/v1",
            }],
        },
    ];

    for expect in cases {
        let provider = list_providers()
            .iter()
            .find(|provider| provider.id == expect.id)
            .unwrap_or_else(|| panic!("missing {}", expect.id));
        let serialized = serde_json::to_value(provider).unwrap();
        assert_eq!(provider.name, expect.name, "{}", expect.id);
        assert_eq!(provider.default_protocol, OpenaiCompletions, "{}", expect.id);
        assert_eq!(provider.category, expect.category, "{}", expect.id);
        assert_eq!(provider.default_base_url, Some(expect.default_base_url), "{}", expect.id);
        assert_eq!(serialized["base_url"], expect.base_url, "{}", expect.id);
        assert_eq!(
            serialized["protocols"]["openai-completions"]["endpoint_path"],
            expect.completions,
            "{}",
            expect.id
        );
        match expect.responses {
            Some(path) => assert_eq!(
                serialized["protocols"]["openai-responses"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("openai-responses").is_none(), "{}", expect.id),
        }
        match expect.messages {
            Some(path) => assert_eq!(
                serialized["protocols"]["anthropic-messages"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("anthropic-messages").is_none(), "{}", expect.id),
        }
        assert!(serialized["protocols"].get("gemini-generate-content").is_none(), "{}", expect.id);
        assert!(serialized["protocols"].get("gemini-interactions").is_none(), "{}", expect.id);
        let extras = provider_additional_endpoints(expect.id);
        assert_eq!(extras.len(), expect.extras.len(), "{}", expect.id);
        for (actual, expected) in extras.iter().zip(expect.extras.iter()) {
            assert_eq!(actual.protocol, expected.protocol, "{}", expect.id);
            assert_eq!(actual.base_url, expected.base_url, "{}", expect.id);
        }
        assert_eq!(serialized["model_discovery_supported"], true, "{}", expect.id);
        assert_eq!(serialized["docs_url"], expect.docs_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["url"], expect.portal_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["kind"], expect.portal_kind, "{}", expect.id);
    }
}

#[test]
fn maritaca_and_crowllm_templates_match_reviewed_connections() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    struct Extra {
        protocol: ModelProtocol,
        base_url: &'static str,
    }
    struct Expect {
        id: &'static str,
        name: &'static str,
        category: &'static str,
        default_base_url: &'static str,
        base_url: &'static str,
        completions: &'static str,
        responses: Option<&'static str>,
        messages: Option<&'static str>,
        docs_url: &'static str,
        portal_url: &'static str,
        portal_kind: &'static str,
        extras: Vec<Extra>,
    }

    let cases = [
        Expect {
            id: "maritaca",
            name: "Maritaca AI",
            category: "official",
            default_base_url: "https://chat.maritaca.ai/api",
            base_url: "https://chat.maritaca.ai",
            completions: "/api/chat/completions",
            responses: Some("/api/v1/responses"),
            messages: None,
            docs_url: "https://docs.maritaca.ai/en/s5-quick-start",
            portal_url: "https://plataforma.maritaca.ai/chaves-de-api",
            portal_kind: "api-key",
            extras: vec![Extra {
                protocol: OpenaiResponses,
                base_url: "https://chat.maritaca.ai/api/v1",
            }],
        },
        Expect {
            id: "crowllm",
            name: "CrowLLM",
            category: "gateway",
            default_base_url: "https://crowllm.com/v1",
            base_url: "https://crowllm.com",
            completions: "/v1/chat/completions",
            responses: None,
            messages: Some("/v1/messages"),
            docs_url: "https://crowllm.com/docs",
            portal_url: "https://crowllm.com/console",
            portal_kind: "api-key",
            extras: vec![Extra {
                protocol: AnthropicMessages,
                base_url: "https://crowllm.com",
            }],
        },
    ];

    for expect in cases {
        let provider = list_providers()
            .iter()
            .find(|provider| provider.id == expect.id)
            .unwrap_or_else(|| panic!("missing {}", expect.id));
        let serialized = serde_json::to_value(provider).unwrap();
        assert_eq!(provider.name, expect.name, "{}", expect.id);
        assert_eq!(provider.default_protocol, OpenaiCompletions, "{}", expect.id);
        assert_eq!(provider.category, expect.category, "{}", expect.id);
        assert_eq!(provider.default_base_url, Some(expect.default_base_url), "{}", expect.id);
        assert_eq!(serialized["base_url"], expect.base_url, "{}", expect.id);
        assert_eq!(
            serialized["protocols"]["openai-completions"]["endpoint_path"],
            expect.completions,
            "{}",
            expect.id
        );
        match expect.responses {
            Some(path) => assert_eq!(
                serialized["protocols"]["openai-responses"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("openai-responses").is_none(), "{}", expect.id),
        }
        match expect.messages {
            Some(path) => assert_eq!(
                serialized["protocols"]["anthropic-messages"]["endpoint_path"],
                path,
                "{}",
                expect.id
            ),
            None => assert!(serialized["protocols"].get("anthropic-messages").is_none(), "{}", expect.id),
        }
        assert!(serialized["protocols"].get("gemini-generate-content").is_none(), "{}", expect.id);
        assert!(serialized["protocols"].get("gemini-interactions").is_none(), "{}", expect.id);
        let extras = provider_additional_endpoints(expect.id);
        assert_eq!(extras.len(), expect.extras.len(), "{}", expect.id);
        for (actual, expected) in extras.iter().zip(expect.extras.iter()) {
            assert_eq!(actual.protocol, expected.protocol, "{}", expect.id);
            assert_eq!(actual.base_url, expected.base_url, "{}", expect.id);
        }
        assert_eq!(serialized["model_discovery_supported"], true, "{}", expect.id);
        assert_eq!(serialized["docs_url"], expect.docs_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["url"], expect.portal_url, "{}", expect.id);
        assert_eq!(serialized["portal"]["kind"], expect.portal_kind, "{}", expect.id);
    }
}

#[test]
fn respan_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, GeminiGenerateContent, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "respan")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Respan");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://gateway.respan.ai/v1"));
    assert_eq!(serialized["base_url"], "https://gateway.respan.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["protocols"]["gemini-generate-content"]["endpoint_path"],
        "/v1beta/models/{model}:generateContent"
    );
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("respan");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://gateway.respan.ai"),
            (AnthropicMessages, "https://gateway.respan.ai"),
            (GeminiGenerateContent, "https://gateway.respan.ai/v1beta"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://www.respan.ai/docs/ai-gateway/quickstart");
    assert_eq!(serialized["portal"]["url"], "https://platform.respan.ai/platform/gateway/api-keys");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn hetzner_experiments_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "hetzner-experiments")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Hetzner Experiments Inference");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(
        provider.default_base_url,
        Some("https://inference.hetzner.com/api/v1")
    );
    assert_eq!(serialized["base_url"], "https://inference.hetzner.com/api/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert!(provider_additional_endpoints("hetzner-experiments").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://community.hetzner.com/tutorials/opencode-with-hetzner-inference-api-systemd-sandbox/"
    );
    assert_eq!(serialized["portal"]["url"], "https://experiments.hetzner.com/");
    assert_eq!(serialized["portal"]["kind"], "console");
}

#[test]
fn cheapllm_shop_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "cheapllm-shop")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "cheapllm.shop");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://cheapllm.shop/v1"));
    assert_eq!(serialized["base_url"], "https://cheapllm.shop");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("cheapllm-shop");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://cheapllm.shop/v1"),
            (AnthropicMessages, "https://cheapllm.shop"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://cheapllm.shop/docs");
    assert_eq!(serialized["portal"]["url"], "https://cheapllm.shop/signup");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn powertokens_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "powertokens")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "PowerTokens");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.powertokens.ai/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.powertokens.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("powertokens");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://api.powertokens.ai/v1"),
            (AnthropicMessages, "https://api.powertokens.ai"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.powertokens.ai/en/guides/api-key-and-model-call"
    );
    assert_eq!(serialized["portal"]["url"], "https://powertokens.ai/api-keys");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn free_ai_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "free-ai")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Free.ai");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://api.free.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.free.ai/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert!(provider_additional_endpoints("free-ai").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://free.ai/api/");
    assert_eq!(serialized["portal"]["url"], "https://free.ai/account/?tab=api");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn suanli_maas_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "suanli-maas")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "共绩算力 MaaS");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://api.suanli.cn/v1"));
    assert_eq!(serialized["base_url"], "https://api.suanli.cn/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert!(provider_additional_endpoints("suanli-maas").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://www.suanli.cn/docs/large-model-cloud-service/quickstart/cqsrwzrbsim4idkkjbxcdux4nfg/"
    );
    assert_eq!(serialized["portal"]["url"], "https://console.suanli.cn/models");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn botscanner_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "botscanner")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Botscanner (AutoBench Router)");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.autobench.org/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.autobench.org/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert!(provider_additional_endpoints("botscanner").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://botscanner.ai/faq");
    assert_eq!(serialized["portal"]["url"], "https://botscanner.ai/api-keys");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn cucloud_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "cucloud")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "联通云 Token Plan");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(provider.default_base_url, None);
    assert!(serialized["base_url"].is_null());
    assert!(serialized["default_base_url"].is_null());
    assert!(serialized["setup"].is_null());
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    assert!(provider_additional_endpoints("cucloud").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://www.cucloud.cn/product/tokenplan.html"
    );
    assert_eq!(serialized["portal"]["url"], "https://console.cucloud.cn/");
    assert_eq!(serialized["portal"]["kind"], "console");
}

#[test]
fn puter_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "puter")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Puter AI Gateway");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.puter.com/puterai/openai/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.puter.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/puterai/openai/v1/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/puterai/anthropic/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("puter");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![(
            AnthropicMessages,
            "https://api.puter.com/puterai/anthropic"
        )]
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["base_url"],
        "https://api.puter.com/puterai/anthropic"
    );
    assert_eq!(
        serialized["additional_endpoints"][0]["protocol"],
        "anthropic-messages"
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://developer.puter.com/tutorials/use-openai-sdk-with-puter/"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://puter.com/dashboard#account"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn ucloud_modelverse_template_matches_reviewed_connection() {
    use ModelProtocol::{
        AnthropicMessages, GeminiGenerateContent, OpenaiCompletions, OpenaiResponses,
    };

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "ucloud-modelverse")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "UCloud 星图 AstraFlow（ModelVerse）");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.modelverse.cn/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.modelverse.cn");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        serialized["protocols"]["gemini-generate-content"]["endpoint_path"],
        "/v1beta/models/{model}:generateContent"
    );
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("ucloud-modelverse");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://api.modelverse.cn/v1"),
            (AnthropicMessages, "https://api.modelverse.cn"),
            (GeminiGenerateContent, "https://api.modelverse.cn/v1beta"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://astraflow.ucloud.cn/docs/modelverse/quick-start"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://console.ucloud.cn/modelverse/experience/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn moss_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "moss")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "MOSS API");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(provider.default_base_url, Some("https://api.mosi.cn/v1"));
    assert_eq!(serialized["base_url"], "https://api.mosi.cn");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("moss");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://api.mosi.cn/v1"),
            (AnthropicMessages, "https://api.mosi.cn"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://platform.mosi.cn/docs/models/nex"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://platform.mosi.cn/app/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn minekuai_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "minekuai")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "麦块云");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://minekuai.cn/v1"));
    assert_eq!(serialized["base_url"], "https://minekuai.cn");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("minekuai");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://minekuai.cn/v1"),
            (AnthropicMessages, "https://minekuai.cn"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://minekuai.cn/api-docs");
    assert_eq!(serialized["portal"]["url"], "https://minekuai.cn/api-keys");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn radium_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "radium")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Radium");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.radium.cloud/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.radium.cloud");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("radium");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![(AnthropicMessages, "https://api.radium.cloud")]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://docs.radium.cloud/quickstart");
    assert_eq!(
        serialized["portal"]["url"],
        "https://deploy.radium.cloud/keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn logfare_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "logfare")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Logfare");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://logfare.ai/v1"));
    assert_eq!(serialized["base_url"], "https://logfare.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("logfare");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://logfare.ai/v1"),
            (AnthropicMessages, "https://logfare.ai"),
        ]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://logfare.ai/docs");
    assert_eq!(serialized["portal"]["url"], "https://logfare.ai/register");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn synap_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "synap")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Synap");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://synap402.com/v1"));
    assert_eq!(serialized["base_url"], "https://synap402.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("synap");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![(AnthropicMessages, "https://synap402.com")]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://synap402.com/docs");
    assert_eq!(
        serialized["portal"]["url"],
        "https://synap402.com/account.html#keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn flonno_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "flonno")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Flonno");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(provider.default_base_url, Some("https://www.flonno.com/v1"));
    assert_eq!(serialized["base_url"], "https://www.flonno.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("flonno");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![(AnthropicMessages, "https://www.flonno.com")]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://www.flonno.com/docs");
    assert_eq!(
        serialized["portal"]["url"],
        "https://www.flonno.com/dashboard/keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn fumolab_template_matches_reviewed_connection() {
    use ModelProtocol::{OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "fumolab")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "FUMO Lab");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(
        provider.default_base_url,
        Some("https://capi.fumolab.ai/api/fusion/v1")
    );
    assert_eq!(serialized["base_url"], "https://capi.fumolab.ai/api/fusion/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/responses"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://capi.fumolab.ai/api/fusion/v1/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-responses"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://capi.fumolab.ai/api/fusion/v1/responses"
    );
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert!(serialized["protocols"].get("gemini-interactions").is_none());
    let extras = provider_additional_endpoints("fumolab");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![(OpenaiResponses, "https://capi.fumolab.ai/api/fusion/v1")]
    );
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://fumolab.ai/en/docs/getting-started/"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://fumolab.ai/en/dashboard/api-keys/"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn plamo_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "plamo")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "PLaMo");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.platform.preferredai.jp/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.platform.preferredai.jp/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.platform.preferredai.jp/v1/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(provider_additional_endpoints("plamo").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(serialized["docs_url"], "https://docs.plamo.preferredai.jp/ja/api");
    assert_eq!(
        serialized["portal"]["url"],
        "https://console.platform.preferredai.jp"
    );
    assert_eq!(serialized["portal"]["kind"], "console");
}

#[test]
fn amd_token_lab_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "amd-token-lab")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "AMD Token Lab");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.tokenlab.amd.com/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.tokenlab.amd.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.tokenlab.amd.com/v1/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["anthropic-messages"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.tokenlab.amd.com/v1/messages"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    let extras = provider_additional_endpoints("amd-token-lab");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![(AnthropicMessages, "https://api.tokenlab.amd.com")]
    );
    let factory = list_providers()
        .iter()
        .find(|provider| provider.id == "amd-token-factory")
        .unwrap();
    assert_ne!(provider.default_base_url, factory.default_base_url);
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://developer.amd.com/ai-developer-program/"
    );
    assert_eq!(serialized["portal"]["url"], "https://notebooks.amd.com/tokenlab");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn telnyx_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "telnyx")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Telnyx Inference");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.telnyx.com/v2/ai/openai")
    );
    assert_eq!(serialized["base_url"], "https://api.telnyx.com/v2/ai/openai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.telnyx.com/v2/ai/openai/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(provider_additional_endpoints("telnyx").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://developers.telnyx.com/docs/inference/getting-started"
    );
    assert_eq!(
        serialized["portal"]["url"],
        "https://portal.telnyx.com/#/app/api-keys"
    );
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn ecloud_moma_template_matches_reviewed_connection() {
    use ModelProtocol::OpenaiCompletions;

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "ecloud-moma")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "移动云 MoMA");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "official");
    assert_eq!(
        provider.default_base_url,
        Some("https://moma.cmecloud.cn/v1")
    );
    assert_eq!(serialized["base_url"], "https://moma.cmecloud.cn/v1");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://moma.cmecloud.cn/v1/chat/completions"
    );
    assert!(serialized["protocols"].get("openai-responses").is_none());
    assert!(serialized["protocols"].get("anthropic-messages").is_none());
    assert!(provider_additional_endpoints("ecloud-moma").is_empty());
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://ecloud.10086.cn/op-help-center/doc/article/92837"
    );
    assert_eq!(serialized["portal"]["url"], "https://ecloud.10086.cn/");
    assert_eq!(serialized["portal"]["kind"], "console");
}

#[test]
fn mara_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "mara")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "MARA Cloud");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(
        provider.default_base_url,
        Some("https://api.cloud.mara.com/v1")
    );
    assert_eq!(serialized["base_url"], "https://api.cloud.mara.com");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.cloud.mara.com/v1/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-responses"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.cloud.mara.com/v1/responses"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["anthropic-messages"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.cloud.mara.com/v1/messages"
    );
    let extras = provider_additional_endpoints("mara");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://api.cloud.mara.com/v1"),
            (AnthropicMessages, "https://api.cloud.mara.com"),
        ]
    );
    let sambanova = list_providers()
        .iter()
        .find(|provider| provider.id == "sambanova")
        .unwrap();
    assert_ne!(provider.id, sambanova.id);
    assert_ne!(provider.default_base_url, sambanova.default_base_url);
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://mara-cloud-docs-qa.vercel.app/get-started/api-keys-and-urls"
    );
    assert_eq!(serialized["portal"]["url"], "https://cloud.mara.com/apis");
    assert_eq!(serialized["portal"]["kind"], "api-key");
}

#[test]
fn infercom_template_matches_reviewed_connection() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let provider = list_providers()
        .iter()
        .find(|provider| provider.id == "infercom")
        .unwrap();
    let serialized = serde_json::to_value(provider).unwrap();
    assert_eq!(provider.name, "Infercom");
    assert_eq!(provider.default_protocol, OpenaiCompletions);
    assert_eq!(provider.category, "gateway");
    assert_eq!(provider.default_base_url, Some("https://api.infercom.ai/v1"));
    assert_eq!(serialized["base_url"], "https://api.infercom.ai");
    assert_eq!(
        serialized["protocols"]["openai-completions"]["endpoint_path"],
        "/v1/chat/completions"
    );
    assert_eq!(
        serialized["protocols"]["openai-responses"]["endpoint_path"],
        "/v1/responses"
    );
    assert_eq!(
        serialized["protocols"]["anthropic-messages"]["endpoint_path"],
        "/v1/messages"
    );
    assert!(serialized["protocols"].get("gemini-generate-content").is_none());
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-completions"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.infercom.ai/v1/chat/completions"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["openai-responses"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.infercom.ai/v1/responses"
    );
    assert_eq!(
        full_request_url(
            serialized["base_url"].as_str().unwrap(),
            serialized["protocols"]["anthropic-messages"]["endpoint_path"]
                .as_str()
                .unwrap(),
        )
        .unwrap(),
        "https://api.infercom.ai/v1/messages"
    );
    let extras = provider_additional_endpoints("infercom");
    assert_eq!(
        extras
            .iter()
            .map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url))
            .collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://api.infercom.ai/v1"),
            (AnthropicMessages, "https://api.infercom.ai"),
        ]
    );
    let sambanova = list_providers()
        .iter()
        .find(|provider| provider.id == "sambanova")
        .unwrap();
    let mara = list_providers()
        .iter()
        .find(|provider| provider.id == "mara")
        .unwrap();
    assert_ne!(provider.id, sambanova.id);
    assert_ne!(provider.id, mara.id);
    assert_ne!(provider.default_base_url, sambanova.default_base_url);
    assert_ne!(provider.default_base_url, mara.default_base_url);
    assert_eq!(sambanova.default_base_url, Some("https://api.sambanova.ai/v1"));
    assert_eq!(mara.default_base_url, Some("https://api.cloud.mara.com/v1"));
    assert_eq!(serialized["model_discovery_supported"], true);
    assert_eq!(
        serialized["docs_url"],
        "https://docs.infercom.ai/en/get-started/api-keys-urls"
    );
    assert_eq!(serialized["portal"]["url"], "https://cloud.infercom.ai/apis");
    assert_eq!(serialized["portal"]["kind"], "api-key");
    for (url, expected) in [
        ("https://api.infercom.ai/v1", "infercom"),
        ("https://api.infercom.ai/v1/", "infercom"),
        ("https://api.infercom.ai/v1/chat/completions", "infercom"),
        ("https://api.infercom.ai/v1/models", "infercom"),
        ("https://api.infercom.ai/v1/responses", "infercom"),
        ("https://api.infercom.ai/v1/messages", "infercom"),
        ("https://api.infercom.ai", "infercom"),
        ("https://api.infercom.ai/", "infercom"),
        ("https://api.infercom.ai/messages", "infercom"),
        ("https://cloud.infercom.ai/apis", "custom"),
        ("https://cloud.infercom.ai/plans", "custom"),
        ("https://docs.infercom.ai/en/models/infercomcloud-models", "custom"),
        ("https://infercom.ai/", "custom"),
        ("https://www.infercom.ai/", "custom"),
        ("https://api.infercom.ai.evil.test/v1", "custom"),
        ("https://api.sambanova.ai/v1", "sambanova"),
        ("https://api.cloud.mara.com/v1", "mara"),
    ] {
        assert_eq!(infer_provider(url), expected, "{url}");
    }
}

#[test]
fn verified_chat_provider_templates_match_reviewed_connections() {
    use ModelProtocol::OpenaiCompletions;

    let cases = [
        (
            "kyrune",
            "Kyrune",
            "gateway",
            "https://kyrune.com/api/v1",
            "https://kyrune.com/docs",
            "https://kyrune.com/api/",
            "api-key",
        ),
        (
            "merkium",
            "Merkium",
            "official",
            "https://chat.merkium.nl/api/v1",
            "https://www.merkium.nl/docs",
            "https://chat.merkium.nl/",
            "console",
        ),
        (
            "packetai",
            "packet.ai Token Factory",
            "gateway",
            "https://api.packet.ai/v1",
            "https://dash.packet.ai/docs/token-factory-quickstart",
            "https://dash.packet.ai",
            "console",
        ),
        (
            "baichuan",
            "百川大模型",
            "official",
            "https://api.baichuan-ai.com/v1",
            "https://platform.baichuan-ai.com/docs/api",
            "https://platform.baichuan-ai.com/",
            "console",
        ),
        (
            "axforge",
            "AxForge",
            "gateway",
            "https://api.axforge.ai/v1",
            "https://dev.axforge.ai/docs/quickstart/",
            "https://console.axforge.ai/keys",
            "api-key",
        ),
    ];
    let amd = list_providers()
        .iter()
        .find(|provider| provider.id == "amd-token-factory")
        .unwrap();
    for (id, name, category, base, docs, portal, kind) in cases {
        let provider = list_providers()
            .iter()
            .find(|provider| provider.id == id)
            .unwrap();
        let serialized = serde_json::to_value(provider).unwrap();
        assert_eq!(provider.name, name, "{id}");
        assert_eq!(provider.default_protocol, OpenaiCompletions, "{id}");
        assert_eq!(provider.category, category, "{id}");
        assert_eq!(provider.default_base_url, Some(base), "{id}");
        assert_eq!(serialized["base_url"], base, "{id}");
        assert_eq!(
            serialized["protocols"]["openai-completions"]["endpoint_path"],
            "/chat/completions",
            "{id}"
        );
        assert_eq!(
            full_request_url(base, "/chat/completions").unwrap(),
            format!("{base}/chat/completions"),
            "{id}"
        );
        assert!(serialized["protocols"].get("openai-responses").is_none(), "{id}");
        assert!(serialized["protocols"].get("anthropic-messages").is_none(), "{id}");
        assert!(serialized["protocols"].get("gemini-generate-content").is_none(), "{id}");
        assert!(provider_additional_endpoints(id).is_empty(), "{id}");
        assert_eq!(serialized["model_discovery_supported"], true, "{id}");
        assert_eq!(serialized["docs_url"], docs, "{id}");
        assert_eq!(serialized["portal"]["url"], portal, "{id}");
        assert_eq!(serialized["portal"]["kind"], kind, "{id}");
        assert_ne!(provider.id, amd.id, "{id}");
        assert_ne!(provider.default_base_url, amd.default_base_url, "{id}");
    }
}

#[test]
fn openference_horde_sakura_and_arena_templates_match_reviewed_connections() {
    use ModelProtocol::{AnthropicMessages, OpenaiCompletions, OpenaiResponses};

    let openference = list_providers().iter().find(|provider| provider.id == "openference").unwrap();
    let openference_json = serde_json::to_value(openference).unwrap();
    assert_eq!(openference.name, "Openference");
    assert_eq!(openference.category, "gateway");
    assert_eq!(openference.default_protocol, OpenaiCompletions);
    assert_eq!(openference_json["base_url"], "https://api.openference.com/v1");
    assert_eq!(openference_json["protocols"]["openai-completions"]["endpoint_path"], "/chat/completions");
    assert_eq!(openference_json["protocols"]["openai-responses"]["endpoint_path"], "/responses");
    assert!(openference_json["protocols"].get("anthropic-messages").is_none());
    assert_eq!(
        full_request_url("https://api.openference.com/v1", "/responses").unwrap(),
        "https://api.openference.com/v1/responses"
    );

    let horde = list_providers().iter().find(|provider| provider.id == "ai-horde").unwrap();
    let horde_json = serde_json::to_value(horde).unwrap();
    assert_eq!(horde.name, "AI Horde");
    assert_eq!(horde.default_base_url, Some("https://oai.aihorde.net/v1"));
    assert_eq!(horde_json["base_url"], "https://oai.aihorde.net/v1");
    assert!(horde_json["protocols"].get("openai-responses").is_none());
    assert!(provider_additional_endpoints("ai-horde").is_empty());
    assert_ne!(infer_provider("https://aihorde.net/api/v2/generate/text/async"), "ai-horde");

    let sakura = list_providers().iter().find(|provider| provider.id == "sakura-ai-engine").unwrap();
    let sakura_json = serde_json::to_value(sakura).unwrap();
    assert_eq!(sakura.name, "さくらのAI Engine");
    assert_eq!(sakura.category, "official");
    assert_eq!(sakura_json["base_url"], "https://api.ai.sakura.ad.jp/v1");
    assert_eq!(sakura_json["protocols"]["openai-responses"]["endpoint_path"], "/responses");
    assert!(sakura_json["protocols"].get("anthropic-messages").is_none());

    let arena = list_providers().iter().find(|provider| provider.id == "arena-api").unwrap();
    let arena_json = serde_json::to_value(arena).unwrap();
    assert_eq!(arena.name, "Arena API");
    assert_eq!(arena_json["base_url"], "https://api.arena.ai");
    assert_eq!(arena_json["protocols"]["openai-completions"]["endpoint_path"], "/v1/chat/completions");
    assert_eq!(arena_json["protocols"]["openai-responses"]["endpoint_path"], "/v1/responses");
    assert_eq!(arena_json["protocols"]["anthropic-messages"]["endpoint_path"], "/v1/messages");
    let extras = provider_additional_endpoints("arena-api");
    assert_eq!(
        extras.iter().map(|endpoint| (endpoint.protocol.clone(), endpoint.base_url)).collect::<Vec<_>>(),
        vec![
            (OpenaiResponses, "https://api.arena.ai/v1"),
            (AnthropicMessages, "https://api.arena.ai"),
        ]
    );
}
