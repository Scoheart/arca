//! CLI adapters for the shared Hook, Subagent and Startup Agent libraries.

use std::io::{self, IsTerminal};
use std::path::{Path, PathBuf};

use arca_core::application::{agents, hooks as core_hooks, startup_agents as core_startup, subagents as core_subagents};
use arca_core::domain::hook::HookDefinition;
use arca_core::domain::startup_agent::{
    AgentStartupAgentItemView, AgentStartupAgentsStateView, StartupAgentDefinition, StartupAgentSource,
};
use arca_core::domain::subagent::SubagentDefinition;
use clap::Subcommand;
use serde_json::{json, Value};

use crate::command::{parse_identity, Cli};
use crate::output::{query_output, CliError, CommandOutput};
use crate::review::execute_direct_mutation;

#[derive(Debug, Subcommand)]
pub enum HookCommand {
    /// List central Hooks, or native Hooks on an exact Agent ID.
    List {
        #[arg(long, value_parser = parse_identity)]
        agent: Option<String>,
    },
    /// Show a central or observed native Hook by exact ID.
    Show {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: Option<String>,
        /// Display the complete definition on the local terminal.
        #[arg(long)]
        content: bool,
    },
    /// Create or update a central Hook from a JSON file.
    Save {
        /// A HookDefinition JSON file. Use "-" to read stdin.
        #[arg(long)]
        file: PathBuf,
    },
    /// Delete a central Hook definition.
    Delete { #[arg(value_parser = parse_asset_id)] name: String },
    /// Observe global native Hooks on one Agent.
    #[command(visible_alias = "observe")]
    Status { #[arg(long, value_parser = parse_identity)] agent: String },
    /// Add a central Hook to an Agent's global native configuration.
    #[command(visible_alias = "assign")]
    Project {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Remove a Hook by exact native or central ID from an Agent's global configuration.
    #[command(visible_alias = "unassign")]
    Remove {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Copy an exact observed Hook into the central library.
    Adopt {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
}

#[derive(Debug, Subcommand)]
pub enum SubagentCommand {
    /// List central Subagents, or native Subagents on an exact Agent ID.
    List {
        #[arg(long, value_parser = parse_identity)]
        agent: Option<String>,
    },
    /// Show a central or observed native Subagent by exact ID.
    Show {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: Option<String>,
        /// Display the complete definition on the local terminal.
        #[arg(long)]
        content: bool,
    },
    /// Create or update a central Subagent from a JSON file.
    Save {
        /// A SubagentDefinition JSON file. Use "-" to read stdin.
        #[arg(long)]
        file: PathBuf,
    },
    /// Delete a central Subagent definition.
    Delete { #[arg(value_parser = parse_asset_id)] name: String },
    /// Observe global native Subagents on one Agent.
    #[command(visible_alias = "observe")]
    Status { #[arg(long, value_parser = parse_identity)] agent: String },
    /// Add a central Subagent to an Agent's global native directory.
    #[command(visible_alias = "assign")]
    Project {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Remove a central Subagent's global native file from one Agent.
    #[command(visible_alias = "unassign")]
    Remove {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Copy a Subagent from an Agent's global native directory into the library.
    Adopt {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
}

#[derive(Debug, Subcommand)]
pub enum StartupAgentCommand {
    /// List central Startup Agents, or available identities on an exact Agent ID.
    List {
        #[arg(long, value_parser = parse_identity)]
        agent: Option<String>,
    },
    /// Show a central, built-in, or observed native Startup Agent by exact ID.
    Show {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: Option<String>,
        /// Display the complete saved or native definition on the local terminal.
        #[arg(long)]
        content: bool,
    },
    /// Create or update a central Startup Agent from a JSON file.
    Save {
        /// A StartupAgentDefinition JSON file. Use "-" to read stdin.
        #[arg(long)]
        file: PathBuf,
    },
    /// Delete a central Startup Agent definition.
    Delete { #[arg(value_parser = parse_asset_id)] name: String },
    /// Observe global Startup Agents and the current selection on one Agent.
    #[command(visible_alias = "observe")]
    Status { #[arg(long, value_parser = parse_identity)] agent: String },
    /// Add a central Startup Agent to an Agent's global native directory.
    #[command(visible_alias = "assign")]
    Project {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Remove a central Startup Agent's global native file from one Agent.
    #[command(visible_alias = "unassign")]
    Remove {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Copy a Startup Agent from an Agent's global native directory into the library.
    Adopt {
        #[arg(value_parser = parse_asset_id)]
        name: String,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
    },
    /// Set the current Startup Agent, or restore the native default with --clear.
    SetActive {
        #[arg(value_parser = parse_asset_id, required_unless_present = "clear", conflicts_with = "clear")]
        name: Option<String>,
        #[arg(long, value_parser = parse_identity)]
        agent: String,
        #[arg(long)]
        clear: bool,
    },
}

pub fn hooks(cli: &Cli, command: &HookCommand) -> Result<CommandOutput, CliError> {
    match command {
        HookCommand::List { agent: None } => {
            cli.reject_mutation_options()?;
            let items = core_hooks::list_central_hooks().map_err(resource_error)?;
            query_output("hook.list", json!({"items": items.iter().map(hook_metadata).collect::<Vec<_>>()}))
        }
        HookCommand::List { agent: Some(agent) } | HookCommand::Status { agent } => {
            cli.reject_mutation_options()?;
            let items = core_hooks::list_agent_hooks(agent).map_err(resource_error)?;
            let command = if matches!(command, HookCommand::Status { .. }) { "hook.status" } else { "hook.list" };
            query_output(command, json!({"agent_id": agent, "items": items.iter().map(hook_metadata).collect::<Vec<_>>()}))
        }
        HookCommand::Show { name, agent, content } => {
            check_content(cli, *content)?;
            let definition = match agent {
                Some(agent) => observed_hook(agent, name)?.ok_or_else(observation_missing)?,
                None => central(core_hooks::get_central_hook(name))?,
            };
            detail("hook.show", hook_metadata(&definition), content.then(|| json!(&definition)))
        }
        HookCommand::Save { file } => {
            cli.mutation_options().validate()?;
            let definition: HookDefinition = definition_file(file, serde_json::from_value)?;
            validate_id(&definition.name)?;
            definition.validate().map_err(|_| CliError::new("invalid_hook_definition", "Hook event and command must be nonempty"))?;
            let current = core_hooks::get_central_hook(&definition.name).map_err(resource_error)?;
            let summary = hook_metadata(&definition);
            let review = format!("Save central Hook {}.", definition.name);
            execute_direct_mutation("hook.save", cli.mutation_options(), summary, &review, false, || {
                core_hooks::save_central_hook_checked(definition, current.as_ref()).map_err(resource_error)
            })
        }
        HookCommand::Delete { name } => delete(cli, "hook.delete", name,
            core_hooks::get_central_hook(name), core_hooks::delete_central_hook_checked),
        HookCommand::Project { name, agent } => {
            let definition = central(core_hooks::get_central_hook(name))?;
            let needed = core_hooks::hook_projection_needed(agent, &definition).map_err(resource_error)?;
            relationship(cli, "hook.project", name, agent, Some("Project the Hook command into the global Agent configuration. The Agent may run it on its configured event."), !needed,
                || core_hooks::project_saved_hook(agent, &definition).map(|_| ()))
        }
        HookCommand::Remove { name, agent } => {
            let current = core_hooks::hook_for_removal(agent, name).map_err(resource_error)?;
            relationship(cli, "hook.remove", name, agent, None, current.is_none(), || {
                core_hooks::remove_observed_hook(agent, &current.ok_or("observation_missing: no Hook has that exact ID")?)
            })
        }
        HookCommand::Adopt { name, agent } => {
            let current = observed_hook(agent, name)?.ok_or_else(observation_missing)?;
            require_absent(core_hooks::get_central_hook(name))?;
            relationship(cli, "hook.adopt", name, agent, Some("Copy the observed Hook command into the local central library."), false,
                || core_hooks::adopt_observed_hook(agent, &current).map(|_| ()))
        }
    }
}

pub fn subagents(cli: &Cli, command: &SubagentCommand) -> Result<CommandOutput, CliError> {
    match command {
        SubagentCommand::List { agent: None } => {
            cli.reject_mutation_options()?;
            let items = core_subagents::list_central_subagents().map_err(resource_error)?;
            query_output("subagent.list", json!({"items": items.iter().map(subagent_metadata).collect::<Vec<_>>()}))
        }
        SubagentCommand::List { agent: Some(agent) } | SubagentCommand::Status { agent } => {
            cli.reject_mutation_options()?;
            let items = core_subagents::list_agent_subagents(agent).map_err(resource_error)?;
            let central = core_subagents::list_central_subagents().map_err(resource_error)?;
            let items = items.iter().map(|item| {
                let mut metadata = subagent_metadata(item);
                metadata["source"] = json!(if central.iter().any(|saved| saved.name == item.name) { "central" } else { "external" });
                metadata
            }).collect::<Vec<_>>();
            let command = if matches!(command, SubagentCommand::Status { .. }) { "subagent.status" } else { "subagent.list" };
            query_output(command, json!({"agent_id": agent, "items": items}))
        }
        SubagentCommand::Show { name, agent, content } => {
            check_content(cli, *content)?;
            let definition = match agent {
                Some(agent) => core_subagents::get_agent_subagent(agent, name).map_err(resource_error)?.ok_or_else(observation_missing)?,
                None => central(core_subagents::get_central_subagent(name))?,
            };
            detail("subagent.show", subagent_metadata(&definition), content.then(|| json!(&definition)))
        }
        SubagentCommand::Save { file } => {
            cli.mutation_options().validate()?;
            let definition: SubagentDefinition = definition_file(file, serde_json::from_value)?;
            validate_id(&definition.name)?;
            let current = core_subagents::get_central_subagent(&definition.name).map_err(resource_error)?;
            let summary = subagent_metadata(&definition);
            let review = format!("Save central Subagent {}.", definition.name);
            execute_direct_mutation("subagent.save", cli.mutation_options(), summary, &review, false, || {
                core_subagents::save_central_subagent_checked(definition, current.as_ref()).map_err(resource_error)
            })
        }
        SubagentCommand::Delete { name } => delete(cli, "subagent.delete", name,
            core_subagents::get_central_subagent(name), core_subagents::delete_central_subagent_checked),
        SubagentCommand::Project { name, agent } => {
            let definition = central(core_subagents::get_central_subagent(name))?;
            let needed = core_subagents::subagent_projection_needed(agent, &definition).map_err(resource_error)?;
            relationship(cli, "subagent.project", name, agent, None, !needed,
                || core_subagents::project_saved_subagent(agent, &definition).map(|_| ()))
        }
        SubagentCommand::Remove { name, agent } => {
            let current = core_subagents::get_agent_subagent(agent, name).map_err(resource_error)?;
            if current.is_some() {
                central(core_subagents::get_central_subagent(name))?;
            }
            relationship(cli, "subagent.remove", name, agent, None, current.is_none(), || {
                core_subagents::remove_observed_subagent(agent, &current.ok_or("observation_missing: no Subagent has that exact ID")?)
            })
        }
        SubagentCommand::Adopt { name, agent } => {
            let current = core_subagents::get_agent_subagent(agent, name).map_err(resource_error)?.ok_or_else(observation_missing)?;
            require_absent(core_subagents::get_central_subagent(name))?;
            relationship(cli, "subagent.adopt", name, agent, Some("Copy the native Subagent definition and prompt into the local central library."), false,
                || core_subagents::adopt_observed_subagent(agent, &current).map(|_| ()))
        }
    }
}

pub fn startup_agents(cli: &Cli, command: &StartupAgentCommand) -> Result<CommandOutput, CliError> {
    match command {
        StartupAgentCommand::List { agent: None } => {
            cli.reject_mutation_options()?;
            let items = core_startup::list_central_startup_agents().map_err(resource_error)?;
            query_output("startup-agent.list", json!({"items": items.iter().map(startup_metadata).collect::<Vec<_>>()}))
        }
        StartupAgentCommand::List { agent: Some(agent) } | StartupAgentCommand::Status { agent } => {
            cli.reject_mutation_options()?;
            let state = startup_state(agent)?;
            let command = if matches!(command, StartupAgentCommand::Status { .. }) { "startup-agent.status" } else { "startup-agent.list" };
            query_output(command, startup_state_metadata(&state))
        }
        StartupAgentCommand::Show { name, agent: None, content } => {
            check_content(cli, *content)?;
            let definition = central(core_startup::get_central_startup_agent(name))?;
            detail("startup-agent.show", startup_metadata(&definition), content.then(|| json!(&definition)))
        }
        StartupAgentCommand::Show { name, agent: Some(agent), content } => {
            check_content(cli, *content)?;
            let state = startup_state(agent)?;
            let item = state.items.iter().find(|item| item.id == *name).ok_or_else(observation_missing)?;
            let full_definition = if *content {
                if item.source == StartupAgentSource::Builtin {
                    return Err(CliError::new("builtin_startup_agent", "the built-in Startup Agent exposes metadata only"));
                }
                let definition = core_startup::get_agent_startup_agent(agent, name).map_err(resource_error)?.ok_or_else(observation_missing)?;
                Some(json!(definition))
            } else {
                None
            };
            detail("startup-agent.show", startup_item_metadata(item), full_definition)
        }
        StartupAgentCommand::Save { file } => {
            cli.mutation_options().validate()?;
            let definition: StartupAgentDefinition = definition_file(file, serde_json::from_value)?;
            validate_id(&definition.name)?;
            let current = core_startup::get_central_startup_agent(&definition.name).map_err(resource_error)?;
            let summary = startup_metadata(&definition);
            let review = format!("Save central Startup Agent {}.", definition.name);
            execute_direct_mutation("startup-agent.save", cli.mutation_options(), summary, &review, false, || {
                core_startup::save_central_startup_agent_checked(definition, current.as_ref()).map_err(resource_error)
            })
        }
        StartupAgentCommand::Delete { name } => delete(cli, "startup-agent.delete", name,
            core_startup::get_central_startup_agent(name), core_startup::delete_central_startup_agent_checked),
        StartupAgentCommand::Project { name, agent } => {
            let definition = central(core_startup::get_central_startup_agent(name))?;
            let needed = core_startup::startup_agent_projection_needed(agent, &definition).map_err(resource_error)?;
            relationship(cli, "startup-agent.project", name, agent, None, !needed,
                || core_startup::project_saved_startup_agent(agent, &definition).map(|_| ()))
        }
        StartupAgentCommand::Remove { name, agent } => {
            let current = core_startup::get_agent_startup_agent(agent, name).map_err(resource_error)?;
            if current.is_some() {
                central(core_startup::get_central_startup_agent(name))?;
            }
            relationship(cli, "startup-agent.remove", name, agent, Some("Remove the projected Startup Agent and restore the default selection if it is active."), current.is_none(), || {
                core_startup::remove_observed_startup_agent(agent, &current.ok_or("observation_missing: no Startup Agent has that exact ID")?)
            })
        }
        StartupAgentCommand::Adopt { name, agent } => {
            let current = core_startup::get_agent_startup_agent(agent, name).map_err(resource_error)?.ok_or_else(observation_missing)?;
            require_absent(core_startup::get_central_startup_agent(name))?;
            relationship(cli, "startup-agent.adopt", name, agent, Some("Copy the native Startup Agent definition and prompt into the local central library."), false,
                || core_startup::adopt_observed_startup_agent(agent, &current).map(|_| ()))
        }
        StartupAgentCommand::SetActive { name, agent, .. } => {
            let needed = core_startup::startup_agent_selection_needed(agent, name.as_deref()).map_err(resource_error)?;
            let review = match name {
                Some(name) => format!("Set {name} as the Startup Agent for {agent:?}."),
                None => format!("Restore the default Startup Agent for {agent:?}."),
            };
            execute_direct_mutation("startup-agent.set-active", cli.mutation_options(),
                json!({"agent_id": agent, "startup_agent_id": name}), &review, !needed, || {
                    core_startup::set_active_startup_agent(agent, name.clone()).map_err(resource_error)
                })
        }
    }
}

fn parse_asset_id(value: &str) -> Result<String, String> {
    if value.is_empty() || !value.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_')) {
        return Err("use an exact asset ID with letters, digits, hyphens or underscores".into());
    }
    Ok(value.to_owned())
}

fn validate_id(value: &str) -> Result<(), CliError> {
    parse_asset_id(value).map(|_| ()).map_err(|message| CliError::new("invalid_asset_id", message))
}

fn definition_file<T>(
    file: &Path,
    deserialize: impl FnOnce(Value) -> Result<T, serde_json::Error>,
) -> Result<T, CliError> {
    deserialize(crate::input::json_file(file)?)
        .map_err(|_| CliError::new("invalid_asset_definition", "the JSON fields do not match this resource's definition"))
}

fn check_content(cli: &Cli, content: bool) -> Result<(), CliError> {
    cli.reject_mutation_options()?;
    if content && (cli.json || !io::stdout().is_terminal()) {
        return Err(CliError::new("content_requires_terminal", "--content requires human output on a local terminal"));
    }
    Ok(())
}

fn detail(command: &'static str, metadata: Value, content: Option<Value>) -> Result<CommandOutput, CliError> {
    if let Some(content) = content {
        let human = serde_json::to_string_pretty(&content)
            .map_err(|_| CliError::new("output_failed", "cannot encode the resource definition"))?;
        let mut escaped = String::new();
        for character in human.chars() {
            if matches!(character, '\u{0080}'..='\u{009f}') {
                escaped.push_str(&format!("\\u{:04x}", character as u32));
            } else {
                escaped.push(character);
            }
        }
        return Ok(CommandOutput::new(command, false, metadata, escaped));
    }
    query_output(command, metadata)
}

fn central<T>(definition: Result<Option<T>, String>) -> Result<T, CliError> {
    definition.map_err(resource_error)?
        .ok_or_else(|| CliError::new("central_asset_missing", "no central asset has that exact ID"))
}

fn require_absent<T>(definition: Result<Option<T>, String>) -> Result<(), CliError> {
    if definition.map_err(resource_error)?.is_some() {
        return Err(CliError::new("central_asset_exists", "a central asset already has that exact ID"));
    }
    Ok(())
}

fn observation_missing() -> CliError {
    CliError::new("observation_missing", "no native observation matches the exact ID")
}

fn delete<T>(
    cli: &Cli,
    command: &'static str,
    name: &str,
    current: Result<Option<T>, String>,
    apply: impl FnOnce(&str, &T) -> Result<(), String>,
) -> Result<CommandOutput, CliError> {
    let current = current.map_err(resource_error)?;
    execute_direct_mutation(command, cli.mutation_options(), json!({"name": name, "scope": "central"}),
        &format!("Delete the central definition {name}."), current.is_none(), || {
            apply(name, &current.ok_or_else(observation_missing)?).map_err(resource_error)
        })
}

fn relationship(
    cli: &Cli,
    command: &'static str,
    name: &str,
    agent: &str,
    explanation: Option<&str>,
    already_applied: bool,
    apply: impl FnOnce() -> Result<(), String>,
) -> Result<CommandOutput, CliError> {
    let mut review = format!("{command} {name} for Agent {agent:?}.");
    if let Some(explanation) = explanation {
        review.push(' ');
        review.push_str(explanation);
    }
    execute_direct_mutation(command, cli.mutation_options(),
        json!({"name": name, "agent_id": agent, "scope": "global"}),
        &review, already_applied, || apply().map_err(resource_error))
}

fn observed_hook(agent: &str, name: &str) -> Result<Option<HookDefinition>, CliError> {
    let hooks = core_hooks::list_agent_hooks(agent).map_err(resource_error)?;
    let mut matches = hooks.into_iter().filter(|hook| hook.name == name);
    let first = matches.next();
    if matches.next().is_some() {
        return Err(CliError::new("ambiguous_observation", "more than one native Hook has that exact ID"));
    }
    Ok(first)
}

fn startup_state(agent: &str) -> Result<AgentStartupAgentsStateView, CliError> {
    let definitions = agents::load_agents();
    let target = definitions.get(agent).ok_or_else(|| CliError::new("unknown_agent", "no Agent has that exact ID"))?;
    if target.startup_agents.is_none() {
        return Err(CliError::new("unsupported_agent_capability", "this Agent has no global Startup Agents"));
    }
    core_startup::get_agent_startup_agents_state(agent).map_err(resource_error)
}

fn hook_metadata(definition: &HookDefinition) -> Value {
    json!({
        "name": definition.name,
        "event": parse_asset_id(&definition.event).ok(),
        "hook_type": parse_asset_id(&definition.hook_type).ok(),
        "timeout": definition.timeout,
        "enabled": definition.enabled,
        "content_redacted": true,
    })
}

fn subagent_metadata(definition: &SubagentDefinition) -> Value {
    json!({
        "name": definition.name,
        "readonly": definition.readonly,
        "allow_subagents": definition.allow_subagents,
        "content_redacted": true,
    })
}

fn startup_metadata(definition: &StartupAgentDefinition) -> Value {
    json!({
        "name": definition.name,
        "mode": match definition.mode.as_str() {
            "primary" | "all" | "subagent" => Some(definition.mode.as_str()),
            _ => None,
        },
        "readonly": definition.readonly,
        "content_redacted": true,
    })
}

fn startup_item_metadata(item: &AgentStartupAgentItemView) -> Value {
    json!({
        "id": item.id,
        "is_active": item.is_active,
        "is_default": item.is_default,
        "source": item.source,
        "content_redacted": true,
    })
}

fn startup_state_metadata(state: &AgentStartupAgentsStateView) -> Value {
    json!({
        "agent_id": state.agent_id,
        "active_agent": state.active_agent.as_deref().filter(|id| state.items.iter().any(|item| item.id == *id)),
        "default_agent": state.default_agent,
        "supports_config_persistence": state.supports_config_persistence,
        "items": state.items.iter().map(startup_item_metadata).collect::<Vec<_>>(),
    })
}

fn resource_error(error: String) -> CliError {
    // Reader and serializer errors can quote the user's configuration.
    // Only translate known codes and use fixed messages in logs and output.
    let code = error.split_once(':').map(|(code, _)| code).unwrap_or_default();
    let (code, message) = match code {
        "unknown_agent" => ("unknown_agent", "no Agent has that exact ID"),
        "agent_disabled" => ("agent_disabled", "the Agent is disabled in Arca"),
        "unsupported_agent_capability" => ("unsupported_agent_capability", "the Agent does not support this global resource operation"),
        "asset_target_unsafe" => ("asset_target_unsafe", "the configured global target could not be verified"),
        "asset_target_conflict" => ("asset_target_conflict", "a different native definition with that ID already exists"),
        "asset_identity_conflict" => ("asset_identity_conflict", "the file identity does not match the requested ID"),
        "invalid_asset_id" => ("invalid_asset_id", "the asset ID is invalid"),
        "invalid_asset_file" => ("invalid_asset_file", "the asset file could not be read"),
        "invalid_hook_definition" => ("invalid_hook_definition", "Hook event and command must be nonempty"),
        "invalid_hook_config" | "invalid_subagent_config" | "invalid_startup_agent_config" => ("invalid_native_config", "the native resource configuration is malformed or ambiguous"),
        "invalid_arca_settings" => ("invalid_arca_settings", "shared Agent settings cannot be read"),
        "central_asset_missing" => ("central_asset_missing", "adopt the external resource before removing it"),
        "central_asset_exists" => ("central_asset_exists", "a central asset already has that exact ID"),
        "observation_missing" => ("observation_missing", "no native observation matches the exact ID"),
        "ambiguous_observation" => ("ambiguous_observation", "multiple native observations match the exact ID"),
        "asset_changed" => ("asset_changed", "the resource changed after review"),
        "builtin_startup_agent" => ("builtin_startup_agent", "this ID belongs to a built-in Startup Agent"),
        "startup_agent_preference_failed" => ("startup_agent_preference_failed", "cannot persist the shared launch preference"),
        "asset_backup_failed" => ("asset_backup_failed", "cannot securely back up the resource"),
        "backend_initializing" => ("backend_initializing", "the Arca backend is initializing"),
        "recovery_required" => ("recovery_required", "the Arca backend requires recovery"),
        "mutation_busy" => ("mutation_busy", "another process is changing Arca state"),
        _ => ("operation_failed", "the native resource operation failed"),
    };
    CliError::new(code, message)
}
