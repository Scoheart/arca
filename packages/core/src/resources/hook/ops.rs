//! Central storage and lifecycle operations for Hooks.

use std::path::PathBuf;

use crate::domain::hook::HookDefinition;
use crate::paths::{central_hook_file, hook_assets_dir};

use super::document::{self, Format};
use super::super::native_assets::{self, TextFile};

pub fn list_central_hooks() -> Result<Vec<HookDefinition>, String> {
    native_assets::list_central(&hook_assets_dir(), |definition: &HookDefinition| &definition.name)
}

pub fn get_central_hook(name: &str) -> Result<Option<HookDefinition>, String> {
    native_assets::central_definition(&central_hook_file(name), name, |definition: &HookDefinition| &definition.name)
}

pub fn save_central_hook(mut definition: HookDefinition) -> Result<(), String> {
    native_assets::validate_name(&definition.name)?;
    definition.validate().map_err(|_| "invalid_hook_definition: event and command must be nonempty")?;
    let path = central_hook_file(&definition.name);
    let file = TextFile::read(&path)?;
    let previous = file.definition(&definition.name, |item: &HookDefinition| &item.name)?;
    let now = chrono::Utc::now().to_rfc3339();
    if definition.created_at.is_empty() {
        definition.created_at = previous.map_or_else(|| now.clone(), |item| item.created_at);
    }
    definition.updated_at = now;
    let content = serde_json::to_string_pretty(&definition).map_err(|error| error.to_string())?;
    file.write_central(&content)
}

pub fn delete_central_hook(name: &str) -> Result<(), String> {
    native_assets::validate_name(name)?;
    let path = central_hook_file(name);
    let file = TextFile::read(&path)?;
    file.definition(name, |definition: &HookDefinition| &definition.name)?;
    file.remove()
}

fn target(agent_id: &str, require_enabled: bool) -> Result<(PathBuf, Format), String> {
    let agent = native_assets::agent(agent_id)?;
    if require_enabled && !agent.enabled {
        return Err("agent_disabled: the Agent is disabled in Arca".into());
    }
    let capability = agent.hooks.ok_or("unsupported_agent_capability: this Agent has no global Hooks")?;
    let format = match capability.format.as_str() {
        "claude" => Format::Claude,
        "codex" => Format::Codex,
        _ => return Err("unsupported_agent_capability: unknown Hook format".into()),
    };
    Ok((native_assets::global_path(&capability.config_file)?, format))
}

pub fn agent_hook_target_file(agent_id: &str) -> Result<Option<PathBuf>, String> {
    let agent = native_assets::agent(agent_id)?;
    agent.hooks.map(|capability| native_assets::global_path(&capability.config_file)).transpose()
}

pub fn list_agent_hooks(agent_id: &str) -> Result<Vec<HookDefinition>, String> {
    let (path, format) = target(agent_id, false)?;
    let file = TextFile::read(&path)?;
    match file.content()? {
        Some(content) => document::list(content, format),
        None => Ok(Vec::new()),
    }
}

pub fn hook_projection_needed(agent_id: &str, definition: &HookDefinition) -> Result<bool, String> {
    let (path, format) = target(agent_id, true)?;
    let file = TextFile::read(&path)?;
    let current = file.content()?;
    let replacement = document::project(current, format, definition)?;
    Ok(current != Some(replacement.as_str()))
}

pub fn project_hook_to_agent(agent_id: &str, definition: &HookDefinition) -> Result<PathBuf, String> {
    native_assets::validate_name(&definition.name)?;
    definition.validate().map_err(|_| "invalid_hook_definition: event and command must be nonempty")?;
    let (path, format) = target(agent_id, true)?;
    let file = TextFile::read(&path)?;
    let replacement = document::project(file.content()?, format, definition)?;
    file.write_native(&replacement)?;
    Ok(path)
}

fn find_observed(hooks: Vec<HookDefinition>, name: &str) -> Result<Option<HookDefinition>, String> {
    let mut matches = hooks.into_iter().filter(|hook| hook.name == name);
    let first = matches.next();
    if matches.next().is_some() {
        return Err("ambiguous_observation: more than one native Hook has that ID".into());
    }
    Ok(first)
}

pub fn hook_for_removal(agent_id: &str, name: &str) -> Result<Option<HookDefinition>, String> {
    native_assets::validate_name(name)?;
    let hooks = list_agent_hooks(agent_id)?;
    let native = find_observed(hooks.clone(), name)?;
    let Some(central) = get_central_hook(name)? else { return Ok(native); };
    let mut mapped = hooks.into_iter().filter(|hook| same_hook_location(hook, &central));
    let first = mapped.next();
    if mapped.next().is_some() || matches!((&native, &first), (Some(native), Some(other)) if native != other) {
        return Err("ambiguous_observation: the Hook ID maps to conflicting native entries".into());
    }
    Ok(native.or(first))
}

fn same_hook_location(left: &HookDefinition, right: &HookDefinition) -> bool {
    left.event == right.event && left.matcher == right.matcher && left.command == right.command
}

pub fn remove_hook_from_agent(agent_id: &str, name: &str) -> Result<(), String> {
    if let Some(hook) = hook_for_removal(agent_id, name)? {
        remove_observed_hook(agent_id, &hook)?;
    }
    Ok(())
}

pub fn remove_observed_hook(agent_id: &str, expected: &HookDefinition) -> Result<(), String> {
    native_assets::validate_name(&expected.name)?;
    let (path, format) = target(agent_id, false)?;
    let file = TextFile::read(&path)?;
    let current = file.content()?.ok_or("asset_changed: the native Hook changed after review")?;
    let observed = find_observed(document::list(current, format)?, &expected.name)?;
    if observed.as_ref() != Some(expected) {
        return Err("asset_changed: the native Hook changed after review".into());
    }
    let replacement = document::remove(current, format, |hook| hook.name == expected.name)?;
    file.write_native(&replacement)
}

pub fn adopt_hook(agent_id: &str, name: &str) -> Result<HookDefinition, String> {
    native_assets::validate_name(name)?;
    let hook = find_observed(list_agent_hooks(agent_id)?, name)?
        .ok_or("observation_missing: no native Hook has that exact ID")?;
    save_adopted_hook(hook)
}

pub fn adopt_observed_hook(agent_id: &str, expected: &HookDefinition) -> Result<HookDefinition, String> {
    let current = find_observed(list_agent_hooks(agent_id)?, &expected.name)?;
    if current.as_ref() != Some(expected) {
        return Err("asset_changed: the native Hook changed after review".into());
    }
    save_adopted_hook(expected.clone())
}

fn save_adopted_hook(hook: HookDefinition) -> Result<HookDefinition, String> {
    if get_central_hook(&hook.name)?.is_some() {
        return Err("central_asset_exists: a central Hook already has that ID".into());
    }
    save_central_hook(hook.clone())?;
    Ok(hook)
}
