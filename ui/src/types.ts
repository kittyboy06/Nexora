export type OperatingMode = "autopilot" | "supervised" | "collaborative" | "chat";

export type ObjectiveState =
  | "created"
  | "clarifying"
  | "planning"
  | "awaiting_plan_approval"
  | "ready"
  | "running"
  | "paused"
  | "waiting_approval"
  | "blocked"
  | "verifying"
  | "completed"
  | "partially_completed"
  | "unverified"
  | "failed"
  | "cancelled";

export type StepState =
  | "pending"
  | "ready"
  | "running"
  | "waiting_approval"
  | "blocked"
  | "unverified"
  | "succeeded"
  | "failed"
  | "skipped"
  | "cancelled";

export type RiskTier = "low" | "medium" | "high";

export interface Objective {
  id: string;
  title: string;
  description: string;
  acceptance_criteria: string[];
  constraints: string[];
  workspace_scope: string;
  operating_mode: OperatingMode;
  status: ObjectiveState;
  active_plan_version: number | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface PlanVersion {
  id: string;
  objective_id: string;
  version: number;
  reason: string;
  approved: boolean;
  approved_by: string | null;
  created_at: string;
}

export interface TaskStep {
  id: string;
  plan_id: string;
  objective_id: string;
  goal: string;
  description: string;
  dependencies: string[];
  risk_tier: RiskTier;
  status: StepState;
  version: number;
}

export interface Approval {
  id: string;
  objective_id: string;
  step_id: string | null;
  action_summary: string;
  target: string;
  risk_tier: RiskTier;
  matched_policy: string;
  consequences: string;
  status: "pending" | "granted" | "rejected" | "expired";
  decided_by: string | null;
  created_at: string;
}

export interface Evidence {
  id: string;
  objective_id: string;
  step_id: string | null;
  kind: string;
  summary: string;
  verified: boolean;
  created_at: string;
}

export interface EventEnvelope {
  event_id: string;
  event_type: string;
  occurred_at: string;
  producer: string;
  aggregate_type: string;
  aggregate_id: string;
  objective_id: string | null;
  sequence: number;
  payload: Record<string, unknown>;
}

export interface ObjectiveDetail {
  objective: Objective;
  plans: PlanVersion[];
  steps: TaskStep[];
  approvals: Approval[];
  evidence: Evidence[];
}

export interface HealthResponse {
  status: string;
  version: string;
  database: string;
}
