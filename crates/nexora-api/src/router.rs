use crate::{
    auth::{require_bearer_auth, AuthToken},
    error::ApiError,
    ws::events_ws_handler,
};
use axum::{
    body::Body,
    extract::{Path, Query, State},
    http::{header, StatusCode, Uri},
    middleware,
    response::{
        sse::{Event as SseEvent, KeepAlive, Sse},
        IntoResponse, Response,
    },
    routing::{delete, get, post},
    Json, Router,
};
use futures_util::stream::Stream;
use rust_embed::RustEmbed;
use std::convert::Infallible;
use nexora_domain::{
    Approval, ApprovalId, ArchiveMessage, Conversation, ConversationId, Evidence, EventEnvelope,
    MemoryCategory, MemoryId, MemoryItem, MemoryScope, MemorySourceType, MemoryStatus, Objective,
    ObjectiveId, ObjectiveState, PlanId, PlanVersion, PolicyRule, StepId, StepState, TaskStep,
};
use nexora_llm::{ChatMessage, InferenceRequest, LlmProvider, SidecarStatus, UpdateSidecarConfig};
use nexora_orchestrator::{
    AgentRunner, CombinedLearning, CreateObjectiveInput, Orchestrator, ProposePlanInput,
    RecordEvidenceInput, RequestApprovalInput,
};
use nexora_tools::{ExecutionRuntime, ToolRegistry};
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use tower_http::cors::{Any, CorsLayer};

#[derive(RustEmbed)]
#[folder = "../../ui/dist"]
struct UiAssets;

#[derive(Clone)]
pub struct AppState {
    pub orchestrator: Orchestrator,
    pub runner: AgentRunner,
    pub llm: Arc<dyn LlmProvider>,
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
    let runner = AgentRunner::new(orchestrator.clone(), llm.clone(), runtime, model_id);
    let state = AppState {
        orchestrator,
        runner,
        llm,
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
        .route("/api/v1/conversations", get(list_conversations).post(create_conversation))
        .route("/api/v1/conversations/search", get(search_messages))
        .route("/api/v1/conversations/{id}", delete(delete_conversation))
        .route("/api/v1/conversations/{id}/exclude", post(exclude_conversation))
        .route(
            "/api/v1/conversations/{id}/messages",
            get(list_messages).post(append_message),
        )
        .route("/api/v1/memories", get(list_memories).post(create_memory))
        .route("/api/v1/memories/{id}/confirm", post(confirm_memory))
        .route("/api/v1/memories/{id}", delete(delete_memory))
        .route(
            "/api/v1/learning",
            get(get_learning).put(update_learning).delete(clear_learning),
        )
        .route("/api/v1/rules", get(list_rules).post(create_rule))
        .route("/api/v1/rules/{id}/toggle", post(toggle_rule))
        .route("/api/v1/models/status", get(models_status))
        .route("/api/v1/models/config", post(models_update_config))
        .route("/api/v1/models/start", post(models_start))
        .route("/api/v1/models/stop", post(models_stop))
        .route("/api/v1/chat", post(chat_turn))
        .route("/api/v1/chat/stream", post(chat_stream))
        .route("/api/v1/events", get(list_events))
        .route("/api/v1/events/ws", get(events_ws_handler))
        .layer(middleware::from_fn_with_state(auth, require_bearer_auth));

    Router::new()
        .route("/api/v1/health", get(health_handler))
        .merge(protected)
        .with_state(state)
        .fallback(serve_embedded_ui)
        .layer(
            CorsLayer::new()
                .allow_origin(Any)
                .allow_methods(Any)
                .allow_headers(Any),
        )
}

async fn serve_embedded_ui(uri: Uri) -> Response {
    let raw_path = uri.path().trim_start_matches('/');
    let path = if raw_path.is_empty() {
        "index.html"
    } else {
        raw_path
    };

    let asset = UiAssets::get(path).or_else(|| UiAssets::get("index.html"));
    match asset {
        Some(file) => {
            let mime = mime_guess::from_path(if UiAssets::get(path).is_some() {
                path
            } else {
                "index.html"
            })
            .first_or_octet_stream();
            Response::builder()
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, mime.as_ref())
                .body(Body::from(file.data.into_owned()))
                .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
        }
        None => (StatusCode::NOT_FOUND, "UI assets not embedded").into_response(),
    }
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

// ── Continuity Endpoints (M3) ───────────────────────────────────────────────

#[derive(Debug, Deserialize)]
pub struct CreateConversationRequest {
    pub title: String,
    #[serde(default)]
    pub exclude_from_learning: bool,
}

#[derive(Debug, Deserialize)]
pub struct ExcludeConversationRequest {
    pub excluded: bool,
}

#[derive(Debug, Deserialize)]
pub struct AppendMessageRequest {
    pub role: String,
    pub content: String,
    pub objective_id: Option<ObjectiveId>,
}

#[derive(Debug, Deserialize)]
pub struct SearchQuery {
    pub q: String,
}

#[derive(Debug, Deserialize)]
pub struct CreateMemoryRequest {
    pub category: MemoryCategory,
    pub statement: String,
    #[serde(default = "default_source_type")]
    pub source_type: MemorySourceType,
    pub source_ref: Option<String>,
    #[serde(default = "default_confidence")]
    pub confidence: f64,
    #[serde(default = "default_scope")]
    pub scope: MemoryScope,
    pub scope_ref: Option<String>,
    #[serde(default = "default_mem_status")]
    pub status: MemoryStatus,
}

fn default_source_type() -> MemorySourceType {
    MemorySourceType::Explicit
}
fn default_confidence() -> f64 {
    0.9
}
fn default_scope() -> MemoryScope {
    MemoryScope::Global
}
fn default_mem_status() -> MemoryStatus {
    MemoryStatus::Active
}

#[derive(Debug, Deserialize)]
pub struct CreateRuleRequest {
    pub id: String,
    pub title: String,
    pub domain: String,
    pub statement: String,
    pub effect: String,
    #[serde(default = "default_priority")]
    pub priority: i32,
    #[serde(default)]
    pub rationale: String,
}

fn default_priority() -> i32 {
    500
}

#[derive(Debug, Deserialize)]
pub struct ToggleRuleRequest {
    pub enabled: bool,
}

async fn list_conversations(
    State(state): State<AppState>,
) -> Result<Json<Vec<Conversation>>, ApiError> {
    Ok(Json(state.orchestrator.list_conversations()?))
}

async fn create_conversation(
    State(state): State<AppState>,
    Json(req): Json<CreateConversationRequest>,
) -> Result<Json<Conversation>, ApiError> {
    Ok(Json(
        state
            .orchestrator
            .create_conversation(&req.title, req.exclude_from_learning)?,
    ))
}

async fn delete_conversation(
    State(state): State<AppState>,
    Path(id): Path<ConversationId>,
) -> Result<axum::http::StatusCode, ApiError> {
    state.orchestrator.delete_conversation(id)?;
    Ok(axum::http::StatusCode::NO_CONTENT)
}

async fn exclude_conversation(
    State(state): State<AppState>,
    Path(id): Path<ConversationId>,
    Json(req): Json<ExcludeConversationRequest>,
) -> Result<Json<Conversation>, ApiError> {
    Ok(Json(
        state
            .orchestrator
            .set_conversation_learning_excluded(id, req.excluded)?,
    ))
}

async fn list_messages(
    State(state): State<AppState>,
    Path(id): Path<ConversationId>,
) -> Result<Json<Vec<ArchiveMessage>>, ApiError> {
    Ok(Json(state.orchestrator.list_messages(id, 200)?))
}

async fn append_message(
    State(state): State<AppState>,
    Path(id): Path<ConversationId>,
    Json(req): Json<AppendMessageRequest>,
) -> Result<Json<ArchiveMessage>, ApiError> {
    Ok(Json(state.orchestrator.append_message(
        id,
        &req.role,
        &req.content,
        req.objective_id,
    )?))
}

async fn search_messages(
    State(state): State<AppState>,
    Query(q): Query<SearchQuery>,
) -> Result<Json<Vec<ArchiveMessage>>, ApiError> {
    Ok(Json(state.orchestrator.search_messages(&q.q, 50)?))
}

async fn list_memories(State(state): State<AppState>) -> Result<Json<Vec<MemoryItem>>, ApiError> {
    Ok(Json(state.orchestrator.list_memory_items()?))
}

async fn create_memory(
    State(state): State<AppState>,
    Json(req): Json<CreateMemoryRequest>,
) -> Result<Json<MemoryItem>, ApiError> {
    Ok(Json(state.orchestrator.create_memory_item(
        req.category,
        &req.statement,
        req.source_type,
        req.source_ref.as_deref(),
        req.confidence,
        req.scope,
        req.scope_ref.as_deref(),
        req.status,
    )?))
}

async fn confirm_memory(
    State(state): State<AppState>,
    Path(id): Path<MemoryId>,
) -> Result<Json<MemoryItem>, ApiError> {
    Ok(Json(state.orchestrator.confirm_memory_item(id)?))
}

async fn delete_memory(
    State(state): State<AppState>,
    Path(id): Path<MemoryId>,
) -> Result<axum::http::StatusCode, ApiError> {
    state.orchestrator.delete_memory_item(id)?;
    Ok(axum::http::StatusCode::NO_CONTENT)
}

#[derive(Deserialize)]
struct UpdateLearningRequest {
    summary: String,
}

async fn get_learning(
    State(state): State<AppState>,
) -> Result<Json<Option<CombinedLearning>>, ApiError> {
    Ok(Json(state.orchestrator.get_combined_learning()?))
}

async fn update_learning(
    State(state): State<AppState>,
    Json(req): Json<UpdateLearningRequest>,
) -> Result<Json<CombinedLearning>, ApiError> {
    Ok(Json(
        state.orchestrator.upsert_combined_learning(&req.summary)?,
    ))
}

async fn clear_learning(State(state): State<AppState>) -> Result<axum::http::StatusCode, ApiError> {
    state.orchestrator.clear_combined_learning()?;
    Ok(axum::http::StatusCode::NO_CONTENT)
}

async fn list_rules(State(state): State<AppState>) -> Result<Json<Vec<PolicyRule>>, ApiError> {
    Ok(Json(state.orchestrator.list_policy_rules()?))
}

async fn create_rule(
    State(state): State<AppState>,
    Json(req): Json<CreateRuleRequest>,
) -> Result<Json<PolicyRule>, ApiError> {
    Ok(Json(state.orchestrator.create_user_policy_rule(
        &req.id,
        &req.title,
        &req.domain,
        &req.statement,
        &req.effect,
        req.priority,
        &req.rationale,
    )?))
}

async fn toggle_rule(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(req): Json<ToggleRuleRequest>,
) -> Result<Json<PolicyRule>, ApiError> {
    Ok(Json(state.orchestrator.toggle_policy_rule(&id, req.enabled)?))
}

async fn models_status(State(state): State<AppState>) -> Json<SidecarStatus> {
    Json(state.llm.sidecar_status().await)
}

async fn models_update_config(
    State(state): State<AppState>,
    Json(req): Json<UpdateSidecarConfig>,
) -> Result<Json<SidecarStatus>, ApiError> {
    let status = state.llm.update_config(req).await.map_err(|e| ApiError {
        status: axum::http::StatusCode::SERVICE_UNAVAILABLE,
        message: e.to_string(),
    })?;
    let persisted = nexora_storage::PersistedModelSettings {
        compute_backend: match status.compute_backend {
            nexora_llm::ComputeBackend::Auto => "auto",
            nexora_llm::ComputeBackend::Cuda => "cuda",
            nexora_llm::ComputeBackend::Cpu => "cpu",
        }
        .to_string(),
        binary_path: status.binary_path.clone(),
        models_dir: status.models_dir.clone(),
        model_path: status.model_path.clone(),
        model_id: status.model_id.clone(),
        quantization: match status.quantization {
            nexora_llm::QuantizationTier::Q4KM => "Q4_K_M",
            nexora_llm::QuantizationTier::Iq4Xs => "IQ4_XS",
            nexora_llm::QuantizationTier::UdIq3Xxs => "UD-IQ3_XXS",
        }
        .to_string(),
        context_size: status.context_size,
        gpu_layers: status.gpu_layers,
        port: status.port,
    };
    let _ = state.orchestrator.store().save_model_settings(&persisted);
    Ok(Json(status))
}

async fn models_start(
    State(state): State<AppState>,
) -> Result<Json<SidecarStatus>, ApiError> {
    state.llm.start_sidecar().await.map_err(|e| ApiError {
        status: axum::http::StatusCode::SERVICE_UNAVAILABLE,
        message: e.to_string(),
    })?;
    Ok(Json(state.llm.sidecar_status().await))
}

async fn models_stop(State(state): State<AppState>) -> Json<SidecarStatus> {
    let _ = state.llm.unload().await;
    Json(state.llm.sidecar_status().await)
}

#[derive(Debug, Deserialize)]
pub struct ChatTurnRequest {
    pub conversation_id: Option<ConversationId>,
    pub message: String,
}

#[derive(Debug, Serialize)]
pub struct ChatTurnResponse {
    pub conversation_id: ConversationId,
    pub user_message: ArchiveMessage,
    pub assistant_message: ArchiveMessage,
    pub latency_ms: u64,
}

fn build_chat_system_prompt(state: &AppState, user_text: &str) -> String {
    let rules = state.orchestrator.list_policy_rules().unwrap_or_default();
    let combined_learning = state
        .orchestrator
        .get_combined_learning()
        .ok()
        .flatten();
    let memories = state
        .orchestrator
        .retrieve_relevant_memories(user_text, None, 5)
        .unwrap_or_default();

    let mut sys = String::from(
        "You are NEXORA, a helpful, concise local autonomous intelligence assistant.\n\
         CRITICAL FORMAT RULE: You MUST begin EVERY reply with <think>...</think> containing 1-3 short reasoning steps, followed by your final answer outside the tags.\n\
         Example:\n\
         <think>\n- Identify what the user is asking.\n- Formulate a clear, helpful response.\n</think>\nHere is the answer.\n",
    );
    if !rules.is_empty() {
        sys.push_str("Behavioral rules:\n");
        for r in rules.iter().filter(|r| r.enabled) {
            sys.push_str(&format!("- {}\n", r.statement));
        }
    }
    if let Some(learning) = combined_learning
        && !learning.summary.trim().is_empty()
    {
        sys.push_str("What you have learned about the user:\n");
        sys.push_str(learning.summary.trim());
        sys.push('\n');
    }
    if !memories.is_empty() {
        sys.push_str("Explicit user preferences:\n");
        for m in &memories {
            sys.push_str(&format!("- {}\n", m.statement));
        }
    }
    sys
}

async fn chat_turn(
    State(state): State<AppState>,
    Json(req): Json<ChatTurnRequest>,
) -> Result<Json<ChatTurnResponse>, ApiError> {
    let text = req.message.trim();
    if text.is_empty() {
        return Err(ApiError {
            status: axum::http::StatusCode::BAD_REQUEST,
            message: "message cannot be empty".into(),
        });
    }

    let conv_id = match req.conversation_id {
        Some(id) => id,
        None => {
            let title: String = text.chars().take(48).collect();
            state.orchestrator.create_conversation(&title, false)?.id
        }
    };

    let user_msg = state
        .orchestrator
        .append_message(conv_id, "user", text, None)?;

    let history = state.orchestrator.list_messages(conv_id, 20)?;
    let sys = build_chat_system_prompt(&state, text);

    let mut messages = vec![ChatMessage {
        role: "system".into(),
        content: sys,
    }];
    for m in history {
        messages.push(ChatMessage {
            role: m.role,
            content: m.content,
        });
    }

    let status = state.llm.sidecar_status().await;
    let resp = state
        .llm
        .generate(InferenceRequest {
            model_id: status.model_id,
            messages,
            json_schema: None,
            temperature: 0.7,
            max_tokens: 1024,
        })
        .await
        .map_err(|e| ApiError {
            status: axum::http::StatusCode::SERVICE_UNAVAILABLE,
            message: e.to_string(),
        })?;

    let assistant_msg = state.orchestrator.store().append_message(
        conv_id,
        "assistant",
        &resp.content,
        None,
        None,
        Some(&resp.model_id),
    ).map_err(|e| ApiError {
        status: axum::http::StatusCode::INTERNAL_SERVER_ERROR,
        message: e.to_string(),
    })?;

    // Background model-driven memory extraction
    let orch_bg = state.orchestrator.clone();
    let llm_bg = state.llm.clone();
    let model_bg = resp.model_id.clone();
    let user_bg = text.to_string();
    let asst_bg = resp.content.clone();
    tokio::spawn(async move {
        let _ = orch_bg
            .update_combined_learning_with_model(llm_bg, model_bg, conv_id, &user_bg, &asst_bg)
            .await;
    });

    Ok(Json(ChatTurnResponse {
        conversation_id: conv_id,
        user_message: user_msg,
        assistant_message: assistant_msg,
        latency_ms: resp.latency_ms,
    }))
}

async fn chat_stream(
    State(state): State<AppState>,
    Json(req): Json<ChatTurnRequest>,
) -> Result<Sse<impl Stream<Item = Result<SseEvent, Infallible>>>, ApiError> {
    let text = req.message.trim().to_string();
    if text.is_empty() {
        return Err(ApiError {
            status: axum::http::StatusCode::BAD_REQUEST,
            message: "message cannot be empty".into(),
        });
    }

    let conv_id = match req.conversation_id {
        Some(id) => id,
        None => {
            let title: String = text.chars().take(48).collect();
            state.orchestrator.create_conversation(&title, false)?.id
        }
    };

    let user_msg = state
        .orchestrator
        .append_message(conv_id, "user", &text, None)?;

    let history = state.orchestrator.list_messages(conv_id, 20)?;
    let sys = build_chat_system_prompt(&state, &text);

    let mut messages = vec![ChatMessage {
        role: "system".into(),
        content: sys,
    }];
    for m in history {
        messages.push(ChatMessage {
            role: m.role,
            content: m.content,
        });
    }

    let status = state.llm.sidecar_status().await;
    let model_id = status.model_id;
    let (sse_tx, sse_rx) = tokio::sync::mpsc::channel::<SseEvent>(256);
    let (tok_tx, mut tok_rx) = tokio::sync::mpsc::channel::<String>(256);

    let llm = state.llm.clone();
    let orch = state.orchestrator.clone();

    tokio::spawn(async move {
        let llm_stream = llm.clone();
        let llm_handle = tokio::spawn(async move {
            llm_stream.generate_stream(
                InferenceRequest {
                    model_id,
                    messages,
                    json_schema: None,
                    temperature: 0.7,
                    max_tokens: 1024,
                },
                tok_tx,
            )
            .await
        });

        while let Some(delta) = tok_rx.recv().await {
            let data = serde_json::json!({ "delta": delta }).to_string();
            if sse_tx
                .send(SseEvent::default().event("token").data(data))
                .await
                .is_err()
            {
                break;
            }
        }

        match llm_handle.await {
            Ok(Ok(resp)) => {
                if let Ok(assistant_msg) = orch.store().append_message(
                    conv_id,
                    "assistant",
                    &resp.content,
                    None,
                    None,
                    Some(&resp.model_id),
                ) {
                    let payload = serde_json::json!({
                        "conversation_id": conv_id,
                        "user_message": user_msg,
                        "assistant_message": assistant_msg,
                        "latency_ms": resp.latency_ms,
                    })
                    .to_string();
                    let _ = sse_tx
                        .send(SseEvent::default().event("done").data(payload))
                        .await;
                    tokio::spawn(async move {
                        let _ = orch
                            .update_combined_learning_with_model(
                                llm,
                                resp.model_id,
                                conv_id,
                                &text,
                                &resp.content,
                            )
                            .await;
                    });
                }
            }
            Ok(Err(e)) => {
                let err_json = serde_json::json!({ "error": e.to_string() }).to_string();
                let _ = sse_tx
                    .send(SseEvent::default().event("error").data(err_json))
                    .await;
            }
            Err(e) => {
                let err_json = serde_json::json!({ "error": e.to_string() }).to_string();
                let _ = sse_tx
                    .send(SseEvent::default().event("error").data(err_json))
                    .await;
            }
        }
    });

    let stream = async_stream_channel(sse_rx);
    Ok(Sse::new(stream).keep_alive(KeepAlive::default()))
}

fn async_stream_channel(
    rx: tokio::sync::mpsc::Receiver<SseEvent>,
) -> impl Stream<Item = Result<SseEvent, Infallible>> {
    futures_util::stream::unfold(rx, |mut rx| async move {
        rx.recv().await.map(|ev| (Ok(ev), rx))
    })
}
