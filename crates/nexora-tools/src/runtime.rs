use crate::ToolRegistry;
use nexora_domain::{Approval, OperatingMode, StepId};
use nexora_policy::{ensure_within_workspace, PolicyDecision, PolicyEngine, PolicyRequest};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use thiserror::Error;

#[derive(Debug, Error)]
pub enum ToolError {
    #[error("validation error: {0}")]
    Validation(String),

    #[error("policy denied: {0}")]
    PolicyDenied(String),

    #[error("approval required: {matched_policy}")]
    ApprovalRequired {
        matched_policy: String,
        consequences: String,
        target: String,
    },

    #[error("execution error: {0}")]
    Execution(#[from] std::io::Error),
}

#[derive(Debug, Clone)]
pub struct ToolInvocation<'a> {
    pub tool_id: &'a str,
    pub arguments: Value,
    pub workspace_scope: &'a Path,
    pub operating_mode: OperatingMode,
    pub step_id: Option<StepId>,
    pub approvals: &'a [Approval],
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExecutionOutcome {
    pub tool_id: String,
    pub output: Value,
    pub truncated: bool,
}

/// Controlled execution runtime: validates arguments, enforces policy, and executes scoped tools.
#[derive(Clone)]
pub struct ExecutionRuntime {
    registry: ToolRegistry,
    policy: PolicyEngine,
}

impl ExecutionRuntime {
    pub fn new(registry: ToolRegistry) -> Self {
        Self {
            registry,
            policy: PolicyEngine,
        }
    }

    pub fn registry(&self) -> &ToolRegistry {
        &self.registry
    }

    pub fn execute(&self, inv: ToolInvocation<'_>) -> Result<ExecutionOutcome, ToolError> {
        let desc = self.registry.get(inv.tool_id);
        let raw_path = inv
            .arguments
            .get("path")
            .and_then(|v| v.as_str())
            .ok_or_else(|| ToolError::Validation("missing required string field 'path'".into()))?;
        let target_path = PathBuf::from(raw_path);

        let decision = self.policy.evaluate(&PolicyRequest {
            tool_id: inv.tool_id,
            tool_registered: desc.is_some(),
            side_effects: desc.map(|d| d.side_effects).unwrap_or(true),
            risk_tier: desc.map(|d| d.risk_tier).unwrap_or(nexora_domain::RiskTier::High),
            operating_mode: inv.operating_mode,
            workspace_scope: inv.workspace_scope,
            target_path: Some(&target_path),
            step_id: inv.step_id,
            approvals: inv.approvals,
        });

        match decision {
            PolicyDecision::Deny { reason } => return Err(ToolError::PolicyDenied(reason)),
            PolicyDecision::RequireApproval {
                matched_policy,
                consequences,
            } => {
                return Err(ToolError::ApprovalRequired {
                    matched_policy,
                    consequences,
                    target: raw_path.to_string(),
                });
            }
            PolicyDecision::Allow => {}
        }

        let desc = desc.expect("registered tool checked above");
        let safe_target = ensure_within_workspace(inv.workspace_scope, &target_path)
            .map_err(ToolError::PolicyDenied)?;

        match inv.tool_id {
            "fs.list" => exec_fs_list(&safe_target, desc.max_output_bytes),
            "fs.read" => {
                let max_bytes = inv
                    .arguments
                    .get("max_bytes")
                    .and_then(|v| v.as_u64())
                    .map(|n| (n as usize).min(desc.max_output_bytes))
                    .unwrap_or(desc.max_output_bytes);
                exec_fs_read(&safe_target, max_bytes)
            }
            "fs.search" => {
                let query = inv
                    .arguments
                    .get("query")
                    .and_then(|v| v.as_str())
                    .ok_or_else(|| ToolError::Validation("missing required 'query'".into()))?;
                exec_fs_search(&safe_target, query, desc.max_output_bytes)
            }
            other => Err(ToolError::PolicyDenied(format!("unsupported tool '{other}'"))),
        }
    }
}

fn exec_fs_list(dir: &Path, _max_bytes: usize) -> Result<ExecutionOutcome, ToolError> {
    let mut entries = Vec::new();
    for entry in std::fs::read_dir(dir)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().to_string();
        let is_dir = entry.file_type()?.is_dir();
        entries.push(json!({ "name": name, "is_dir": is_dir }));
        if entries.len() >= 200 {
            break;
        }
    }
    Ok(ExecutionOutcome {
        tool_id: "fs.list".to_string(),
        output: json!({ "entries": entries }),
        truncated: entries.len() >= 200,
    })
}

fn exec_fs_read(file: &Path, max_bytes: usize) -> Result<ExecutionOutcome, ToolError> {
    let bytes = std::fs::read(file)?;
    let truncated = bytes.len() > max_bytes;
    let slice = if truncated { &bytes[..max_bytes] } else { &bytes };
    let content = String::from_utf8_lossy(slice).to_string();
    Ok(ExecutionOutcome {
        tool_id: "fs.read".to_string(),
        output: json!({ "content": content, "bytes": slice.len() }),
        truncated,
    })
}

fn exec_fs_search(dir: &Path, query: &str, max_bytes: usize) -> Result<ExecutionOutcome, ToolError> {
    let mut matches = Vec::new();
    let mut total_bytes = 0usize;
    if dir.is_file() {
        search_file(dir, query, &mut matches, &mut total_bytes, max_bytes)?;
    } else {
        for entry in std::fs::read_dir(dir)? {
            let entry = entry?;
            let path = entry.path();
            if path.is_file() {
                search_file(&path, query, &mut matches, &mut total_bytes, max_bytes)?;
            }
            if total_bytes >= max_bytes || matches.len() >= 100 {
                break;
            }
        }
    }
    Ok(ExecutionOutcome {
        tool_id: "fs.search".to_string(),
        output: json!({ "matches": matches }),
        truncated: total_bytes >= max_bytes || matches.len() >= 100,
    })
}

fn search_file(
    path: &Path,
    query: &str,
    matches: &mut Vec<Value>,
    total_bytes: &mut usize,
    max_bytes: usize,
) -> Result<(), std::io::Error> {
    let Ok(text) = std::fs::read_to_string(path) else {
        return Ok(());
    };
    for (idx, line) in text.lines().enumerate() {
        if line.contains(query) {
            let item = json!({
                "file": path.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default(),
                "line": idx + 1,
                "text": line,
            });
            *total_bytes += line.len();
            matches.push(item);
            if *total_bytes >= max_bytes || matches.len() >= 100 {
                break;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn executes_readonly_tools_and_blocks_escape() {
        let dir = std::env::temp_dir().join(format!("nexora_tools_test_{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        std::fs::write(dir.join("hello.txt"), "NEXORA 2.0 test line\n").unwrap();

        let runtime = ExecutionRuntime::new(ToolRegistry::m2_readonly());
        let res = runtime
            .execute(ToolInvocation {
                tool_id: "fs.read",
                arguments: json!({ "path": "hello.txt" }),
                workspace_scope: &dir,
                operating_mode: OperatingMode::Supervised,
                step_id: None,
                approvals: &[],
            })
            .unwrap();
        assert_eq!(res.output["content"], "NEXORA 2.0 test line\n");

        let blocked = runtime.execute(ToolInvocation {
            tool_id: "fs.read",
            arguments: json!({ "path": "../outside.txt" }),
            workspace_scope: &dir,
            operating_mode: OperatingMode::Supervised,
            step_id: None,
            approvals: &[],
        });
        assert!(matches!(blocked, Err(ToolError::PolicyDenied(_))));

        let _ = std::fs::remove_dir_all(&dir);
    }
}
