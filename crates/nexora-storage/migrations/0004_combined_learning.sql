CREATE TABLE IF NOT EXISTS combined_learning (
    id TEXT PRIMARY KEY,
    summary TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
