//! Model profiles, Provider instances, and safe per-Agent configuration writers.
//! Built-in Provider metadata and connection validation live in separate modules.
//!
//! Managed Agents are written only through verified user-level configuration
//! surfaces. Multi-model Agents keep Arca provider entries independently from
//! their one active primary pointer; unsupported or insecure surfaces remain
//! guidance-only.

pub(crate) mod adapters;
mod claude_desktop;
pub(crate) mod credential;
#[cfg(any(target_os = "macos", test))]
pub(crate) mod credential_service;
pub(crate) mod credential_store;
mod delivery_state;
mod discovery;
mod endpoint;
pub(crate) mod inference;
mod open_code_auth;
mod provider_catalog;
pub(crate) mod qiniu_batch;
pub(crate) mod spark_websocket;

pub use discovery::{discover_provider_models, ProviderModelSummary};
pub use endpoint::{
    full_request_url, normalize_endpoint_path, normalize_model_catalog_url,
    normalize_provider_base_url, normalize_provider_portal_url,
};
pub use provider_catalog::{
    infer_model_vendor, infer_provider, list_providers, provider_additional_endpoints,
    provider_docs_url, provider_portal, ModelProviderEndpointView, ModelProviderPortalKind,
    ModelProviderPortalView, ModelProviderSetupView, ModelProviderView,
};
pub mod curl;
pub(crate) use discovery::{prepare_provider_discovery, execute_provider_discovery};

#[cfg(test)]
pub(crate) use claude_desktop::set_config_write_hook as set_claude_desktop_config_write_hook;

#[cfg(target_os = "macos")]
mod keychain;

use self::endpoint::protocol_client_base_url;
use self::provider_catalog::{normalize_slug, provider_display_name};
use crate::domain::agents::ModelStorageAuthority;
use crate::domain::types::{
    AuthRequirement, ModelProfile, ModelProtocol, ModelProviderConfig, ModelProviderProtocolConfig,
};
use crate::paths::{backup_timestamp, backups_dir, settings_file};
use crate::resources::mcp::applier::{backup, backup_bytes};
use crate::resources::mcp::scanner::{collapse_home, expand_tilde};
use crate::safe_write::{
    acquire_settings_lock, remove_if_unchanged, write_if_unchanged,
    write_private_live_if_unchanged, SettingsLock,
};
use crate::settings::{load_settings, mutate_settings};
use base64::{
    alphabet,
    engine::general_purpose::{GeneralPurpose, GeneralPurposeConfig},
    Engine as _,
};
use jsonc_parser::cst::{CstInputValue, CstNode, CstObject, CstRootNode};
use jsonc_parser::ParseOptions;
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
#[cfg(target_os = "macos")]
use std::process::{Command, Stdio};
#[cfg(any(test, debug_assertions))]
use std::sync::{LazyLock, Mutex};
use toml_edit::{Array, DocumentMut as Document, Item, Table};
use uuid::Uuid;
use zeroize::{Zeroize, Zeroizing};

// Persisted credential and native ownership identifiers intentionally remain stable.
// See docs/analysis/18-arca-brand-transition.md; these strings must not be brand-replaced.
const KEYCHAIN_ACCOUNT: &str = "api-key";
const PRIVATE_FILE_SNAPSHOT_SERVICE_PREFIX: &str = "com.scoheart.mux.private-file-snapshot";
const PRIVATE_FILE_SNAPSHOT_VERSION: &str = "v1";
const QODER_DOCS: &str = "https://docs.qoder.com/user-guide/chat/custom-models";
const QODER_CLI_DOCS: &str = "https://docs.qoder.com/cli/custom-models";
const QODER_DESKTOP_DOCS: &str = "https://docs.qoder.com/qoder/custom-models";
const GROK_BUILD_MODEL_DOCS: &str = "https://docs.x.ai/build/settings#model-id";
const MINIMAX_CODE_DOCS: &str = "https://agent.minimax.io/download";
const WARP_MODEL_DOCS: &str = "https://docs.warp.dev/agents/inference/custom-inference-endpoint/";

fn mutation_lock() -> Result<SettingsLock, String> {
    acquire_settings_lock(&settings_file())
}

#[cfg(any(test, debug_assertions))]
static TEST_CREDENTIALS: LazyLock<Mutex<BTreeMap<String, Vec<u8>>>> =
    LazyLock::new(|| Mutex::new(BTreeMap::new()));

#[cfg(test)]
thread_local! {
    static TEST_CREDENTIAL_READ_ERROR: std::cell::RefCell<Option<String>> =
        const { std::cell::RefCell::new(None) };
    static TEST_CREDENTIAL_DELETE_ERROR: std::cell::RefCell<Option<String>> =
        const { std::cell::RefCell::new(None) };
}

#[cfg(test)]
pub(crate) struct TestCredentialDeleteErrorGuard;

#[cfg(test)]
pub(crate) struct TestCredentialReadErrorGuard;

#[cfg(test)]
impl Drop for TestCredentialReadErrorGuard {
    fn drop(&mut self) {
        TEST_CREDENTIAL_READ_ERROR.with(|slot| slot.borrow_mut().take());
    }
}

#[cfg(test)]
pub(crate) fn set_test_credential_read_error() -> TestCredentialReadErrorGuard {
    TEST_CREDENTIAL_READ_ERROR.with(|slot| {
        *slot.borrow_mut() = Some("credential_read_failed: injected read failure".into());
    });
    TestCredentialReadErrorGuard
}

#[cfg(test)]
impl Drop for TestCredentialDeleteErrorGuard {
    fn drop(&mut self) {
        TEST_CREDENTIAL_DELETE_ERROR.with(|slot| slot.borrow_mut().take());
    }
}

#[cfg(test)]
pub(crate) fn set_test_credential_delete_error(
    error: impl Into<String>,
) -> TestCredentialDeleteErrorGuard {
    TEST_CREDENTIAL_DELETE_ERROR.with(|slot| *slot.borrow_mut() = Some(error.into()));
    TestCredentialDeleteErrorGuard
}

#[cfg(any(test, debug_assertions))]
fn test_credential_key(service: &str) -> String {
    format!(
        "{}::{service}",
        crate::brand::env("ARCA_TEST_PROBE_ROOT").unwrap_or_default()
    )
}

#[cfg(test)]
fn test_credential_delete_error() -> Option<String> {
    TEST_CREDENTIAL_DELETE_ERROR.with(|slot| slot.borrow().clone())
}

#[derive(Debug, Clone, Serialize)]
pub struct ModelProfileView {
    #[serde(flatten)]
    pub profile: ModelProfile,
    pub catalog_key: String,
    pub credential_saved: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct ModelProviderInstanceView {
    #[serde(flatten)]
    pub provider: ModelProviderConfig,
    pub portal: Option<ModelProviderPortalView>,
    pub credential_saved: bool,
    pub model_count: usize,
    pub model_discovery_supported: bool,
}

pub fn provider_instance_portal(provider: &ModelProviderConfig) -> Option<ModelProviderPortalView> {
    let template = provider_portal(&provider.provider);
    provider
        .portal_url
        .as_ref()
        .and_then(|url| normalize_provider_portal_url(url).ok())
        .map(|url| ModelProviderPortalView {
            url,
            kind: template.map(|portal| portal.kind.clone()).unwrap_or_else(|| {
                if provider.auth_requirement == crate::domain::types::AuthRequirement::None {
                    ModelProviderPortalKind::Setup
                } else {
                    ModelProviderPortalKind::ApiKey
                }
            }),
        })
        .or_else(|| template.cloned())
}

fn unique_provider_name(settings: &crate::settings::Settings, provider: &str) -> String {
    let base_name = provider_display_name(provider);
    let used = settings
        .model_providers
        .iter()
        .flatten()
        .map(|(_, provider)| provider.name.to_lowercase())
        .collect::<BTreeSet<_>>();
    if !used.contains(&base_name.to_lowercase()) {
        return base_name;
    }
    for suffix in 2.. {
        let candidate = format!("{base_name} {suffix}");
        if !used.contains(&candidate.to_lowercase()) {
            return candidate;
        }
    }
    unreachable!()
}

pub fn list_provider_instances() -> Vec<ModelProviderInstanceView> {
    let settings = load_settings();
    let profiles = settings.model_profiles.unwrap_or_default();
    let mut model_counts = BTreeMap::<&str, usize>::new();
    for profile in profiles.values() {
        if let Some(provider_id) = profile.provider_id.as_deref() {
            *model_counts.entry(provider_id).or_default() += 1;
        }
    }
    let mut providers = settings
        .model_providers
        .unwrap_or_default()
        .into_values()
        .map(|provider| {
            ModelProviderInstanceView {
                credential_saved: provider_credential_present(&provider.id),
                model_count: model_counts.get(provider.id.as_str()).copied().unwrap_or_default(),
                model_discovery_supported: discovery::provider_model_discovery_supported(&provider),
                portal: provider_instance_portal(&provider),
                provider,
            }
        })
        .collect::<Vec<_>>();
    providers.sort_by(|left, right| {
        left.provider
            .name
            .to_lowercase()
            .cmp(&right.provider.name.to_lowercase())
            .then_with(|| left.provider.id.cmp(&right.provider.id))
    });
    providers
}

pub fn catalog_key(profile: &ModelProfile) -> String {
    format!("{}/{}", profile.provider, profile.model)
}

fn generated_profile_id(provider: &str, model: &str, existing: &BTreeSet<String>) -> String {
    let prefix = normalize_slug(&format!("{provider}-{model}"));
    let prefix = if prefix.is_empty() { "model" } else { &prefix };
    loop {
        let suffix = &Uuid::new_v4().simple().to_string()[..8];
        let max_prefix = 64usize.saturating_sub(suffix.len() + 1);
        let mut compact = prefix.chars().take(max_prefix).collect::<String>();
        while compact.ends_with('-') {
            compact.pop();
        }
        let id = format!("{compact}-{suffix}");
        if !existing.contains(&id) {
            return id;
        }
    }
}


fn generated_provider_id(provider: &str, existing: &BTreeSet<String>) -> String {
    let prefix = normalize_slug(provider);
    let prefix = if prefix.is_empty() {
        "provider"
    } else {
        &prefix
    };
    loop {
        let suffix = &Uuid::new_v4().simple().to_string()[..8];
        let id = format!("{prefix}-{suffix}");
        if !existing.contains(&id) {
            return id;
        }
    }
}


pub(crate) fn profile_endpoint_compatibility_issue(
    agent_id: &str,
    profile: &ModelProfile,
) -> Option<(String, String)> {
    if profile.endpoint_path.is_empty() {
        return None;
    }
    protocol_client_base_url(&profile.base_url, &profile.protocol, &profile.endpoint_path)
        .err()
        .map(|error| {
            (
                "model_endpoint_path_unsupported".into(),
                format!(
                    "{agent_id} cannot express this custom Endpoint Path without changing the request target: {error}"
                ),
            )
        })
}

fn materialize_profile_for_agent(
    agent_id: &str,
    profile: &ModelProfile,
) -> Result<ModelProfile, String> {
    let mut materialized = profile.clone();
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    if profile_credential_ref(&settings, &profile.id).is_some()
        && model_credential_route(&settings, agent_id, profile, true)?
            == Some(credential::PreparedCredentialRoute::NativeEnvReference)
    {
        materialized.env_key = Some(managed_env_name(profile));
    }
    if agent_id == "pi" && !materialized.native_ids.contains_key("pi") {
        materialized
            .native_ids
            .insert("pi".into(), generated_pi_provider_id(&settings, profile));
    }
    {
        let provider_name = profile.provider_id.as_ref()
            .and_then(|id| settings.model_providers.as_ref()?.get(id))
            .map(|provider| provider.name.clone())
            .or_else(|| {
                if !profile.provider.is_empty() && profile.provider != "custom" {
                    Some(profile.provider.clone())
                } else {
                    None
                }
            });
        if let Some(name) = provider_name {
            materialized.native_ids.insert("__mux_provider_name".into(), name);
        }
    }
    if matches!(agent_id, "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop") {
        let siblings: &[&str] = match agent_id {
            "opencode" => &["opencode-desktop"],
            "opencode-desktop" => &["opencode"],
            "kilo-code" => &["kilo-desktop"],
            _ => &["kilo-code"],
        };
        let existing = materialized.native_ids.get(agent_id)
            .or_else(|| siblings.iter().find_map(|id| materialized.native_ids.get(*id)));
        if existing.is_none() {
            let id = generated_open_code_provider_id(&settings, profile);
            materialized.native_ids.insert(agent_id.into(), id.clone());
            materialized.native_ids.insert("__mux_generated_opencode_provider".into(), id);
        }
    }
    if agent_id != claude_desktop::AGENT_ID && !profile.endpoint_path.is_empty() {
        materialized.base_url =
            protocol_client_base_url(&profile.base_url, &profile.protocol, &profile.endpoint_path)
                .map_err(|error| {
                    format!(
                        "model_endpoint_path_unsupported: {agent_id} cannot express this custom Endpoint Path without changing the request target: {error}"
                    )
                })?;
        materialized.endpoint_path.clear();
    }
    Ok(materialized)
}

fn default_profile_name(model: &str) -> String {
    let leaf = model.rsplit('/').next().unwrap_or(model);
    let name = leaf
        .split(['-', '_', ':', '.'])
        .filter(|part| !part.is_empty())
        .map(|part| {
            let mut chars = part.chars();
            chars
                .next()
                .map(|first| first.to_uppercase().collect::<String>() + chars.as_str())
                .unwrap_or_default()
        })
        .collect::<Vec<_>>()
        .join(" ");
    if name.is_empty() {
        "Model".into()
    } else {
        name
    }
}

fn unique_profile_name(
    settings: &crate::settings::Settings,
    provider: &str,
    requested: &str,
    excluding_id: Option<&str>,
) -> String {
    let used = settings
        .model_profiles
        .iter()
        .flatten()
        .filter(|(id, profile)| Some(id.as_str()) != excluding_id && profile.provider == provider)
        .map(|(_, profile)| profile.name.to_lowercase())
        .collect::<BTreeSet<_>>();
    if !used.contains(&requested.to_lowercase()) {
        return requested.to_string();
    }
    for index in 2.. {
        let candidate = format!("{requested} {index}");
        if !used.contains(&candidate.to_lowercase()) {
            return candidate;
        }
    }
    unreachable!()
}

fn validate_provider_model_identity(
    settings: &crate::settings::Settings,
    profile: &ModelProfile,
    excluding_id: Option<&str>,
) -> Result<(), String> {
    let Some(provider_id) = profile.provider_id.as_deref() else {
        return Ok(());
    };
    let duplicate = settings
        .model_profiles
        .iter()
        .flatten()
        .any(|(id, candidate)| {
            Some(id.as_str()) != excluding_id
                && candidate.provider_id.as_deref() == Some(provider_id)
                && candidate.model == profile.model
        });
    if duplicate {
        return Err(format!(
            "asset_identity_conflict: Model '{}' already exists in this Provider",
            profile.model
        ));
    }
    Ok(())
}

pub(crate) fn prepare_profile_draft(
    settings: &crate::settings::Settings,
    existing_id: Option<&str>,
    mut profile: ModelProfile,
) -> Result<ModelProfile, String> {
    if let Some(provider_id) = profile.provider_id.as_deref() {
        let provider = settings
            .model_providers
            .as_ref()
            .and_then(|providers| providers.get(provider_id))
            .ok_or_else(|| "asset_operation_stale: Model Provider no longer exists".to_string())?;
        profile.provider = provider.provider.clone();
        profile.base_url = provider.base_url.clone();
        profile.endpoint_path = provider
            .protocols
            .get(&profile.protocol)
            .ok_or_else(|| {
                format!(
                    "model_provider_endpoint_missing: {} does not support {:?}",
                    provider.name, profile.protocol
                )
            })?
            .endpoint_path
            .clone();
    }
    profile.provider = if profile.provider.trim().is_empty() {
        infer_provider(&profile.base_url)
    } else {
        normalize_slug(&profile.provider)
    };
    if profile.provider.is_empty() {
        profile.provider = "custom".into();
    }
    profile.model_vendor = profile
        .model_vendor
        .as_deref()
        .map(normalize_slug)
        .filter(|vendor| !vendor.is_empty())
        .or_else(|| infer_model_vendor(&profile.provider, &profile.model));
    match existing_id {
        Some(existing_id) => {
            if profile.id.is_empty() {
                profile.id = existing_id.to_string();
            }
            if profile.id != existing_id {
                return Err("asset_identity_change: Model Profile id cannot change".into());
            }
            let existing = settings
                .model_profiles
                .as_ref()
                .and_then(|profiles| profiles.get(existing_id))
                .ok_or_else(|| {
                    "asset_operation_stale: Model Profile no longer exists".to_string()
                })?;
            // Agent-native identities are evidence created only by the explicit
            // adoption flow. Ordinary metadata edits, including switching the
            // Provider relationship, cannot rewrite that evidence.
            profile.native_ids = existing.native_ids.clone();
        }
        None => {
            if !profile.id.is_empty() {
                return Err("invalid_asset: Model Profile id is generated by Arca".into());
            }
            if !profile.native_ids.is_empty() {
                return Err(
                    "invalid_asset: Agent-native identities require explicit adoption".into(),
                );
            }
            let existing = settings
                .model_profiles
                .iter()
                .flatten()
                .map(|(id, _)| id.clone())
                .collect();
            profile.id = generated_profile_id(&profile.provider, &profile.model, &existing);
            if profile.provider_id.is_none() {
                let existing_provider_ids = settings
                    .model_providers
                    .iter()
                    .flatten()
                    .map(|(id, _)| id.clone())
                    .collect();
                profile.provider_id = Some(generated_provider_id(
                    &profile.provider,
                    &existing_provider_ids,
                ));
            }
        }
    }
    if profile.endpoint_path.is_empty() {
        profile.endpoint_path = profile.protocol.default_endpoint_path().into();
    }
    let requested_name = if profile.name.trim().is_empty() {
        default_profile_name(&profile.model)
    } else {
        profile.name.trim().to_string()
    };
    profile.name = unique_profile_name(settings, &profile.provider, &requested_name, existing_id);
    validate_profile(&profile)?;
    validate_provider_model_identity(settings, &profile, existing_id)?;
    Ok(profile)
}



#[derive(Debug, Clone, Serialize)]
pub struct ModelAgentView {
    pub id: String,
    pub name: String,
    /// `managed` or `guided`.
    pub mode: String,
    pub storage_authority: ModelStorageAuthority,
    pub installed: bool,
    pub config_path: String,
    pub config_paths: Vec<String>,
    pub docs: String,
    pub assigned_profile: Option<String>,
    pub assigned_profiles: Vec<String>,
    pub active_profile: Option<String>,
    pub supports_multiple: bool,
    /// False for clients that select a model separately in each conversation.
    pub supports_global_selection: bool,
    /// `keychain-command`, `keychain-export`, `environment-reference`, or `guided`.
    pub credential_mode: String,
    pub credential_capabilities: credential::AgentCredentialCapabilities,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub credential_policies: BTreeMap<String, crate::domain::assets::ModelCredentialPolicy>,
    #[serde(default)]
    pub default_delivery: crate::domain::assets::ApiKeyDelivery,
    #[serde(default)]
    pub available_deliveries: Vec<crate::domain::assets::ApiKeyDelivery>,
    pub supported_protocols: Vec<ModelProtocol>,
    pub note: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ModelApplyResult {
    pub agent: String,
    pub profile: String,
    pub files: Vec<String>,
    pub restart_required: bool,
    pub message: String,
}

#[derive(Debug)]
pub(crate) enum ModelTargetError {
    /// No target write occurred, or every target write was proven restored.
    ConvergenceFailed(String),
    /// A target may remain partially written or lacks proven cleanup.
    RecoveryRequired(String),
}

impl ModelTargetError {
    pub(crate) fn into_message(self) -> String {
        match self {
            Self::ConvergenceFailed(message) => message,
            Self::RecoveryRequired(message) => format!("target_recovery_required: {message}"),
        }
    }
}

impl From<String> for ModelTargetError {
    fn from(message: String) -> Self {
        Self::ConvergenceFailed(message)
    }
}

impl From<&str> for ModelTargetError {
    fn from(message: &str) -> Self {
        Self::ConvergenceFailed(message.to_string())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ModelObservedState {
    Synced,
    Missing,
    Drifted,
    Conflicted,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExternalModelObservedState {
    Absent,
    Present,
    Conflicted,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum ObservedActiveModel {
    Managed(String),
    External,
    None,
    Conflicted,
}

fn home() -> PathBuf {
    dirs::home_dir().unwrap_or_else(|| PathBuf::from("."))
}

fn config_path(relative: &str) -> PathBuf {
    home().join(relative)
}

pub fn default_config_paths(agent_id: &str) -> Option<Vec<String>> {
    if agent_id == claude_desktop::AGENT_ID {
        return Some(claude_desktop::default_paths());
    }
    if let Some(profile) = crate::resources::deepseek_harness::default_profile(agent_id) {
        return Some(vec![crate::resources::deepseek_harness::profile_path(profile)]);
    }
    let paths: &[&str] = match agent_id {
        "claude-code" => &["~/.claude/settings.json"],
        "codex" => &["~/.codex/config.toml"],
        "grok-build" => &["~/.grok/config.toml"],
        "pi" => &["~/.pi/agent/models.json", "~/.pi/agent/settings.json"],
        "opencode" | "opencode-desktop" => &["~/.config/opencode/opencode.json"],
        "kilo-code" => &["~/.config/kilo/kilo.jsonc"],
        "kilo-desktop" => &["~/Library/Application Support/Kilo Desktop/plugins/kilo-server/runtime/config/kilo/kilo.jsonc"],
        "qwen-code" => &["~/.qwen/settings.json"],
        "qoder-desktop" | "qoder-cli" => &["~/.qoder/settings.json"],
        "zcode" => &["~/.zcode/v2/config.json"],
        "crush" => &["~/.config/crush/crush.json"],
        "mistral-vibe" => &["~/.vibe/config.toml"],
        "hermes" => &["~/.hermes/config.yaml"],
        "factory-droid" => &["~/.factory/settings.json"],
        "goose" => &["~/Library/Application Support/Block/goose/config/config.yaml"],
        "minimax-code" => &["~/.mavis/config.yaml"],
        "kimi-code" | "kimi-code-desktop" => &["~/.kimi-code/config.toml"],
        _ => return None,
    };
    Some(paths.iter().map(|path| (*path).to_string()).collect())
}

pub fn normalize_config_paths(paths: &[String], expected: usize) -> Result<Vec<String>, String> {
    if paths.len() != expected {
        return Err(format!("Model 配置需要 {expected} 个路径"));
    }
    let normalized = paths
        .iter()
        .map(|path| {
            let path = collapse_home(path.trim());
            if !path.starts_with("~/") {
                return Err("Model 配置路径必须位于用户目录".into());
            }
            if path[2..]
                .split('/')
                .any(|component| component.is_empty() || matches!(component, "." | ".."))
            {
                return Err(format!("Model 配置路径不安全: {path}"));
            }
            Ok(path)
        })
        .collect::<Result<Vec<_>, String>>()?;
    let mut distinct = BTreeSet::new();
    if normalized
        .iter()
        .map(|path| expand_tilde(path))
        .any(|path| !distinct.insert(path))
    {
        return Err("model_config_paths_not_distinct: Model 配置角色必须使用不同的展开路径".into());
    }
    Ok(normalized)
}

pub(crate) fn configured_path_strings_checked(
    settings: &crate::settings::Settings,
    agent_id: &str,
) -> Result<Option<Vec<String>>, String> {
    let Some(defaults) = default_config_paths(agent_id) else {
        return Ok(None);
    };
    let expected = defaults.len();
    let paths = settings
        .agent_config_paths
        .as_ref()
        .and_then(|overrides| overrides.get(agent_id))
        .and_then(|path_override| path_override.model_paths.clone())
        .unwrap_or(defaults);
    if let [path] = paths.as_slice() {
        if crate::resources::deepseek_harness::default_profile(agent_id).is_some() {
            let expanded = expand_tilde(path);
            if let Ok(profile) = crate::resources::deepseek_harness::agent_profile_at(agent_id, &expanded) {
                // A deliberately relocated DSH_HOME can live outside HOME.
                return Ok(Some(vec![crate::resources::deepseek_harness::profile_path(profile)]));
            }
        }
    }
    let normalized = normalize_config_paths(&paths, expected)?;
    if agent_id == claude_desktop::AGENT_ID {
        let expanded = normalized
            .iter()
            .map(|path| expand_tilde(path))
            .collect::<Vec<_>>();
        claude_desktop::validate_paths(&expanded)?;
    }
    Ok(Some(normalized))
}

fn configured_path_strings(
    settings: &crate::settings::Settings,
    agent_id: &str,
) -> Option<Vec<String>> {
    configured_path_strings_checked(settings, agent_id)
        .ok()
        .flatten()
}

fn configured_paths(agent_id: &str) -> Option<Vec<PathBuf>> {
    configured_path_strings(&load_settings(), agent_id).map(|paths| {
        paths
            .iter()
            .map(|path| expand_tilde(path))
            .collect::<Vec<_>>()
    })
}

fn path_view(settings: &crate::settings::Settings, agent_id: &str) -> (String, Vec<String>) {
    let paths = configured_path_strings(settings, agent_id).unwrap_or_default();
    (paths.join(" + "), paths)
}

fn profile_credential_command(agent_id: &str, profile: &ModelProfile) -> Vec<String> {
    let executable = crate::application::agent_launch::credential_cli_path()
        .unwrap_or_else(|_| PathBuf::from("/Applications/Arca.app/Contents/MacOS/arca"));
    vec![
        executable.to_string_lossy().into_owned(),
        "credential".into(),
        "resolve".into(),
        "--agent".into(),
        agent_id.into(),
        "--profile".into(),
        profile.id.clone(),
    ]
}

fn shell_quote(value: &str) -> String {
    format!("'{}'", value.replace('\'', "'\\''"))
}

fn profile_credential_shell_command(agent_id: &str, profile: &ModelProfile) -> String {
    profile_credential_command(agent_id, profile)
        .iter()
        .map(|value| shell_quote(value))
        .collect::<Vec<_>>()
        .join(" ")
}

#[cfg(target_os = "macos")]
fn read_credential_service_checked(service: &str) -> Result<Option<Vec<u8>>, String> {
    read_credential_service_with_authorization(service, true)
}

#[cfg(target_os = "macos")]
fn read_credential_service_with_authorization(service: &str, authorize: bool) -> Result<Option<Vec<u8>>, String> {
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            #[cfg(test)]
            if let Some(error) = TEST_CREDENTIAL_READ_ERROR.with(|slot| slot.borrow().clone()) {
                return Err(error);
            }
            return Ok(TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .get(&test_credential_key(service))
                .cloned());
        }
    }
    keychain::password_with_ui(service, KEYCHAIN_ACCOUNT, authorize)
}

#[cfg(not(target_os = "macos"))]
fn read_credential_service_checked(service: &str) -> Result<Option<Vec<u8>>, String> {
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            #[cfg(test)]
            if let Some(error) = TEST_CREDENTIAL_READ_ERROR.with(|slot| slot.borrow().clone()) {
                return Err(error);
            }
            return Ok(TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .get(&test_credential_key(service))
                .cloned());
        }
    }
    let _ = service;
    Ok(None)
}

/// Authoritative metadata-only lookup. Bootstrap must not read every stored
/// secret merely to decide whether a Provider needs credential migration.
fn credential_service_exists_checked(service: &str) -> Result<bool, String> {
    // TestHome sets this marker specifically to isolate probes from the real
    // machine. Never consult the user's Keychain from a test process.
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            return Ok(TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .contains_key(&test_credential_key(service)));
        }
    }
    #[cfg(target_os = "macos")]
    {
        keychain::revision(service, KEYCHAIN_ACCOUNT).map(|revision| revision.is_some())
    }
    #[cfg(not(target_os = "macos"))]
    Ok(false)
}

/// Presentation-only presence; mutation and migration use the checked result.
fn credential_service_exists(service: &str) -> bool {
    credential_service_exists_checked(service).unwrap_or(false)
}

#[cfg(target_os = "macos")]
fn set_credential_service(service: &str, credential: &[u8]) -> Result<(), String> {
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .insert(test_credential_key(service), credential.to_vec());
            return Ok(());
        }
    }
    if credential.contains(&b'\n') || credential.contains(&b'\r') {
        return Err("API key cannot contain a newline".into());
    }
    keychain::set_password(service, KEYCHAIN_ACCOUNT, credential)
}

#[cfg(not(target_os = "macos"))]
fn set_credential_service(service: &str, credential: &[u8]) -> Result<(), String> {
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .insert(test_credential_key(service), credential.to_vec());
            return Ok(());
        }
    }
    let _ = (service, credential);
    Err("secure model credentials are currently supported on macOS only".into())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum CredentialDeleteOutcome {
    Deleted,
    NotFound,
}

#[cfg(target_os = "macos")]
fn delete_credential_service_authoritative(
    service: &str,
) -> Result<CredentialDeleteOutcome, String> {
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            #[cfg(test)]
            if let Some(error) = test_credential_delete_error() {
                return Err(error);
            }
            let deleted = TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .remove(&test_credential_key(service))
                .is_some();
            return Ok(if deleted {
                CredentialDeleteOutcome::Deleted
            } else {
                CredentialDeleteOutcome::NotFound
            });
        }
    }
    delete_native_credential_service(service)
}

#[cfg(target_os = "macos")]
fn delete_native_credential_service(service: &str) -> Result<CredentialDeleteOutcome, String> {
    let output = Command::new("/usr/bin/security")
        .args([
            "delete-generic-password",
            "-s",
            service,
            "-a",
            KEYCHAIN_ACCOUNT,
        ])
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output()
        .map_err(|error| format!("failed to start macOS Keychain helper: {error}"))?;
    if output.status.success() {
        Ok(CredentialDeleteOutcome::Deleted)
    } else if output.status.code() == Some(44) {
        // `security` returns errSecItemNotFound (-25300) modulo the Unix
        // process-status byte. No other helper failure is treated as absence.
        Ok(CredentialDeleteOutcome::NotFound)
    } else {
        Err(format!(
            "failed to remove API key from macOS Keychain: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        ))
    }
}

#[cfg(not(target_os = "macos"))]
fn delete_credential_service_authoritative(
    service: &str,
) -> Result<CredentialDeleteOutcome, String> {
    #[cfg(any(test, debug_assertions))]
    {
        if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
            #[cfg(test)]
            if let Some(error) = test_credential_delete_error() {
                return Err(error);
            }
            let deleted = TEST_CREDENTIALS
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .remove(&test_credential_key(service))
                .is_some();
            return Ok(if deleted {
                CredentialDeleteOutcome::Deleted
            } else {
                CredentialDeleteOutcome::NotFound
            });
        }
    }
    let _ = service;
    Ok(CredentialDeleteOutcome::NotFound)
}

fn delete_credential_service(service: &str) -> Result<(), String> {
    delete_credential_service_authoritative(service).map(|_| ())
}

fn create_credential_service(service: &str, credential: &[u8]) -> Result<(), String> {
    #[cfg(any(test, debug_assertions))]
    if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some() {
        let mut values = TEST_CREDENTIALS.lock().unwrap_or_else(|error| error.into_inner());
        let entry = values.entry(test_credential_key(service));
        match entry {
            std::collections::btree_map::Entry::Vacant(entry) => {
                entry.insert(credential.to_vec());
                return Ok(());
            }
            std::collections::btree_map::Entry::Occupied(_) => {
                return Err("credential_store_conflict: Keychain entry already exists".into());
            }
        }
    }
    #[cfg(target_os = "macos")]
    { keychain::create_password(service, KEYCHAIN_ACCOUNT, credential) }
    #[cfg(not(target_os = "macos"))]
    { let _ = (service, credential); Err("credential_store_unavailable: Keychain requires macOS".into()) }
}

fn profile_credential_ref<'a>(settings: &'a crate::settings::Settings, profile_id: &str)
    -> Option<&'a crate::domain::credentials::CredentialReference>
{
    let profile = settings.model_profiles.as_ref()?.get(profile_id)?;
    credential_service::provider_for_profile(settings, profile)?.credential.as_ref()
}

fn read_credential_checked(profile_id: &str) -> Result<Option<Vec<u8>>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    profile_credential_ref(&settings, profile_id)
        .map(|reference| credential_service::read_reference(&settings, reference).map(|value| value.to_vec()))
        .transpose()
}

fn read_runtime_provider_credential(provider_id: &str) -> Result<Option<Vec<u8>>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let provider = settings.model_providers.as_ref().and_then(|providers| providers.get(provider_id))
        .ok_or_else(|| "model_provider_not_found: Provider no longer exists".to_string())?;
    credential_service::read_provider(&settings, provider).map(|value| value.map(|key| key.to_vec()))
}

fn credential_exists(profile_id: &str) -> bool {
    profile_credential_ref(&load_settings(), profile_id).is_some()
}

fn validate_profile(profile: &ModelProfile) -> Result<(), String> {
    let valid_id = !profile.id.is_empty()
        && profile.id.len() <= 64
        && profile.id.bytes().enumerate().all(|(index, byte)| {
            byte.is_ascii_lowercase()
                || byte.is_ascii_digit()
                || (index > 0 && matches!(byte, b'-' | b'_' | b'.'))
        });
    if !valid_id {
        return Err("profile id must be 1-64 lowercase letters, digits, '.', '_' or '-'".into());
    }
    if profile.name.trim().is_empty() {
        return Err("profile name is required".into());
    }
    if profile.provider.is_empty() || normalize_slug(&profile.provider) != profile.provider {
        return Err("provider must be a lowercase identifier".into());
    }
    if profile.model.trim().is_empty() {
        return Err("model id is required".into());
    }
    normalize_provider_base_url(&profile.base_url)?;
    if !profile.endpoint_path.is_empty() {
        full_request_url(&profile.base_url, &profile.endpoint_path)?;
    }
    if profile.context_window == Some(0) || profile.max_output_tokens == Some(0) {
        return Err("token limits must be greater than zero".into());
    }
    if let Some(env_key) = profile.env_key.as_deref() {
        let mut bytes = env_key.bytes();
        let valid = bytes
            .next()
            .is_some_and(|byte| byte.is_ascii_alphabetic() || byte == b'_')
            && bytes.all(|byte| byte.is_ascii_alphanumeric() || byte == b'_');
        if !valid {
            return Err(
                "environment variable name must start with a letter or '_' and contain only letters, digits, or '_'"
                    .into(),
            );
        }
    }
    Ok(())
}

pub(crate) fn validate_provider_config(provider: &ModelProviderConfig) -> Result<(), String> {
    let valid_id = !provider.id.is_empty()
        && provider.id.len() <= 64
        && provider.id.bytes().enumerate().all(|(index, byte)| {
            byte.is_ascii_lowercase()
                || byte.is_ascii_digit()
                || (index > 0 && matches!(byte, b'-' | b'_' | b'.'))
        });
    if !valid_id {
        return Err("Provider id must be a stable lowercase identifier".into());
    }
    if provider.name.trim().is_empty() {
        return Err("Provider name is required".into());
    }
    if provider.provider.is_empty() || normalize_slug(&provider.provider) != provider.provider {
        return Err("Provider type must be a lowercase identifier".into());
    }
    normalize_provider_base_url(&provider.base_url)?;
    if let Some(model_catalog_url) = provider.model_catalog_url.as_deref() {
        normalize_model_catalog_url(model_catalog_url)?;
    }
    if let Some(portal_url) = provider.portal_url.as_deref() {
        normalize_provider_portal_url(portal_url)?;
    }
    if provider.protocols.is_empty() {
        return Err("Provider must enable at least one protocol".into());
    }
    for protocol in provider.protocols.values() {
        full_request_url(&provider.base_url, &protocol.endpoint_path)?;
    }
    if provider.auth_requirement == AuthRequirement::None && provider.credential.is_some() {
        return Err("credential_not_required: unauthenticated Providers do not use an API Key".into());
    }
    if provider.provider == "blockrun" && provider.auth_requirement != AuthRequirement::None {
        return Err("credential_not_required: BlockRun Free uses the anonymous API".into());
    }
    Ok(())
}

pub(crate) fn provider_profiles(
    settings: &crate::settings::Settings,
    provider: &ModelProviderConfig,
) -> Result<BTreeMap<String, ModelProfile>, String> {
    validate_provider_config(provider)?;
    let linked = settings
        .model_profiles
        .iter()
        .flatten()
        .filter(|(_, profile)| profile.provider_id.as_deref() == Some(provider.id.as_str()))
        .collect::<Vec<_>>();
    let missing = linked
        .iter()
        .filter(|(_, profile)| !provider.protocols.contains_key(&profile.protocol))
        .map(|(_, profile)| profile.name.clone())
        .collect::<Vec<_>>();
    if !missing.is_empty() {
        return Err(format!(
            "model_provider_protocol_in_use: cannot disable protocols used by Models: {}",
            missing.join(", ")
        ));
    }
    let profiles = linked
        .into_iter()
        .map(|(id, profile)| {
            let protocol = provider
                .protocols
                .get(&profile.protocol)
                .expect("missing protocol was checked");
            let mut profile = profile.clone();
            profile.provider = provider.provider.clone();
            profile.base_url = provider.base_url.clone();
            profile.endpoint_path = protocol.endpoint_path.clone();
            validate_profile(&profile)?;
            Ok((id.clone(), profile))
        })
        .collect::<Result<BTreeMap<_, _>, String>>()?;
    Ok(profiles)
}

pub(crate) fn prepare_provider_draft(
    settings: &crate::settings::Settings,
    existing_id: Option<&str>,
    mut provider: ModelProviderConfig,
) -> Result<ModelProviderConfig, String> {
    provider.name = provider.name.trim().to_string();
    provider.provider = normalize_slug(&provider.provider);
    provider.base_url = normalize_provider_base_url(&provider.base_url)?;
    provider.model_catalog_url = provider
        .model_catalog_url
        .map(|value| normalize_model_catalog_url(&value))
        .transpose()?;
    provider.portal_url = provider.portal_url
        .map(|value| normalize_provider_portal_url(&value))
        .transpose()?;
    provider.protocols = provider
        .protocols
        .into_iter()
        .map(|(protocol, config)| {
            normalize_endpoint_path(&config.endpoint_path)
                .map(|endpoint_path| (protocol, ModelProviderProtocolConfig { endpoint_path }))
        })
        .collect::<Result<_, _>>()?;
    // A draft can never bind a caller-supplied locator. Keep the current
    // reference from the authoritative registry until a write succeeds.
    provider.credential = None;
    match existing_id {
        Some(existing_id) => {
            if provider.id.is_empty() {
                provider.id = existing_id.to_string();
            }
            if provider.id != existing_id {
                return Err("asset_identity_change: Model Provider id cannot change".into());
            }
            let existing = settings
                .model_providers
                .as_ref()
                .and_then(|providers| providers.get(existing_id))
                .ok_or_else(|| {
                    "asset_operation_stale: Model Provider no longer exists".to_string()
                })?;
            if existing.provider != provider.provider {
                return Err("asset_identity_change: Model Provider type cannot change".into());
            }
            if provider.auth_requirement != AuthRequirement::None {
                provider.credential = existing.credential.clone();
            }
        }
        None => {
            if !provider.id.is_empty() {
                return Err("invalid_asset: Model Provider id is generated by Arca".into());
            }
            // The name is unique in the registry. Keep the same identity
            // when a first save is retried in a fresh process.
            let identity = Sha256::digest(provider.name.to_ascii_lowercase().as_bytes());
            provider.id = format!("{}-{}", provider.provider, hex::encode(&identity[..12]));
            if settings.model_providers.as_ref().is_some_and(|providers| providers.contains_key(&provider.id)) {
                return Err("asset_identity_conflict: Model Provider already exists".into());
            }
        }
    }
    if settings
        .model_providers
        .iter()
        .flatten()
        .any(|(id, candidate)| {
            id != &provider.id && candidate.name.eq_ignore_ascii_case(&provider.name)
        })
    {
        return Err("asset_identity_conflict: Model Provider name already exists".into());
    }
    validate_provider_config(&provider)?;
    Ok(provider)
}

pub(crate) fn save_provider_bundle(
    provider: ModelProviderConfig,
    profiles: BTreeMap<String, ModelProfile>,
) -> Result<(), String> {
    validate_provider_config(&provider)?;
    mutate_settings(|settings| {
        settings
            .model_providers
            .get_or_insert_default()
            .insert(provider.id.clone(), provider);
        settings
            .model_profiles
            .get_or_insert_default()
            .extend(profiles);
    })
    .map_err(|error| error.to_string())
}

pub(crate) fn credential_snapshot_for_observation(profile_id: &str) -> Result<Option<Vec<u8>>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let Some(reference) = profile_credential_ref(&settings, profile_id) else {
        return Ok(None);
    };
    let store = credential_service::store(&settings, &reference.store_id)?;
    credential_store::read_for_observation(&store, reference)
}

fn private_file_path_hash(path: &Path) -> String {
    hex::encode(Sha256::digest(path.as_os_str().as_encoded_bytes()))
}

pub(crate) fn private_file_snapshot_subject(operation_id: &str, path: &Path) -> String {
    let mut binding = Sha256::new();
    binding.update(operation_id.as_bytes());
    binding.update([0]);
    binding.update(path.as_os_str().as_encoded_bytes());
    format!(
        "{PRIVATE_FILE_SNAPSHOT_SERVICE_PREFIX}.{operation_id}.{}",
        hex::encode(binding.finalize())
    )
}

// Keep accepting the unused trailing bits that the original decoder ignored.
const CREDENTIAL_BASE64: GeneralPurpose = GeneralPurpose::new(
    &alphabet::STANDARD,
    GeneralPurposeConfig::new().with_decode_allow_trailing_bits(true),
);

fn encode_base64(bytes: &[u8]) -> String {
    CREDENTIAL_BASE64.encode(bytes)
}

fn decode_base64(encoded: &str) -> Result<Vec<u8>, ()> {
    CREDENTIAL_BASE64.decode(encoded).map_err(|_| ())
}

pub(crate) fn persist_private_file_snapshot(
    operation_id: &str,
    path: &Path,
    content: &[u8],
) -> Result<String, String> {
    let subject = private_file_snapshot_subject(operation_id, path);
    let content_hash = hex::encode(Sha256::digest(content));
    let mut encoded_content = Zeroizing::new(encode_base64(content));
    let mut payload = Zeroizing::new(format!(
        "{PRIVATE_FILE_SNAPSHOT_VERSION}|{operation_id}|{}|{content_hash}|{}",
        private_file_path_hash(path),
        encoded_content.as_str()
    ));
    encoded_content.zeroize();
    let result = set_credential_service(&subject, payload.as_bytes());
    payload.zeroize();
    result?;
    Ok(subject)
}

pub(crate) fn load_private_file_snapshot(
    operation_id: &str,
    path: &Path,
    expected_content_hash: &str,
) -> Result<Option<Zeroizing<Vec<u8>>>, String> {
    let subject = private_file_snapshot_subject(operation_id, path);
    let Some(payload) = read_credential_service_checked(&subject)? else {
        return Ok(None);
    };
    let payload = Zeroizing::new(payload);
    let text = std::str::from_utf8(payload.as_slice()).map_err(|_| {
        "private_file_snapshot_invalid: private rollback payload is not UTF-8".to_string()
    })?;
    let mut parts = text.split('|');
    let version = parts.next();
    let bound_operation = parts.next();
    let bound_path_hash = parts.next();
    let bound_content_hash = parts.next();
    let encoded_content = parts.next();
    if parts.next().is_some()
        || version != Some(PRIVATE_FILE_SNAPSHOT_VERSION)
        || bound_operation != Some(operation_id)
        || bound_path_hash != Some(private_file_path_hash(path).as_str())
        || bound_content_hash != Some(expected_content_hash)
    {
        return Err(
            "private_file_snapshot_invalid: private rollback payload binding is invalid".into(),
        );
    }
    let mut content = Zeroizing::new(decode_base64(encoded_content.unwrap_or_default()).map_err(
        |_| {
            "private_file_snapshot_invalid: private rollback payload encoding is invalid"
                .to_string()
        },
    )?);
    if hex::encode(Sha256::digest(content.as_slice())) != expected_content_hash {
        content.zeroize();
        return Err(
            "private_file_snapshot_invalid: private rollback payload hash is invalid".into(),
        );
    }
    Ok(Some(content))
}

#[cfg(test)]
pub(crate) fn private_file_snapshot_exists(operation_id: &str, path: &Path) -> bool {
    credential_service_exists(&private_file_snapshot_subject(operation_id, path))
}

pub(crate) fn clear_private_file_snapshot(operation_id: &str, path: &Path) -> Result<(), String> {
    delete_credential_service(&private_file_snapshot_subject(operation_id, path))
}

pub fn list_profiles() -> Vec<ModelProfileView> {
    let settings = load_settings();
    settings.model_profiles.iter().flat_map(|profiles| profiles.values())
        .map(|profile| ModelProfileView {
            catalog_key: catalog_key(profile),
            credential_saved: credential_service::provider_for_profile(&settings, profile)
                .is_some_and(|provider| provider.credential.is_some()),
            profile: profile.clone(),
        })
        .collect()
}

/// Save a model and, for explicit adoption, initialize its Provider.
pub fn save_profile(mut profile: ModelProfile, credential: Option<String>) -> Result<(), String> {
    let _settings_guard = mutation_lock()?;
    validate_profile(&profile)?;
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    validate_provider_model_identity(&settings, &profile, Some(profile.id.as_str()))?;
    let provider_id = profile.provider_id.clone().unwrap_or_else(|| {
        let used = settings.model_providers.iter().flat_map(|providers| providers.keys().cloned()).collect();
        generated_provider_id(&profile.provider, &used)
    });
    profile.provider_id = Some(provider_id.clone());
    let mut provider = settings.model_providers.as_ref().and_then(|providers| providers.get(&provider_id)).cloned()
        .unwrap_or_else(|| ModelProviderConfig {
            id: provider_id.clone(),
            name: unique_provider_name(&settings, &profile.provider),
            provider: profile.provider.clone(),
            base_url: profile.base_url.clone(),
            model_catalog_url: None,
            portal_url: None,
            protocols: BTreeMap::new(),
            auth_requirement: AuthRequirement::Optional,
            credential: None,
        });
    provider.protocols.entry(profile.protocol.clone())
        .or_insert_with(|| ModelProviderProtocolConfig {
            endpoint_path: if profile.endpoint_path.is_empty() {
                profile.protocol.default_endpoint_path().into()
            } else {
                profile.endpoint_path.clone()
            },
        });
    if let Some(key) = credential {
        let key = Zeroizing::new(key);
        let version = Uuid::new_v4().to_string();
        if key.is_empty() {
            provider.credential = None;
        } else {
            provider.credential = Some(credential_service::create_revision(
                &credential_store::keychain_store(), &version, &provider_id, &provider.name, key.as_bytes(),
            )?);
        }
    }
    save_provider_bundle(provider, BTreeMap::from([(profile.id.clone(), profile)]))
}

#[cfg(test)]
pub(crate) fn test_set_profile_credential(profile_id: &str, key: &str) -> Result<(), String> {
    save_profile(profile_for_apply(profile_id)?, Some(key.to_owned()))
}

#[cfg(test)]
pub(crate) fn test_read_profile_credential(profile_id: &str) -> Result<Option<Vec<u8>>, String> {
    read_credential_checked(profile_id)
}

pub fn delete_profile(profile_id: &str) -> Result<(), String> {
    let _settings_guard = mutation_lock()?;
    delete_profile_metadata(profile_id)
}

pub(crate) fn delete_profile_metadata(profile_id: &str) -> Result<(), String> {
    validate_profile_id(profile_id)?;
    mutate_settings(|settings| {
        if let Some(profiles) = settings.model_profiles.as_mut() {
            profiles.remove(profile_id);
        }
        if let Some(assignments) = settings.model_assignments.as_mut() {
            assignments.retain(|_, assigned| assigned != profile_id);
        }
        if let Some(consumptions) = settings.model_consumptions.as_mut() {
            for records in consumptions.values_mut() {
                records.remove(profile_id);
            }
            consumptions.retain(|_, records| !records.is_empty());
        }
    })
    .map_err(|error| error.to_string())
}

pub(crate) fn delete_provider(provider_id: &str) -> Result<(), String> {
    let _settings_guard = mutation_lock()?;
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    if !settings
        .model_providers
        .as_ref()
        .is_some_and(|providers| providers.contains_key(provider_id))
    {
        return Err("asset_operation_stale: Model Provider no longer exists".into());
    }
    let referenced = settings
        .model_profiles
        .iter()
        .flatten()
        .filter(|(_, profile)| profile.provider_id.as_deref() == Some(provider_id))
        .map(|(_, profile)| profile.name.clone())
        .collect::<Vec<_>>();
    if !referenced.is_empty() {
        return Err(format!(
            "model_provider_in_use: delete or switch these Models first: {}",
            referenced.join(", ")
        ));
    }
    mutate_settings(|settings| {
        if let Some(providers) = settings.model_providers.as_mut() {
            providers.remove(provider_id);
        }
    })
    .map_err(|error| error.to_string())
}

pub(crate) fn credential_present(profile_id: &str) -> bool {
    credential_exists(profile_id)
}

pub(crate) fn provider_credential_present(provider_id: &str) -> bool {
    load_settings().model_providers.as_ref().and_then(|providers| providers.get(provider_id))
        .is_some_and(|provider| provider.credential.is_some())
}

/// Read a configured Provider's Keychain value for an explicit reveal action.
///
/// Callers must keep the returned value ephemeral and must not serialize or log it.
pub fn reveal_provider_credential(provider_id: &str) -> Result<String, String> {
    let provider_id = prepare_provider_credential_reveal(provider_id)?;
    execute_provider_credential_reveal(&provider_id)
}

pub(crate) fn prepare_provider_credential_reveal(provider_id: &str) -> Result<String, String> {
    let settings = load_settings();
    if !settings
        .model_providers
        .as_ref()
        .is_some_and(|providers| providers.contains_key(provider_id))
    {
        return Err(format!(
            "model_provider_not_found: Provider '{provider_id}' does not exist"
        ));
    }

    Ok(provider_id.into())
}

pub(crate) fn execute_provider_credential_reveal(provider_id: &str) -> Result<String, String> {
    let credential = read_runtime_provider_credential(provider_id)?
        .ok_or_else(|| {
            format!(
                "model_provider_credential_missing: Provider '{provider_id}' has no API Key"
            )
        })?;
    String::from_utf8(credential).map_err(|_| {
        format!(
            "model_provider_credential_invalid: Provider '{provider_id}' has a non-UTF-8 API Key"
        )
    })
}

/// Return the credential contract that prevents an Agent from consuming a
/// Profile safely. The Agent declares which delivery methods it can consume.
pub(crate) fn profile_credential_issue(
    agent_id: &str,
    _profile: &ModelProfile,
    has_credential: bool,
    delivery: &crate::domain::assets::ApiKeyDelivery,
) -> Option<(&'static str, &'static str)> {
    if !has_credential {
        return None;
    }
    let resolved = credential::resolve_delivery(agent_id, delivery);
    credential::select_delivery(agent_id, &resolved).err().map(|_| (
        "credential_delivery_unsupported",
        "This Agent cannot use the selected credential delivery method.",
    ))
}

fn validate_profile_id(profile_id: &str) -> Result<(), String> {
    let dummy = ModelProfile {
        id: profile_id.into(),
        provider_id: None,
        name: "x".into(),
        provider: "custom".into(),
        model_vendor: None,
        native_ids: Default::default(),
        protocol: ModelProtocol::OpenaiResponses,
        base_url: "http://localhost".into(),
        endpoint_path: String::new(),
        model: "x".into(),
        env_key: None,
        context_window: None,
        max_output_tokens: None,
        reasoning: None,
    };
    validate_profile(&dummy)
}

fn command_exists(names: &[&str]) -> bool {
    let mut directories = std::env::var_os("PATH")
        .map(|path| std::env::split_paths(&path).collect::<Vec<_>>())
        .unwrap_or_default();
    directories.extend([
        crate::paths::system_probe_path("/opt/homebrew/bin"),
        crate::paths::system_probe_path("/usr/local/bin"),
        home().join(".local/bin"),
        home().join(".bun/bin"),
        home().join(".cargo/bin"),
    ]);
    names.iter().any(|name| {
        if Path::new(name).is_absolute() {
            crate::paths::system_probe_path(name).is_file()
        } else {
            directories
                .iter()
                .any(|directory| directory.join(name).is_file())
        }
    })
}

fn agent_installed(names: &[&str], config_locations: &[&str], app_locations: &[&str]) -> bool {
    command_exists(names)
        || config_locations
            .iter()
            .any(|location| config_path(location).exists())
        || app_locations.iter().any(|location| {
            if Path::new(location).is_absolute() {
                crate::paths::system_probe_path(location).exists()
            } else {
                expand_tilde(location).exists()
            }
        })
}

pub fn list_agents() -> Vec<ModelAgentView> {
    let settings = load_settings();
    let assignments = settings.model_assignments.clone().unwrap_or_default();
    let assigned_profiles = |agent_id: &str| {
        settings
            .model_selection(agent_id)
            .profiles
            .into_keys()
            .collect::<Vec<_>>()
    };
    let credential_policies = |agent_id: &str| {
        settings
            .model_selection(agent_id)
            .profiles
            .into_iter()
            .map(|(profile_id, record)| (profile_id, record.credential))
            .collect::<BTreeMap<_, _>>()
    };
    let (claude_config_path, claude_config_paths) = path_view(&settings, "claude-code");
    let (claude_desktop_config_path, claude_desktop_config_paths) =
        path_view(&settings, claude_desktop::AGENT_ID);
    let (codex_config_path, codex_config_paths) = path_view(&settings, "codex");
    let (grok_config_path, grok_config_paths) = path_view(&settings, "grok-build");
    let (pi_config_path, pi_config_paths) = path_view(&settings, "pi");
    let (minimax_config_path, minimax_config_paths) = path_view(&settings, "minimax-code");
    let mut agents = vec![
        ModelAgentView {
            id: "claude-code".into(),
            name: String::new(),
            mode: "managed".into(),
            storage_authority: ModelStorageAuthority::ArcaMapping,
            installed: agent_installed(&["claude"], &[".claude"], &[]),
            config_path: claude_config_path,
            config_paths: claude_config_paths,
            docs: "https://code.claude.com/docs/en/settings".into(),
            assigned_profile: assignments.get("claude-code").cloned(),
            assigned_profiles: assigned_profiles("claude-code"),
            active_profile: assignments.get("claude-code").cloned(),
            supports_multiple: false,
            supports_global_selection: true,
            credential_mode: "keychain-command".into(),
            credential_capabilities: credential::agent_capabilities("claude-code"),
            credential_policies: credential_policies("claude-code"),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![ModelProtocol::AnthropicMessages],
            note: "Anthropic-compatible endpoint; restart the session after applying.".into(),
        },
        ModelAgentView {
            id: claude_desktop::AGENT_ID.into(),
            name: String::new(),
            mode: "managed".into(),
            storage_authority: ModelStorageAuthority::ArcaMapping,
            installed: agent_installed(&[], &[], &["/Applications/Claude.app"]),
            config_path: claude_desktop_config_path,
            config_paths: claude_desktop_config_paths,
            docs: "https://support.claude.com/".into(),
            assigned_profile: assignments.get(claude_desktop::AGENT_ID).cloned(),
            assigned_profiles: assigned_profiles(claude_desktop::AGENT_ID),
            active_profile: assignments.get(claude_desktop::AGENT_ID).cloned(),
            supports_multiple: false,
            supports_global_selection: true,
            credential_mode: "keychain-export".into(),
            credential_capabilities: credential::agent_capabilities(claude_desktop::AGENT_ID),
            credential_policies: credential_policies(claude_desktop::AGENT_ID),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![ModelProtocol::AnthropicMessages],
            note: "Exports the selected Provider credential into Claude's private Profile; restart Claude Desktop after applying.".into(),
        },
        ModelAgentView {
            id: "codex".into(),
            name: String::new(),
            mode: "managed".into(),
            storage_authority: ModelStorageAuthority::ArcaMapping,
            installed: agent_installed(&["codex"], &[".codex"], &["/Applications/Codex.app"]),
            config_path: codex_config_path,
            config_paths: codex_config_paths,
            docs: "https://developers.openai.com/codex/config-advanced".into(),
            assigned_profile: assignments.get("codex").cloned(),
            assigned_profiles: assigned_profiles("codex"),
            active_profile: assignments.get("codex").cloned(),
            supports_multiple: false,
            supports_global_selection: true,
            credential_mode: "keychain-command".into(),
            credential_capabilities: credential::agent_capabilities("codex"),
            credential_policies: credential_policies("codex"),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![ModelProtocol::OpenaiResponses],
            note: "Custom providers currently use the Responses API.".into(),
        },
        ModelAgentView {
            id: "grok-build".into(),
            name: String::new(),
            mode: "managed".into(),
            storage_authority: ModelStorageAuthority::NativeRegistry,
            installed: agent_installed(&["grok"], &[".grok"], &[]),
            config_path: grok_config_path,
            config_paths: grok_config_paths,
            docs: GROK_BUILD_MODEL_DOCS.into(),
            assigned_profile: assignments.get("grok-build").cloned(),
            assigned_profiles: assigned_profiles("grok-build"),
            active_profile: assignments.get("grok-build").cloned(),
            supports_multiple: true,
            supports_global_selection: true,
            credential_mode: "environment-reference".into(),
            credential_capabilities: credential::agent_capabilities("grok-build"),
            credential_policies: credential_policies("grok-build"),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiResponses,
                ModelProtocol::OpenaiCompletions,
            ],
            note: "Arca manages custom model entries and [models].default only; fork_secondary_model remains independent. Authenticated Profiles use an external environment variable reference.".into(),
        },
        ModelAgentView {
            id: "pi".into(),
            name: String::new(),
            mode: "managed".into(),
            storage_authority: ModelStorageAuthority::NativeRegistry,
            installed: agent_installed(&["pi"], &[".pi/agent"], &[]),
            config_path: pi_config_path,
            config_paths: pi_config_paths,
            docs: "https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md".into(),
            assigned_profile: assignments.get("pi").cloned(),
            assigned_profiles: assigned_profiles("pi"),
            active_profile: assignments.get("pi").cloned(),
            supports_multiple: true,
            supports_global_selection: true,
            credential_mode: "keychain-command".into(),
            credential_capabilities: credential::agent_capabilities("pi"),
            credential_policies: credential_policies("pi"),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiResponses,
                ModelProtocol::OpenaiCompletions,
            ],
            note: "Arca updates the custom provider and default model as one transaction.".into(),
        },
        ModelAgentView {
            id: "minimax-code".into(),
            name: String::new(),
            mode: "guided".into(),
            storage_authority: ModelStorageAuthority::Guided,
            installed: agent_installed(
                &["mavis"],
                &[".mavis"],
                &["/Applications/MiniMax Code.app"],
            ),
            config_path: minimax_config_path,
            config_paths: minimax_config_paths,
            docs: MINIMAX_CODE_DOCS.into(),
            assigned_profile: None,
            assigned_profiles: Vec::new(),
            active_profile: None,
            supports_multiple: false,
            supports_global_selection: true,
            credential_mode: "guided".into(),
            credential_capabilities: credential::agent_capabilities("minimax-code"),
            credential_policies: BTreeMap::new(),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiResponses,
                ModelProtocol::OpenaiCompletions,
            ],
            note: "MiniMax Code supports custom providers, but its current config flow stores options.apiKey as plaintext YAML; use its own model configuration flow rather than exporting a Arca Keychain secret.".into(),
        },
        ModelAgentView {
            id: "qoder".into(),
            name: String::new(),
            mode: "guided".into(),
            storage_authority: ModelStorageAuthority::Guided,
            installed: agent_installed(
                &[],
                &["Library/Application Support/Qoder"],
                &["/Applications/Qoder.app"],
            ),
            config_path: String::new(),
            config_paths: Vec::new(),
            docs: QODER_DOCS.into(),
            assigned_profile: None,
            assigned_profiles: Vec::new(),
            active_profile: None,
            supports_multiple: false,
            supports_global_selection: true,
            credential_mode: "guided".into(),
            credential_capabilities: credential::agent_capabilities("qoder"),
            credential_policies: BTreeMap::new(),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: Vec::new(),
            note: "请在 Qoder Settings → Models 中添加和切换自定义模型。Arca 当前提供配置引导，不自动写入模型。".into(),
        },
        ModelAgentView {
            id: "warp".into(),
            name: String::new(),
            mode: "guided".into(),
            storage_authority: ModelStorageAuthority::Guided,
            installed: crate::paths::system_probe_path("/Applications/Warp.app/Contents/Info.plist").is_file()
                || home().join("Applications/Warp.app/Contents/Info.plist").is_file(),
            config_path: String::new(),
            config_paths: Vec::new(),
            docs: WARP_MODEL_DOCS.into(),
            assigned_profile: None,
            assigned_profiles: Vec::new(),
            active_profile: None,
            supports_multiple: true,
            supports_global_selection: false,
            credential_mode: "guided".into(),
            credential_capabilities: credential::agent_capabilities("warp"),
            credential_policies: BTreeMap::new(),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![ModelProtocol::OpenaiCompletions],
            note: "在 Warp 设置中搜索 inference endpoint，填写公网 HTTPS Base URL、API Key 和 Model ID，可添加多个模型；保存后在会话的模型选择器中选用。API Key 由 Warp 保存在设备安全存储中，Arca 当前提供原生配置引导。".into(),
        },
        {
            let mut view = managed_agent_view(
                &settings, "zcode", &[], &[".zcode/v2"],
                "https://zcode.z.ai/cn/docs/configuration",
                "支持 ZCode 自定义 Chat Completions 多模型。添加后重启 ZCode，在会话中选择模型；API Key 仅按显式明文交付策略写入私有配置。",
            );
            view.installed = agent_installed(&[], &[".zcode/v2"], &["/Applications/ZCode.app"]);
            view.credential_mode = "explicit-plaintext".into();
            view.active_profile = None;
            view.assigned_profile = None;
            view
        },
        {
            let mut view = managed_agent_view(
                &settings, "qoder-desktop", &[], &[],
                QODER_DESKTOP_DOCS,
                "支持 Qoder Desktop 0.1.8 的自定义端点和多模型。添加后重启 Qoder，在会话中选择模型；API Key 按下方策略交付。与 Qoder CLI 共用 settings.json。",
            );
            view.installed = agent_installed(&[], &[], &["/Applications/Qoder.app"]);
            view.supports_global_selection = supports_global_model_selection("qoder-desktop");
            view.active_profile = None;
            view.assigned_profile = None;
            view
        },
        managed_agent_view(
            &settings, "qoder-cli", &["qoder", "qodercli"], &[],
            QODER_CLI_DOCS,
            "支持 Qoder CLI 1.1.50 起的自定义端点、多模型和当前模型切换。重启 CLI 后生效；API Key 使用环境变量引用，启动 CLI 时须提供该变量。与 Desktop 共用 settings.json。",
        ),
        managed_agent_view(
            &settings, "opencode", &["opencode"], &[".config/opencode"],
            "https://opencode.ai/docs/models/",
            "原生 provider/models 与 model；API Key 只写 {env:VAR} 引用。",
        ),
        {
            let mut view = managed_agent_view(
                &settings, "opencode-desktop", &[], &[],
                "https://opencode.ai/docs/models/",
                "与 OpenCode CLI 共用本机全局配置和默认模型；桌面端使用独立的 Arca 模型条目。重启本地服务后生效，远程服务需在对应主机配置。",
            );
            view.installed = crate::paths::system_probe_path("/Applications/OpenCode.app/Contents/Info.plist").is_file()
                || home().join("Applications/OpenCode.app/Contents/Info.plist").is_file();
            view
        },
        managed_agent_view(
            &settings, "kilo-code", &["kilo"], &[".config/kilo"],
            "https://kilo.ai/docs/code-with-ai/agents/custom-models",
            "原生 provider/models 与 model；API Key 只写 {env:VAR} 引用。",
        ),
        {
            let mut view = managed_agent_view(
                &settings, "kilo-desktop", &[], &[],
                "https://kilo.ai/docs/desktop/settings/ai",
                "管理 Kilo Desktop 独立运行配置中的自定义模型；添加后重启 Kilo，并在会话中选择模型。API Key 使用环境变量或文件引用，不向配置导出 Keychain 密钥。",
            );
            view.installed = crate::paths::system_probe_path("/Applications/Kilo.app/Contents/Info.plist").is_file()
                || home().join("Applications/Kilo.app/Contents/Info.plist").is_file();
            view
        },
        managed_agent_view(
            &settings, "qwen-code", &["qwen"], &[".qwen"],
            "https://qwenlm.github.io/qwen-code-docs/en/users/configuration/model-providers/",
            "原生 modelProviders；API Key 由 envKey 指向外部环境变量。",
        ),
        managed_agent_view(
            &settings, "crush", &["crush"], &[".config/crush"],
            "https://github.com/charmbracelet/crush",
            "原生 providers 与 models.large；不会改 small 等辅助槽位。",
        ),
        managed_agent_view(
            &settings, "mistral-vibe", &["vibe"], &[".vibe"],
            "https://docs.mistral.ai/vibe/code/cli/api-keys-profiles",
            "原生 providers/models 与 active_model；API Key 由 api_key_env_var 引用。",
        ),
        managed_agent_view(
            &settings, "hermes", &["hermes"], &[".hermes"],
            "https://hermes-agent.nousresearch.com/docs/user-guide/configuring-models",
            "原生命名 custom provider、model_aliases 与主模型指针；辅助任务模型保持独立。",
        ),
        managed_agent_view(
            &settings, "factory-droid", &["droid"], &[".factory"],
            "https://docs.factory.ai/cli/byok/overview",
            "原生 customModels 与 model；API Key 只写 ${VAR} 引用。",
        ),
        managed_agent_view(
            &settings, "goose", &["goose"], &["Library/Application Support/Block/goose"],
            "https://block.github.io/goose/docs/getting-started/providers",
            "原生 providers/active_provider 与 declarative custom provider；密钥由外部环境变量提供。",
        ),
    ];
    for (id, profile) in [("deepseek-harness", "web"), ("deepseek-harness-desktop", "desktop")] {
        let mut view = managed_agent_view(
            &settings, id, if profile == "web" { &["dsh"] } else { &[] }, &[],
            "https://github.com/deepseek-ai/deepseek-harness/blob/fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159/docs/user/guide/providers.md",
            "Models 使用选中的 Harness Profile。Web、Desktop、Headless 和 ACP 可设置新会话默认模型，SDK 由调用方在初始化时选择。支持三种自定义 API，API Key 由 Harness 通过环境变量或原生凭据引用解析。",
        );
        if profile == "desktop" {
            view.installed = agent_installed(&[], &[], &["/Applications/DeepSeek Harness.app", "~/Applications/DeepSeek Harness.app"]);
        } else {
            view.installed |= expand_tilde(&crate::resources::deepseek_harness::profile_path(profile)).parent().is_some_and(|dir| dir.join("package.json").is_file());
        }
        agents.push(view);
    }
    // Both clients share native providers, but their api_key/env fields contain
    // literal credentials. Do not advertise an environment-reference writer.
    for (id, commands, apps, docs, note) in [
        (
            "kimi-code", vec!["kimi"], vec![],
            "https://www.kimi.com/code/docs/en/kimi-code-cli/configuration/providers.html",
            "请在 Kimi /provider 中配置模型。providers.env 保存的是凭据值，不是系统环境变量引用；Arca 不向此文件导出 Keychain 密钥。",
        ),
        (
            "kimi-code-desktop", vec![],
            vec!["/Applications/Kimi Code.app", "~/Applications/Kimi Code.app"],
            "https://www.kimi.com/code/docs/en/kimi-code-desktop/getting-started.html",
            "请在 Kimi Settings → Providers 中配置模型，再从会话选择。与 CLI 共用 config.toml；当前凭据字段要求明文值，Arca 不自动写入。",
        ),
    ] {
        let (config_path, config_paths) = path_view(&settings, id);
        agents.push(ModelAgentView {
            id: id.into(),
            name: String::new(),
            mode: "guided".into(),
            storage_authority: ModelStorageAuthority::Guided,
            installed: agent_installed(&commands, &[], &apps),
            config_path,
            config_paths,
            docs: docs.into(),
            assigned_profile: None,
            assigned_profiles: Vec::new(),
            active_profile: None,
            supports_multiple: true,
            supports_global_selection: false,
            credential_mode: "guided".into(),
            credential_capabilities: credential::agent_capabilities(id),
            credential_policies: BTreeMap::new(),
            default_delivery: Default::default(),
            available_deliveries: Vec::new(),
            supported_protocols: vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiResponses,
                ModelProtocol::OpenaiCompletions,
                ModelProtocol::GeminiGenerateContent,
            ],
            note: note.into(),
        });
    }
    // Display identity belongs to the shared Agent catalog, not capability adapters.
    let definitions = crate::agents::builtin_agents();
    for agent in &mut agents {
        agent.name = definitions.get(&agent.id)
            .and_then(|definition| definition.name.clone())
            .unwrap_or_else(|| agent.id.clone());
        let selection = settings.model_selection(&agent.id);
        agent.default_delivery = selection.default_delivery.clone();
        agent.available_deliveries = credential::available_deliveries(&agent.id);
    }
    agents
}

/// Desktop has per-conversation selection; CLI settings.model is not its current model.
pub(crate) fn supports_global_model_selection(agent_id: &str) -> bool {
    if crate::resources::deepseek_harness::default_profile(agent_id).is_some() {
        return crate::settings::load_agent_preferences().map_or(true, |settings| {
            harness_has_global_model_selection(&settings, agent_id)
        });
    }
    !matches!(agent_id, "qoder-desktop" | "zcode" | "kilo-desktop" | "warp")
}

fn harness_has_global_model_selection(settings: &crate::settings::Settings, agent_id: &str) -> bool {
    let default_entry = configured_path_strings(settings, agent_id).and_then(|paths| {
        let path = expand_tilde(paths.first()?);
        crate::resources::deepseek_harness::profile_model_default_entry(&path).ok()
    });
    !matches!(default_entry, Some(None))
}

pub(crate) fn can_replace_harness_profile_default(agent_id: &str) -> bool {
    crate::resources::deepseek_harness::default_profile(agent_id).is_some()
        && configured_paths(agent_id).is_some_and(|paths| {
            paths.first().is_some_and(|path| adapters::can_replace_deepseek_harness_default(path))
        })
}

pub(crate) fn validate_harness_provider_registry(
    settings: &crate::settings::Settings, agent_id: &str,
) -> Result<(), String> {
    if crate::resources::deepseek_harness::default_profile(agent_id).is_none() {
        return Ok(());
    }
    let paths = configured_path_strings_checked(settings, agent_id)?
        .ok_or("DeepSeek Harness profile path is unavailable")?;
    let path = expand_tilde(&paths[0]);
    adapters::guard_deepseek_harness_registry(&path)
        .and_then(|()| adapters::read_deepseek_harness_registry(&path).map(|_| ()))
        .map_err(|error| format!("deepseek_harness_model_registry_unavailable: {error}"))
}

pub(crate) fn normalize_model_selection(agent_id: &str, selection: &mut crate::domain::assets::ModelAgentSelection) {
    if supports_global_model_selection(agent_id) {
        selection.normalize_active();
    } else {
        selection.active_profile_id = None;
    }
}

fn managed_agent_view(
    settings: &crate::settings::Settings,
    id: &str,
    commands: &[&str],
    config_locations: &[&str],
    docs: &str,
    note: &str,
) -> ModelAgentView {
    let (config_path, config_paths) = path_view(settings, id);
    let selection = settings.model_selection(id);
    let credential_policies = selection
        .profiles
        .iter()
        .map(|(profile_id, record)| (profile_id.clone(), record.credential.clone()))
        .collect();
    ModelAgentView {
        id: id.into(),
        name: String::new(),
        mode: "managed".into(),
        storage_authority: ModelStorageAuthority::NativeRegistry,
        installed: agent_installed(commands, config_locations, &[]),
        config_path,
        config_paths,
        docs: docs.into(),
        assigned_profile: selection.active_profile_id.clone(),
        assigned_profiles: selection.profiles.keys().cloned().collect(),
        active_profile: selection.active_profile_id,
        supports_multiple: true,
        supports_global_selection: if crate::resources::deepseek_harness::default_profile(id).is_some() {
            harness_has_global_model_selection(settings, id)
        } else {
            supports_global_model_selection(id)
        },
        credential_mode: "environment-reference".into(),
        credential_capabilities: credential::agent_capabilities(id),
        credential_policies,
        default_delivery: Default::default(),
        available_deliveries: Vec::new(),
        supported_protocols: match id {
            "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" => vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiResponses,
                ModelProtocol::OpenaiCompletions,
                ModelProtocol::GeminiGenerateContent,
                ModelProtocol::AwsBedrockConverse,
            ],
            "qwen-code" | "crush" | "hermes" | "goose" => vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiCompletions,
            ],
            "mistral-vibe" | "zcode" => vec![ModelProtocol::OpenaiCompletions],
            _ => vec![
                ModelProtocol::AnthropicMessages,
                ModelProtocol::OpenaiResponses,
                ModelProtocol::OpenaiCompletions,
            ],
        },
        note: note.into(),
    }
}

/// Canonical read-only capability lookup used by the shared consumption
/// service. Keeping this projection here prevents another copy of the managed
/// and guided Agent matrix from drifting out of sync with the Model writer.
pub fn model_agent_capability(agent_id: &str) -> Option<ModelAgentView> {
    list_agents().into_iter().find(|agent| agent.id == agent_id)
}

pub(crate) fn observe_active_model_for_settings(
    settings: &crate::settings::Settings,
    agent_id: &str,
) -> ObservedActiveModel {
    let profiles = settings.model_profiles.clone().unwrap_or_default();
    let Some(paths) = configured_path_strings_checked(settings, agent_id)
        .ok()
        .flatten()
        .map(|paths| {
            paths
                .into_iter()
                .map(|path| expand_tilde(&path))
                .collect::<Vec<_>>()
        })
    else {
        return ObservedActiveModel::None;
    };
    if agent_id == claude_desktop::AGENT_ID {
        return claude_desktop::observe_active(settings, &paths);
    }
    let mut selected_pi_model = None;
    let selected = match agent_id {
        "grok-build" => read_toml(&paths[0]).ok().and_then(|(document, _)| {
            document
                .get("models")?
                .as_table()?
                .get("default")?
                .as_str()
                .map(str::to_string)
        }),
        "pi" => {
            let value = read_jsonc(&paths[1]).ok().and_then(|(root, original)| {
                original?;
                root.to_serde_value()
            });
            selected_pi_model = value
                .as_ref()
                .and_then(|value| value.get("defaultModel"))
                .and_then(Value::as_str)
                .map(str::to_string);
            value
                .as_ref()
                .and_then(|value| value.get("defaultProvider"))
                .and_then(Value::as_str)
                .map(str::to_string)
        }
        "claude-code" | "codex" => settings.model_selection(agent_id).active_profile_id,
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => {
            return match adapters::observe_active(agent_id, &paths, &profiles) {
                adapters::ObservedActiveModel::Managed(id) => ObservedActiveModel::Managed(id),
                adapters::ObservedActiveModel::External => ObservedActiveModel::External,
                adapters::ObservedActiveModel::None => ObservedActiveModel::None,
                adapters::ObservedActiveModel::Conflicted => ObservedActiveModel::Conflicted,
            };
        }
        _ => None,
    };
    let Some(selected) = selected else {
        return ObservedActiveModel::None;
    };
    let matches: Vec<_> = profiles
        .values()
        .filter(|profile| match agent_id {
            "grok-build" => selected == grok_model_id(profile),
            "pi" => {
                let expected = profile
                    .native_ids
                    .get("pi")
                    .cloned()
                    .unwrap_or_else(|| generated_pi_provider_id(settings, profile));
                selected == expected
                    && selected_pi_model.as_deref() == Some(profile.model.as_str())
            }
            _ => selected == profile.id,
        })
        .map(|profile| profile.id.clone())
        .collect();
    match matches.as_slice() {
        [profile_id] => ObservedActiveModel::Managed(profile_id.clone()),
        [] => ObservedActiveModel::External,
        _ => ObservedActiveModel::Conflicted,
    }
}

/// Adopt an Agent-native `/model` switch only when it points at an enabled
/// Arca-managed Profile. External/built-in selections remain read-only and do
/// not overwrite Arca relationships.
pub fn reconcile_active_models() -> Result<(), String> {
    let _settings_guard = mutation_lock()?;
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let agent_ids: Vec<String> = settings
        .model_consumptions
        .iter()
        .flatten()
        .map(|(agent_id, _)| agent_id.clone())
        .chain(
            settings
                .model_assignments
                .iter()
                .flatten()
                .map(|(id, _)| id.clone()),
        )
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    let mut updates = Vec::new();
    for agent_id in agent_ids {
        let ObservedActiveModel::Managed(profile_id) =
            observe_active_model_for_settings(&settings, &agent_id)
        else {
            continue;
        };
        let selection = settings.model_selection(&agent_id);
        if selection.active_profile_id.as_deref() == Some(profile_id.as_str())
            || !selection
                .profiles
                .get(&profile_id)
                .is_some_and(|record| record.enabled)
        {
            continue;
        }
        let profiles = settings.model_profiles.as_ref();
        let Some(profile) = profiles.and_then(|profiles| profiles.get(&profile_id)) else {
            continue;
        };
        if !matches!(observe_profile_consumption(&agent_id, profile, true), Ok(ModelObservedState::Synced)) {
            continue;
        }
        updates.push((agent_id, profile_id));
    }
    if updates.is_empty() {
        return Ok(());
    }
    mutate_settings(|settings| {
        for (agent_id, profile_id) in &updates {
            let mut selection = settings.model_selection(agent_id);
            selection.active_profile_id = Some(profile_id.clone());
            if let Some(record) = selection.profiles.get_mut(profile_id) {
                record.last_selected_at =
                    Some(chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true));
            }
            settings.set_model_selection(agent_id, selection);
        }
    })
    .map_err(|error| error.to_string())
}

/// Inspect only the fields owned by the Model adapter. Candidate generation
/// preserves all unrelated bytes, so comparing it with the source identifies
/// owned-field drift without treating comments or unknown settings as drift.
pub fn observe_profile(
    agent_id: &str,
    profile: &ModelProfile,
) -> Result<ModelObservedState, String> {
    let profile = materialize_profile_for_agent(agent_id, profile)?;
    let state = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let reference = profile_credential_ref(&state, &profile.id);
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    if reference.is_some_and(|reference| delivery_state::matches(agent_id, &profile.id, reference, &paths)) {
        return Ok(ModelObservedState::Synced);
    }
    let has_credential = reference.is_some();
    let observed = match agent_id {
        "claude-code" => observe_prepared(prepare_claude(&paths[0], &profile, has_credential)),
        claude_desktop::AGENT_ID => claude_desktop::observe(&paths, &profile),
        "codex" => observe_prepared(prepare_codex(&paths[0], &profile, has_credential)),
        "grok-build" => observe_prepared(prepare_grok_build(&paths[0], &profile)),
        "pi" => {
            let models = observe_prepared(prepare_pi_models_with_api_key(
                &paths[0],
                &profile,
                pi_api_key_value_with_credential(&profile, has_credential, credential_snapshot_for_observation)?,
            ));
            let settings = observe_prepared(prepare_pi_settings(&paths[1], &profile));
            combine_observed(models, settings)
        }
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => Ok(adapters::observe_prepared_files(
            prepare_observed_native_files(agent_id, &paths, &profile, true, has_credential),
        )),
        _ => Ok(ModelObservedState::Conflicted),
    }?;
    // Credentials are optional because local and gateway endpoints may not
    // require authentication. Presence is surfaced on the central Profile; it
    // is not drift unless a future Profile schema explicitly marks it required.
    Ok(observed)
}

/// Observe one installed relationship without requiring it to be the Agent's
/// current/default model. Multi-model Agents keep several provider entries but
/// only one active pointer.
pub fn observe_profile_consumption(
    agent_id: &str,
    profile: &ModelProfile,
    active: bool,
) -> Result<ModelObservedState, String> {
    if active || matches!(agent_id, "claude-code" | claude_desktop::AGENT_ID | "codex") {
        return observe_profile(agent_id, profile);
    }
    let profile = materialize_profile_for_agent(agent_id, profile)?;
    let state = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let reference = profile_credential_ref(&state, &profile.id);
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    if reference.is_some_and(|reference| delivery_state::matches(agent_id, &profile.id, reference, if agent_id == "pi" { &paths[..1] } else { &paths })) {
        return Ok(ModelObservedState::Synced);
    }
    let has_credential = reference.is_some();
    let absent = match agent_id {
        "grok-build" => cleared_toml_profile_absent(prepare_clear_grok_build(&paths[0], &profile)),
        "pi" => cleared_toml_profile_absent(prepare_clear_pi_models(&paths[0], &profile)),
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => {
            adapters::cleared_profile_absent(adapters::prepare_clear(agent_id, &paths, &profile))
        }
        _ => Ok(false),
    };
    match absent {
        Ok(true) => return Ok(ModelObservedState::Missing),
        Ok(false) => {}
        Err(_) => return Ok(ModelObservedState::Conflicted),
    }
    match agent_id {
        "grok-build" => observe_prepared(prepare_grok_model(&paths[0], &profile)),
        "pi" => observe_prepared(prepare_pi_models_with_api_key(
            &paths[0],
            &profile,
            pi_api_key_value_with_credential(&profile, has_credential, credential_snapshot_for_observation)?,
        )),
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => Ok(adapters::observe_prepared_files(
            prepare_observed_native_files(agent_id, &paths, &profile, false, has_credential),
        )),
        _ => observe_profile(agent_id, &profile),
    }
}

fn cleared_toml_profile_absent(
    prepared: Result<(Option<String>, String), String>,
) -> Result<bool, String> {
    let (original, candidate) = prepared?;
    Ok(original
        .as_ref()
        .is_none_or(|original| original == &candidate))
}

/// Detect model-owned fields when no desired Profile exists. This is a
/// deliberately identity-free external projection: it prevents a central
/// selection from silently taking over an Agent configuration without treating
/// the Agent file as a source of central Profile metadata.
pub fn observe_external_model(agent_id: &str) -> Result<ExternalModelObservedState, String> {
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    match agent_id {
        "claude-code" => observe_external_claude(&paths[0]),
        claude_desktop::AGENT_ID => claude_desktop::observe_external(&paths),
        "codex" => observe_external_codex(&paths[0]),
        "grok-build" => observe_external_grok_build(&paths[0]),
        "pi" => observe_external_pi(&paths[0], &paths[1]),
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => Ok(adapters::observe_external(agent_id, &paths[0])),
        _ => Ok(ExternalModelObservedState::Absent),
    }
}

fn observe_external_claude(path: &Path) -> Result<ExternalModelObservedState, String> {
    let (root, original) = match read_jsonc(path) {
        Ok(value) => value,
        Err(_) if path.exists() => return Ok(ExternalModelObservedState::Conflicted),
        Err(error) => return Err(error),
    };
    if original.is_none() {
        return Ok(ExternalModelObservedState::Absent);
    }
    let object = match json_root_object(&root, path) {
        Ok(object) => object,
        Err(_) => return Ok(ExternalModelObservedState::Conflicted),
    };
    if ensure_unique_keys(&object, path, "$root").is_err() {
        return Ok(ExternalModelObservedState::Conflicted);
    }
    let mut present = object.get("model").is_some() || object.get("apiKeyHelper").is_some();
    if object.get("env").is_some() {
        let Some(env) = object.object_value("env") else {
            return Ok(ExternalModelObservedState::Conflicted);
        };
        if ensure_unique_keys(&env, path, "env").is_err() {
            return Ok(ExternalModelObservedState::Conflicted);
        }
        present |= [
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_API_KEY",
        ]
        .iter()
        .any(|field| env.get(field).is_some());
    }
    Ok(if present {
        ExternalModelObservedState::Present
    } else {
        ExternalModelObservedState::Absent
    })
}

fn observe_external_codex(path: &Path) -> Result<ExternalModelObservedState, String> {
    let (document, original) = match read_toml(path) {
        Ok(value) => value,
        Err(_) if path.exists() => return Ok(ExternalModelObservedState::Conflicted),
        Err(error) => return Err(error),
    };
    if original.is_none() {
        return Ok(ExternalModelObservedState::Absent);
    }
    Ok(
        if document.as_table().contains_key("model")
            || document.as_table().contains_key("model_provider")
        {
            ExternalModelObservedState::Present
        } else {
            ExternalModelObservedState::Absent
        },
    )
}

fn observe_external_grok_build(path: &Path) -> Result<ExternalModelObservedState, String> {
    let (document, original) = match read_toml(path) {
        Ok(value) => value,
        Err(_) if path.exists() => return Ok(ExternalModelObservedState::Conflicted),
        Err(error) => return Err(error),
    };
    if original.is_none() {
        return Ok(ExternalModelObservedState::Absent);
    }
    let has_default = document
        .get("models")
        .and_then(Item::as_table)
        .is_some_and(|models| models.contains_key("default"));
    let has_custom_models = document
        .get("model")
        .and_then(Item::as_table)
        .is_some_and(|models| !models.is_empty());
    Ok(if has_default || has_custom_models {
        ExternalModelObservedState::Present
    } else {
        ExternalModelObservedState::Absent
    })
}

fn observe_external_pi(
    models_path: &Path,
    settings_path: &Path,
) -> Result<ExternalModelObservedState, String> {
    let models_present = match read_jsonc(models_path) {
        Ok((_, None)) => false,
        Ok((root, Some(_))) => {
            let object = match json_root_object(&root, models_path) {
                Ok(object) => object,
                Err(_) => return Ok(ExternalModelObservedState::Conflicted),
            };
            if ensure_unique_keys(&object, models_path, "$root").is_err() {
                return Ok(ExternalModelObservedState::Conflicted);
            }
            if object.get("providers").is_some() {
                let Some(providers) = object.object_value("providers") else {
                    return Ok(ExternalModelObservedState::Conflicted);
                };
                if ensure_unique_keys(&providers, models_path, "providers").is_err() {
                    return Ok(ExternalModelObservedState::Conflicted);
                }
                !providers.properties().is_empty()
            } else {
                false
            }
        }
        Err(_) if models_path.exists() => return Ok(ExternalModelObservedState::Conflicted),
        Err(error) => return Err(error),
    };
    let settings_present = match read_jsonc(settings_path) {
        Ok((_, None)) => false,
        Ok((root, Some(_))) => {
            let object = match json_root_object(&root, settings_path) {
                Ok(object) => object,
                Err(_) => return Ok(ExternalModelObservedState::Conflicted),
            };
            if ensure_unique_keys(&object, settings_path, "$root").is_err() {
                return Ok(ExternalModelObservedState::Conflicted);
            }
            object.get("defaultProvider").is_some() || object.get("defaultModel").is_some()
        }
        Err(_) if settings_path.exists() => return Ok(ExternalModelObservedState::Conflicted),
        Err(error) => return Err(error),
    };
    Ok(if models_present || settings_present {
        ExternalModelObservedState::Present
    } else {
        ExternalModelObservedState::Absent
    })
}

fn observe_prepared(
    prepared: Result<(Option<String>, String), String>,
) -> Result<ModelObservedState, String> {
    match prepared {
        Ok((None, _)) => Ok(ModelObservedState::Missing),
        Ok((Some(original), candidate)) if original == candidate => Ok(ModelObservedState::Synced),
        Ok((Some(_), _)) => Ok(ModelObservedState::Drifted),
        Err(_) => Ok(ModelObservedState::Conflicted),
    }
}

fn combine_observed(
    left: Result<ModelObservedState, String>,
    right: Result<ModelObservedState, String>,
) -> Result<ModelObservedState, String> {
    use ModelObservedState::*;
    let (left, right) = (left?, right?);
    Ok(if left == Conflicted || right == Conflicted {
        Conflicted
    } else if left == Missing || right == Missing {
        Missing
    } else if left == Drifted || right == Drifted {
        Drifted
    } else {
        Synced
    })
}

fn profile_for_apply(profile_id: &str) -> Result<ModelProfile, String> {
    load_settings()
        .model_profiles
        .and_then(|profiles| profiles.get(profile_id).cloned())
        .ok_or_else(|| format!("unknown model profile: {profile_id}"))
}

fn ensure_supported(agent_id: &str, protocol: &ModelProtocol) -> Result<(), String> {
    let supported = match agent_id {
        "claude-code" => matches!(protocol, ModelProtocol::AnthropicMessages),
        claude_desktop::AGENT_ID => matches!(protocol, ModelProtocol::AnthropicMessages),
        "codex" => matches!(protocol, ModelProtocol::OpenaiResponses),
        "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" => matches!(protocol,
            ModelProtocol::AnthropicMessages | ModelProtocol::OpenaiResponses
            | ModelProtocol::OpenaiCompletions | ModelProtocol::GeminiGenerateContent
            | ModelProtocol::AwsBedrockConverse),
        "grok-build" | "pi" | "factory-droid" | "deepseek-harness" | "deepseek-harness-desktop" => matches!(protocol,
            ModelProtocol::AnthropicMessages | ModelProtocol::OpenaiResponses | ModelProtocol::OpenaiCompletions),
        "qwen-code" | "crush" | "hermes" | "goose" => matches!(
            protocol,
            ModelProtocol::AnthropicMessages | ModelProtocol::OpenaiCompletions
        ),
        "mistral-vibe" | "zcode" => matches!(protocol, ModelProtocol::OpenaiCompletions),
        "qoder-desktop" | "qoder-cli" => matches!(protocol,
            ModelProtocol::AnthropicMessages | ModelProtocol::OpenaiResponses | ModelProtocol::OpenaiCompletions),
        "qoder" => {
            return Err(format!(
                "Qoder custom models must be configured through Settings → Models; see {QODER_DOCS}"
            ))
        }
        "minimax-code" => {
            return Err(format!(
                "MiniMax Code custom providers currently persist options.apiKey in plaintext YAML and do not expose a Keychain-compatible credential command; see {MINIMAX_CODE_DOCS}"
            ))
        }
        "warp" => {
            return Err(format!(
                "请在 Warp Settings 中搜索 inference endpoint 配置自定义模型；Arca 当前提供原生配置引导，未启用原生安全存储写入；参见 {WARP_MODEL_DOCS}"
            ))
        }
        _ => return Err(format!("unsupported model Agent: {agent_id}")),
    };
    if supported {
        Ok(())
    } else {
        Err(format!(
            "{} does not support the '{}' profile protocol in this Arca release",
            agent_id,
            protocol_name(protocol)
        ))
    }
}

fn protocol_name(protocol: &ModelProtocol) -> &'static str {
    match protocol {
        ModelProtocol::AnthropicMessages => "anthropic-messages",
        ModelProtocol::OpenaiResponses => "openai-responses",
        ModelProtocol::OpenaiCompletions => "openai-completions",
        ModelProtocol::GeminiGenerateContent => "gemini-generate-content",
        ModelProtocol::GeminiInteractions => "gemini-interactions",
        ModelProtocol::AwsBedrockConverse => "aws-bedrock-converse",
    }
}

pub fn apply_profile(agent_id: &str, profile_id: &str) -> Result<ModelApplyResult, String> {
    apply_profile_target(agent_id, profile_id).map_err(ModelTargetError::into_message)
}

pub fn set_model_credential_delivery(
    agent_id: &str,
    profile_id: &str,
    delivery: crate::domain::assets::ApiKeyDelivery,
    confirm_plaintext: bool,
) -> Result<ModelApplyResult, String> {
    commit_credential_delivery(agent_id, Some(profile_id), delivery, confirm_plaintext)
}

pub fn set_agent_credential_delivery(
    agent_id: &str,
    delivery: crate::domain::assets::ApiKeyDelivery,
    confirm_plaintext: bool,
) -> Result<ModelApplyResult, String> {
    commit_credential_delivery(agent_id, None, delivery, confirm_plaintext)
}

fn commit_credential_delivery(
    agent_id: &str,
    profile_id: Option<&str>,
    delivery: crate::domain::assets::ApiKeyDelivery,
    confirm_plaintext: bool,
) -> Result<ModelApplyResult, String> {
    let plan = crate::assets::planner::plan_model_credential_delivery(
        agent_id, profile_id, delivery, confirm_plaintext,
    )?;
    let files = plan.target_files.clone();
    let inventory = crate::assets::commit_asset_operation(crate::assets::AssetCommitRequest {
        operation_id: plan.operation_id.clone(),
        candidate_hash: plan.candidate_hash,
    })?;
    if inventory.target_incidents.iter().any(|incident| incident.operation_id == plan.operation_id) {
        return Err("target_convergence_failed: credential policy saved but Agent projection requires recovery".into());
    }
    Ok(ModelApplyResult {
        agent: agent_id.into(),
        profile: profile_id.unwrap_or_default().into(),
        restart_required: !files.is_empty(),
        files,
        message: format!("{agent_id} credential delivery updated."),
    })
}

pub(crate) fn apply_profile_target(
    agent_id: &str,
    profile_id: &str,
) -> Result<ModelApplyResult, ModelTargetError> {
    let _settings_guard = mutation_lock()?;
    apply_profile_consumption_with_credential_presence_target(
        agent_id,
        profile_id,
        credential_exists(profile_id),
        true,
    )
}

pub(crate) fn apply_profile_consumption_target(
    agent_id: &str,
    profile_id: &str,
    active: bool,
) -> Result<ModelApplyResult, ModelTargetError> {
    let _settings_guard = mutation_lock()?;
    apply_profile_consumption_with_credential_presence_target(
        agent_id,
        profile_id,
        credential_exists(profile_id),
        active,
    )
}

pub(crate) fn apply_profile_consumption_with_credential_presence_target(
    agent_id: &str,
    profile_id: &str,
    has_credential: bool,
    active: bool,
) -> Result<ModelApplyResult, ModelTargetError> {
    // The Harness writer revalidates a requested default switch against the
    // native layers before it prepares the target.
    let active = active && (crate::resources::deepseek_harness::default_profile(agent_id).is_some()
        || supports_global_model_selection(agent_id));
    let profile = profile_for_apply(profile_id)?;
    ensure_supported(agent_id, &profile.protocol)?;
    let credential_route = credential_route_for(agent_id, &profile, has_credential)?;
    if credential_route == Some(credential::PreparedCredentialRoute::ArcaCommand) {
        crate::application::agent_launch::credential_cli_path()?;
    }
    let route_has_credential = credential_route.is_some();
    let profile = materialize_profile_for_agent(agent_id, &profile)?;
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    let result = match agent_id {
        "claude-code" => {
            apply_claude(&paths[0], &profile, route_has_credential).map_err(Into::into)
        }
        claude_desktop::AGENT_ID => {
            claude_desktop::apply(&paths, &profile, require_profile_credential(&profile.id)?)
        }
        "codex" => apply_codex(&paths[0], &profile, route_has_credential).map_err(Into::into),
        "grok-build" if active => apply_grok_build(&paths[0], &profile).map_err(Into::into),
        "grok-build" => apply_grok_model(&paths[0], &profile).map_err(Into::into),
        "pi" => apply_pi(
            &paths[0],
            &paths[1],
            &profile,
            pi_api_key_value(&profile, route_has_credential)?,
            active,
        )
        .map_err(Into::into),
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" => {
            let prepared = adapters::prepare_apply(agent_id, &paths, &profile, active)?;
            match credential_route.as_ref() {
                Some(credential::PreparedCredentialRoute::OpenCodeAuthStore)
                    if matches!(agent_id, "opencode" | "opencode-desktop") =>
                {
                    let resolved = require_profile_credential(&profile.id)?;
                    let auth_path = home().join(".local/share/opencode/auth.json");
                    let auth = open_code_auth::prepare_auth(
                        &auth_path,
                        &adapters::native_provider_id(agent_id, &profile),
                        resolved.as_slice(),
                    )?;
                    apply_native_multi_model_with_private_auth(
                        agent_id, &profile, prepared, auth, active,
                    )
                    .map_err(Into::into)
                }
                Some(credential::PreparedCredentialRoute::Plaintext) => {
                    let resolved = require_profile_credential(&profile.id)?;
                    let private_model = open_code_auth::PreparedAuthFile::from_model_file(
                        adapters::prepare_apply_plaintext(
                            agent_id,
                            &paths,
                            &profile,
                            active,
                            resolved.as_slice(),
                        )?,
                    );
                    let files = if matches!(agent_id, "opencode" | "opencode-desktop") {
                        let auth_path = home().join(".local/share/opencode/auth.json");
                        let auth_cleanup = open_code_auth::prepare_remove_auth(
                            &auth_path,
                            &adapters::native_provider_id(agent_id, &profile),
                        )?;
                        vec![private_model, auth_cleanup]
                    } else {
                        vec![private_model]
                    };
                    apply_native_multi_model_private(agent_id, &profile, files, active)
                        .map_err(Into::into)
                }
                _ => apply_native_multi_model(agent_id, &profile, prepared, active)
                    .map_err(Into::into),
            }
        }
        "qwen-code" | "crush" | "mistral-vibe" | "hermes" | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => {
            apply_native_multi_model(
                agent_id,
                &profile,
                adapters::prepare_apply(agent_id, &paths, &profile, active)?,
                active,
            )
            .map_err(Into::into)
        }
        _ => unreachable!("ensure_supported filtered unknown agents"),
    }?;

    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    delivery_state::save(agent_id, profile_id, profile_credential_ref(&settings, profile_id), &result.files)?;

    if active {
        mutate_settings(|settings| {
            settings
                .model_assignments
                .get_or_insert_with(BTreeMap::new)
                .insert(agent_id.into(), profile_id.into());
        })
        .map_err(|error| {
            let message = format!(
                "model config was applied, but Arca could not record the assignment: {error}"
            );
            if agent_id == claude_desktop::AGENT_ID {
                ModelTargetError::RecoveryRequired(message)
            } else {
                ModelTargetError::ConvergenceFailed(message)
            }
        })?;
    }
    Ok(result)
}

fn credential_route_for(
    agent_id: &str,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<Option<credential::PreparedCredentialRoute>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    model_credential_route(&settings, agent_id, profile, has_credential)
}

fn model_credential_route(
    settings: &crate::settings::Settings,
    agent_id: &str,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<Option<credential::PreparedCredentialRoute>, String> {
    let provider = credential_service::provider_for_profile(settings, profile);
    if !has_credential {
        if provider.is_some_and(|provider| provider.auth_requirement == AuthRequirement::Required) {
            return Err("credential_missing: save an API Key for this Provider".into());
        }
        return Ok(None);
    }
    let requested = settings.model_selection(agent_id).delivery_for(&profile.id);
    let delivery = credential::resolve_delivery(agent_id, &requested);
    credential::select_delivery(agent_id, &delivery).map(Some)
}

fn require_profile_credential(profile_id: &str) -> Result<Zeroizing<Vec<u8>>, String> {
    read_credential_checked(profile_id)?.map(Zeroizing::new)
        .ok_or_else(|| "credential_missing: save an API Key for this Provider".into())
}

fn managed_env_name(profile: &ModelProfile) -> String {
    profile.env_key.clone().unwrap_or_else(|| {
        let identifier = profile.provider_id.as_deref().unwrap_or(&profile.id);
        let identifier: String = identifier.chars().map(|character| {
            if character.is_ascii_alphanumeric() { character.to_ascii_uppercase() } else { '_' }
        }).collect();
        format!("ARCA_{identifier}_API_KEY")
    })
}

pub(crate) fn resolve_agent_credential(agent_id: &str, profile_id: &str) -> Result<Zeroizing<Vec<u8>>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let selection = settings.model_selection(agent_id);
    let profile = settings.model_profiles.as_ref().and_then(|profiles| profiles.get(profile_id))
        .filter(|_| selection.profiles.get(profile_id).is_some_and(|record| record.enabled))
        .ok_or("credential_assignment_missing: this Model is not enabled for the Agent")?;
    let has_credential = profile_credential_ref(&settings, profile_id).is_some();
    if model_credential_route(&settings, agent_id, profile, has_credential)?
        != Some(credential::PreparedCredentialRoute::ArcaCommand)
    {
        return Err("credential_delivery_unsupported: this assignment does not use a credential command".into());
    }
    credential_service::read_profile(&settings, profile)?
        .ok_or_else(|| "credential_missing: this Provider has no API Key".into())
}

fn launch_credential_profiles<'a>(
    settings: &'a crate::settings::Settings,
    agent_id: &str,
) -> Result<Vec<&'a ModelProfile>, String> {
    let selection = settings.model_selection(agent_id);
    let mut result = Vec::new();
    for record in selection.profiles.values().filter(|record| record.enabled) {
        let Some(profile) = settings.model_profiles.as_ref().and_then(|profiles| profiles.get(&record.profile_id))
        else { continue };
        let has_credential = profile_credential_ref(settings, &profile.id).is_some();
        if model_credential_route(settings, agent_id, profile, has_credential)?
            == Some(credential::PreparedCredentialRoute::NativeEnvReference)
        {
            result.push(profile);
        }
    }
    Ok(result)
}

pub(crate) fn agent_has_launch_credentials(agent_id: &str) -> Result<bool, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    Ok(!launch_credential_profiles(&settings, agent_id)?.is_empty())
}

pub(crate) fn resolve_agent_launch_credentials(agent_id: &str) -> Result<BTreeMap<String, Zeroizing<String>>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    let mut env = BTreeMap::<String, Zeroizing<String>>::new();
    for profile in launch_credential_profiles(&settings, agent_id)? {
        let key = credential_service::read_profile(&settings, profile)?
            .ok_or("credential_missing: this Provider has no API Key")?;
        let key = Zeroizing::new(std::str::from_utf8(&key)
            .map_err(|_| "credential_invalid: API Key must be UTF-8")?.to_owned());
        let name = managed_env_name(profile);
        if env.get(&name).is_some_and(|existing| existing.as_str() != key.as_str()) {
            return Err("credential_env_conflict: selected Models need different values for the same variable".into());
        }
        env.insert(name, key);
    }
    Ok(env)
}

/// Remove only the fields owned by a previously assigned Arca Profile, then
/// clear the desired assignment. The caller must identify the exact Profile so
/// unrelated providers and Agent policy remain untouched.
pub fn clear_profile(agent_id: &str, profile_id: &str) -> Result<(), String> {
    clear_profile_consumption(agent_id, profile_id, true)
}

#[cfg(test)]
pub(crate) fn clear_all_configured_models(agent_id: &str) -> Result<(), String> {
    clear_all_configured_models_for_targets(agent_id, &[])
}

pub(crate) fn clear_all_configured_models_for_targets(
    agent_id: &str,
    reviewed_targets: &[String],
) -> Result<(), String> {
    guard_shared_model_clear(&crate::settings::load_settings_strict().map_err(|error| error.to_string())?, agent_id)?;
    let authority = model_agent_capability(agent_id)
        .ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?
        .storage_authority;
    if authority != ModelStorageAuthority::NativeRegistry {
        return Err(format!(
            "model Agent {agent_id} does not use a native registry"
        ));
    }
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    match agent_id {
        "pi" => clear_all_pi(&paths[0], &paths[1]),
        "grok-build" => clear_one_model_file(&paths[0], "grok-build", prepare_clear_all_grok_build),
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => {
            let reviewed = reviewed_targets
                .iter()
                .map(|path| expand_tilde(path))
                .collect::<Vec<_>>();
            let prepared = if reviewed.is_empty() {
                adapters::prepare_clear_all(agent_id, &paths)?
            } else {
                adapters::prepare_clear_all_for_targets(agent_id, &paths, Some(&reviewed))?
            };
            commit_native_model_files(agent_id, prepared)
        }
        _ => Err(format!(
            "unsupported native Model registry Agent: {agent_id}"
        )),
    }?;
    if agent_has_configured_models(agent_id)? {
        return Err("target_convergence_failed: Model entries reappeared after clear".into());
    }
    delivery_state::clear_agent(agent_id)
}

pub(crate) fn agent_has_configured_models(agent_id: &str) -> Result<bool, String> {
    let authority = model_agent_capability(agent_id)
        .ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?
        .storage_authority;
    if authority != ModelStorageAuthority::NativeRegistry {
        return Ok(false);
    }
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    match agent_id {
        "pi" => {
            let (models_original, models_content) = prepare_clear_all_pi_models(&paths[0])?;
            let (settings_original, settings_content) = prepare_clear_pi_settings(&paths[1])?;
            Ok(models_original
                .as_deref()
                .is_some_and(|value| value != models_content.as_str())
                || settings_original
                    .as_deref()
                    .is_some_and(|value| value != settings_content.as_str()))
        }
        "grok-build" => {
            let (original, content) = prepare_clear_all_grok_build(&paths[0])?;
            Ok(original
                .as_deref()
                .is_some_and(|value| value != content.as_str()))
        }
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => adapters::has_configured_models(agent_id, &paths),
        _ => Ok(false),
    }
}

/// A reviewed clear-all includes external records, so shared model registries
/// cannot be emptied while the sibling Agent still consumes a managed model.
fn guard_shared_model_clear(settings: &crate::settings::Settings, agent_id: &str) -> Result<(), String> {
    let sibling = match agent_id {
        "qoder-cli" => "qoder-desktop",
        "qoder-desktop" => "qoder-cli",
        "opencode" => "opencode-desktop",
        "opencode-desktop" => "opencode",
        "kilo-code" => "kilo-desktop",
        "kilo-desktop" => "kilo-code",
        "deepseek-harness" => "deepseek-harness-desktop",
        "deepseek-harness-desktop" => "deepseek-harness",
        _ => return Ok(()),
    };
    if settings.model_selection(sibling).profiles.is_empty() { return Ok(()); }
    let targets = configured_path_strings_checked(settings, agent_id)?.unwrap_or_default();
    let sibling_targets = configured_path_strings_checked(settings, sibling)?.unwrap_or_default();
    if targets.iter().any(|path| sibling_targets.iter().any(|other| expand_tilde(path) == expand_tilde(other))) {
        let code = if agent_id.starts_with("qoder-") { "qoder_shared_registry" }
            else if agent_id.starts_with("kilo-") { "kilo_shared_registry" }
            else if agent_id.starts_with("deepseek-harness") { "deepseek_harness_shared_registry" }
            else { "opencode_shared_registry" };
        return Err(format!("{code}: {sibling} also uses this model config; remove individual models instead of clearing the shared registry"));
    }
    Ok(())
}

pub(crate) fn clear_all_configured_model_paths(agent_id: &str) -> Result<Vec<String>, String> {
    let settings = crate::settings::load_settings_strict().map_err(|error| error.to_string())?;
    guard_shared_model_clear(&settings, agent_id)?;
    let paths = configured_path_strings_checked(&settings, agent_id)?
        .ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    if agent_id != "goose" {
        return Ok(paths);
    }
    let expanded = paths
        .iter()
        .map(|path| expand_tilde(path))
        .collect::<Vec<_>>();
    let mut targets = adapters::prepare_clear_all(agent_id, &expanded)?
        .into_iter()
        .map(|file| collapse_home(file.path.to_string_lossy().as_ref()))
        .collect::<Vec<_>>();
    targets.sort();
    targets.dedup();
    Ok(targets)
}

pub(crate) fn clear_profile_consumption(
    agent_id: &str,
    profile_id: &str,
    active: bool,
) -> Result<(), String> {
    clear_profile_consumption_target(agent_id, profile_id, active)
        .map_err(ModelTargetError::into_message)
}

pub(crate) fn clear_profile_consumption_target(
    agent_id: &str,
    profile_id: &str,
    active: bool,
) -> Result<(), ModelTargetError> {
    let _settings_guard = mutation_lock()?;
    let profile = profile_for_apply(profile_id)?;
    ensure_supported(agent_id, &profile.protocol)?;
    let profile = materialize_profile_for_agent(agent_id, &profile)?;
    let paths =
        configured_paths(agent_id).ok_or_else(|| format!("unsupported model Agent: {agent_id}"))?;
    let observed = if agent_id == claude_desktop::AGENT_ID {
        claude_desktop::observe_installed(&paths, &profile)?
    } else {
        observe_profile_consumption(agent_id, &profile, false)?
    };
    match observed {
        ModelObservedState::Synced => {}
        ModelObservedState::Missing => {}
        ModelObservedState::Drifted => {
            return Err(ModelTargetError::ConvergenceFailed(
                "model_owned_fields_drift: review the Agent config before clearing".into(),
            ))
        }
        ModelObservedState::Conflicted => {
            return Err(ModelTargetError::ConvergenceFailed(
                "model_target_conflicted: the Agent config is ambiguous".into(),
            ))
        }
    }
    match agent_id {
        "claude-code" => clear_one_model_file(&paths[0], "claude-code", prepare_clear_claude)
            .map_err(ModelTargetError::from)?,
        claude_desktop::AGENT_ID => {
            let settings = load_settings();
            let remembered = settings
                .model_agent_runtime_state(claude_desktop::AGENT_ID)
                .and_then(|state| state.previous_applied_profile_id.as_deref());
            claude_desktop::clear(&paths, remembered)?;
        }
        "codex" => {
            clear_one_model_file_with_profile(&paths[0], "codex", &profile, prepare_clear_codex)
                .map_err(ModelTargetError::from)?
        }
        "grok-build" => clear_one_model_file_with_profile(
            &paths[0],
            "grok-build",
            &profile,
            prepare_clear_grok_build,
        )
        .map_err(ModelTargetError::from)?,
        "pi" => clear_pi(&paths[0], &paths[1], &profile, active).map_err(ModelTargetError::from)?,
        "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop" | "qwen-code" | "crush" | "mistral-vibe" | "hermes"
        | "factory-droid" | "goose" | "deepseek-harness" | "deepseek-harness-desktop" => {
            commit_native_model_files(
                agent_id,
                adapters::prepare_clear(agent_id, &paths, &profile)?,
            )
            .map_err(ModelTargetError::from)?;
        }
        _ => unreachable!("ensure_supported filtered unsupported model Agent"),
    }
    delivery_state::save(agent_id, profile_id, None, &[])?;
    mutate_settings(|settings| {
        if let Some(assignments) = settings.model_assignments.as_mut() {
            if assignments.get(agent_id).is_some_and(|id| id == profile_id) {
                assignments.remove(agent_id);
            }
        }
    })
    .map_err(|error| {
        let message = error.to_string();
        if agent_id == claude_desktop::AGENT_ID {
            ModelTargetError::RecoveryRequired(message)
        } else {
            ModelTargetError::ConvergenceFailed(message)
        }
    })
}

fn apply_native_multi_model(
    agent_id: &str,
    profile: &ModelProfile,
    files: Vec<adapters::PreparedModelFile>,
    active: bool,
) -> Result<ModelApplyResult, String> {
    let written = files
        .iter()
        .map(|file| file.path.display().to_string())
        .collect();
    commit_native_model_files(agent_id, files)?;
    Ok(ModelApplyResult {
        agent: agent_id.into(),
        profile: profile.id.clone(),
        files: written,
        restart_required: true,
        message: if active {
            format!("{agent_id} Model Profile and primary selection updated.")
        } else {
            format!("{agent_id} backup Model Profile installed without changing the current Model.")
        },
    })
}

fn apply_native_multi_model_with_private_auth(
    agent_id: &str,
    profile: &ModelProfile,
    files: Vec<adapters::PreparedModelFile>,
    auth: open_code_auth::PreparedAuthFile,
    active: bool,
) -> Result<ModelApplyResult, String> {
    let mut written = files
        .iter()
        .map(|file| file.path.display().to_string())
        .collect::<Vec<_>>();
    commit_native_model_files(agent_id, files.clone())?;
    let auth_write = auth
        .content
        .as_deref()
        .ok_or_else(|| {
            "agent_store_conflicted: OpenCode auth candidate is unexpectedly empty".to_string()
        })
        .and_then(|content| {
            write_private_live_if_unchanged(
                &auth.path,
                auth.original.as_deref().map(String::as_str),
                content.as_str(),
            )
        });
    if let Err(error) = auth_write {
        let rollback = rollback_native_model_files(&files);
        return Err(if rollback.is_empty() {
            format!("agent_store_conflicted: OpenCode auth write failed and model config was rolled back: {error}")
        } else {
            format!(
                "agent_store_conflicted: OpenCode auth write failed ({error}); model rollback failed: {}",
                rollback.join("; ")
            )
        });
    }
    written.push(auth.path.display().to_string());
    Ok(ModelApplyResult {
        agent: agent_id.into(),
        profile: profile.id.clone(),
        files: written,
        restart_required: true,
        message: if active {
            format!(
                "{agent_id} Model Profile, primary selection, and Agent credential store updated."
            )
        } else {
            format!("{agent_id} backup Model Profile and Agent credential store updated.")
        },
    })
}

fn apply_native_multi_model_private(
    agent_id: &str,
    profile: &ModelProfile,
    files: Vec<open_code_auth::PreparedAuthFile>,
    active: bool,
) -> Result<ModelApplyResult, String> {
    commit_private_model_files(&files)?;
    Ok(ModelApplyResult {
        agent: agent_id.into(),
        profile: profile.id.clone(),
        files: files
            .iter()
            .map(|file| file.path.display().to_string())
            .collect(),
        restart_required: true,
        message: if active {
            format!("{agent_id} private plaintext Model configuration updated.")
        } else {
            format!("{agent_id} private plaintext backup Model configuration updated.")
        },
    })
}

fn commit_private_model_files(files: &[open_code_auth::PreparedAuthFile]) -> Result<(), String> {
    let mut applied = Vec::new();
    for (index, file) in files.iter().enumerate() {
        let result = match (file.original.as_deref(), file.content.as_deref()) {
            (original, Some(content)) => {
                write_private_live_if_unchanged(&file.path, original.map(String::as_str), content.as_str())
            }
            (Some(original), None) => remove_if_unchanged(&file.path, original.as_str()),
            (None, None) => Ok(()),
        };
        if let Err(error) = result {
            let rollback = rollback_private_model_files(files, &applied);
            return Err(format!(
                "plaintext_target_insecure: private Agent write failed ({error}); rollback: {}",
                if rollback.is_empty() {
                    "complete".into()
                } else {
                    rollback.join("; ")
                }
            ));
        }
        applied.push(index);
    }
    Ok(())
}

fn rollback_private_model_files(
    files: &[open_code_auth::PreparedAuthFile],
    applied: &[usize],
) -> Vec<String> {
    let mut errors = Vec::new();
    for index in applied.iter().rev() {
        let file = &files[*index];
        let rollback = match (file.original.as_deref(), file.content.as_deref()) {
            (Some(original), Some(content)) => {
                write_private_live_if_unchanged(&file.path, Some(content.as_str()), original.as_str())
            }
            (None, Some(content)) => remove_if_unchanged(&file.path, content.as_str()),
            (Some(original), None) => write_private_live_if_unchanged(&file.path, None, original.as_str()),
            (None, None) => Ok(()),
        };
        if let Err(error) = rollback {
            errors.push(error);
        }
    }
    errors
}

fn rollback_native_model_files(files: &[adapters::PreparedModelFile]) -> Vec<String> {
    let mut errors = Vec::new();
    for file in files.iter().rev() {
        let rollback = match (&file.original, &file.content) {
            (Some(original), Some(content)) => {
                write_if_unchanged(&file.path, Some(content), original)
            }
            (None, Some(content)) => remove_if_unchanged(&file.path, content),
            (Some(original), None) => write_if_unchanged(&file.path, None, original),
            (None, None) => Ok(()),
        };
        if let Err(error) = rollback {
            errors.push(error);
        }
    }
    errors
}

fn commit_native_model_files(
    agent_id: &str,
    files: Vec<adapters::PreparedModelFile>,
) -> Result<(), String> {
    if matches!(agent_id, "qoder-desktop" | "qoder-cli" | "zcode" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop") {
        return commit_private_model_files(
            &files.into_iter().map(open_code_auth::PreparedAuthFile::from_model_file).collect::<Vec<_>>()
        );
    }
    let stamp = backup_timestamp();
    for file in &files {
        backup_config(&file.path, agent_id, &stamp)?;
    }
    let mut applied: Vec<adapters::PreparedModelFile> = Vec::new();
    for file in &files {
        let result = match (&file.original, &file.content) {
            (original, Some(content)) => {
                write_if_unchanged(&file.path, original.as_deref(), content)
            }
            (Some(original), None) => remove_if_unchanged(&file.path, original),
            (None, None) => Ok(()),
        };
        if let Err(error) = result {
            let mut rollback_errors = Vec::new();
            for previous in applied.into_iter().rev() {
                let rollback = match (&previous.original, &previous.content) {
                    (Some(original), Some(content)) => {
                        write_if_unchanged(&previous.path, Some(content), original)
                    }
                    (None, Some(content)) => remove_if_unchanged(&previous.path, content),
                    (Some(original), None) => write_if_unchanged(&previous.path, None, original),
                    (None, None) => Ok(()),
                };
                if let Err(rollback) = rollback {
                    rollback_errors.push(rollback);
                }
            }
            return if rollback_errors.is_empty() {
                Err(format!(
                    "Model config update failed and was rolled back: {error}"
                ))
            } else {
                Err(format!(
                    "Model config update failed ({error}); rollback failed: {}",
                    rollback_errors.join("; ")
                ))
            };
        }
        applied.push(file.clone());
    }
    Ok(())
}

fn read_optional(path: &Path) -> Result<Option<String>, String> {
    match fs::read_to_string(path) {
        Ok(content) => Ok(Some(content)),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        Err(error) => Err(format!("failed to read {}: {}", path.display(), error)),
    }
}

fn input_value(value: Value) -> CstInputValue {
    match value {
        Value::Null => CstInputValue::Null,
        Value::Bool(value) => CstInputValue::Bool(value),
        Value::Number(value) => CstInputValue::Number(value.to_string()),
        Value::String(value) => CstInputValue::String(value),
        Value::Array(values) => CstInputValue::Array(values.into_iter().map(input_value).collect()),
        Value::Object(values) => CstInputValue::Object(
            values
                .into_iter()
                .map(|(name, value)| (name, input_value(value)))
                .collect(),
        ),
    }
}

fn property_count(object: &CstObject, name: &str) -> usize {
    object
        .properties()
        .into_iter()
        .filter(|property| {
            property
                .name()
                .and_then(|name| name.decoded_value().ok())
                .is_some_and(|decoded| decoded == name)
        })
        .count()
}

fn ensure_unique(object: &CstObject, name: &str, path: &Path, context: &str) -> Result<(), String> {
    if property_count(object, name) > 1 {
        return Err(format!(
            "refusing to modify {}: duplicate JSON key '{}.{}' is ambiguous",
            path.display(),
            context,
            name
        ));
    }
    Ok(())
}

fn ensure_unique_keys(object: &CstObject, path: &Path, context: &str) -> Result<(), String> {
    let mut seen = BTreeSet::new();
    for property in object.properties() {
        let Some(name) = property.name().and_then(|name| name.decoded_value().ok()) else {
            continue;
        };
        if !seen.insert(name.clone()) {
            return Err(format!(
                "refusing to modify {}: duplicate JSON key '{}.{}' is ambiguous",
                path.display(),
                context,
                name
            ));
        }
    }
    Ok(())
}

fn set_json_property(
    object: &CstObject,
    name: &str,
    value: Option<Value>,
    path: &Path,
    context: &str,
) -> Result<(), String> {
    ensure_unique(object, name, path, context)?;
    match (object.get(name), value) {
        (Some(property), Some(value)) => property.set_value(input_value(value)),
        (None, Some(value)) => {
            object.append(name, input_value(value));
        }
        (Some(property), None) => property.remove(),
        (None, None) => {}
    }
    Ok(())
}

fn read_jsonc(path: &Path) -> Result<(CstRootNode, Option<String>), String> {
    let original = read_optional(path)?;
    let root = CstRootNode::parse(
        original.as_deref().unwrap_or_default(),
        &ParseOptions::default(),
    )
    .map_err(|error| {
        format!(
            "refusing to modify invalid JSON/JSONC at {}: {}",
            path.display(),
            error
        )
    })?;
    Ok((root, original))
}

fn json_root_object(root: &CstRootNode, path: &Path) -> Result<CstObject, String> {
    root.object_value_or_create().ok_or_else(|| {
        format!(
            "refusing to modify {}: JSON root is not an object",
            path.display()
        )
    })
}

fn truthy_json_value(node: Option<CstNode>) -> bool {
    node.and_then(|node| node.to_serde_value())
        .is_some_and(|value| match value {
            Value::Bool(value) => value,
            Value::String(value) => {
                let normalized = value.trim().to_ascii_lowercase();
                !normalized.is_empty() && normalized != "0" && normalized != "false"
            }
            Value::Null => false,
            _ => true,
        })
}

fn prepare_claude(
    path: &Path,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    ensure_unique(&object, "env", path, "$root")?;

    let env = object.object_value_or_create("env").ok_or_else(|| {
        format!(
            "refusing to modify {}: 'env' is not an object",
            path.display()
        )
    })?;
    ensure_unique_keys(&env, path, "env")?;
    for field in [
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
    ] {
        if truthy_json_value(env.get(field).and_then(|property| property.value())) {
            return Err(format!(
                "refusing to replace active {} routing in {}",
                field,
                path.display()
            ));
        }
    }

    set_json_property(
        &object,
        "model",
        Some(Value::String(profile.model.clone())),
        path,
        "$root",
    )?;
    set_json_property(
        &object,
        "apiKeyHelper",
        has_credential.then(|| Value::String(profile_credential_shell_command("claude-code", profile))),
        path,
        "$root",
    )?;
    set_json_property(
        &env,
        "ANTHROPIC_BASE_URL",
        Some(Value::String(profile.base_url.clone())),
        path,
        "env",
    )?;
    // These have higher precedence than apiKeyHelper. Applying a Arca profile is
    // an explicit connection takeover, so remove only these conflicting fields.
    set_json_property(&env, "ANTHROPIC_AUTH_TOKEN", None, path, "env")?;
    set_json_property(&env, "ANTHROPIC_API_KEY", None, path, "env")?;
    Ok((original, root.to_string()))
}

fn prepare_clear_claude(path: &Path) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    set_json_property(&object, "model", None, path, "$root")?;
    set_json_property(&object, "apiKeyHelper", None, path, "$root")?;
    if let Some(env) = object.object_value("env") {
        ensure_unique_keys(&env, path, "env")?;
        set_json_property(&env, "ANTHROPIC_BASE_URL", None, path, "env")?;
    }
    Ok((original, root.to_string()))
}

fn read_toml(path: &Path) -> Result<(Document, Option<String>), String> {
    let original = read_optional(path)?;
    let document = original
        .as_deref()
        .unwrap_or_default()
        .parse::<Document>()
        .map_err(|error| {
            format!(
                "refusing to modify invalid TOML at {}: {}",
                path.display(),
                error
            )
        })?;
    Ok((document, original))
}

fn prepare_codex(
    path: &Path,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<(Option<String>, String), String> {
    let (mut document, original) = read_toml(path)?;
    document["model"] = toml_edit::value(&profile.model);
    let provider_id = codex_provider_id(profile);
    document["model_provider"] = toml_edit::value(&provider_id);

    if !document.as_table().contains_key("model_providers") {
        document
            .as_table_mut()
            .insert("model_providers", Item::Table(Table::new()));
    }
    let providers = document
        .get_mut("model_providers")
        .and_then(Item::as_table_mut)
        .ok_or_else(|| {
            format!(
                "refusing to modify {}: 'model_providers' is not a TOML table",
                path.display()
            )
        })?;
    if !providers.contains_key(&provider_id) {
        providers.insert(&provider_id, Item::Table(Table::new()));
    }
    let provider = providers
        .get_mut(&provider_id)
        .and_then(Item::as_table_mut)
        .ok_or_else(|| format!("Arca provider '{provider_id}' is not a TOML table"))?;
    provider.insert("name", toml_edit::value(&adapters::provider_display_name(profile)));
    provider.insert("base_url", toml_edit::value(&profile.base_url));
    provider.insert("wire_api", toml_edit::value("responses"));
    provider.remove("env_key");
    provider.remove("experimental_bearer_token");
    provider.remove("requires_openai_auth");

    if has_credential {
        let mut auth = Table::new();
        let command = profile_credential_command("codex", profile);
        auth.insert("command", toml_edit::value(&command[0]));
        let mut args = Array::new();
        for argument in &command[1..] {
            args.push(argument.as_str());
        }
        auth.insert("args", toml_edit::value(args));
        provider.insert("auth", Item::Table(auth));
    } else {
        provider.remove("auth");
    }
    Ok((original, document.to_string()))
}

fn prepare_clear_codex(
    path: &Path,
    profile: &ModelProfile,
) -> Result<(Option<String>, String), String> {
    let (mut document, original) = read_toml(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    document.remove("model");
    document.remove("model_provider");
    if let Some(providers) = document
        .get_mut("model_providers")
        .and_then(Item::as_table_mut)
    {
        providers.remove(&codex_provider_id(profile));
    }
    Ok((original, document.to_string()))
}

fn native_profile_id(profile: &ModelProfile, agent_id: &str, fallback: String) -> String {
    profile
        .native_ids
        .get(agent_id)
        .cloned()
        .unwrap_or(fallback)
}

fn codex_provider_id(profile: &ModelProfile) -> String {
    native_profile_id(profile, "codex", arca_profile_id(&profile.id))
}

pub(crate) fn arca_prefixed_profile_id(prefix: &str, profile_id: &str) -> String {
    let max_hex = 128usize.saturating_sub(prefix.len());
    if profile_id.len().saturating_mul(2) <= max_hex {
        let mut encoded = String::from(prefix);
        for byte in profile_id.bytes() {
            encoded.push_str(&format!("{byte:02x}"));
        }
        encoded
    } else {
        format!(
            "{prefix}{}",
            &hex::encode(Sha256::digest(profile_id.as_bytes()))[..24]
        )
    }
}

pub(crate) fn arca_profile_id(profile_id: &str) -> String {
    arca_prefixed_profile_id("arca_", profile_id)
}

fn ensure_arca_prefix(value: &str) -> String {
    if value.starts_with("arca_") {
        value.to_string()
    } else {
        format!("arca_{value}")
    }
}

fn pi_fallback_provider_id(profile_id: &str) -> String {
    let safe_raw = !profile_id.is_empty()
        && profile_id.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')
        });
    if safe_raw {
        let prefixed = ensure_arca_prefix(profile_id);
        if prefixed.len() <= 128 {
            return prefixed;
        }
    }
    arca_profile_id(profile_id)
}

fn grok_model_id(profile: &ModelProfile) -> String {
    native_profile_id(profile, "grok-build", arca_profile_id(&profile.id))
}

fn pi_provider_id(profile: &ModelProfile) -> String {
    native_profile_id(profile, "pi", pi_fallback_provider_id(&profile.id))
}

fn pi_provider_slug(value: &str) -> String {
    let mut slug = String::new();
    let mut pending_separator = false;
    for character in value.chars() {
        if character.is_alphanumeric() {
            if pending_separator && !slug.is_empty() {
                slug.push('-');
            }
            slug.extend(character.to_lowercase());
            pending_separator = false;
        } else {
            pending_separator = true;
        }
    }
    slug.trim_matches('-').to_string()
}

fn pi_provider_config_slug(provider: &ModelProviderConfig) -> String {
    [
        provider.name.as_str(),
        provider.provider.as_str(),
        provider.id.as_str(),
    ]
    .into_iter()
    .map(pi_provider_slug)
    .find(|value| !value.is_empty())
    .unwrap_or_else(|| "provider".into())
}

pub(crate) fn generated_pi_provider_id(
    settings: &crate::settings::Settings,
    profile: &ModelProfile,
) -> String {
    let Some(provider_id) = profile.provider_id.as_deref() else {
        return pi_fallback_provider_id(&profile.id);
    };
    let Some(providers) = settings.model_providers.as_ref() else {
        return pi_fallback_provider_id(&profile.id);
    };
    let Some(provider) = providers.get(provider_id) else {
        return pi_fallback_provider_id(&profile.id);
    };
    let base = pi_provider_config_slug(provider);
    let collides = providers.iter().any(|(candidate_id, candidate)| {
        candidate_id != provider_id && pi_provider_config_slug(candidate) == base
    });
    let raw = if !collides {
        base
    } else {
        let suffix = pi_provider_slug(&provider.id);
        if suffix.is_empty() {
            format!("{base}-provider")
        } else {
            format!("{base}-{suffix}")
        }
    };
    let id = ensure_arca_prefix(&raw);
    if id.len() <= 128 {
        id
    } else {
        arca_profile_id(&profile.id)
    }
}

pub(crate) fn generated_open_code_provider_id(
    settings: &crate::settings::Settings,
    profile: &ModelProfile,
) -> String {
    let Some(provider) = profile.provider_id.as_ref()
        .and_then(|id| settings.model_providers.as_ref()?.get(id)) else {
        return arca_profile_id(&profile.id);
    };
    let mut id = generated_pi_provider_id(settings, profile);
    if !id.is_ascii() {
        let fallback = pi_provider_slug(&provider.id);
        id = if fallback.is_empty() {
            arca_profile_id(&profile.id)
        } else {
            ensure_arca_prefix(&fallback)
        };
    }
    // OpenCode has one SDK/base URL per provider. Different protocols cannot
    // share that object even when they originate from the same Arca Provider.
    if settings.model_profiles.as_ref().is_some_and(|profiles| profiles.values().any(|other| {
        other.provider_id == profile.provider_id && other.protocol != profile.protocol
    })) {
        let protocol = match profile.protocol {
            ModelProtocol::AnthropicMessages => "anthropic",
            ModelProtocol::OpenaiResponses => "responses",
            ModelProtocol::OpenaiCompletions => "openai",
            ModelProtocol::GeminiGenerateContent => "gemini",
            ModelProtocol::GeminiInteractions => "interactions",
            ModelProtocol::AwsBedrockConverse => "bedrock",
        };
        id = format!("{id}-{protocol}");
    }
    if id == "arca_" || id.len() > 128 || !id.is_ascii() || !id.starts_with("arca_") {
        return arca_profile_id(&profile.id);
    }
    id
}

fn grok_api_backend(protocol: &ModelProtocol) -> Result<&'static str, String> {
    Ok(match protocol {
        ModelProtocol::AnthropicMessages => "messages",
        ModelProtocol::OpenaiResponses => "responses",
        ModelProtocol::OpenaiCompletions => "chat_completions",
        ModelProtocol::GeminiGenerateContent => "gemini",
        ModelProtocol::GeminiInteractions | ModelProtocol::AwsBedrockConverse =>
            return Err(format!("model_protocol_unsupported: Grok Build has no native {} backend", protocol_name(protocol))),
    })
}

fn insert_optional_toml_integer(
    table: &mut Table,
    name: &str,
    value: Option<u64>,
) -> Result<(), String> {
    match value {
        Some(value) => {
            let value = i64::try_from(value)
                .map_err(|_| format!("{name} exceeds the TOML integer range"))?;
            table.insert(name, toml_edit::value(value));
        }
        None => {
            table.remove(name);
        }
    }
    Ok(())
}

fn prepare_grok_build(
    path: &Path,
    profile: &ModelProfile,
) -> Result<(Option<String>, String), String> {
    let (mut document, original) = read_toml(path)?;
    let model_id = grok_model_id(profile);

    if !document.as_table().contains_key("models") {
        document
            .as_table_mut()
            .insert("models", Item::Table(Table::new()));
    }
    let defaults = document
        .get_mut("models")
        .and_then(Item::as_table_mut)
        .ok_or_else(|| {
            format!(
                "refusing to modify {}: 'models' is not a TOML table",
                path.display()
            )
        })?;
    defaults.insert("default", toml_edit::value(&model_id));

    upsert_grok_model(&mut document, path, profile)?;
    Ok((original, document.to_string()))
}

fn prepare_grok_model(
    path: &Path,
    profile: &ModelProfile,
) -> Result<(Option<String>, String), String> {
    let (mut document, original) = read_toml(path)?;
    upsert_grok_model(&mut document, path, profile)?;
    Ok((original, document.to_string()))
}

fn upsert_grok_model(
    document: &mut Document,
    path: &Path,
    profile: &ModelProfile,
) -> Result<(), String> {
    let model_id = grok_model_id(profile);
    if !document.as_table().contains_key("model") {
        document
            .as_table_mut()
            .insert("model", Item::Table(Table::new()));
    }
    let models = document
        .get_mut("model")
        .and_then(Item::as_table_mut)
        .ok_or_else(|| {
            format!(
                "refusing to modify {}: 'model' is not a TOML table",
                path.display()
            )
        })?;
    if !models.contains_key(&model_id) {
        models.insert(&model_id, Item::Table(Table::new()));
    }
    let model = models
        .get_mut(&model_id)
        .and_then(Item::as_table_mut)
        .ok_or_else(|| format!("Arca model '{model_id}' is not a TOML table"))?;
    model.insert("model", toml_edit::value(&profile.model));
    model.insert("base_url", toml_edit::value(&profile.base_url));
    model.insert("name", toml_edit::value(&profile.name));
    model.insert(
        "api_backend",
        toml_edit::value(grok_api_backend(&profile.protocol)?),
    );
    insert_optional_toml_integer(model, "context_window", profile.context_window)?;
    insert_optional_toml_integer(model, "max_completion_tokens", profile.max_output_tokens)?;
    model.remove("api_key");
    match profile.env_key.as_deref() {
        Some(env_key) => {
            model.insert("env_key", toml_edit::value(env_key));
        }
        None => {
            model.remove("env_key");
        }
    }
    Ok(())
}

fn prepare_clear_grok_build(
    path: &Path,
    profile: &ModelProfile,
) -> Result<(Option<String>, String), String> {
    let (mut document, original) = read_toml(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    let model_id = grok_model_id(profile);
    if let Some(defaults) = document.get_mut("models").and_then(Item::as_table_mut) {
        if defaults.get("default").and_then(Item::as_str) == Some(model_id.as_str()) {
            defaults.remove("default");
        }
    }
    if let Some(ui) = document.get_mut("ui").and_then(Item::as_table_mut) {
        if ui.get("fork_secondary_model").and_then(Item::as_str) == Some(model_id.as_str()) {
            ui.remove("fork_secondary_model");
        }
    }
    if let Some(models) = document.get_mut("model").and_then(Item::as_table_mut) {
        models.remove(&model_id);
    }
    Ok((original, document.to_string()))
}

fn prepare_clear_all_grok_build(path: &Path) -> Result<(Option<String>, String), String> {
    let (mut document, original) = read_toml(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    if document.get("models").is_some_and(|item| !item.is_table()) {
        return Err(format!(
            "refusing to modify {}: 'models' is not a TOML table",
            path.display()
        ));
    }
    if document.get("model").is_some_and(|item| !item.is_table()) {
        return Err(format!(
            "refusing to modify {}: 'model' is not a TOML table",
            path.display()
        ));
    }
    if let Some(defaults) = document.get_mut("models").and_then(Item::as_table_mut) {
        defaults.remove("default");
    }
    document.remove("model");
    Ok((original, document.to_string()))
}

fn pi_model_value(profile: &ModelProfile, existing: Option<Value>) -> Result<Value, String> {
    let mut model = match existing {
        Some(Value::Object(model)) => model,
        Some(_) => return Err("existing Pi model entry is not an object".into()),
        None => serde_json::Map::new(),
    };
    model.insert("id".into(), Value::String(profile.model.clone()));
    model.insert("name".into(), Value::String(profile.name.clone()));
    model.insert(
        "input".into(),
        Value::Array(vec![Value::String("text".into())]),
    );
    if let Some(value) = profile.reasoning {
        model.insert("reasoning".into(), Value::Bool(value));
    } else {
        model.remove("reasoning");
    }
    if let Some(value) = profile.context_window {
        model.insert("contextWindow".into(), Value::Number(value.into()));
    } else {
        model.remove("contextWindow");
    }
    if let Some(value) = profile.max_output_tokens {
        model.insert("maxTokens".into(), Value::Number(value.into()));
    } else {
        model.remove("maxTokens");
    }
    Ok(Value::Object(model))
}

fn set_pi_model_fields(
    model: &CstObject,
    profile: &ModelProfile,
    path: &Path,
    context: &str,
) -> Result<(), String> {
    ensure_unique_keys(model, path, context)?;
    set_json_property(
        model,
        "id",
        Some(Value::String(profile.model.clone())),
        path,
        context,
    )?;
    set_json_property(
        model,
        "name",
        Some(Value::String(profile.name.clone())),
        path,
        context,
    )?;
    set_json_property(
        model,
        "input",
        Some(Value::Array(vec![Value::String("text".into())])),
        path,
        context,
    )?;
    set_json_property(
        model,
        "reasoning",
        profile.reasoning.map(Value::Bool),
        path,
        context,
    )?;
    set_json_property(
        model,
        "contextWindow",
        profile
            .context_window
            .map(|value| Value::Number(value.into())),
        path,
        context,
    )?;
    set_json_property(
        model,
        "maxTokens",
        profile
            .max_output_tokens
            .map(|value| Value::Number(value.into())),
        path,
        context,
    )
}

fn upsert_pi_provider(
    providers: &CstObject,
    provider_id: &str,
    profile: &ModelProfile,
    api_key: Option<String>,
    path: &Path,
) -> Result<(), String> {
    ensure_unique(providers, provider_id, path, "providers")?;
    if providers.get(provider_id).is_none() {
        providers.append(provider_id, CstInputValue::Object(Vec::new()));
    }
    let provider = providers.object_value(provider_id).ok_or_else(|| {
        format!(
            "refusing to modify {}: Pi provider '{}' is not an object",
            path.display(),
            provider_id
        )
    })?;
    let provider_context = format!("providers.{provider_id}");
    ensure_unique_keys(&provider, path, &provider_context)?;
    ensure_unique(&provider, "models", path, &provider_context)?;
    let models = provider.array_value_or_create("models").ok_or_else(|| {
        format!(
            "refusing to modify {}: '{}.models' is not an array",
            path.display(),
            provider_context
        )
    })?;
    let elements = models.elements();
    let mut matching = Vec::new();
    let mut sibling_count = 0usize;
    for element in &elements {
        if element
            .to_serde_value()
            .and_then(|value| value.get("id").and_then(Value::as_str).map(str::to_string))
            .as_deref()
            == Some(profile.model.as_str())
        {
            matching.push(element.clone());
        } else {
            sibling_count += 1;
        }
    }
    if matching.len() > 1 {
        return Err(format!(
            "refusing to modify {}: Pi provider '{}' contains duplicate model id '{}'",
            path.display(),
            provider_id,
            profile.model
        ));
    }
    let expected_api = protocol_name(&profile.protocol);
    if sibling_count > 0
        && (json_property_string(&provider, "baseUrl")
            .is_some_and(|value| value != profile.base_url.as_str())
            || json_property_string(&provider, "api").is_some_and(|value| value != expected_api))
    {
        return Err(format!(
            "refusing to modify {}: Pi provider '{}' has sibling models with a different endpoint or protocol",
            path.display(),
            provider_id
        ));
    }
    set_json_property(
        &provider,
        "baseUrl",
        Some(Value::String(profile.base_url.clone())),
        path,
        &provider_context,
    )?;
    set_json_property(
        &provider,
        "api",
        Some(Value::String(expected_api.into())),
        path,
        &provider_context,
    )?;
    set_json_property(
        &provider,
        "apiKey",
        api_key.map(Value::String),
        path,
        &provider_context,
    )?;
    if let Some(element) = matching.pop() {
        let model = element.as_object().ok_or_else(|| {
            format!(
                "refusing to modify {}: Pi model '{}' is not an object",
                path.display(),
                profile.model
            )
        })?;
        let model_context = format!("{provider_context}.models.{}", profile.model);
        set_pi_model_fields(&model, profile, path, &model_context)?;
    } else {
        models.append(input_value(pi_model_value(profile, None)?));
    }
    Ok(())
}

fn json_property_string(object: &CstObject, name: &str) -> Option<String> {
    object
        .get(name)
        .and_then(|property| property.value())
        .and_then(|value| value.to_serde_value())
        .and_then(|value| value.as_str().map(str::to_string))
}

fn clear_pi_profile_from_provider(
    providers: &CstObject,
    provider_id: &str,
    profile: &ModelProfile,
    path: &Path,
) -> Result<(), String> {
    ensure_unique(providers, provider_id, path, "providers")?;
    let Some(property) = providers.get(provider_id) else {
        return Ok(());
    };
    let provider = property.object_value().ok_or_else(|| {
        format!(
            "refusing to modify {}: Pi provider '{}' is not an object",
            path.display(),
            provider_id
        )
    })?;
    let provider_context = format!("providers.{provider_id}");
    ensure_unique_keys(&provider, path, &provider_context)?;
    ensure_unique(&provider, "models", path, &provider_context)?;
    let Some(models_property) = provider.get("models") else {
        return Ok(());
    };
    let models = models_property.array_value().ok_or_else(|| {
        format!(
            "refusing to modify {}: '{}.models' is not an array",
            path.display(),
            provider_context
        )
    })?;
    let elements = models.elements();
    let matching = elements
        .iter()
        .filter(|element| {
            element
                .to_serde_value()
                .and_then(|value| value.get("id").and_then(Value::as_str).map(str::to_string))
                .as_deref()
                == Some(profile.model.as_str())
        })
        .cloned()
        .collect::<Vec<_>>();
    if matching.len() > 1 {
        return Err(format!(
            "refusing to modify {}: Pi provider '{}' contains duplicate model id '{}'",
            path.display(),
            provider_id,
            profile.model
        ));
    }
    let Some(model) = matching.into_iter().next() else {
        return Ok(());
    };
    if elements.len() == 1 {
        property.remove();
    } else {
        model.remove();
    }
    Ok(())
}

#[cfg(test)]
fn prepare_pi_models(
    path: &Path,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<(Option<String>, String), String> {
    prepare_pi_models_with_api_key(
        path,
        profile,
        has_credential.then(|| format!("!{}", profile_credential_shell_command("pi", profile))),
    )
}

fn prepare_pi_models_with_api_key(
    path: &Path,
    profile: &ModelProfile,
    api_key: Option<String>,
) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    ensure_unique(&object, "providers", path, "$root")?;
    let providers = object.object_value_or_create("providers").ok_or_else(|| {
        format!(
            "refusing to modify {}: 'providers' is not an object",
            path.display()
        )
    })?;
    ensure_unique_keys(&providers, path, "providers")?;
    let provider_id = pi_provider_id(profile);
    upsert_pi_provider(&providers, &provider_id, profile, api_key, path)?;
    Ok((original, root.to_string()))
}

fn pi_api_key_value(
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<Option<String>, String> {
    pi_api_key_value_with_credential(profile, has_credential, read_credential_checked)
}

fn pi_api_key_value_with_credential(
    profile: &ModelProfile,
    has_credential: bool,
    read: fn(&str) -> Result<Option<Vec<u8>>, String>,
) -> Result<Option<String>, String> {
    match credential_route_for("pi", profile, has_credential)? {
        Some(credential::PreparedCredentialRoute::Plaintext) => {
            let key = Zeroizing::new(read(&profile.id)?
                .ok_or("credential_verification_pending: the API Key is not available for observation")?);
            String::from_utf8(key.to_vec()).map(Some)
                .map_err(|_| "plaintext_target_insecure: API Key must be UTF-8".to_string())
        }
        Some(credential::PreparedCredentialRoute::ArcaCommand) => Ok(Some(format!(
            "!{}",
            profile_credential_shell_command("pi", profile)
        ))),
        _ => Ok(None),
    }
}

fn prepare_observed_native_files(
    agent_id: &str,
    paths: &[PathBuf],
    profile: &ModelProfile,
    active: bool,
    has_credential: bool,
) -> Result<Vec<adapters::PreparedModelFile>, String> {
    if matches!(agent_id, "zcode" | "qoder-desktop" | "qoder-cli" | "opencode" | "opencode-desktop" | "kilo-code" | "kilo-desktop") {
        if credential_route_for(agent_id, profile, has_credential)?
            == Some(credential::PreparedCredentialRoute::Plaintext)
        {
            let resolved = Zeroizing::new(credential_snapshot_for_observation(&profile.id)?
                .ok_or("credential_verification_pending: the API Key is not available for observation")?);
            return Ok(vec![adapters::prepare_apply_plaintext(
                agent_id,
                paths,
                profile,
                active,
                resolved.as_slice(),
            )?]);
        }
    }
    adapters::prepare_apply(agent_id, paths, profile, active)
}

fn prepare_pi_settings(
    path: &Path,
    profile: &ModelProfile,
) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    set_json_property(
        &object,
        "defaultProvider",
        Some(Value::String(pi_provider_id(profile))),
        path,
        "$root",
    )?;
    set_json_property(
        &object,
        "defaultModel",
        Some(Value::String(profile.model.clone())),
        path,
        "$root",
    )?;
    Ok((original, root.to_string()))
}

fn prepare_clear_pi_models(
    path: &Path,
    profile: &ModelProfile,
) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    if let Some(providers) = object.object_value("providers") {
        ensure_unique_keys(&providers, path, "providers")?;
        let provider_id = pi_provider_id(profile);
        clear_pi_profile_from_provider(&providers, &provider_id, profile, path)?;
    }
    Ok((original, root.to_string()))
}

fn prepare_clear_all_pi_models(path: &Path) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    set_json_property(
        &object,
        "providers",
        Some(Value::Object(serde_json::Map::new())),
        path,
        "$root",
    )?;
    Ok((original, root.to_string()))
}

fn prepare_clear_pi_settings(path: &Path) -> Result<(Option<String>, String), String> {
    let (root, original) = read_jsonc(path)?;
    if original.is_none() {
        return Ok((None, String::new()));
    }
    let object = json_root_object(&root, path)?;
    ensure_unique_keys(&object, path, "$root")?;
    set_json_property(&object, "defaultProvider", None, path, "$root")?;
    set_json_property(&object, "defaultModel", None, path, "$root")?;
    Ok((original, root.to_string()))
}

fn backup_config(path: &Path, agent: &str, stamp: &str) -> Result<(), String> {
    backup(path, &backups_dir(), stamp, agent, "model")
}

pub(crate) fn backup_reviewed_config_bytes(
    path: &Path,
    bytes: &[u8],
    agent: &str,
    stamp: &str,
) -> Result<(), String> {
    backup_bytes(path, bytes, &backups_dir(), stamp, agent, "model")
}

fn apply_claude(
    path: &Path,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<ModelApplyResult, String> {
    let (original, content) = prepare_claude(path, profile, has_credential)?;
    backup_config(path, "claude-code", &backup_timestamp())?;
    write_if_unchanged(path, original.as_deref(), &content)?;
    Ok(ModelApplyResult {
        agent: "claude-code".into(),
        profile: profile.id.clone(),
        files: vec![path.display().to_string()],
        restart_required: true,
        message: "Claude Code model routing updated; start a new session to use it.".into(),
    })
}

fn apply_codex(
    path: &Path,
    profile: &ModelProfile,
    has_credential: bool,
) -> Result<ModelApplyResult, String> {
    let (original, content) = prepare_codex(path, profile, has_credential)?;
    backup_config(path, "codex", &backup_timestamp())?;
    write_if_unchanged(path, original.as_deref(), &content)?;
    Ok(ModelApplyResult {
        agent: "codex".into(),
        profile: profile.id.clone(),
        files: vec![path.display().to_string()],
        restart_required: true,
        message: "Codex model provider updated; start a new session to use it.".into(),
    })
}

fn apply_grok_build(path: &Path, profile: &ModelProfile) -> Result<ModelApplyResult, String> {
    let (original, content) = prepare_grok_build(path, profile)?;
    backup_config(path, "grok-build", &backup_timestamp())?;
    write_if_unchanged(path, original.as_deref(), &content)?;
    Ok(ModelApplyResult {
        agent: "grok-build".into(),
        profile: profile.id.clone(),
        files: vec![path.display().to_string()],
        restart_required: true,
        message:
            "Grok Build custom model and primary default updated; start a new session to use it."
                .into(),
    })
}

fn apply_grok_model(path: &Path, profile: &ModelProfile) -> Result<ModelApplyResult, String> {
    let (original, content) = prepare_grok_model(path, profile)?;
    backup_config(path, "grok-build", &backup_timestamp())?;
    write_if_unchanged(path, original.as_deref(), &content)?;
    Ok(ModelApplyResult {
        agent: "grok-build".into(),
        profile: profile.id.clone(),
        files: vec![path.display().to_string()],
        restart_required: true,
        message: "Grok Build backup Model Profile installed without changing the primary default."
            .into(),
    })
}

type ClearModelPrepare = fn(&Path) -> Result<(Option<String>, String), String>;
type ClearModelWithProfilePrepare =
    fn(&Path, &ModelProfile) -> Result<(Option<String>, String), String>;

fn clear_one_model_file(
    path: &Path,
    backup_name: &str,
    prepare: ClearModelPrepare,
) -> Result<(), String> {
    let (original, content) = prepare(path)?;
    let Some(original) = original else {
        return Ok(());
    };
    backup_config(path, backup_name, &backup_timestamp())?;
    write_if_unchanged(path, Some(&original), &content)
}

fn clear_one_model_file_with_profile(
    path: &Path,
    backup_name: &str,
    profile: &ModelProfile,
    prepare: ClearModelWithProfilePrepare,
) -> Result<(), String> {
    let (original, content) = prepare(path, profile)?;
    let Some(original) = original else {
        return Ok(());
    };
    backup_config(path, backup_name, &backup_timestamp())?;
    write_if_unchanged(path, Some(&original), &content)
}

fn rollback(path: &Path, original: Option<&str>, written: &str) -> Result<(), String> {
    match original {
        Some(original) => write_private_live_if_unchanged(path, Some(written), original),
        None => remove_if_unchanged(path, written),
    }
}

fn write_pi_transaction(
    models_path: &Path,
    models_original: Option<&str>,
    models_content: &str,
    settings_path: &Path,
    settings_original: Option<&str>,
    settings_content: &str,
) -> Result<(), String> {
    write_private_live_if_unchanged(models_path, models_original, models_content)?;
    if let Err(error) = write_private_live_if_unchanged(settings_path, settings_original, settings_content) {
        return match rollback(models_path, models_original, models_content) {
            Ok(()) => Err(format!(
                "Pi settings update failed and models.json was rolled back: {error}"
            )),
            Err(rollback_error) => Err(format!(
                "Pi settings update failed ({error}); models.json rollback also failed ({rollback_error})"
            )),
        };
    }
    Ok(())
}

fn apply_pi(
    models_path: &Path,
    settings_path: &Path,
    profile: &ModelProfile,
    api_key: Option<String>,
    active: bool,
) -> Result<ModelApplyResult, String> {
    let (models_original, models_content) =
        prepare_pi_models_with_api_key(models_path, profile, api_key)?;
    if !active {
        write_private_live_if_unchanged(models_path, models_original.as_deref(), &models_content)?;
        return Ok(ModelApplyResult {
            agent: "pi".into(),
            profile: profile.id.clone(),
            files: vec![models_path.display().to_string()],
            restart_required: true,
            message: "Pi backup Model Profile installed without changing the default Model.".into(),
        });
    }
    let (settings_original, settings_content) = prepare_pi_settings(settings_path, profile)?;

    write_pi_transaction(
        models_path,
        models_original.as_deref(),
        &models_content,
        settings_path,
        settings_original.as_deref(),
        &settings_content,
    )?;

    Ok(ModelApplyResult {
        agent: "pi".into(),
        profile: profile.id.clone(),
        files: vec![
            models_path.display().to_string(),
            settings_path.display().to_string(),
        ],
        restart_required: true,
        message: "Pi custom provider and default model updated.".into(),
    })
}

fn clear_pi(
    models_path: &Path,
    settings_path: &Path,
    profile: &ModelProfile,
    active: bool,
) -> Result<(), String> {
    let (models_original, models_content) = prepare_clear_pi_models(models_path, profile)?;
    if !active {
        let Some(models_before) = models_original.as_deref() else {
            return Ok(());
        };
        return write_private_live_if_unchanged(models_path, Some(models_before), &models_content);
    }
    let (settings_original, settings_content) = prepare_clear_pi_settings(settings_path)?;
    if models_original.is_none() && settings_original.is_none() {
        return Ok(());
    }
    match (models_original.as_deref(), settings_original.as_deref()) {
        (Some(models_before), Some(settings_before)) => write_pi_transaction(
            models_path,
            Some(models_before),
            &models_content,
            settings_path,
            Some(settings_before),
            &settings_content,
        ),
        (Some(models_before), None) => {
            write_private_live_if_unchanged(models_path, Some(models_before), &models_content)
        }
        (None, Some(settings_before)) => {
            write_private_live_if_unchanged(settings_path, Some(settings_before), &settings_content)
        }
        (None, None) => Ok(()),
    }
}

fn clear_all_pi(models_path: &Path, settings_path: &Path) -> Result<(), String> {
    let (models_original, models_content) = prepare_clear_all_pi_models(models_path)?;
    let (settings_original, settings_content) = prepare_clear_pi_settings(settings_path)?;
    if models_original.is_none() && settings_original.is_none() {
        return Ok(());
    }
    match (models_original.as_deref(), settings_original.as_deref()) {
        (Some(models_before), Some(settings_before)) => write_pi_transaction(
            models_path,
            Some(models_before),
            &models_content,
            settings_path,
            Some(settings_before),
            &settings_content,
        ),
        (Some(models_before), None) => {
            write_private_live_if_unchanged(models_path, Some(models_before), &models_content)
        }
        (None, Some(settings_before)) => {
            write_private_live_if_unchanged(settings_path, Some(settings_before), &settings_content)
        }
        (None, None) => Ok(()),
    }
}

#[cfg(test)]
mod tests;
