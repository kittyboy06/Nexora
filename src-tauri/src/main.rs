#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use nexora_api::build_router_with_all;
use nexora_llm::{
    ComputeBackend, EmbeddingProvider, LlamaEmbeddingSidecar, LlamaServerProvider, LlmProvider,
    ModelConfig, QuantizationTier,
};
use nexora_orchestrator::Orchestrator;
use nexora_storage::{SqliteStore, SystemStore, UserStorePool};
use std::{path::PathBuf, sync::Arc};
use tauri::Manager;
use tokio::sync::{oneshot, Mutex};
use tracing_subscriber::EnvFilter;

struct RunningLocalBackend {
    llm: Arc<dyn LlmProvider>,
    embedding: Arc<dyn EmbeddingProvider>,
    shutdown_tx: Option<oneshot::Sender<()>>,
    server_task: tauri::async_runtime::JoinHandle<()>,
}

struct LocalBackendManager {
    data_dir: PathBuf,
    api_token: String,
    running: Mutex<Option<RunningLocalBackend>>,
}

impl LocalBackendManager {
    fn new(data_dir: PathBuf, api_token: String) -> Self {
        Self {
            data_dir,
            api_token,
            running: Mutex::new(None),
        }
    }

    async fn start(&self) -> Result<(), String> {
        let mut guard = self.running.lock().await;
        if guard.is_some() {
            return Ok(());
        }

        let _ = std::fs::create_dir_all("models");
        let _ = std::fs::create_dir_all(&self.data_dir);

        let store = SqliteStore::open(self.data_dir.join("nexora.db"))
            .map_err(|e| format!("failed to open sqlite store: {e}"))?;

        let mut compute_backend = ComputeBackend::Auto;
        let mut models_dir = "models".to_string();
        let mut rag_models_dir = String::new();
        let mut rag_model_path = String::new();
        let mut model_cfg = ModelConfig::default();
        let mut llama_bin = LlamaServerProvider::resolve_binary();

        if let Ok(Some(saved)) = store.load_model_settings() {
            compute_backend = match saved.compute_backend.as_str() {
                "cuda" => ComputeBackend::Cuda,
                "cpu" => ComputeBackend::Cpu,
                _ => ComputeBackend::Auto,
            };
            models_dir = saved.models_dir;
            rag_models_dir = saved.rag_models_dir;
            rag_model_path = saved.rag_model_path;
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

        if rag_models_dir.trim().is_empty() {
            rag_models_dir = models_dir.clone();
        }
        let model_id = model_cfg.model_id.clone();
        let llm: Arc<dyn LlmProvider> = Arc::new(LlamaServerProvider::with_settings(
            compute_backend,
            llama_bin,
            models_dir,
            model_cfg,
        ));
        let embedding: Arc<dyn EmbeddingProvider> = Arc::new(LlamaEmbeddingSidecar::with_model(
            compute_backend,
            rag_models_dir,
            rag_model_path,
            8082,
        ));

        let orchestrator = Orchestrator::new(store.clone());
        let system = SystemStore::open(self.data_dir.join("system.db"))
            .map_err(|e| format!("failed to open system sqlite store: {e}"))?;
        let user_pool = UserStorePool::new(&self.data_dir).with_default_store("default", store);

        let app_router = build_router_with_all(
            orchestrator,
            system,
            user_pool,
            llm.clone(),
            embedding.clone(),
            model_id,
            self.api_token.clone(),
        );

        let llm_boot = llm.clone();
        let emb_boot = embedding.clone();
        let (shutdown_tx, shutdown_rx) = oneshot::channel::<()>();

        // Extract embedded llama-server runtime once before launching both sidecars
        let _ = nexora_llm::ensure_embedded_runtime();

        let server_task = tauri::async_runtime::spawn(async move {
            tokio::spawn(async move {
                if let Err(e) = llm_boot.start_sidecar().await {
                    tracing::warn!("Local chat llama-server failed to auto-start on boot: {e}");
                }
            });
            tokio::spawn(async move {
                if let Err(e) = emb_boot.start_sidecar().await {
                    tracing::warn!("Local embedding llama-server failed to auto-start on boot: {e}");
                }
            });
            if let Ok(listener) = tokio::net::TcpListener::bind("127.0.0.1:8420").await {
                let _ = axum::serve(listener, app_router)
                    .with_graceful_shutdown(async move {
                        let _ = shutdown_rx.await;
                    })
                    .await;
            }
        });

        *guard = Some(RunningLocalBackend {
            llm,
            embedding,
            shutdown_tx: Some(shutdown_tx),
            server_task,
        });
        Ok(())
    }

    async fn stop(&self) {
        let mut guard = self.running.lock().await;
        if let Some(mut active) = guard.take() {
            if let Some(tx) = active.shutdown_tx.take() {
                let _ = tx.send(());
            }
            let _ = active.llm.unload().await;
            let _ = active.embedding.unload().await;
            active.server_task.abort();
        }
    }

    async fn is_running(&self) -> bool {
        self.running.lock().await.is_some()
    }
}

#[tauri::command]
async fn start_local_backend(
    state: tauri::State<'_, LocalBackendManager>,
) -> Result<(), String> {
    state.start().await
}

#[tauri::command]
async fn stop_local_backend(
    state: tauri::State<'_, LocalBackendManager>,
) -> Result<(), String> {
    state.stop().await;
    Ok(())
}

#[tauri::command]
async fn local_backend_status(
    state: tauri::State<'_, LocalBackendManager>,
) -> Result<bool, String> {
    Ok(state.is_running().await)
}

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();

    let data_dir = nexora_storage::resolve_data_dir();
    let api_token = std::env::var("NEXORA_API_TOKEN")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| uuid::Uuid::new_v4().to_string());

    let manager = LocalBackendManager::new(data_dir, api_token);

    tauri::Builder::default()
        .manage(manager)
        .invoke_handler(tauri::generate_handler![
            start_local_backend,
            stop_local_backend,
            local_backend_status,
        ])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                let handle = window.app_handle().clone();
                tauri::async_runtime::spawn(async move {
                    if let Some(mgr) = handle.try_state::<LocalBackendManager>() {
                        mgr.stop().await;
                    }
                });
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running NEXORA native desktop application");
}
