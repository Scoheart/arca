//! Reviewed CLI access to native user-level Agent documents.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use arca_core::application::{codex_configuration, instructions};
use clap::{Subcommand, ValueEnum};
use serde_json::{json, Value};

use crate::command::{ensure_export_target_absent, parse_identity, write_new_private_export, Cli};
use crate::input::{json_file, text_file};
use crate::output::{query_output, CliError, CommandOutput};
use crate::projection::safe_path;
use crate::review::execute_direct_mutation;

#[derive(Debug, Subcommand)]
pub enum InstructionsCommand {
    /// List native global instruction files and the revision for creating a new file.
    List {
        #[arg(value_parser = parse_identity)]
        agent: String,
    },
    /// Read a native file's revision and metadata.
    Read {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(value_parser = parse_identity)]
        file_id: String,
        /// Export the original text to a new private file.
        #[arg(long)]
        out: Option<PathBuf>,
    },
    /// Save a native file using its exact revision from read.
    Save {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(value_parser = parse_identity)]
        file_id: String,
        #[arg(long)]
        revision: String,
        /// UTF-8 draft to save. Use '-' to read from stdin.
        #[arg(long)]
        file: PathBuf,
    },
    /// Create a native file only if Core finds no existing instruction source.
    Create {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(long)]
        revision: String,
        /// UTF-8 draft to save. Use '-' to read from stdin.
        #[arg(long)]
        file: PathBuf,
    },
    /// Inspect or edit the directories Arca uses for native Instructions.
    Paths {
        #[command(subcommand)]
        command: InstructionPathsCommand,
    },
}

#[derive(Debug, Subcommand)]
pub enum InstructionPathsCommand {
    /// List native source IDs, directories and the current preference revision.
    Show {
        #[arg(value_parser = parse_identity)]
        agent: String,
    },
    /// Use a different directory for one stable native source ID.
    Set {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(value_parser = parse_identity)]
        source_id: String,
        #[arg(long)]
        revision: String,
        /// Absolute directory or a quoted ~/ path.
        #[arg(long)]
        path: String,
    },
    /// Restore a native source's default directory resolution.
    Reset {
        #[arg(value_parser = parse_identity)]
        agent: String,
        #[arg(value_parser = parse_identity)]
        source_id: String,
        #[arg(long)]
        revision: String,
    },
}

#[derive(Debug, Clone, Copy, ValueEnum)]
pub enum CodexSource {
    Native,
    Arca,
}

impl From<CodexSource> for codex_configuration::Source {
    fn from(source: CodexSource) -> Self {
        match source {
            CodexSource::Native => Self::Native,
            CodexSource::Arca => Self::Arca,
        }
    }
}

#[derive(Debug, Subcommand)]
pub enum CodexConfigurationCommand {
    /// Inspect the location, revision and validation status of a Codex TOML document.
    Read {
        #[arg(long, value_enum, default_value = "native")]
        source: CodexSource,
        /// Override the CODEX_HOME directory for this command.
        #[arg(long)]
        codex_home: Option<String>,
        /// Export the original TOML to a new private file.
        #[arg(long)]
        out: Option<PathBuf>,
    },
    /// Validate or render a local TOML draft with optional field changes.
    Render {
        /// UTF-8 TOML draft. Use '-' to read from stdin.
        #[arg(long)]
        file: PathBuf,
        /// JSON object of string field updates. Empty values remove fields.
        #[arg(long)]
        patch: Option<PathBuf>,
        /// Export the rendered TOML to a new private file.
        #[arg(long)]
        out: Option<PathBuf>,
    },
    /// Save a Codex TOML draft using the exact revision from read.
    Save {
        #[arg(long, value_enum, default_value = "native")]
        source: CodexSource,
        /// Override the CODEX_HOME directory for this command.
        #[arg(long)]
        codex_home: Option<String>,
        #[arg(long)]
        revision: String,
        /// UTF-8 TOML draft. Without a draft file, apply the patch to the current document.
        #[arg(long, required_unless_present = "patch")]
        file: Option<PathBuf>,
        /// JSON object of string field updates. Empty values remove fields.
        #[arg(long)]
        patch: Option<PathBuf>,
    },
}

pub(crate) fn export_document(
    cli: &Cli,
    command: &'static str,
    mut metadata: Value,
    path: &Path,
    content: &str,
) -> Result<CommandOutput, CliError> {
    let options = cli.mutation_options();
    options.validate()?;
    ensure_export_target_absent(path)?;
    let export = json!({"path": safe_path(&path.to_string_lossy()), "permissions": "0600", "create_new": true});
    let review = format!("Write a new private copy of this document to {path:?}.");
    let mut output = execute_direct_mutation(
        command, options, json!({"document": metadata, "export": export}), &review, false,
        || write_new_private_export(path, content),
    )?;
    if output.changed {
        metadata["export"] = export;
        output.data = metadata;
        output.human = format!("Saved a private copy to {path:?}.");
    }
    Ok(output)
}

pub(crate) fn validate_document_options(cli: &Cli, out: Option<&Path>) -> Result<(), CliError> {
    if out.is_some() {
        cli.mutation_options().validate()
    } else {
        cli.reject_mutation_options()
    }
}

fn document_output(
    cli: &Cli,
    command: &'static str,
    metadata: Value,
    out: Option<&Path>,
    text: &str,
) -> Result<CommandOutput, CliError> {
    match out {
        Some(path) => export_document(cli, command, metadata, path, text),
        None => query_output(command, metadata),
    }
}

pub(crate) fn dispatch_instructions(
    cli: &Cli,
    command: &InstructionsCommand,
) -> Result<CommandOutput, CliError> {
    match command {
        InstructionsCommand::List { agent } => {
            cli.reject_mutation_options()?;
            let inventory = instructions::list(agent).map_err(CliError::from_core)?;
            query_output("agent.instructions.list", json!({
                "agent_id": inventory.agent_id,
                "supported": inventory.supported,
                "revision": inventory.revision,
                "files": inventory.files.iter().map(instruction_file).collect::<Vec<_>>(),
                "create": inventory.create.as_ref().map(|target| json!({"path": safe_path(&target.path)})),
                "complete": inventory.complete,
                "issues": inventory.issues,
                "reload": inventory.reload,
                "native_notes": inventory.native_notes,
                "docs": inventory.docs,
            }))
        }
        InstructionsCommand::Read { agent, file_id, out } => {
            validate_document_options(cli, out.as_deref())?;
            let snapshot = instructions::read(agent, file_id).map_err(CliError::from_core)?;
            document_output(
                cli, "agent.instructions.read", instruction_snapshot(&snapshot),
                out.as_deref(), &snapshot.text,
            )
        }
        InstructionsCommand::Save { agent, file_id, revision, file } => {
            edit_instructions(cli, agent, Some(file_id), revision, file)
        }
        InstructionsCommand::Create { agent, revision, file } => {
            edit_instructions(cli, agent, None, revision, file)
        }
        InstructionsCommand::Paths { command } => instruction_paths(cli, command),
    }
}

fn instruction_file(file: &instructions::InstructionFile) -> Value {
    json!({
        "id": file.id, "path": safe_path(&file.path), "name": file.name,
        "purpose": file.purpose, "loading": file.loading, "bytes": file.bytes,
        "editable": file.editable, "readers": file.readers,
    })
}

fn instruction_snapshot(snapshot: &instructions::InstructionSnapshot) -> Value {
    json!({
        "file": instruction_file(&snapshot.file),
        "revision": snapshot.revision,
        "reload": snapshot.reload,
    })
}

fn edit_instructions(
    cli: &Cli,
    agent: &str,
    file_id: Option<&str>,
    revision: &str,
    input: &Path,
) -> Result<CommandOutput, CliError> {
    let options = cli.mutation_options();
    options.validate()?;
    let text = text_file(input)?;
    let plan = match file_id {
        Some(id) => instructions::prepare_save(agent, id, revision, &text),
        None => instructions::prepare_create(agent, revision, &text),
    }.map_err(CliError::from_core)?;
    let (command, verb) = if plan.creating {
        ("agent.instructions.create", "Create")
    } else {
        ("agent.instructions.save", "Save")
    };
    let review = format!("{verb} the native instruction file {:?} for Agent {agent:?} from the supplied draft.", plan.path);
    let summary = json!({
        "agent_id": agent,
        "file_id": file_id,
        "path": safe_path(&plan.path),
        "creating": plan.creating,
        "revision": revision,
        "operation_id": plan.operation_id,
        "candidate_hash": plan.candidate_hash,
    });
    let mut saved = None;
    let mut output = execute_direct_mutation(command, options, summary, &review, false, || {
        saved = Some(instructions::commit(&plan.operation_id, &plan.candidate_hash).map_err(CliError::from_core)?);
        Ok(())
    })?;
    if let Some(snapshot) = saved {
        output.changed = plan.creating || snapshot.revision != revision;
        output.data["result"] = instruction_snapshot(&snapshot);
        output.human = if output.changed { "Native instruction file saved." } else { "No changes needed." }.into();
    }
    Ok(output)
}

fn instruction_paths(
    cli: &Cli,
    command: &InstructionPathsCommand,
) -> Result<CommandOutput, CliError> {
    match command {
        InstructionPathsCommand::Show { agent } => {
            cli.reject_mutation_options()?;
            let current = instructions::get_paths(agent).map_err(CliError::from_core)?;
            query_output("agent.instructions.paths.show", instruction_path_configuration(&current))
        }
        InstructionPathsCommand::Set { agent, source_id, revision, path } => {
            update_instruction_path(cli, agent, source_id, revision, Some(path))
        }
        InstructionPathsCommand::Reset { agent, source_id, revision } => {
            update_instruction_path(cli, agent, source_id, revision, None)
        }
    }
}

fn instruction_path_configuration(current: &instructions::InstructionPathConfiguration) -> Value {
    json!({
        "agent_id": current.agent_id,
        "revision": current.revision,
        "sources": current.sources.iter().map(|source| json!({
            "id": source.id,
            "kind": source.kind,
            "path": safe_path(&source.path),
            "default_path": source.default_path.as_deref().map(safe_path),
            "overridden": source.overridden,
            "patterns": source.patterns,
        })).collect::<Vec<_>>(),
    })
}

fn update_instruction_path(
    cli: &Cli,
    agent: &str,
    source_id: &str,
    revision: &str,
    path: Option<&str>,
) -> Result<CommandOutput, CliError> {
    let options = cli.mutation_options();
    options.validate()?;
    let current = instructions::get_paths(agent).map_err(CliError::from_core)?;
    if current.revision != revision {
        return Err(CliError::new(
            "instruction_paths_conflict",
            "Instructions preferences changed. Run agent instructions paths show again",
        ));
    }
    let source = current.sources.iter().find(|source| source.id == source_id)
        .ok_or_else(|| CliError::new("instruction_paths_invalid", "select a source ID from agent instructions paths show"))?;
    let (command, review) = match path {
        Some(path) => (
            "agent.instructions.paths.set",
            format!("Use {path:?} as the Instructions directory for source {source_id:?} on Agent {agent:?}."),
        ),
        None => (
            "agent.instructions.paths.reset",
            format!("Restore native directory resolution for Instructions source {source_id:?} on Agent {agent:?}."),
        ),
    };
    let summary = json!({
        "agent_id": agent, "source_id": source_id, "revision": revision,
        "current_path": safe_path(&source.path),
        "path": path.or(source.default_path.as_deref()).map(safe_path),
        "reset": path.is_none(),
    });
    let already_applied = path.is_none() && !source.overridden;
    let mut saved = None;
    let mut output = execute_direct_mutation(command, options, summary, &review, already_applied, || {
        let update = instructions::InstructionPathUpdate { id: source_id.into(), path: path.map(str::to_owned) };
        saved = Some(instructions::set_paths(agent, revision, vec![update]).map_err(CliError::from_core)?);
        Ok(())
    })?;
    if let Some(new) = saved {
        output.changed = new.revision != revision;
        output.data["result"] = instruction_path_configuration(&new);
        output.human = if output.changed { "Instructions directory preference saved." } else { "No changes needed." }.into();
    }
    Ok(output)
}

pub(crate) fn dispatch_codex_configuration(
    cli: &Cli,
    command: &CodexConfigurationCommand,
) -> Result<CommandOutput, CliError> {
    match command {
        CodexConfigurationCommand::Read { source, codex_home, out } => {
            validate_document_options(cli, out.as_deref())?;
            let snapshot = codex_configuration::read((*source).into(), codex_home.as_deref()).map_err(CliError::from_core)?;
            document_output(
                cli, "agent.codex-configuration.read", codex_snapshot(*source, &snapshot),
                out.as_deref(), &snapshot.text,
            )
        }
        CodexConfigurationCommand::Render { file, patch, out } => {
            validate_document_options(cli, out.as_deref())?;
            let patch = codex_patch(Some(file), patch.as_deref())?;
            let patched_fields = patch.keys().cloned().collect::<Vec<_>>();
            let rendered = codex_configuration::render(&text_file(file)?, patch).map_err(CliError::from_core)?;
            let metadata = json!({
                "valid": true,
                "bytes": rendered.text.len(),
                "configured_fields": configured_fields(&rendered.fields),
                "patched_fields": patched_fields,
            });
            document_output(cli, "agent.codex-configuration.render", metadata, out.as_deref(), &rendered.text)
        }
        CodexConfigurationCommand::Save { source, codex_home, revision, file, patch } => {
            save_codex_configuration(cli, *source, codex_home.as_deref(), revision, file.as_deref(), patch.as_deref())
        }
    }
}

fn codex_patch(input_file: Option<&Path>, patch_file: Option<&Path>) -> Result<BTreeMap<String, String>, CliError> {
    let Some(patch_file) = patch_file else { return Ok(BTreeMap::new()); };
    if patch_file == Path::new("-") && input_file == Some(Path::new("-")) {
        return Err(CliError::new("option_conflict", "--file - and --patch - cannot share stdin"));
    }
    serde_json::from_value(json_file(patch_file)?)
        .map_err(|_| CliError::new("invalid_codex_patch", "Codex patch must be a JSON object of string field updates"))
}

fn configured_fields(fields: &BTreeMap<String, String>) -> Vec<&str> {
    fields.iter().filter(|(_, value)| !value.is_empty()).map(|(field, _)| field.as_str()).collect()
}

fn codex_snapshot(source: CodexSource, snapshot: &codex_configuration::Snapshot) -> Value {
    json!({
        "source": codex_configuration::Source::from(source),
        "path": safe_path(&snapshot.path),
        "exists": snapshot.exists,
        "valid": snapshot.valid,
        "revision": snapshot.revision,
        "bytes": snapshot.text.len(),
        "configured_fields": configured_fields(&snapshot.fields),
    })
}

fn save_codex_configuration(
    cli: &Cli,
    source: CodexSource,
    codex_home: Option<&str>,
    revision: &str,
    file: Option<&Path>,
    patch_file: Option<&Path>,
) -> Result<CommandOutput, CliError> {
    let options = cli.mutation_options();
    options.validate()?;
    let current = codex_configuration::read(source.into(), codex_home).map_err(CliError::from_core)?;
    if current.revision != revision {
        return Err(CliError::new("codex_config_conflict", "Codex configuration changed; read its revision again before saving"));
    }
    let patch = codex_patch(file, patch_file)?;
    let draft = file.map(text_file).transpose()?;
    let text = draft.as_deref().unwrap_or(&current.text);
    let rendered = codex_configuration::render(text, patch.clone()).map_err(CliError::from_core)?;
    let summary = json!({
        "source": codex_configuration::Source::from(source),
        "path": safe_path(&current.path),
        "revision": revision,
        "creating": !current.exists,
        "bytes": rendered.text.len(),
        "patched_fields": patch.keys().collect::<Vec<_>>(),
    });
    let review = format!("Save the validated Codex TOML draft to {:?}.", current.path);
    let already_applied = current.exists && current.text == rendered.text;
    let mut saved = None;
    let mut output = execute_direct_mutation("agent.codex-configuration.save", options, summary, &review, already_applied, || {
        saved = Some(codex_configuration::save(source.into(), codex_home, revision, text, patch).map_err(CliError::from_core)?);
        Ok(())
    })?;
    if let Some(snapshot) = saved {
        output.changed = snapshot.revision != revision;
        output.data["result"] = codex_snapshot(source, &snapshot);
        output.human = if output.changed { "Codex configuration saved." } else { "No changes needed." }.into();
    }
    Ok(output)
}
