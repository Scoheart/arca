//! Frontend use cases for Startup Agents lifecycle and switching.

use crate::domain::startup_agent::{
    AgentStartupAgentsStateView, StartupAgentDefinition,
};
use std::path::PathBuf;

use super::gate;

pub fn list_central_startup_agents() -> Result<Vec<StartupAgentDefinition>, String> {
    gate::read(|| crate::resources::startup_agent::list_central_startup_agents())
}

pub fn get_central_startup_agent(name: &str) -> Result<Option<StartupAgentDefinition>, String> {
    gate::read(|| crate::resources::startup_agent::get_central_startup_agent(name))
}

pub fn save_central_startup_agent(definition: StartupAgentDefinition) -> Result<(), String> {
    gate::write_independent(|| crate::resources::startup_agent::save_central_startup_agent(definition))
}

pub fn delete_central_startup_agent(name: &str) -> Result<(), String> {
    gate::write_independent(|| crate::resources::startup_agent::delete_central_startup_agent(name))
}

pub fn get_agent_startup_agents_state(agent_id: &str) -> Result<AgentStartupAgentsStateView, String> {
    gate::read(|| crate::resources::startup_agent::get_agent_startup_agents_state(agent_id))
}

pub fn set_active_startup_agent(agent_id: &str, startup_agent_id: Option<String>) -> Result<(), String> {
    gate::write_independent(|| crate::resources::startup_agent::set_active_startup_agent(agent_id, startup_agent_id))
}

pub fn project_startup_agent_to_agent(
    agent_id: &str,
    definition: &StartupAgentDefinition,
) -> Result<PathBuf, String> {
    gate::write_independent(|| crate::resources::startup_agent::project_startup_agent_to_agent(agent_id, definition))
}

pub fn remove_startup_agent_from_agent(agent_id: &str, name: &str) -> Result<(), String> {
    gate::write_independent(|| crate::resources::startup_agent::remove_startup_agent_from_agent(agent_id, name))
}

pub fn adopt_startup_agent(agent_id: &str, name: &str) -> Result<StartupAgentDefinition, String> {
    gate::write_independent(|| crate::resources::startup_agent::adopt_startup_agent(agent_id, name))
}

pub fn save_central_startup_agent_checked(
    definition: StartupAgentDefinition,
    expected: Option<&StartupAgentDefinition>,
) -> Result<(), String> {
    gate::write_independent(|| {
        if crate::resources::startup_agent::get_central_startup_agent(&definition.name)?.as_ref() != expected {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::startup_agent::save_central_startup_agent(definition)
    })
}

pub fn delete_central_startup_agent_checked(name: &str, expected: &StartupAgentDefinition) -> Result<(), String> {
    gate::write_independent(|| {
        if crate::resources::startup_agent::get_central_startup_agent(name)?.as_ref() != Some(expected) {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::startup_agent::delete_central_startup_agent(name)
    })
}

pub fn startup_agent_projection_needed(agent_id: &str, definition: &StartupAgentDefinition) -> Result<bool, String> {
    gate::read(|| crate::resources::startup_agent::startup_agent_projection_needed(agent_id, definition))
}

pub fn project_saved_startup_agent(agent_id: &str, expected: &StartupAgentDefinition) -> Result<PathBuf, String> {
    gate::write_independent(|| {
        if crate::resources::startup_agent::get_central_startup_agent(&expected.name)?.as_ref() != Some(expected) {
            return Err("asset_changed: the central asset changed after review".into());
        }
        crate::resources::startup_agent::project_startup_agent_to_agent(agent_id, expected)
    })
}

pub fn remove_observed_startup_agent(agent_id: &str, expected: &StartupAgentDefinition) -> Result<(), String> {
    gate::write_independent(|| crate::resources::startup_agent::remove_observed_startup_agent(agent_id, expected))
}

pub fn get_agent_startup_agent(agent_id: &str, name: &str) -> Result<Option<StartupAgentDefinition>, String> {
    gate::read(|| crate::resources::startup_agent::get_agent_startup_agent(agent_id, name))
}

pub fn startup_agent_selection_needed(agent_id: &str, selection: Option<&str>) -> Result<bool, String> {
    gate::read(|| crate::resources::startup_agent::startup_agent_selection_needed(agent_id, selection))
}

pub fn adopt_observed_startup_agent(agent_id: &str, expected: &StartupAgentDefinition) -> Result<StartupAgentDefinition, String> {
    gate::write_independent(|| crate::resources::startup_agent::adopt_observed_startup_agent(agent_id, expected))
}
