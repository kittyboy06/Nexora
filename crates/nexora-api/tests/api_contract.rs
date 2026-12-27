use axum::{
    body::Body,
    http::{Request, StatusCode},
};
use nexora_api::{build_router, build_router_with_all};
use nexora_llm::{MockEmbeddingProvider, MockLlmProvider};
use nexora_orchestrator::Orchestrator;
use nexora_storage::{SqliteStore, SystemStore, UserStorePool};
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

#[tokio::test]
async fn m4_multi_user_auth_and_per_user_isolation() {
    let store = SqliteStore::open_in_memory().unwrap();
    let orch = Orchestrator::new(store);
    let llm = Arc::new(MockLlmProvider::new(vec![]));
    let app = build_router(orch, llm, "mock-qwen".into(), "legacy-token".to_string());

    // 1. Initial owner setup succeeds
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/auth/setup")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({ "username": "afsal", "password": "password123", "device_name": "PC" })
                        .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let body: Value =
        serde_json::from_slice(&axum::body::to_bytes(res.into_body(), usize::MAX).await.unwrap())
            .unwrap();
    let owner_jwt = body["access_token"].as_str().unwrap().to_string();

    // 2. Second /setup is forbidden (self-registration disabled)
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/auth/setup")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({ "username": "intruder", "password": "password123" }).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);

    // 3. Owner creates a conversation and a standard user 'bob'
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/conversations")
                .header("Authorization", format!("Bearer {owner_jwt}"))
                .header("Content-Type", "application/json")
                .body(Body::from(json!({ "title": "Owner Private Chat" }).to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/admin/users")
                .header("Authorization", format!("Bearer {owner_jwt}"))
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({ "username": "bob", "password": "bobpassword", "role": "user" })
                        .to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);

    // 4. Bob logs in, cannot access admin endpoints, and cannot see Owner's chats
    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/api/v1/auth/login")
                .header("Content-Type", "application/json")
                .body(Body::from(
                    json!({ "username": "bob", "password": "bobpassword" }).to_string(),
                ))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let bob_body: Value =
        serde_json::from_slice(&axum::body::to_bytes(res.into_body(), usize::MAX).await.unwrap())
            .unwrap();
    let bob_jwt = bob_body["access_token"].as_str().unwrap().to_string();

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/admin/users")
                .header("Authorization", format!("Bearer {bob_jwt}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::FORBIDDEN);

    let res = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/conversations")
                .header("Authorization", format!("Bearer {bob_jwt}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(res.status(), StatusCode::OK);
    let bob_convs: Value =
        serde_json::from_slice(&axum::body::to_bytes(res.into_body(), usize::MAX).await.unwrap())
            .unwrap();
    assert_eq!(bob_convs.as_array().unwrap().len(), 0);
}

#[tokio::test]
async fn chat_and_rag_require_embedding_model() {
    let dir = std::env::temp_dir().join(format!("nexora_rag_req_{}", uuid::Uuid::new_v4()));
    std::fs::create_dir_all(&dir).unwrap();
    let store = SqliteStore::open_in_memory().unwrap();
    let orch = Orchestrator::new(store);
    let system = SystemStore::open_in_memory().unwrap();
    let user_pool = UserStorePool::new(dir.join("users"));
    let llm = Arc::new(MockLlmProvider::new(vec![]));
    let offline_emb = Arc::new(MockEmbeddingProvider { fail: true });

    let app = build_router_with_all(
        orch,
        system,
        user_pool,
        llm,
        offline_emb,
        "mock-qwen".into(),
        "test-token".into(),
    );

    for (method, uri, body) in [
        ("GET", "/api/v1/rag/search?q=test", None),
        ("POST", "/api/v1/rag/index-docs", Some(json!({}))),
        ("POST", "/api/v1/chat", Some(json!({ "message": "hello" }))),
        ("POST", "/api/v1/chat/stream", Some(json!({ "message": "hello" }))),
    ] {
        let req_body = body
            .map(|v| Body::from(v.to_string()))
            .unwrap_or_else(Body::empty);
        let res = app
            .clone()
            .oneshot(
                Request::builder()
                    .method(method)
                    .uri(uri)
                    .header("Authorization", "Bearer test-token")
                    .header("Content-Type", "application/json")
                    .body(req_body)
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(res.status(), StatusCode::SERVICE_UNAVAILABLE, "{method} {uri}");
    }

    let _ = std::fs::remove_dir_all(&dir);
}
