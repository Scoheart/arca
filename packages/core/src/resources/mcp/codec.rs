//! Lossless MCP wire-format codecs.

use crate::domain::types::{HttpConfig, McpConfig, StdioConfig};
use crate::resources::deepseek_harness::valid_mcp_server_name;
use serde_json::{Map, Value};
use std::collections::HashMap;

const STANDARD_FIELDS: &[&str] = &["type", "command", "args", "env", "cwd", "url", "headers"];
const CODEX_FIELDS: &[&str] = &[
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
    "http_headers",
];
const OPENCODE_FIELDS: &[&str] = &[
    "type",
    "command",
    "args",
    "env",
    "environment",
    "cwd",
    "url",
    "headers",
];
const GEMINI_FIELDS: &[&str] = &[
    "type", "command", "args", "env", "cwd", "url", "httpUrl", "headers",
];
const WINDSURF_FIELDS: &[&str] = &[
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "serverUrl",
    "headers",
];
const CLINE_FIELDS: &[&str] = &[
    "transport",
    "transportType",
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
];
const WARP_FIELDS: &[&str] = &[
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "working_directory",
    "url",
    "headers",
];
const WARP_HTTP_FIELDS: &[&str] = &[
    "type",
    "command",
    "args",
    "cwd",
    "working_directory",
    "url",
    "headers",
];
const VTCODE_FIELDS: &[&str] = &[
    "command",
    "args",
    "env",
    "working_directory",
    "endpoint",
    "headers",
];
const KIMI_FIELDS: &[&str] = &[
    "transport",
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
];
const TRANSPORT_FIELDS: &[&str] = &[
    "transport",
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
];
const DSH_FIELDS: &[&str] = &[
    "serverName",
    "transport",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
];
const TABNINE_FIELDS: &[&str] = &[
    "transport",
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
];
const CONTINUE_FIELDS: &[&str] = &["type", "command", "args", "env", "cwd", "url"];
const GOOSE_FIELDS: &[&str] = &["type", "cmd", "args", "env", "envs", "cwd", "uri", "headers"];
const GOOSE_HTTP_FIELDS: &[&str] = &["type", "cmd", "args", "cwd", "uri", "headers"];
const VIBE_FIELDS: &[&str] = &[
    "transport",
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "headers",
];
const AGENTKUBE_FIELDS: &[&str] = &["transport", "command", "args", "env", "url"];
const CHATMCP_FIELDS: &[&str] = &["type", "command", "args", "env"];
const JUNIE_CLI_FIELDS: &[&str] = &["command", "args", "env", "url", "headers"];
const HEADERS_FIELD: &[&str] = &["headers"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Codec {
    Standard,
    WorkBuddy,
    ClaudeDesktop,
    ExplicitType,
    UrlInferred,
    JunieCli,
    Strands,
    Pi,
    VsCode,
    Codex,
    OpenCode,
    MiMo,
    Jcode,
    Jan,
    AnythingLlm,
    IbmBob,
    Gemini,
    Windsurf,
    Qoder,
    QoderWork,
    QwenWork,
    Copilot,
    Cline,
    Roo,
    Warp,
    Kimi,
    Transport,
    DeepseekHarness,
    Tabnine,
    Continue,
    Goose,
    Vibe,
    VtCode,
    AgentKube,
    ZCode,
    ChatMcp,
    StepCode,
    StdioOnly,
}

pub struct ObjectPatch {
    pub parent: &'static str,
    pub controlled: &'static [&'static str],
    pub fields: Vec<(String, Value)>,
}

pub struct EntryPatch {
    pub controlled: &'static [&'static str],
    pub fields: Vec<(String, Value)>,
    /// Fields required for a new entry but owned by the user once present.
    pub defaults: Vec<(String, Value)>,
    /// Connection fields nested inside an Agent-owned object. Adapters patch
    /// only the listed children so sibling policy fields survive.
    pub object_patches: Vec<ObjectPatch>,
}

pub fn for_agent(agent_id: &str) -> Codec {
    match agent_id {
        "workbuddy" | "workbuddy-cn" => Codec::WorkBuddy,
        "claude-desktop" => Codec::ClaudeDesktop,
        "claude-code" | "amazon-q" => Codec::ExplicitType,
        "cursor" | "zed" | "kiro" | "kiro-cli" | "junie" => Codec::UrlInferred,
        "strands-cli" => Codec::Strands,
        "junie-cli" => Codec::JunieCli,
        "pi" => Codec::Pi,
        "vscode" => Codec::VsCode,
        "codex" | "codex-desktop" | "codex-ide" => Codec::Codex,
        "opencode" | "opencode-desktop" | "kilo-vscode" | "kilo-desktop" => Codec::OpenCode,
        "goose-desktop" => Codec::Goose,
        "mimo-code" => Codec::MiMo,
        "jcode" => Codec::Jcode,
        "jan-desktop" | "jan-cli" => Codec::Jan,
        "anythingllm" => Codec::AnythingLlm,
        "ibm-bob" => Codec::IbmBob,
        "gemini" => Codec::Gemini,
        "kimi-code" | "kimi-code-desktop" => Codec::Kimi,
        "windsurf" => Codec::Windsurf,
        "qoder" | "qoder-cli" | "qoder-desktop" => Codec::Qoder,
        "qoderwork" => Codec::QoderWork,
        "qwenwork" => Codec::QwenWork,
        "step-code" => Codec::StepCode,
        "copilot-cli" => Codec::Copilot,
        "cline" | "cline-cli" => Codec::Cline,
        "roo-code" => Codec::Roo,
        "warp" => Codec::Warp,
        "deepseek-harness" | "deepseek-harness-desktop" => Codec::DeepseekHarness,
        _ => Codec::Standard,
    }
}

pub fn from_name(name: Option<&str>, agent_id: &str) -> Codec {
    match name {
        Some("standard") => Codec::Standard,
        Some("workbuddy") => Codec::WorkBuddy,
        Some("claude_desktop") => Codec::ClaudeDesktop,
        Some("explicit_type") => Codec::ExplicitType,
        Some("url_inferred") => Codec::UrlInferred,
        Some("strands") => Codec::Strands,
        Some("junie_cli") => Codec::JunieCli,
        Some("pi") => Codec::Pi,
        Some("vscode") => Codec::VsCode,
        Some("codex") => Codec::Codex,
        Some("opencode") => Codec::OpenCode,
        Some("mimo") => Codec::MiMo,
        Some("jcode") => Codec::Jcode,
        Some("jan") => Codec::Jan,
        Some("anythingllm") => Codec::AnythingLlm,
        Some("ibm_bob") => Codec::IbmBob,
        Some("gemini") => Codec::Gemini,
        Some("windsurf") => Codec::Windsurf,
        Some("qoder") => Codec::Qoder,
        Some("qoderwork") => Codec::QoderWork,
        Some("qwenwork") => Codec::QwenWork,
        Some("copilot") => Codec::Copilot,
        Some("cline") => Codec::Cline,
        Some("roo") => Codec::Roo,
        Some("warp") => Codec::Warp,
        Some("kimi") => Codec::Kimi,
        Some("transport") => Codec::Transport,
        Some("deepseek-harness") => Codec::DeepseekHarness,
        Some("tabnine") => Codec::Tabnine,
        Some("continue") => Codec::Continue,
        Some("goose") => Codec::Goose,
        Some("vibe") => Codec::Vibe,
        Some("vtcode") => Codec::VtCode,
        Some("agentkube") => Codec::AgentKube,
        Some("zcode") => Codec::ZCode,
        Some("chatmcp") => Codec::ChatMcp,
        Some("server_url") => Codec::Windsurf,
        Some("url_transport") => Codec::Kimi,
        Some("stdio_only") => Codec::StdioOnly,
        Some("stepcode") => Codec::StepCode,
        _ => for_agent(agent_id),
    }
}

/// Convert a catalog config to the canonical value that will be observed after
/// writing it to, then reading it back from, a specific Agent. Some formats
/// collapse several HTTP labels into one wire representation.
pub fn normalize_for_agent(agent_id: &str, config: &McpConfig) -> McpConfig {
    normalize_with_codec(for_agent(agent_id), config)
}

pub fn normalize_with_codec(codec: Codec, config: &McpConfig) -> McpConfig {
    let Ok(patch) = codec.patch(config) else {
        return config.clone();
    };
    let mut fields: Map<String, Value> = patch.fields.into_iter().collect();
    for object_patch in patch.object_patches {
        if !object_patch.fields.is_empty() {
            fields.insert(
                object_patch.parent.into(),
                Value::Object(object_patch.fields.into_iter().collect()),
            );
        }
    }
    let value = Value::Object(fields);
    codec.decode(&value).unwrap_or_else(|| config.clone())
}

impl Codec {
    /// Reject an existing entry that the Agent explicitly marks inactive. Arca
    /// must not silently rewrite a disabled entry and present it as effective.
    /// Native-toggle codecs validate the flag here and filter active reads separately.
    pub fn validate_existing_entry(self, value: &Value) -> Result<(), String> {
        let object = value
            .as_object()
            .ok_or_else(|| "MCP entry is not an object".to_string())?;
        match self {
            Codec::DeepseekHarness => validate_deepseek_harness(object)?,
            Codec::MiMo => validate_active_field(object.get("enabled"), true, "enabled")?,
            Codec::Jcode => {
                validate_active_field(object.get("enabled"), true, "enabled")?;
                validate_active_field(object.get("disabled"), false, "disabled")?;
            }
            Codec::Jan => {
                if object.get("active").is_some_and(|value| !value.is_boolean()) {
                    return Err("Jan MCP entry switch 'active' is not a boolean".into());
                }
            }
            Codec::Goose => {
                if object.get("enabled").and_then(Value::as_bool).is_none() {
                    return Err("Goose MCP entry requires a boolean 'enabled' flag".into());
                }
                match object.get("type").and_then(Value::as_str) {
                    Some("stdio") => {
                        if object.get("cmd").and_then(Value::as_str).is_none()
                            || !object.get("args").and_then(Value::as_array)
                                .is_some_and(|args| args.iter().all(Value::is_string)) {
                            return Err("Goose stdio MCP entry requires cmd and a string args list".into());
                        }
                        if object.contains_key("env") && object.contains_key("envs") {
                            return Err("Goose stdio environment aliases 'env' and 'envs' are ambiguous".into());
                        }
                        if let Some(env) = object.get("env") {
                            if string_map(Some(env)).is_none() {
                                return Err("Goose stdio environment 'env' must be a string mapping".into());
                            }
                        }
                    }
                    Some("streamable_http") if object.get("uri").and_then(Value::as_str).is_some() => {},
                    _ => return Err("Goose built-in, platform and unknown extensions are not writable MCP entries".into()),
                }
                if let Some(envs) = object.get("envs") {
                    if string_map(Some(envs)).is_none() {
                        return Err("Goose environment 'envs' must be a string mapping".into());
                    }
                }
                if object.get("env_keys").is_some_and(|keys| {
                    !keys.as_array().is_some_and(|keys| keys.iter().all(Value::is_string))
                }) {
                    return Err("Goose environment 'env_keys' must be a string list".into());
                }
            }
            Codec::AnythingLlm => {
                if let Some(policy) = object.get("anythingllm") {
                    let policy = policy.as_object().ok_or("AnythingLLM policy is not an object")?;
                    validate_active_field(policy.get("autoStart"), true, "anythingllm.autoStart")?;
                }
            }
            Codec::IbmBob if object.contains_key("httpURL") => {
                return Err("Bob Shell MCP format must not be overwritten with the Bob IDE format".into());
            }
            Codec::WorkBuddy => {
                if object.get("disabled").is_some_and(|value| !value.is_boolean()) {
                    return Err("MCP entry switch 'disabled' is not a boolean".into());
                }
            },
            Codec::Pi => {
                if object.get("enabled").is_some_and(|value| !value.is_boolean()) {
                    return Err("Pi MCP entry switch 'enabled' is not a boolean".into());
                }
                if object.get("type").is_some_and(|value| {
                    !matches!(value.as_str(), Some("stdio" | "http" | "streamable-http"))
                }) {
                    return Err("Pi MCP supports stdio and Streamable HTTP, not legacy SSE".into());
                }
            },
            Codec::Strands => {
                for key in ["enabled", "disabled"] {
                    if object.get(key).is_some_and(|v| !v.is_boolean()) {
                        return Err(format!("Strands MCP {key} must be boolean"));
                    }
                }
                if ["auth", "http_headers", "env_http_headers"].iter().any(|key| object.contains_key(*key)) {
                    return Err("Manage this authenticated MCP entry in Strands CLI".into());
                }
                let protocol = object.get("transport").or_else(|| object.get("type"));
                if protocol.is_some_and(|v| !matches!(v.as_str(), Some("stdio" | "http" | "streamable-http" | "sse")))
                    || (object.contains_key("command") && object.contains_key("url"))
                    || (protocol.and_then(Value::as_str) == Some("stdio") && object.contains_key("url"))
                    || (protocol.is_some_and(|v| v.as_str() != Some("stdio")) && object.contains_key("command")) {
                    return Err("Unsupported or ambiguous Strands MCP transport".into());
                }
            }
            Codec::JunieCli => validate_junie_cli(object)?,
            Codec::QwenWork => {
                validate_active_field(object.get("enabled"), true, "enabled")?;
                if object.contains_key("_builtinId")
                    || matches!(object.get("_source").and_then(Value::as_str), Some("enterprise" | "market"))
                {
                    return Err("QwenWork managed connectors must be edited in QwenWork".into());
                }
            }
            Codec::ZCode => validate_active_field(object.get("enable"), true, "enable")?,
            Codec::AgentKube | Codec::VtCode | Codec::Kimi | Codec::StepCode => {
                validate_active_field(object.get("enabled"), true, "enabled")?
            }
            Codec::ChatMcp if contains_sensitive_auth(value) => {
                return Err(
                    "credential-bearing ChatMCP entries are external-managed and read-only in Arca"
                        .into(),
                )
            }
            _ => {}
        }
        Ok(())
    }

    pub fn validate_update(self, value: &Value, config: &McpConfig) -> Result<(), String> {
        if self == Codec::WorkBuddy || self == Codec::DeepseekHarness {
            self.decode_with_enabled(value).ok_or("invalid WorkBuddy or DeepSeek Harness MCP entry")?;
        } else if self == Codec::JunieCli {
            self.decode_with_enabled(value).ok_or("invalid Junie CLI MCP entry")?;
        } else {
            self.validate_existing_entry(value)?;
        }
        let _ = config;
        Ok(())
    }

    pub fn decode_with_enabled(self, value: &Value) -> Option<(McpConfig, bool)> {
        let enabled = match self {
            Codec::Strands => value.get("disabled").and_then(Value::as_bool).map(|flag| !flag)
                .or_else(|| value.get("enabled").and_then(Value::as_bool)).unwrap_or(true),
            Codec::WorkBuddy | Codec::DeepseekHarness => !value.as_object()?.get("disabled")
                .and_then(Value::as_bool).unwrap_or(false),
            Codec::Pi | Codec::JunieCli => value.as_object()?.get("enabled")
                .map(Value::as_bool).unwrap_or(Some(true))?,
            Codec::Jan => value.as_object()?.get("active")
                .map(Value::as_bool).unwrap_or(Some(true))?,
            Codec::Goose => value.as_object()?.get("enabled")?.as_bool()?,
            _ => return self.decode(value).map(|config| (config, true)),
        };
        self.validate_existing_entry(value).ok()?;
        self.decode_flat(value).map(|config| (config, enabled))
    }

    pub fn decode(self, value: &Value) -> Option<McpConfig> {
        self.validate_existing_entry(value).ok()?;
        if self == Codec::Strands {
            return self.decode_with_enabled(value).and_then(|(cfg, enabled)| enabled.then_some(cfg));
        }
        if (matches!(self, Codec::WorkBuddy | Codec::DeepseekHarness) && value.get("disabled") == Some(&Value::Bool(true)))
            || (matches!(self, Codec::Pi | Codec::JunieCli | Codec::Goose) && value.get("enabled") == Some(&Value::Bool(false)))
            || (self == Codec::Jan && value.get("active") == Some(&Value::Bool(false))) {
            return None;
        }
        if self == Codec::Cline {
            if let Some(transport) = value.as_object().and_then(|object| object.get("transport")) {
                return self.decode_flat(transport);
            }
        }
        self.decode_flat(value)
    }

    fn decode_flat(self, value: &Value) -> Option<McpConfig> {
        let object = value.as_object()?;
        if self == Codec::JunieCli {
            // The actual McpServerBean branches on non-null url before command.
            // Its nullable collection values are filtered by the native loader.
            let strings = |key: &str| -> Option<HashMap<String, String>> {
                Some(object.get(key)?.as_object()?.iter().filter_map(|(key,value)| {
                    value.as_str().map(|value| (key.clone(), value.to_string()))
                }).collect())
            };
            if let Some(url) = object.get("url").and_then(Value::as_str) {
                return Some(McpConfig::Http(HttpConfig { kind:"http".into(), url:url.into(), headers:strings("headers") }));
            }
            return Some(McpConfig::Stdio(StdioConfig {
                command:object.get("command")?.as_str()?.to_string(),
                args:object.get("args").and_then(Value::as_array).map(|values| {
                    values.iter().filter_map(Value::as_str).map(str::to_string).collect()
                }),
                env:strings("env"), cwd:None,
            }));
        }
        if self == Codec::ChatMcp {
            let kind = match object.get("type").and_then(Value::as_str) {
                Some("sse") => Some("sse"),
                Some("streamable") => Some("streamable-http"),
                _ => None,
            };
            if let (Some(kind), Some(url)) = (kind, object.get("command").and_then(Value::as_str)) {
                return Some(McpConfig::Http(HttpConfig {
                    kind: kind.into(),
                    url: url.into(),
                    headers: None,
                }));
            }
        }
        if self == Codec::Jcode && (object.contains_key("url") || object.get("type")
            .is_some_and(|value| !matches!(value.as_str(), Some("stdio")))) {
            return None;
        }
        if matches!(self, Codec::OpenCode | Codec::MiMo) {
            if let Some(command) = object.get("command").and_then(Value::as_array) {
                let mut command = command.iter().map(Value::as_str);
                let executable = command.next()??.to_string();
                let args = command
                    .collect::<Option<Vec<_>>>()?
                    .into_iter()
                    .map(str::to_string)
                    .collect::<Vec<_>>();
                return Some(McpConfig::Stdio(StdioConfig {
                    command: executable,
                    args: (!args.is_empty()).then_some(args),
                    env: string_map(object.get("environment")),
                    cwd: string_field(object, "cwd"),
                }));
            }
        }

        let command_key = if self == Codec::Goose {
            "cmd"
        } else {
            "command"
        };
        if let Some(command) = object.get(command_key).and_then(Value::as_str)
            .filter(|_| (self != Codec::Goose || object.get("type").and_then(Value::as_str) == Some("stdio"))
                && (self != Codec::DeepseekHarness || object.get("transport").and_then(Value::as_str) == Some("stdio"))) {
            return Some(McpConfig::Stdio(StdioConfig {
                command: command.to_string(),
                args: string_array(object.get("args")),
                env: string_map(if self == Codec::Goose {
                    object.get("envs").or_else(|| object.get("env"))
                } else { object.get("env") }),
                cwd: string_field(
                    object,
                    if matches!(self, Codec::Warp | Codec::VtCode) {
                        "working_directory"
                    } else {
                        "cwd"
                    },
                ),
            }));
        }

        let (url_key, default_kind) = match self {
            Codec::Gemini if object.get("httpUrl").and_then(Value::as_str).is_some() => {
                ("httpUrl", "streamable-http")
            }
            Codec::Gemini => ("url", "sse"),
            Codec::Windsurf if object.get("serverUrl").and_then(Value::as_str).is_some() => {
                ("serverUrl", "streamable-http")
            }
            Codec::Goose => ("uri", "streamable-http"),
            Codec::VtCode => ("endpoint", "streamable-http"),
            _ => ("url", "http"),
        };
        let url = object.get(url_key).and_then(Value::as_str)?.to_string();
        let raw_kind = match self {
            Codec::Strands => object.get("transport").or_else(|| object.get("type")).and_then(Value::as_str),
            Codec::Kimi | Codec::Transport | Codec::DeepseekHarness | Codec::Tabnine | Codec::Vibe | Codec::AgentKube => {
                object.get("transport").and_then(Value::as_str)
            }
            _ => object.get("type").and_then(Value::as_str),
        };
        let kind = match (self, raw_kind) {
            (Codec::OpenCode, Some("remote")) => "http",
            (Codec::MiMo, Some("remote")) => "http",
            (Codec::AnythingLlm, Some("streamable")) => "streamable-http",
            (Codec::Cline, Some("streamableHttp")) => "streamable-http",
            (Codec::Goose, Some("streamable_http")) => "streamable-http",
            (_, Some("remote" | "http")) => "http",
            (_, Some("streamableHttp" | "streamable-http")) => "streamable-http",
            (_, Some("sse")) => "sse",
            (_, Some("ws")) => "ws",
            (_, Some(kind)) => kind,
            _ => default_kind,
        }
        .to_string();
        let headers = match self {
            Codec::Codex | Codec::StepCode => string_map(object.get("http_headers")),
            Codec::Continue => nested_string_map(object, "requestOptions", "headers"),
            Codec::Tabnine => nested_string_map(object, "requestInit", "headers"),
            _ => string_map(object.get("headers")),
        };
        Some(McpConfig::Http(HttpConfig { kind, url, headers }))
    }

    pub fn patch(self, config: &McpConfig) -> Result<EntryPatch, String> {
        if matches!(config, McpConfig::Http(_)) {
            if self == Codec::ClaudeDesktop {
                return Err(
                    "Claude Desktop's local config accepts stdio servers only; add remote MCPs as Claude Connectors"
                        .into(),
                );
            }
            if matches!(self, Codec::StdioOnly | Codec::Jcode) {
                return Err(
                    "this Agent's file-based MCP configuration accepts stdio servers only".into(),
                );
            }
        }
        let mut fields = Vec::new();
        let mut defaults = Vec::new();
        if self == Codec::ZCode {
            defaults.push(("enable".into(), Value::Bool(true)));
        }
        if self == Codec::Jan {
            defaults.push(("active".into(), Value::Bool(true)));
        }
        let mut object_patches = Vec::new();
        match config {
            McpConfig::Stdio(stdio) => match self {
                Codec::JunieCli => {
                    reject_cwd(stdio, "Junie CLI")?;
                    push_stdio_fields(&mut fields, stdio, "cwd");
                }
                Codec::ExplicitType | Codec::ZCode | Codec::Qoder | Codec::QoderWork | Codec::QwenWork | Codec::Jan => {
                    fields.push(("type".into(), Value::String("stdio".into())));
                    push_stdio_fields(&mut fields, stdio, "cwd");
                }
                Codec::OpenCode | Codec::MiMo => {
                    if self == Codec::MiMo {
                        reject_cwd(stdio, "MiMoCode")?;
                    }
                    fields.push(("type".into(), Value::String("local".into())));
                    let mut command = vec![Value::String(stdio.command.clone())];
                    command.extend(
                        stdio
                            .args
                            .clone()
                            .unwrap_or_default()
                            .into_iter()
                            .map(Value::String),
                    );
                    fields.push(("command".into(), Value::Array(command)));
                    push_optional(&mut fields, "environment", &stdio.env);
                    push_optional(&mut fields, "cwd", &stdio.cwd);
                }
                Codec::Jcode => {
                    reject_cwd(stdio, "jcode")?;
                    push_stdio_fields(&mut fields, stdio, "cwd");
                }
                Codec::VsCode => {
                    fields.push(("type".into(), Value::String("stdio".into())));
                    push_stdio_fields(&mut fields, stdio, "cwd");
                }
                Codec::Copilot => {
                    fields.push(("type".into(), Value::String("local".into())));
                    push_stdio_fields(&mut fields, stdio, "cwd");
                    defaults.push((
                        "tools".into(),
                        Value::Array(vec![Value::String("*".into())]),
                    ));
                }
                Codec::Cline => {
                    let mut transport = vec![
                        ("type".into(), Value::String("stdio".into())),
                        ("command".into(), Value::String(stdio.command.clone())),
                    ];
                    push_optional(&mut transport, "args", &stdio.args);
                    push_optional(&mut transport, "env", &stdio.env);
                    push_optional(&mut transport, "cwd", &stdio.cwd);
                    fields.push((
                        "transport".into(),
                        Value::Object(transport.into_iter().collect()),
                    ));
                }
                Codec::Warp => push_stdio_fields(&mut fields, stdio, "working_directory"),
                Codec::VtCode => push_stdio_fields(&mut fields, stdio, "working_directory"),
                Codec::Kimi => push_stdio_fields(&mut fields, stdio, "cwd"),
                Codec::Transport | Codec::Strands | Codec::DeepseekHarness => {
                    fields.push(("transport".into(), Value::String("stdio".into())));
                    push_stdio_fields(&mut fields, stdio, "cwd");
                    if self == Codec::DeepseekHarness && stdio.command.is_empty() {
                        return Err("DeepSeek Harness requires a stdio command".into());
                    }
                }
                Codec::Tabnine => {
                    push_stdio_fields(&mut fields, stdio, "cwd");
                    object_patches.push(ObjectPatch {
                        parent: "requestInit",
                        controlled: HEADERS_FIELD,
                        fields: Vec::new(),
                    });
                }
                Codec::Continue => {
                    fields.push(("type".into(), Value::String("stdio".into())));
                    push_stdio_fields(&mut fields, stdio, "cwd");
                    object_patches.push(ObjectPatch {
                        parent: "requestOptions",
                        controlled: HEADERS_FIELD,
                        fields: Vec::new(),
                    });
                }
                Codec::Goose => {
                    fields.push(("type".into(), Value::String("stdio".into())));
                    fields.push(("cmd".into(), Value::String(stdio.command.clone())));
                    fields.push((
                        "args".into(),
                        Value::Array(
                            stdio
                                .args
                                .clone()
                                .unwrap_or_default()
                                .into_iter()
                                .map(Value::String)
                                .collect(),
                        ),
                    ));
                    push_optional(&mut fields, "envs", &stdio.env);
                    push_optional(&mut fields, "cwd", &stdio.cwd);
                    defaults.push(("description".into(), Value::String(String::new())));
                    defaults.push(("enabled".into(), Value::Bool(true)));
                }
                Codec::Vibe => {
                    fields.push(("transport".into(), Value::String("stdio".into())));
                    push_stdio_fields(&mut fields, stdio, "cwd");
                }
                Codec::AgentKube => {
                    reject_cwd(stdio, "Agentkube")?;
                    fields.push(("transport".into(), Value::String("stdio".into())));
                    fields.push(("command".into(), Value::String(stdio.command.clone())));
                    push_optional(&mut fields, "args", &stdio.args);
                    push_optional(&mut fields, "env", &stdio.env);
                    defaults.push(("enabled".into(), Value::Bool(true)));
                }
                Codec::ChatMcp => {
                    reject_cwd(stdio, "ChatMCP")?;
                    fields.push(("type".into(), Value::String("stdio".into())));
                    fields.push(("command".into(), Value::String(stdio.command.clone())));
                    push_optional(&mut fields, "args", &stdio.args);
                    push_optional(&mut fields, "env", &stdio.env);
                }
                _ => push_stdio_fields(&mut fields, stdio, "cwd"),
            },
            McpConfig::Http(http) => match self {
                Codec::ExplicitType | Codec::ZCode | Codec::Jan => {
                    if self == Codec::Jan {
                        require_http_kind(http, "Jan", &["http", "streamable-http"])?;
                    }
                    fields.push((
                        "type".into(),
                        Value::String(if http.kind == "sse" { "sse" } else { "http" }.into()),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::WorkBuddy => {
                    require_http_kind(http, "WorkBuddy", &["http", "streamable-http", "sse"])?;
                    if http.kind == "sse" {
                        fields.push(("type".into(), Value::String("sse".into())));
                    }
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::UrlInferred => push_http_fields(&mut fields, http, "url", "headers"),
                Codec::JunieCli => {
                    require_http_kind(http, "Junie CLI", &["http", "streamable-http", "sse"])?;
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Pi => {
                    require_http_kind(http, "Pi", &["http", "streamable-http"])?;
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::OpenCode | Codec::MiMo => {
                    if self == Codec::MiMo {
                        require_http_kind(http, "MiMoCode", &["http", "streamable-http"])?;
                    }
                    fields.push(("type".into(), Value::String("remote".into())));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::AnythingLlm | Codec::IbmBob => {
                    require_http_kind(http, "Agent", if self == Codec::IbmBob {
                        &["http", "streamable-http"]
                    } else {
                        &["http", "streamable-http", "sse"]
                    })?;
                    fields.push(("type".into(), Value::String(if http.kind == "sse" {
                        "sse"
                    } else if self == Codec::AnythingLlm {
                        "streamable"
                    } else {
                        "streamable-http"
                    }.into())));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Codex => push_http_fields(&mut fields, http, "url", "http_headers"),
                Codec::StepCode => {
                    require_http_kind(http, "Step Code", &["http", "streamable-http"])?;
                    push_http_fields(&mut fields, http, "url", "http_headers");
                }
                Codec::Gemini => push_http_fields(
                    &mut fields,
                    http,
                    if http.kind == "sse" { "url" } else { "httpUrl" },
                    "headers",
                ),
                Codec::Windsurf => push_http_fields(&mut fields, http, "serverUrl", "headers"),
                Codec::QoderWork | Codec::QwenWork => {
                    if self == Codec::QwenWork {
                        require_http_kind(http, "QwenWork", &["http", "streamable-http", "sse"])?;
                    }
                    fields.push((
                        "type".into(),
                        Value::String(
                            if http.kind == "sse" {
                                "sse"
                            } else {
                                "streamable-http"
                            }
                            .into(),
                        ),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Qoder => {
                    fields.push((
                        "type".into(),
                        Value::String(
                            match http.kind.as_str() {
                                "sse" => "sse",
                                "ws" => "ws",
                                _ => "http",
                            }
                            .into(),
                        ),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::VsCode => {
                    fields.push((
                        "type".into(),
                        Value::String(if http.kind == "sse" { "sse" } else { "http" }.into()),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Copilot => {
                    fields.push((
                        "type".into(),
                        Value::String(if http.kind == "sse" { "sse" } else { "http" }.into()),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                    defaults.push((
                        "tools".into(),
                        Value::Array(vec![Value::String("*".into())]),
                    ));
                }
                Codec::Cline => {
                    let mut transport = vec![
                        (
                            "type".into(),
                            Value::String(
                                if http.kind == "sse" {
                                    "sse"
                                } else {
                                    "streamableHttp"
                                }
                                .into(),
                            ),
                        ),
                        ("url".into(), Value::String(http.url.clone())),
                    ];
                    push_optional(&mut transport, "headers", &http.headers);
                    fields.push((
                        "transport".into(),
                        Value::Object(transport.into_iter().collect()),
                    ));
                }
                Codec::Roo => {
                    fields.push((
                        "type".into(),
                        Value::String(
                            if http.kind == "sse" {
                                "sse"
                            } else {
                                "streamable-http"
                            }
                            .into(),
                        ),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Warp => push_http_fields(&mut fields, http, "url", "headers"),
                Codec::VtCode => push_http_fields(&mut fields, http, "endpoint", "headers"),
                Codec::Kimi => {
                    if http.kind == "sse" {
                        fields.push(("transport".into(), Value::String("sse".into())));
                    }
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::DeepseekHarness => {
                    require_http_kind(http, "DeepSeek Harness", &["http", "streamable-http"])?;
                    if http.url.is_empty() { return Err("DeepSeek Harness requires a Streamable HTTP URL".into()); }
                    fields.push(("transport".into(), Value::String("streamable-http".into())));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Transport | Codec::Strands => {
                    fields.push((
                        "transport".into(),
                        Value::String(if http.kind == "sse" { "sse" } else { "http" }.into()),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::Tabnine => {
                    if http.kind == "sse" {
                        fields.push(("transport".into(), Value::String("sse".into())));
                    }
                    fields.push(("url".into(), Value::String(http.url.clone())));
                    let mut nested = Vec::new();
                    push_optional(&mut nested, "headers", &http.headers);
                    object_patches.push(ObjectPatch {
                        parent: "requestInit",
                        controlled: HEADERS_FIELD,
                        fields: nested,
                    });
                }
                Codec::Continue => {
                    fields.push((
                        "type".into(),
                        Value::String(
                            if http.kind == "sse" {
                                "sse"
                            } else {
                                "streamable-http"
                            }
                            .into(),
                        ),
                    ));
                    fields.push(("url".into(), Value::String(http.url.clone())));
                    let mut nested = Vec::new();
                    push_optional(&mut nested, "headers", &http.headers);
                    object_patches.push(ObjectPatch {
                        parent: "requestOptions",
                        controlled: HEADERS_FIELD,
                        fields: nested,
                    });
                }
                Codec::Goose => {
                    if http.kind == "sse" {
                        return Err(
                            "Goose no longer accepts SSE extensions; use Streamable HTTP".into(),
                        );
                    }
                    fields.push(("type".into(), Value::String("streamable_http".into())));
                    push_http_fields(&mut fields, http, "uri", "headers");
                    defaults.push(("description".into(), Value::String(String::new())));
                    defaults.push(("enabled".into(), Value::Bool(true)));
                }
                Codec::Vibe => {
                    if http.kind == "sse" {
                        return Err("Mistral Vibe does not support the legacy SSE transport".into());
                    }
                    fields.push((
                        "transport".into(),
                        Value::String(
                            if http.kind == "streamable-http" {
                                "streamable-http"
                            } else {
                                "http"
                            }
                            .into(),
                        ),
                    ));
                    push_http_fields(&mut fields, http, "url", "headers");
                }
                Codec::AgentKube => {
                    if http.kind != "sse" {
                        return Err("Agentkube accepts remote MCP servers over SSE only".into());
                    }
                    reject_headers(http, "Agentkube")?;
                    fields.push(("transport".into(), Value::String("sse".into())));
                    fields.push(("url".into(), Value::String(http.url.clone())));
                    defaults.push(("enabled".into(), Value::Bool(true)));
                }
                Codec::ChatMcp => {
                    require_http_kind(http, "ChatMCP", &["http", "streamable-http", "sse"])?;
                    reject_headers(http, "ChatMCP")?;
                    fields.push((
                        "type".into(),
                        Value::String(
                            if http.kind == "sse" {
                                "sse"
                            } else {
                                "streamable"
                            }
                            .into(),
                        ),
                    ));
                    fields.push(("command".into(), Value::String(http.url.clone())));
                }
                _ => {
                    if http.kind != "http" {
                        fields.push(("type".into(), Value::String(http.kind.clone())));
                    }
                    push_http_fields(&mut fields, http, "url", "headers");
                }
            },
        }
        Ok(EntryPatch {
            controlled: match (self, config) {
                // Warp permits environment variables on URL-based entries for
                // runtime substitution. Arca cannot model those as HTTP headers,
                // so they remain Agent-owned when the URL is updated.
                (Codec::Warp, McpConfig::Http(_)) => WARP_HTTP_FIELDS,
                // Goose also resolves native HTTP substitutions from envs and
                // env_keys. HttpConfig does not own that environment context.
                (Codec::Goose, McpConfig::Http(_)) => GOOSE_HTTP_FIELDS,
                _ => self.controlled_fields(),
            },
            fields,
            defaults,
            object_patches,
        })
    }

    fn controlled_fields(self) -> &'static [&'static str] {
        match self {
            Codec::Codex | Codec::StepCode => CODEX_FIELDS,
            Codec::OpenCode | Codec::MiMo => OPENCODE_FIELDS,
            Codec::Gemini => GEMINI_FIELDS,
            Codec::Windsurf => WINDSURF_FIELDS,
            Codec::Cline => CLINE_FIELDS,
            Codec::Warp => WARP_FIELDS,
            Codec::Kimi => KIMI_FIELDS,
            Codec::Transport | Codec::Strands => TRANSPORT_FIELDS,
            Codec::DeepseekHarness => DSH_FIELDS,
            Codec::Tabnine => TABNINE_FIELDS,
            Codec::Continue => CONTINUE_FIELDS,
            Codec::Goose => GOOSE_FIELDS,
            Codec::Vibe => VIBE_FIELDS,
            Codec::VtCode => VTCODE_FIELDS,
            Codec::AgentKube => AGENTKUBE_FIELDS,
            Codec::ChatMcp => CHATMCP_FIELDS,
            Codec::JunieCli => JUNIE_CLI_FIELDS,
            _ => STANDARD_FIELDS,
        }
    }
}

fn validate_deepseek_harness(object: &Map<String, Value>) -> Result<(), String> {
    if object.get("disabled").is_some_and(|v| !v.is_boolean()) { return Err("DeepSeek Harness disabled must be boolean".into()); }
    if let Some(server_name) = object.get("serverName") {
        if !server_name.as_str().is_some_and(valid_mcp_server_name) {
            return Err("DeepSeek Harness serverName must match [A-Za-z0-9_-]{1,32}".into());
        }
    }
    for key in ["command", "url", "cwd"] {
        if object.get(key).is_some_and(|v| !v.is_string()) { return Err(format!("DeepSeek Harness {key} must be a string")); }
    }
    if object.get("args").is_some_and(|v| !v.as_array().is_some_and(|a| a.iter().all(Value::is_string))) { return Err("DeepSeek Harness args must be strings".into()); }
    for key in ["env", "headers"] {
        if object.get(key).is_some_and(|v| string_map(Some(v)).is_none()) { return Err(format!("DeepSeek Harness {key} must be a string mapping")); }
    }
    let nonempty = |key: &str| object.get(key).is_some_and(|v| match v { Value::String(s) => !s.is_empty(), Value::Array(a) => !a.is_empty(), Value::Object(o) => !o.is_empty(), _ => true });
    match object.get("transport").and_then(Value::as_str) {
        Some("stdio") if nonempty("command") && !nonempty("url") && !nonempty("headers") => {},
        Some("streamable-http") if nonempty("url") && !["command", "args", "env", "cwd"].iter().any(|k| nonempty(k)) => {},
        _ => return Err("DeepSeek Harness supports stdio or Streamable HTTP without cross-transport fields".into()),
    }
    Ok(())
}

// Junie CLI 3893.6 McpServerBean has seven fields; OAuth and enabled are
// native policy. Reject malformed known fields, preserving all unknown keys.
fn validate_junie_cli(object: &Map<String, Value>) -> Result<(), String> {
    for field in ["command", "url"] {
        if object.get(field).is_some_and(|value| !value.is_null() && !value.is_string()) {
            return Err(format!("Junie CLI MCP field '{field}' is not a nullable string"));
        }
    }
    if object.get("args").is_some_and(|value| !value.is_null()
        && !value.as_array().is_some_and(|values| values.iter().all(|value| value.is_null() || value.is_string()))) {
        return Err("Junie CLI MCP field 'args' is not a nullable string array".into());
    }
    for field in ["env", "headers"] {
        if object.get(field).is_some_and(|value| !value.is_null()
            && !value.as_object().is_some_and(|values| values.values().all(|value| value.is_null() || value.is_string()))) {
            return Err(format!("Junie CLI MCP field '{field}' is not a nullable string map"));
        }
    }
    if object.get("enabled").is_some_and(|value| !value.is_boolean()) {
        return Err("Junie CLI MCP switch 'enabled' is not a boolean".into());
    }
    if object.get("oauth").is_some_and(|value| !value.is_null() && !value.is_object()) {
        return Err("Junie CLI MCP policy 'oauth' is not a nullable object".into());
    }
    Ok(())
}

fn validate_active_field(
    value: Option<&Value>,
    active_value: bool,
    field: &str,
) -> Result<(), String> {
    match value {
        None => Ok(()),
        Some(Value::Bool(value)) if *value == active_value => Ok(()),
        Some(Value::Bool(_)) => Err(format!(
            "MCP entry is disabled by '{field}'; enable it in the Agent before Arca updates it"
        )),
        Some(_) => Err(format!(
            "MCP entry switch '{field}' is not a boolean; refusing to infer state"
        )),
    }
}

fn contains_sensitive_auth(value: &Value) -> bool {
    match value {
        Value::Object(object) => object.iter().any(|(key, value)| {
            let normalized = key
                .chars()
                .filter(|character| character.is_ascii_alphanumeric())
                .flat_map(char::to_lowercase)
                .collect::<String>();
            matches!(normalized.as_str(), "oauth" | "token" | "clientsecret")
                || contains_sensitive_auth(value)
        }),
        Value::Array(values) => values.iter().any(contains_sensitive_auth),
        _ => false,
    }
}

pub fn decode_any(value: &Value) -> Option<McpConfig> {
    [
        Codec::Standard,
        Codec::OpenCode,
        Codec::Gemini,
        Codec::Windsurf,
        Codec::Codex,
        Codec::Cline,
    ]
    .into_iter()
    .find_map(|codec| codec.decode(value))
}

fn string_field(object: &Map<String, Value>, key: &str) -> Option<String> {
    object.get(key).and_then(Value::as_str).map(str::to_string)
}

fn string_array(value: Option<&Value>) -> Option<Vec<String>> {
    let values = value?.as_array()?;
    values
        .iter()
        .map(|value| value.as_str().map(str::to_string))
        .collect()
}

fn string_map(value: Option<&Value>) -> Option<HashMap<String, String>> {
    let object = value?.as_object()?;
    object
        .iter()
        .map(|(key, value)| Some((key.clone(), value.as_str()?.to_string())))
        .collect()
}

fn reject_cwd(config: &StdioConfig, agent: &str) -> Result<(), String> {
    if config.cwd.is_some() {
        return Err(format!(
            "{agent}'s documented MCP schema does not support cwd"
        ));
    }
    Ok(())
}

fn reject_headers(config: &HttpConfig, agent: &str) -> Result<(), String> {
    if config.headers.is_some() {
        return Err(format!(
            "{agent}'s documented remote MCP schema does not support custom headers"
        ));
    }
    Ok(())
}

fn require_http_kind(config: &HttpConfig, agent: &str, allowed: &[&str]) -> Result<(), String> {
    if !allowed.contains(&config.kind.as_str()) {
        return Err(format!(
            "{agent}'s documented MCP schema does not support the '{}' transport",
            config.kind
        ));
    }
    Ok(())
}

fn nested_string_map(
    object: &Map<String, Value>,
    parent: &str,
    child: &str,
) -> Option<HashMap<String, String>> {
    object
        .get(parent)
        .and_then(Value::as_object)
        .and_then(|nested| string_map(nested.get(child)))
}

fn push_stdio_fields(fields: &mut Vec<(String, Value)>, stdio: &StdioConfig, cwd_key: &str) {
    fields.push(("command".into(), Value::String(stdio.command.clone())));
    push_optional(fields, "args", &stdio.args);
    push_optional(fields, "env", &stdio.env);
    push_optional(fields, cwd_key, &stdio.cwd);
}

fn push_http_fields(
    fields: &mut Vec<(String, Value)>,
    http: &HttpConfig,
    url_key: &str,
    headers_key: &str,
) {
    fields.push((url_key.into(), Value::String(http.url.clone())));
    push_optional(fields, headers_key, &http.headers);
}

fn push_optional<T: serde::Serialize>(
    fields: &mut Vec<(String, Value)>,
    key: &str,
    value: &Option<T>,
) {
    if let Some(value) = value {
        if let Ok(value) = serde_json::to_value(value) {
            fields.push((key.into(), value));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn junie_cli_url_precedes_command_and_native_enabled_is_not_inferred_from_type() {
        let raw = serde_json::json!({"command":"ignored", "url":"https://example.invalid/mcp",
            "type":"unknown-native-field", "enabled":false, "headers":{"X-Test":"value","X-Null":null}});
        let (config, enabled) = Codec::JunieCli.decode_with_enabled(&raw).unwrap();
        assert!(!enabled);
        assert!(matches!(config, McpConfig::Http(ref http) if http.kind == "http"
            && http.headers.as_ref().unwrap().len() == 1));
        assert!(Codec::JunieCli.decode(&raw).is_none());
        let local = serde_json::json!({"command":"tool","url":null,"args":[null,"one"],"env":{"KEEP":"value","OMIT":null}});
        assert!(matches!(Codec::JunieCli.decode(&local), Some(McpConfig::Stdio(ref stdio))
            if stdio.args.as_ref().unwrap() == &["one"] && stdio.env.as_ref().unwrap().len() == 1));
        for invalid in [serde_json::json!({"command":"tool","enabled":null}),
            serde_json::json!({"command":"tool","args":[1]}),
            serde_json::json!({"command":"tool","env":{"BAD":false}})] {
            assert!(Codec::JunieCli.decode_with_enabled(&invalid).is_none());
        }
    }

    #[test]
    fn junie_cli_owns_only_native_connection_fields_and_rejects_unsupported_cwd() {
        let local = StdioConfig { command:"tool".into(), args:None, env:None, cwd:Some("/fixture".into()) };
        assert!(Codec::JunieCli.patch(&McpConfig::Stdio(local)).is_err());
        let remote = McpConfig::Http(HttpConfig { kind:"sse".into(), url:"https://example.invalid/sse".into(), headers:None });
        let patch = Codec::JunieCli.patch(&remote).unwrap();
        assert!(patch.fields.iter().all(|(key,_)| key != "type"));
        for field in ["enabled", "oauth", "type", "cwd", "timeout"] {
            assert!(!patch.controlled.contains(&field));
        }
        assert_eq!(for_agent("junie-cli"), Codec::JunieCli);
        assert_eq!(for_agent("junie"), Codec::UrlInferred);
    }

    #[test]
    fn opencode_local_roundtrip_uses_command_array() {
        let raw = serde_json::json!({
            "type": "local",
            "command": ["npx", "-y", "server"],
            "environment": {"TOKEN": "value"},
            "enabled": false
        });
        let config = Codec::OpenCode.decode(&raw).unwrap();
        let patch = Codec::OpenCode.patch(&config).unwrap();
        let fields: Map<String, Value> = patch.fields.into_iter().collect();
        assert_eq!(
            fields["command"],
            serde_json::json!(["npx", "-y", "server"])
        );
        assert_eq!(fields["type"], "local");
        assert_eq!(fields["environment"]["TOKEN"], "value");
    }

    #[test]
    fn agent_specific_remote_keys_are_canonical() {
        let config = McpConfig::Http(HttpConfig {
            kind: "streamable-http".into(),
            url: "https://example.com/mcp".into(),
            headers: None,
        });
        let open: Map<String, Value> = Codec::OpenCode
            .patch(&config)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        let codex: Map<String, Value> = Codec::Codex
            .patch(&config)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        let gemini: Map<String, Value> = Codec::Gemini
            .patch(&config)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        let windsurf: Map<String, Value> = Codec::Windsurf
            .patch(&config)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        assert_eq!(open["type"], "remote");
        assert!(codex.contains_key("url") && !codex.contains_key("type"));
        assert!(gemini.contains_key("httpUrl") && !gemini.contains_key("url"));
        assert!(windsurf.contains_key("serverUrl") && !windsurf.contains_key("url"));
    }

    #[test]
    fn explicit_and_inferred_transports_follow_agent_schemas() {
        let local = McpConfig::Stdio(StdioConfig {
            command: "npx".into(),
            args: None,
            env: None,
            cwd: None,
        });
        let remote = McpConfig::Http(HttpConfig {
            kind: "streamable-http".into(),
            url: "https://example.com/mcp".into(),
            headers: None,
        });

        let explicit_local: Map<String, Value> = Codec::ExplicitType
            .patch(&local)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        let explicit_remote: Map<String, Value> = Codec::ExplicitType
            .patch(&remote)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        let inferred_remote: Map<String, Value> = Codec::UrlInferred
            .patch(&remote)
            .unwrap()
            .fields
            .into_iter()
            .collect();

        assert_eq!(explicit_local["type"], "stdio");
        assert_eq!(explicit_remote["type"], "http");
        assert!(!inferred_remote.contains_key("type"));
        assert_eq!(
            Codec::UrlInferred.decode(&Value::Object(inferred_remote)),
            Some(McpConfig::Http(HttpConfig {
                kind: "http".into(),
                url: "https://example.com/mcp".into(),
                headers: None,
            }))
        );
    }

    #[test]
    fn qoder_preserves_websocket_transport() {
        let remote = McpConfig::Http(HttpConfig {
            kind: "ws".into(),
            url: "wss://example.com/mcp".into(),
            headers: None,
        });
        let fields: Map<String, Value> = Codec::Qoder
            .patch(&remote)
            .unwrap()
            .fields
            .into_iter()
            .collect();

        assert_eq!(fields["type"], "ws");
        assert_eq!(Codec::Qoder.decode(&Value::Object(fields)), Some(remote));
    }

    #[test]
    fn qoderwork_uses_documented_transport_types() {
        let local = McpConfig::Stdio(StdioConfig {
            command: "npx".into(),
            args: Some(vec!["-y".into(), "server".into()]),
            env: None,
            cwd: None,
        });
        let remote = McpConfig::Http(HttpConfig {
            kind: "http".into(),
            url: "https://example.com/mcp".into(),
            headers: None,
        });
        let local_fields: Map<String, Value> = Codec::QoderWork
            .patch(&local)
            .unwrap()
            .fields
            .into_iter()
            .collect();
        let remote_fields: Map<String, Value> = Codec::QoderWork
            .patch(&remote)
            .unwrap()
            .fields
            .into_iter()
            .collect();

        assert_eq!(local_fields["type"], "stdio");
        assert_eq!(remote_fields["type"], "streamable-http");
        assert_eq!(
            Codec::QoderWork.decode(&Value::Object(remote_fields)),
            Some(McpConfig::Http(HttpConfig {
                kind: "streamable-http".into(),
                url: "https://example.com/mcp".into(),
                headers: None,
            }))
        );
    }

    #[test]
    fn cline_uses_nested_transport_registration() {
        let raw = serde_json::json!({
            "transport": {
                "type": "streamableHttp",
                "url": "https://example.com/mcp",
                "headers": {"Authorization": "Bearer token"}
            },
            "disabled": true
        });
        let config = Codec::Cline.decode(&raw).unwrap();
        let patch = Codec::Cline.patch(&config).unwrap();
        let fields: Map<String, Value> = patch.fields.into_iter().collect();
        assert_eq!(fields["transport"]["type"], "streamableHttp");
        assert_eq!(fields["transport"]["url"], "https://example.com/mcp");
        assert!(!fields.contains_key("url"));
    }
}
