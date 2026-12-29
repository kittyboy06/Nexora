use crate::{Orchestrator, OrchestratorError, RecordEvidenceInput, RequestApprovalInput};
use nexora_context::{ContextAssembler, ContextInput};
use nexora_domain::{ObjectiveId, ObjectiveState, RiskTier, StepState};
use nexora_llm::{ChatMessage, EmbeddingProvider, InferenceRequest, LlmProvider};
use nexora_tools::{ExecutionRuntime, ToolError, ToolInvocation};
use nexora_verify::{CompletionGate, LoopGuard};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::path::PathBuf;
use std::sync::Arc;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "action", rename_all = "snake_case")]
pub enum AgentProposal {
    CallTool { tool_id: String, arguments: Value },
    CompleteStep { summary: String },
    Blocked { reason: String },
}

/// Safe single-agent execution loop for M2.
#[derive(Clone)]
pub struct AgentRunner {
    orchestrator: Orchestrator,
    llm: Arc<dyn LlmProvider>,
    embedder: Option<Arc<dyn EmbeddingProvider>>,
    runtime: ExecutionRuntime,
    model_id: String,
}

impl AgentRunner {
    pub fn new(
        orchestrator: Orchestrator,
        llm: Arc<dyn LlmProvider>,
        runtime: ExecutionRuntime,
        model_id: impl Into<String>,
    ) -> Self {
        Self {
            orchestrator,
            llm,
            embedder: None,
            runtime,
            model_id: model_id.into(),
        }
    }

    pub fn with_embedder(mut self, embedder: Arc<dyn EmbeddingProvider>) -> Self {
        self.embedder = Some(embedder);
        self
    }

    pub async fn run_objective(&self, objective_id: ObjectiveId) -> Result<ObjectiveState, OrchestratorError> {
        let obj = self.orchestrator.get_objective(objective_id)?;
        if obj.status == ObjectiveState::Ready {
            self.orchestrator
                .transition_objective(objective_id, ObjectiveState::Running, "agent loop started")?;
        } else if obj.status != ObjectiveState::Running {
            return Ok(obj.status);
        }

        let plans = self.orchestrator.list_plans(objective_id)?;
        let Some(active_plan) = plans.last() else {
            self.orchestrator
                .transition_objective(objective_id, ObjectiveState::Blocked, "no plan found")?;
            return Ok(ObjectiveState::Blocked);
        };

        let mut loop_guard = LoopGuard::new(16, 2);
        let completion_gate = CompletionGate;
        let workspace = PathBuf::from(&obj.workspace_scope);

        loop {
            let current_obj = self.orchestrator.get_objective(objective_id)?;
            if current_obj.status != ObjectiveState::Running {
                return Ok(current_obj.status);
            }

            let steps = self.orchestrator.list_steps(active_plan.id)?;
            let next_ready = steps.into_iter().find(|s| s.status == StepState::Ready);

            let Some(step) = next_ready else {
                // No ready steps left: verify overall objective evidence
                let all_evidence = self.orchestrator.list_evidence(objective_id)?;
                self.orchestrator.transition_objective(
                    objective_id,
                    ObjectiveState::Verifying,
                    "all steps processed; verifying evidence",
                )?;
                let final_state = if completion_gate.verify_objective(&all_evidence).is_ok() {
                    ObjectiveState::Completed
                } else {
                    ObjectiveState::Unverified
                };
                self.orchestrator.transition_objective(
                    objective_id,
                    final_state,
                    "completion gate evaluated",
                )?;
                return Ok(final_state);
            };

            self.orchestrator
                .transition_step(step.id, StepState::Running, "agent executing step")?;

            let mut observations: Vec<String> = Vec::new();
            let tools = self.runtime.registry().list();
            let policy_rules = self.orchestrator.list_policy_rules().unwrap_or_default();
            let query_text = format!("{} {}", current_obj.title, step.goal);
            let memories = self
                .orchestrator
                .retrieve_relevant_memories(&query_text, Some(&current_obj.workspace_scope), 5)
                .unwrap_or_default();
            let rag_excerpts: Vec<String> = match &self.embedder {
                Some(emb) => self
                    .orchestrator
                    .hybrid_rag_search(emb.as_ref(), &query_text, None, 5)
                    .await
                    .unwrap_or_default()
                    .into_iter()
                    .map(|h| {
                        format!(
                            "[{} | {} | rrf:{:.4}] {}",
                            h.source_kind, h.title, h.rrf_score, h.snippet
                        )
                    })
                    .collect(),
                None => Vec::new(),
            };
            let assembler = ContextAssembler;

            loop {
                let ctx = assembler.assemble(&ContextInput {
                    objective: &current_obj,
                    step: &step,
                    policy_rules: &policy_rules,
                    memories: &memories,
                    conversation_excerpts: &[],
                    rag_excerpts: &rag_excerpts,
                    tools: &tools,
                    observations: &observations,
                    max_chars: 16_000,
                });

                let resp = match self
                    .llm
                    .generate(InferenceRequest {
                        model_id: self.model_id.clone(),
                        messages: vec![
                            ChatMessage {
                                role: "system".into(),
                                content: ctx.system_prompt,
                            },
                            ChatMessage {
                                role: "user".into(),
                                content: ctx.user_prompt,
                            },
                        ],
                        json_schema: None,
                        temperature: 0.1,
                        max_tokens: 512,
                    })
                    .await
                {
                    Ok(r) => r,
                    Err(e) => {
                        self.orchestrator.transition_step(
                            step.id,
                            StepState::Failed,
                            format!("llm error: {e}"),
                        )?;
                        self.orchestrator.transition_objective(
                            objective_id,
                            ObjectiveState::Failed,
                            format!("llm error: {e}"),
                        )?;
                        return Ok(ObjectiveState::Failed);
                    }
                };

                let cleaned = extract_json_object(&resp.content);
                let proposal: AgentProposal = match serde_json::from_str(cleaned) {
                    Ok(p) => p,
                    Err(e) => {
                        self.orchestrator.transition_step(
                            step.id,
                            StepState::Failed,
                            format!("invalid proposal JSON: {e}"),
                        )?;
                        self.orchestrator.transition_objective(
                            objective_id,
                            ObjectiveState::Failed,
                            "model returned invalid proposal JSON",
                        )?;
                        return Ok(ObjectiveState::Failed);
                    }
                };

                match proposal {
                    AgentProposal::CallTool { tool_id, arguments } => {
                        if let Err(loop_err) = loop_guard.record_action(&tool_id, &arguments) {
                            self.orchestrator.transition_step(
                                step.id,
                                StepState::Blocked,
                                loop_err.to_string(),
                            )?;
                            self.orchestrator.transition_objective(
                                objective_id,
                                ObjectiveState::Blocked,
                                loop_err.to_string(),
                            )?;
                            return Ok(ObjectiveState::Blocked);
                        }

                        let approvals = self.orchestrator.list_approvals(Some(objective_id))?;
                        match self.runtime.execute(ToolInvocation {
                            tool_id: &tool_id,
                            arguments,
                            workspace_scope: &workspace,
                            operating_mode: current_obj.operating_mode,
                            step_id: Some(step.id),
                            approvals: &approvals,
                        }) {
                            Ok(outcome) => {
                                let summary = format!("Executed {tool_id}: {}", outcome.output);
                                self.orchestrator.record_evidence(
                                    objective_id,
                                    RecordEvidenceInput {
                                        step_id: Some(step.id),
                                        kind: format!("tool.{tool_id}"),
                                        summary: summary.clone(),
                                        verified: true,
                                    },
                                )?;
                                observations.push(summary);
                            }
                            Err(ToolError::ApprovalRequired {
                                matched_policy,
                                consequences,
                                target,
                            }) => {
                                self.orchestrator.request_approval(
                                    objective_id,
                                    RequestApprovalInput {
                                        step_id: Some(step.id),
                                        action_summary: format!("Execute {tool_id}"),
                                        target,
                                        risk_tier: RiskTier::Medium,
                                        matched_policy,
                                        consequences,
                                    },
                                )?;
                                self.orchestrator.transition_step(
                                    step.id,
                                    StepState::WaitingApproval,
                                    "waiting for user approval",
                                )?;
                                self.orchestrator.transition_objective(
                                    objective_id,
                                    ObjectiveState::WaitingApproval,
                                    "waiting for user approval",
                                )?;
                                return Ok(ObjectiveState::WaitingApproval);
                            }
                            Err(err) => {
                                observations.push(format!("Tool error ({tool_id}): {err}"));
                            }
                        }
                    }
                    AgentProposal::CompleteStep { summary } => {
                        let ev = self.orchestrator.list_evidence(objective_id)?;
                        if let Err(verr) = completion_gate.verify_step(step.id, &ev) {
                            self.orchestrator.transition_step(
                                step.id,
                                StepState::Unverified,
                                verr.to_string(),
                            )?;
                            self.orchestrator.transition_objective(
                                objective_id,
                                ObjectiveState::Verifying,
                                "verifying step completion",
                            )?;
                            self.orchestrator.transition_objective(
                                objective_id,
                                ObjectiveState::Unverified,
                                format!("completion rejected: {verr}"),
                            )?;
                            return Ok(ObjectiveState::Unverified);
                        }
                        self.orchestrator.transition_step(
                            step.id,
                            StepState::Succeeded,
                            summary,
                        )?;
                        break;
                    }
                    AgentProposal::Blocked { reason } => {
                        self.orchestrator.transition_step(
                            step.id,
                            StepState::Blocked,
                            &reason,
                        )?;
                        self.orchestrator.transition_objective(
                            objective_id,
                            ObjectiveState::Blocked,
                            reason,
                        )?;
                        return Ok(ObjectiveState::Blocked);
                    }
                }
            }
        }
    }
}

/// Extract a JSON object from raw model output (handles ```json ... ``` fences or leading prose).
pub(crate) fn extract_json_object(raw: &str) -> &str {
    let trimmed = raw.trim();
    if let (Some(start), Some(end)) = (trimmed.find('{'), trimmed.rfind('}'))
        && start <= end
    {
        return &trimmed[start..=end];
    }
    trimmed
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{CreateObjectiveInput, NewStepInput, ProposePlanInput};
    use nexora_domain::OperatingMode;
    use nexora_llm::MockLlmProvider;
    use nexora_storage::SqliteStore;
    use nexora_tools::ToolRegistry;
    use serde_json::json;

    #[tokio::test]
    async fn single_agent_loop_executes_tool_records_evidence_and_completes() {
        let dir = std::env::temp_dir().join(format!("nexora_m2_e2e_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("notes.txt"), "NEXORA M2 verification data").unwrap();

        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let obj = orch
            .create_objective(CreateObjectiveInput {
                title: "Read notes".into(),
                description: "Inspect notes.txt".into(),
                acceptance_criteria: vec!["notes.txt read with evidence".into()],
                constraints: vec![],
                workspace_scope: dir.to_string_lossy().to_string(),
                operating_mode: OperatingMode::Autopilot,
            })
            .unwrap();

        orch.propose_plan(
            obj.id,
            ProposePlanInput {
                reason: "M2 test plan".into(),
                steps: vec![NewStepInput {
                    client_ref: Some("read".into()),
                    goal: "Read notes.txt".into(),
                    description: "Use fs.read".into(),
                    depends_on_refs: vec![],
                    expected_inputs: vec![],
                    expected_outputs: vec!["contents".into()],
                    model_role: Some("generalist".into()),
                    candidate_skills: vec![],
                    tool_capabilities: vec!["fs.read".into()],
                    risk_tier: RiskTier::Low,
                    workspace_scope: None,
                    acceptance_checks: vec![],
                    retry_budget: 2,
                    timeout_secs: 30,
                }],
            },
        )
        .unwrap();

        let llm = Arc::new(MockLlmProvider::new(vec![
            json!({
                "action": "call_tool",
                "tool_id": "fs.read",
                "arguments": { "path": "notes.txt" }
            })
            .to_string(),
            json!({
                "action": "complete_step",
                "summary": "Read notes.txt successfully"
            })
            .to_string(),
        ]));

        let runner = AgentRunner::new(
            orch.clone(),
            llm,
            ExecutionRuntime::new(ToolRegistry::m2_readonly()),
            "mock-qwen",
        );

        let final_state = runner.run_objective(obj.id).await.unwrap();
        assert_eq!(final_state, ObjectiveState::Completed);

        let evidence = orch.list_evidence(obj.id).unwrap();
        assert_eq!(evidence.len(), 1);
        assert!(evidence[0].verified);

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[tokio::test]
    async fn blocks_false_completion_without_evidence() {
        let dir = std::env::temp_dir().join(format!("nexora_m2_noverify_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();

        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let obj = orch
            .create_objective(CreateObjectiveInput {
                title: "False completion".into(),
                description: "".into(),
                acceptance_criteria: vec![],
                constraints: vec![],
                workspace_scope: dir.to_string_lossy().to_string(),
                operating_mode: OperatingMode::Autopilot,
            })
            .unwrap();

        orch.propose_plan(
            obj.id,
            ProposePlanInput {
                reason: "test".into(),
                steps: vec![NewStepInput {
                    client_ref: Some("s1".into()),
                    goal: "Claim done without tools".into(),
                    description: "".into(),
                    depends_on_refs: vec![],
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
                }],
            },
        )
        .unwrap();

        let llm = Arc::new(MockLlmProvider::new(vec![
            json!({
                "action": "complete_step",
                "summary": "I swear I did it"
            })
            .to_string(),
        ]));

        let runner = AgentRunner::new(
            orch,
            llm,
            ExecutionRuntime::new(ToolRegistry::m2_readonly()),
            "mock-qwen",
        );

        let final_state = runner.run_objective(obj.id).await.unwrap();
        assert_eq!(final_state, ObjectiveState::Unverified);

        let _ = std::fs::remove_dir_all(&dir);
    }
}
