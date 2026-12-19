//! Desktop adapter for the Core local gateway client.
#[tauri::command]
pub async fn agent_gateway(op: String, host: Option<String>) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        arca_core::application::agent_gateway::request(&op, host.as_deref())
    })
    .await
    .map_err(|_| "Agent Gateway 暂时不可用。".to_owned())?
}
