use nexora_api::build_router;
use nexora_llm::{LlamaServerProvider, ModelConfig};
use nexora_orchestrator::Orchestrator;
use nexora_storage::SqliteStore;
use std::sync::Arc;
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

    let mut model_cfg = ModelConfig::default();
    if let Ok(path) = std::env::var("NEXORA_MODEL_PATH") {
        model_cfg.model_path = path;
    }
    if let Ok(port) = std::env::var("NEXORA_LLAMA_PORT")
        && let Ok(p) = port.parse::<u16>()
    {
        model_cfg.port = p;
    }
    let llama_bin = std::env::var("NEXORA_LLAMA_BIN").unwrap_or_else(|_| "llama-server".into());
    let model_id = model_cfg.model_id.clone();
    let llm = Arc::new(LlamaServerProvider::new(llama_bin, model_cfg));

    let store = SqliteStore::open(&db_path).expect("failed to open sqlite store");
    let orchestrator = Orchestrator::new(store);
    let app = build_router(orchestrator, llm, model_id, api_token);

    let listener = tokio::net::TcpListener::bind(&bind_addr)
        .await
        .expect("failed to bind TCP listener");
    tracing::info!("NEXORA 2.0 M1 server listening on http://{}", bind_addr);

    axum::serve(listener, app)
        .await
        .expect("server exited with error");
}
