use std::collections::HashMap;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::sync::oneshot;
use uuid::Uuid;

use nexora_core::{
    AppConfig, Database, DefaultPermissionPolicy, ErrorPayload, NexoraError, PermissionAuthority,
    PermissionDecision, Result, RiskTier,
};
use nexora_llm::{ChatMessage, LlamaSidecarSupervisor};

use crate::conversation::ConversationStore;
use crate::memory::MemoryStore;
use crate::rag::RagPipeline;
use crate::research::ResearchService;
use crate::scheduler::SchedulerService;
use crate::thinking::ThinkingBlockParser;
use crate::tools::{FilesystemTool, TerminalTool};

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
pub fn parse_tool_call(text: &str) -> Option<ToolCallRequest> {
    let start = text.find("<tool_call>")?;
    let rest = &text[start + "<tool_call>".len()..];
    let end = rest.find("</tool_call>")?;
    let json_str = rest[..end].trim();
    serde_json::from_str::<ToolCallRequest>(json_str).ok()
}

/// Top-level agent runtime coordinating conversations, permissions, tools, and local LLM inference.
pub struct AgentRuntime {
    pub config: AppConfig,
    pub conversations: ConversationStore,
    pub memories: MemoryStore,
    pub rag: RagPipeline,
    pub scheduler: SchedulerService,
    pending_approvals: Arc<Mutex<HashMap<String, oneshot::Sender<bool>>>>,
    cancel_flag: Arc<AtomicBool>,
}

impl AgentRuntime {
    pub fn new(config: AppConfig, db: Database) -> Self {
        Self {
            config,
            conversations: ConversationStore::new(db.clone()),
            memories: MemoryStore::new(db.clone()),
            rag: RagPipeline::new(db.clone()),
            scheduler: SchedulerService::new(db),
            pending_approvals: Arc::new(Mutex::new(HashMap::new())),
            cancel_flag: Arc::new(AtomicBool::new(false)),
        }
    }

    /// Signal any active run to cancel cleanly.
    pub fn cancel_active_run(&self) {
        self.cancel_flag.store(true, Ordering::SeqCst);
    }

    /// Evaluate a tool request against [`DefaultPermissionPolicy`], prompting the user
    /// for Tier 1/2 actions and failing closed (denying) on timeout or channel drop.
    pub async fn authorize_tool<F>(
        &self,
        tool_name: &str,
        tier: RiskTier,
        summary: &str,
        timeout: Duration,
        mut emit: F,
    ) -> Result<bool>
    where
        F: FnMut(AgentEvent),
    {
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
                    guard.insert(request_id.clone(), tx);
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
        if let Ok(mut guard) = self.pending_approvals.lock()
            && let Some(tx) = guard.remove(request_id)
        {
            return tx.send(approved).is_ok();
        }
        false
    }

    /// Execute a governed tool call (`fs_read`, `fs_write`, `fs_list`, `terminal`, `web_fetch`)
    /// behind [`Self::authorize_tool`].
    pub async fn execute_governed_tool<F>(
        &self,
        req: &ToolCallRequest,
        workspace_root: &Path,
        mut emit: F,
    ) -> Result<(bool, String)>
    where
        F: FnMut(AgentEvent),
    {
        let (tier, summary) = match req.tool.as_str() {
            "fs_read" | "fs_list" => (
                RiskTier::Tier0ReadOnly,
                format!("Read workspace path {:?}", req.args.get("path")),
            ),
            "fs_write" => (
                RiskTier::Tier1WorkspaceWrite,
                format!("Write workspace path {:?}", req.args.get("path")),
            ),
            "terminal" => (
                RiskTier::Tier2DestructiveOrExternal,
                format!("Run command {:?}", req.args.get("command")),
            ),
            "web_fetch" => (
                RiskTier::Tier2DestructiveOrExternal,
                format!("Fetch URL {:?}", req.args.get("url")),
            ),
            other => {
                return Ok((false, format!("Unknown tool: {other}")));
            }
        };

        let approved = self
            .authorize_tool(&req.tool, tier, &summary, Duration::from_secs(60), &mut emit)
            .await?;

        if !approved {
            let msg = format!("Tool '{}' denied by user or policy timeout", req.tool);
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
            "fs_read" => {
                let path = req.args.get("path").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace_root)?.read_file(Path::new(path))
            }
            "fs_list" => {
                let path = req.args.get("path").and_then(|v| v.as_str()).unwrap_or(".");
                FilesystemTool::new(workspace_root)?
                    .list_dir(Path::new(path))
                    .map(|entries| entries.join("\n"))
            }
            "fs_write" => {
                let path = req.args.get("path").and_then(|v| v.as_str()).unwrap_or("");
                let content = req.args.get("content").and_then(|v| v.as_str()).unwrap_or("");
                FilesystemTool::new(workspace_root)?
                    .write_file(Path::new(path), content)
                    .map(|p| format!("Wrote {}", p.display()))
            }
            "terminal" => {
                let cmd = req.args.get("command").and_then(|v| v.as_str()).unwrap_or("");
                let tool = TerminalTool::new(workspace_root, Duration::from_secs(30));
                tool.execute(cmd)
                    .await
                    .map(|o| format!("exit={} truncated={}\n{}", o.exit_code, o.truncated, o.stdout))
            }
            "web_fetch" => {
                let url = req.args.get("url").and_then(|v| v.as_str()).unwrap_or("");
                ResearchService::new().fetch_fenced(url).await
            }
            _ => unreachable!(),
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
        self.cancel_flag.store(false, Ordering::SeqCst);
        emit(AgentEvent::StateChanged {
            state: AgentState::Planning,
        });

        self.conversations
            .append_message(conversation_id, "user", user_prompt)?;

        let workspace_root = self.config.data_dir.join("workspace");
        let mut last_message_id = String::new();

        for _step in 0..MAX_TOOL_STEPS {
            if self.cancel_flag.load(Ordering::SeqCst) {
                emit(AgentEvent::StateChanged {
                    state: AgentState::Cancelled,
                });
                return Err(NexoraError::Llm("Run cancelled by user".into()));
            }

            let history = self.conversations.get_messages(conversation_id)?;
            let chat_messages: Vec<ChatMessage> = history
                .into_iter()
                .map(|m| ChatMessage {
                    role: m.role,
                    content: m.content,
                })
                .collect();

            emit(AgentEvent::StateChanged {
                state: AgentState::Executing,
            });

            let mut parser = ThinkingBlockParser::new();
            let raw_result = llm
                .stream_chat_completion(&chat_messages, |token| {
                    if self.cancel_flag.load(Ordering::SeqCst) {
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
                let (_ok, output) = self
                    .execute_governed_tool(&tool_req, &workspace_root, &mut emit)
                    .await?;
                self.conversations.append_message(
                    conversation_id,
                    "user",
                    &format!("<tool_result tool=\"{}\">\n{}\n</tool_result>", tool_req.tool, output),
                )?;
                continue;
            }

            break;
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
