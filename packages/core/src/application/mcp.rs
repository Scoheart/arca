//! MCP-specific asset capabilities behind the shared application boundary.

pub use crate::domain::mcp::{McpConfigurationView, McpInspectionRequest, McpInspectionSource};

/// Read a single MCP independently of ownership, model credentials and recovery.
pub fn inspect_configuration(request: McpInspectionRequest) -> crate::domain::error::CoreResult<McpConfigurationView> {
    crate::resources::mcp::inspection::inspect(request)
}

pub mod catalog {
    pub use crate::domain::mcp::McpCatalogCategory;
    pub use crate::resources::mcp::registry::{CatalogItem, RegistrySnapshot};

    pub fn read_registry_snapshot() -> RegistrySnapshot {
        super::super::gate::read(crate::resources::mcp::registry::read_registry_snapshot)
    }

    pub fn read_registry() -> Vec<crate::domain::types::RegistryEntry> {
        super::super::gate::read(crate::resources::mcp::registry::read_registry)
    }

    pub fn read_registry_all() -> Vec<CatalogItem> {
        super::super::gate::read(crate::resources::mcp::registry::read_registry_all)
    }

    pub fn user_override_keys() -> Vec<String> {
        super::super::gate::read(crate::resources::mcp::registry::user_override_keys)
    }
}

pub mod operations {
    use std::collections::BTreeSet;

    use serde::Serialize;

    use super::super::assets::{
        self, AssetCommitRequest, AssetRef, CentralAssetDraft, PlanUpdateCentralAssetRequest,
    };
    use crate::domain::error::{CoreError, CoreResult};

    pub use crate::resources::mcp::effective::effective_config;
    pub use crate::resources::mcp::ops::{InstalledMcp, ResyncOutcome};

    pub fn export_effective() -> Result<String, String> {
        super::super::gate::read(crate::resources::mcp::ops::export_effective)
    }

    pub fn parse_pasted_entries(
        text: &str,
    ) -> Result<Vec<crate::domain::types::RegistryEntry>, String> {
        crate::resources::mcp::ops::parse_pasted_entries(text)
    }

    #[derive(Serialize)]
    pub struct PastedMcpSummary {
        pub name: String,
        pub transport: &'static str,
    }

    pub fn preview_pasted_config(text: &str) -> CoreResult<Vec<PastedMcpSummary>> {
        Ok(parse_import(text)?.into_iter().map(|entry| {
            let transport = entry.transport();
            PastedMcpSummary { name: entry.name, transport }
        }).collect())
    }

    /// Import each entry by its current central identity and converge its own
    /// consumers. Earlier entries are already saved if a later target fails.
    pub fn import_pasted_config(text: &str) -> CoreResult<Vec<String>> {
        let entries = parse_import(text)?;
        let mut known_keys: BTreeSet<_> = super::catalog::read_registry().iter().map(|entry| entry.key()).collect();
        let mut names = Vec::new();
        let total = entries.len();
        for (index, entry) in entries.into_iter().enumerate() {
            let key = entry.key();
            let existing_key = known_keys.contains(&key).then(|| key.clone());
            let plan = assets::plan_update_central_asset(PlanUpdateCentralAssetRequest {
                draft: CentralAssetDraft::Mcp { existing_key, entry: Box::new(entry) },
            }).map_err(|error| import_progress(import_error(error, "asset_operation_failed"), names.len(), total - index))?;
            if !plan.can_commit {
                let _ = assets::cancel_asset_operation(&plan.operation_id);
                return Err(import_progress(CoreError::new(
                    "asset_operation_blocked",
                    "粘贴导入与当前资产状态冲突；请先在资源界面收敛对应消费关系",
                ), names.len(), total - index));
            }
            let saved_names = plan.central_changes.iter().filter_map(|change| match &change.asset {
                AssetRef::Mcp { key } => key.rsplit_once("::").map(|(name, _)| name.to_string()),
                _ => None,
            }).collect::<Vec<_>>();
            if let Err(error) = assets::commit_mcp_import(AssetCommitRequest {
                operation_id: plan.operation_id,
                candidate_hash: plan.candidate_hash,
            }) {
                let error = import_error(error, "asset_operation_failed");
                let central_saved = error.code == "target_convergence_failed";
                let saved_count = names.len() + if central_saved { saved_names.len() } else { 0 };
                return Err(import_progress(error, saved_count, total - index - usize::from(central_saved)));
            }
            names.extend(saved_names);
            known_keys.insert(key);
        }
        names.sort();
        names.dedup();
        Ok(names)
    }

    fn parse_import(text: &str) -> CoreResult<Vec<crate::domain::types::RegistryEntry>> {
        parse_pasted_entries(text).map_err(|error| import_error(error, "invalid_config"))
    }

    fn import_error(error: String, fallback: &str) -> CoreError {
        let (code, message) = error.split_once(':').filter(|(code, _)| {
            !code.is_empty() && code.bytes().all(|byte| byte.is_ascii_lowercase() || byte == b'_')
        }).unwrap_or((fallback, &error));
        CoreError::new(code, message.trim())
    }

    fn import_progress(error: CoreError, saved: usize, remaining: usize) -> CoreError {
        if saved == 0 && error.code != "target_convergence_failed" {
            return error;
        }
        error.with_detail("central_saved", true)
            .with_detail("saved_count", saved)
            .with_detail("remaining_count", remaining)
    }

    pub fn resolve_entry(
        server_name: &str,
        transport: &str,
    ) -> Result<crate::domain::types::RegistryEntry, String> {
        super::super::gate::read(|| {
            crate::resources::mcp::ops::resolve_entry(server_name, transport)
        })
    }

    pub fn scan_installed(project_dir: Option<&str>) -> Vec<InstalledMcp> {
        super::super::gate::read(|| crate::resources::mcp::ops::scan_installed(project_dir))
    }

    pub fn target_file(
        agent: &crate::domain::types::AgentDefinition,
        scope: &str,
        project_dir: Option<&str>,
    ) -> Option<std::path::PathBuf> {
        crate::resources::mcp::ops::target_file(agent, scope, project_dir)
    }
}

pub mod scanning {
    pub use crate::resources::mcp::scanner::ScannedMcp;

    pub fn scan_agents(
        agents: &std::collections::BTreeMap<String, crate::domain::types::AgentDefinition>,
        project_dir: Option<&std::path::Path>,
        include_disabled: bool,
    ) -> Vec<ScannedMcp> {
        super::super::gate::read(|| {
            crate::resources::mcp::scanner::scan_agents(agents, project_dir, include_disabled)
        })
    }
}

pub mod sources {
    use crate::application::gate::CapabilityDomain;
    pub use crate::resources::mcp::sources::SourceView;

    pub fn list_views() -> Vec<SourceView> {
        super::super::gate::read(crate::resources::mcp::sources::list_views)
    }

    pub fn subscribe(url: String, name: Option<String>) -> Result<SourceView, String> {
        // Check readiness briefly; never hold the application gate during HTTP.
        super::super::gate::write_for(CapabilityDomain::Mcp, || Ok::<(), String>(()))?;
        let prepared = crate::resources::mcp::sources::probe_subscription(url, name)?;
        super::super::gate::write_for(CapabilityDomain::Mcp, || {
            crate::resources::mcp::sources::commit_subscription(prepared)
        })
    }

    pub fn add_local(path: String, name: Option<String>) -> Result<SourceView, String> {
        super::super::gate::write_for(CapabilityDomain::Mcp, || {
            crate::resources::mcp::sources::add_local(path, name)
        })
    }

    pub fn add_official() -> Result<SourceView, String> {
        super::super::gate::write_for(
            CapabilityDomain::Mcp,
            crate::resources::mcp::sources::add_official,
        )
    }

    pub fn refresh(id: String) -> Result<SourceView, String> {
        let prepared = super::super::gate::write_for(CapabilityDomain::Mcp, || {
            crate::resources::mcp::sources::prepare_refresh(id)
        })?;
        let probed = crate::resources::mcp::sources::probe_refresh(prepared);
        super::super::gate::write_for(CapabilityDomain::Mcp, || {
            crate::resources::mcp::sources::reconcile_refresh(probed)
        })
    }

    pub fn set_enabled(id: String, enabled: bool) -> Result<(), String> {
        super::super::gate::write_for(CapabilityDomain::Mcp, || {
            crate::resources::mcp::sources::set_enabled(id, enabled)
        })
    }

    pub fn remove(id: String) -> Result<(), String> {
        super::super::gate::write_for(CapabilityDomain::Mcp, || {
            crate::resources::mcp::sources::remove(id)
        })
    }
}

pub use crate::domain::types::{
    transport_of, HttpConfig, McpConfig, RegistryConfig, RegistryEntry, RegistryOrigin, SourceDef,
    StdioConfig,
};
