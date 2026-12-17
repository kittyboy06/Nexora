use serde::{Deserialize, Serialize};

/// Risk classification for tool invocations.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub enum RiskTier {
    /// Read-only operations strictly inside the workspace.
    Tier0ReadOnly,
    /// File creations/modifications strictly inside the workspace.
    Tier1WorkspaceWrite,
    /// Terminal commands, deletions, or operations outside the workspace.
    Tier2DestructiveOrExternal,
}

/// Decision returned by [`PermissionAuthority`] before executing a tool.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum PermissionDecision {
    Allow,
    PromptUser { tier: RiskTier, reason: String },
    Deny { reason: String },
}

/// Policy engine governing tool execution (fail-closed by default).
pub trait PermissionAuthority: Send + Sync {
    fn evaluate(&self, tool_name: &str, tier: RiskTier, summary: &str) -> PermissionDecision;
}

/// Default fail-closed permission policy:
/// - Tier 0 (read-only) auto-allows.
/// - Tier 1 & Tier 2 require explicit user approval.
#[derive(Debug, Default, Clone, Copy)]
pub struct DefaultPermissionPolicy;

impl PermissionAuthority for DefaultPermissionPolicy {
    fn evaluate(&self, tool_name: &str, tier: RiskTier, summary: &str) -> PermissionDecision {
        match tier {
            RiskTier::Tier0ReadOnly => PermissionDecision::Allow,
            RiskTier::Tier1WorkspaceWrite => PermissionDecision::PromptUser {
                tier,
                reason: format!("Tool '{tool_name}' requests workspace write: {summary}"),
            },
            RiskTier::Tier2DestructiveOrExternal => PermissionDecision::PromptUser {
                tier,
                reason: format!("Tool '{tool_name}' requests elevated action: {summary}"),
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fail_closed_policy_requires_prompt_for_tier1_and_tier2() {
        let policy = DefaultPermissionPolicy;
        assert_eq!(
            policy.evaluate("fs_read", RiskTier::Tier0ReadOnly, "read src/main.rs"),
            PermissionDecision::Allow
        );
        assert!(matches!(
            policy.evaluate("fs_write", RiskTier::Tier1WorkspaceWrite, "write foo.txt"),
            PermissionDecision::PromptUser {
                tier: RiskTier::Tier1WorkspaceWrite,
                ..
            }
        ));
        assert!(matches!(
            policy.evaluate("terminal", RiskTier::Tier2DestructiveOrExternal, "cargo test"),
            PermissionDecision::PromptUser {
                tier: RiskTier::Tier2DestructiveOrExternal,
                ..
            }
        ));
    }
}
