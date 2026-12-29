use nexora_api::build_router_with_stores;
use nexora_llm::{
    ComputeBackend, LlamaServerProvider, LlmProvider, ModelConfig, QuantizationTier,
};
use nexora_orchestrator::Orchestrator;
use nexora_storage::{SqliteStore, SystemStore, UserStorePool};
use std::sync::Arc;
use tracing_subscriber::EnvFilter;

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();

    let _ = std::fs::create_dir_all("models");

    let bind_addr = std::env::var("NEXORA_BIND")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| "127.0.0.1:8420".to_string());
    let data_dir = nexora_storage::resolve_data_dir();
    let db_path = std::env::var("NEXORA_DB_PATH")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| data_dir.join("nexora.db").to_string_lossy().to_string());
    let api_token = std::env::var("NEXORA_API_TOKEN")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| {
            let generated = uuid::Uuid::new_v4().to_string();
            tracing::warn!(
                "NEXORA_API_TOKEN not set; generated ephemeral session token: {}",
                generated
            );
            generated
        });

    let store = SqliteStore::open(&db_path).expect("failed to open sqlite store");

    let mut compute_backend = ComputeBackend::Auto;
    let mut models_dir = "models".to_string();
    let mut model_cfg = ModelConfig::default();
    let mut llama_bin = LlamaServerProvider::resolve_binary();

    if let Ok(Some(saved)) = store.load_model_settings() {
        compute_backend = match saved.compute_backend.as_str() {
            "cuda" => ComputeBackend::Cuda,
            "cpu" => ComputeBackend::Cpu,
            _ => ComputeBackend::Auto,
        };
        models_dir = saved.models_dir;
        model_cfg.model_path = saved.model_path;
        model_cfg.model_id = saved.model_id;
        model_cfg.quantization = match saved.quantization.as_str() {
            "IQ4_XS" => QuantizationTier::Iq4Xs,
            "UD-IQ3_XXS" => QuantizationTier::UdIq3Xxs,
            _ => QuantizationTier::Q4KM,
        };
        model_cfg.context_size = saved.context_size;
        model_cfg.gpu_layers = saved.gpu_layers;
        model_cfg.port = saved.port;
        llama_bin = if !saved.binary_path.trim().is_empty() {
            saved.binary_path
        } else {
            LlamaServerProvider::resolve_binary_for(compute_backend)
        };
        tracing::info!(
            models_dir = %models_dir,
            model_path = %model_cfg.model_path,
            "Restored persisted model settings from SQLite"
        );
    }

    if let Ok(path) = std::env::var("NEXORA_MODEL_PATH") {
        model_cfg.model_path = path.trim().to_string();
    }
    if let Ok(port) = std::env::var("NEXORA_LLAMA_PORT")
        && let Ok(p) = port.trim().parse::<u16>()
    {
        model_cfg.port = p;
    }

    let model_id = model_cfg.model_id.clone();
    let llm = Arc::new(LlamaServerProvider::with_settings(
        compute_backend,
        llama_bin,
        models_dir,
        model_cfg,
    ));

    // Extract embedded llama-server runtime once before launching chat & embedding sidecars
    let _ = nexora_llm::ensure_embedded_runtime();

    // Auto-start embedded llama-server sidecar alongside backend startup
    let llm_boot = llm.clone();
    tokio::spawn(async move {
        if let Err(e) = llm_boot.start().await {
            tracing::warn!(
                "Embedded llama-server sidecar not started on boot ({}). Download the embedded runtime from Models -> Embedded Runtime and ensure a .gguf model is selected.",
                e
            );
        }
    });

    let orchestrator = Orchestrator::new(store.clone());
    let data_root = std::path::Path::new(&db_path)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| std::path::Path::new("data"));
    let system = SystemStore::open(data_root.join("system.db"))
        .expect("failed to open system sqlite store");
    let user_pool = UserStorePool::new(data_root).with_default_store("default", store);
    let app = build_router_with_stores(
        orchestrator,
        system,
        user_pool,
        llm.clone(),
        model_id,
        api_token,
    );

    let listener = tokio::net::TcpListener::bind(&bind_addr)
        .await
        .expect("failed to bind TCP listener");
    tracing::info!("NEXORA 2.0 server listening on http://{}", bind_addr);

    axum::serve(listener, app)
        .with_graceful_shutdown(async move {
            let _ = tokio::signal::ctrl_c().await;
            tracing::info!("Shutting down embedded llama-server sidecar...");
            let _ = llm.unload().await;
        })
        .await
        .expect("server exited with error");
}
