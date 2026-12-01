//! Codex hooks codec for ~/.codex/hooks.json.

use super::document::{self, Format};
use crate::domain::hook::HookDefinition;

pub fn project_codex_hooks(existing: Option<&str>, definition: &HookDefinition) -> Result<String, String> {
    document::project(existing, Format::Codex, definition)
}

pub fn remove_codex_hook(existing: &str, command: &str) -> Result<String, String> {
    document::remove(existing, Format::Codex, |definition| definition.command == command)
}

pub fn parse_codex_hooks(content: &str) -> Result<Vec<HookDefinition>, String> {
    document::list(content, Format::Codex)
}
