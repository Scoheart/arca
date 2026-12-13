//! Lossless reader and writer of the native startup selection field.

use std::path::Path;

use jsonc_parser::cst::{CstInputValue, CstObject, CstRootNode};
use jsonc_parser::ParseOptions;
use serde_json::Value;
use toml_edit::{DocumentMut as Document, Item, Table};

use super::super::native_assets::TextFile;

const INVALID: &str = "invalid_startup_agent_config: the native selection field is malformed or ambiguous";

fn jsonc(content: &str, key: &str) -> Result<(CstRootNode, CstObject), String> {
    let root = CstRootNode::parse(content, &ParseOptions::default()).map_err(|_| INVALID.to_string())?;
    let object = root.object_value().ok_or(INVALID)?;
    let count = object.properties().iter().filter(|property| {
        property.name().and_then(|name| name.decoded_value().ok()).is_some_and(|name| name == key)
    }).count();
    if count > 1 {
        return Err(INVALID.into());
    }
    Ok((root, object))
}

fn json_selection(object: &CstObject, key: &str) -> Result<Option<String>, String> {
    let Some(property) = object.get(key) else { return Ok(None); };
    match property.value().and_then(|node| node.to_serde_value()) {
        Some(Value::String(value)) => Ok((!value.trim().is_empty()).then_some(value)),
        _ => Err(INVALID.into()),
    }
}

fn toml_selection(document: &Document, key: &str) -> Result<Option<String>, String> {
    let field = if key == "agent.name" {
        document.get("agent").map(|item| item.as_table_like().ok_or(INVALID))
            .transpose()?.and_then(|table| table.get("name"))
    } else {
        document.get(key)
    };
    let selection = field.map(|item| item.as_str().ok_or(INVALID)).transpose()?;
    Ok(selection.filter(|value| !value.trim().is_empty()).map(str::to_owned))
}

pub fn read_native_startup_agent(path: &Path, format: &str, key: &str) -> Result<Option<String>, String> {
    let file = TextFile::read(path)?;
    let Some(content) = file.content()? else { return Ok(None); };
    match format {
        "json" | "jsonc" => {
            let (_, object) = jsonc(content, key)?;
            json_selection(&object, key)
        }
        "toml" => {
            let document: Document = content.parse().map_err(|_| INVALID.to_string())?;
            toml_selection(&document, key)
        }
        _ => Err(INVALID.into()),
    }
}

pub fn write_native_startup_agent(
    path: &Path,
    format: &str,
    key: &str,
    selection: Option<&str>,
) -> Result<(), String> {
    let file = TextFile::read(path)?;
    let before = file.content()?;
    let after = match format {
        "json" | "jsonc" => {
            let (root, object) = jsonc(before.unwrap_or("{}"), key)?;
            if json_selection(&object, key)?.as_deref() == selection {
                return Ok(());
            }
            match (object.get(key), selection) {
                (Some(property), Some(name)) => property.set_value(CstInputValue::String(name.into())),
                (None, Some(name)) => { object.append(key, CstInputValue::String(name.into())); }
                (Some(property), None) => property.remove(),
                (None, None) => {}
            }
            root.to_string()
        }
        "toml" => {
            let mut document: Document = before.unwrap_or_default().parse().map_err(|_| INVALID.to_string())?;
            if toml_selection(&document, key)?.as_deref() == selection {
                return Ok(());
            }
            let (table, field) = if key == "agent.name" {
                if !document.contains_key("agent") {
                    document["agent"] = Item::Table(Table::new());
                }
                (document["agent"].as_table_like_mut().ok_or(INVALID)?, "name")
            } else {
                (document.as_table_mut() as &mut dyn toml_edit::TableLike, key)
            };
            match selection {
                Some(name) => { table.insert(field, toml_edit::value(name)); }
                None => { table.remove(field); }
            }
            document.to_string()
        }
        _ => return Err(INVALID.into()),
    };
    file.write_native(&after)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use crate::testenv::TestHome;

    #[test]
    fn test_jsonc_lossless_default_agent() {
        let _home = TestHome::new("startup-agent-jsonc-editor");
        let temp_dir = std::env::temp_dir().join(format!("arca-test-jsonc-{}", uuid::Uuid::new_v4()));
        let config_file = temp_dir.join("opencode.jsonc");
        fs::create_dir_all(&temp_dir).unwrap();

        let initial = r#"{
  // Main settings comment
  "mcp": {
    "git": { "command": "git" }
  },
  "default_agent": "build"
}
"#;
        fs::write(&config_file, initial).unwrap();

        // 1. Read
        let read = read_native_startup_agent(&config_file, "jsonc", "default_agent").unwrap();
        assert_eq!(read, Some("build".to_string()));

        // 2. Update to plan
        write_native_startup_agent(&config_file, "jsonc", "default_agent", Some("plan")).unwrap();
        let updated = read_native_startup_agent(&config_file, "jsonc", "default_agent").unwrap();
        assert_eq!(updated, Some("plan".to_string()));

        let text = fs::read_to_string(&config_file).unwrap();
        assert!(text.contains("// Main settings comment"), "Preserves comment");
        assert!(text.contains("\"git\""), "Preserves MCP settings");

        // 3. Reset (remove default_agent)
        write_native_startup_agent(&config_file, "jsonc", "default_agent", None).unwrap();
        let reset = read_native_startup_agent(&config_file, "jsonc", "default_agent").unwrap();
        assert_eq!(reset, None);

        let final_text = fs::read_to_string(&config_file).unwrap();
        assert!(final_text.contains("// Main settings comment"));
        assert!(!final_text.contains("default_agent"));

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn test_toml_lossless_grok_agent() {
        let _home = TestHome::new("startup-agent-toml-editor");
        let temp_dir = std::env::temp_dir().join(format!("arca-test-toml-{}", uuid::Uuid::new_v4()));
        let config_file = temp_dir.join("config.toml");
        fs::create_dir_all(&temp_dir).unwrap();

        let initial = r#"# Grok config
[model]
name = "grok-beta"

[agent]
name = "grok-build"
"#;
        fs::write(&config_file, initial).unwrap();

        // 1. Read
        let read = read_native_startup_agent(&config_file, "toml", "agent.name").unwrap();
        assert_eq!(read, Some("grok-build".to_string()));

        // 2. Update to architect
        write_native_startup_agent(&config_file, "toml", "agent.name", Some("architect")).unwrap();
        let updated = read_native_startup_agent(&config_file, "toml", "agent.name").unwrap();
        assert_eq!(updated, Some("architect".to_string()));

        let text = fs::read_to_string(&config_file).unwrap();
        assert!(text.contains("# Grok config"));
        assert!(text.contains("grok-beta"));
        assert!(text.contains("architect"));

        // 3. Reset
        write_native_startup_agent(&config_file, "toml", "agent.name", None).unwrap();
        let reset = read_native_startup_agent(&config_file, "toml", "agent.name").unwrap();
        assert_eq!(reset, None);

        let _ = fs::remove_dir_all(&temp_dir);
    }
}
