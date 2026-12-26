#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use nexora_api::build_router_with_stores;
use nexora_llm::{
    ComputeBackend, LlamaServerProvider, LlmProvider, ModelConfig, QuantizationTier,
};
use nexora_orchestrator::Orchestrator;
use nexora_storage::{SqliteStore, SystemStore, UserStorePool};
use std::sync::Arc;
use tauri::Manager;
use tracing_subscriber::EnvFilter;

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();

    let _ = std::fs::create_dir_all("bin");
    let _ = std::fs::create_dir_all("models");
    let _ = std::fs::create_dir_all("data");

    let api_token = std::env::var("NEXORA_API_TOKEN")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| uuid::Uuid::new_v4().to_string());

    let store = SqliteStore::open("data/nexora.db").expect("failed to open sqlite store");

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
    }

    let model_id = model_cfg.model_id.clone();
    let llm = Arc::new(LlamaServerProvider::with_settings(
        compute_backend,
        llama_bin,
        models_dir,
        model_cfg,
    ));

    let orchestrator = Orchestrator::new(store.clone());
    let system = SystemStore::open("data/system.db").expect("failed to open system sqlite store");
    let user_pool = UserStorePool::new("data").with_default_store("default", store);
    let app_router = build_router_with_stores(
        orchestrator,
        system,
        user_pool,
        llm.clone(),
        model_id,
        api_token.clone(),
    );

    let llm_for_exit = llm.clone();
    let token_for_ui = api_token.clone();

    tauri::Builder::default()
        .setup(move |app| {
            // Auto-configure standalone local backend URL & token inside the WebView
            if let Some(window) = app.get_webview_window("main") {
                let js = format!(
                    "if (!localStorage.getItem('nexora_url')) {{ localStorage.setItem('nexora_url', 'http://127.0.0.1:8420'); }} \
                     if (!localStorage.getItem('nexora_refresh_token') && localStorage.getItem('nexora_token') !== '{0}') {{ localStorage.setItem('nexora_token', '{0}'); window.location.reload(); }}",
                    token_for_ui
                );
                let _ = window.eval(&js);
            }

            // Start embedded Axum server + llama-server sidecar in background
            let llm_boot = llm.clone();
            tauri::async_runtime::spawn(async move {
                tokio::spawn(async move {
                    let _ = llm_boot.start().await;
                });
                if let Ok(listener) = tokio::net::TcpListener::bind("127.0.0.1:8420").await {
                    let _ = axum::serve(listener, app_router).await;
                }
            });

            Ok(())
        })
        .on_window_event(move |_window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                let llm_drop = llm_for_exit.clone();
                tauri::async_runtime::spawn(async move {
                    let _ = llm_drop.unload().await;
                });
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running NEXORA native desktop application");
}
