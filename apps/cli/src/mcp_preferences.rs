use std::{collections::BTreeMap, path::PathBuf};
use clap::Subcommand;
use arca_core::application::ui;
use serde_json::json;
use crate::{command::{parse_mcp_key, Cli}, input::json_file, output::{query_output, CliError, CommandOutput}, projection::safe_path, review::execute_direct_mutation};

#[derive(Debug, Subcommand)]
pub enum IconCommand {
    /// Show customized MCP icons.
    List,
    /// Select a built-in icon, using the same icon ID as Desktop.
    Set { key: String, icon: String },
    /// Import a PNG, JPEG or WebP icon (maximum 1 MiB).
    Import { key: String, #[arg(long)] file: PathBuf },
    /// Restore automatic icon selection.
    Reset { key: String },
}

#[derive(Debug, Subcommand)]
pub enum TagCommand {
    /// List MCPs with tag preferences saved by Arca.
    List,
    /// Replace the tags for an exact MCP key.
    Set {
        #[arg(value_parser = parse_mcp_key)]
        key: String,
        #[arg(required_unless_present = "clear", conflicts_with = "clear")]
        tags: Vec<String>,
        /// Clear all tags for this MCP.
        #[arg(long)]
        clear: bool,
    },
    /// Set tags for multiple MCPs from a JSON map of exact keys to tag arrays.
    SetBatch {
        #[arg(long)]
        file: PathBuf,
    },
}

pub fn tags(cli: &Cli, command: &TagCommand) -> Result<CommandOutput, CliError> {
    if matches!(command, TagCommand::List) {
        cli.reject_mutation_options()?;
        return query_output("mcp.tag.list", json!({"tags": ui::list_mcp_tags().map_err(CliError::from_legacy)?}));
    }
    let options = cli.mutation_options();
    options.validate()?;
    let updates = match command {
        TagCommand::Set { key, tags, .. } => BTreeMap::from([(key.clone(), tags.clone())]),
        TagCommand::SetBatch { file } => serde_json::from_value::<BTreeMap<String, Vec<String>>>(json_file(file)?)
            .map_err(|_| CliError::new("invalid_mcp_tags", "provide a JSON map from MCP keys to arrays of tag strings"))?,
        TagCommand::List => unreachable!(),
    };
    let before = ui::list_mcp_tags().map_err(CliError::from_legacy)?;
    let mut after = None;
    let mut output = execute_direct_mutation(
        "mcp.tag.set", options, json!({"updates": updates}),
        &format!("Replace the tag preferences for {} MCPs: {}.", updates.len(), updates.keys().cloned().collect::<Vec<_>>().join(", ")),
        updates.is_empty(),
        || {
            after = Some(ui::set_mcp_tags_batch(updates).map_err(CliError::from_legacy)?);
            Ok(())
        },
    )?;
    if let Some(after) = after {
        output.changed = before != after;
        output.data["tags"] = json!(after);
    }
    Ok(output)
}

pub fn dispatch(cli: &Cli, command: &IconCommand) -> Result<CommandOutput, CliError> {
    if matches!(command, IconCommand::List) {
        cli.reject_mutation_options()?;
        let mut icons = ui::list_mcp_icon_preferences().map_err(CliError::from_legacy)?;
        for icon in icons.values_mut() { icon.path = icon.path.as_deref().map(safe_path); }
        return query_output("mcp.icon.list", json!({"icons": icons, "available": ui::mcp_icon_catalog()}));
    }
    let (key, summary) = match command {
        IconCommand::Set { key, icon } => (key, json!({"key": key, "icon": icon})),
        IconCommand::Import { key, file } => (key, json!({"key": key, "file": safe_path(&file.to_string_lossy())})),
        IconCommand::Reset { key } => (key, json!({"key": key, "automatic": true})),
        IconCommand::List => unreachable!(),
    };
    execute_direct_mutation("mcp.icon.configure", cli.mutation_options(), summary,
        &format!("Update the icon for {key}."), false, || {
            match command {
                IconCommand::Set { key, icon } => ui::set_mcp_builtin_icon(key.clone(), icon.clone()),
                IconCommand::Import { key, file } => ui::import_mcp_icon(key.clone(), file.clone()),
                IconCommand::Reset { key } => ui::reset_mcp_icon(key.clone()),
                IconCommand::List => unreachable!(),
            }.map(|_| ()).map_err(CliError::from_legacy)
        })
}
