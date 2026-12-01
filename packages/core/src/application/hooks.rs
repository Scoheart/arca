//! Frontend use cases for the existing Hook resource lifecycle and projection.
use crate::domain::hook::HookDefinition;
use std::path::PathBuf;

use super::gate;

pub fn list_central_hooks() -> Result<Vec<HookDefinition>, String> {
    gate::read(|| crate::resources::hook::list_central_hooks())
}

pub fn get_central_hook(name: &str) -> Result<Option<HookDefinition>, String> {
    gate::read(|| crate::resources::hook::get_central_hook(name))
}

pub fn save_central_hook(definition: HookDefinition) -> Result<(), String> {
    gate::write_independent(|| crate::resources::hook::save_central_hook(definition))
}

pub fn delete_central_hook(name: &str) -> Result<(), String> {
    gate::write_independent(|| crate::resources::hook::delete_central_hook(name))
}

pub fn list_agent_hooks(agent_id: &str) -> Result<Vec<HookDefinition>, String> {
    gate::read(|| crate::resources::hook::list_agent_hooks(agent_id))
}

pub fn project_hook_to_agent(agent_id: &str, definition: &HookDefinition) -> Result<PathBuf, String> {
    gate::write_independent(|| crate::resources::hook::project_hook_to_agent(agent_id, definition))
}

pub fn remove_hook_from_agent(agent_id: &str, name: &str) -> Result<(), String> {
    gate::write_independent(|| crate::resources::hook::remove_hook_from_agent(agent_id, name))
}

pub fn adopt_hook(agent_id: &str, name: &str) -> Result<HookDefinition, String> {
    gate::write_independent(|| crate::resources::hook::adopt_hook(agent_id, name))
}

pub fn save_central_hook_checked(
    definition: HookDefinition,
    expected: Option<&HookDefinition>,
) -> Result<(), String> {
    gate::write_independent(|| {
        if crate::resources::hook::get_central_hook(&definition.name)?.as_ref() != expected {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::hook::save_central_hook(definition)
    })
}

pub fn delete_central_hook_checked(name: &str, expected: &HookDefinition) -> Result<(), String> {
    gate::write_independent(|| {
        if crate::resources::hook::get_central_hook(name)?.as_ref() != Some(expected) {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::hook::delete_central_hook(name)
    })
}

pub fn hook_projection_needed(agent_id: &str, definition: &HookDefinition) -> Result<bool, String> {
    gate::read(|| crate::resources::hook::hook_projection_needed(agent_id, definition))
}

pub fn project_saved_hook(agent_id: &str, expected: &HookDefinition) -> Result<PathBuf, String> {
    gate::write_independent(|| {
        if crate::resources::hook::get_central_hook(&expected.name)?.as_ref() != Some(expected) {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::hook::project_hook_to_agent(agent_id, expected)
    })
}

pub fn remove_observed_hook(agent_id: &str, expected: &HookDefinition) -> Result<(), String> {
    gate::write_independent(|| crate::resources::hook::remove_observed_hook(agent_id, expected))
}

pub fn hook_for_removal(agent_id: &str, name: &str) -> Result<Option<HookDefinition>, String> {
    gate::read(|| crate::resources::hook::hook_for_removal(agent_id, name))
}

pub fn adopt_observed_hook(agent_id: &str, expected: &HookDefinition) -> Result<HookDefinition, String> {
    gate::write_independent(|| crate::resources::hook::adopt_observed_hook(agent_id, expected))
}
