use crate::StorageError;
use rusqlite::Connection;

struct Migration {
    version: i64,
    name: &'static str,
    sql: &'static str,
}

const MIGRATIONS: &[Migration] = &[
    Migration {
        version: 1,
        name: "0001_initial",
        sql: include_str!("../migrations/0001_initial.sql"),
    },
    Migration {
        version: 2,
        name: "0002_continuity_systems",
        sql: include_str!("../migrations/0002_continuity_systems.sql"),
    },
    Migration {
        version: 3,
        name: "0003_model_settings",
        sql: include_str!("../migrations/0003_model_settings.sql"),
    },
    Migration {
        version: 4,
        name: "0004_combined_learning",
        sql: include_str!("../migrations/0004_combined_learning.sql"),
    },
    Migration {
        version: 5,
        name: "0005_hybrid_rag",
        sql: include_str!("../migrations/0005_hybrid_rag.sql"),
    },
    Migration {
        version: 6,
        name: "0006_rag_model_settings",
        sql: include_str!("../migrations/0006_rag_model_settings.sql"),
    },
];

/// Apply all pending SQLite schema migrations idempotently inside transactions.
pub fn run_migrations(conn: &mut Connection) -> Result<(), StorageError> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );",
    )?;

    for migration in MIGRATIONS {
        let already_applied: bool = conn.query_row(
            "SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version = ?1)",
            [migration.version],
            |row| row.get(0),
        )?;

        if !already_applied {
            let tx = conn.transaction()?;
            tx.execute_batch(migration.sql)?;
            tx.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?1, ?2)",
                rusqlite::params![migration.version, migration.name],
            )?;
            tx.commit()?;
        }
    }

    Ok(())
}
