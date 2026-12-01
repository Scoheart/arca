//! Central storage, global observation and projection for Subagents.

use std::path::{Path, PathBuf};

use crate::domain::subagent::SubagentDefinition;
use crate::paths::{central_subagent_file, subagent_assets_dir};

use super::super::native_assets::{self, TextFile};
use super::antigravity::{parse_antigravity_subagent, project_antigravity_subagent};
use super::claude::{parse_claude_subagent, project_claude_subagent};

pub fn list_central_subagents() -> Result<Vec<SubagentDefinition>, String> {
    native_assets::list_central(&subagent_assets_dir(), |definition: &SubagentDefinition| &definition.name)
}

pub fn get_central_subagent(name: &str) -> Result<Option<SubagentDefinition>, String> {
    native_assets::central_definition(&central_subagent_file(name), name, |definition: &SubagentDefinition| &definition.name)
}

pub fn save_central_subagent(mut definition: SubagentDefinition) -> Result<(), String> {
    native_assets::validate_name(&definition.name)?;
    let path = central_subagent_file(&definition.name);
    let file = TextFile::read(&path)?;
    let previous = file.definition(&definition.name, |item: &SubagentDefinition| &item.name)?;
    let now = chrono::Utc::now().to_rfc3339();
    if definition.created_at.is_empty() {
        definition.created_at = previous.map_or_else(|| now.clone(), |item| item.created_at);
    }
    definition.updated_at = now;
    let content = serde_json::to_string_pretty(&definition).map_err(|error| error.to_string())?;
    file.write_central(&content)
}

pub fn delete_central_subagent(name: &str) -> Result<(), String> {
    native_assets::validate_name(name)?;
    let path = central_subagent_file(name);
    let file = TextFile::read(&path)?;
    file.definition(name, |definition: &SubagentDefinition| &definition.name)?;
    file.remove()
}

#[derive(Clone, Copy)]
enum Format {
    Claude,
    Antigravity,
}

impl Format {
    fn extension(self) -> &'static str {
        match self {
            Self::Claude => "md",
            Self::Antigravity => "json",
        }
    }

    fn parse(self, name: &str, content: &str) -> Result<SubagentDefinition, String> {
        let definition = match self {
            Self::Claude => parse_claude_subagent(name, content),
            Self::Antigravity => parse_antigravity_subagent(name, content),
        }.map_err(|_| "invalid_subagent_config: cannot read the native Subagent file")?;
        if definition.name != name {
            return Err("asset_identity_conflict: the native Subagent's declared ID differs from its filename".into());
        }
        Ok(definition)
    }

    fn project(self, definition: &SubagentDefinition) -> Result<String, String> {
        match self {
            Self::Claude => Ok(project_claude_subagent(definition)),
            Self::Antigravity => project_antigravity_subagent(definition),
        }
    }
}

fn target(agent_id: &str, require_enabled: bool) -> Result<(PathBuf, Format), String> {
    let agent = native_assets::agent(agent_id)?;
    if require_enabled && !agent.enabled {
        return Err("agent_disabled: the Agent is disabled in Arca".into());
    }
    let capability = agent.subagents.ok_or("unsupported_agent_capability: this Agent has no global Subagents")?;
    let format = match capability.format.as_str() {
        "markdown" => Format::Claude,
        "json" => Format::Antigravity,
        _ => return Err("unsupported_agent_capability: unknown Subagent format".into()),
    };
    Ok((native_assets::global_path(&capability.global_dir)?, format))
}

fn path_for(dir: &Path, format: Format, name: &str) -> PathBuf {
    dir.join(format!("{name}.{}", format.extension()))
}

pub fn agent_subagent_target_file(agent_id: &str, name: &str) -> Result<Option<PathBuf>, String> {
    native_assets::validate_name(name)?;
    let (dir, format) = target(agent_id, false)?;
    Ok(Some(path_for(&dir, format, name)))
}

pub fn list_agent_subagents(agent_id: &str) -> Result<Vec<SubagentDefinition>, String> {
    let (dir, format) = target(agent_id, false)?;
    let mut definitions = Vec::new();
    for path in native_assets::asset_paths(&dir, format.extension())? {
        let Some(name) = path.file_stem().and_then(|value| value.to_str()) else { continue; };
        if native_assets::validate_name(name).is_err() { continue; }
        if let Some(content) = TextFile::read(&path)?.content()? {
            definitions.push(format.parse(name, content)?);
        }
    }
    Ok(definitions)
}

pub fn get_agent_subagent(agent_id: &str, name: &str) -> Result<Option<SubagentDefinition>, String> {
    native_assets::validate_name(name)?;
    let (dir, format) = target(agent_id, false)?;
    let path = path_for(&dir, format, name);
    let file = TextFile::read_exact(&path)?;
    file.content()?.map(|text| format.parse(name, text)).transpose()
}

fn prepare_projection(
    file: &TextFile<'_>, format: Format, definition: &SubagentDefinition,
) -> Result<Option<String>, String> {
    let content = format.project(definition)?;
    if let Some(current) = file.content()? {
        if current != content {
            return Err("asset_target_conflict: a different native Subagent already has that ID".into());
        }
        return Ok(None);
    }
    Ok(Some(content))
}

pub fn subagent_projection_needed(agent_id: &str, definition: &SubagentDefinition) -> Result<bool, String> {
    native_assets::validate_name(&definition.name)?;
    let (dir, format) = target(agent_id, true)?;
    let path = path_for(&dir, format, &definition.name);
    Ok(prepare_projection(&TextFile::read_exact(&path)?, format, definition)?.is_some())
}

pub fn project_subagent_to_agent(agent_id: &str, definition: &SubagentDefinition) -> Result<PathBuf, String> {
    native_assets::validate_name(&definition.name)?;
    let (dir, format) = target(agent_id, true)?;
    let path = path_for(&dir, format, &definition.name);
    let file = TextFile::read_exact(&path)?;
    if let Some(content) = prepare_projection(&file, format, definition)? {
        file.write_native(&content)?;
    }
    Ok(path)
}

pub fn remove_subagent_from_agent(agent_id: &str, name: &str) -> Result<(), String> {
    remove_selected(agent_id, name, None)
}

pub fn remove_observed_subagent(agent_id: &str, expected: &SubagentDefinition) -> Result<(), String> {
    remove_selected(agent_id, &expected.name, Some(expected))
}

fn remove_selected(agent_id: &str, name: &str, expected: Option<&SubagentDefinition>) -> Result<(), String> {
    native_assets::validate_name(name)?;
    let (dir, format) = target(agent_id, false)?;
    let path = path_for(&dir, format, name);
    let file = TextFile::read_exact(&path)?;
    if let Some(expected) = expected {
        let actual = file.content()?.map(|text| format.parse(name, text)).transpose()?;
        if actual.as_ref() != Some(expected) {
            return Err("asset_changed: the native Subagent changed after review".into());
        }
        if get_central_subagent(name)?.is_none() {
            return Err("central_asset_missing: adopt the external Subagent before removing it".into());
        }
    }
    file.remove()
}

pub fn adopt_subagent(agent_id: &str, name: &str) -> Result<SubagentDefinition, String> {
    let definition = get_agent_subagent(agent_id, name)?.ok_or("observation_missing: no native Subagent has that exact ID")?;
    save_adopted_subagent(definition)
}

pub fn adopt_observed_subagent(agent_id: &str, expected: &SubagentDefinition) -> Result<SubagentDefinition, String> {
    if get_agent_subagent(agent_id, &expected.name)?.as_ref() != Some(expected) {
        return Err("asset_changed: the native Subagent changed after review".into());
    }
    save_adopted_subagent(expected.clone())
}

fn save_adopted_subagent(definition: SubagentDefinition) -> Result<SubagentDefinition, String> {
    if get_central_subagent(&definition.name)?.is_some() {
        return Err("central_asset_exists: a central Subagent already has that ID".into());
    }
    save_central_subagent(definition.clone())?;
    Ok(definition)
}
