use nexora_domain::{Approval, ApprovalStatus, OperatingMode, RiskTier, StepId};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PolicyDecision {
    Allow,
    RequireApproval {
        matched_policy: String,
        consequences: String,
    },
    Deny {
        reason: String,
    },
}

#[derive(Debug, Clone)]
pub struct PolicyRequest<'a> {
    pub tool_id: &'a str,
    pub tool_registered: bool,
    pub side_effects: bool,
    pub risk_tier: RiskTier,
    pub operating_mode: OperatingMode,
    pub workspace_scope: &'a Path,
    pub target_path: Option<&'a Path>,
    pub step_id: Option<StepId>,
    pub approvals: &'a [Approval],
}

/// Deterministic policy evaluator. Model output can never override these rules.
#[derive(Debug, Default, Clone)]
pub struct PolicyEngine;

impl PolicyEngine {
    pub fn evaluate(&self, req: &PolicyRequest<'_>) -> PolicyDecision {
        // 1. Default-deny unregistered tools
        if !req.tool_registered {
            return PolicyDecision::Deny {
                reason: format!("tool '{}' is not registered", req.tool_id),
            };
        }

        // 2. Chat mode forbids side effects
        if req.operating_mode == OperatingMode::Chat && req.side_effects {
            return PolicyDecision::Deny {
                reason: "side-effecting tools are prohibited in chat mode".into(),
            };
        }

        // 3. Path canonicalization & symlink-escape / traversal guard
        if let Some(target) = req.target_path
            && let Err(reason) = ensure_within_workspace(req.workspace_scope, target)
        {
            return PolicyDecision::Deny { reason };
        }

        // 4. Exact-action approval check for Medium/High risk or side effects
        let target_str = req
            .target_path
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default();

        let has_exact_approval = req.approvals.iter().any(|a| {
            a.status == ApprovalStatus::Granted
                && a.target == target_str
                && a.step_id == req.step_id
        });

        match req.risk_tier {
            RiskTier::Low if !req.side_effects => PolicyDecision::Allow,
            RiskTier::Low => {
                if req.operating_mode == OperatingMode::Autopilot || has_exact_approval {
                    PolicyDecision::Allow
                } else {
                    PolicyDecision::RequireApproval {
                        matched_policy: "m2.side_effect_requires_approval".into(),
                        consequences: format!("Tool '{}' may modify state at '{}'", req.tool_id, target_str),
                    }
                }
            }
            RiskTier::Medium => {
                if has_exact_approval {
                    PolicyDecision::Allow
                } else {
                    PolicyDecision::RequireApproval {
                        matched_policy: "m2.medium_risk_approval".into(),
                        consequences: format!("Medium-risk action '{}' on '{}'", req.tool_id, target_str),
                    }
                }
            }
            RiskTier::High => {
                if has_exact_approval {
                    PolicyDecision::Allow
                } else {
                    PolicyDecision::RequireApproval {
                        matched_policy: "m2.high_risk_explicit_approval".into(),
                        consequences: format!("High-risk action '{}' on '{}'", req.tool_id, target_str),
                    }
                }
            }
        }
    }
}

/// Canonicalize workspace and target paths to prevent `..` traversal and symlink escapes.
pub fn ensure_within_workspace(workspace: &Path, target: &Path) -> Result<PathBuf, String> {
    let canon_ws = std::fs::canonicalize(workspace).map_err(|e| {
        format!(
            "workspace '{}' could not be canonicalized: {e}",
            workspace.display()
        )
    })?;

    let resolved = if target.is_absolute() {
        target.to_path_buf()
    } else {
        canon_ws.join(target)
    };

    let canon_target = std::fs::canonicalize(&resolved).map_err(|e| {
        format!(
            "target path '{}' could not be canonicalized: {e}",
            resolved.display()
        )
    })?;

    if !canon_target.starts_with(&canon_ws) {
        return Err(format!(
            "path escape blocked: '{}' is outside workspace '{}'",
            canon_target.display(),
            canon_ws.display()
        ));
    }

    Ok(canon_target)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn denies_unregistered_tool_and_path_traversal() {
        let dir = std::env::temp_dir().join(format!("nexora_policy_test_{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let engine = PolicyEngine;

        let unregistered = engine.evaluate(&PolicyRequest {
            tool_id: "shell.exec",
            tool_registered: false,
            side_effects: true,
            risk_tier: RiskTier::High,
            operating_mode: OperatingMode::Autopilot,
            workspace_scope: &dir,
            target_path: None,
            step_id: None,
            approvals: &[],
        });
        assert!(matches!(unregistered, PolicyDecision::Deny { .. }));

        let traversal = engine.evaluate(&PolicyRequest {
            tool_id: "fs.read",
            tool_registered: true,
            side_effects: false,
            risk_tier: RiskTier::Low,
            operating_mode: OperatingMode::Supervised,
            workspace_scope: &dir,
            target_path: Some(Path::new("..")),
            step_id: None,
            approvals: &[],
        });
        assert!(matches!(traversal, PolicyDecision::Deny { .. }));

        let _ = std::fs::remove_dir_all(&dir);
    }
}
