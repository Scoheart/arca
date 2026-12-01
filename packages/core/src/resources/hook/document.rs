//! Surgical edits to the user-level Claude Code and Codex hook documents.

use std::collections::{BTreeMap, BTreeSet};

use jsonc_parser::cst::{CstInputValue, CstNode, CstObject, CstRootNode};
use jsonc_parser::ParseOptions;
use serde_json::Value;

use crate::domain::hook::HookDefinition;

#[derive(Clone, Copy)]
pub(super) enum Format {
    Claude,
    Codex,
}

impl Format {
    fn id(self) -> &'static str {
        match self {
            Self::Claude => "claude",
            Self::Codex => "codex",
        }
    }
}

struct Entry {
    definition: HookDefinition,
    node: CstNode,
    group: CstNode,
}

const INVALID: &str = "invalid_hook_config: the native hooks document is malformed or ambiguous";

fn parse(content: &str) -> Result<CstRootNode, String> {
    let document = CstRootNode::parse(content, &ParseOptions::default())
        .map_err(|_| INVALID.to_string())?;
    if document.object_value().is_none() {
        return Err(INVALID.into());
    }
    Ok(document)
}

fn check_keys(object: &CstObject) -> Result<(), String> {
    let mut seen = BTreeSet::new();
    for property in object.properties() {
        let key = property.name().and_then(|name| name.decoded_value().ok()).ok_or(INVALID)?;
        if !seen.insert(key) {
            return Err(INVALID.into());
        }
    }
    Ok(())
}

fn entries(document: &CstRootNode, format: Format) -> Result<Vec<Entry>, String> {
    let root = document.object_value().ok_or(INVALID)?;
    check_keys(&root)?;
    let Some(hooks_property) = root.get("hooks") else { return Ok(Vec::new()); };
    let hooks = hooks_property.object_value().ok_or(INVALID)?;
    check_keys(&hooks)?;
    let mut events = BTreeMap::new();
    for property in hooks.properties() {
        let event = property.name().and_then(|name| name.decoded_value().ok()).ok_or(INVALID)?;
        events.insert(event, property.array_value().ok_or(INVALID)?);
    }

    let mut entries = Vec::new();
    for (event, groups) in events {
        for group in groups.elements() {
            let group_object = group.as_object().ok_or(INVALID)?;
            check_keys(&group_object)?;
            let matcher = group_object.get("matcher").and_then(|value| value.value())
                .and_then(|value| value.to_serde_value());
            let matcher = matcher.as_ref().map(|value| value.as_str().ok_or(INVALID))
                .transpose()?.unwrap_or_default();
            let inner = group_object.get("hooks").and_then(|value| value.array_value()).ok_or(INVALID)?;
            for node in inner.elements() {
                check_keys(&node.as_object().ok_or(INVALID)?)?;
                let native = node.to_serde_value().ok_or(INVALID)?;
                let Some(command) = native.get("command").and_then(Value::as_str).filter(|text| !text.trim().is_empty()) else {
                    continue;
                };
                let event_slug = event.to_ascii_lowercase().chars().map(|c| {
                    if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '-' }
                }).collect::<String>();
                let client = format.id();
                let name = if command.contains("paseo") {
                    format!("paseo-{client}-{event_slug}")
                } else {
                    format!("{client}-{event_slug}-{}", entries.len() + 1)
                };
                let display_client = match format { Format::Claude => "Claude", Format::Codex => "Codex" };
                entries.push(Entry {
                    definition: HookDefinition {
                        name,
                        display_name: format!("{display_client} {event} 钩子"),
                        description: format!("原生 {display_client} {event} 事件钩子"),
                        event: event.clone(),
                        matcher: matcher.into(),
                        command: command.into(),
                        command_windows: match format {
                            Format::Claude => None,
                            Format::Codex => native.get("commandWindows").and_then(Value::as_str).map(str::to_owned),
                        },
                        hook_type: native.get("type").and_then(Value::as_str).unwrap_or("command").into(),
                        timeout: native.get("timeout").and_then(Value::as_u64).and_then(|n| u32::try_from(n).ok()).unwrap_or(10),
                        enabled: true,
                        created_at: String::new(),
                        updated_at: String::new(),
                    },
                    node,
                    group: group.clone(),
                });
            }
        }
    }
    Ok(entries)
}

pub(super) fn list(content: &str, format: Format) -> Result<Vec<HookDefinition>, String> {
    Ok(entries(&parse(content)?, format)?.into_iter().map(|entry| entry.definition).collect())
}

fn set(object: &CstObject, key: &str, value: Option<CstInputValue>, unchanged: bool) {
    if unchanged { return; }
    match (object.get(key), value) {
        (Some(property), Some(value)) => property.set_value(value),
        (Some(property), None) => property.remove(),
        (None, Some(value)) => { object.append(key, value); }
        (None, None) => {}
    }
}

pub(super) fn project(content: Option<&str>, format: Format, definition: &HookDefinition) -> Result<String, String> {
    let document = parse(content.unwrap_or("{}"))?;
    let mut matches = entries(&document, format)?.into_iter().filter(|entry|
        entry.definition.event == definition.event && entry.definition.matcher == definition.matcher
            && entry.definition.command == definition.command);
    if let Some(entry) = matches.next() {
        if matches.next().is_some() {
            return Err("ambiguous_observation: more than one native hook matches the event, matcher and command".into());
        }
        let hook = entry.node.as_object().ok_or(INVALID)?;
        set(&hook, "type", Some(CstInputValue::String(definition.hook_type.clone())), entry.definition.hook_type == definition.hook_type);
        set(&hook, "timeout", Some(CstInputValue::Number(definition.timeout.to_string())), entry.definition.timeout == definition.timeout);
        if matches!(format, Format::Codex) {
            set(&hook, "commandWindows", definition.command_windows.clone().map(CstInputValue::String), entry.definition.command_windows == definition.command_windows);
        }
    } else {
        let root = document.object_value().ok_or(INVALID)?;
        let hooks = root.object_value_or_create("hooks").ok_or(INVALID)?;
        let event = hooks.array_value_or_create(&definition.event).ok_or(INVALID)?;
        let mut hook = vec![
            ("type".into(), CstInputValue::String(definition.hook_type.clone())),
            ("command".into(), CstInputValue::String(definition.command.clone())),
            ("timeout".into(), CstInputValue::Number(definition.timeout.to_string())),
        ];
        if let (Format::Codex, Some(command)) = (format, &definition.command_windows) {
            hook.push(("commandWindows".into(), CstInputValue::String(command.clone())));
        }
        event.append(CstInputValue::Object(vec![
            ("matcher".into(), CstInputValue::String(definition.matcher.clone())),
            ("hooks".into(), CstInputValue::Array(vec![CstInputValue::Object(hook)])),
        ]));
    }
    Ok(document.to_string())
}

pub(super) fn remove(content: &str, format: Format, matches: impl Fn(&HookDefinition) -> bool) -> Result<String, String> {
    let document = parse(content)?;
    let mut matches = entries(&document, format)?.into_iter().filter(|entry| matches(&entry.definition));
    let Some(entry) = matches.next() else { return Ok(content.into()); };
    if matches.next().is_some() {
        return Err("ambiguous_observation: more than one native hook matches the requested ID".into());
    }
    let group = entry.group.as_object().ok_or(INVALID)?;
    let inner = group.get("hooks").and_then(|value| value.array_value()).ok_or(INVALID)?;
    let only_known_fields = group.properties().iter().all(|property| {
        property.name().and_then(|name| name.decoded_value().ok())
            .is_some_and(|name| matches!(name.as_str(), "hooks" | "matcher"))
    });
    if inner.elements().len() == 1 && only_known_fields {
        entry.group.remove();
    } else {
        entry.node.remove();
    }
    Ok(document.to_string())
}
