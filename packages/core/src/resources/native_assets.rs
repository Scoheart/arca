//! File operations shared by Hooks, Subagents, and Startup Agents.

use std::fs;
use std::io::ErrorKind;
use std::path::{Component, Path, PathBuf};

use serde::de::DeserializeOwned;
use sha2::{Digest, Sha256};

use crate::domain::types::AgentDefinition;
use crate::safe_write::{self, AnchoredPathState, ParentDirectorySnapshot};

pub(super) fn validate_name(name: &str) -> Result<(), String> {
    if name.is_empty()
        || !name.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
    {
        return Err("invalid_asset_id: use an exact asset ID with letters, digits, hyphens or underscores".into());
    }
    Ok(())
}

pub(super) fn agent(id: &str) -> Result<AgentDefinition, String> {
    let settings = crate::settings::load_settings_strict()
        .map_err(|_| "invalid_arca_settings: shared Agent settings cannot be read")?;
    crate::agents::load_agents_from_settings(&settings)
        .remove(id)
        .ok_or_else(|| "unknown_agent: no Agent has that exact ID".into())
}

pub(super) fn global_path(path: &str) -> Result<PathBuf, String> {
    let path = super::mcp::scanner::expand_tilde(path);
    if !path.is_absolute() || path.components().any(|part| matches!(part, Component::ParentDir | Component::CurDir)) {
        return Err("asset_target_unsafe: the resource requires an absolute global target".into());
    }
    #[cfg(debug_assertions)]
    if crate::brand::env_os("ARCA_TEST_PROBE_ROOT").is_some()
        && !std::env::var_os("HOME").is_some_and(|home| path.starts_with(home))
    {
        return Err("asset_target_unsafe: the global target is outside the isolated home".into());
    }
    Ok(path)
}

pub(super) fn asset_paths(directory: &Path, extension: &str) -> Result<Vec<PathBuf>, String> {
    match fs::symlink_metadata(directory) {
        Ok(metadata) if metadata.is_dir() => {}
        Ok(_) => return Err("asset_target_unsafe: the resource directory is not a regular directory".into()),
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(error.to_string()),
    }
    let mut files = Vec::new();
    for entry in fs::read_dir(directory).map_err(|error| error.to_string())? {
        let entry = entry.map_err(|error| error.to_string())?;
        let path = entry.path();
        if path.extension().and_then(|value| value.to_str()) == Some(extension)
            && entry.file_type().map_err(|error| error.to_string())?.is_file()
        {
            files.push(path);
        }
    }
    files.sort();
    Ok(files)
}

pub(super) fn list_central<T: DeserializeOwned>(
    directory: &Path,
    name_of: fn(&T) -> &str,
) -> Result<Vec<T>, String> {
    let mut definitions = Vec::new();
    for file in asset_paths(directory, "json")? {
        let Some(name) = file.file_stem().and_then(|value| value.to_str()) else {
            continue;
        };
        if let Ok(Some(definition)) = central_definition(&file, name, name_of) {
            definitions.push(definition);
        }
    }
    Ok(definitions)
}

pub(super) fn central_definition<T: DeserializeOwned>(
    path: &Path,
    name: &str,
    name_of: fn(&T) -> &str,
) -> Result<Option<T>, String> {
    validate_name(name)?;
    TextFile::read(path)?.definition(name, name_of)
}

pub(super) struct TextFile<'a> {
    path: &'a Path,
    parent: ParentDirectorySnapshot,
    state: AnchoredPathState,
}

impl<'a> TextFile<'a> {
    pub(super) fn read_exact(path: &'a Path) -> Result<Self, String> {
        let file = Self::read(path)?;
        if matches!(file.state, AnchoredPathState::File { .. }) {
            let parent = path.parent().ok_or("asset_target_unsafe: the resource has no parent")?;
            let expected = path.file_name().ok_or("asset_target_unsafe: the resource has no filename")?;
            let mut found = false;
            for entry in fs::read_dir(parent).map_err(|error| error.to_string())? {
                if entry.map_err(|error| error.to_string())?.file_name() == expected {
                    found = true;
                    break;
                }
            }
            if !found {
                return Err("asset_identity_conflict: the resource filename differs from the exact ID".into());
            }
        }
        Ok(file)
    }

    pub(super) fn read(path: &'a Path) -> Result<Self, String> {
        let parent = safe_write::capture_parent_directory(path)?;
        let state = safe_write::read_path_state_anchored(path, &parent)?;
        match state {
            AnchoredPathState::Missing | AnchoredPathState::File { .. } => Ok(Self { path, parent, state }),
            _ => Err("asset_target_unsafe: the resource file is not a regular file".into()),
        }
    }

    pub(super) fn content(&self) -> Result<Option<&str>, String> {
        match &self.state {
            AnchoredPathState::File { bytes, .. } => std::str::from_utf8(bytes)
                .map(Some)
                .map_err(|_| "invalid_asset_file: the resource file must be UTF-8".into()),
            _ => Ok(None),
        }
    }

    pub(super) fn definition<T: DeserializeOwned>(
        &self,
        name: &str,
        name_of: fn(&T) -> &str,
    ) -> Result<Option<T>, String> {
        self.content()?.map(|text| {
            let definition = serde_json::from_str(text)
                .map_err(|_| "invalid_asset_file: cannot read the central asset definition".to_string())?;
            if name_of(&definition) != name {
                return Err("asset_identity_conflict: the file's stored identity does not match the requested ID".into());
            }
            Ok(definition)
        }).transpose()
    }

    pub(super) fn write_central(&self, content: &str) -> Result<(), String> {
        let before = self.content()?;
        if before == Some(content) {
            return Ok(());
        }
        if let Some(before) = before {
            self.back_up(before.as_bytes())?;
        }
        safe_write::write_private_if_unchanged(self.path, before, content)
    }

    pub(super) fn write_native(&self, content: &str) -> Result<(), String> {
        if self.content()? == Some(content) {
            return Ok(());
        }
        let expected = match &self.state {
            AnchoredPathState::File { bytes, mode, identity } => {
                self.back_up(bytes)?;
                Some((hex::encode(Sha256::digest(bytes)), *mode, *identity))
            }
            _ => None,
        };
        safe_write::write_bytes_if_hash_unchanged_in_parent(
            self.path,
            &self.parent,
            expected.as_ref().map(|(hash, mode, identity)| (hash.as_str(), *mode, *identity)),
            content.as_bytes(),
            Some(0o600),
        )
    }

    pub(super) fn remove(&self) -> Result<(), String> {
        let AnchoredPathState::File { bytes, mode, identity } = &self.state else {
            return Ok(());
        };
        self.back_up(bytes)?;
        safe_write::remove_bytes_if_hash_unchanged_in_parent(
            self.path, &self.parent, &hex::encode(Sha256::digest(bytes)), *mode, *identity,
        )
    }

    fn back_up(&self, bytes: &[u8]) -> Result<(), String> {
        // Keep the latest encrypted recovery copy per resource and path.
        let slot = format!("native-asset-{}", hex::encode(Sha256::digest(self.path.as_os_str().as_encoded_bytes())));
        super::model::persist_private_file_snapshot(&slot, self.path, bytes)
            .map(|_| ())
            .map_err(|_| "asset_backup_failed: cannot securely back up the global resource".into())
    }
}
