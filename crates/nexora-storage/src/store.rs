use crate::{migrations, StorageError};
use chrono::{DateTime, Utc};
use nexora_domain::{
    Approval, ApprovalId, ApprovalStatus, Artifact, ConversationId, CorrelationId, Evidence,
    EventEnvelope, EventId, NewEvent, Objective, ObjectiveId, ObjectiveState, OperatingMode,
    PlanId, PlanVersion, RiskTier, StepId, StepState, TaskStep, EVENT_SCHEMA_VERSION,
};
use rusqlite::{params, Connection, OptionalExtension, Row, Transaction};
use std::path::Path;
use std::sync::{Arc, Mutex};

/// Thread-safe embedded SQLite repository with WAL mode, foreign keys, and transactional event log.
#[derive(Clone)]
pub struct SqliteStore {
    pub(crate) conn: Arc<Mutex<Connection>>,
}

impl SqliteStore {
    pub fn open(path: impl AsRef<Path>) -> Result<Self, StorageError> {
        if let Some(parent) = path.as_ref().parent()
            && !parent.as_os_str().is_empty()
        {
            let _ = std::fs::create_dir_all(parent);
        }
        let mut conn = Connection::open(path)?;
        Self::init_connection(&mut conn)?;
        Ok(Self {
            conn: Arc::new(Mutex::new(conn)),
        })
    }

    pub fn open_in_memory() -> Result<Self, StorageError> {
        let mut conn = Connection::open_in_memory()?;
        Self::init_connection(&mut conn)?;
        Ok(Self {
            conn: Arc::new(Mutex::new(conn)),
        })
    }

    fn init_connection(conn: &mut Connection) -> Result<(), StorageError> {
        conn.execute_batch(
            "PRAGMA foreign_keys = ON;
             PRAGMA journal_mode = WAL;
             PRAGMA synchronous = NORMAL;",
        )?;
        migrations::run_migrations(conn)?;
        Ok(())
    }

    pub fn health_check(&self) -> Result<(), StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        conn.query_row("SELECT 1", [], |_| Ok(()))?;
        Ok(())
    }

    /// Persist a new objective and its creation event atomically.
    pub fn create_objective(
        &self,
        objective: &Objective,
        event: &NewEvent,
    ) -> Result<EventEnvelope, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;

        tx.execute(
            "INSERT INTO objectives (
                id, title, description, acceptance_criteria_json, constraints_json,
                workspace_scope, operating_mode, status, active_plan_version,
                version, created_at, updated_at
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12)",
            params![
                objective.id.to_string(),
                objective.title,
                objective.description,
                serde_json::to_string(&objective.acceptance_criteria)?,
                serde_json::to_string(&objective.constraints)?,
                objective.workspace_scope,
                objective.operating_mode.to_string(),
                objective.status.to_string(),
                objective.active_plan_version,
                objective.version,
                objective.created_at.to_rfc3339(),
                objective.updated_at.to_rfc3339(),
            ],
        )?;

        let envelope = insert_event_tx(&tx, event)?;
        tx.commit()?;
        Ok(envelope)
    }

    pub fn get_objective(&self, id: ObjectiveId) -> Result<Objective, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        conn.query_row(
            "SELECT id, title, description, acceptance_criteria_json, constraints_json,
                    workspace_scope, operating_mode, status, active_plan_version,
                    version, created_at, updated_at
             FROM objectives WHERE id = ?1",
            [id.to_string()],
            row_to_objective,
        )
        .optional()?
        .ok_or_else(|| StorageError::NotFound(format!("objective {id}")))
    }

    pub fn list_objectives(&self) -> Result<Vec<Objective>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, title, description, acceptance_criteria_json, constraints_json,
                    workspace_scope, operating_mode, status, active_plan_version,
                    version, created_at, updated_at
             FROM objectives ORDER BY updated_at DESC",
        )?;
        let rows = stmt.query_map([], row_to_objective)?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    /// Update objective status with optimistic version check and emit event atomically.
    pub fn update_objective_status(
        &self,
        id: ObjectiveId,
        expected_version: i64,
        new_status: ObjectiveState,
        active_plan_version: Option<i64>,
        event: &NewEvent,
    ) -> Result<(Objective, EventEnvelope), StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let now = Utc::now().to_rfc3339();

        let affected = tx.execute(
            "UPDATE objectives
             SET status = ?1,
                 active_plan_version = COALESCE(?2, active_plan_version),
                 version = version + 1,
                 updated_at = ?3
             WHERE id = ?4 AND version = ?5",
            params![
                new_status.to_string(),
                active_plan_version,
                now,
                id.to_string(),
                expected_version,
            ],
        )?;

        if affected == 0 {
            return Err(StorageError::VersionConflict {
                entity: "objective".to_string(),
                id: id.to_string(),
                expected: expected_version,
            });
        }

        let envelope = insert_event_tx(&tx, event)?;
        let updated = tx.query_row(
            "SELECT id, title, description, acceptance_criteria_json, constraints_json,
                    workspace_scope, operating_mode, status, active_plan_version,
                    version, created_at, updated_at
             FROM objectives WHERE id = ?1",
            [id.to_string()],
            row_to_objective,
        )?;
        tx.commit()?;
        Ok((updated, envelope))
    }

    /// Persist a PlanVersion and all its TaskSteps + dependencies + event atomically.
    pub fn create_plan_with_steps(
        &self,
        plan: &PlanVersion,
        steps: &[TaskStep],
        event: &NewEvent,
    ) -> Result<EventEnvelope, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;

        tx.execute(
            "INSERT INTO plan_versions (id, objective_id, version, reason, approved, approved_by, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![
                plan.id.to_string(),
                plan.objective_id.to_string(),
                plan.version,
                plan.reason,
                plan.approved as i64,
                plan.approved_by,
                plan.created_at.to_rfc3339(),
            ],
        )?;

        for step in steps {
            tx.execute(
                "INSERT INTO task_steps (
                    id, plan_id, objective_id, goal, description,
                    expected_inputs_json, expected_outputs_json, model_role,
                    candidate_skills_json, tool_capabilities_json, risk_tier,
                    workspace_scope, acceptance_checks_json, retry_budget, retry_count,
                    timeout_secs, status, version, created_at, updated_at
                ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20)",
                params![
                    step.id.to_string(),
                    step.plan_id.to_string(),
                    step.objective_id.to_string(),
                    step.goal,
                    step.description,
                    serde_json::to_string(&step.expected_inputs)?,
                    serde_json::to_string(&step.expected_outputs)?,
                    step.model_role,
                    serde_json::to_string(&step.candidate_skills)?,
                    serde_json::to_string(&step.tool_capabilities)?,
                    step.risk_tier.to_string(),
                    step.workspace_scope,
                    serde_json::to_string(&step.acceptance_checks)?,
                    step.retry_budget,
                    step.retry_count,
                    step.timeout_secs,
                    step.status.to_string(),
                    step.version,
                    step.created_at.to_rfc3339(),
                    step.updated_at.to_rfc3339(),
                ],
            )?;
        }

        for step in steps {
            for dep in &step.dependencies {
                tx.execute(
                    "INSERT INTO step_dependencies (step_id, depends_on_step_id) VALUES (?1, ?2)",
                    params![step.id.to_string(), dep.to_string()],
                )?;
            }
        }

        let envelope = insert_event_tx(&tx, event)?;
        tx.commit()?;
        Ok(envelope)
    }

    pub fn approve_plan(
        &self,
        plan_id: PlanId,
        approved_by: &str,
        event: &NewEvent,
    ) -> Result<EventEnvelope, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let affected = tx.execute(
            "UPDATE plan_versions SET approved = 1, approved_by = ?1 WHERE id = ?2",
            params![approved_by, plan_id.to_string()],
        )?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!("plan {plan_id}")));
        }
        let envelope = insert_event_tx(&tx, event)?;
        tx.commit()?;
        Ok(envelope)
    }

    pub fn list_plans_for_objective(
        &self,
        objective_id: ObjectiveId,
    ) -> Result<Vec<PlanVersion>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, objective_id, version, reason, approved, approved_by, created_at
             FROM plan_versions WHERE objective_id = ?1 ORDER BY version ASC",
        )?;
        let rows = stmt.query_map([objective_id.to_string()], |row| {
            let id_s: String = row.get(0)?;
            let obj_s: String = row.get(1)?;
            let approved_i: i64 = row.get(4)?;
            let created_s: String = row.get(6)?;
            Ok(PlanVersion {
                id: parse_uuid(&id_s)?,
                objective_id: parse_uuid(&obj_s)?,
                version: row.get(2)?,
                reason: row.get(3)?,
                approved: approved_i != 0,
                approved_by: row.get(5)?,
                created_at: parse_dt(&created_s)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn list_steps_for_plan(&self, plan_id: PlanId) -> Result<Vec<TaskStep>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, plan_id, objective_id, goal, description,
                    expected_inputs_json, expected_outputs_json, model_role,
                    candidate_skills_json, tool_capabilities_json, risk_tier,
                    workspace_scope, acceptance_checks_json, retry_budget, retry_count,
                    timeout_secs, status, version, created_at, updated_at
             FROM task_steps WHERE plan_id = ?1 ORDER BY created_at ASC",
        )?;
        let rows = stmt.query_map([plan_id.to_string()], row_to_step)?;
        let mut steps = Vec::new();
        for r in rows {
            steps.push(r?);
        }
        let mut dep_stmt = conn.prepare(
            "SELECT depends_on_step_id FROM step_dependencies WHERE step_id = ?1",
        )?;
        for step in &mut steps {
            let deps = dep_stmt.query_map([step.id.to_string()], |row| {
                let s: String = row.get(0)?;
                parse_uuid::<StepId>(&s)
            })?;
            for d in deps {
                step.dependencies.push(d?);
            }
        }
        Ok(steps)
    }

    pub fn get_step(&self, step_id: StepId) -> Result<TaskStep, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut step = conn
            .query_row(
                "SELECT id, plan_id, objective_id, goal, description,
                        expected_inputs_json, expected_outputs_json, model_role,
                        candidate_skills_json, tool_capabilities_json, risk_tier,
                        workspace_scope, acceptance_checks_json, retry_budget, retry_count,
                        timeout_secs, status, version, created_at, updated_at
                 FROM task_steps WHERE id = ?1",
                [step_id.to_string()],
                row_to_step,
            )
            .optional()?
            .ok_or_else(|| StorageError::NotFound(format!("step {step_id}")))?;
        let mut dep_stmt = conn.prepare(
            "SELECT depends_on_step_id FROM step_dependencies WHERE step_id = ?1",
        )?;
        let deps = dep_stmt.query_map([step.id.to_string()], |row| {
            let s: String = row.get(0)?;
            parse_uuid::<StepId>(&s)
        })?;
        for d in deps {
            step.dependencies.push(d?);
        }
        Ok(step)
    }

    pub fn update_step_status(
        &self,
        step_id: StepId,
        expected_version: i64,
        new_status: StepState,
        event: &NewEvent,
    ) -> Result<(TaskStep, EventEnvelope), StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let now = Utc::now().to_rfc3339();
        let affected = tx.execute(
            "UPDATE task_steps
             SET status = ?1, version = version + 1, updated_at = ?2
             WHERE id = ?3 AND version = ?4",
            params![new_status.to_string(), now, step_id.to_string(), expected_version],
        )?;
        if affected == 0 {
            return Err(StorageError::VersionConflict {
                entity: "step".to_string(),
                id: step_id.to_string(),
                expected: expected_version,
            });
        }
        let envelope = insert_event_tx(&tx, event)?;
        let updated = tx.query_row(
            "SELECT id, plan_id, objective_id, goal, description,
                    expected_inputs_json, expected_outputs_json, model_role,
                    candidate_skills_json, tool_capabilities_json, risk_tier,
                    workspace_scope, acceptance_checks_json, retry_budget, retry_count,
                    timeout_secs, status, version, created_at, updated_at
             FROM task_steps WHERE id = ?1",
            [step_id.to_string()],
            row_to_step,
        )?;
        tx.commit()?;
        Ok((updated, envelope))
    }

    pub fn create_approval(
        &self,
        approval: &Approval,
        event: &NewEvent,
    ) -> Result<EventEnvelope, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        tx.execute(
            "INSERT INTO approvals (
                id, objective_id, step_id, action_summary, target, risk_tier,
                matched_policy, consequences, status, decided_by, decided_at, created_at
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12)",
            params![
                approval.id.to_string(),
                approval.objective_id.to_string(),
                approval.step_id.map(|s| s.to_string()),
                approval.action_summary,
                approval.target,
                approval.risk_tier.to_string(),
                approval.matched_policy,
                approval.consequences,
                approval.status.to_string(),
                approval.decided_by,
                approval.decided_at.map(|d| d.to_rfc3339()),
                approval.created_at.to_rfc3339(),
            ],
        )?;
        let envelope = insert_event_tx(&tx, event)?;
        tx.commit()?;
        Ok(envelope)
    }

    pub fn decide_approval(
        &self,
        approval_id: ApprovalId,
        decision: ApprovalStatus,
        decided_by: &str,
        event: &NewEvent,
    ) -> Result<(Approval, EventEnvelope), StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let now = Utc::now().to_rfc3339();
        let affected = tx.execute(
            "UPDATE approvals SET status = ?1, decided_by = ?2, decided_at = ?3
             WHERE id = ?4 AND status = 'pending'",
            params![decision.to_string(), decided_by, now, approval_id.to_string()],
        )?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!(
                "pending approval {approval_id}"
            )));
        }
        let envelope = insert_event_tx(&tx, event)?;
        let updated = tx.query_row(
            "SELECT id, objective_id, step_id, action_summary, target, risk_tier,
                    matched_policy, consequences, status, decided_by, decided_at, created_at
             FROM approvals WHERE id = ?1",
            [approval_id.to_string()],
            row_to_approval,
        )?;
        tx.commit()?;
        Ok((updated, envelope))
    }

    pub fn list_approvals(&self, objective_id: Option<ObjectiveId>) -> Result<Vec<Approval>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut out = Vec::new();
        if let Some(oid) = objective_id {
            let mut stmt = conn.prepare(
                "SELECT id, objective_id, step_id, action_summary, target, risk_tier,
                        matched_policy, consequences, status, decided_by, decided_at, created_at
                 FROM approvals WHERE objective_id = ?1 ORDER BY created_at DESC",
            )?;
            for r in stmt.query_map([oid.to_string()], row_to_approval)? {
                out.push(r?);
            }
        } else {
            let mut stmt = conn.prepare(
                "SELECT id, objective_id, step_id, action_summary, target, risk_tier,
                        matched_policy, consequences, status, decided_by, decided_at, created_at
                 FROM approvals ORDER BY created_at DESC",
            )?;
            for r in stmt.query_map([], row_to_approval)? {
                out.push(r?);
            }
        }
        Ok(out)
    }

    pub fn record_evidence(
        &self,
        evidence: &Evidence,
        artifact: Option<&Artifact>,
        event: &NewEvent,
    ) -> Result<EventEnvelope, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        if let Some(art) = artifact {
            tx.execute(
                "INSERT INTO artifacts (id, objective_id, step_id, name, path_or_ref, sha256, size_bytes, created_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                params![
                    art.id.to_string(),
                    art.objective_id.to_string(),
                    art.step_id.map(|s| s.to_string()),
                    art.name,
                    art.path_or_ref,
                    art.sha256,
                    art.size_bytes,
                    art.created_at.to_rfc3339(),
                ],
            )?;
        }
        tx.execute(
            "INSERT INTO evidence (id, objective_id, step_id, kind, summary, artifact_id, verified, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            params![
                evidence.id.to_string(),
                evidence.objective_id.to_string(),
                evidence.step_id.map(|s| s.to_string()),
                evidence.kind,
                evidence.summary,
                evidence.artifact_id.map(|a| a.to_string()),
                evidence.verified as i64,
                evidence.created_at.to_rfc3339(),
            ],
        )?;
        let envelope = insert_event_tx(&tx, event)?;
        tx.commit()?;
        Ok(envelope)
    }

    pub fn list_evidence(&self, objective_id: ObjectiveId) -> Result<Vec<Evidence>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, objective_id, step_id, kind, summary, artifact_id, verified, created_at
             FROM evidence WHERE objective_id = ?1 ORDER BY created_at ASC",
        )?;
        let rows = stmt.query_map([objective_id.to_string()], |row| {
            let id_s: String = row.get(0)?;
            let obj_s: String = row.get(1)?;
            let step_s: Option<String> = row.get(2)?;
            let art_s: Option<String> = row.get(5)?;
            let verified_i: i64 = row.get(6)?;
            let created_s: String = row.get(7)?;
            Ok(Evidence {
                id: parse_uuid(&id_s)?,
                objective_id: parse_uuid(&obj_s)?,
                step_id: step_s.map(|s| parse_uuid(&s)).transpose()?,
                kind: row.get(3)?,
                summary: row.get(4)?,
                artifact_id: art_s.map(|s| parse_uuid(&s)).transpose()?,
                verified: verified_i != 0,
                created_at: parse_dt(&created_s)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn append_event(&self, event: &NewEvent) -> Result<EventEnvelope, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let envelope = insert_event_tx(&tx, event)?;
        tx.commit()?;
        Ok(envelope)
    }

    /// Replay events with `sequence > since_sequence`, optionally filtered by objective_id.
    pub fn list_events_since(
        &self,
        since_sequence: i64,
        objective_id: Option<ObjectiveId>,
        limit: usize,
    ) -> Result<Vec<EventEnvelope>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut out = Vec::new();
        if let Some(oid) = objective_id {
            let mut stmt = conn.prepare(
                "SELECT sequence, event_id, event_type, schema_version, occurred_at,
                        producer, aggregate_type, aggregate_id, objective_id,
                        conversation_id, correlation_id, payload_json
                 FROM events
                 WHERE sequence > ?1 AND objective_id = ?2
                 ORDER BY sequence ASC
                 LIMIT ?3",
            )?;
            for r in stmt.query_map(
                params![since_sequence, oid.to_string(), limit as i64],
                row_to_event,
            )? {
                out.push(r?);
            }
        } else {
            let mut stmt = conn.prepare(
                "SELECT sequence, event_id, event_type, schema_version, occurred_at,
                        producer, aggregate_type, aggregate_id, objective_id,
                        conversation_id, correlation_id, payload_json
                 FROM events
                 WHERE sequence > ?1
                 ORDER BY sequence ASC
                 LIMIT ?2",
            )?;
            for r in stmt.query_map(params![since_sequence, limit as i64], row_to_event)? {
                out.push(r?);
            }
        }
        Ok(out)
    }
}

fn insert_event_tx(tx: &Transaction<'_>, event: &NewEvent) -> Result<EventEnvelope, StorageError> {
    let payload_json = serde_json::to_string(&event.payload)?;
    tx.execute(
        "INSERT INTO events (
            event_id, event_type, schema_version, occurred_at, producer,
            aggregate_type, aggregate_id, objective_id, conversation_id,
            correlation_id, payload_json
        ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
        params![
            event.event_id.to_string(),
            event.event_type,
            EVENT_SCHEMA_VERSION,
            event.occurred_at.to_rfc3339(),
            event.producer,
            event.aggregate_type,
            event.aggregate_id,
            event.objective_id.map(|id| id.to_string()),
            event.conversation_id.map(|id| id.to_string()),
            event.correlation_id.to_string(),
            payload_json,
        ],
    )?;
    let sequence = tx.last_insert_rowid();
    Ok(EventEnvelope {
        event_id: event.event_id,
        event_type: event.event_type.clone(),
        schema_version: EVENT_SCHEMA_VERSION,
        occurred_at: event.occurred_at,
        producer: event.producer.clone(),
        aggregate_type: event.aggregate_type.clone(),
        aggregate_id: event.aggregate_id.clone(),
        objective_id: event.objective_id,
        conversation_id: event.conversation_id,
        correlation_id: event.correlation_id,
        sequence,
        payload: event.payload.clone(),
    })
}

fn parse_uuid<T: std::str::FromStr>(s: &str) -> Result<T, rusqlite::Error> {
    s.parse::<T>().map_err(|_| {
        rusqlite::Error::FromSqlConversionFailure(
            0,
            rusqlite::types::Type::Text,
            Box::new(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!("invalid uuid: {s}"),
            )),
        )
    })
}

fn parse_dt(s: &str) -> Result<DateTime<Utc>, rusqlite::Error> {
    DateTime::parse_from_rfc3339(s)
        .map(|dt| dt.with_timezone(&Utc))
        .map_err(|e| {
            rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
        })
}

fn parse_json_vec(s: &str) -> Result<Vec<String>, rusqlite::Error> {
    serde_json::from_str(s).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn parse_mode(s: &str) -> Result<OperatingMode, rusqlite::Error> {
    serde_json::from_str(&format!("\"{s}\"")).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn parse_obj_state(s: &str) -> Result<ObjectiveState, rusqlite::Error> {
    serde_json::from_str(&format!("\"{s}\"")).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn parse_step_state(s: &str) -> Result<StepState, rusqlite::Error> {
    serde_json::from_str(&format!("\"{s}\"")).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn parse_risk(s: &str) -> Result<RiskTier, rusqlite::Error> {
    serde_json::from_str(&format!("\"{s}\"")).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn parse_approval_status(s: &str) -> Result<ApprovalStatus, rusqlite::Error> {
    serde_json::from_str(&format!("\"{s}\"")).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn row_to_objective(row: &Row<'_>) -> Result<Objective, rusqlite::Error> {
    let id_s: String = row.get(0)?;
    let acc_s: String = row.get(3)?;
    let con_s: String = row.get(4)?;
    let mode_s: String = row.get(6)?;
    let status_s: String = row.get(7)?;
    let created_s: String = row.get(10)?;
    let updated_s: String = row.get(11)?;
    Ok(Objective {
        id: parse_uuid(&id_s)?,
        title: row.get(1)?,
        description: row.get(2)?,
        acceptance_criteria: parse_json_vec(&acc_s)?,
        constraints: parse_json_vec(&con_s)?,
        workspace_scope: row.get(5)?,
        operating_mode: parse_mode(&mode_s)?,
        status: parse_obj_state(&status_s)?,
        active_plan_version: row.get(8)?,
        version: row.get(9)?,
        created_at: parse_dt(&created_s)?,
        updated_at: parse_dt(&updated_s)?,
    })
}

fn row_to_step(row: &Row<'_>) -> Result<TaskStep, rusqlite::Error> {
    let id_s: String = row.get(0)?;
    let plan_s: String = row.get(1)?;
    let obj_s: String = row.get(2)?;
    let in_s: String = row.get(5)?;
    let out_s: String = row.get(6)?;
    let skills_s: String = row.get(8)?;
    let tools_s: String = row.get(9)?;
    let risk_s: String = row.get(10)?;
    let checks_s: String = row.get(12)?;
    let status_s: String = row.get(16)?;
    let created_s: String = row.get(18)?;
    let updated_s: String = row.get(19)?;
    Ok(TaskStep {
        id: parse_uuid(&id_s)?,
        plan_id: parse_uuid(&plan_s)?,
        objective_id: parse_uuid(&obj_s)?,
        goal: row.get(3)?,
        description: row.get(4)?,
        dependencies: Vec::new(),
        expected_inputs: parse_json_vec(&in_s)?,
        expected_outputs: parse_json_vec(&out_s)?,
        model_role: row.get(7)?,
        candidate_skills: parse_json_vec(&skills_s)?,
        tool_capabilities: parse_json_vec(&tools_s)?,
        risk_tier: parse_risk(&risk_s)?,
        workspace_scope: row.get(11)?,
        acceptance_checks: parse_json_vec(&checks_s)?,
        retry_budget: row.get(13)?,
        retry_count: row.get(14)?,
        timeout_secs: row.get(15)?,
        status: parse_step_state(&status_s)?,
        version: row.get(17)?,
        created_at: parse_dt(&created_s)?,
        updated_at: parse_dt(&updated_s)?,
    })
}

fn row_to_approval(row: &Row<'_>) -> Result<Approval, rusqlite::Error> {
    let id_s: String = row.get(0)?;
    let obj_s: String = row.get(1)?;
    let step_s: Option<String> = row.get(2)?;
    let risk_s: String = row.get(5)?;
    let status_s: String = row.get(8)?;
    let decided_at_s: Option<String> = row.get(10)?;
    let created_s: String = row.get(11)?;
    Ok(Approval {
        id: parse_uuid(&id_s)?,
        objective_id: parse_uuid(&obj_s)?,
        step_id: step_s.map(|s| parse_uuid(&s)).transpose()?,
        action_summary: row.get(3)?,
        target: row.get(4)?,
        risk_tier: parse_risk(&risk_s)?,
        matched_policy: row.get(6)?,
        consequences: row.get(7)?,
        status: parse_approval_status(&status_s)?,
        decided_by: row.get(9)?,
        decided_at: decided_at_s.map(|s| parse_dt(&s)).transpose()?,
        created_at: parse_dt(&created_s)?,
    })
}

fn row_to_event(row: &Row<'_>) -> Result<EventEnvelope, rusqlite::Error> {
    let sequence: i64 = row.get(0)?;
    let event_id_s: String = row.get(1)?;
    let occurred_s: String = row.get(4)?;
    let obj_s: Option<String> = row.get(8)?;
    let conv_s: Option<String> = row.get(9)?;
    let corr_s: String = row.get(10)?;
    let payload_s: String = row.get(11)?;
    let payload: serde_json::Value = serde_json::from_str(&payload_s).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(11, rusqlite::types::Type::Text, Box::new(e))
    })?;
    Ok(EventEnvelope {
        event_id: parse_uuid::<EventId>(&event_id_s)?,
        event_type: row.get(2)?,
        schema_version: row.get(3)?,
        occurred_at: parse_dt(&occurred_s)?,
        producer: row.get(5)?,
        aggregate_type: row.get(6)?,
        aggregate_id: row.get(7)?,
        objective_id: obj_s.map(|s| parse_uuid::<ObjectiveId>(&s)).transpose()?,
        conversation_id: conv_s.map(|s| parse_uuid::<ConversationId>(&s)).transpose()?,
        correlation_id: parse_uuid::<CorrelationId>(&corr_s)?,
        sequence,
        payload,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn restart_preserves_state_and_event_replay() {
        let dir = std::env::temp_dir().join(format!("nexora_m1_test_{}", uuid::Uuid::new_v4()));
        let db_path = dir.join("nexora.db");
        let obj_id = ObjectiveId::new();
        let corr = CorrelationId::new();

        {
            let store = SqliteStore::open(&db_path).unwrap();
            let now = Utc::now();
            let obj = Objective {
                id: obj_id,
                title: "Build M1".to_string(),
                description: "Verify persistence across restart".to_string(),
                acceptance_criteria: vec!["State survives restart".to_string()],
                constraints: vec![],
                workspace_scope: "/workspace".to_string(),
                operating_mode: OperatingMode::Supervised,
                status: ObjectiveState::Created,
                active_plan_version: None,
                version: 1,
                created_at: now,
                updated_at: now,
            };
            let ev1 = NewEvent::new(
                "objective.created",
                "test",
                "objective",
                obj_id.to_string(),
                Some(obj_id),
                corr,
                json!({"title": "Build M1"}),
            );
            let env1 = store.create_objective(&obj, &ev1).unwrap();
            assert_eq!(env1.sequence, 1);

            let ev2 = NewEvent::new(
                "objective.state_changed",
                "test",
                "objective",
                obj_id.to_string(),
                Some(obj_id),
                corr,
                json!({"from": "created", "to": "planning"}),
            );
            let (updated, env2) = store
                .update_objective_status(obj_id, 1, ObjectiveState::Planning, None, &ev2)
                .unwrap();
            assert_eq!(updated.status, ObjectiveState::Planning);
            assert_eq!(updated.version, 2);
            assert_eq!(env2.sequence, 2);

            // Optimistic concurrency conflict check
            let conflict = store.update_objective_status(
                obj_id,
                1,
                ObjectiveState::Ready,
                None,
                &ev2,
            );
            assert!(matches!(conflict, Err(StorageError::VersionConflict { .. })));
        }

        // Reopen from disk to simulate restart
        let reopened = SqliteStore::open(&db_path).unwrap();
        let loaded = reopened.get_objective(obj_id).unwrap();
        assert_eq!(loaded.status, ObjectiveState::Planning);
        assert_eq!(loaded.version, 2);

        let replayed = reopened.list_events_since(1, Some(obj_id), 100).unwrap();
        assert_eq!(replayed.len(), 1);
        assert_eq!(replayed[0].sequence, 2);
        assert_eq!(replayed[0].event_type, "objective.state_changed");

        let _ = std::fs::remove_dir_all(&dir);
    }
}
