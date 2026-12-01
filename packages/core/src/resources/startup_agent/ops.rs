//! Central storage, global projection and active selection for Startup Agents.

use std::path::PathBuf;

use crate::domain::startup_agent::{
    AgentStartupAgentItemView, AgentStartupAgentsStateView, StartupAgentDefinition,
    StartupAgentSource,
};
use crate::domain::types::AgentStartupAgentsCapability;
use crate::paths::{central_startup_agent_file, startup_agent_assets_dir};

use super::super::native_assets::{self, TextFile};
use super::codecs::{
    parse_claude_agent, parse_opencode_agent, parse_vibe_agent, project_claude_agent,
    project_opencode_agent, project_vibe_agent,
};
use super::config_editor::{read_native_startup_agent, write_native_startup_agent};

pub fn list_central_startup_agents() -> Result<Vec<StartupAgentDefinition>, String> {
    native_assets::list_central(&startup_agent_assets_dir(), |definition: &StartupAgentDefinition| &definition.name)
}

pub fn get_central_startup_agent(name: &str) -> Result<Option<StartupAgentDefinition>, String> {
    native_assets::central_definition(&central_startup_agent_file(name), name, |definition: &StartupAgentDefinition| &definition.name)
}

pub fn save_central_startup_agent(mut definition: StartupAgentDefinition) -> Result<(), String> {
    native_assets::validate_name(&definition.name)?;
    let path = central_startup_agent_file(&definition.name);
    let file = TextFile::read(&path)?;
    let previous = file.definition(&definition.name, |item: &StartupAgentDefinition| &item.name)?;
    let now = chrono::Utc::now().to_rfc3339();
    if definition.created_at.is_empty() {
        definition.created_at = previous.map_or_else(|| now.clone(), |item| item.created_at);
    }
    definition.updated_at = now;
    let content = serde_json::to_string_pretty(&definition).map_err(|error| error.to_string())?;
    file.write_central(&content)
}

pub fn delete_central_startup_agent(name: &str) -> Result<(), String> {
    native_assets::validate_name(name)?;
    let path = central_startup_agent_file(name);
    let file = TextFile::read(&path)?;
    file.definition(name, |definition: &StartupAgentDefinition| &definition.name)?;
    file.remove()
}

#[derive(Clone, Copy)]
enum Format {
    Claude,
    OpenCode,
    Vibe,
}

impl Format {
    fn extension(self) -> &'static str {
        match self {
            Self::Claude | Self::OpenCode => "md",
            Self::Vibe => "toml",
        }
    }

    fn parse(self, name: &str, content: &str) -> Result<StartupAgentDefinition, String> {
        let definition = match self {
            Self::Claude => parse_claude_agent(name, content),
            Self::OpenCode => parse_opencode_agent(name, content),
            Self::Vibe => parse_vibe_agent(name, content),
        }.map_err(|_| "invalid_startup_agent_config: cannot read the native Startup Agent file")?;
        if definition.name != name {
            return Err("asset_identity_conflict: the native Startup Agent's declared ID differs from its filename".into());
        }
        Ok(definition)
    }

    fn project(self, definition: &StartupAgentDefinition) -> Result<String, String> {
        match self {
            Self::Claude => Ok(project_claude_agent(definition)),
            Self::OpenCode => Ok(project_opencode_agent(definition)),
            Self::Vibe => project_vibe_agent(definition),
        }
    }
}

fn capability(agent_id: &str, require_enabled: bool) -> Result<AgentStartupAgentsCapability, String> {
    let agent = native_assets::agent(agent_id)?;
    if require_enabled && !agent.enabled {
        return Err("agent_disabled: the Agent is disabled in Arca".into());
    }
    agent.startup_agents.ok_or_else(|| "unsupported_agent_capability: this Agent has no global Startup Agents".into())
}

fn directory(capability: &AgentStartupAgentsCapability) -> Result<Option<(PathBuf, Format)>, String> {
    let Some(path) = &capability.global_dir else { return Ok(None); };
    let format = match capability.file_format.as_deref() {
        None | Some("claude-markdown") => Format::Claude,
        Some("opencode-markdown") => Format::OpenCode,
        Some("vibe-toml") => Format::Vibe,
        _ => return Err("unsupported_agent_capability: unknown Startup Agent format".into()),
    };
    Ok(Some((native_assets::global_path(path)?, format)))
}

fn target(agent_id: &str, name: &str, require_enabled: bool) -> Result<(PathBuf, Format), String> {
    native_assets::validate_name(name)?;
    let capability = capability(agent_id, require_enabled)?;
    if capability.builtins.iter().any(|item| item.id == name) {
        return Err("builtin_startup_agent: this ID belongs to a built-in Startup Agent".into());
    }
    let (dir, format) = directory(&capability)?
        .ok_or("unsupported_agent_capability: this Agent has no custom global Startup Agent directory")?;
    Ok((dir.join(format!("{name}.{}", format.extension())), format))
}

pub fn agent_startup_agent_target_file(agent_id: &str, name: &str) -> Result<Option<PathBuf>, String> {
    let (path, _) = target(agent_id, name, false)?;
    Ok(Some(path))
}

pub fn get_agent_startup_agent(agent_id: &str, name: &str) -> Result<Option<StartupAgentDefinition>, String> {
    let (path, format) = target(agent_id, name, false)?;
    let file = TextFile::read_exact(&path)?;
    file.content()?.map(|text| format.parse(name, text)).transpose()
}

fn prepare_projection(file: &TextFile<'_>, format: Format, definition: &StartupAgentDefinition) -> Result<Option<String>, String> {
    let content = format.project(definition)?;
    if let Some(current) = file.content()? {
        if current != content {
            return Err("asset_target_conflict: a different native Startup Agent already has that ID".into());
        }
        return Ok(None);
    }
    Ok(Some(content))
}

pub fn startup_agent_projection_needed(agent_id: &str, definition: &StartupAgentDefinition) -> Result<bool, String> {
    let (path, format) = target(agent_id, &definition.name, true)?;
    Ok(prepare_projection(&TextFile::read_exact(&path)?, format, definition)?.is_some())
}

pub fn project_startup_agent_to_agent(agent_id: &str, definition: &StartupAgentDefinition) -> Result<PathBuf, String> {
    let (path, format) = target(agent_id, &definition.name, true)?;
    let file = TextFile::read_exact(&path)?;
    if let Some(content) = prepare_projection(&file, format, definition)? {
        file.write_native(&content)?;
    }
    Ok(path)
}

pub fn remove_startup_agent_from_agent(agent_id: &str, name: &str) -> Result<(), String> {
    remove_selected(agent_id, name, None)
}

pub fn remove_observed_startup_agent(agent_id: &str, expected: &StartupAgentDefinition) -> Result<(), String> {
    remove_selected(agent_id, &expected.name, Some(expected))
}

fn remove_selected(agent_id: &str, name: &str, expected: Option<&StartupAgentDefinition>) -> Result<(), String> {
    let (path, format) = target(agent_id, name, false)?;
    let file = TextFile::read_exact(&path)?;
    if let Some(expected) = expected {
        let actual = file.content()?.map(|text| format.parse(name, text)).transpose()?;
        if actual.as_ref() != Some(expected) {
            return Err("asset_changed: the native Startup Agent changed after review".into());
        }
    }
    if file.content()?.is_some() && get_central_startup_agent(name)?.is_none() {
        return Err("central_asset_missing: adopt the external Startup Agent before removing it".into());
    }
    if get_agent_startup_agents_state(agent_id)?.active_agent.as_deref() == Some(name) {
        set_active_startup_agent(agent_id, None)?;
    }
    file.remove()
}

pub fn adopt_startup_agent(agent_id: &str, name: &str) -> Result<StartupAgentDefinition, String> {
    let definition = get_agent_startup_agent(agent_id, name)?
        .ok_or("observation_missing: no native Startup Agent has that exact ID")?;
    save_adopted_startup_agent(definition)
}

pub fn adopt_observed_startup_agent(agent_id: &str, expected: &StartupAgentDefinition) -> Result<StartupAgentDefinition, String> {
    if get_agent_startup_agent(agent_id, &expected.name)?.as_ref() != Some(expected) {
        return Err("asset_changed: the native Startup Agent changed after review".into());
    }
    save_adopted_startup_agent(expected.clone())
}

fn save_adopted_startup_agent(definition: StartupAgentDefinition) -> Result<StartupAgentDefinition, String> {
    if get_central_startup_agent(&definition.name)?.is_some() {
        return Err("central_asset_exists: a central Startup Agent already has that ID".into());
    }
    save_central_startup_agent(definition.clone())?;
    Ok(definition)
}

fn native_selection(capability: &AgentStartupAgentsCapability) -> Result<Option<(PathBuf, &str, &str)>, String> {
    match (&capability.config_file, &capability.config_format, &capability.config_key) {
        (Some(file), Some(format), Some(key)) => Ok(Some((native_assets::global_path(file)?, format, key))),
        (None, None, None) => Ok(None),
        _ => Err("invalid_startup_agent_config: the Agent's startup selection declaration is incomplete".into()),
    }
}

fn explicit_preference(agent_id: &str) -> Result<Option<String>, String> {
    let settings = crate::settings::load_settings_strict()
        .map_err(|_| "invalid_arca_settings: shared Agent settings cannot be read")?;
    Ok(settings.agent_launch.and_then(|mut preferences| preferences.remove(agent_id))
        .and_then(|preference| preference.startup_agent)
        .filter(|name| !name.is_empty()))
}

fn state_for(agent_id: &str, capability: &AgentStartupAgentsCapability) -> Result<AgentStartupAgentsStateView, String> {
    let default_agent = capability.builtins.iter().find(|item| item.is_default).map(|item| item.id.clone());
    let native = native_selection(capability)?;
    let preference = explicit_preference(agent_id)?;
    let active_agent = match &native {
        Some((path, format, key)) => read_native_startup_agent(path, format, key)?.or(preference),
        None => preference,
    };
    let effective_active = active_agent.as_ref().or(default_agent.as_ref());
    let mut items: Vec<_> = capability.builtins.iter().map(|builtin| AgentStartupAgentItemView {
        id: builtin.id.clone(),
        name: builtin.name.clone(),
        description: builtin.description.clone(),
        model: None,
        is_active: effective_active == Some(&builtin.id),
        is_default: builtin.is_default,
        source: StartupAgentSource::Builtin,
        config_path: None,
    }).collect();
    if let Some((dir, format)) = directory(capability)? {
        for path in native_assets::asset_paths(&dir, format.extension())? {
            let Some(id) = path.file_stem().and_then(|name| name.to_str()) else { continue; };
            if native_assets::validate_name(id).is_err() || capability.builtins.iter().any(|builtin| builtin.id == id) {
                continue;
            }
            let file = TextFile::read(&path)?;
            let Some(content) = file.content()? else { continue; };
            let (name, description, model) = match format.parse(id, content) {
                Ok(definition) => (definition.display_name, definition.description, definition.model),
                Err(_) => (id.to_owned(), String::new(), None),
            };
            let source = if get_central_startup_agent(id)?.is_some() {
                StartupAgentSource::Central
            } else {
                StartupAgentSource::External
            };
            items.push(AgentStartupAgentItemView {
                id: id.into(),
                name,
                description,
                model,
                is_active: effective_active.is_some_and(|active| active == id),
                is_default: false,
                source,
                config_path: Some(path.to_string_lossy().into_owned()),
            });
        }
    }
    Ok(AgentStartupAgentsStateView {
        agent_id: agent_id.into(),
        active_agent,
        default_agent,
        supports_config_persistence: native.is_some(),
        cli_flag: capability.cli_flag.clone(),
        items,
    })
}

pub fn get_agent_startup_agents_state(agent_id: &str) -> Result<AgentStartupAgentsStateView, String> {
    let agent = native_assets::agent(agent_id)?;
    match &agent.startup_agents {
        Some(capability) => state_for(agent_id, capability),
        None => Ok(AgentStartupAgentsStateView {
            agent_id: agent_id.into(),
            active_agent: None,
            default_agent: None,
            supports_config_persistence: false,
            cli_flag: None,
            items: Vec::new(),
        }),
    }
}

pub fn startup_agent_selection_needed(agent_id: &str, selection: Option<&str>) -> Result<bool, String> {
    let capability = capability(agent_id, selection.is_some())?;
    if let Some(selection) = selection {
        native_assets::validate_name(selection)?;
        if !state_for(agent_id, &capability)?.items.iter().any(|item| item.id == selection) {
            return Err("observation_missing: no Startup Agent has that exact ID".into());
        }
    }
    let preference = explicit_preference(agent_id)?;
    if let Some((path, format, key)) = native_selection(&capability)? {
        let native = read_native_startup_agent(&path, format, key)?;
        return Ok(native.as_deref() != selection || preference.as_deref() != selection);
    }
    Ok(preference.as_deref() != selection)
}

pub fn set_active_startup_agent(agent_id: &str, startup_agent_id: Option<String>) -> Result<(), String> {
    if !startup_agent_selection_needed(agent_id, startup_agent_id.as_deref())? {
        return Ok(());
    }
    let capability = capability(agent_id, startup_agent_id.is_some())?;
    if let Some((path, format, key)) = native_selection(&capability)? {
        write_native_startup_agent(&path, format, key, startup_agent_id.as_deref())?;
    }
    crate::settings::mutate_settings_checked(|settings| {
        settings
            .agent_launch
            .get_or_insert_default()
            .entry(agent_id.to_string())
            .or_default()
            .startup_agent = startup_agent_id;
        Ok(())
    })
    .map_err(|_| "startup_agent_preference_failed: cannot persist the shared launch preference".into())
}
