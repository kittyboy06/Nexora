use crate::{BoxFuture, InferenceRequest, InferenceResponse, LlmError, LlmProvider, SidecarStatus};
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

    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }

    fn sidecar_status(&self) -> BoxFuture<'_, SidecarStatus> {
        Box::pin(async {
            SidecarStatus {
                running: true,
                healthy: true,
                binary_path: "mock".into(),
                model_path: "mock.gguf".into(),
                model_id: "mock-qwen".into(),
                port: 0,
                gpu_layers: 0,
                available_models: vec!["mock.gguf".into()],
            }
        })
    }

    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }
}
