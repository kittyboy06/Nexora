use crate::{BoxFuture, InferenceRequest, InferenceResponse, LlmError, LlmProvider, ModelConfig};
use reqwest::Client;
use serde_json::{json, Value};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Instant;
use tokio::process::{Child, Command};
use tokio::sync::Mutex;

/// Managed local `llama-server` subprocess bound strictly to 127.0.0.1.
pub struct LlamaServerProvider {
    binary_path: String,
    config: ModelConfig,
    client: Client,
    child: Arc<Mutex<Option<Child>>>,
}

impl LlamaServerProvider {
    pub fn new(binary_path: impl Into<String>, config: ModelConfig) -> Self {
        Self {
            binary_path: binary_path.into(),
            config,
            client: Client::new(),
            child: Arc::new(Mutex::new(None)),
        }
    }

    pub fn base_url(&self) -> String {
        format!("http://127.0.0.1:{}", self.config.port)
    }

    /// Launch `llama-server` on loopback 127.0.0.1 with CUDA-first GPU layer offload.
    pub async fn start(&self) -> Result<(), LlmError> {
        let mut guard = self.child.lock().await;
        if guard.is_some() {
            return Ok(());
        }

        let mut cmd = Command::new(&self.binary_path);
        cmd.arg("--model")
            .arg(&self.config.model_path)
            .arg("--host")
            .arg("127.0.0.1")
            .arg("--port")
            .arg(self.config.port.to_string())
            .arg("--ctx-size")
            .arg(self.config.context_size.to_string())
            .arg("--n-gpu-layers")
            .arg(self.config.gpu_layers.to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true);

        let child = cmd.spawn()?;
        *guard = Some(child);
        drop(guard);

        for _ in 0..30 {
            if self.health_check().await.is_ok() {
                tracing::info!(
                    model = %self.config.model_id,
                    port = self.config.port,
                    "llama-server ready on 127.0.0.1"
                );
                return Ok(());
            }
            tokio::time::sleep(std::time::Duration::from_millis(250)).await;
        }

        Err(LlmError::Unavailable(
            "llama-server failed to pass health check within timeout".into(),
        ))
    }
}

impl LlmProvider for LlamaServerProvider {
    fn health_check(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async move {
            let url = format!("{}/health", self.base_url());
            let resp = self.client.get(url).send().await?;
            if resp.status().is_success() {
                Ok(())
            } else {
                Err(LlmError::Unavailable(format!(
                    "llama-server health returned {}",
                    resp.status()
                )))
            }
        })
    }

    fn generate(&self, req: InferenceRequest) -> BoxFuture<'_, Result<InferenceResponse, LlmError>> {
        Box::pin(async move {
            let started = Instant::now();
            let mut body = json!({
                "model": req.model_id,
                "messages": req.messages,
                "temperature": req.temperature,
                "max_tokens": req.max_tokens,
            });
            if let Some(schema) = req.json_schema {
                body["response_format"] = json!({
                    "type": "json_schema",
                    "json_schema": { "schema": schema }
                });
            }

            let url = format!("{}/v1/chat/completions", self.base_url());
            let resp = self.client.post(url).json(&body).send().await?;
            if !resp.status().is_success() {
                return Err(LlmError::Unavailable(format!(
                    "llama-server inference returned {}",
                    resp.status()
                )));
            }

            let json_val: Value = resp.json().await?;
            let choice = json_val["choices"]
                .get(0)
                .ok_or_else(|| LlmError::InvalidOutput("missing choices[0]".into()))?;
            let content = choice["message"]["content"]
                .as_str()
                .ok_or_else(|| LlmError::InvalidOutput("missing message.content".into()))?
                .to_string();
            let finish_reason = choice["finish_reason"]
                .as_str()
                .unwrap_or("stop")
                .to_string();

            Ok(InferenceResponse {
                model_id: self.config.model_id.clone(),
                content,
                finish_reason,
                latency_ms: started.elapsed().as_millis() as u64,
            })
        })
    }

    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async move {
            let mut guard = self.child.lock().await;
            if let Some(mut child) = guard.take() {
                let _ = child.kill().await;
                let _ = child.wait().await;
            }
            Ok(())
        })
    }
}
