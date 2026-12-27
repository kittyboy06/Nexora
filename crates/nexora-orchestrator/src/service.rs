use crate::OrchestratorError;
use chrono::Utc;
use nexora_domain::{
    Approval, ApprovalId, ApprovalStatus, ArchiveMessage, Conversation, ConversationId,
    CorrelationId, DomainError, Evidence, EvidenceId, EventEnvelope, MemoryCategory, MemoryId,
    MemoryItem, MemoryScope, MemorySourceType, MemoryStatus, NewEvent, Objective, ObjectiveId,
    ObjectiveState, OperatingMode, PlanId, PlanVersion, PolicyRule, RiskTier, StepId, StepState,
    TaskStep,
};
use nexora_storage::SqliteStore;
use serde::Deserialize;
use serde_json::json;
use std::collections::{HashMap, HashSet};
use tokio::sync::broadcast;

#[derive(Debug, Clone, Deserialize)]
pub struct CreateObjectiveInput {
    pub title: String,
    pub description: String,
    #[serde(default)]
    pub acceptance_criteria: Vec<String>,
    #[serde(default)]
    pub constraints: Vec<String>,
    #[serde(default = "default_workspace")]
    pub workspace_scope: String,
    #[serde(default)]
    pub operating_mode: OperatingMode,
}

fn default_workspace() -> String {
    "/workspace".to_string()
}

#[derive(Debug, Clone, Deserialize)]
pub struct NewStepInput {
    pub client_ref: Option<String>,
    pub goal: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub depends_on_refs: Vec<String>,
    #[serde(default)]
    pub expected_inputs: Vec<String>,
    #[serde(default)]
    pub expected_outputs: Vec<String>,
    pub model_role: Option<String>,
    #[serde(default)]
    pub candidate_skills: Vec<String>,
    #[serde(default)]
    pub tool_capabilities: Vec<String>,
    #[serde(default)]
    pub risk_tier: RiskTier,
    pub workspace_scope: Option<String>,
    #[serde(default)]
    pub acceptance_checks: Vec<String>,
    #[serde(default = "default_retry_budget")]
    pub retry_budget: i32,
    #[serde(default = "default_timeout_secs")]
    pub timeout_secs: i64,
}

fn default_retry_budget() -> i32 {
    2
}

fn default_timeout_secs() -> i64 {
    300
}

#[derive(Debug, Clone, Deserialize)]
pub struct ProposePlanInput {
    pub reason: String,
    pub steps: Vec<NewStepInput>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct RequestApprovalInput {
    pub step_id: Option<StepId>,
    pub action_summary: String,
    pub target: String,
    pub risk_tier: RiskTier,
    pub matched_policy: String,
    pub consequences: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct RecordEvidenceInput {
    pub step_id: Option<StepId>,
    pub kind: String,
    pub summary: String,
    pub verified: bool,
}

/// Coordinates durable objective, plan, step, approval, and event lifecycles.
#[derive(Clone)]
pub struct Orchestrator {
    store: SqliteStore,
    events_tx: broadcast::Sender<EventEnvelope>,
}

impl Orchestrator {
    pub fn new(store: SqliteStore) -> Self {
        let (events_tx, _) = broadcast::channel(512);
        Self { store, events_tx }
    }

    pub fn store(&self) -> &SqliteStore {
        &self.store
    }

    pub fn subscribe_events(&self) -> broadcast::Receiver<EventEnvelope> {
        self.events_tx.subscribe()
    }

    fn emit(&self, envelope: EventEnvelope) -> EventEnvelope {
        let _ = self.events_tx.send(envelope.clone());
        envelope
    }

    pub fn create_objective(
        &self,
        input: CreateObjectiveInput,
    ) -> Result<Objective, OrchestratorError> {
        if input.title.trim().is_empty() {
            return Err(DomainError::Validation("objective title cannot be empty".into()).into());
        }
        let now = Utc::now();
        let id = ObjectiveId::new();
        let corr = CorrelationId::new();
        let obj = Objective {
            id,
            title: input.title,
            description: input.description,
            acceptance_criteria: input.acceptance_criteria,
            constraints: input.constraints,
            workspace_scope: input.workspace_scope,
            operating_mode: input.operating_mode,
            status: ObjectiveState::Created,
            active_plan_version: None,
            version: 1,
            created_at: now,
            updated_at: now,
        };
        let event = NewEvent::new(
            "objective.created",
            "orchestrator",
            "objective",
            id.to_string(),
            Some(id),
            corr,
            json!({
                "title": obj.title,
                "operating_mode": obj.operating_mode,
                "workspace_scope": obj.workspace_scope,
            }),
        );
        let env = self.store.create_objective(&obj, &event)?;
        self.emit(env);
        Ok(obj)
    }

    pub fn get_objective(&self, id: ObjectiveId) -> Result<Objective, OrchestratorError> {
        Ok(self.store.get_objective(id)?)
    }

    pub fn list_objectives(&self) -> Result<Vec<Objective>, OrchestratorError> {
        Ok(self.store.list_objectives()?)
    }

    pub fn transition_objective(
        &self,
        id: ObjectiveId,
        next: ObjectiveState,
        reason: impl Into<String>,
    ) -> Result<Objective, OrchestratorError> {
        let current = self.store.get_objective(id)?;
        let validated = current.status.transition_to(next)?;
        let reason_str = reason.into();
        let event_type = match validated {
            ObjectiveState::Paused => "task.paused",
            ObjectiveState::Cancelled => "task.cancelled",
            ObjectiveState::Completed => "task.completed",
            ObjectiveState::Running if current.status == ObjectiveState::Paused => "task.resumed",
            _ => "objective.state_changed",
        };
        let event = NewEvent::new(
            event_type,
            "orchestrator",
            "objective",
            id.to_string(),
            Some(id),
            CorrelationId::new(),
            json!({
                "from": current.status,
                "to": validated,
                "reason": reason_str,
            }),
        );
        let (updated, env) = self.store.update_objective_status(
            id,
            current.version,
            validated,
            None,
            &event,
        )?;
        self.emit(env);
        Ok(updated)
    }

    pub fn propose_plan(
        &self,
        objective_id: ObjectiveId,
        input: ProposePlanInput,
    ) -> Result<(PlanVersion, Vec<TaskStep>), OrchestratorError> {
        if input.steps.is_empty() {
            return Err(OrchestratorError::InvalidPlan(
                "plan must contain at least one step".into(),
            ));
        }

        let mut obj = self.store.get_objective(objective_id)?;
        if obj.status == ObjectiveState::Created {
            let ev = NewEvent::new(
                "objective.state_changed",
                "orchestrator",
                "objective",
                objective_id.to_string(),
                Some(objective_id),
                CorrelationId::new(),
                json!({"from": obj.status, "to": ObjectiveState::Planning, "reason": "plan proposal started"}),
            );
            let (updated, env) = self.store.update_objective_status(
                objective_id,
                obj.version,
                ObjectiveState::Planning,
                None,
                &ev,
            )?;
            self.emit(env);
            obj = updated;
        } else if obj.status != ObjectiveState::Planning {
            let next = obj.status.transition_to(ObjectiveState::Planning)?;
            let ev = NewEvent::new(
                "objective.state_changed",
                "orchestrator",
                "objective",
                objective_id.to_string(),
                Some(objective_id),
                CorrelationId::new(),
                json!({"from": obj.status, "to": next, "reason": "replanning"}),
            );
            let (updated, env) = self.store.update_objective_status(
                objective_id,
                obj.version,
                next,
                None,
                &ev,
            )?;
            self.emit(env);
            obj = updated;
        }

        let existing_plans = self.store.list_plans_for_objective(objective_id)?;
        let next_version = existing_plans.last().map(|p| p.version + 1).unwrap_or(1);
        let plan_id = PlanId::new();
        let now = Utc::now();

        let mut ref_to_id: HashMap<String, StepId> = HashMap::new();
        let mut step_ids: Vec<StepId> = Vec::with_capacity(input.steps.len());
        for (idx, step_in) in input.steps.iter().enumerate() {
            let sid = StepId::new();
            step_ids.push(sid);
            let key = step_in
                .client_ref
                .clone()
                .unwrap_or_else(|| format!("step_{idx}"));
            if ref_to_id.insert(key.clone(), sid).is_some() {
                return Err(OrchestratorError::InvalidPlan(format!(
                    "duplicate step reference: {key}"
                )));
            }
        }

        let mut steps = Vec::with_capacity(input.steps.len());
        for (idx, step_in) in input.steps.iter().enumerate() {
            let sid = step_ids[idx];
            let mut deps = Vec::with_capacity(step_in.depends_on_refs.len());
            for dep_ref in &step_in.depends_on_refs {
                let dep_id = ref_to_id.get(dep_ref).copied().ok_or_else(|| {
                    OrchestratorError::InvalidPlan(format!("unknown dependency ref: {dep_ref}"))
                })?;
                if dep_id == sid {
                    return Err(OrchestratorError::InvalidPlan(
                        "step cannot depend on itself".into(),
                    ));
                }
                deps.push(dep_id);
            }
            let status = if deps.is_empty() {
                StepState::Ready
            } else {
                StepState::Pending
            };
            steps.push(TaskStep {
                id: sid,
                plan_id,
                objective_id,
                goal: step_in.goal.clone(),
                description: step_in.description.clone(),
                dependencies: deps,
                expected_inputs: step_in.expected_inputs.clone(),
                expected_outputs: step_in.expected_outputs.clone(),
                model_role: step_in.model_role.clone(),
                candidate_skills: step_in.candidate_skills.clone(),
                tool_capabilities: step_in.tool_capabilities.clone(),
                risk_tier: step_in.risk_tier,
                workspace_scope: step_in
                    .workspace_scope
                    .clone()
                    .unwrap_or_else(|| obj.workspace_scope.clone()),
                acceptance_checks: step_in.acceptance_checks.clone(),
                retry_budget: step_in.retry_budget,
                retry_count: 0,
                timeout_secs: step_in.timeout_secs,
                status,
                version: 1,
                created_at: now,
                updated_at: now,
            });
        }

        validate_dag(&steps)?;

        let auto_approve = obj.operating_mode == OperatingMode::Autopilot;
        let plan = PlanVersion {
            id: plan_id,
            objective_id,
            version: next_version,
            reason: input.reason,
            approved: auto_approve,
            approved_by: if auto_approve {
                Some("autopilot".to_string())
            } else {
                None
            },
            created_at: now,
        };

        let plan_event = NewEvent::new(
            "plan.proposed",
            "orchestrator",
            "plan",
            plan_id.to_string(),
            Some(objective_id),
            CorrelationId::new(),
            json!({
                "plan_id": plan_id,
                "version": next_version,
                "step_count": steps.len(),
                "auto_approved": auto_approve,
            }),
        );
        let env = self.store.create_plan_with_steps(&plan, &steps, &plan_event)?;
        self.emit(env);

        let target_state = if auto_approve {
            ObjectiveState::Ready
        } else {
            ObjectiveState::AwaitingPlanApproval
        };
        let state_ev = NewEvent::new(
            "objective.state_changed",
            "orchestrator",
            "objective",
            objective_id.to_string(),
            Some(objective_id),
            CorrelationId::new(),
            json!({"from": obj.status, "to": target_state, "plan_version": next_version}),
        );
        let (_, state_env) = self.store.update_objective_status(
            objective_id,
            obj.version,
            target_state,
            Some(next_version),
            &state_ev,
        )?;
        self.emit(state_env);

        Ok((plan, steps))
    }

    pub fn approve_plan(
        &self,
        objective_id: ObjectiveId,
        plan_id: PlanId,
        approved_by: impl Into<String>,
    ) -> Result<Objective, OrchestratorError> {
        let approver = approved_by.into();
        let obj = self.store.get_objective(objective_id)?;
        let next = obj.status.transition_to(ObjectiveState::Ready)?;

        let plan_ev = NewEvent::new(
            "plan.approved",
            "orchestrator",
            "plan",
            plan_id.to_string(),
            Some(objective_id),
            CorrelationId::new(),
            json!({"plan_id": plan_id, "approved_by": approver}),
        );
        let env1 = self.store.approve_plan(plan_id, &approver, &plan_ev)?;
        self.emit(env1);

        let state_ev = NewEvent::new(
            "objective.state_changed",
            "orchestrator",
            "objective",
            objective_id.to_string(),
            Some(objective_id),
            CorrelationId::new(),
            json!({"from": obj.status, "to": next, "reason": "plan approved"}),
        );
        let (updated, env2) = self.store.update_objective_status(
            objective_id,
            obj.version,
            next,
            None,
            &state_ev,
        )?;
        self.emit(env2);
        Ok(updated)
    }

    pub fn list_plans(&self, objective_id: ObjectiveId) -> Result<Vec<PlanVersion>, OrchestratorError> {
        Ok(self.store.list_plans_for_objective(objective_id)?)
    }

    pub fn list_steps(&self, plan_id: PlanId) -> Result<Vec<TaskStep>, OrchestratorError> {
        Ok(self.store.list_steps_for_plan(plan_id)?)
    }

    pub fn transition_step(
        &self,
        step_id: StepId,
        next: StepState,
        reason: impl Into<String>,
    ) -> Result<TaskStep, OrchestratorError> {
        let step = self.store.get_step(step_id)?;
        let validated = step.status.transition_to(next)?;
        let ev = NewEvent::new(
            "step.state_changed",
            "orchestrator",
            "step",
            step_id.to_string(),
            Some(step.objective_id),
            CorrelationId::new(),
            json!({
                "step_id": step_id,
                "from": step.status,
                "to": validated,
                "reason": reason.into(),
            }),
        );
        let (updated, env) = self.store.update_step_status(step_id, step.version, validated, &ev)?;
        self.emit(env);

        // If step succeeded, promote any dependent pending steps whose dependencies all succeeded.
        if validated == StepState::Succeeded {
            let all_steps = self.store.list_steps_for_plan(step.plan_id)?;
            let succeeded: HashSet<StepId> = all_steps
                .iter()
                .filter(|s| s.status == StepState::Succeeded)
                .map(|s| s.id)
                .collect();
            for candidate in all_steps {
                if candidate.status == StepState::Pending
                    && candidate.dependencies.iter().all(|d| succeeded.contains(d))
                {
                    let ready_ev = NewEvent::new(
                        "step.ready",
                        "orchestrator",
                        "step",
                        candidate.id.to_string(),
                        Some(candidate.objective_id),
                        CorrelationId::new(),
                        json!({"step_id": candidate.id}),
                    );
                    if let Ok((_, ready_env)) = self.store.update_step_status(
                        candidate.id,
                        candidate.version,
                        StepState::Ready,
                        &ready_ev,
                    ) {
                        self.emit(ready_env);
                    }
                }
            }
        }

        Ok(updated)
    }

    pub fn request_approval(
        &self,
        objective_id: ObjectiveId,
        input: RequestApprovalInput,
    ) -> Result<Approval, OrchestratorError> {
        let approval = Approval {
            id: ApprovalId::new(),
            objective_id,
            step_id: input.step_id,
            action_summary: input.action_summary,
            target: input.target,
            risk_tier: input.risk_tier,
            matched_policy: input.matched_policy,
            consequences: input.consequences,
            status: ApprovalStatus::Pending,
            decided_by: None,
            decided_at: None,
            created_at: Utc::now(),
        };
        let ev = NewEvent::new(
            "approval.requested",
            "orchestrator",
            "approval",
            approval.id.to_string(),
            Some(objective_id),
            CorrelationId::new(),
            json!({
                "approval_id": approval.id,
                "step_id": approval.step_id,
                "action_summary": approval.action_summary,
                "target": approval.target,
                "risk_tier": approval.risk_tier,
            }),
        );
        let env = self.store.create_approval(&approval, &ev)?;
        self.emit(env);
        Ok(approval)
    }

    pub fn decide_approval(
        &self,
        approval_id: ApprovalId,
        granted: bool,
        decided_by: impl Into<String>,
    ) -> Result<Approval, OrchestratorError> {
        let decision = if granted {
            ApprovalStatus::Granted
        } else {
            ApprovalStatus::Rejected
        };
        let event_type = if granted {
            "approval.granted"
        } else {
            "approval.rejected"
        };
        let decider = decided_by.into();
        let ev = NewEvent::new(
            event_type,
            "orchestrator",
            "approval",
            approval_id.to_string(),
            None,
            CorrelationId::new(),
            json!({"approval_id": approval_id, "decided_by": decider, "status": decision}),
        );
        let (updated, env) = self.store.decide_approval(approval_id, decision, &decider, &ev)?;
        self.emit(env);
        Ok(updated)
    }

    pub fn list_approvals(
        &self,
        objective_id: Option<ObjectiveId>,
    ) -> Result<Vec<Approval>, OrchestratorError> {
        Ok(self.store.list_approvals(objective_id)?)
    }

    pub fn record_evidence(
        &self,
        objective_id: ObjectiveId,
        input: RecordEvidenceInput,
    ) -> Result<Evidence, OrchestratorError> {
        let evidence = Evidence {
            id: EvidenceId::new(),
            objective_id,
            step_id: input.step_id,
            kind: input.kind,
            summary: input.summary,
            artifact_id: None,
            verified: input.verified,
            created_at: Utc::now(),
        };
        let ev = NewEvent::new(
            "evidence.recorded",
            "orchestrator",
            "evidence",
            evidence.id.to_string(),
            Some(objective_id),
            CorrelationId::new(),
            json!({
                "evidence_id": evidence.id,
                "step_id": evidence.step_id,
                "kind": evidence.kind,
                "verified": evidence.verified,
            }),
        );
        let env = self.store.record_evidence(&evidence, None, &ev)?;
        self.emit(env);
        Ok(evidence)
    }

    pub fn list_evidence(&self, objective_id: ObjectiveId) -> Result<Vec<Evidence>, OrchestratorError> {
        Ok(self.store.list_evidence(objective_id)?)
    }

    pub fn replay_events(
        &self,
        since_sequence: i64,
        objective_id: Option<ObjectiveId>,
        limit: usize,
    ) -> Result<Vec<EventEnvelope>, OrchestratorError> {
        Ok(self.store.list_events_since(since_sequence, objective_id, limit)?)
    }

    // ── Continuity Systems (M3) ─────────────────────────────────────────────

    pub fn create_conversation(
        &self,
        title: &str,
        exclude_from_learning: bool,
    ) -> Result<Conversation, OrchestratorError> {
        let conv = self.store.create_conversation(title, exclude_from_learning)?;
        let ev = NewEvent::new(
            "conversation.created",
            "orchestrator",
            "conversation",
            conv.id.to_string(),
            None,
            CorrelationId::new(),
            json!({ "title": conv.title, "exclude_from_learning": conv.exclude_from_learning }),
        );
        if let Ok(env) = self.store.append_event(&ev) {
            self.emit(env);
        }
        Ok(conv)
    }

    pub fn list_conversations(&self) -> Result<Vec<Conversation>, OrchestratorError> {
        Ok(self.store.list_conversations()?)
    }

    pub fn set_conversation_learning_excluded(
        &self,
        id: ConversationId,
        excluded: bool,
    ) -> Result<Conversation, OrchestratorError> {
        let updated = self.store.set_conversation_learning_excluded(id, excluded)?;
        if excluded {
            let _ = self.store.delete_rag_source("chat", &id.to_string());
        }
        Ok(updated)
    }

    pub fn delete_conversation(&self, id: ConversationId) -> Result<(), OrchestratorError> {
        self.store.delete_conversation(id)?;
        let _ = self.store.delete_rag_source("chat", &id.to_string());
        Ok(())
    }

    pub fn append_message(
        &self,
        conversation_id: ConversationId,
        role: &str,
        content: &str,
        objective_id: Option<ObjectiveId>,
    ) -> Result<ArchiveMessage, OrchestratorError> {
        Ok(self
            .store
            .append_message(conversation_id, role, content, objective_id, None, None)?)
    }

    pub fn list_messages(
        &self,
        conversation_id: ConversationId,
        limit: usize,
    ) -> Result<Vec<ArchiveMessage>, OrchestratorError> {
        Ok(self.store.list_messages(conversation_id, limit)?)
    }

    pub fn search_messages(
        &self,
        query: &str,
        limit: usize,
    ) -> Result<Vec<ArchiveMessage>, OrchestratorError> {
        Ok(self.store.search_messages(query, limit)?)
    }

    pub fn create_memory_item(
        &self,
        category: MemoryCategory,
        statement: &str,
        source_type: MemorySourceType,
        source_ref: Option<&str>,
        confidence: f64,
        scope: MemoryScope,
        scope_ref: Option<&str>,
        status: MemoryStatus,
    ) -> Result<MemoryItem, OrchestratorError> {
        let item = self.store.create_memory_item(
            category,
            statement,
            source_type,
            source_ref,
            confidence,
            scope,
            scope_ref,
            status,
        )?;
        let ev = NewEvent::new(
            "memory.candidate_created",
            "orchestrator",
            "memory",
            item.id.to_string(),
            None,
            CorrelationId::new(),
            json!({ "category": item.category, "status": item.status, "statement": item.statement }),
        );
        if let Ok(env) = self.store.append_event(&ev) {
            self.emit(env);
        }
        Ok(item)
    }

    pub fn list_memory_items(&self) -> Result<Vec<MemoryItem>, OrchestratorError> {
        Ok(self.store.list_memory_items()?)
    }

    pub fn retrieve_relevant_memories(
        &self,
        query: &str,
        scope_ref: Option<&str>,
        limit: usize,
    ) -> Result<Vec<MemoryItem>, OrchestratorError> {
        Ok(self.store.retrieve_relevant_memories(query, scope_ref, limit)?)
    }

    pub fn confirm_memory_item(&self, id: MemoryId) -> Result<MemoryItem, OrchestratorError> {
        let item = self.store.confirm_memory_item(id)?;
        let ev = NewEvent::new(
            "memory.accepted",
            "orchestrator",
            "memory",
            item.id.to_string(),
            None,
            CorrelationId::new(),
            json!({ "memory_id": item.id, "version": item.version }),
        );
        if let Ok(env) = self.store.append_event(&ev) {
            self.emit(env);
        }
        Ok(item)
    }

    pub fn delete_memory_item(&self, id: MemoryId) -> Result<(), OrchestratorError> {
        self.store.delete_memory_item(id)?;
        let _ = self.store.delete_rag_source("memory", &id.to_string());
        Ok(())
    }

    pub fn list_policy_rules(&self) -> Result<Vec<PolicyRule>, OrchestratorError> {
        Ok(self.store.list_policy_rules()?)
    }

    pub fn create_user_policy_rule(
        &self,
        id: &str,
        title: &str,
        domain: &str,
        statement: &str,
        effect: &str,
        priority: i32,
        rationale: &str,
    ) -> Result<PolicyRule, OrchestratorError> {
        Ok(self
            .store
            .create_user_policy_rule(id, title, domain, statement, effect, priority, rationale)?)
    }

    pub fn toggle_policy_rule(
        &self,
        id: &str,
        enabled: bool,
    ) -> Result<PolicyRule, OrchestratorError> {
        Ok(self.store.toggle_policy_rule(id, enabled)?)
    }
}

fn validate_dag(steps: &[TaskStep]) -> Result<(), OrchestratorError> {
    let mut indegree: HashMap<StepId, usize> = HashMap::new();
    let mut adj: HashMap<StepId, Vec<StepId>> = HashMap::new();
    for s in steps {
        indegree.entry(s.id).or_insert(0);
        for dep in &s.dependencies {
            *indegree.entry(s.id).or_insert(0) += 1;
            adj.entry(*dep).or_default().push(s.id);
        }
    }
    let mut queue: Vec<StepId> = indegree
        .iter()
        .filter_map(|(id, &deg)| if deg == 0 { Some(*id) } else { None })
        .collect();
    let mut visited = 0usize;
    while let Some(node) = queue.pop() {
        visited += 1;
        if let Some(children) = adj.get(&node) {
            for &child in children {
                if let Some(deg) = indegree.get_mut(&child) {
                    *deg -= 1;
                    if *deg == 0 {
                        queue.push(child);
                    }
                }
            }
        }
    }
    if visited != steps.len() {
        return Err(OrchestratorError::InvalidPlan(
            "plan dependencies contain a cycle".into(),
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dag_dependency_promotion_on_step_completion() {
        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let obj = orch
            .create_objective(CreateObjectiveInput {
                title: "Test DAG".into(),
                description: "Two-step plan".into(),
                acceptance_criteria: vec!["Both steps succeed".into()],
                constraints: vec![],
                workspace_scope: "/workspace".into(),
                operating_mode: OperatingMode::Supervised,
            })
            .unwrap();

        let (plan, steps) = orch
            .propose_plan(
                obj.id,
                ProposePlanInput {
                    reason: "Initial plan".into(),
                    steps: vec![
                        NewStepInput {
                            client_ref: Some("s1".into()),
                            goal: "Inspect repo".into(),
                            description: "Read files".into(),
                            depends_on_refs: vec![],
                            expected_inputs: vec![],
                            expected_outputs: vec!["summary".into()],
                            model_role: Some("researcher".into()),
                            candidate_skills: vec![],
                            tool_capabilities: vec!["fs.read".into()],
                            risk_tier: RiskTier::Low,
                            workspace_scope: None,
                            acceptance_checks: vec![],
                            retry_budget: 2,
                            timeout_secs: 60,
                        },
                        NewStepInput {
                            client_ref: Some("s2".into()),
                            goal: "Report findings".into(),
                            description: "Summarize".into(),
                            depends_on_refs: vec!["s1".into()],
                            expected_inputs: vec!["summary".into()],
                            expected_outputs: vec!["report".into()],
                            model_role: Some("generalist".into()),
                            candidate_skills: vec![],
                            tool_capabilities: vec![],
                            risk_tier: RiskTier::Low,
                            workspace_scope: None,
                            acceptance_checks: vec![],
                            retry_budget: 2,
                            timeout_secs: 60,
                        },
                    ],
                },
            )
            .unwrap();

        assert_eq!(steps[0].status, StepState::Ready);
        assert_eq!(steps[1].status, StepState::Pending);

        let obj = orch.approve_plan(obj.id, plan.id, "user").unwrap();
        assert_eq!(obj.status, ObjectiveState::Ready);

        orch.transition_step(steps[0].id, StepState::Running, "starting").unwrap();
        orch.transition_step(steps[0].id, StepState::Succeeded, "done").unwrap();

        let updated_steps = orch.list_steps(plan.id).unwrap();
        assert_eq!(updated_steps[1].status, StepState::Ready);
    }

    #[test]
    fn rejects_cyclic_plan() {
        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let obj = orch
            .create_objective(CreateObjectiveInput {
                title: "Cycle".into(),
                description: "".into(),
                acceptance_criteria: vec![],
                constraints: vec![],
                workspace_scope: "/workspace".into(),
                operating_mode: OperatingMode::Supervised,
            })
            .unwrap();

        let err = orch.propose_plan(
            obj.id,
            ProposePlanInput {
                reason: "bad".into(),
                steps: vec![
                    NewStepInput {
                        client_ref: Some("a".into()),
                        goal: "A".into(),
                        description: "".into(),
                        depends_on_refs: vec!["b".into()],
                        expected_inputs: vec![],
                        expected_outputs: vec![],
                        model_role: None,
                        candidate_skills: vec![],
                        tool_capabilities: vec![],
                        risk_tier: RiskTier::Low,
                        workspace_scope: None,
                        acceptance_checks: vec![],
                        retry_budget: 1,
                        timeout_secs: 30,
                    },
                    NewStepInput {
                        client_ref: Some("b".into()),
                        goal: "B".into(),
                        description: "".into(),
                        depends_on_refs: vec!["a".into()],
                        expected_inputs: vec![],
                        expected_outputs: vec![],
                        model_role: None,
                        candidate_skills: vec![],
                        tool_capabilities: vec![],
                        risk_tier: RiskTier::Low,
                        workspace_scope: None,
                        acceptance_checks: vec![],
                        retry_budget: 1,
                        timeout_secs: 30,
                    },
                ],
            },
        );
        assert!(matches!(err, Err(OrchestratorError::InvalidPlan(_))));
    }
}
