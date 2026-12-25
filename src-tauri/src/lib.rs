use std::path::PathBuf;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::menu::{MenuBuilder, MenuItemBuilder};
use tauri::tray::TrayIconBuilder;
use tauri::{Emitter, Manager, State, WebviewUrl, WebviewWindowBuilder};
use tauri::ipc::Channel;
use tokio::sync::Mutex;

use nexora_agent::{
    AgentEvent, AgentRuntime, CalendarEvent, Conversation, EmailConfig, EmailMessage, EmailService,
    FilesystemTool, McpClientSession, McpRegistry, McpServerConfig, McpToolInfo, MemoryEntry,
    NoteEntry, RagChunk, ResearchService, ScheduledTask, SkillManager, SkillMetadata,
    StoredMessage, TaskRecord, TaskStepRecord, ToolDescriptor, ToolLedgerEntry, ToolRegistry,
};
use nexora_core::{
    AppConfig, AppLifecycle, AppPaths, Database, EncryptedFileVault, OsDesktopAutonomy,
    OsDesktopVision, ScreenCapture, ScreenFrame, SecretVault, UiElement, UiTree, append_app_log,
    clear_app_logs, read_recent_logs, scrub_secrets,
};
use nexora_llm::{
    BackendStatus, GgufMetadata, HfModelSummary, LlamaSidecarConfig, LlamaSidecarSupervisor,
    LocalModelInfo, SidecarManifestEntry, SidecarVariant, VoiceStatus, available_variants_for_os,
    ensure_sidecar_installed, hf_resolve_url, install_sidecar_variant, read_gguf_metadata,
    resolve_sidecar_binary, resolve_voice_status, scan_gguf_models, search_hf_gguf,
    select_compute_strategy, synthesize_wav_offline, transcribe_wav_offline,
};

pub struct AppState {
    pub paths: AppPaths,
    pub db: Database,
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
    active_model_path: Option<String>,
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
        active_model_path: guard
            .active_model_path()
            .map(|p| p.display().to_string()),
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
    {
        let guard = state.llm.lock().await;
        guard.set_status(
            BackendStatus::DownloadingSidecar,
            "Checking / downloading llama-server...",
        );
    }
    let client = reqwest::Client::new();
    let binary_path = match ensure_sidecar_installed(&client, &state.paths, active_variant.as_deref()).await {
        Ok(p) => p,
        Err(e) => {
            let reason = e.to_string();
            let guard = state.llm.lock().await;
            guard.set_status(
                BackendStatus::Degraded {
                    reason: reason.clone(),
                },
                &format!("Error: {reason}"),
            );
            return Err(reason);
        }
    };
    let _ = append_app_log(
        &state.paths.logs_dir,
        "INFO",
        &format!("Loading model '{model_path}' using {}", binary_path.display()),
    );
    let mut guard = state.llm.lock().await;
    guard
        .reconfigure(binary_path, PathBuf::from(model_path))
        .map_err(|e| e.to_string())?;
    guard.start_background().map_err(|e| e.to_string())?;
    Ok(guard.status())
}

#[tauri::command]
async fn get_backend_logs(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let guard = state.llm.lock().await;
    Ok(guard.status_logs())
}

#[tauri::command]
async fn stop_sidecar(state: State<'_, AppState>) -> Result<BackendStatus, String> {
    let mut guard = state.llm.lock().await;
    guard.stop().map_err(|e| e.to_string())?;
    Ok(guard.status())
}

#[tauri::command]
async fn get_backend_status(state: State<'_, AppState>) -> Result<BackendStatus, String> {
    let status = {
        let guard = state.llm.lock().await;
        guard.status()
    };
    if status == BackendStatus::Stopped {
        let port = state
            .config
            .lock()
            .map(|c| c.llama_server_port)
            .unwrap_or(8081);
        let url = format!("http://127.0.0.1:{port}/health");
        if let Ok(client) = reqwest::Client::builder()
            .timeout(std::time::Duration::from_millis(400))
            .build()
            && let Ok(resp) = client.get(&url).send().await
            && resp.status().is_success()
        {
            return Ok(BackendStatus::Ready { port });
        }
    }
    Ok(status)
}

#[tauri::command]
fn list_models(state: State<'_, AppState>) -> Result<Vec<LocalModelInfo>, String> {
    let models_dir = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?
        .models_dir
        .clone();
    scan_gguf_models(&models_dir).map_err(|e| e.to_string())
}

#[tauri::command]
fn get_models_dir(state: State<'_, AppState>) -> Result<String, String> {
    let cfg = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?;
    Ok(cfg.models_dir.display().to_string())
}

#[tauri::command]
fn set_models_dir(
    state: State<'_, AppState>,
    models_dir: String,
) -> Result<Vec<LocalModelInfo>, String> {
    let path = PathBuf::from(models_dir.trim());
    if !path.exists() {
        return Err(format!("Folder does not exist: {}", path.display()));
    }
    if !path.is_dir() {
        return Err(format!("Path is not a directory: {}", path.display()));
    }
    {
        let mut cfg = state
            .config
            .lock()
            .map_err(|_| "Config mutex poisoned".to_string())?;
        cfg.models_dir = path.clone();
        cfg.save(&state.paths).map_err(|e| e.to_string())?;
    }
    scan_gguf_models(&path).map_err(|e| e.to_string())
}

#[tauri::command]
async fn pick_models_folder() -> Result<Option<String>, String> {
    tokio::task::spawn_blocking(|| {
        #[cfg(target_os = "windows")]
        {
            let out = std::process::Command::new("powershell")
                .args([
                    "-NoProfile",
                    "-STA",
                    "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.FolderBrowserDialog; if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }",
                ])
                .output()
                .map_err(|e| e.to_string())?;
            let path = String::from_utf8_lossy(&out.stdout).trim().to_string();
            Ok((!path.is_empty()).then_some(path))
        }
        #[cfg(target_os = "macos")]
        {
            let out = std::process::Command::new("osascript")
                .args(["-e", "POSIX path of (choose folder with prompt \"Select Models Folder\")"])
                .output()
                .map_err(|e| e.to_string())?;
            let path = String::from_utf8_lossy(&out.stdout).trim().to_string();
            Ok((!path.is_empty()).then_some(path))
        }
        #[cfg(target_os = "linux")]
        {
            let out = std::process::Command::new("zenity")
                .args(["--file-selection", "--directory", "--title=Select Models Folder"])
                .output()
                .map_err(|e| e.to_string())?;
            let path = String::from_utf8_lossy(&out.stdout).trim().to_string();
            Ok((!path.is_empty()).then_some(path))
        }
    })
    .await
    .map_err(|e| e.to_string())?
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
fn resolve_tool_approval(
    state: State<'_, AppState>,
    request_id: String,
    approved: bool,
    allow_session: Option<bool>,
) -> bool {
    state
        .runtime
        .resolve_tool_approval_scoped(&request_id, approved, allow_session.unwrap_or(false))
}

#[tauri::command]
fn get_app_logs(state: State<'_, AppState>, limit: Option<usize>) -> Result<Vec<String>, String> {
    read_recent_logs(&state.paths.logs_dir, limit.unwrap_or(200)).map_err(|e| e.to_string())
}

#[tauri::command]
fn clear_logs(state: State<'_, AppState>) -> Result<(), String> {
    clear_app_logs(&state.paths.logs_dir).map_err(|e| e.to_string())
}

#[tauri::command]
fn cancel_run(state: State<'_, AppState>, conversation_id: Option<String>) {
    let _ = append_app_log(&state.paths.logs_dir, "WARN", "Emergency stop / run cancelled");
    state.runtime.cancel_active_run(conversation_id.as_deref());
}

#[tauri::command]
fn export_conversation_markdown(
    state: State<'_, AppState>,
    conversation_id: String,
) -> Result<String, String> {
    let messages = state
        .runtime
        .conversations
        .get_messages(&conversation_id)
        .map_err(|e| e.to_string())?;
    let mut md = format!("# NEXORA Conversation ({conversation_id})\n\n");
    for m in messages {
        if m.role == "user" && m.content.starts_with("<tool_result") {
            continue;
        }
        let heading = if m.role == "user" { "You" } else { "NEXORA" };
        md.push_str(&format!("## {heading} ({})\n\n{}\n\n", m.created_at, scrub_secrets(&m.content)));
    }
    Ok(md)
}

#[tauri::command]
fn run_backup(state: State<'_, AppState>) -> Result<String, String> {
    state
        .db
        .with_conn(|conn| {
            conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE);")?;
            Ok(())
        })
        .map_err(|e| e.to_string())?;
    let ts = chrono::Local::now().format("%Y%m%d_%H%M%S");
    let backup_dir = state.paths.data_dir.join("backups").join(format!("backup_{ts}"));
    std::fs::create_dir_all(&backup_dir).map_err(|e| e.to_string())?;
    for (name, src) in [
        ("nexora.db", &state.paths.db_path),
        ("config.json", &state.paths.config_file),
    ] {
        if src.exists() {
            std::fs::copy(src, backup_dir.join(name)).map_err(|e| e.to_string())?;
        }
    }
    Ok(backup_dir.display().to_string())
}

#[tauri::command]
fn export_diagnostics(state: State<'_, AppState>) -> Result<String, String> {
    let cfg = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?
        .clone();
    let logs = read_recent_logs(&state.paths.logs_dir, 100).unwrap_or_default();
    let report = serde_json::json!({
        "app_name": cfg.app_name,
        "version": cfg.version,
        "os": std::env::consts::OS,
        "arch": std::env::consts::ARCH,
        "data_dir": state.paths.data_dir,
        "recent_logs": logs,
    });
    Ok(scrub_secrets(&serde_json::to_string_pretty(&report).unwrap_or_default()))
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
        .list_with_state(&state.db)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn render_skills_xml(state: State<'_, AppState>) -> Result<String, String> {
    let skills_dir = state.paths.data_dir.join("skills");
    let skills = SkillManager::new(skills_dir)
        .list_with_state(&state.db)
        .map_err(|e| e.to_string())?;
    Ok(SkillManager::render_xml_prompt(&skills))
}

#[tauri::command]
fn set_skill_enabled(
    state: State<'_, AppState>,
    name: String,
    enabled: bool,
) -> Result<(), String> {
    let skills_dir = state.paths.data_dir.join("skills");
    SkillManager::new(skills_dir)
        .set_enabled(&state.db, &name, enabled)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn import_skill_folder(
    state: State<'_, AppState>,
    folder_path: String,
) -> Result<SkillMetadata, String> {
    let skills_dir = state.paths.data_dir.join("skills");
    SkillManager::new(skills_dir)
        .import_skill_dir(std::path::Path::new(folder_path.trim()))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn open_skills_folder(state: State<'_, AppState>) -> Result<(), String> {
    let skills_dir = state.paths.data_dir.join("skills");
    std::fs::create_dir_all(&skills_dir).map_err(|e| e.to_string())?;
    OsDesktopAutonomy
        .launch(&skills_dir.display().to_string())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_skill(state: State<'_, AppState>, name: String) -> Result<(), String> {
    let skills_dir = state.paths.data_dir.join("skills");
    SkillManager::new(skills_dir)
        .delete_skill(&state.db, &name)
        .map_err(|e| e.to_string())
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

    let bearer = server
        .auth_vault_key
        .as_deref()
        .and_then(|k| state.vault.get_secret(k).ok().flatten());
    let mut client = McpClientSession::connect(&server, bearer).map_err(|e| e.to_string())?;
    client.initialize().map_err(|e| e.to_string())?;
    client.list_tools().map_err(|e| e.to_string())
}

#[tauri::command]
fn list_tools() -> Vec<ToolDescriptor> {
    ToolRegistry::list_tools()
}

#[tauri::command]
fn get_tool_ledger(state: State<'_, AppState>, limit: Option<usize>) -> Result<Vec<ToolLedgerEntry>, String> {
    state
        .runtime
        .ledger
        .list_recent(limit.unwrap_or(50))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn list_tasks(state: State<'_, AppState>) -> Result<Vec<TaskRecord>, String> {
    state.runtime.tasks.list_tasks().map_err(|e| e.to_string())
}

#[tauri::command]
fn create_task(
    state: State<'_, AppState>,
    title: String,
    prompt: String,
) -> Result<TaskRecord, String> {
    state
        .runtime
        .tasks
        .create_task(&title, &prompt, &[])
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_task_steps(
    state: State<'_, AppState>,
    task_id: String,
) -> Result<Vec<TaskStepRecord>, String> {
    state
        .runtime
        .tasks
        .get_steps(&task_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn cancel_task(state: State<'_, AppState>, task_id: String) -> Result<(), String> {
    state.runtime.cancel_active_run(None);
    state
        .runtime
        .tasks
        .update_status(&task_id, "CANCELLED")
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn search_hf_models(query: String) -> Result<Vec<HfModelSummary>, String> {
    search_hf_gguf(&reqwest::Client::new(), &query, 12)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_gguf_metadata(path: String) -> Result<GgufMetadata, String> {
    read_gguf_metadata(std::path::Path::new(&path)).map_err(|e| e.to_string())
}

#[tauri::command]
fn list_notes(state: State<'_, AppState>) -> Result<Vec<NoteEntry>, String> {
    state.runtime.notes.list_notes().map_err(|e| e.to_string())
}

#[tauri::command]
fn create_note(
    state: State<'_, AppState>,
    title: String,
    body_md: String,
    tags: String,
) -> Result<NoteEntry, String> {
    state
        .runtime
        .notes
        .create_note(&title, &body_md, &tags)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_note(state: State<'_, AppState>, id: String) -> Result<bool, String> {
    state.runtime.notes.delete_note(&id).map_err(|e| e.to_string())
}

#[tauri::command]
fn list_calendar_events(state: State<'_, AppState>) -> Result<Vec<CalendarEvent>, String> {
    state.runtime.notes.list_events().map_err(|e| e.to_string())
}

#[tauri::command]
fn add_calendar_event(
    state: State<'_, AppState>,
    title: String,
    due_epoch: i64,
) -> Result<CalendarEvent, String> {
    state
        .runtime
        .notes
        .add_event(&title, due_epoch, None)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn toggle_calendar_event(state: State<'_, AppState>, id: String) -> Result<bool, String> {
    state
        .runtime
        .notes
        .toggle_event_completed(&id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn list_workspace_files(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let ws = state.paths.workspace_dir.clone();
    FilesystemTool::new(&ws)
        .and_then(|fs| fs.list_dir(std::path::Path::new(".")))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn read_workspace_file(state: State<'_, AppState>, path: String) -> Result<String, String> {
    let ws = state.paths.workspace_dir.clone();
    FilesystemTool::new(&ws)
        .and_then(|fs| fs.read_file(std::path::Path::new(&path)))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn write_workspace_file(
    state: State<'_, AppState>,
    path: String,
    content: String,
) -> Result<String, String> {
    let ws = state.paths.workspace_dir.clone();
    FilesystemTool::new(&ws)
        .and_then(|fs| fs.write_file(std::path::Path::new(&path), &content))
        .map(|p| p.display().to_string())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn has_email_config(state: State<'_, AppState>) -> Result<bool, String> {
    EmailService::load_config(&state.vault)
        .map(|opt| opt.is_some())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn save_email_config(state: State<'_, AppState>, cfg: EmailConfig) -> Result<(), String> {
    EmailService::save_config(&state.vault, &cfg).map_err(|e| e.to_string())
}

#[tauri::command]
fn list_email_messages(state: State<'_, AppState>) -> Result<Vec<EmailMessage>, String> {
    state
        .runtime
        .email
        .list_messages(50)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn send_email_smtp(
    state: State<'_, AppState>,
    to: String,
    subject: String,
    body: String,
) -> Result<String, String> {
    let cfg = EmailService::load_config(&state.vault)
        .map_err(|e| e.to_string())?
        .ok_or_else(|| "Email IMAP/SMTP settings are not configured yet.".to_string())?;
    EmailService::send_smtp(&cfg, &to, &subject, &body)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_voice_status(state: State<'_, AppState>) -> VoiceStatus {
    resolve_voice_status(&state.paths)
}

#[tauri::command]
fn transcribe_audio_wav(state: State<'_, AppState>, wav_bytes: Vec<u8>) -> Result<String, String> {
    transcribe_wav_offline(&state.paths, &wav_bytes).map_err(|e| e.to_string())
}

#[tauri::command]
fn synthesize_speech_wav(state: State<'_, AppState>, text: String) -> Result<Vec<u8>, String> {
    synthesize_wav_offline(&state.paths, &text).map_err(|e| e.to_string())
}

#[tauri::command]
async fn download_hf_model(
    state: State<'_, AppState>,
    repo_id: String,
    filename: String,
    on_progress: Channel<DownloadProgressPayload>,
) -> Result<String, String> {
    let models_dir = state
        .config
        .lock()
        .map_err(|_| "Config mutex poisoned".to_string())?
        .models_dir
        .clone();
    tokio::fs::create_dir_all(&models_dir)
        .await
        .map_err(|e| e.to_string())?;

    let url = hf_resolve_url(&repo_id, &filename);
    let file_only = std::path::Path::new(&filename)
        .file_name()
        .ok_or_else(|| "Invalid filename".to_string())?;
    let dest = models_dir.join(file_only);
    let part = dest.with_extension("part");

    let mut resp = reqwest::Client::new()
        .get(&url)
        .header("User-Agent", "nexora-desktop")
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("HF download returned HTTP {}", resp.status()));
    }

    let total_bytes = resp.content_length();
    let mut file = tokio::fs::File::create(&part)
        .await
        .map_err(|e| e.to_string())?;
    let mut bytes_downloaded: u64 = 0;

    while let Some(chunk) = resp.chunk().await.map_err(|e| e.to_string())? {
        tokio::io::AsyncWriteExt::write_all(&mut file, &chunk)
            .await
            .map_err(|e| e.to_string())?;
        bytes_downloaded += chunk.len() as u64;
        let _ = on_progress.send(DownloadProgressPayload {
            bytes_downloaded,
            total_bytes,
        });
    }
    tokio::io::AsyncWriteExt::flush(&mut file)
        .await
        .map_err(|e| e.to_string())?;
    drop(file);
    tokio::fs::rename(&part, &dest)
        .await
        .map_err(|e| e.to_string())?;
    Ok(dest.display().to_string())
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
        gpu_layers: select_compute_strategy().gpu_layers(),
        ..LlamaSidecarConfig::default()
    };

    let vault_path = paths.data_dir.join("vault.enc");
    let vault_pass = std::env::var("NEXORA_VAULT_KEY")
        .unwrap_or_else(|_| format!("nexora-local-{}", std::env::consts::OS));
    let mcp_registry = McpRegistry::new(&paths.data_dir);

    let _ = append_app_log(
        &paths.logs_dir,
        "INFO",
        &format!(
            "NEXORA v{} started on {}/{}",
            config.version,
            std::env::consts::OS,
            std::env::consts::ARCH
        ),
    );

    let state = AppState {
        paths,
        db: db.clone(),
        config: std::sync::Mutex::new(config.clone()),
        runtime: Arc::new(AgentRuntime::new(config, db)),
        llm: Arc::new(Mutex::new(LlamaSidecarSupervisor::new(sidecar_cfg))),
        vault: EncryptedFileVault::new(vault_path, vault_pass),
        mcp_registry,
    };

    let runtime_for_sched = Arc::clone(&state.runtime);
    let runtime_for_tray = Arc::clone(&state.runtime);

    tauri::Builder::default()
        .manage(state)
        .setup(move |app| {
            let show_item = MenuItemBuilder::with_id("show", "Show / Hide NEXORA").build(app)?;
            let companion_item = MenuItemBuilder::with_id("companion", "Toggle Companion").build(app)?;
            let stop_item = MenuItemBuilder::with_id("stop", "Emergency Stop (Ctrl+Shift+X)").build(app)?;
            let quit_item = MenuItemBuilder::with_id("quit", "Quit").build(app)?;
            let menu = MenuBuilder::new(app)
                .items(&[&show_item, &companion_item, &stop_item, &quit_item])
                .build()?;

            let tray_runtime = Arc::clone(&runtime_for_tray);
            if let Some(icon) = app.default_window_icon().cloned() {
                let _ = TrayIconBuilder::new()
                    .icon(icon)
                    .menu(&menu)
                    .tooltip("NEXORA — Local Autonomous Intelligence")
                    .on_menu_event(move |app_handle, event| match event.id().as_ref() {
                        "show" => {
                            if let Some(win) = app_handle.get_webview_window("main") {
                                if win.is_visible().unwrap_or(false) {
                                    let _ = win.hide();
                                } else {
                                    let _ = win.show();
                                    let _ = win.set_focus();
                                }
                            }
                        }
                        "companion" => {
                            let _ = toggle_companion_window(app_handle.clone());
                        }
                        "stop" => {
                            tray_runtime.cancel_active_run(None);
                        }
                        "quit" => {
                            app_handle.exit(0);
                        }
                        _ => {}
                    })
                    .build(app);
            }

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
            get_backend_logs,
            get_sidecar_info,
            set_active_sidecar_variant,
            download_sidecar_variant,
            start_model,
            stop_sidecar,
            list_models,
            get_models_dir,
            set_models_dir,
            pick_models_folder,
            list_conversations,
            create_conversation,
            get_messages,
            delete_conversation,
            send_message,
            resolve_tool_approval,
            cancel_run,
            export_conversation_markdown,
            run_backup,
            export_diagnostics,
            get_app_logs,
            clear_logs,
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
            set_skill_enabled,
            import_skill_folder,
            open_skills_folder,
            delete_skill,
            download_hf_model,
            vault_list_keys,
            vault_set_secret,
            vault_delete_secret,
            list_mcp_servers,
            add_mcp_server,
            remove_mcp_server,
            probe_mcp_tools,
            list_scheduled_tasks,
            create_scheduled_task,
            list_tools,
            get_tool_ledger,
            list_tasks,
            create_task,
            get_task_steps,
            cancel_task,
            search_hf_models,
            get_gguf_metadata,
            list_notes,
            create_note,
            delete_note,
            list_calendar_events,
            add_calendar_event,
            toggle_calendar_event,
            list_workspace_files,
            read_workspace_file,
            write_workspace_file,
            has_email_config,
            save_email_config,
            list_email_messages,
            send_email_smtp,
            get_voice_status,
            transcribe_audio_wav,
            synthesize_speech_wav,
        ])
        .run(tauri::generate_context!())
        .expect("error while running NEXORA Tauri application");
}
