"""SQLite connection manager and schema setup for NEXORA Scheduler."""

from pathlib import Path

from backend.app.core.sqlite import BaseSqliteDatabase

INIT_SQL = """
CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    prompt_template TEXT NOT NULL,
    model_profile_id TEXT,
    trigger_type TEXT NOT NULL,
    trigger_expression TEXT NOT NULL,
    timezone TEXT NOT NULL,
    status TEXT NOT NULL,
    missed_run_policy TEXT NOT NULL,
    concurrency_policy TEXT NOT NULL,
    max_instances INTEGER NOT NULL DEFAULT 1,
    retry_grace_seconds INTEGER NOT NULL DEFAULT 300,
    next_run_at TEXT,
    last_run_at TEXT,
    template_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_runs (
    run_id TEXT PRIMARY KEY,
    schedule_id TEXT NOT NULL,
    task_id TEXT,
    run_key TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL,
    scheduled_for TEXT NOT NULL,
    dispatched_at TEXT NOT NULL,
    finished_at TEXT,
    error_message TEXT,
    FOREIGN KEY(schedule_id) REFERENCES schedules(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_schedules_next_run ON schedules(next_run_at) WHERE status = 'ACTIVE';
CREATE INDEX IF NOT EXISTS idx_schedules_status ON schedules(status);
CREATE INDEX IF NOT EXISTS idx_schedule_runs_schedule_id ON schedule_runs(schedule_id);
CREATE INDEX IF NOT EXISTS idx_schedule_runs_status ON schedule_runs(status);
CREATE INDEX IF NOT EXISTS idx_schedule_runs_scheduled_for ON schedule_runs(scheduled_for);
"""


class SchedulerDatabase(BaseSqliteDatabase):
    """Manages SQLite WAL connections and schema initialization for NEXORA Scheduler."""

    def __init__(self, db_path: Path):
        super().__init__(
            db_path=db_path,
            init_sql=INIT_SQL,
            timeout=10.0,
            autocommit=True,
            log_name="nexora.scheduler.database",
        )
