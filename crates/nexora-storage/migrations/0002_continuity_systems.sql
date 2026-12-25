-- 0002_continuity_systems.sql: Conversation Archive, Personalization Engine, Behavioral Brain

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    exclude_from_learning INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq_order INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    objective_id TEXT REFERENCES objectives(id) ON DELETE SET NULL,
    step_id TEXT REFERENCES task_steps(id) ON DELETE SET NULL,
    model_id TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conv_seq ON messages(conversation_id, seq_order);

CREATE TABLE IF NOT EXISTS memory_items (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    statement TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_ref TEXT,
    confidence REAL NOT NULL,
    scope TEXT NOT NULL,
    scope_ref TEXT,
    status TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    superseded_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_confirmed_at TEXT
);

CREATE TABLE IF NOT EXISTS memory_versions (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    statement TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_rules (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    statement TEXT NOT NULL,
    effect TEXT NOT NULL,
    priority INTEGER NOT NULL,
    scope TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    immutable INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    rationale TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Seed core immutable NEXORA behavioral invariants
INSERT OR IGNORE INTO policy_rules (
    id, title, domain, statement, effect, priority, scope, enabled, immutable, version, rationale, created_at, updated_at
) VALUES
(
    'core.no_fabricated_completion',
    'Never fabricate execution or completion',
    'core_invariants',
    'Never claim a tool executed, a file was read, or a task succeeded without verified runtime evidence.',
    'deny',
    1000,
    'system',
    1,
    1,
    1,
    'Prevents false completion claims.',
    '2026-12-25T00:00:00Z',
    '2026-12-25T00:00:00Z'
),
(
    'core.deny_unregistered_side_effects',
    'Default-deny unregistered or unscoped side effects',
    'permissions',
    'Only registered tools within approved workspace boundaries may execute.',
    'deny',
    950,
    'system',
    1,
    1,
    1,
    'Enforces least-privilege execution.',
    '2026-12-25T00:00:00Z',
    '2026-12-25T00:00:00Z'
),
(
    'core.approval_before_high_risk',
    'Explicit approval required for medium/high-risk side effects',
    'approval_matrix',
    'Actions with medium or high risk require exact-action user approval before execution.',
    'require_approval',
    900,
    'system',
    1,
    1,
    1,
    'Protects user files, credentials, and system state.',
    '2026-12-25T00:00:00Z',
    '2026-12-25T00:00:00Z'
);
