use crate::{
    ApprovalId, ApprovalStatus, ArtifactId, EvidenceId, ObjectiveId, ObjectiveState, OperatingMode,
    PlanId, RiskTier, StepId, StepState,
};
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

/// Top-level user objective tracked durably in storage.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Objective {
    pub id: ObjectiveId,
    pub title: String,
    pub description: String,
    pub acceptance_criteria: Vec<String>,
    pub constraints: Vec<String>,
    pub workspace_scope: String,
    pub operating_mode: OperatingMode,
    pub status: ObjectiveState,
    pub active_plan_version: Option<i64>,
    pub version: i64,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
}

/// Versioned DAG plan for an objective.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlanVersion {
    pub id: PlanId,
    pub objective_id: ObjectiveId,
    pub version: i64,
    pub reason: String,
    pub approved: bool,
    pub approved_by: Option<String>,
    pub created_at: DateTime<Utc>,
}

/// Individual step in a PlanVersion DAG.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskStep {
    pub id: StepId,
    pub plan_id: PlanId,
    pub objective_id: ObjectiveId,
    pub goal: String,
    pub description: String,
    pub dependencies: Vec<StepId>,
    pub expected_inputs: Vec<String>,
    pub expected_outputs: Vec<String>,
    pub model_role: Option<String>,
    pub candidate_skills: Vec<String>,
    pub tool_capabilities: Vec<String>,
    pub risk_tier: RiskTier,
    pub workspace_scope: String,
    pub acceptance_checks: Vec<String>,
    pub retry_budget: i32,
    pub retry_count: i32,
    pub timeout_secs: i64,
    pub status: StepState,
    pub version: i64,
    pub created_at: DateTime<Utc>,
    pub updated_at: DateTime<Utc>,
}

/// Exact-action approval request persisted across restarts.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Approval {
    pub id: ApprovalId,
    pub objective_id: ObjectiveId,
    pub step_id: Option<StepId>,
    pub action_summary: String,
    pub target: String,
    pub risk_tier: RiskTier,
    pub matched_policy: String,
    pub consequences: String,
    pub status: ApprovalStatus,
    pub decided_by: Option<String>,
    pub decided_at: Option<DateTime<Utc>>,
    pub created_at: DateTime<Utc>,
}

/// Verifiable artifact produced during execution.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Artifact {
    pub id: ArtifactId,
    pub objective_id: ObjectiveId,
    pub step_id: Option<StepId>,
    pub name: String,
    pub path_or_ref: String,
    pub sha256: String,
    pub size_bytes: i64,
    pub created_at: DateTime<Utc>,
}

/// Observable verification evidence attached to a step or objective.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Evidence {
    pub id: EvidenceId,
    pub objective_id: ObjectiveId,
    pub step_id: Option<StepId>,
    pub kind: String,
    pub summary: String,
    pub artifact_id: Option<ArtifactId>,
    pub verified: bool,
    pub created_at: DateTime<Utc>,
}
