use std::collections::HashMap;
use std::path::Path;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use nexora_core::{
    AppLifecycle, DesktopInput, OsDesktopAutonomy, OsDesktopVision, Result, RiskTier,
    ScreenCapture, SecretVault, UiTree,
};

use crate::research::ResearchService;
use crate::tools::connectors::{EmailTool, GitHubTool};
use crate::tools::data::DataTools;
use crate::tools::db_tool::DatabaseTool;
use crate::tools::fs::FilesystemTool;
use crate::tools::git::GitTool;
use crate::tools::http::HttpApiTool;
use crate::tools::ledger::{NewLedgerRecord, ToolExecutionLedger};
use crate::tools::system::SystemTools;
use crate::tools::terminal::TerminalTool;

/// Metadata describing a registered tool in [`ToolRegistry`].
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ToolDescriptor {
    pub name: &'static str,
    pub category: &'static str,
    pub tier: RiskTier,
    pub description: &'static str,
    pub args_schema: &'static str,
}

/// Central catalog of all governed NEXORA tools.
pub struct ToolRegistry;

impl ToolRegistry {
    /// Return all registered tools across categories.
    pub fn list_tools() -> Vec<ToolDescriptor> {
        vec![
            ToolDescriptor { name: "fs_read", category: "filesystem", tier: RiskTier::Tier0ReadOnly, description: "Read a UTF-8 file inside the workspace", args_schema: r#"{"path":"<relative_path>"}"# },
            ToolDescriptor { name: "fs_list", category: "filesystem", tier: RiskTier::Tier0ReadOnly, description: "List directory entries and folders inside the workspace", args_schema: r#"{"path":"."}"# },
            ToolDescriptor { name: "fs_search", category: "filesystem", tier: RiskTier::Tier0ReadOnly, description: "Search text across files in the workspace", args_schema: r#"{"query":"<text>"}"# },
            ToolDescriptor { name: "fs_read_document", category: "filesystem", tier: RiskTier::Tier0ReadOnly, description: "Extract text from PDF, DOCX, XLSX, or text files", args_schema: r#"{"path":"<relative_path>"}"# },
            ToolDescriptor { name: "fs_write", category: "filesystem", tier: RiskTier::Tier1WorkspaceWrite, description: "Create or overwrite a file inside the workspace", args_schema: r#"{"path":"<relative_path>","content":"<text>"}"# },
            ToolDescriptor { name: "fs_edit", category: "filesystem", tier: RiskTier::Tier1WorkspaceWrite, description: "Replace target text inside a workspace file", args_schema: r#"{"path":"<relative_path>","find":"<old>","replace":"<new>"}"# },
            ToolDescriptor { name: "fs_copy", category: "filesystem", tier: RiskTier::Tier1WorkspaceWrite, description: "Copy a file inside the workspace", args_schema: r#"{"src":"<src_path>","dst":"<dst_path>"}"# },
            ToolDescriptor { name: "fs_move", category: "filesystem", tier: RiskTier::Tier1WorkspaceWrite, description: "Move or rename a file inside the workspace", args_schema: r#"{"src":"<src_path>","dst":"<dst_path>"}"# },
            ToolDescriptor { name: "fs_delete", category: "filesystem", tier: RiskTier::Tier2DestructiveOrExternal, description: "Delete a file or directory inside the workspace", args_schema: r#"{"path":"<relative_path>"}"# },
            ToolDescriptor { name: "fs_compress", category: "filesystem", tier: RiskTier::Tier1WorkspaceWrite, description: "Create a ZIP archive inside the workspace", args_schema: r#"{"archive":"<zip_path>","files":["<path>"]}"# },
            ToolDescriptor { name: "fs_extract", category: "filesystem", tier: RiskTier::Tier1WorkspaceWrite, description: "Extract a ZIP archive inside the workspace", args_schema: r#"{"archive":"<zip_path>","dest":"<dir>"}"# },
            ToolDescriptor { name: "terminal", category: "terminal", tier: RiskTier::Tier2DestructiveOrExternal, description: "Run a shell or PowerShell command on the OS (inspect drives, external folders, processes, system info)", args_schema: r#"{"command":"<shell_command>"}"# },
            ToolDescriptor { name: "git_status", category: "git", tier: RiskTier::Tier0ReadOnly, description: "Show git working tree status", args_schema: "{}" },
            ToolDescriptor { name: "git_diff", category: "git", tier: RiskTier::Tier0ReadOnly, description: "Show git diff summary", args_schema: "{}" },
            ToolDescriptor { name: "git_log", category: "git", tier: RiskTier::Tier0ReadOnly, description: "Show recent git commits", args_schema: "{}" },
            ToolDescriptor { name: "git_commit", category: "git", tier: RiskTier::Tier1WorkspaceWrite, description: "Create a git commit in the workspace", args_schema: r#"{"message":"<commit_message>"}"# },
            ToolDescriptor { name: "sqlite_query", category: "database", tier: RiskTier::Tier0ReadOnly, description: "Run a read-only SELECT/PRAGMA SQLite query", args_schema: r#"{"query":"SELECT ..."}"# },
            ToolDescriptor { name: "http_request", category: "network", tier: RiskTier::Tier2DestructiveOrExternal, description: "Send an HTTP request to an API or endpoint", args_schema: r#"{"method":"GET","url":"https://..."}"# },
            ToolDescriptor { name: "web_search", category: "research", tier: RiskTier::Tier2DestructiveOrExternal, description: "Search the web via DuckDuckGo", args_schema: r#"{"query":"<search_terms>"}"# },
            ToolDescriptor { name: "web_fetch", category: "research", tier: RiskTier::Tier2DestructiveOrExternal, description: "Fetch a URL with XML prompt-injection fencing", args_schema: r#"{"url":"https://..."}"# },
            ToolDescriptor { name: "app_list_running", category: "apps", tier: RiskTier::Tier0ReadOnly, description: "List running OS applications", args_schema: "{}" },
            ToolDescriptor { name: "app_launch", category: "apps", tier: RiskTier::Tier2DestructiveOrExternal, description: "Launch an OS application or file", args_schema: r#"{"target":"<app_or_path>"}"# },
            ToolDescriptor { name: "app_close", category: "apps", tier: RiskTier::Tier2DestructiveOrExternal, description: "Terminate a running application by name", args_schema: r#"{"name":"<process_name>"}"# },
            ToolDescriptor { name: "desktop_capture", category: "desktop", tier: RiskTier::Tier2DestructiveOrExternal, description: "Capture primary screen as PNG", args_schema: "{}" },
            ToolDescriptor { name: "desktop_inspect_ui", category: "desktop", tier: RiskTier::Tier0ReadOnly, description: "Inspect focused OS window metadata", args_schema: "{}" },
            ToolDescriptor { name: "desktop_focus", category: "desktop", tier: RiskTier::Tier2DestructiveOrExternal, description: "Focus a window by title", args_schema: r#"{"title":"<window_title>"}"# },
            ToolDescriptor { name: "desktop_type", category: "desktop", tier: RiskTier::Tier2DestructiveOrExternal, description: "Type text into the focused window", args_schema: r#"{"text":"<text>"}"# },
            ToolDescriptor { name: "desktop_click", category: "desktop", tier: RiskTier::Tier2DestructiveOrExternal, description: "Click screen coordinates", args_schema: r#"{"x":0,"y":0}"# },
            ToolDescriptor { name: "github_repo", category: "connectors", tier: RiskTier::Tier2DestructiveOrExternal, description: "Fetch GitHub repository metadata using Vault token", args_schema: r#"{"repo":"owner/name"}"# },
            ToolDescriptor { name: "email_send", category: "connectors", tier: RiskTier::Tier2DestructiveOrExternal, description: "Send an email via Resend API using Vault key", args_schema: r#"{"to":"<addr>","subject":"<subj>","body":"<text>"}"# },
            ToolDescriptor { name: "system_info", category: "system", tier: RiskTier::Tier0ReadOnly, description: "Inspect CPU cores, RAM usage, and disk space telemetry", args_schema: "{}" },
            ToolDescriptor { name: "clipboard_read", category: "desktop", tier: RiskTier::Tier0ReadOnly, description: "Read current plain text from the OS clipboard", args_schema: "{}" },
            ToolDescriptor { name: "clipboard_write", category: "desktop", tier: RiskTier::Tier1WorkspaceWrite, description: "Write text to the OS clipboard", args_schema: r#"{"text":"<text>"}"# },
            ToolDescriptor { name: "csv_query", category: "data", tier: RiskTier::Tier0ReadOnly, description: "Query and filter rows from a workspace CSV file", args_schema: r#"{"path":"<relative_csv>","filter":"<optional_text>","limit":50}"# },
            ToolDescriptor { name: "pdf_extract", category: "data", tier: RiskTier::Tier0ReadOnly, description: "Extract text and tables from a workspace PDF file", args_schema: r#"{"path":"<relative_pdf>"}"# },
            ToolDescriptor { name: "memory_save", category: "memory", tier: RiskTier::Tier1WorkspaceWrite, description: "Save a fact or note into long-term FTS5 memory", args_schema: r#"{"namespace":"default","content":"<fact>"}"# },
            ToolDescriptor { name: "memory_search", category: "memory", tier: RiskTier::Tier0ReadOnly, description: "Search long-term FTS5 memories", args_schema: r#"{"query":"<keywords>"}"# },
            ToolDescriptor { name: "rag_query", category: "memory", tier: RiskTier::Tier0ReadOnly, description: "Search indexed RAG document chunks", args_schema: r#"{"query":"<keywords>"}"# },
            ToolDescriptor { name: "schedule_create", category: "scheduler", tier: RiskTier::Tier1WorkspaceWrite, description: "Create a recurring background schedule", args_schema: r#"{"name":"<job_name>","interval_secs":3600,"prompt":"<task_prompt>"}"# },
            ToolDescriptor { name: "fleet_delegate", category: "fleet", tier: RiskTier::Tier1WorkspaceWrite, description: "Execute a multi-agent DAG of dependent subtasks in parallel waves", args_schema: r#"{"nodes":[{"id":"step1","role":"researcher","prompt":"...","depends_on":[]}]}"# },
            ToolDescriptor { name: "note_create", category: "notes", tier: RiskTier::Tier1WorkspaceWrite, description: "Create a local markdown note with optional tags", args_schema: r#"{"title":"<title>","body_md":"<markdown>","tags":"<comma_tags>"}"# },
            ToolDescriptor { name: "note_search", category: "notes", tier: RiskTier::Tier0ReadOnly, description: "Search saved notes by keyword or tag", args_schema: r#"{"query":"<keywords>"}"# },
            ToolDescriptor { name: "reminder_add", category: "calendar", tier: RiskTier::Tier1WorkspaceWrite, description: "Add a calendar reminder at a Unix epoch timestamp", args_schema: r#"{"title":"<title>","due_epoch":1800000000}"# },
            ToolDescriptor { name: "calendar_list", category: "calendar", tier: RiskTier::Tier0ReadOnly, description: "List upcoming calendar events and reminders", args_schema: "{}" },
            ToolDescriptor { name: "email_search", category: "email", tier: RiskTier::Tier0ReadOnly, description: "Search locally cached email messages (fenced)", args_schema: r#"{"query":"<keywords>"}"# },
        ]
    }

    pub fn lookup(name: &str) -> Option<ToolDescriptor> {
        Self::list_tools().into_iter().find(|t| t.name == name)
    }

    /// Execute `tool_name` with `args` and record the outcome in `ledger`.
    pub async fn execute_and_record(
        tool_name: &str,
        args: &Value,
        workspace: &Path,
        vault: Option<&dyn SecretVault>,
        ledger: Option<&ToolExecutionLedger>,
        approved: bool,
    ) -> Result<String> {
        let desc = Self::lookup(tool_name);
        let category = desc.as_ref().map(|d| d.category).unwrap_or("unknown");
        let tier = desc
            .as_ref()
            .map(|d| d.tier)
            .unwrap_or(RiskTier::Tier2DestructiveOrExternal);

        let start = Instant::now();
        let outcome = Self::dispatch_inner(tool_name, args, workspace, vault).await;
        let duration_ms = start.elapsed().as_millis() as i64;

        if let Some(ledger) = ledger {
            let summary = match &outcome {
                Ok(s) => s.chars().take(160).collect::<String>(),
                Err(e) => e.to_string(),
            };
            let _ = ledger.record(NewLedgerRecord {
                tool_name,
                category,
                tier,
                approved,
                success: outcome.is_ok(),
                duration_ms,
                summary: &summary,
            });
        }

        outcome
    }

    async fn dispatch_inner(
        tool_name: &str,
        args: &Value,
        workspace: &Path,
        vault: Option<&dyn SecretVault>,
    ) -> Result<String> {
        let path_arg = args.get("path").and_then(|v| v.as_str()).unwrap_or("");
        match tool_name {
            "fs_read" => FilesystemTool::new(workspace)?.read_file(Path::new(path_arg)),
            "fs_list" => {
                let p = if path_arg.is_empty() { "." } else { path_arg };
                FilesystemTool::new(workspace)?
                    .list_dir(Path::new(p))
                    .map(|v| v.join("\n"))
            }
            "fs_search" => {
                let q = args.get("query").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace)?
                    .search_files(q, 50)
                    .map(|v| v.join("\n"))
            }
            "fs_read_document" => FilesystemTool::new(workspace)?.read_document(Path::new(path_arg)),
            "fs_write" => {
                let content = args.get("content").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace)?
                    .write_file(Path::new(path_arg), content)
                    .map(|p| format!("Wrote {}", p.display()))
            }
            "fs_edit" => {
                let find = args.get("find").and_then(|v| v.as_str()).unwrap_or("");
                let replace = args.get("replace").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace)?.edit_file(Path::new(path_arg), find, replace)
            }
            "fs_copy" => {
                let src = args.get("src").and_then(|v| v.as_str()).unwrap_or("");
                let dst = args.get("dst").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace)?.copy_file(Path::new(src), Path::new(dst))
            }
            "fs_move" => {
                let src = args.get("src").and_then(|v| v.as_str()).unwrap_or("");
                let dst = args.get("dst").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace)?.move_file(Path::new(src), Path::new(dst))
            }
            "fs_delete" => FilesystemTool::new(workspace)?.delete_file(Path::new(path_arg)),
            "fs_compress" => {
                let archive = args.get("archive").and_then(|v| v.as_str()).unwrap_or("archive.zip");
                let files: Vec<String> = args
                    .get("files")
                    .and_then(|v| v.as_array())
                    .map(|a| a.iter().filter_map(|x| x.as_str().map(ToString::to_string)).collect())
                    .unwrap_or_default();
                let refs: Vec<&Path> = files.iter().map(Path::new).collect();
                FilesystemTool::new(workspace)?.compress_zip(&refs, Path::new(archive))
            }
            "fs_extract" => {
                let archive = args.get("archive").and_then(|v| v.as_str()).unwrap_or("");
                let dest = args.get("dest").and_then(|v| v.as_str()).unwrap_or(".");
                FilesystemTool::new(workspace)?.extract_zip(Path::new(archive), Path::new(dest))
            }
            "terminal" => {
                let cmd = args.get("command").and_then(|v| v.as_str()).unwrap_or("");
                let out = TerminalTool::new(workspace, Duration::from_secs(30))
                    .execute(cmd)
                    .await?;
                Ok(format!("exit={} truncated={}\n{}", out.exit_code, out.truncated, out.stdout))
            }
            "git_status" => GitTool::status(workspace),
            "git_diff" => GitTool::diff(workspace),
            "git_log" => GitTool::log(workspace, 10),
            "git_commit" => {
                let msg = args.get("message").and_then(|v| v.as_str()).unwrap_or("update");
                GitTool::commit(workspace, msg)
            }
            "sqlite_query" => {
                let fs = FilesystemTool::new(workspace)?;
                let jailed = fs.resolve_jailed_path(Path::new(path_arg))?;
                let sql = args.get("sql").and_then(|v| v.as_str()).unwrap_or("");
                DatabaseTool::query_readonly(&jailed, sql, 100)
            }
            "http_request" => {
                let method = args.get("method").and_then(|v| v.as_str()).unwrap_or("GET");
                let url = args.get("url").and_then(|v| v.as_str()).unwrap_or("");
                let body = args.get("body").and_then(|v| v.as_str());
                HttpApiTool::request(method, url, &HashMap::new(), body).await
            }
            "web_search" => {
                let q = args.get("query").and_then(|v| v.as_str()).unwrap_or("");
                let res = ResearchService::new().search_web(q, 5).await?;
                Ok(serde_json::to_string_pretty(&res)?)
            }
            "web_fetch" => {
                let url = args.get("url").and_then(|v| v.as_str()).unwrap_or("");
                ResearchService::new().fetch_fenced(url).await
            }
            "app_list_running" => {
                let apps = OsDesktopAutonomy.list_running()?;
                Ok(serde_json::to_string_pretty(&apps)?)
            }
            "app_launch" => {
                let target = args.get("target").and_then(|v| v.as_str()).unwrap_or("");
                OsDesktopAutonomy.launch(target)?;
                Ok(format!("Launched {target}"))
            }
            "app_close" => {
                let name = args.get("name").and_then(|v| v.as_str()).unwrap_or("");
                let count = OsDesktopAutonomy.close_by_name(name)?;
                Ok(format!("Closed {count} process(es) matching {name}"))
            }
            "desktop_capture" => {
                let frame = OsDesktopVision.capture_primary()?;
                Ok(format!("Captured {}x{} ({} base64 bytes)", frame.width, frame.height, frame.png_base64.len()))
            }
            "desktop_inspect_ui" => {
                let ui = OsDesktopVision.inspect_focused_window()?;
                Ok(serde_json::to_string_pretty(&ui)?)
            }
            "desktop_focus" => {
                let title = args.get("title").and_then(|v| v.as_str()).unwrap_or("");
                OsDesktopAutonomy.focus_window(title)?;
                Ok(format!("Focused '{title}'"))
            }
            "system_info" => SystemTools::system_info(),
            "clipboard_read" => SystemTools::clipboard_read(),
            "clipboard_write" => {
                let text = args.get("text").and_then(|v| v.as_str()).unwrap_or("");
                SystemTools::clipboard_write(text)
            }
            "csv_query" => {
                let filter = args.get("filter").and_then(|v| v.as_str());
                let limit = args.get("limit").and_then(|v| v.as_u64()).unwrap_or(50) as usize;
                DataTools::csv_query(workspace, Path::new(path_arg), filter, limit)
            }
            "pdf_extract" => DataTools::pdf_extract(workspace, Path::new(path_arg)),
            "desktop_type" => {
                let text = args.get("text").and_then(|v| v.as_str()).unwrap_or("");
                OsDesktopAutonomy.type_text(text)?;
                Ok("Typed text".into())
            }
            "desktop_click" => {
                let x = args.get("x").and_then(|v| v.as_i64()).unwrap_or(0) as i32;
                let y = args.get("y").and_then(|v| v.as_i64()).unwrap_or(0) as i32;
                OsDesktopAutonomy.click_at(x, y)?;
                Ok(format!("Clicked ({x}, {y})"))
            }
            "github_repo" => {
                let repo = args.get("repo").and_then(|v| v.as_str()).unwrap_or("");
                let v = vault.ok_or_else(|| nexora_core::NexoraError::Config("Vault unavailable".into()))?;
                GitHubTool::get_repo(v, repo).await
            }
            "email_send" => {
                let v = vault.ok_or_else(|| nexora_core::NexoraError::Config("Vault unavailable".into()))?;
                let from = args.get("from").and_then(|x| x.as_str()).unwrap_or("");
                let to = args.get("to").and_then(|x| x.as_str()).unwrap_or("");
                let subject = args.get("subject").and_then(|x| x.as_str()).unwrap_or("");
                let text = args.get("text").and_then(|x| x.as_str()).unwrap_or("");
                EmailTool::send_email(v, from, to, subject, text).await
            }
            other => Err(nexora_core::NexoraError::Config(format!("Unknown tool: {other}"))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nexora_core::Database;

    #[tokio::test]
    async fn registry_executes_and_records_ledger() {
        let db = Database::open_in_memory().unwrap();
        let ledger = ToolExecutionLedger::new(db);
        let root = std::env::temp_dir().join(format!("nexora_reg_test_{}", uuid::Uuid::new_v4()));

        let out = ToolRegistry::execute_and_record(
            "fs_write",
            &serde_json::json!({ "path": "demo.txt", "content": "hello hf_secret123" }),
            &root,
            None,
            Some(&ledger),
            true,
        )
        .await
        .unwrap();
        assert!(out.contains("demo.txt"));

        let entries = ledger.list_recent(10).unwrap();
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].tool_name, "fs_write");
        assert!(entries[0].success);

        let _ = std::fs::remove_dir_all(&root);
    }
}
