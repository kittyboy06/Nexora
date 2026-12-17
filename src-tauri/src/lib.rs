use std::path::PathBuf;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::{Emitter, Manager, State, WebviewUrl, WebviewWindowBuilder};
use tauri::ipc::Channel;
use tokio::sync::Mutex;

use nexora_agent::{
    AgentEvent, AgentRuntime, Conversation, McpRegistry, McpServerConfig, McpStdioClient,
    McpToolInfo, MemoryEntry, RagChunk, ResearchService, ScheduledTask, SkillManager,
    SkillMetadata, StoredMessage,
};
use nexora_core::{
    AppConfig, AppPaths, Database, EncryptedFileVault, OsDesktopVision, ScreenCapture, ScreenFrame,
    SecretVault, UiElement, UiTree,
};
use nexora_llm::{
    BackendStatus, LlamaSidecarConfig, LlamaSidecarSupervisor, LocalModelInfo,
    SidecarManifestEntry, SidecarVariant, available_variants_for_os, install_sidecar_variant,
    resolve_sidecar_binary, scan_gguf_models,
};

pub struct AppState {
    pub paths: AppPaths,
    pub config: std::sync::Mutex<AppConfig>,
    pub runtime: Arc<AgentRuntime>,
    pub llm: Arc<Mutex<LlamaSidecarSupervisor>>,
    pub vault: EncryptedFileVault,
    pub mcp_registry: McpRegistry,
}

#[derive(Serialize)]
struct SystemStatus {
    app_name: String,
    version: String,
    os: &'static str,
    arch: &'static str,
    data_dir: String,
    models_dir: String,
    workspace_dir: String,
}

#[tauri::command]
fn get_system_status(state: State<'_, AppState>) -> SystemStatus {
    let cfg = state.config.lock().expect("config mutex");
    SystemStatus {
        app_name: cfg.app_name.clone(),
        version: cfg.version.clone(),
        os: std::env::consts::OS,
        arch: std::env::consts::ARCH,
        data_dir: state.paths.data_dir.display().to_string(),
        models_dir: state.paths.models_dir.display().to_string(),
        workspace_dir: state.paths.workspace_dir.display().to_string(),
    }
}

#[derive(Serialize)]
struct SidecarInfo {
    binary_path: String,
    active_variant: Option<String>,
    available_variants: Vec<SidecarVariant>,
    status: BackendStatus,
}

#[derive(Clone, Serialize)]
struct DownloadProgressPayload {
    bytes_downloaded: u64,
    total_bytes: Option<u64>,
}

#[tauri::command]
async fn get_sidecar_info(state: State<'_, AppState>) -> Result<SidecarInfo, String> {
    let active_variant = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?
        .active_sidecar_variant
        .clone();
    let guard = state.llm.lock().await;
    let binary_path = resolve_sidecar_binary(&state.paths, active_variant.as_deref());
    Ok(SidecarInfo {
        binary_path: binary_path.display().to_string(),
        active_variant,
        available_variants: available_variants_for_os(std::env::consts::OS),
        status: guard.status(),
    })
}

#[tauri::command]
fn set_active_sidecar_variant(
    state: State<'_, AppState>,
    variant: Option<String>,
) -> Result<(), String> {
    let mut cfg = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?;
    cfg.active_sidecar_variant = variant;
    cfg.save(&state.paths).map_err(|e| e.to_string())
}

#[tauri::command]
async fn download_sidecar_variant(
    state: State<'_, AppState>,
    entry: SidecarManifestEntry,
    on_progress: Channel<DownloadProgressPayload>,
) -> Result<String, String> {
    let client = reqwest::Client::new();
    let path = install_sidecar_variant(&client, &state.paths, &entry, |p| {
        let _ = on_progress.send(DownloadProgressPayload {
            bytes_downloaded: p.bytes_downloaded,
            total_bytes: p.total_bytes,
        });
    })
    .await
    .map_err(|e| e.to_string())?;
    Ok(path.display().to_string())
}

#[tauri::command]
async fn start_model(state: State<'_, AppState>, model_path: String) -> Result<BackendStatus, String> {
    let active_variant = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?
        .active_sidecar_variant
        .clone();
    let binary_path = resolve_sidecar_binary(&state.paths, active_variant.as_deref());
    let mut guard = state.llm.lock().await;
    guard
        .reconfigure(binary_path, PathBuf::from(model_path))
        .map_err(|e| e.to_string())?;
    guard.start().await.map_err(|e| e.to_string())?;
    Ok(guard.status())
}

#[tauri::command]
async fn stop_sidecar(state: State<'_, AppState>) -> Result<BackendStatus, String> {
    let mut guard = state.llm.lock().await;
    guard.stop().map_err(|e| e.to_string())?;
    Ok(guard.status())
}

#[tauri::command]
async fn get_backend_status(state: State<'_, AppState>) -> Result<BackendStatus, String> {
    let guard = state.llm.lock().await;
    Ok(guard.status())
}

#[tauri::command]
fn list_models(state: State<'_, AppState>) -> Result<Vec<LocalModelInfo>, String> {
    scan_gguf_models(&state.paths.models_dir).map_err(|e| e.to_string())
}

#[tauri::command]
fn list_conversations(state: State<'_, AppState>) -> Result<Vec<Conversation>, String> {
    state
        .runtime
        .conversations
        .list_conversations()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn create_conversation(
    state: State<'_, AppState>,
    title: String,
    model_id: Option<String>,
) -> Result<Conversation, String> {
    state
        .runtime
        .conversations
        .create_conversation(&title, model_id.as_deref())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_messages(
    state: State<'_, AppState>,
    conversation_id: String,
) -> Result<Vec<StoredMessage>, String> {
    state
        .runtime
        .conversations
        .get_messages(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_conversation(state: State<'_, AppState>, conversation_id: String) -> Result<(), String> {
    state
        .runtime
        .conversations
        .delete_conversation(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn send_message(
    state: State<'_, AppState>,
    conversation_id: String,
    content: String,
    on_event: Channel<AgentEvent>,
) -> Result<String, String> {
    let llm_guard = state.llm.lock().await;
    state
        .runtime
        .run_chat_turn(&conversation_id, &content, &llm_guard, |ev| {
            let _ = on_event.send(ev);
        })
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn resolve_tool_approval(state: State<'_, AppState>, request_id: String, approved: bool) -> bool {
    state.runtime.resolve_tool_approval(&request_id, approved)
}

#[tauri::command]
fn cancel_run(state: State<'_, AppState>) {
    state.runtime.cancel_active_run();
}

#[tauri::command]
async fn fetch_research(url: String) -> Result<String, String> {
    ResearchService::new()
        .fetch_fenced(&url)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn capture_screen() -> Result<ScreenFrame, String> {
    OsDesktopVision
        .capture_primary()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn inspect_ui() -> Result<UiElement, String> {
    OsDesktopVision
        .inspect_focused_window()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn toggle_companion_window(app: tauri::AppHandle) -> Result<bool, String> {
    if let Some(win) = app.get_webview_window("companion") {
        let visible = win.is_visible().unwrap_or(false);
        if visible {
            win.hide().map_err(|e| e.to_string())?;
            return Ok(false);
        }
        win.show().map_err(|e| e.to_string())?;
        let _ = win.set_focus();
        return Ok(true);
    }

    WebviewWindowBuilder::new(
        &app,
        "companion",
        WebviewUrl::App("index.html?window=companion".into()),
    )
    .title("NEXORA Companion")
    .inner_size(420.0, 520.0)
    .always_on_top(true)
    .build()
    .map_err(|e| e.to_string())?;
    Ok(true)
}

#[tauri::command]
fn add_memory(
    state: State<'_, AppState>,
    namespace: String,
    content: String,
) -> Result<MemoryEntry, String> {
    state
        .runtime
        .memories
        .add_memory(&namespace, &content, None)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn search_memory(
    state: State<'_, AppState>,
    query: String,
    limit: Option<usize>,
) -> Result<Vec<MemoryEntry>, String> {
    state
        .runtime
        .memories
        .search_fts(&query, limit.unwrap_or(10))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn index_rag_text(
    state: State<'_, AppState>,
    source_path: String,
    text: String,
) -> Result<usize, String> {
    state
        .runtime
        .rag
        .index_document(&PathBuf::from(source_path), &text)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn query_rag(
    state: State<'_, AppState>,
    query: String,
    limit: Option<usize>,
) -> Result<Vec<RagChunk>, String> {
    state
        .runtime
        .rag
        .query(&query, limit.unwrap_or(10))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn list_skills(state: State<'_, AppState>) -> Result<Vec<SkillMetadata>, String> {
    let skills_dir = state.paths.data_dir.join("skills");
    SkillManager::new(skills_dir)
        .list_skills()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn render_skills_xml(state: State<'_, AppState>) -> Result<String, String> {
    let skills_dir = state.paths.data_dir.join("skills");
    let skills = SkillManager::new(skills_dir)
        .list_skills()
        .map_err(|e| e.to_string())?;
    Ok(SkillManager::render_xml_prompt(&skills))
}

#[tauri::command]
fn vault_list_keys(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    state.vault.list_keys().map_err(|e| e.to_string())
}

#[tauri::command]
fn vault_set_secret(state: State<'_, AppState>, key: String, value: String) -> Result<(), String> {
    state.vault.set_secret(&key, &value).map_err(|e| e.to_string())
}

#[tauri::command]
fn vault_delete_secret(state: State<'_, AppState>, key: String) -> Result<bool, String> {
    state.vault.delete_secret(&key).map_err(|e| e.to_string())
}

#[tauri::command]
fn list_mcp_servers(state: State<'_, AppState>) -> Result<Vec<McpServerConfig>, String> {
    state.mcp_registry.list().map_err(|e| e.to_string())
}

#[tauri::command]
fn add_mcp_server(
    state: State<'_, AppState>,
    server: McpServerConfig,
) -> Result<Vec<McpServerConfig>, String> {
    state.mcp_registry.upsert(server).map_err(|e| e.to_string())
}

#[tauri::command]
fn remove_mcp_server(
    state: State<'_, AppState>,
    name: String,
) -> Result<Vec<McpServerConfig>, String> {
    state.mcp_registry.remove(&name).map_err(|e| e.to_string())
}

#[tauri::command]
fn probe_mcp_tools(
    state: State<'_, AppState>,
    name: String,
) -> Result<Vec<McpToolInfo>, String> {
    let servers = state.mcp_registry.list().map_err(|e| e.to_string())?;
    let server = servers
        .into_iter()
        .find(|s| s.name == name)
        .ok_or_else(|| format!("MCP server not found: {name}"))?;

    let mut client = McpStdioClient::spawn(&server).map_err(|e| e.to_string())?;
    client.initialize().map_err(|e| e.to_string())?;
    client.list_tools().map_err(|e| e.to_string())
}

#[tauri::command]
fn list_scheduled_tasks(state: State<'_, AppState>) -> Result<Vec<ScheduledTask>, String> {
    state.runtime.scheduler.list_tasks().map_err(|e| e.to_string())
}

#[tauri::command]
fn create_scheduled_task(
    state: State<'_, AppState>,
    name: String,
    interval_secs: i64,
    prompt: String,
) -> Result<ScheduledTask, String> {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    state
        .runtime
        .scheduler
        .create_task(&name, interval_secs, &prompt, now)
        .map_err(|e| e.to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let paths = AppPaths::resolve().expect("failed to resolve NEXORA OS paths");
    let config = AppConfig::load_or_init(&paths).expect("failed to initialize NEXORA config");
    let db = Database::open(&paths.db_path).expect("failed to open NEXORA SQLite database");

    let sidecar_cfg = LlamaSidecarConfig {
        port: config.llama_server_port,
        ..LlamaSidecarConfig::default()
    };

    let vault_path = paths.data_dir.join("vault.enc");
    let vault_pass = std::env::var("NEXORA_VAULT_KEY")
        .unwrap_or_else(|_| format!("nexora-local-{}", std::env::consts::OS));
    let mcp_registry = McpRegistry::new(&paths.data_dir);

    let state = AppState {
        paths,
        config: std::sync::Mutex::new(config.clone()),
        runtime: Arc::new(AgentRuntime::new(config, db)),
        llm: Arc::new(Mutex::new(LlamaSidecarSupervisor::new(sidecar_cfg))),
        vault: EncryptedFileVault::new(vault_path, vault_pass),
        mcp_registry,
    };

    let runtime_for_sched = Arc::clone(&state.runtime);

    tauri::Builder::default()
        .manage(state)
        .setup(move |app| {
            let handle = app.handle().clone();
            let runtime = Arc::clone(&runtime_for_sched);
            tauri::async_runtime::spawn(async move {
                let mut interval = tokio::time::interval(std::time::Duration::from_secs(30));
                loop {
                    interval.tick().await;
                    let now = SystemTime::now()
                        .duration_since(UNIX_EPOCH)
                        .map(|d| d.as_secs() as i64)
                        .unwrap_or(0);
                    if let Ok(due) = runtime.scheduler.acquire_due_tasks("desktop-scheduler", now) {
                        for task in due {
                            let _ = handle.emit("scheduler:due", &task);
                        }
                    }
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_system_status,
            get_backend_status,
            get_sidecar_info,
            set_active_sidecar_variant,
            download_sidecar_variant,
            start_model,
            stop_sidecar,
            list_models,
            list_conversations,
            create_conversation,
            get_messages,
            delete_conversation,
            send_message,
            resolve_tool_approval,
            cancel_run,
            fetch_research,
            capture_screen,
            inspect_ui,
            toggle_companion_window,
            add_memory,
            search_memory,
            index_rag_text,
            query_rag,
            list_skills,
            render_skills_xml,
            vault_list_keys,
            vault_set_secret,
            vault_delete_secret,
            list_mcp_servers,
            add_mcp_server,
            remove_mcp_server,
            probe_mcp_tools,
            list_scheduled_tasks,
            create_scheduled_task,
        ])
        .run(tauri::generate_context!())
        .expect("error while running NEXORA Tauri application");
}
