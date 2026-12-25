use nexora_api::build_router;
use nexora_orchestrator::Orchestrator;
use nexora_storage::SqliteStore;
use tracing_subscriber::EnvFilter;

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();

    let bind_addr =
        std::env::var("NEXORA_BIND").unwrap_or_else(|_| "127.0.0.1:8420".to_string());
    let db_path =
        std::env::var("NEXORA_DB_PATH").unwrap_or_else(|_| "data/nexora.db".to_string());
    let api_token = std::env::var("NEXORA_API_TOKEN").unwrap_or_else(|_| {
        let generated = uuid::Uuid::new_v4().to_string();
        tracing::warn!(
            "NEXORA_API_TOKEN not set; generated ephemeral session token: {}",
            generated
        );
        generated
    });

    let store = SqliteStore::open(&db_path).expect("failed to open sqlite store");
    let orchestrator = Orchestrator::new(store);
    let app = build_router(orchestrator, api_token);

    let listener = tokio::net::TcpListener::bind(&bind_addr)
        .await
        .expect("failed to bind TCP listener");
    tracing::info!("NEXORA 2.0 M1 server listening on http://{}", bind_addr);

    axum::serve(listener, app)
        .await
        .expect("server exited with error");
}
