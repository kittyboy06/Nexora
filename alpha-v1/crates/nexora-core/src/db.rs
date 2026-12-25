use std::path::Path;
use std::sync::{Arc, Mutex};

use rusqlite::{Connection, params};

use crate::Result;

/// Thread-safe SQLite connection wrapper configured with WAL mode and schema migrations.
#[derive(Clone)]
pub struct Database {
    conn: Arc<Mutex<Connection>>,
}

struct Migration {
    version: i64,
    name: &'static str,
    sql: &'static str,
}

const MIGRATIONS: &[Migration] = &[
    Migration {
        version: 1,
        name: "initial_phase1_schema",
        sql: r#"
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            model_id TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_messages_conversation
            ON messages(conversation_id, created_at);

        CREATE TABLE IF NOT EXISTS installed_binaries (
            name TEXT PRIMARY KEY,
            variant TEXT NOT NULL,
            version TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            path TEXT NOT NULL,
            installed_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
    "#,
    },
    Migration {
        version: 2,
        name: "phase3_memory_rag_scheduler",
        sql: r#"
        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            namespace TEXT NOT NULL,
            content TEXT NOT NULL,
            embedding_json TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            id UNINDEXED,
            namespace UNINDEXED,
            content
        );

        CREATE TABLE IF NOT EXISTS rag_chunks (
            id TEXT PRIMARY KEY,
            source_path TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_rag_source ON rag_chunks(source_path);

        CREATE TABLE IF NOT EXISTS scheduled_tasks (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            interval_secs INTEGER NOT NULL,
            prompt TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            next_run_epoch INTEGER NOT NULL,
            lease_owner TEXT,
            lease_expires_epoch INTEGER
        );
    "#,
    },
    Migration {
        version: 3,
        name: "phase6_tasks_ledger_cache_quarantine_skills",
        sql: r#"
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS task_steps (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            step_index INTEGER NOT NULL,
            description TEXT NOT NULL,
            tool_name TEXT,
            status TEXT NOT NULL,
            output TEXT,
            error TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_task_steps_task ON task_steps(task_id, step_index);

        CREATE TABLE IF NOT EXISTS tool_ledger (
            id TEXT PRIMARY KEY,
            tool_name TEXT NOT NULL,
            category TEXT NOT NULL,
            tier TEXT NOT NULL,
            approved INTEGER NOT NULL,
            success INTEGER NOT NULL,
            duration_ms INTEGER NOT NULL,
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS semantic_cache (
            cache_key TEXT PRIMARY KEY,
            query TEXT NOT NULL,
            response TEXT NOT NULL,
            expires_epoch INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS quarantine_items (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            content TEXT NOT NULL,
            expires_epoch INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS skills_state (
            name TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 1,
            source_path TEXT NOT NULL
        );
    "#,
    },
    Migration {
        version: 4,
        name: "v2_1_productivity_compaction",
        sql: r#"
        CREATE TABLE IF NOT EXISTS conversation_summaries (
            conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
            summary TEXT NOT NULL,
            compacted_count INTEGER NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS notes (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            body_md TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            pinned INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS calendar_events (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            due_epoch INTEGER NOT NULL,
            completed INTEGER NOT NULL DEFAULT 0,
            rrule TEXT,
            source TEXT NOT NULL DEFAULT 'local',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS email_messages (
            id TEXT PRIMARY KEY,
            uid TEXT NOT NULL,
            sender TEXT NOT NULL,
            subject TEXT NOT NULL,
            body_text TEXT NOT NULL,
            received_at TEXT NOT NULL,
            summary TEXT,
            tag TEXT,
            is_read INTEGER NOT NULL DEFAULT 0
        );
    "#,
    },
];

impl Database {
    /// Open (or create) a file-backed SQLite database with WAL mode and run pending migrations.
    pub fn open(path: impl AsRef<Path>) -> Result<Self> {
        if let Some(parent) = path.as_ref().parent() {
            std::fs::create_dir_all(parent)?;
        }
        let conn = Connection::open(path)?;
        Self::init_connection(conn, true)
    }

    /// Open an isolated in-memory SQLite database for unit and integration tests.
    pub fn open_in_memory() -> Result<Self> {
        let conn = Connection::open_in_memory()?;
        Self::init_connection(conn, false)
    }

    fn init_connection(conn: Connection, enable_wal: bool) -> Result<Self> {
        if enable_wal {
            conn.pragma_update(None, "journal_mode", "WAL")?;
            conn.pragma_update(None, "synchronous", "NORMAL")?;
        }
        conn.pragma_update(None, "foreign_keys", "ON")?;
        conn.busy_timeout(std::time::Duration::from_secs(5))?;

        let db = Self {
            conn: Arc::new(Mutex::new(conn)),
        };
        db.run_migrations()?;
        Ok(db)
    }

    /// Execute a closure with exclusive access to the underlying `rusqlite::Connection`.
    pub fn with_conn<F, T>(&self, f: F) -> Result<T>
    where
        F: FnOnce(&Connection) -> Result<T>,
    {
        let guard = self
            .conn
            .lock()
            .map_err(|_| crate::NexoraError::Config("Database mutex poisoned".into()))?;
        f(&guard)
    }

    fn run_migrations(&self) -> Result<()> {
        self.with_conn(|conn| {
            conn.execute_batch(
                "CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
                );",
            )?;

            let current_version: i64 = conn.query_row(
                "SELECT COALESCE(MAX(version), 0) FROM schema_migrations",
                [],
                |row| row.get(0),
            )?;

            for migration in MIGRATIONS {
                if migration.version > current_version {
                    conn.execute_batch(migration.sql)?;
                    conn.execute(
                        "INSERT INTO schema_migrations (version, name) VALUES (?1, ?2)",
                        params![migration.version, migration.name],
                    )?;
                }
            }
            Ok(())
        })
    }

    /// Return the highest applied migration version.
    pub fn schema_version(&self) -> Result<i64> {
        self.with_conn(|conn| {
            let v = conn.query_row(
                "SELECT COALESCE(MAX(version), 0) FROM schema_migrations",
                [],
                |row| row.get(0),
            )?;
            Ok(v)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn migrations_are_idempotent() {
        let db = Database::open_in_memory().expect("in-memory db");
        assert_eq!(db.schema_version().unwrap(), 4);
        db.run_migrations().unwrap();
        assert_eq!(db.schema_version().unwrap(), 4);
    }

    #[test]
    fn file_backed_db_enables_wal() {
        let dir = std::env::temp_dir().join(format!("nexora_wal_test_{}", uuid::Uuid::new_v4()));
        let db_path = dir.join("test.db");
        let db = Database::open(&db_path).expect("open file db");
        let mode: String = db
            .with_conn(|conn| Ok(conn.query_row("PRAGMA journal_mode;", [], |r| r.get(0))?))
            .unwrap();
        assert_eq!(mode.to_lowercase(), "wal");
        drop(db);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
