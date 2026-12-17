use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, NexoraError, Result};

/// Persistent task record backed by `tasks` table.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskRecord {
    pub id: String,
    pub title: String,
    pub prompt: String,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

/// Persistent execution step backed by `task_steps` table.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskStepRecord {
    pub id: String,
    pub task_id: String,
    pub step_index: i64,
    pub description: String,
    pub tool_name: Option<String>,
    pub status: String,
    pub output: Option<String>,
    pub error: Option<String>,
}

/// Specialist role in [`AgentFleet`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum FleetSpecialist {
    Coder,
    Researcher,
    Analyst,
    General,
}

impl FleetSpecialist {
    pub fn route_for_prompt(prompt: &str) -> Self {
        let lower = prompt.to_ascii_lowercase();
        if lower.contains("code") || lower.contains("rust") || lower.contains("git") {
            Self::Coder
        } else if lower.contains("search") || lower.contains("web") || lower.contains("http") {
            Self::Researcher
        } else if lower.contains("data") || lower.contains("sql") || lower.contains("analy") {
            Self::Analyst
        } else {
            Self::General
        }
    }
}

/// Planned step before persistence.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlannedStep {
    pub description: String,
    pub tool_name: Option<String>,
}

/// Validates generated plans (non-empty, bounded step count).
pub struct PlanValidator;

impl PlanValidator {
    pub fn validate(steps: &[PlannedStep]) -> Result<()> {
        if steps.is_empty() {
            return Err(NexoraError::Config("Plan must contain at least 1 step".into()));
        }
        if steps.len() > 20 {
            return Err(NexoraError::Config("Plan exceeds maximum 20 steps".into()));
        }
        Ok(())
    }
}

/// SQLite-backed task & step manager.
#[derive(Clone)]
pub struct TaskManager {
    db: Database,
}

impl TaskManager {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn create_task(
        &self,
        title: &str,
        prompt: &str,
        steps: &[PlannedStep],
    ) -> Result<TaskRecord> {
        let effective_steps = if steps.is_empty() {
            vec![PlannedStep {
                description: prompt.to_string(),
                tool_name: None,
            }]
        } else {
            steps.to_vec()
        };
        PlanValidator::validate(&effective_steps)?;

        let task_id = Uuid::new_v4().to_string();
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO tasks (id, title, prompt, status) VALUES (?1, ?2, ?3, 'PENDING')",
                params![task_id, title, prompt],
            )?;
            for (idx, step) in effective_steps.iter().enumerate() {
                let step_id = Uuid::new_v4().to_string();
                conn.execute(
                    "INSERT INTO task_steps (id, task_id, step_index, description, tool_name, status)
                     VALUES (?1, ?2, ?3, ?4, ?5, 'PENDING')",
                    params![step_id, task_id, idx as i64, step.description, step.tool_name],
                )?;
            }
            let rec = conn.query_row(
                "SELECT id, title, prompt, status, created_at, updated_at FROM tasks WHERE id = ?1",
                params![task_id],
                |r| {
                    Ok(TaskRecord {
                        id: r.get(0)?,
                        title: r.get(1)?,
                        prompt: r.get(2)?,
                        status: r.get(3)?,
                        created_at: r.get(4)?,
                        updated_at: r.get(5)?,
                    })
                },
            )?;
            Ok(rec)
        })
    }

    pub fn list_tasks(&self) -> Result<Vec<TaskRecord>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, title, prompt, status, created_at, updated_at
                 FROM tasks ORDER BY rowid DESC",
            )?;
            let rows = stmt.query_map([], |r| {
                Ok(TaskRecord {
                    id: r.get(0)?,
                    title: r.get(1)?,
                    prompt: r.get(2)?,
                    status: r.get(3)?,
                    created_at: r.get(4)?,
                    updated_at: r.get(5)?,
                })
            })?;
            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            Ok(out)
        })
    }

    pub fn get_steps(&self, task_id: &str) -> Result<Vec<TaskStepRecord>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, task_id, step_index, description, tool_name, status, output, error
                 FROM task_steps WHERE task_id = ?1 ORDER BY step_index ASC",
            )?;
            let rows = stmt.query_map(params![task_id], |r| {
                Ok(TaskStepRecord {
                    id: r.get(0)?,
                    task_id: r.get(1)?,
                    step_index: r.get(2)?,
                    description: r.get(3)?,
                    tool_name: r.get(4)?,
                    status: r.get(5)?,
                    output: r.get(6)?,
                    error: r.get(7)?,
                })
            })?;
            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            Ok(out)
        })
    }

    pub fn update_status(&self, task_id: &str, status: &str) -> Result<()> {
        self.db.with_conn(|conn| {
            conn.execute(
                "UPDATE tasks SET status = ?1, updated_at = datetime('now') WHERE id = ?2",
                params![status, task_id],
            )?;
            Ok(())
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn creates_lists_and_updates_tasks() {
        let db = Database::open_in_memory().unwrap();
        let mgr = TaskManager::new(db);
        let task = mgr
            .create_task(
                "Inspect repo",
                "Check git status",
                &[PlannedStep {
                    description: "Run git_status".into(),
                    tool_name: Some("git_status".into()),
                }],
            )
            .unwrap();
        assert_eq!(task.status, "PENDING");
        assert_eq!(mgr.list_tasks().unwrap().len(), 1);
        assert_eq!(mgr.get_steps(&task.id).unwrap().len(), 1);
        mgr.update_status(&task.id, "CANCELLED").unwrap();
        assert_eq!(mgr.list_tasks().unwrap()[0].status, "CANCELLED");
        assert_eq!(FleetSpecialist::route_for_prompt("analyze sql"), FleetSpecialist::Analyst);
    }
}
