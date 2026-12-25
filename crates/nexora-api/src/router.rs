use crate::{
    auth::{require_bearer_auth, AuthToken},
    error::ApiError,
    ws::events_ws_handler,
};
use axum::{
    extract::{Path, Query, State},
    middleware,
    routing::{get, post},
    Json, Router,
};
use nexora_domain::{
    Approval, ApprovalId, Evidence, EventEnvelope, Objective, ObjectiveId, ObjectiveState, PlanId,
    PlanVersion, StepId, StepState, TaskStep,
};
use nexora_llm::LlmProvider;
use nexora_orchestrator::{
    AgentRunner, CreateObjectiveInput, Orchestrator, ProposePlanInput, RecordEvidenceInput,
    RequestApprovalInput,
};
use nexora_tools::{ExecutionRuntime, ToolRegistry};
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use tower_http::cors::{Any, CorsLayer};

#[derive(Clone)]
pub struct AppState {
    pub orchestrator: Orchestrator,
    pub runner: AgentRunner,
}

#[derive(Debug, Serialize)]
pub struct HealthResponse {
    pub status: &'static str,
    pub version: &'static str,
    pub database: &'static str,
}

#[derive(Debug, Serialize)]
pub struct ObjectiveDetailResponse {
    pub objective: Objective,
    pub plans: Vec<PlanVersion>,
    pub steps: Vec<TaskStep>,
    pub approvals: Vec<Approval>,
    pub evidence: Vec<Evidence>,
}

#[derive(Debug, Deserialize)]
pub struct TransitionObjectiveRequest {
    pub status: ObjectiveState,
    #[serde(default)]
    pub reason: String,
}

#[derive(Debug, Deserialize)]
pub struct ApprovePlanRequest {
    #[serde(default = "default_actor")]
    pub approved_by: String,
}

fn default_actor() -> String {
    "user".to_string()
}

#[derive(Debug, Deserialize)]
pub struct TransitionStepRequest {
    pub status: StepState,
    #[serde(default)]
    pub reason: String,
}

#[derive(Debug, Deserialize)]
pub struct DecideApprovalRequest {
    pub granted: bool,
    #[serde(default = "default_actor")]
    pub decided_by: String,
}

#[derive(Debug, Deserialize)]
pub struct ApprovalsQuery {
    pub objective_id: Option<ObjectiveId>,
}

#[derive(Debug, Deserialize)]
pub struct EventsQuery {
    #[serde(default)]
    pub since_sequence: i64,
    pub objective_id: Option<ObjectiveId>,
    #[serde(default = "default_limit")]
    pub limit: usize,
}

fn default_limit() -> usize {
    200
}

pub fn build_router(
    orchestrator: Orchestrator,
    llm: Arc<dyn LlmProvider>,
    model_id: String,
    api_token: String,
) -> Router {
    let runtime = ExecutionRuntime::new(ToolRegistry::m2_readonly());
    let runner = AgentRunner::new(orchestrator.clone(), llm, runtime, model_id);
    let state = AppState {
        orchestrator,
        runner,
    };
    let auth = AuthToken(api_token);

    let protected = Router::new()
        .route("/api/v1/objectives", get(list_objectives).post(create_objective))
        .route("/api/v1/objectives/{id}", get(get_objective_detail))
        .route("/api/v1/objectives/{id}/run", post(run_objective))
        .route(
            "/api/v1/objectives/{id}/transition",
            post(transition_objective),
        )
        .route("/api/v1/objectives/{id}/plans", post(propose_plan))
        .route(
            "/api/v1/objectives/{id}/plans/{plan_id}/approve",
            post(approve_plan),
        )
        .route("/api/v1/steps/{step_id}/transition", post(transition_step))
        .route("/api/v1/approvals", get(list_approvals))
        .route(
            "/api/v1/objectives/{id}/approvals",
            post(request_approval),
        )
        .route(
            "/api/v1/approvals/{approval_id}/decide",
            post(decide_approval),
        )
        .route("/api/v1/objectives/{id}/evidence", post(record_evidence))
        .route("/api/v1/events", get(list_events))
        .route("/api/v1/events/ws", get(events_ws_handler))
        .layer(middleware::from_fn_with_state(auth, require_bearer_auth));

    Router::new()
        .route("/api/v1/health", get(health_handler))
        .merge(protected)
        .with_state(state)
        .layer(
            CorsLayer::new()
                .allow_origin(Any)
                .allow_methods(Any)
                .allow_headers(Any),
        )
}

async fn health_handler(State(state): State<AppState>) -> Json<HealthResponse> {
    let db_ok = state.orchestrator.store().health_check().is_ok();
    Json(HealthResponse {
        status: if db_ok { "ok" } else { "degraded" },
        version: env!("CARGO_PKG_VERSION"),
        database: if db_ok { "ok" } else { "error" },
    })
}

async fn list_objectives(
    State(state): State<AppState>,
) -> Result<Json<Vec<Objective>>, ApiError> {
    Ok(Json(state.orchestrator.list_objectives()?))
}

async fn create_objective(
    State(state): State<AppState>,
    Json(input): Json<CreateObjectiveInput>,
) -> Result<Json<Objective>, ApiError> {
    Ok(Json(state.orchestrator.create_objective(input)?))
}

async fn get_objective_detail(
    State(state): State<AppState>,
    Path(id): Path<ObjectiveId>,
) -> Result<Json<ObjectiveDetailResponse>, ApiError> {
    let objective = state.orchestrator.get_objective(id)?;
    let plans = state.orchestrator.list_plans(id)?;
    let steps = if let Some(active) = plans.last() {
        state.orchestrator.list_steps(active.id)?
    } else {
        Vec::new()
    };
    let approvals = state.orchestrator.list_approvals(Some(id))?;
    let evidence = state.orchestrator.list_evidence(id)?;
    Ok(Json(ObjectiveDetailResponse {
        objective,
        plans,
        steps,
        approvals,
        evidence,
    }))
}

async fn transition_objective(
    State(state): State<AppState>,
    Path(id): Path<ObjectiveId>,
    Json(req): Json<TransitionObjectiveRequest>,
) -> Result<Json<Objective>, ApiError> {
    Ok(Json(state.orchestrator.transition_objective(
        id,
        req.status,
        req.reason,
    )?))
}

async fn run_objective(
    State(state): State<AppState>,
    Path(id): Path<ObjectiveId>,
) -> Result<(axum::http::StatusCode, Json<serde_json::Value>), ApiError> {
    let _ = state.orchestrator.get_objective(id)?;
    let runner = state.runner.clone();
    tokio::spawn(async move {
        if let Err(e) = runner.run_objective(id).await {
            tracing::error!(objective_id = %id, error = %e, "agent runner exited with error");
        }
    });
    Ok((
        axum::http::StatusCode::ACCEPTED,
        Json(serde_json::json!({ "status": "started", "objective_id": id })),
    ))
}

async fn propose_plan(
    State(state): State<AppState>,
    Path(id): Path<ObjectiveId>,
    Json(input): Json<ProposePlanInput>,
) -> Result<Json<(PlanVersion, Vec<TaskStep>)>, ApiError> {
    Ok(Json(state.orchestrator.propose_plan(id, input)?))
}

async fn approve_plan(
    State(state): State<AppState>,
    Path((id, plan_id)): Path<(ObjectiveId, PlanId)>,
    Json(req): Json<ApprovePlanRequest>,
) -> Result<Json<Objective>, ApiError> {
    Ok(Json(state.orchestrator.approve_plan(
        id,
        plan_id,
        req.approved_by,
    )?))
}

async fn transition_step(
    State(state): State<AppState>,
    Path(step_id): Path<StepId>,
    Json(req): Json<TransitionStepRequest>,
) -> Result<Json<TaskStep>, ApiError> {
    Ok(Json(state.orchestrator.transition_step(
        step_id,
        req.status,
        req.reason,
    )?))
}

async fn list_approvals(
    State(state): State<AppState>,
    Query(q): Query<ApprovalsQuery>,
) -> Result<Json<Vec<Approval>>, ApiError> {
    Ok(Json(state.orchestrator.list_approvals(q.objective_id)?))
}

async fn request_approval(
    State(state): State<AppState>,
    Path(id): Path<ObjectiveId>,
    Json(input): Json<RequestApprovalInput>,
) -> Result<Json<Approval>, ApiError> {
    Ok(Json(state.orchestrator.request_approval(id, input)?))
}

async fn decide_approval(
    State(state): State<AppState>,
    Path(approval_id): Path<ApprovalId>,
    Json(req): Json<DecideApprovalRequest>,
) -> Result<Json<Approval>, ApiError> {
    Ok(Json(state.orchestrator.decide_approval(
        approval_id,
        req.granted,
        req.decided_by,
    )?))
}

async fn record_evidence(
    State(state): State<AppState>,
    Path(id): Path<ObjectiveId>,
    Json(input): Json<RecordEvidenceInput>,
) -> Result<Json<Evidence>, ApiError> {
    Ok(Json(state.orchestrator.record_evidence(id, input)?))
}

async fn list_events(
    State(state): State<AppState>,
    Query(q): Query<EventsQuery>,
) -> Result<Json<Vec<EventEnvelope>>, ApiError> {
    Ok(Json(state.orchestrator.replay_events(
        q.since_sequence,
        q.objective_id,
        q.limit.min(1000),
    )?))
}
