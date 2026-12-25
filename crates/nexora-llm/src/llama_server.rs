use crate::{
    BoxFuture, InferenceRequest, InferenceResponse, LlmError, LlmProvider, ModelConfig,
    SidecarStatus,
};
use reqwest::Client;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Instant;
use tokio::process::{Child, Command};
use tokio::sync::Mutex;

/// Managed local `llama-server` subprocess bound strictly to 127.0.0.1.
pub struct LlamaServerProvider {
    binary_path: String,
    models_dir: PathBuf,
    config: Mutex<ModelConfig>,
    client: Client,
    child: Arc<Mutex<Option<Child>>>,
}

impl LlamaServerProvider {
    pub fn new(binary_path: impl Into<String>, config: ModelConfig) -> Self {
        Self {
            binary_path: binary_path.into(),
            models_dir: PathBuf::from("models"),
            config: Mutex::new(config),
            client: Client::new(),
            child: Arc::new(Mutex::new(None)),
        }
    }

    /// Resolve `llama-server` binary from env, `./bin/`, `./`, or `PATH`.
    pub fn resolve_binary() -> String {
        if let Ok(p) = std::env::var("NEXORA_LLAMA_BIN")
            && !p.trim().is_empty()
        {
            return p;
        }
        let candidates = [
            "bin/llama-server.exe",
            "bin/llama-server",
            "llama-server.exe",
            "llama-server",
        ];
        for c in candidates {
            if Path::new(c).is_file() {
                return c.to_string();
            }
        }
        "llama-server".to_string()
    }

    /// Scan `models/` for `.gguf` model files.
    pub fn scan_models(models_dir: &Path) -> Vec<String> {
        let Ok(entries) = std::fs::read_dir(models_dir) else {
            return Vec::new();
        };
        let mut out: Vec<String> = entries
            .flatten()
            .filter_map(|e| {
                let p = e.path();
                if p.is_file() && p.extension().and_then(|s| s.to_str()) == Some("gguf") {
                    Some(p.to_string_lossy().to_string())
                } else {
                    None
                }
            })
            .collect();
        out.sort();
        out
    }

    async fn base_url(&self) -> String {
        let cfg = self.config.lock().await;
        format!("http://127.0.0.1:{}", cfg.port)
    }

    /// Launch `llama-server` on loopback 127.0.0.1 with CUDA-first GPU layer offload.
    pub async fn start(&self) -> Result<(), LlmError> {
        let mut guard = self.child.lock().await;
        if let Some(child) = guard.as_mut() {
            if child.try_wait()?.is_none() {
                return Ok(());
            }
            *guard = None;
        }

        let mut cfg = self.config.lock().await;
        if !Path::new(&cfg.model_path).is_file() {
            let discovered = Self::scan_models(&self.models_dir);
            if let Some(first) = discovered.into_iter().next() {
                cfg.model_path = first;
            } else {
                return Err(LlmError::Unavailable(format!(
                    "no GGUF model found (checked '{}' and 'models/*.gguf')",
                    cfg.model_path
                )));
            }
        }

        let mut cmd = Command::new(&self.binary_path);
        cmd.arg("--model")
            .arg(&cfg.model_path)
            .arg("--host")
            .arg("127.0.0.1")
            .arg("--port")
            .arg(cfg.port.to_string())
            .arg("--ctx-size")
            .arg(cfg.context_size.to_string())
            .arg("--n-gpu-layers")
            .arg(cfg.gpu_layers.to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true);
        let port = cfg.port;
        let model_id = cfg.model_id.clone();
        drop(cfg);

        let child = cmd.spawn().map_err(|e| {
            LlmError::Unavailable(format!(
                "failed to spawn '{}' (place llama-server in bin/ or set NEXORA_LLAMA_BIN): {e}",
                self.binary_path
            ))
        })?;
        *guard = Some(child);
        drop(guard);

        for _ in 0..40 {
            if self.health_check().await.is_ok() {
                tracing::info!(
                    model = %model_id,
                    port = port,
                    "embedded llama-server sidecar ready on 127.0.0.1"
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
            let url = format!("{}/health", self.base_url().await);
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
            let cfg = self.config.lock().await;
            let model_id = cfg.model_id.clone();
            let url = format!("http://127.0.0.1:{}/v1/chat/completions", cfg.port);
            drop(cfg);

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
                model_id,
                content,
                finish_reason,
                latency_ms: started.elapsed().as_millis() as u64,
            })
        })
    }

    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async move { self.start().await })
    }

    fn sidecar_status(&self) -> BoxFuture<'_, SidecarStatus> {
        Box::pin(async move {
            let mut guard = self.child.lock().await;
            let running = if let Some(c) = guard.as_mut() {
                c.try_wait().ok().flatten().is_none()
            } else {
                false
            };
            drop(guard);

            let healthy = self.health_check().await.is_ok();
            let cfg = self.config.lock().await;
            SidecarStatus {
                running: running || healthy,
                healthy,
                binary_path: self.binary_path.clone(),
                model_path: cfg.model_path.clone(),
                model_id: cfg.model_id.clone(),
                port: cfg.port,
                gpu_layers: cfg.gpu_layers,
                available_models: Self::scan_models(&self.models_dir),
            }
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
