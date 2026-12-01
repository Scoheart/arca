//! Claude Code hooks codec for ~/.claude/settings.json.

use super::document::{self, Format};
use crate::domain::hook::HookDefinition;

pub fn project_claude_hooks(existing: Option<&str>, definition: &HookDefinition) -> Result<String, String> {
    document::project(existing, Format::Claude, definition)
}

pub fn remove_claude_hook(existing: &str, command: &str) -> Result<String, String> {
    document::remove(existing, Format::Claude, |definition| definition.command == command)
}

pub fn parse_claude_hooks(content: &str) -> Result<Vec<HookDefinition>, String> {
    document::list(content, Format::Claude)
}
