//! Projection from the MCP Registry list response to Arca catalog templates.

use crate::domain::types::{HttpConfig, McpConfig, RegistryEntry, StdioConfig};
use regex::{Captures, Regex};
use serde::{Deserialize, Deserializer};
use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

#[derive(Deserialize)]
struct Catalog {
    servers: Vec<CatalogRecord>,
    metadata: Option<Metadata>,
}

#[derive(Deserialize)]
struct Metadata {
    count: Option<usize>,
}

#[derive(Deserialize)]
struct CatalogRecord {
    server: Server,
    #[serde(default, rename = "_meta")]
    meta: RecordMeta,
}

#[derive(Default, Deserialize)]
struct RecordMeta {
    #[serde(rename = "com.scoheart/catalog")]
    catalog: Option<CuratedRecord>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Server {
    name: String,
    title: Option<String>,
    description: String,
    repository: Option<Repository>,
    website_url: Option<String>,
    #[serde(default)]
    remotes: Vec<Remote>,
    #[serde(default)]
    packages: Vec<Package>,
}

#[derive(Deserialize)]
struct Repository {
    url: String,
}

#[derive(Deserialize)]
struct CuratedRecord {
    description: Option<String>,
    arca: Option<ArcaRecipe>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ArcaRecipe {
    name: Option<String>,
    description: Option<String>,
    tags: Vec<String>,
    // A curator can explicitly suppress the standard website with null.
    #[serde(default, deserialize_with = "present")]
    source_url: Option<Option<String>>,
    repo: Option<String>,
    remote: Option<usize>,
    package: Option<usize>,
    #[serde(default)]
    latest: bool,
    stdio: Option<StdioConfig>,
    http: Option<HttpConfig>,
}

fn present<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Option<Option<String>>, D::Error> {
    Option::deserialize(deserializer).map(Some)
}

type Variables = HashMap<String, Variable>;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Variable {
    #[serde(default)]
    is_secret: bool,
}

#[derive(Deserialize)]
struct Remote {
    #[serde(rename = "type")]
    kind: String,
    url: String,
    headers: Option<Vec<NamedInput>>,
    #[serde(default)]
    variables: Variables,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Package {
    registry_type: String,
    registry_base_url: Option<String>,
    identifier: String,
    version: Option<String>,
    runtime_hint: Option<String>,
    transport: Transport,
    #[serde(default)]
    runtime_arguments: Vec<Argument>,
    #[serde(default)]
    package_arguments: Vec<Argument>,
    environment_variables: Option<Vec<NamedInput>>,
}

#[derive(Deserialize)]
struct Transport {
    #[serde(rename = "type")]
    kind: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Input {
    value: Option<String>,
    default: Option<String>,
    value_hint: Option<String>,
    #[serde(default)]
    is_required: bool,
    #[serde(default)]
    is_secret: bool,
    #[serde(default)]
    variables: Variables,
}

#[derive(Deserialize)]
struct NamedInput {
    name: String,
    #[serde(flatten)]
    input: Input,
}

#[derive(Deserialize)]
struct Argument {
    #[serde(rename = "type")]
    kind: String,
    name: Option<String>,
    #[serde(flatten)]
    input: Input,
}

fn placeholders() -> &'static Regex {
    static PLACEHOLDERS: OnceLock<Regex> = OnceLock::new();
    PLACEHOLDERS.get_or_init(|| Regex::new(r"\$?\{([^{}]+)\}").expect("literal regex"))
}

fn render(value: &str, variables: &Variables, secret_only: bool) -> String {
    if variables.is_empty() {
        return value.into();
    }
    placeholders()
        .replace_all(value, |captures: &Captures<'_>| {
            let token = &captures[0];
            let name = &captures[1];
            if !token.starts_with('$')
                && variables.get(name).is_some_and(|variable| !secret_only || variable.is_secret)
            {
                format!("${{{name}}}")
            } else {
                token.to_string()
            }
        })
        .into_owned()
}

fn input_value(input: &Input) -> Option<String> {
    let value = input.value.as_deref().or(input.default.as_deref())?;
    Some(render(value, &input.variables, false))
}

fn render_fields(fields: &[NamedInput]) -> Option<HashMap<String, String>> {
    let mut result = HashMap::new();
    for NamedInput { name, input } in fields {
        if name.trim().is_empty() {
            return None;
        }
        let value = input_value(input).or_else(|| {
            (input.is_required || input.is_secret).then(|| format!("${{{name}}}"))
        });
        if let Some(value) = value {
            if result.insert(name.clone(), value).is_some() {
                return None;
            }
        }
    }
    Some(result)
}

fn render_optional_fields(
    fields: Option<&[NamedInput]>,
) -> Option<Option<HashMap<String, String>>> {
    match fields {
        Some(fields) => render_fields(fields).map(Some),
        None => Some(None),
    }
}

fn render_arguments(args: &[Argument], output: &mut Vec<String>) -> Option<()> {
    for Argument { kind, name, input } in args {
        let value = input_value(input);
        match kind.as_str() {
            "positional" => {
                output.push(value.or_else(|| {
                    input.value_hint.as_ref().map(|hint| format!("${{{hint}}}"))
                })?);
            }
            "named" => {
                let name = name.as_ref().filter(|name| !name.trim().is_empty())?;
                let value = value.or_else(|| {
                    input
                        .value_hint
                        .as_ref()
                        .filter(|_| input.is_required)
                        .map(|hint| format!("${{{hint}}}"))
                });
                output.push(match value {
                    Some(value) => format!("{name}={value}"),
                    None => name.clone(),
                });
            }
            _ => return None,
        }
    }
    Some(())
}

fn valid_http(config: &HttpConfig, https_only: bool) -> bool {
    let sample = placeholders().replace_all(&config.url, "placeholder");
    matches!(config.kind.as_str(), "http" | "sse")
        && url::Url::parse(&sample).is_ok_and(|url| {
            (url.scheme() == "https" || (!https_only && url.scheme() == "http"))
                && url.has_host()
                && url.username().is_empty()
                && url.password().is_none()
        })
}

fn remote_config(remote: &Remote, curated: bool) -> Option<McpConfig> {
    let kind = match remote.kind.as_str() {
        "streamable-http" => "http",
        "sse" => "sse",
        _ => return None,
    };
    let config = HttpConfig {
        kind: kind.into(),
        // Existing Arca documentation URLs display non-secret path parameters
        // verbatim. For standard imports all declared variables remain editable.
        url: render(&remote.url, &remote.variables, curated),
        headers: render_optional_fields(remote.headers.as_deref())?,
    };
    valid_http(&config, curated).then_some(McpConfig::Http(config))
}

fn uses_package_registry(package: &Package) -> bool {
    let Some(base_url) = &package.registry_base_url else {
        return true;
    };
    let registry = base_url.trim_end_matches('/');
    match package.registry_type.as_str() {
        "npm" => registry == "https://registry.npmjs.org",
        "pypi" => matches!(registry, "https://pypi.org" | "https://pypi.org/simple"),
        "oci" => {
            let Some(host) = registry.strip_prefix("https://") else {
                return false;
            };
            let explicit_host = package.identifier.split_once('/')
                .map(|(first, _)| first)
                .filter(|first| first.contains(['.', ':']) || *first == "localhost");
            let actual_host = explicit_host.unwrap_or("docker.io");
            host == actual_host || (
                actual_host == "docker.io"
                    && matches!(host, "index.docker.io" | "registry-1.docker.io" | "registry.hub.docker.com")
            )
        }
        _ => false,
    }
}

fn package_config(package: &Package, latest: bool) -> Option<McpConfig> {
    if package.transport.kind != "stdio"
        || package.identifier.trim().is_empty()
        || !uses_package_registry(package)
    {
        return None;
    }
    let command = match package.registry_type.as_str() {
        "npm" => "npx",
        "pypi" => "uvx",
        "oci" => "docker",
        _ => return None,
    };
    if package.runtime_hint.as_deref().is_some_and(|hint| hint != command) {
        return None;
    }
    let mut args = Vec::new();
    if command == "docker" {
        args.push("run".into());
    }
    render_arguments(&package.runtime_arguments, &mut args)?;
    let version = if latest { Some("latest") } else { package.version.as_deref() };
    let identifier = &package.identifier;
    let image = identifier.rsplit('/').next().unwrap_or(identifier);
    args.push(match (command, version.filter(|value| !value.is_empty())) {
        ("docker", Some(version)) if !image.contains([':', '@']) => {
            format!("{identifier}:{version}")
        }
        ("docker", _) | (_, None) => identifier.clone(),
        (_, Some(version)) => format!("{identifier}@{version}"),
    });
    render_arguments(&package.package_arguments, &mut args)?;
    Some(McpConfig::Stdio(StdioConfig {
        command: command.into(),
        args: Some(args),
        env: render_optional_fields(package.environment_variables.as_deref())?,
        cwd: None,
    }))
}

fn curated_config(server: &Server, recipe: &ArcaRecipe) -> Option<McpConfig> {
    match (&recipe.remote, &recipe.package, &recipe.stdio, &recipe.http) {
        (Some(index), None, None, None) => remote_config(server.remotes.get(*index)?, true),
        (None, Some(index), None, None) => package_config(server.packages.get(*index)?, recipe.latest),
        (None, None, Some(config), None) if !config.command.trim().is_empty() => {
            Some(McpConfig::Stdio(config.clone()))
        }
        (None, None, None, Some(config)) if valid_http(config, true) => {
            Some(McpConfig::Http(config.clone()))
        }
        _ => None,
    }
}

fn entry(server: &Server, config: McpConfig, curated: Option<(&CuratedRecord, &ArcaRecipe)>) -> RegistryEntry {
    let (metadata, recipe) = curated.unzip();
    let label = recipe.and_then(|recipe| recipe.name.as_ref()).or(server.title.as_ref());
    let description = recipe.and_then(|recipe| recipe.description.as_ref())
        .or_else(|| metadata.and_then(|metadata| metadata.description.as_ref()))
        .unwrap_or(&server.description);
    let repo = recipe.and_then(|recipe| recipe.repo.as_ref())
        .or_else(|| server.repository.as_ref().map(|repo| &repo.url));
    let source_url = recipe.and_then(|recipe| recipe.source_url.as_ref())
        .cloned().unwrap_or_else(|| server.website_url.clone());
    RegistryEntry {
        name: label.unwrap_or(&server.name).clone(),
        description: description.clone(),
        tags: recipe.map(|recipe| recipe.tags.clone()).unwrap_or_default(),
        config: config.into(),
        origin: None,
        repo: repo.cloned(),
        source_url,
    }
}

pub(super) fn parse(content: &[u8]) -> Result<Vec<RegistryEntry>, String> {
    let document: Catalog = serde_json::from_slice(content).map_err(|error| error.to_string())?;
    if document.metadata.and_then(|metadata| metadata.count)
        .is_some_and(|count| count != document.servers.len())
    {
        return Err("MCP catalog metadata.count does not match servers".into());
    }
    let mut curated_keys = HashSet::new();
    let mut candidates = Vec::new();
    for CatalogRecord { server, meta } in document.servers {
        if let Some(metadata) = meta.catalog {
            let Some(recipe) = &metadata.arca else {
                continue;
            };
            let config = curated_config(&server, recipe)
                .ok_or_else(|| format!("Invalid Arca recipe for {}", server.name))?;
            let result = entry(&server, config, Some((&metadata, recipe)));
            if result.name.trim().is_empty() || !curated_keys.insert(result.key()) {
                return Err(format!("Invalid or duplicate Arca entry for {}", server.name));
            }
            candidates.push((result, true));
        } else {
            if server.name.trim().is_empty() {
                continue;
            }
            let remote = server.remotes.iter().find_map(|remote| remote_config(remote, false));
            let package = server.packages.iter().find_map(|package| package_config(package, false));
            for config in [remote, package].into_iter().flatten() {
                candidates.push((entry(&server, config, None), false));
            }
        }
    }
    let mut generic_keys = HashSet::new();
    Ok(candidates.into_iter().filter_map(|(result, curated)| {
        if curated {
            return Some(result);
        }
        let key = result.key();
        (!result.name.trim().is_empty() && !curated_keys.contains(&key) && generic_keys.insert(key))
            .then_some(result)
    }).collect())
}
