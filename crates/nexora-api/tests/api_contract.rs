use axum::{
    body::Body,
    http::{Request, StatusCode},
};
use nexora_api::build_router;
use nexora_llm::MockLlmProvider;
use nexora_orchestrator::Orchestrator;
use nexora_storage::SqliteStore;
use serde_json::{json, Value};
use std::sync::Arc;
use tower::util::ServiceExt;

#[tokio::test]
async fn api_enforces_bearer_auth_and_persists_objectives() {
    let store = SqliteStore::open_in_memory().unwrap();
    let orch = Orchestrator::new(store);
    let llm = Arc::new(MockLlmProvider::new(vec![]));
    let app = build_router(orch, llm, "mock-qwen".into(), "secret-test-token".to_string());

    // Public health endpoint succeeds without token
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/health")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    // Protected endpoint rejects missing token
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/objectives")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::UNAUTHORIZED);

    // Create objective with valid token
    let body = json!({
        "title": "Contract test objective",
        "description": "Verify M1 HTTP contract",
        "operating_mode": "supervised",
        "workspace_scope": "/workspace"
    });
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/objectives")
                .header("Authorization", "Bearer secret-test-token")
                .header("Content-Type", "application/json")
                .body(Body::from(body.to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let bytes = axum::body::to_bytes(res.into_body(), usize::MAX)
        .await
        .unwrap();
    let created: Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(created["status"], "created");
}
