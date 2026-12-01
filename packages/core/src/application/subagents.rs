//! Frontend use cases for the existing central Subagent resource lifecycle.
use crate::domain::subagent::SubagentDefinition;
use std::path::PathBuf;

use super::gate;

pub fn list_central_subagents() -> Result<Vec<SubagentDefinition>, String> {
    gate::read(|| crate::resources::subagent::list_central_subagents())
}

pub fn get_central_subagent(name: &str) -> Result<Option<SubagentDefinition>, String> {
    gate::read(|| crate::resources::subagent::get_central_subagent(name))
}

pub fn save_central_subagent(definition: SubagentDefinition) -> Result<(), String> {
    gate::write_independent(|| crate::resources::subagent::save_central_subagent(definition))
}

pub fn delete_central_subagent(name: &str) -> Result<(), String> {
    gate::write_independent(|| crate::resources::subagent::delete_central_subagent(name))
}

pub fn adopt_subagent(agent_id: &str, name: &str) -> Result<SubagentDefinition, String> {
    gate::write_independent(|| crate::resources::subagent::adopt_subagent(agent_id, name))
}

pub fn save_central_subagent_checked(
    definition: SubagentDefinition,
    expected: Option<&SubagentDefinition>,
) -> Result<(), String> {
    gate::write_independent(|| {
        if crate::resources::subagent::get_central_subagent(&definition.name)?.as_ref() != expected {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::subagent::save_central_subagent(definition)
    })
}

pub fn delete_central_subagent_checked(name: &str, expected: &SubagentDefinition) -> Result<(), String> {
    gate::write_independent(|| {
        if crate::resources::subagent::get_central_subagent(name)?.as_ref() != Some(expected) {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::subagent::delete_central_subagent(name)
    })
}

pub fn subagent_projection_needed(agent_id: &str, definition: &SubagentDefinition) -> Result<bool, String> {
    gate::read(|| crate::resources::subagent::subagent_projection_needed(agent_id, definition))
}

pub fn project_saved_subagent(agent_id: &str, expected: &SubagentDefinition) -> Result<PathBuf, String> {
    gate::write_independent(|| {
        if crate::resources::subagent::get_central_subagent(&expected.name)?.as_ref() != Some(expected) {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::subagent::project_subagent_to_agent(agent_id, expected)
    })
}

pub fn remove_observed_subagent(agent_id: &str, expected: &SubagentDefinition) -> Result<(), String> {
    gate::write_independent(|| crate::resources::subagent::remove_observed_subagent(agent_id, expected))
}

pub fn list_agent_subagents(agent_id: &str) -> Result<Vec<SubagentDefinition>, String> {
    gate::read(|| crate::resources::subagent::list_agent_subagents(agent_id))
}

pub fn get_agent_subagent(agent_id: &str, name: &str) -> Result<Option<SubagentDefinition>, String> {
    gate::read(|| crate::resources::subagent::get_agent_subagent(agent_id, name))
}

pub fn adopt_observed_subagent(agent_id: &str, expected: &SubagentDefinition) -> Result<SubagentDefinition, String> {
    gate::write_independent(|| crate::resources::subagent::adopt_observed_subagent(agent_id, expected))
}
