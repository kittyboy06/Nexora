use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::sync::watch;

use nexora_core::{NexoraError, OsProcessSandbox, ProcessSandbox, Result, SandboxLimits, SandboxedChild};

/// Configuration for the managed `llama-server` sidecar process.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LlamaSidecarConfig {
    pub binary_path: PathBuf,
    pub model_path: PathBuf,
    pub host: String,
    pub port: u16,
    pub ctx_size: u32,
    pub gpu_layers: i32,
}

impl Default for LlamaSidecarConfig {
    fn default() -> Self {
        Self {
            binary_path: PathBuf::from("llama-server"),
            model_path: PathBuf::new(),
            host: "127.0.0.1".to_string(),
            port: 8081,
            ctx_size: 8192,
            gpu_layers: -1,
        }
    }
}

/// Lifecycle state of the managed `llama-server` sidecar.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum BackendStatus {
    Stopped,
    Starting,
    Ready { port: u16 },
    Degraded { reason: String },
}

/// Single chat message for OpenAI-compatible `/v1/chat/completions`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatMessage {
    pub role: String,
    pub content: String,
}

/// Supervises a `llama-server` child process and streams completions over loopback HTTP/SSE.
pub struct LlamaSidecarSupervisor {
    config: LlamaSidecarConfig,
    child: Option<SandboxedChild>,
    status_tx: watch::Sender<BackendStatus>,
    client: reqwest::Client,
    health_client: reqwest::Client,
}

impl LlamaSidecarSupervisor {
    pub fn new(config: LlamaSidecarConfig) -> Self {
        let (status_tx, _) = watch::channel(BackendStatus::Stopped);
        let health_client = reqwest::Client::builder()
            .timeout(Duration::from_secs(2))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self {
            config,
            child: None,
            status_tx,
            client: reqwest::Client::new(),
            health_client,
        }
    }

    /// Subscribe to sidecar lifecycle state changes.
    pub fn subscribe_status(&self) -> watch::Receiver<BackendStatus> {
        self.status_tx.subscribe()
    }

    /// Return the current sidecar status.
    pub fn status(&self) -> BackendStatus {
        self.status_tx.borrow().clone()
    }

    /// Return the currently configured model path, if any.
    pub fn active_model_path(&self) -> Option<&std::path::Path> {
        if self.config.model_path.as_os_str().is_empty() {
            None
        } else {
            Some(&self.config.model_path)
        }
    }

    /// Stop any running sidecar and update the binary/model paths before starting.
    pub fn reconfigure(&mut self, binary_path: PathBuf, model_path: PathBuf) -> Result<()> {
        self.stop()?;
        self.config.binary_path = binary_path;
        self.config.model_path = model_path;
        Ok(())
    }

    /// Spawn `llama-server` immediately and return a background task that polls `/health`
    /// without blocking the caller or UI.
    pub fn start_background(&mut self) -> Result<tokio::task::JoinHandle<()>> {
        if !self.config.model_path.exists() {
            let reason = format!(
                "Model file not found: {}",
                self.config.model_path.display()
            );
            let _ = self.status_tx.send(BackendStatus::Degraded {
                reason: reason.clone(),
            });
            return Err(NexoraError::Llm(reason));
        }

        let _ = self.status_tx.send(BackendStatus::Starting);

        let mut cmd = Command::new(&self.config.binary_path);
        cmd.arg("--host")
            .arg(&self.config.host)
            .arg("--port")
            .arg(self.config.port.to_string())
            .arg("--model")
            .arg(&self.config.model_path)
            .arg("--ctx-size")
            .arg(self.config.ctx_size.to_string())
            .arg("--n-gpu-layers")
            .arg(self.config.gpu_layers.to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::null());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let child = OsProcessSandbox.spawn(&mut cmd, SandboxLimits::default())?;
        self.child = Some(child);

        let url = format!("http://{}:{}/health", self.config.host, self.config.port);
        let port = self.config.port;
        let status_tx = self.status_tx.clone();
        let health_client = self.health_client.clone();

        let handle = tokio::spawn(async move {
            let mut backoff = Duration::from_millis(250);
            for _ in 0..60 {
                if let Ok(resp) = health_client.get(&url).send().await
                    && resp.status().is_success()
                {
                    let _ = status_tx.send(BackendStatus::Ready { port });
                    return;
                }
                tokio::time::sleep(backoff).await;
                backoff = (backoff * 2).min(Duration::from_secs(2));
            }
            let _ = status_tx.send(BackendStatus::Degraded {
                reason: "Timed out waiting for llama-server /health".to_string(),
            });
        });

        Ok(handle)
    }

    /// Spawn `llama-server` inside [`OsProcessSandbox`] and poll `/health` until ready.
    pub async fn start(&mut self) -> Result<()> {
        if self.child.is_some() {
            return Ok(());
        }
        let handle = self.start_background()?;
        let _ = handle.await;
        match self.status() {
            BackendStatus::Ready { .. } => Ok(()),
            BackendStatus::Degraded { reason } => Err(NexoraError::Llm(reason)),
            _ => Err(NexoraError::Llm("llama-server failed to start".into())),
        }
    }

    /// Stream chat completion tokens from `/v1/chat/completions`, invoking `on_token` for each delta.
    pub async fn stream_chat_completion<F>(
        &self,
        messages: &[ChatMessage],
        mut on_token: F,
    ) -> Result<String>
    where
        F: FnMut(&str),
    {
        let url = format!(
            "http://{}:{}/v1/chat/completions",
            self.config.host, self.config.port
        );
        let body = serde_json::json!({
            "messages": messages,
            "stream": true
        });

        let mut resp = self
            .client
            .post(&url)
            .json(&body)
            .send()
            .await
            .map_err(|e| NexoraError::Llm(format!("Chat completion request failed: {e}")))?;

        if !resp.status().is_success() {
            return Err(NexoraError::Llm(format!(
                "llama-server returned HTTP {}",
                resp.status()
            )));
        }

        let mut full = String::new();
        let mut line_buf = String::new();

        while let Some(chunk) = resp
            .chunk()
            .await
            .map_err(|e| NexoraError::Llm(format!("SSE read error: {e}")))?
        {
            let text = String::from_utf8_lossy(&chunk);
            line_buf.push_str(&text);

            while let Some(pos) = line_buf.find('\n') {
                let line = line_buf[..pos].trim().to_string();
                line_buf.drain(..=pos);

                if let Some(token) = parse_sse_delta(&line) {
                    on_token(&token);
                    full.push_str(&token);
                }
            }
        }

        Ok(full)
    }

    /// Generate vector embeddings via `llama-server /v1/embeddings`.
    pub async fn embed_texts(&self, inputs: &[String]) -> Result<Vec<Vec<f32>>> {
        let url = format!("http://{}:{}/v1/embeddings", self.config.host, self.config.port);
        let resp = self
            .client
            .post(&url)
            .json(&serde_json::json!({ "input": inputs }))
            .send()
            .await
            .map_err(|e| NexoraError::Llm(format!("Embeddings request failed: {e}")))?;

        if !resp.status().is_success() {
            return Err(NexoraError::Llm(format!(
                "llama-server /v1/embeddings returned HTTP {}",
                resp.status()
            )));
        }

        let body: serde_json::Value = resp
            .json()
            .await
            .map_err(|e| NexoraError::Llm(format!("Invalid embeddings JSON: {e}")))?;

        let data = body
            .get("data")
            .and_then(|d| d.as_array())
            .ok_or_else(|| NexoraError::Llm("Missing data array in embeddings response".into()))?;

        let mut out = Vec::with_capacity(data.len());
        for item in data {
            let vec = item
                .get("embedding")
                .and_then(|e| e.as_array())
                .map(|arr| {
                    arr.iter()
                        .filter_map(|v| v.as_f64().map(|f| f as f32))
                        .collect()
                })
                .unwrap_or_default();
            out.push(vec);
        }
        Ok(out)
    }

    /// Stop the managed `llama-server` process cleanly.
    pub fn stop(&mut self) -> Result<()> {
        if let Some(mut child) = self.child.take() {
            child.kill()?;
        }
        let _ = self.status_tx.send(BackendStatus::Stopped);
        Ok(())
    }
}

/// Extract text delta from a single OpenAI-compatible SSE `data: ...` line.
pub fn parse_sse_delta(line: &str) -> Option<String> {
    let data = line.strip_prefix("data:")?.trim();
    if data == "[DONE]" || data.is_empty() {
        return None;
    }
    let val: serde_json::Value = serde_json::from_str(data).ok()?;
    val.pointer("/choices/0/delta/content")
        .and_then(|v| v.as_str())
        .map(ToString::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_openai_sse_delta_and_done() {
        let line = r#"data: {"choices":[{"delta":{"content":"Hello"}}]}"#;
        assert_eq!(parse_sse_delta(line).as_deref(), Some("Hello"));
        assert_eq!(parse_sse_delta("data: [DONE]"), None);
        assert_eq!(parse_sse_delta(": keep-alive"), None);
    }
}
