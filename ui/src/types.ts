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

export interface Conversation {
  id: string;
  title: string;
  exclude_from_learning: boolean;
  archived: boolean;
  deleted: boolean;
  created_at: string;
  updated_at: string;
}

export interface ArchiveMessage {
  id: string;
  conversation_id: string;
  seq_order: number;
  role: string;
  content: string;
  model_id: string | null;
  created_at: string;
}

export interface ChatTurnResponse {
  conversation_id: string;
  user_message: ArchiveMessage;
  assistant_message: ArchiveMessage;
  latency_ms: number;
}

export interface CombinedLearning {
  summary: string;
  version: number;
  updated_at: string;
}

export interface MemoryItem {
  id: string;
  category: string;
  statement: string;
  source_type: string;
  confidence: number;
  scope: string;
  status: string;
  version: number;
  created_at: string;
}

export interface PolicyRule {
  id: string;
  title: string;
  domain: string;
  statement: string;
  effect: string;
  priority: number;
  scope: string;
  enabled: boolean;
  immutable: boolean;
  version: number;
}

export type UserRole = "owner" | "admin" | "user";

export interface DailyTokenUsage {
  day: string;
  tokens: number;
}

export interface UserAccount {
  id: string;
  username: string;
  email?: string | null;
  role: UserRole;
  disabled: boolean;
  tokens_used: number;
  today_tokens_used: number;
  created_at: string;
}

export interface PairedDevice {
  id: string;
  user_id: string;
  device_name: string;
  platform: string;
  revoked: boolean;
  last_seen_at: string;
  created_at: string;
}

export interface AuthSessionResponse {
  access_token: string;
  refresh_token: string;
  user: UserAccount;
  device: PairedDevice | null;
}

export interface AuthMeResponse {
  user: UserAccount;
  devices: PairedDevice[];
  daily_tokens: DailyTokenUsage[];
}

export interface EmbeddingStatus {
  running: boolean;
  healthy: boolean;
  models_dir: string;
  model_id: string;
  model_path: string;
  port: number;
  compute_backend: "auto" | "cuda" | "cpu";
  active_backend: string;
  discovered_models: DiscoveredModel[];
}

export interface BrowseEntry {
  name: string;
  path: string;
  size_bytes: number;
}

export interface BrowseResponse {
  current_path: string;
  parent_path: string | null;
  directories: BrowseEntry[];
  gguf_files: BrowseEntry[];
}

export interface RagKindCount {
  source_kind: string;
  count: number;
}

export interface RagStats {
  total_chunks: number;
  by_kind: RagKindCount[];
}

export interface RagStatusResponse {
  sidecar: EmbeddingStatus;
  stats: RagStats;
}

export interface RagHit {
  chunk_id: string;
  source_kind: string;
  source_id: string;
  title: string;
  snippet: string;
  rrf_score: number;
  fts_rank: number | null;
  vec_score: number | null;
}

export interface DiscoveredModel {
  path: string;
  name: string;
  size_bytes: number;
}

export interface SidecarStatus {
  running: boolean;
  healthy: boolean;
  compute_backend: "auto" | "cuda" | "cpu";
  active_backend: string;
  nvidia_gpu_detected: boolean;
  binary_path: string;
  models_dir: string;
  model_path: string;
  model_id: string;
  quantization: "Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS";
  context_size: number;
  port: number;
  gpu_layers: number;
  available_models: string[];
  discovered_models: DiscoveredModel[];
}

export interface RuntimeStatus {
  runtime_dir: string;
  embedded_bundled: boolean;
  embedded_installed: boolean;
  cpu_installed: boolean;
  cuda_installed: boolean;
  active_binary: string;
  active_backend: string;
  nvidia_gpu_detected: boolean;
  default_tag: string;
  installed_cpu_tag: string | null;
  installed_cuda_tag: string | null;
}
