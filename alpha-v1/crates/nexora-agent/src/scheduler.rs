use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, Result};

/// Scheduled background task metadata.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScheduledTask {
    pub id: String,
    pub name: String,
    pub interval_secs: i64,
    pub prompt: String,
    pub enabled: bool,
    pub next_run_epoch: i64,
}

/// SQLite-backed background scheduler with atomic lease acquisition.
#[derive(Clone)]
pub struct SchedulerService {
    db: Database,
}

impl SchedulerService {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn create_task(
        &self,
        name: &str,
        interval_secs: i64,
        prompt: &str,
        now_epoch: i64,
    ) -> Result<ScheduledTask> {
        let id = Uuid::new_v4().to_string();
        let next_run = now_epoch + interval_secs.max(1);
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO scheduled_tasks (id, name, interval_secs, prompt, enabled, next_run_epoch)
                 VALUES (?1, ?2, ?3, ?4, 1, ?5)",
                params![id, name, interval_secs.max(1), prompt, next_run],
            )?;
            Ok(ScheduledTask {
                id,
                name: name.to_string(),
                interval_secs: interval_secs.max(1),
                prompt: prompt.to_string(),
                enabled: true,
                next_run_epoch: next_run,
            })
        })
    }

    pub fn list_tasks(&self) -> Result<Vec<ScheduledTask>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, name, interval_secs, prompt, enabled, next_run_epoch FROM scheduled_tasks",
            )?;
            let rows = stmt.query_map([], |row| {
                Ok(ScheduledTask {
                    id: row.get(0)?,
                    name: row.get(1)?,
                    interval_secs: row.get(2)?,
                    prompt: row.get(3)?,
                    enabled: row.get::<_, i64>(4)? != 0,
                    next_run_epoch: row.get(5)?,
                })
            })?;
            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            Ok(out)
        })
    }

    /// Atomically acquire leases for due tasks and advance `next_run_epoch`.
    pub fn acquire_due_tasks(&self, worker_id: &str, now_epoch: i64) -> Result<Vec<ScheduledTask>> {
        let lease_expires = now_epoch + 60;
        self.db.with_conn(|conn| {
            conn.execute(
                "UPDATE scheduled_tasks
                 SET lease_owner = ?1, lease_expires_epoch = ?2
                 WHERE enabled = 1
                   AND next_run_epoch <= ?3
                   AND (lease_expires_epoch IS NULL OR lease_expires_epoch < ?3)",
                params![worker_id, lease_expires, now_epoch],
            )?;

            let mut stmt = conn.prepare(
                "SELECT id, name, interval_secs, prompt, enabled, next_run_epoch
                 FROM scheduled_tasks
                 WHERE lease_owner = ?1 AND next_run_epoch <= ?2",
            )?;
            let rows = stmt.query_map(params![worker_id, now_epoch], |row| {
                Ok(ScheduledTask {
                    id: row.get(0)?,
                    name: row.get(1)?,
                    interval_secs: row.get(2)?,
                    prompt: row.get(3)?,
                    enabled: row.get::<_, i64>(4)? != 0,
                    next_run_epoch: row.get(5)?,
                })
            })?;

            let mut acquired = Vec::new();
            for row in rows {
                let task = row?;
                conn.execute(
                    "UPDATE scheduled_tasks
                     SET next_run_epoch = ?1, lease_owner = NULL, lease_expires_epoch = NULL
                     WHERE id = ?2",
                    params![now_epoch + task.interval_secs, task.id],
                )?;
                acquired.push(task);
            }
            Ok(acquired)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn acquires_due_tasks_once() {
        let db = Database::open_in_memory().unwrap();
        let sched = SchedulerService::new(db);
        sched.create_task("digest", 60, "summarize", 1000).unwrap();

        assert!(sched.acquire_due_tasks("w1", 1030).unwrap().is_empty());
        let due = sched.acquire_due_tasks("w1", 1060).unwrap();
        assert_eq!(due.len(), 1);
        assert!(sched.acquire_due_tasks("w2", 1060).unwrap().is_empty());
    }
}
