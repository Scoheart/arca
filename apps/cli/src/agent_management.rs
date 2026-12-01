//! Agent definition and configuration adapters; Core owns supported capabilities.

use std::path::PathBuf;

use arca_core::application::agent_launch::{self, LaunchInfo, LaunchPreferences, LaunchProfile, LaunchTarget};
use arca_core::application::agents::{self, AgentConfigurationPatch, AgentDefinition};
use arca_core::application::assets::{list_native_resources, PlanUpdateAgentCapabilitiesRequest};
use arca_core::application::operations::PlanOperationRequest;
use arca_core::application::ArcaCore;
use clap::Subcommand;
use serde_json::{json, Value};

use crate::command::{parse_identity, Cli};
use crate::input::json_file;
use crate::native_configuration::{self, CodexConfigurationCommand, InstructionsCommand};
use crate::output::{query_output, CliError, CommandOutput};
use crate::projection::{safe_native_plugin, safe_path, safe_url};
use crate::review::{execute_direct_mutation, execute_operation};

#[derive(Debug, Subcommand)]
pub enum AgentManagementCommand {
    /// Open an Agent using the same application/terminal settings as Desktop.
    Run {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(long)]
        directory: Option<String>,
        /// Use a Startup Agent from launch show for this run.
        #[arg(long, value_parser = parse_identity)]
        startup_agent: Option<String>,
    },
    /// Inspect or configure an Agent's shared launcher.
    Launch {
        #[command(subcommand)]
        command: LaunchCommand,
    },
    /// Read and edit an Agent's native global Instructions files.
    Instructions {
        #[command(subcommand)]
        command: InstructionsCommand,
    },
    /// Inspect, render or save a native Codex configuration document.
    CodexConfiguration {
        #[command(subcommand)]
        command: CodexConfigurationCommand,
    },
    /// Inspect plugins observed in an Agent's native configuration.
    Plugin {
        #[command(subcommand)]
        command: PluginCommand,
    },
    /// Save an AgentDefinition JSON document. Updating an existing ID requires --replace.
    Save {
        #[arg(value_parser = parse_identity)]
        id: String,
        #[arg(long)]
        file: PathBuf,
        #[arg(long)]
        replace: bool,
    },
    /// Apply an AgentConfigurationPatch JSON document through a reviewed capability plan.
    Configure {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(long)]
        file: PathBuf,
    },
}

#[derive(Debug, Subcommand)]
pub enum LaunchCommand {
    /// Show installation evidence and the resolved launcher.
    Show { agent: String },
    /// Configure a LaunchTarget JSON file and/or the default directory. Empty directory clears it.
    Configure {
        agent: String,
        #[arg(long, required_unless_present = "default_directory")]
        file: Option<PathBuf>,
        #[arg(long)]
        default_directory: Option<String>,
    },
    /// Restore automatic launch detection and clear the configured default directory.
    Reset { agent: String },
    /// Manage Arca's named launch profiles and active selection.
    Profiles {
        #[command(subcommand)]
        command: LaunchProfileCommand,
    },
}

#[derive(Debug, Subcommand)]
pub enum LaunchProfileCommand {
    /// List profiles and the revision used for saving or activation.
    List {
        #[arg(value_parser = parse_identity)]
        agent: String,
        /// Export the editable profile set to a new private JSON file.
        #[arg(long)]
        out: Option<PathBuf>,
    },
    /// Save the complete profile set and active selection using the exact revision.
    Save {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(long)]
        revision: String,
        /// JSON object containing profiles and active_profile_id.
        #[arg(long)]
        file: PathBuf,
    },
    /// Change the active profile while keeping its saved settings.
    Activate {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(value_parser = parse_identity)]
        profile_id: String,
        #[arg(long)]
        revision: String,
    },
}

#[derive(Debug, Subcommand)]
pub enum PluginCommand {
    /// List native plugin metadata and observed enablement.
    List {
        #[arg(value_parser = parse_identity)]
        agent: String,
    },
}

fn safe_target(target: &LaunchTarget) -> Value {
    match target {
        LaunchTarget::App { path, args, env, new_instance } => json!({
            "kind": "app", "path": safe_path(path), "argument_count": args.len(),
            "environment_names": env.keys().collect::<Vec<_>>(), "new_instance": new_instance,
        }),
        LaunchTarget::Cli { command, args, env } => json!({
            "kind": "cli", "command": safe_path(command), "argument_count": args.len(),
            "environment_names": env.keys().collect::<Vec<_>>(),
        }),
        LaunchTarget::Web { url } => json!({"kind": "web", "url": safe_url(url)}),
    }
}

fn safe_launch(info: &LaunchInfo) -> Value {
    json!({"agent_id": info.agent_id, "name": info.name, "kind": info.kind, "category": info.category,
        "supported": info.supported, "available": info.available, "installed": info.installed,
        "host_name": info.host_name, "install_url": info.install_url,
        "version": agent_launch::runtime_version(&info.agent_id).ok().flatten(),
        "directory": info.directory.as_deref().map(safe_path),
        "default_directory": info.default_directory.as_deref().map(safe_path),
        "directory_exists": info.directory_exists,
        "configured_target": info.configured_target.as_ref().map(safe_target),
        "resolved_target": info.resolved_target.as_ref().map(safe_target),
        "default_target": info.default_target.as_ref().map(safe_target),
        "active_profile_id": info.active_profile_id,
        "profiles_revision": info.profiles_revision,
        "profiles": info.profiles.iter().map(safe_profile).collect::<Vec<_>>(),
        "active_startup_agent": info.active_startup_agent,
        "startup_agents": info.startup_agents.iter().map(|option| json!({
            "id": option.id, "name": option.name, "is_active": option.is_active, "is_default": option.is_default,
        })).collect::<Vec<_>>(),
    })
}

fn safe_profile(profile: &LaunchProfile) -> Value {
    json!({
        "id": profile.id,
        "name": profile.name,
        "target": profile.target.as_ref().map(safe_target),
        "default_directory": profile.default_directory.as_deref().map(safe_path),
    })
}

fn safe_profiles(info: &LaunchInfo) -> Value {
    json!({
        "agent_id": info.agent_id,
        "revision": info.profiles_revision,
        "active_profile_id": info.active_profile_id,
        "profiles": info.profiles.iter().map(safe_profile).collect::<Vec<_>>(),
    })
}

fn launch_settings(cli: &Cli, command: &LaunchCommand) -> Result<CommandOutput, CliError> {
    let options = cli.mutation_options();
    let (agent, target, directory) = match command {
        LaunchCommand::Show { agent } => {
            cli.reject_mutation_options()?;
            return query_output("agent.launch.show", safe_launch(&agent_launch::info(agent).map_err(CliError::from_legacy)?));
        }
        LaunchCommand::Profiles { command } => return launch_profiles(cli, command),
        LaunchCommand::Configure { agent, file, default_directory } => {
            options.validate()?;
            let target = if let Some(file) = file {
                Some(serde_json::from_value::<LaunchTarget>(json_file(file)?)
                    .map_err(|error| CliError::private("invalid_launch_target", error.to_string()))?)
            } else { agent_launch::info(agent).map_err(CliError::from_legacy)?.configured_target };
            (agent, target, default_directory.clone())
        }
        LaunchCommand::Reset { agent } => (agent, None, Some(String::new())),
    };
    execute_direct_mutation("agent.launch.configure", options,
        json!({"agent_id": agent, "target": target.as_ref().map(safe_target), "default_directory": directory.as_deref().map(safe_path)}),
        &format!("Update shared launch settings for {agent}. Environment values are never printed."), false,
        || agent_launch::configure_with_directory(agent, target, directory).map(|_| ()).map_err(CliError::from_legacy))
}

fn launch_profiles(cli: &Cli, command: &LaunchProfileCommand) -> Result<CommandOutput, CliError> {
    match command {
        LaunchProfileCommand::List { agent, out } => {
            native_configuration::validate_document_options(cli, out.as_deref())?;
            let info = agent_launch::info(agent).map_err(CliError::from_legacy)?;
            let metadata = safe_profiles(&info);
            let Some(path) = out else {
                return query_output("agent.launch.profiles.list", metadata);
            };
            let draft = serde_json::to_string_pretty(&json!({
                "profiles": info.profiles, "active_profile_id": info.active_profile_id,
            })).map_err(|_| CliError::new("output_failed", "could not serialize the launch profile set"))?;
            native_configuration::export_document(cli, "agent.launch.profiles.list", metadata, path, &draft)
        }
        LaunchProfileCommand::Save { agent, revision, file } => {
            cli.mutation_options().validate()?;
            let current = launch_profiles_at_revision(agent, revision)?;
            let input = json_file(file)?;
            if !input.as_object().is_some_and(|fields| {
                fields.len() == 2 && fields.contains_key("profiles") && fields.contains_key("active_profile_id")
            }) {
                return Err(CliError::new("invalid_launch_profiles", "expected a JSON object with profiles and active_profile_id"));
            }
            let draft: LaunchPreferences = serde_json::from_value(input)
                .map_err(|_| CliError::new("invalid_launch_profiles", "invalid launch profile set"))?;
            if draft.profiles.is_empty() || !draft.has_valid_profile_selection() {
                return Err(CliError::new("invalid_launch_profiles", "use unique profile IDs and select an existing profile"));
            }
            if draft.profiles.first() != current.profiles.first() {
                return Err(CliError::new("invalid_launch_profiles", "keep the immutable default profile first"));
            }
            let active = draft.active_profile_id.expect("validated active profile");
            save_launch_profiles(cli, "agent.launch.profiles.save", current, draft.profiles, active)
        }
        LaunchProfileCommand::Activate { agent, profile_id, revision } => {
            cli.mutation_options().validate()?;
            let current = launch_profiles_at_revision(agent, revision)?;
            if !current.profiles.iter().any(|profile| &profile.id == profile_id) {
                return Err(CliError::new("unknown_launch_profile", "choose a profile ID from agent launch profiles list"));
            }
            let profiles = current.profiles.clone();
            save_launch_profiles(cli, "agent.launch.profiles.activate", current, profiles, profile_id.clone())
        }
    }
}

fn launch_profiles_at_revision(agent: &str, revision: &str) -> Result<LaunchInfo, CliError> {
    let info = agent_launch::info(agent).map_err(CliError::from_legacy)?;
    if info.profiles_revision != revision {
        return Err(CliError::new("launch_profiles_conflict", "launch profiles changed; run agent launch profiles list again"));
    }
    Ok(info)
}

fn save_launch_profiles(
    cli: &Cli,
    command: &'static str,
    current: LaunchInfo,
    profiles: Vec<LaunchProfile>,
    active: String,
) -> Result<CommandOutput, CliError> {
    let summary = json!({
        "agent_id": current.agent_id,
        "revision": current.profiles_revision,
        "current_active_profile_id": current.active_profile_id,
        "active_profile_id": active,
        "profiles": profiles.iter().map(safe_profile).collect::<Vec<_>>(),
    });
    let review = format!("Save the launch profiles and active selection.\n{summary:#}");
    let already_applied = current.profiles == profiles && current.active_profile_id == active;
    let mut saved = None;
    let mut output = execute_direct_mutation(command, cli.mutation_options(), summary, &review, already_applied, || {
        saved = Some(agent_launch::configure_profiles(&current.agent_id, profiles, active, &current.profiles_revision)
            .map_err(CliError::from_legacy)?);
        Ok(())
    })?;
    if let Some(info) = saved {
        output.changed = info.profiles_revision != current.profiles_revision;
        output.data["result"] = safe_profiles(&info);
        output.human = if output.changed { "Launch profiles saved." } else { "No changes needed." }.into();
    }
    Ok(output)
}

fn list_plugins(cli: &Cli, agent: &str) -> Result<CommandOutput, CliError> {
    cli.reject_mutation_options()?;
    let inventory = list_native_resources(agent);
    let plugins = inventory.native_plugins.iter().map(|plugin| {
        let mut entry = safe_native_plugin(plugin);
        // Some native adapters include physical paths in their revision labels.
        entry.as_object_mut().expect("plugin projection is an object").remove("revision");
        entry
    }).collect::<Vec<_>>();
    query_output("agent.plugin.list", json!({
        "agent_id": agent,
        "supported": inventory.native_plugin_agents.iter().any(|id| id == agent),
        "unavailable": inventory.unavailable,
        "plugins": plugins,
    }))
}

pub fn dispatch(cli: &Cli, command: &AgentManagementCommand) -> Result<CommandOutput, CliError> {
    let options = cli.mutation_options();
    match command {
        AgentManagementCommand::Run { agent, directory, startup_agent } => {
            options.validate()?;
            let info = agent_launch::info(agent).map_err(CliError::from_legacy)?;
            if !info.available {
                return Err(CliError::new("agent_launch_unavailable", "install the Agent or configure its launcher first"));
            }
            if let Some(selection) = startup_agent {
                if info.kind.as_deref() != Some("cli") {
                    return Err(CliError::new("startup_agent_unavailable", "Startup Agent overrides require a CLI launcher"));
                }
                if selection.starts_with('-') || selection.trim() != selection
                    || selection.chars().any(char::is_control)
                    || !info.startup_agents.iter().any(|item| &item.id == selection)
                {
                    return Err(CliError::new("unknown_startup_agent", "choose a Startup Agent ID from agent launch show"));
                }
            }
            let mut directory_saved = true;
            let selected = startup_agent.as_deref().or(info.active_startup_agent.as_deref());
            let mut review = format!("Open {:?} with launch profile {:?}.", info.name, info.active_profile_id);
            if let Some(selected) = selected {
                review.push_str(&format!(" Use Startup Agent {selected:?}."));
            }
            let mut output = execute_direct_mutation("agent.run", options,
                json!({
                    "agent_id": agent, "kind": info.kind, "active_profile_id": info.active_profile_id,
                    "startup_agent": selected,
                    "directory": directory.as_deref().or(info.directory.as_deref()).map(safe_path),
                }),
                &review, false,
                || {
                    directory_saved = agent_launch::launch_with_startup_agent(agent, directory.clone(), startup_agent.clone())
                        .map_err(CliError::from_legacy)?.directory_saved;
                    Ok(())
                })?;
            if output.changed {
                output.data["directory_saved"] = json!(directory_saved);
                output.human = if directory_saved { "Agent launch request sent." }
                    else { "Agent launch request sent, but its working directory could not be remembered." }.into();
            }
            Ok(output)
        }
        AgentManagementCommand::Launch { command } => launch_settings(cli, command),
        AgentManagementCommand::Instructions { command } => native_configuration::dispatch_instructions(cli, command),
        AgentManagementCommand::CodexConfiguration { command } => native_configuration::dispatch_codex_configuration(cli, command),
        AgentManagementCommand::Plugin { command: PluginCommand::List { agent } } => list_plugins(cli, agent),
        AgentManagementCommand::Save { id, file, replace } => {
            options.validate()?;
            let definition: AgentDefinition = serde_json::from_value(json_file(file)?)
                .map_err(|error| CliError::private("invalid_agent_definition", error.to_string()))?;
            execute_direct_mutation("agent.save", options,
                json!({"id": id, "name": definition.name, "replace": replace}),
                &format!("Save Agent {} ({id}); replace existing: {replace}. Core validates its global capability contract.", definition.name.as_deref().unwrap_or(id)),
                false, || agents::put(id.clone(), definition, *replace).map_err(CliError::from_legacy))
        }
        AgentManagementCommand::Configure { agent, file } => {
            options.validate()?;
            let patch: AgentConfigurationPatch = serde_json::from_value(json_file(file)?)
                .map_err(|error| CliError::private("invalid_agent_configuration", error.to_string()))?;
            let plan = ArcaCore::plan(PlanOperationRequest::UpdateAgentCapabilities(PlanUpdateAgentCapabilitiesRequest {
                agent_id: agent.clone(), patch,
            })).map_err(CliError::from_core)?;
            execute_operation("agent.configure", plan, options)
        }
    }
}
