use crate::{
    BoxFuture, ComputeBackend, DiscoveredModel, InferenceRequest, InferenceResponse, LlmError,
    LlmProvider, ModelConfig, SidecarStatus, UpdateSidecarConfig,
};
use reqwest::Client;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Instant;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use tokio::process::{Child, Command};
use tokio::sync::Mutex;

/// Managed local `llama-server` subprocess bound strictly to 127.0.0.1.
pub struct LlamaServerProvider {
    compute_backend: Mutex<ComputeBackend>,
    binary_path: Mutex<String>,
    models_dir: Mutex<PathBuf>,
    config: Mutex<ModelConfig>,
    client: Client,
    child: Arc<Mutex<Option<Child>>>,
}

impl LlamaServerProvider {
    pub fn new(binary_path: impl Into<String>, config: ModelConfig) -> Self {
        Self::with_settings(ComputeBackend::Auto, binary_path, "models", config)
    }

    pub fn with_settings(
        compute_backend: ComputeBackend,
        binary_path: impl Into<String>,
        models_dir: impl Into<PathBuf>,
        config: ModelConfig,
    ) -> Self {
        Self {
            compute_backend: Mutex::new(compute_backend),
            binary_path: Mutex::new(binary_path.into()),
            models_dir: Mutex::new(models_dir.into()),
            config: Mutex::new(config),
            client: Client::new(),
            child: Arc::new(Mutex::new(None)),
        }
    }

    pub fn has_nvidia_gpu() -> bool {
        let mut cmd = std::process::Command::new("nvidia-smi");
        cmd.arg("-L")
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(windows)]
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        cmd.status().map(|s| s.success()).unwrap_or(false)
    }

    pub fn resolve_binary_for(mode: ComputeBackend) -> String {
        if let Ok(p) = std::env::var("NEXORA_LLAMA_BIN")
            && !p.trim().is_empty()
        {
            return p;
        }

        // Ensure any compile-time embedded llama-server payload is extracted
        // into the app-managed runtime directory.
        let embedded_bin = crate::runtime::ensure_embedded_runtime();

        let exe_suffix = crate::runtime::exe_suffix();
        let cuda_bin = crate::runtime::variant_binary_path("cuda");
        let cpu_bin = crate::runtime::variant_binary_path("cpu");

        match mode {
            ComputeBackend::Cuda => {
                if cuda_bin.is_file() {
                    return cuda_bin.to_string_lossy().to_string();
                }
            }
            ComputeBackend::Cpu => {
                if cpu_bin.is_file() {
                    return cpu_bin.to_string_lossy().to_string();
                }
            }
            ComputeBackend::Auto => {
                if Self::has_nvidia_gpu() && cuda_bin.is_file() {
                    return cuda_bin.to_string_lossy().to_string();
                }
                if cpu_bin.is_file() {
                    return cpu_bin.to_string_lossy().to_string();
                }
            }
        }

        if let Some(bin) = embedded_bin {
            return bin.to_string_lossy().to_string();
        }

        // Optional fallback: runtime/ folder next to the executable
        if let Ok(exe_path) = std::env::current_exe()
            && let Some(exe_dir) = exe_path.parent()
        {
            for sub in ["cuda", "cpu", "embedded", ""] {
                let candidate = if sub.is_empty() {
                    exe_dir.join("runtime").join(format!("llama-server{exe_suffix}"))
                } else {
                    exe_dir
                        .join("runtime")
                        .join(sub)
                        .join(format!("llama-server{exe_suffix}"))
                };
                if candidate.is_file() {
                    return candidate.to_string_lossy().to_string();
                }
            }
        }

        format!("llama-server{exe_suffix}")
    }

    /// Resolve `llama-server` binary automatically (CUDA if NVIDIA GPU present, else CPU).
    pub fn resolve_binary() -> String {
        Self::resolve_binary_for(ComputeBackend::Auto)
    }

    /// Scan `models_dir` (up to 3 levels deep) for `.gguf` model files.
    pub fn scan_models_detailed(models_dir: &Path) -> Vec<DiscoveredModel> {
        let mut out = Vec::new();
        Self::scan_dir_recursive(models_dir, 0, &mut out);
        out.sort_by(|a, b| a.path.cmp(&b.path));
        out
    }

    fn scan_dir_recursive(dir: &Path, depth: usize, out: &mut Vec<DiscoveredModel>) {
        if depth > 3 {
            return;
        }
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_dir() {
                Self::scan_dir_recursive(&p, depth + 1, out);
            } else if p.is_file() && p.extension().and_then(|s| s.to_str()) == Some("gguf") {
                let size_bytes = entry.metadata().map(|m| m.len()).unwrap_or(0);
                let name = p
                    .file_name()
                    .map(|s| s.to_string_lossy().to_string())
                    .unwrap_or_default();
                out.push(DiscoveredModel {
                    path: p.to_string_lossy().to_string(),
                    name,
                    size_bytes,
                });
            }
        }
    }

    pub fn scan_models(models_dir: &Path) -> Vec<String> {
        Self::scan_models_detailed(models_dir)
            .into_iter()
            .map(|m| m.path)
            .collect()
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

        let models_dir = self.models_dir.lock().await.clone();
        let mut cfg = self.config.lock().await;
        if !Path::new(&cfg.model_path).is_file() {
            let discovered = Self::scan_models(&models_dir);
            if let Some(first) = discovered.into_iter().next() {
                cfg.model_path = first;
            } else {
                return Err(LlmError::Unavailable(format!(
                    "no GGUF model found (checked '{}' and '{}/*.gguf')",
                    cfg.model_path,
                    models_dir.display()
                )));
            }
        }

        let backend_mode = *self.compute_backend.lock().await;
        let mut bin = self.binary_path.lock().await.clone();
        if !Path::new(&bin).is_file() {
            let resolved = Self::resolve_binary_for(backend_mode);
            if Path::new(&resolved).is_file() {
                *self.binary_path.lock().await = resolved.clone();
                bin = resolved;
            }
        }
        let effective_ngl = if bin.contains("cpu") || (backend_mode == ComputeBackend::Cpu) {
            0
        } else {
            cfg.gpu_layers
        };

        let mut cmd = Command::new(&bin);
        #[cfg(unix)]
        if let Some(parent) = Path::new(&bin).parent()
            && !parent.as_os_str().is_empty()
        {
            let existing = std::env::var("LD_LIBRARY_PATH").unwrap_or_default();
            let combined = if existing.is_empty() {
                parent.to_string_lossy().to_string()
            } else {
                format!("{}:{existing}", parent.to_string_lossy())
            };
            cmd.env("LD_LIBRARY_PATH", combined);
        }
        cmd.arg("--model")
            .arg(&cfg.model_path)
            .arg("--host")
            .arg("127.0.0.1")
            .arg("--port")
            .arg(cfg.port.to_string())
            .arg("--ctx-size")
            .arg(cfg.context_size.to_string())
            .arg("--n-gpu-layers")
            .arg(effective_ngl.to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true);
        #[cfg(windows)]
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        let port = cfg.port;
        let model_id = cfg.model_id.clone();
        drop(cfg);

        let child = cmd.spawn().map_err(|e| {
            LlmError::Unavailable(format!(
                "failed to spawn '{}' (place llama-server in bin/ or set NEXORA_LLAMA_BIN): {e}",
                bin
            ))
        })?;
        *guard = Some(child);
        drop(guard);

        for _ in 0..240 {
            {
                let mut g = self.child.lock().await;
                if let Some(c) = g.as_mut()
                    && let Ok(Some(exit)) = c.try_wait()
                {
                    *g = None;
                    return Err(LlmError::Unavailable(format!(
                        "llama-server exited prematurely with status {exit}"
                    )));
                }
            }
            if self.health_check().await.is_ok() {
                tracing::info!(
                    model = %model_id,
                    port = port,
                    "embedded llama-server sidecar ready on 127.0.0.1"
                );
                return Ok(());
            }
            tokio::time::sleep(std::time::Duration::from_millis(500)).await;
        }

        Err(LlmError::Unavailable(
            "llama-server failed to pass health check within 120s timeout".into(),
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
            });
            if req.max_tokens > 0 {
                body["max_tokens"] = json!(req.max_tokens);
            }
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

    fn generate_stream(
        &self,
        req: InferenceRequest,
        on_token: tokio::sync::mpsc::Sender<String>,
    ) -> BoxFuture<'_, Result<InferenceResponse, LlmError>> {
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
                "stream": true,
            });
            if req.max_tokens > 0 {
                body["max_tokens"] = json!(req.max_tokens);
            }

            let mut resp = self.client.post(url).json(&body).send().await?;
            if !resp.status().is_success() {
                return Err(LlmError::Unavailable(format!(
                    "llama-server inference returned {}",
                    resp.status()
                )));
            }

            let mut full_content = String::new();
            let mut buffer = String::new();
            let mut finish_reason = "stop".to_string();
            let mut in_reasoning_content = false;

            while let Some(chunk) = resp.chunk().await? {
                buffer.push_str(&String::from_utf8_lossy(&chunk));
                while let Some(pos) = buffer.find('\n') {
                    let line = buffer[..pos].trim().to_string();
                    buffer.drain(..=pos);
                    if !line.starts_with("data:") {
                        continue;
                    }
                    let data = line.trim_start_matches("data:").trim();
                    if data == "[DONE]" {
                        break;
                    }
                    if let Ok(val) = serde_json::from_str::<Value>(data)
                        && let Some(choice) = val["choices"].get(0)
                    {
                        if let Some(fr) = choice["finish_reason"].as_str() {
                            finish_reason = fr.to_string();
                        }
                        if let Some(rc) = choice["delta"]["reasoning_content"].as_str()
                            && !rc.is_empty()
                        {
                            if !in_reasoning_content {
                                in_reasoning_content = true;
                                full_content.push_str("<think>");
                                let _ = on_token.send("<think>".to_string()).await;
                            }
                            full_content.push_str(rc);
                            let _ = on_token.send(rc.to_string()).await;
                        }
                        if let Some(delta) = choice["delta"]["content"].as_str()
                            && !delta.is_empty()
                        {
                            if in_reasoning_content {
                                in_reasoning_content = false;
                                full_content.push_str("</think>");
                                let _ = on_token.send("</think>".to_string()).await;
                            }
                            full_content.push_str(delta);
                            let _ = on_token.send(delta.to_string()).await;
                        }
                    }
                }
            }

            Ok(InferenceResponse {
                model_id,
                content: full_content,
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
            let compute_backend = *self.compute_backend.lock().await;
            let bin = self.binary_path.lock().await.clone();
            let models_dir = self.models_dir.lock().await.clone();
            let cfg = self.config.lock().await;
            let discovered_models = Self::scan_models_detailed(&models_dir);
            let available_models = discovered_models.iter().map(|m| m.path.clone()).collect();
            let effective_ngl = if bin.contains("cpu") || (compute_backend == ComputeBackend::Cpu) {
                0
            } else {
                cfg.gpu_layers
            };
            let active_backend = crate::runtime::detect_active_backend(&bin, effective_ngl);
            SidecarStatus {
                running: running || healthy,
                healthy,
                compute_backend,
                active_backend,
                nvidia_gpu_detected: Self::has_nvidia_gpu(),
                binary_path: bin,
                models_dir: models_dir.to_string_lossy().to_string(),
                model_path: cfg.model_path.clone(),
                model_id: cfg.model_id.clone(),
                quantization: cfg.quantization,
                context_size: cfg.context_size,
                port: cfg.port,
                gpu_layers: cfg.gpu_layers,
                available_models,
                discovered_models,
            }
        })
    }

    fn update_config(
        &self,
        update: UpdateSidecarConfig,
    ) -> BoxFuture<'_, Result<SidecarStatus, LlmError>> {
        Box::pin(async move {
            if let Some(mode) = update.compute_backend {
                *self.compute_backend.lock().await = mode;
                *self.binary_path.lock().await = Self::resolve_binary_for(mode);
            }
            if let Some(bin) = update.binary_path
                && !bin.trim().is_empty()
                && update.compute_backend.is_none()
            {
                *self.binary_path.lock().await = bin.trim().to_string();
            }
            if let Some(dir) = update.models_dir
                && !dir.trim().is_empty()
            {
                *self.models_dir.lock().await = PathBuf::from(dir.trim());
            }
            {
                let mut cfg = self.config.lock().await;
                if let Some(path) = update.model_path
                    && !path.trim().is_empty()
                {
                    cfg.model_path = path.trim().to_string();
                }
                if let Some(id) = update.model_id
                    && !id.trim().is_empty()
                {
                    cfg.model_id = id.trim().to_string();
                }
                if let Some(q) = update.quantization {
                    cfg.quantization = q;
                }
                if let Some(ctx) = update.context_size
                    && ctx >= 512
                {
                    cfg.context_size = ctx;
                }
                if let Some(ngl) = update.gpu_layers {
                    cfg.gpu_layers = ngl;
                }
                if let Some(port) = update.port
                    && port > 0
                {
                    cfg.port = port;
                }
            }
            if update.restart {
                let _ = self.unload().await;
                self.start().await?;
            }
            Ok(self.sidecar_status().await)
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
