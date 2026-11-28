use super::blocking_command;
use arca_core::application::models::{
    self as core_models, ApiKeyDelivery, CredentialStoreConfig, ModelAgentView, ModelApplyResult,
    ModelProfileView, ModelProviderInstanceView, ModelProviderView, ProviderModelSummary,
};

#[tauri::command]
pub async fn export_model_curl(profile_id: String, include_api_key: bool) -> Result<String, String> {
    blocking_command(move || core_models::export_curl(&profile_id, include_api_key)).await?
}

#[tauri::command]
pub async fn list_model_profiles() -> Result<Vec<ModelProfileView>, String> {
    // Profile enumeration may wait for the workspace gate.
    tauri::async_runtime::spawn_blocking(core_models::list_profiles)
        .await
        .map_err(|_| "model_profiles_worker_failed: Background profile query failed".to_owned())
}

#[tauri::command]
pub fn list_model_providers() -> &'static [ModelProviderView] {
    core_models::list_providers()
}

#[tauri::command]
pub async fn list_model_provider_instances() -> Result<Vec<ModelProviderInstanceView>, String> {
    blocking_command(core_models::list_provider_instances).await
}

#[tauri::command]
pub async fn discover_provider_models(
    provider_id: String,
) -> Result<Vec<ProviderModelSummary>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        core_models::discover_provider_models(&provider_id)
    })
    .await
    .map_err(|_| "model_discovery_worker_failed: Background model discovery failed".to_owned())?
}

#[tauri::command]
pub async fn reveal_model_provider_credential(provider_id: String) -> Result<String, String> {
    blocking_command(move || core_models::reveal_provider_credential(&provider_id)).await?
}

#[tauri::command]
pub fn infer_model_provider(base_url: String) -> String {
    core_models::infer_provider(&base_url)
}

#[tauri::command]
pub async fn list_credential_stores() -> Result<Vec<CredentialStoreConfig>, String> {
    blocking_command(core_models::list_credential_stores).await?
}

#[tauri::command]
pub async fn save_credential_store(store: CredentialStoreConfig) -> Result<(), String> {
    blocking_command(move || core_models::save_credential_store(store)).await?
}

#[tauri::command]
pub async fn check_credential_store(store_id: String) -> Result<(), String> {
    blocking_command(move || core_models::check_credential_store(&store_id)).await?
}

#[tauri::command]
pub async fn delete_credential_store(store_id: String) -> Result<(), String> {
    blocking_command(move || core_models::delete_credential_store(&store_id)).await?
}

#[tauri::command]
pub async fn list_model_agents() -> Result<Vec<ModelAgentView>, String> {
    tauri::async_runtime::spawn_blocking(core_models::list_agent_capabilities)
        .await
        .map_err(|_| "model_agents_worker_failed: Background capability query failed".to_owned())?
}

#[tauri::command]
pub async fn set_model_credential_delivery(
    agent_id: String,
    profile_id: String,
    delivery: ApiKeyDelivery,
    confirm_plaintext: bool,
) -> Result<ModelApplyResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        core_models::set_credential_delivery(
            &agent_id,
            &profile_id,
            delivery,
            confirm_plaintext,
        )
    })
    .await
    .map_err(|_| "model_credential_worker_failed: credential delivery worker failed".to_owned())?
}

#[tauri::command]
pub async fn set_agent_credential_delivery(
    agent_id: String,
    delivery: ApiKeyDelivery,
    confirm_plaintext: bool,
) -> Result<ModelApplyResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        core_models::set_agent_credential_delivery(
            &agent_id,
            delivery,
            confirm_plaintext,
        )
    })
    .await
    .map_err(|_| "model_credential_worker_failed: credential delivery worker failed".to_owned())?
}
