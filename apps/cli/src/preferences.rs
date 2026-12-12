//! Shared preferences; window theme and editor launch remain host presentation.
use clap::Subcommand;
use arca_core::application::{terminals, ui};
use serde_json::json;
use crate::{command::Cli, output::{query_output, CliError, CommandOutput}, review::execute_direct_mutation};

#[derive(Debug, Subcommand)]
pub enum SettingsCommand {
    /// Read preferences shared with Desktop.
    Show,
    /// Without an ID, list detected terminals. Otherwise set the CLI launch terminal.
    Terminal {
        id: Option<String>,
        /// Open each CLI Agent in a new tab (default) or a new window.
        #[arg(long, value_name = "tab|window")]
        open_in: Option<terminals::TerminalOpenMode>,
    },
    /// Read or change Desktop's locale: system, zh-CN or en-US.
    Locale { #[arg(value_parser = ["system", "zh-CN", "en-US"])] value: Option<String> },
    /// Read pinned Agents, replace the list with IDs, or clear with --clear.
    Pins { #[arg(conflicts_with = "clear")] agents: Vec<String>, #[arg(long)] clear: bool },
}

pub fn dispatch(cli: &Cli, command: &SettingsCommand) -> Result<CommandOutput, CliError> {
    match command {
        SettingsCommand::Show => {
            cli.reject_mutation_options()?;
            query_output("settings.show", json!({
                "terminal": terminals::settings().map_err(CliError::from_legacy)?,
                "locale": ui::get_ui_locale().map_err(CliError::from_legacy)?,
                "pinned_agents": ui::get_pinned_agents().map_err(CliError::from_legacy)?,
            }))
        }
        SettingsCommand::Terminal { id: None, open_in: None } => {
            cli.reject_mutation_options()?;
            query_output("settings.terminal", json!(terminals::settings().map_err(CliError::from_legacy)?))
        }
        SettingsCommand::Terminal { id, open_in } => {
            let current = terminals::settings().map_err(CliError::from_legacy)?;
            if id.as_ref().is_some_and(|id| !current.options.iter().any(|option| option.id == *id && option.installed)) {
                return Err(CliError::new("terminal_unavailable", "choose an installed terminal listed by arca settings terminal"));
            }
            execute_direct_mutation("settings.terminal", cli.mutation_options(), json!({"terminal": id, "open_in": open_in}),
                &format!("Launch CLI Agents in a new {} using {}.", open_in.unwrap_or(current.open_mode).as_str(), id.as_ref().unwrap_or(&current.selected)),
                id.as_ref().is_none_or(|id| *id == current.selected) && open_in.is_none_or(|mode| mode == current.open_mode),
                || terminals::configure(id.as_deref(), *open_in).map(|_| ()).map_err(CliError::from_legacy))
        }
        SettingsCommand::Locale { value: None } => {
            cli.reject_mutation_options()?;
            query_output("settings.locale", json!({"locale": ui::get_ui_locale().map_err(CliError::from_legacy)?}))
        }
        SettingsCommand::Locale { value: Some(value) } => {
            let locale = (value != "system").then(|| value.clone());
            let current = ui::get_ui_locale().map_err(CliError::from_legacy)?;
            execute_direct_mutation("settings.locale", cli.mutation_options(), json!({"locale": locale}),
                &format!("Use {value} as the Arca interface language."), current == locale,
                || ui::set_ui_locale(locale).map(|_| ()).map_err(CliError::from_legacy))
        }
        SettingsCommand::Pins { agents, clear } if agents.is_empty() && !clear => {
            cli.reject_mutation_options()?;
            query_output("settings.pins", json!({"agents": ui::get_pinned_agents().map_err(CliError::from_legacy)?}))
        }
        SettingsCommand::Pins { agents, .. } => {
            let current = ui::get_pinned_agents().map_err(CliError::from_legacy)?;
            execute_direct_mutation("settings.pins", cli.mutation_options(), json!({"agents": agents}),
                "Replace the pinned Agent list shared with Desktop.", current == *agents,
                || ui::set_pinned_agents(agents.clone()).map(|_| ()).map_err(CliError::from_legacy))
        }
    }
}
