use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::sync::oneshot;
use tokio_util::sync::CancellationToken;
use uuid::Uuid;

use nexora_core::{
    AppConfig, Database, DefaultPermissionPolicy, ErrorPayload, NexoraError, PermissionAuthority,
    PermissionDecision, Result, RiskTier,
};
use nexora_llm::{ChatMessage, LlamaSidecarSupervisor};

use crate::cache::SemanticCache;
use crate::compaction::ContextCompactor;
use crate::conversation::ConversationStore;
use crate::email::EmailService;
use crate::memory::{MemoryEntry, MemoryStore};
use crate::notes::NotesStore;
use crate::rag::{RagChunk, RagPipeline};
use crate::scheduler::SchedulerService;
use crate::skills::SkillManager;
use crate::tasks::TaskManager;
use crate::thinking::ThinkingBlockParser;
use crate::tools::ledger::NewLedgerRecord;
use crate::tools::{ToolExecutionLedger, ToolRegistry};

const MAX_TOOL_STEPS: usize = 5;

/// Finite state machine states for an agent execution turn.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum AgentState {
    Idle,
    Planning,
    AwaitingApproval,
    Executing,
    Completed,
    Failed,
    Cancelled,
}

/// Streaming events emitted to the UI over a Tauri IPC channel.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "type", content = "payload")]
pub enum AgentEvent {
    StateChanged { state: AgentState },
    ThinkingDelta { text: String },
    ContentDelta { text: String },
    ToolApprovalRequired {
        request_id: String,
        tool_name: String,
        tier: RiskTier,
        reason: String,
    },
    ToolResult {
        tool_name: String,
        success: bool,
        output: String,
    },
    Error {
        code: String,
        message: String,
        recoverable: bool,
    },
    Done { message_id: String },
}

impl From<ErrorPayload> for AgentEvent {
    fn from(p: ErrorPayload) -> Self {
        Self::Error {
            code: p.code.to_string(),
            message: p.message,
            recoverable: p.recoverable,
        }
    }
}

/// Parsed tool call request emitted by an LLM inside `<tool_call>{...}</tool_call>`.
#[derive(Debug, Clone, Deserialize, PartialEq)]
pub struct ToolCallRequest {
    pub tool: String,
    #[serde(default)]
    pub args: Value,
}

/// Extract the first `<tool_call>...</tool_call>` JSON payload from an assistant response.
/// Tolerates optional markdown code fences inside the tag.
pub fn parse_tool_call(text: &str) -> Option<ToolCallRequest> {
    let start = text.find("<tool_call>")?;
    let rest = &text[start + "<tool_call>".len()..];
    let end = rest.find("</tool_call>")?;
    let mut inner = rest[..end].trim();
    if let Some(stripped) = inner.strip_prefix("```json").or_else(|| inner.strip_prefix("```")) {
        inner = stripped.trim();
        if let Some(no_end) = inner.strip_suffix("```") {
            inner = no_end.trim();
        }
    }
    serde_json::from_str::<ToolCallRequest>(inner).ok()
}

fn build_agent_system_prompt(
    workspace_root: &Path,
    retrieved_tools: &[RagChunk],
    memories: &[MemoryEntry],
    doc_chunks: &[RagChunk],
    skills_xml: &str,
) -> String {
    let mut prompt = format!(
        "You are NEXORA, a local autonomous AI agent running on {os} ({arch}).\n\
         You HAVE real access to governed local tools, the filesystem, terminal, web research, and desktop automation.\n\
         NEVER claim that you are just a text model without access to files, drives, or tools. Choose the best tool below for the user's task and invoke it.\n\n\
         HOW TO CALL A TOOL:\n\
         Emit exactly one XML tag containing valid JSON, then stop and wait for <tool_result>:\n\
         <tool_call>{{\"tool\":\"<tool_name>\",\"args\":{{...}}}}</tool_call>\n\n\
         RULES:\n\
         - Workspace root for fs_* tools: {ws}\n\
         - fs_* tools are confined to the workspace root. To inspect external drives/paths (e.g. C:\\ or D:\\) or run OS commands, use `terminal` (Tier 2: user will be prompted to approve).\n\
         - On Windows, prefer `powershell -NoProfile -Command \"...\"` or `cmd /c ...` inside `terminal`.\n\
         - Only call one tool per response. After receiving <tool_result>, summarize the result clearly for the user or call the next tool.\n\n\
         RETRIEVED TOOLS FOR THIS TASK:\n",
        os = std::env::consts::OS,
        arch = std::env::consts::ARCH,
        ws = workspace_root.display(),
    );

    for chunk in retrieved_tools {
        prompt.push_str("---\n");
        prompt.push_str(&chunk.content);
        prompt.push('\n');
    }

    if !memories.is_empty() {
        prompt.push_str("\nRELEVANT LONG-TERM MEMORIES:\n");
        for m in memories {
            prompt.push_str(&format!("- [{}] {}\n", m.namespace, m.content));
        }
    }

    if !doc_chunks.is_empty() {
        prompt.push_str("\nRELEVANT INDEXED DOCUMENTS:\n");
        for c in doc_chunks {
            prompt.push_str(&format!("--- ({}) ---\n{}\n", c.source_path, c.content));
        }
    }

    if !skills_xml.trim().is_empty() {
        prompt.push_str("\nENABLED SKILLS:\n");
        prompt.push_str(skills_xml);
        prompt.push('\n');
    }

    prompt
}

struct PendingApproval {
    tx: oneshot::Sender<bool>,
    conversation_id: String,
    tool_name: String,
}

/// Top-level agent runtime coordinating conversations, permissions, tools, and local LLM inference.
pub struct AgentRuntime {
    pub config: AppConfig,
    pub db: Database,
    pub conversations: ConversationStore,
    pub memories: MemoryStore,
    pub notes: NotesStore,
    pub email: EmailService,
    pub rag: RagPipeline,
    pub cache: SemanticCache,
    pub scheduler: SchedulerService,
    pub tasks: TaskManager,
    pub ledger: ToolExecutionLedger,
    pending_approvals: Arc<Mutex<HashMap<String, PendingApproval>>>,
    session_approvals: Arc<Mutex<HashSet<(String, String)>>>,
    active_runs: Arc<Mutex<HashMap<String, CancellationToken>>>,
}

impl AgentRuntime {
    pub fn new(config: AppConfig, db: Database) -> Self {
        let rag = RagPipeline::new(db.clone());
        let _ = rag.index_tools(&ToolRegistry::list_tools());
        Self {
            config,
            db: db.clone(),
            conversations: ConversationStore::new(db.clone()),
            memories: MemoryStore::new(db.clone()),
            notes: NotesStore::new(db.clone()),
            email: EmailService::new(db.clone()),
            rag,
            cache: SemanticCache::new(db.clone()),
            scheduler: SchedulerService::new(db.clone()),
            tasks: TaskManager::new(db.clone()),
            ledger: ToolExecutionLedger::new(db),
            pending_approvals: Arc::new(Mutex::new(HashMap::new())),
            session_approvals: Arc::new(Mutex::new(HashSet::new())),
            active_runs: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    /// Signal a specific conversation run (or all active runs if `None`) to cancel cleanly.
    pub fn cancel_active_run(&self, conversation_id: Option<&str>) {
        if let Ok(guard) = self.active_runs.lock() {
            match conversation_id {
                Some(id) => {
                    if let Some(tok) = guard.get(id) {
                        tok.cancel();
                    }
                }
                None => {
                    for tok in guard.values() {
                        tok.cancel();
                    }
                }
            }
        }
    }

    /// Evaluate a tool request against [`DefaultPermissionPolicy`], prompting the user
    /// for Tier 1/2 actions and failing closed (denying) on timeout or channel drop.
    pub async fn authorize_tool<F>(
        &self,
        tool_name: &str,
        tier: RiskTier,
        summary: &str,
        timeout: Duration,
        emit: F,
    ) -> Result<bool>
    where
        F: FnMut(AgentEvent),
    {
        self.authorize_tool_in_conversation("", tool_name, tier, summary, timeout, emit)
            .await
    }

    pub async fn authorize_tool_in_conversation<F>(
        &self,
        conversation_id: &str,
        tool_name: &str,
        tier: RiskTier,
        summary: &str,
        timeout: Duration,
        mut emit: F,
    ) -> Result<bool>
    where
        F: FnMut(AgentEvent),
    {
        if tool_name != "email_send"
            && !conversation_id.is_empty()
            && let Ok(guard) = self.session_approvals.lock()
            && guard.contains(&(conversation_id.to_string(), tool_name.to_string()))
        {
            return Ok(true);
        }

        match DefaultPermissionPolicy.evaluate(tool_name, tier, summary) {
            PermissionDecision::Allow => Ok(true),
            PermissionDecision::Deny { .. } => Ok(false),
            PermissionDecision::PromptUser { tier, reason } => {
                let request_id = Uuid::new_v4().to_string();
                let (tx, rx) = oneshot::channel();
                {
                    let mut guard = self
                        .pending_approvals
                        .lock()
                        .map_err(|_| NexoraError::Config("Approval mutex poisoned".into()))?;
                    guard.insert(
                        request_id.clone(),
                        PendingApproval {
                            tx,
                            conversation_id: conversation_id.to_string(),
                            tool_name: tool_name.to_string(),
                        },
                    );
                }

                emit(AgentEvent::StateChanged {
                    state: AgentState::AwaitingApproval,
                });
                emit(AgentEvent::ToolApprovalRequired {
                    request_id: request_id.clone(),
                    tool_name: tool_name.to_string(),
                    tier,
                    reason,
                });

                let approved = match tokio::time::timeout(timeout, rx).await {
                    Ok(Ok(val)) => val,
                    _ => false,
                };

                if let Ok(mut guard) = self.pending_approvals.lock() {
                    guard.remove(&request_id);
                }
                Ok(approved)
            }
        }
    }

    /// Resolve an in-flight tool approval request from the UI.
    pub fn resolve_tool_approval(&self, request_id: &str, approved: bool) -> bool {
        self.resolve_tool_approval_scoped(request_id, approved, false)
    }

    /// Resolve an in-flight tool approval request, optionally granting `AllowForSession`.
    pub fn resolve_tool_approval_scoped(
        &self,
        request_id: &str,
        approved: bool,
        allow_session: bool,
    ) -> bool {
        if let Ok(mut guard) = self.pending_approvals.lock()
            && let Some(pending) = guard.remove(request_id)
        {
            if approved
                && allow_session
                && pending.tool_name != "email_send"
                && !pending.conversation_id.is_empty()
                && let Ok(mut sess) = self.session_approvals.lock()
            {
                sess.insert((pending.conversation_id, pending.tool_name));
            }
            return pending.tx.send(approved).is_ok();
        }
        false
    }

    /// Execute a governed tool call (`fs_read`, `fs_write`, `fs_list`, `terminal`, `web_fetch`)
    /// behind [`Self::authorize_tool`].
    pub async fn execute_governed_tool<F>(
        &self,
        req: &ToolCallRequest,
        workspace_root: &Path,
        emit: F,
    ) -> Result<(bool, String)>
    where
        F: FnMut(AgentEvent),
    {
        self.execute_governed_tool_in_conversation("", req, workspace_root, emit)
            .await
    }

    pub async fn execute_governed_tool_in_conversation<F>(
        &self,
        conversation_id: &str,
        req: &ToolCallRequest,
        workspace_root: &Path,
        mut emit: F,
    ) -> Result<(bool, String)>
    where
        F: FnMut(AgentEvent),
    {
        let tier = ToolRegistry::lookup(&req.tool)
            .map(|d| d.tier)
            .unwrap_or(RiskTier::Tier2DestructiveOrExternal);
        let summary = format!("{}({})", req.tool, req.args);

        let approved = self
            .authorize_tool_in_conversation(
                conversation_id,
                &req.tool,
                tier,
                &summary,
                Duration::from_secs(60),
                &mut emit,
            )
            .await?;

        if !approved {
            let msg = format!("Tool '{}' denied by user or policy timeout", req.tool);
            let _ = self.ledger.record(NewLedgerRecord {
                tool_name: &req.tool,
                category: "governed",
                tier,
                approved: false,
                success: false,
                duration_ms: 0,
                summary: &msg,
            });
            emit(AgentEvent::ToolResult {
                tool_name: req.tool.clone(),
                success: false,
                output: msg.clone(),
            });
            return Ok((false, msg));
        }

        emit(AgentEvent::StateChanged {
            state: AgentState::Executing,
        });

        let result = match req.tool.as_str() {
            "memory_save" => {
                let ns = req.args.get("namespace").and_then(|v| v.as_str()).unwrap_or("default");
                let content = req.args.get("content").and_then(|v| v.as_str()).unwrap_or("");
                self.memories
                    .add_memory(ns, content, None)
                    .map(|m| format!("Saved memory {}", m.id))
            }
            "memory_search" => {
                let q = req.args.get("query").and_then(|v| v.as_str()).unwrap_or("");
                self.memories
                    .search_fts(q, 10)
                    .and_then(|v| Ok(serde_json::to_string_pretty(&v)?))
            }
            "rag_query" => {
                let q = req.args.get("query").and_then(|v| v.as_str()).unwrap_or("");
                self.rag
                    .query(q, 10)
                    .and_then(|v| Ok(serde_json::to_string_pretty(&v)?))
            }
            "schedule_create" => {
                let name = req.args.get("name").and_then(|v| v.as_str()).unwrap_or("agent-job");
                let interval = req.args.get("interval_secs").and_then(|v| v.as_i64()).unwrap_or(3600);
                let prompt = req.args.get("prompt").and_then(|v| v.as_str()).unwrap_or("");
                let now = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .map(|d| d.as_secs() as i64)
                    .unwrap_or(0);
                self.scheduler
                    .create_task(name, interval, prompt, now)
                    .map(|s| format!("Scheduled '{}' ({}) every {}s", s.name, s.id, s.interval_secs))
            }
            "fleet_delegate" => {
                let dag: crate::fleet::TaskDag = serde_json::from_value(req.args.clone())
                    .map_err(|e| NexoraError::Config(format!("Invalid DAG payload: {e}")))?;
                let waves = dag.validate()?;
                crate::fleet::FleetCoordinator::execute(&dag, |node, upstream| async move {
                    Ok(format!(
                        "[role={}] Completed '{}' (upstream_chars={}): {}",
                        node.role,
                        node.id,
                        upstream.len(),
                        node.prompt
                    ))
                })
                .await
                .and_then(|out| {
                    Ok(serde_json::to_string_pretty(&serde_json::json!({
                        "waves": waves,
                        "outputs": out
                    }))?)
                })
            }
            "note_create" => {
                let title = req.args.get("title").and_then(|v| v.as_str()).unwrap_or("Untitled");
                let body = req.args.get("body_md").and_then(|v| v.as_str()).unwrap_or("");
                let tags = req.args.get("tags").and_then(|v| v.as_str()).unwrap_or("");
                self.notes
                    .create_note(title, body, tags)
                    .map(|n| format!("Created note '{}' ({})", n.title, n.id))
            }
            "note_search" => {
                let q = req.args.get("query").and_then(|v| v.as_str()).unwrap_or("");
                self.notes
                    .search_notes(q, 10)
                    .and_then(|v| Ok(serde_json::to_string_pretty(&v)?))
            }
            "reminder_add" => {
                let title = req.args.get("title").and_then(|v| v.as_str()).unwrap_or("Reminder");
                let due = req
                    .args
                    .get("due_epoch")
                    .and_then(|v| v.as_i64())
                    .unwrap_or_else(|| {
                        SystemTime::now()
                            .duration_since(UNIX_EPOCH)
                            .map(|d| d.as_secs() as i64 + 3600)
                            .unwrap_or(0)
                    });
                self.notes
                    .add_event(title, due, None)
                    .map(|e| format!("Added reminder '{}' ({})", e.title, e.id))
            }
            "calendar_list" => self
                .notes
                .list_events()
                .and_then(|v| Ok(serde_json::to_string_pretty(&v)?)),
            "email_search" => {
                let q = req.args.get("query").and_then(|v| v.as_str()).unwrap_or("");
                let hits = self.email.search_messages(q, 10)?;
                let fenced: Vec<String> = hits.iter().map(EmailService::fenced_for_llm).collect();
                Ok(fenced.join("\n"))
            }
            _ => {
                ToolRegistry::execute_and_record(
                    &req.tool,
                    &req.args,
                    workspace_root,
                    None,
                    Some(&self.ledger),
                    true,
                )
                .await
            }
        };

        let (success, output) = match result {
            Ok(out) => (true, out),
            Err(err) => (false, err.to_string()),
        };

        emit(AgentEvent::ToolResult {
            tool_name: req.tool.clone(),
            success,
            output: output.clone(),
        });
        Ok((success, output))
    }

    /// Execute a chat turn with streaming, cancellation checks, and bounded tool-call loops.
    pub async fn run_chat_turn<F>(
        &self,
        conversation_id: &str,
        user_prompt: &str,
        llm: &LlamaSidecarSupervisor,
        mut emit: F,
    ) -> Result<String>
    where
        F: FnMut(AgentEvent),
    {
        let run_token = CancellationToken::new();
        if let Ok(mut guard) = self.active_runs.lock() {
            if let Some(prev) = guard.insert(conversation_id.to_string(), run_token.clone()) {
                prev.cancel();
            }
        }
        emit(AgentEvent::StateChanged {
            state: AgentState::Planning,
        });

        self.conversations
            .append_message(conversation_id, "user", user_prompt)?;

        let workspace_root = self.config.data_dir.join("workspace");
        let now_epoch = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0);

        if let Ok(Some(cached)) = self.cache.get(user_prompt, now_epoch) {
            emit(AgentEvent::StateChanged {
                state: AgentState::Executing,
            });
            emit(AgentEvent::ContentDelta {
                text: cached.clone(),
            });
            let stored = self
                .conversations
                .append_message(conversation_id, "assistant", &cached)?;
            emit(AgentEvent::StateChanged {
                state: AgentState::Completed,
            });
            emit(AgentEvent::Done {
                message_id: stored.id.clone(),
            });
            return Ok(stored.id);
        }

        // Best-effort embedding probe for semantic memory/RAG ranking (graceful fallback if unsupported).
        let _prompt_embedding = llm.embed_texts(&[user_prompt.to_string()]).await.ok();

        let mut last_message_id = String::new();
        let mut used_tools = false;

        for _step in 0..MAX_TOOL_STEPS {
            if run_token.is_cancelled() {
                if let Ok(mut guard) = self.active_runs.lock() {
                    guard.remove(conversation_id);
                }
                emit(AgentEvent::StateChanged {
                    state: AgentState::Cancelled,
                });
                return Err(NexoraError::Llm("Run cancelled by user".into()));
            }

            let retrieved_tools = self.rag.retrieve_tools(user_prompt, 8)?;
            let memories = self.memories.search_fts(user_prompt, 4).unwrap_or_default();
            let doc_chunks: Vec<RagChunk> = self
                .rag
                .query(user_prompt, 6)
                .unwrap_or_default()
                .into_iter()
                .filter(|c| !c.source_path.starts_with("tool://"))
                .take(4)
                .collect();
            let skills_mgr = SkillManager::new(self.config.data_dir.join("skills"));
            let enabled_skills: Vec<_> = skills_mgr
                .list_with_state(&self.db)
                .unwrap_or_default()
                .into_iter()
                .filter(|s| s.enabled)
                .collect();
            let skills_xml = SkillManager::render_xml_prompt(&enabled_skills);
            let system_prompt = build_agent_system_prompt(
                &workspace_root,
                &retrieved_tools,
                &memories,
                &doc_chunks,
                &skills_xml,
            );
            let history = self.conversations.get_messages(conversation_id)?;
            let compacted = ContextCompactor::prepare_window(&self.db, conversation_id, &history, 8192)?;
            let mut chat_messages: Vec<ChatMessage> = Vec::with_capacity(compacted.len() + 1);
            if compacted.first().map(|m| m.role.as_str()) != Some("system") {
                chat_messages.push(ChatMessage {
                    role: "system".to_string(),
                    content: system_prompt,
                });
            }
            chat_messages.extend(compacted);

            emit(AgentEvent::StateChanged {
                state: AgentState::Executing,
            });

            let mut parser = ThinkingBlockParser::new();
            let raw_result = llm
                .stream_chat_completion(&chat_messages, |token| {
                    if run_token.is_cancelled() {
                        return;
                    }
                    let parsed = parser.push(token);
                    if !parsed.thinking.is_empty() {
                        emit(AgentEvent::ThinkingDelta {
                            text: parsed.thinking,
                        });
                    }
                    if !parsed.content.is_empty() {
                        emit(AgentEvent::ContentDelta {
                            text: parsed.content,
                        });
                    }
                })
                .await;

            let raw_full = match raw_result {
                Ok(text) => text,
                Err(err) => {
                    emit(AgentEvent::StateChanged {
                        state: AgentState::Failed,
                    });
                    emit(err.to_payload().into());
                    return Err(err);
                }
            };

            let tail = parser.finish();
            if !tail.thinking.is_empty() {
                emit(AgentEvent::ThinkingDelta {
                    text: tail.thinking,
                });
            }
            if !tail.content.is_empty() {
                emit(AgentEvent::ContentDelta { text: tail.content });
            }

            let stored = self
                .conversations
                .append_message(conversation_id, "assistant", &raw_full)?;
            last_message_id = stored.id;

            if let Some(tool_req) = parse_tool_call(&raw_full) {
                used_tools = true;
                let (_ok, output) = self
                    .execute_governed_tool_in_conversation(
                        conversation_id,
                        &tool_req,
                        &workspace_root,
                        &mut emit,
                    )
                    .await?;
                self.conversations.append_message(
                    conversation_id,
                    "user",
                    &format!("<tool_result tool=\"{}\">\n{}\n</tool_result>", tool_req.tool, output),
                )?;
                continue;
            }

            if !used_tools && !raw_full.trim().is_empty() {
                let _ = self.cache.put(user_prompt, &raw_full, now_epoch, 300);
            }

            break;
        }

        if let Ok(mut guard) = self.active_runs.lock() {
            guard.remove(conversation_id);
        }
        emit(AgentEvent::StateChanged {
            state: AgentState::Completed,
        });
        emit(AgentEvent::Done {
            message_id: last_message_id.clone(),
        });

        Ok(last_message_id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_tool_call_block() {
        let text = "Let me check.\n<tool_call>{\"tool\":\"fs_read\",\"args\":{\"path\":\"README.md\"}}</tool_call>";
        let req = parse_tool_call(text).unwrap();
        assert_eq!(req.tool, "fs_read");
        assert_eq!(req.args["path"], "README.md");
    }

    #[tokio::test]
    async fn approval_gate_allows_and_fails_closed_on_timeout() {
        let db = Database::open_in_memory().unwrap();
        let cfg = AppConfig::load_default().unwrap();
        let runtime = Arc::new(AgentRuntime::new(cfg, db));

        let ok = runtime
            .authorize_tool("fs_read", RiskTier::Tier0ReadOnly, "read file", Duration::from_secs(1), |_| {})
            .await
            .unwrap();
        assert!(ok);

        let denied = runtime
            .authorize_tool(
                "terminal",
                RiskTier::Tier2DestructiveOrExternal,
                "run cmd",
                Duration::from_millis(30),
                |_| {},
            )
            .await
            .unwrap();
        assert!(!denied);

        let rt_clone = Arc::clone(&runtime);
        let approved = runtime
            .authorize_tool(
                "fs_write",
                RiskTier::Tier1WorkspaceWrite,
                "write file",
                Duration::from_secs(2),
                move |ev| {
                    if let AgentEvent::ToolApprovalRequired { request_id, .. } = ev {
                        assert!(rt_clone.resolve_tool_approval(&request_id, true));
                    }
                },
            )
            .await
            .unwrap();
        assert!(approved);
    }
}
