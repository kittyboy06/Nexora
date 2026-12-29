use crate::{
    BoxFuture, ComputeBackend, DiscoveredModel, InferenceRequest, InferenceResponse, LlmError,
    LlmProvider, QuantizationTier, SidecarStatus, UpdateSidecarConfig,
};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

/// Deterministic scripted provider for unit/integration tests without GPU weights.
#[derive(Clone)]
pub struct MockLlmProvider {
    responses: Arc<Mutex<VecDeque<String>>>,
}

impl MockLlmProvider {
    pub fn new(responses: Vec<String>) -> Self {
        Self {
            responses: Arc::new(Mutex::new(responses.into())),
        }
    }
}

impl LlmProvider for MockLlmProvider {
    fn health_check(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }

    fn generate(&self, req: InferenceRequest) -> BoxFuture<'_, Result<InferenceResponse, LlmError>> {
        Box::pin(async move {
            let mut guard = self.responses.lock().expect("mock llm mutex poisoned");
            let content = guard.pop_front().ok_or_else(|| {
                LlmError::Unavailable("no scripted mock responses remaining".into())
            })?;
            Ok(InferenceResponse {
                model_id: req.model_id,
                content,
                finish_reason: "stop".to_string(),
                latency_ms: 1,
            })
        })
    }

    fn generate_stream(
        &self,
        req: InferenceRequest,
        on_token: tokio::sync::mpsc::Sender<String>,
    ) -> BoxFuture<'_, Result<InferenceResponse, LlmError>> {
        Box::pin(async move {
            let resp = self.generate(req).await?;
            let _ = on_token.send(resp.content.clone()).await;
            Ok(resp)
        })
    }

    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }

    fn sidecar_status(&self) -> BoxFuture<'_, SidecarStatus> {
        Box::pin(async {
            SidecarStatus {
                running: true,
                healthy: true,
                compute_backend: ComputeBackend::Auto,
                active_backend: "CPU".into(),
                nvidia_gpu_detected: false,
                binary_path: "mock".into(),
                models_dir: "models".into(),
                model_path: "mock.gguf".into(),
                model_id: "mock-qwen".into(),
                quantization: QuantizationTier::Q4KM,
                context_size: 8192,
                port: 0,
                gpu_layers: 0,
                available_models: vec!["mock.gguf".into()],
                discovered_models: vec![DiscoveredModel {
                    path: "mock.gguf".into(),
                    name: "mock.gguf".into(),
                    size_bytes: 0,
                }],
            }
        })
    }

    fn update_config(
        &self,
        _update: UpdateSidecarConfig,
    ) -> BoxFuture<'_, Result<SidecarStatus, LlmError>> {
        Box::pin(async move { Ok(self.sidecar_status().await) })
    }

    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }
}
