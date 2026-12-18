use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::sync::watch;

use nexora_core::{NexoraError, OsProcessSandbox, ProcessSandbox, Result, SandboxLimits, SandboxedChild};

/// Hardware compute strategy for `llama-server` GPU layer offloading.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ComputeStrategy {
    Gpu,
    Shared,
    Cpu,
}

impl ComputeStrategy {
    pub fn gpu_layers(self) -> i32 {
        match self {
            Self::Gpu => -1,
            Self::Shared => 16,
            Self::Cpu => 0,
        }
    }

    pub fn next_fallback(self) -> Option<Self> {
        match self {
            Self::Gpu => Some(Self::Shared),
            Self::Shared => Some(Self::Cpu),
            Self::Cpu => None,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Gpu => "GPU (-ngl -1)",
            Self::Shared => "Shared (-ngl 16)",
            Self::Cpu => "CPU (-ngl 0)",
        }
    }
}

/// Best-effort probe of total GPU VRAM in MiB via `nvidia-smi`.
pub fn probe_vram_mb() -> Option<u64> {
    let out = Command::new("nvidia-smi")
        .args(["--query-gpu=memory.total", "--format=csv,noheader,nounits"])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    text.lines().next()?.trim().parse::<u64>().ok()
}

/// Select initial compute strategy from probed VRAM or OS defaults.
pub fn select_compute_strategy() -> ComputeStrategy {
    if let Some(mb) = probe_vram_mb() {
        if mb >= 4096 {
            return ComputeStrategy::Gpu;
        }
        return ComputeStrategy::Shared;
    }
    if cfg!(target_os = "macos") {
        ComputeStrategy::Gpu
    } else {
        ComputeStrategy::Shared
    }
}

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
    DownloadingSidecar,
    Starting,
    LoadingModel { model_name: String },
    Online { port: u16 },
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
    status_logs: Arc<Mutex<Vec<String>>>,
    client: reqwest::Client,
    health_client: reqwest::Client,
}

fn push_status_log(logs: &Arc<Mutex<Vec<String>>>, message: &str) {
    let ts = chrono::Local::now().format("%H:%M:%S");
    let entry = format!("[{ts}] {message}");
    if let Ok(mut guard) = logs.lock() {
        if guard.len() >= 40 {
            let drain_count = guard.len() - 39;
            guard.drain(..drain_count);
        }
        guard.push(entry);
    }
}

impl LlamaSidecarSupervisor {
    pub fn new(config: LlamaSidecarConfig) -> Self {
        let (status_tx, _) = watch::channel(BackendStatus::Stopped);
        let status_logs = Arc::new(Mutex::new(Vec::new()));
        push_status_log(&status_logs, "Llama sidecar offline (no model loaded)");
        let health_client = reqwest::Client::builder()
            .timeout(Duration::from_secs(2))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());
        Self {
            config,
            child: None,
            status_tx,
            status_logs,
            client: reqwest::Client::new(),
            health_client,
        }
    }

    /// Return recent timestamped status log entries.
    pub fn status_logs(&self) -> Vec<String> {
        self.status_logs
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    /// Update the status and append a timestamped entry to the runtime log.
    pub fn set_status(&self, status: BackendStatus, message: &str) {
        push_status_log(&self.status_logs, message);
        let _ = self.status_tx.send(status);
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
            self.set_status(
                BackendStatus::Degraded {
                    reason: reason.clone(),
                },
                &format!("Error: {reason}"),
            );
            return Err(NexoraError::Llm(reason));
        }

        let model_name = self
            .config
            .model_path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("model.gguf")
            .to_string();

        self.set_status(
            BackendStatus::Starting,
            &format!("Starting llama-server on {}:{}...", self.config.host, self.config.port),
        );

        let mut cmd = build_sidecar_command(&self.config, self.config.gpu_layers);
        let child = OsProcessSandbox.spawn(&mut cmd, SandboxLimits::default())?;
        self.child = Some(child);
        self.set_status(
            BackendStatus::LoadingModel {
                model_name: model_name.clone(),
            },
            &format!("Loading model {model_name}..."),
        );

        let config = self.config.clone();
        let url = format!("http://{}:{}/health", config.host, config.port);
        let port = config.port;
        let status_tx = self.status_tx.clone();
        let status_logs = Arc::clone(&self.status_logs);
        let health_client = self.health_client.clone();

        let initial_strategy = if config.gpu_layers < 0 {
            ComputeStrategy::Gpu
        } else if config.gpu_layers > 0 {
            ComputeStrategy::Shared
        } else {
            ComputeStrategy::Cpu
        };

        let handle = tokio::spawn(async move {
            let mut strategy = initial_strategy;
            for attempt in 0..=2 {
                let mut backoff = Duration::from_millis(250);
                let mut saw_online = false;
                for _ in 0..60 {
                    if let Ok(resp) = health_client.get(&url).send().await {
                        if resp.status().is_success() {
                            push_status_log(
                                &status_logs,
                                &format!("Llama ready on 127.0.0.1:{port} ({})", strategy.label()),
                            );
                            let _ = status_tx.send(BackendStatus::Ready { port });
                            return;
                        }
                        if resp.status().as_u16() == 503 && !saw_online {
                            saw_online = true;
                            push_status_log(
                                &status_logs,
                                &format!("Llama server online on :{port}, loading weights..."),
                            );
                            let _ = status_tx.send(BackendStatus::Online { port });
                        }
                    }
                    tokio::time::sleep(backoff).await;
                    backoff = (backoff * 2).min(Duration::from_secs(2));
                }

                if attempt < 2
                    && let Some(next) = strategy.next_fallback()
                {
                    strategy = next;
                    push_status_log(
                        &status_logs,
                        &format!("Health check timed out; retrying with {}...", strategy.label()),
                    );
                    let mut retry_cmd = build_sidecar_command(&config, strategy.gpu_layers());
                    if OsProcessSandbox
                        .spawn(&mut retry_cmd, SandboxLimits::default())
                        .is_ok()
                    {
                        continue;
                    }
                }
                break;
            }

            let reason = "Timed out waiting for llama-server /health".to_string();
            push_status_log(&status_logs, &format!("Error: {reason}"));
            let _ = status_tx.send(BackendStatus::Degraded { reason });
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
        self.set_status(BackendStatus::Stopped, "Llama sidecar stopped");
        Ok(())
    }
}

/// Build a `llama-server` command with the given GPU layer count.
fn build_sidecar_command(config: &LlamaSidecarConfig, gpu_layers: i32) -> Command {
    let mut cmd = Command::new(&config.binary_path);
    cmd.arg("--host")
        .arg(&config.host)
        .arg("--port")
        .arg(config.port.to_string())
        .arg("--model")
        .arg(&config.model_path)
        .arg("--ctx-size")
        .arg(config.ctx_size.to_string())
        .arg("--n-gpu-layers")
        .arg(gpu_layers.to_string())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    cmd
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

    #[test]
    fn compute_strategy_falls_back_gpu_to_shared_to_cpu() {
        assert_eq!(ComputeStrategy::Gpu.gpu_layers(), -1);
        assert_eq!(ComputeStrategy::Gpu.next_fallback(), Some(ComputeStrategy::Shared));
        assert_eq!(ComputeStrategy::Shared.gpu_layers(), 16);
        assert_eq!(ComputeStrategy::Shared.next_fallback(), Some(ComputeStrategy::Cpu));
        assert_eq!(ComputeStrategy::Cpu.gpu_layers(), 0);
        assert_eq!(ComputeStrategy::Cpu.next_fallback(), None);
    }
}
