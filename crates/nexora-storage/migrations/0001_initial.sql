-- 0001_initial.sql: NEXORA 2.0 M1 Durable Core Schema

CREATE TABLE IF NOT EXISTS objectives (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    acceptance_criteria_json TEXT NOT NULL,
    constraints_json TEXT NOT NULL,
    workspace_scope TEXT NOT NULL,
    operating_mode TEXT NOT NULL,
    status TEXT NOT NULL,
    active_plan_version INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_versions (
    id TEXT PRIMARY KEY,
    objective_id TEXT NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    reason TEXT NOT NULL,
    approved INTEGER NOT NULL DEFAULT 0,
    approved_by TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(objective_id, version)
);

CREATE TABLE IF NOT EXISTS task_steps (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plan_versions(id) ON DELETE CASCADE,
    objective_id TEXT NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    goal TEXT NOT NULL,
    description TEXT NOT NULL,
    expected_inputs_json TEXT NOT NULL,
    expected_outputs_json TEXT NOT NULL,
    model_role TEXT,
    candidate_skills_json TEXT NOT NULL,
    tool_capabilities_json TEXT NOT NULL,
    risk_tier TEXT NOT NULL,
    workspace_scope TEXT NOT NULL,
    acceptance_checks_json TEXT NOT NULL,
    retry_budget INTEGER NOT NULL DEFAULT 2,
    retry_count INTEGER NOT NULL DEFAULT 0,
    timeout_secs INTEGER NOT NULL DEFAULT 300,
    status TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS step_dependencies (
    step_id TEXT NOT NULL REFERENCES task_steps(id) ON DELETE CASCADE,
    depends_on_step_id TEXT NOT NULL REFERENCES task_steps(id) ON DELETE CASCADE,
    PRIMARY KEY (step_id, depends_on_step_id),
    CHECK (step_id != depends_on_step_id)
);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    objective_id TEXT NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    step_id TEXT REFERENCES task_steps(id) ON DELETE CASCADE,
    action_summary TEXT NOT NULL,
    target TEXT NOT NULL,
    risk_tier TEXT NOT NULL,
    matched_policy TEXT NOT NULL,
    consequences TEXT NOT NULL,
    status TEXT NOT NULL,
    decided_by TEXT,
    decided_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    objective_id TEXT NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    step_id TEXT REFERENCES task_steps(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    path_or_ref TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    objective_id TEXT NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    step_id TEXT REFERENCES task_steps(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    artifact_id TEXT REFERENCES artifacts(id) ON DELETE SET NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    producer TEXT NOT NULL,
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    objective_id TEXT REFERENCES objectives(id) ON DELETE CASCADE,
    conversation_id TEXT,
    correlation_id TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_objective_seq ON events(objective_id, sequence);
CREATE INDEX IF NOT EXISTS idx_steps_objective ON task_steps(objective_id, plan_id);
CREATE INDEX IF NOT EXISTS idx_approvals_objective_status ON approvals(objective_id, status);
