use crate::{BoxFuture, ComputeBackend, DiscoveredModel, LlamaServerProvider, LlmError};
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    path::Path,
    process::{Child, Command, Stdio},
    sync::Arc,
    time::Duration,
};
use tokio::sync::Mutex;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmbeddingStatus {
    pub running: bool,
    pub healthy: bool,
    pub models_dir: String,
    pub model_id: String,
    pub model_path: String,
    pub port: u16,
    pub compute_backend: ComputeBackend,
    pub active_backend: String,
    pub discovered_models: Vec<DiscoveredModel>,
}

pub trait EmbeddingProvider: Send + Sync {
    fn embed(&self, texts: &[String]) -> BoxFuture<'_, Result<Vec<Vec<f32>>, LlmError>>;
    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>>;
    fn status(&self) -> BoxFuture<'_, EmbeddingStatus>;
    fn update_models_dir(&self, models_dir: &str) -> BoxFuture<'_, ()>;
    fn configure(
        &self,
        models_dir: Option<String>,
        model_path: Option<String>,
        restart: bool,
    ) -> BoxFuture<'_, Result<EmbeddingStatus, LlmError>>;
    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>>;
}

#[derive(Debug, Deserialize)]
struct EmbeddingsApiResponse {
    data: Vec<EmbeddingDatum>,
}

#[derive(Debug, Deserialize)]
struct EmbeddingDatum {
    embedding: Vec<f32>,
}

pub struct LlamaEmbeddingSidecar {
    client: Client,
    compute_backend: ComputeBackend,
    binary_path: String,
    models_dir: Arc<Mutex<String>>,
    model_path: Arc<Mutex<String>>,
    model_id: Arc<Mutex<String>>,
    port: u16,
    child: Arc<Mutex<Option<Child>>>,
}

impl LlamaEmbeddingSidecar {
    pub fn new(compute_backend: ComputeBackend, models_dir: impl Into<String>, port: u16) -> Self {
        Self::with_model(compute_backend, models_dir, "", port)
    }

    pub fn with_model(
        compute_backend: ComputeBackend,
        models_dir: impl Into<String>,
        explicit_model_path: impl Into<String>,
        port: u16,
    ) -> Self {
        let dir = models_dir.into();
        let binary_path = LlamaServerProvider::resolve_binary_for(compute_backend);
        let explicit = explicit_model_path.into();
        let found = if !explicit.trim().is_empty() && Path::new(&explicit).is_file() {
            explicit
        } else {
            Self::find_embedding_model(&dir).unwrap_or_default()
        };
        let model_id = if found.is_empty() {
            String::new()
        } else {
            Path::new(&found)
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("qwen3-embedding-0.6b")
                .to_string()
        };
        Self {
            client: Client::builder()
                .timeout(Duration::from_secs(60))
                .build()
                .expect("reqwest client"),
            compute_backend,
            binary_path,
            models_dir: Arc::new(Mutex::new(dir)),
            model_path: Arc::new(Mutex::new(found)),
            model_id: Arc::new(Mutex::new(model_id)),
            port,
            child: Arc::new(Mutex::new(None)),
        }
    }

    pub fn find_embedding_model(models_dir: &str) -> Option<String> {
        let models = LlamaServerProvider::scan_models(Path::new(models_dir));
        models.into_iter().find(|p| {
            let l = p.to_ascii_lowercase();
            l.contains("qwen3-embedding") || l.contains("embed")
        })
    }

    async fn health_ok(&self) -> bool {
        let url = format!("http://127.0.0.1:{}/health", self.port);
        match self.client.get(url).send().await {
            Ok(r) => r.status().is_success(),
            Err(_) => false,
        }
    }

    async fn start_internal(&self) -> Result<(), LlmError> {
        if self.health_ok().await {
            return Ok(());
        }
        let dir = self.models_dir.lock().await.clone();
        let mut path = self.model_path.lock().await.clone();
        if (path.is_empty() || !Path::new(&path).is_file())
            && let Some(found) = Self::find_embedding_model(&dir)
        {
            let derived = Path::new(&found)
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("qwen3-embedding-0.6b")
                .to_string();
            *self.model_path.lock().await = found.clone();
            *self.model_id.lock().await = derived;
            path = found;
        }
        if path.is_empty() || !Path::new(&path).is_file() {
            return Err(LlmError::Unavailable(format!(
                "no embedding GGUF model found in '{dir}'"
            )));
        }
        let mut guard = self.child.lock().await;
        if let Some(c) = guard.as_mut()
            && matches!(c.try_wait(), Ok(None))
        {
            return Ok(());
        }
        let ngl = if LlamaServerProvider::has_nvidia_gpu()
            && self.compute_backend != ComputeBackend::Cpu
        {
            "-1"
        } else {
            "0"
        };
        let resolved = LlamaServerProvider::resolve_binary_for(self.compute_backend);
        let bin = if Path::new(&resolved).is_file() {
            resolved
        } else if Path::new(&self.binary_path).is_file() {
            self.binary_path.clone()
        } else {
            resolved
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
        cmd.arg("--embeddings")
            .arg("-m")
            .arg(&path)
            .arg("--host")
            .arg("127.0.0.1")
            .arg("--port")
            .arg(self.port.to_string())
            .arg("-c")
            .arg("2048")
            .arg("-ngl")
            .arg(ngl)
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(windows)]
        cmd.creation_flags(0x0800_0000);

        let spawned = cmd.spawn().map_err(|e| {
            LlmError::Unavailable(format!(
                "failed to launch embedding sidecar '{}': {e}",
                self.binary_path
            ))
        })?;
        *guard = Some(spawned);
        Ok(())
    }
}

impl EmbeddingProvider for LlamaEmbeddingSidecar {
    fn embed(&self, texts: &[String]) -> BoxFuture<'_, Result<Vec<Vec<f32>>, LlmError>> {
        let texts = texts.to_vec();
        Box::pin(async move {
            if texts.is_empty() {
                return Ok(Vec::new());
            }
            if !self.health_ok().await {
                return Err(LlmError::Unavailable(
                    "embedding sidecar is not healthy".into(),
                ));
            }
            let model_id = self.model_id.lock().await.clone();
            let url = format!("http://127.0.0.1:{}/v1/embeddings", self.port);
            let resp = self
                .client
                .post(url)
                .json(&json!({
                    "model": model_id,
                    "input": texts,
                }))
                .send()
                .await?;
            if !resp.status().is_success() {
                return Err(LlmError::Unavailable(format!(
                    "embedding sidecar returned {}",
                    resp.status()
                )));
            }
            let parsed: EmbeddingsApiResponse = resp.json().await?;
            Ok(parsed.data.into_iter().map(|d| d.embedding).collect())
        })
    }

    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(self.start_internal())
    }

    fn status(&self) -> BoxFuture<'_, EmbeddingStatus> {
        Box::pin(async move {
            let healthy = self.health_ok().await;
            let running = {
                let mut guard = self.child.lock().await;
                match guard.as_mut() {
                    Some(c) => matches!(c.try_wait(), Ok(None)),
                    None => false,
                }
            } || healthy;
            let dir = self.models_dir.lock().await.clone();
            let discovered_models = LlamaServerProvider::scan_models_detailed(Path::new(&dir));
            let bin = LlamaServerProvider::resolve_binary_for(self.compute_backend);
            let ngl = if LlamaServerProvider::has_nvidia_gpu()
                && self.compute_backend != ComputeBackend::Cpu
            {
                -1
            } else {
                0
            };
            let active_backend = crate::runtime::detect_active_backend(&bin, ngl);
            EmbeddingStatus {
                running,
                healthy,
                models_dir: dir,
                model_id: self.model_id.lock().await.clone(),
                model_path: self.model_path.lock().await.clone(),
                port: self.port,
                compute_backend: self.compute_backend,
                active_backend,
                discovered_models,
            }
        })
    }

    fn update_models_dir(&self, models_dir: &str) -> BoxFuture<'_, ()> {
        let dir = models_dir.to_string();
        Box::pin(async move {
            *self.models_dir.lock().await = dir.clone();
            let current_path = self.model_path.lock().await.clone();
            if !current_path.is_empty()
                && Path::new(&current_path).is_file()
                && Path::new(&current_path).starts_with(Path::new(&dir))
            {
                return;
            }
            if let Some(found) = Self::find_embedding_model(&dir) {
                if found != current_path {
                    let mut guard = self.child.lock().await;
                    if let Some(mut c) = guard.take() {
                        let _ = c.kill();
                        let _ = c.wait();
                    }
                }
                let derived = Path::new(&found)
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .unwrap_or("qwen3-embedding-0.6b")
                    .to_string();
                *self.model_path.lock().await = found;
                *self.model_id.lock().await = derived;
            } else {
                let mut guard = self.child.lock().await;
                if let Some(mut c) = guard.take() {
                    let _ = c.kill();
                    let _ = c.wait();
                }
                *self.model_path.lock().await = String::new();
                *self.model_id.lock().await = String::new();
            }
        })
    }

    fn configure(
        &self,
        models_dir: Option<String>,
        model_path: Option<String>,
        restart: bool,
    ) -> BoxFuture<'_, Result<EmbeddingStatus, LlmError>> {
        Box::pin(async move {
            let mut changed = false;
            if let Some(dir) = models_dir {
                let clean = dir.trim().to_string();
                if !clean.is_empty() {
                    *self.models_dir.lock().await = clean.clone();
                    if model_path.is_none() {
                        let current = self.model_path.lock().await.clone();
                        if current.is_empty() || !Path::new(&current).starts_with(Path::new(&clean)) {
                            if let Some(found) = Self::find_embedding_model(&clean) {
                                let derived = Path::new(&found)
                                    .file_stem()
                                    .and_then(|s| s.to_str())
                                    .unwrap_or("qwen3-embedding-0.6b")
                                    .to_string();
                                *self.model_path.lock().await = found;
                                *self.model_id.lock().await = derived;
                            } else {
                                *self.model_path.lock().await = String::new();
                                *self.model_id.lock().await = String::new();
                            }
                            changed = true;
                        }
                    }
                }
            }

            if let Some(mp) = model_path {
                let clean = mp.trim().to_string();
                if !clean.is_empty() {
                    if !Path::new(&clean).is_file() {
                        return Err(LlmError::Unavailable(format!(
                            "embedding model file not found: '{clean}'"
                        )));
                    }
                    let current = self.model_path.lock().await.clone();
                    if current != clean {
                        changed = true;
                    }
                    let derived = Path::new(&clean)
                        .file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or("qwen3-embedding-0.6b")
                        .to_string();
                    *self.model_path.lock().await = clean;
                    *self.model_id.lock().await = derived;
                }
            }

            if changed || restart {
                let mut guard = self.child.lock().await;
                if let Some(mut c) = guard.take() {
                    let _ = c.kill();
                    let _ = c.wait();
                }
            }
            if restart {
                self.start_internal().await?;
            }
            Ok(self.status().await)
        })
    }

    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async move {
            let mut guard = self.child.lock().await;
            if let Some(mut c) = guard.take() {
                let _ = c.kill();
                let _ = c.wait();
            }
            Ok(())
        })
    }
}

/// Deterministic local bag-of-words hashed embedding provider for tests and offline fallback.
#[derive(Default)]
pub struct MockEmbeddingProvider {
    pub fail: bool,
}

impl MockEmbeddingProvider {
    pub fn embed_text(text: &str) -> Vec<f32> {
        let mut vec = vec![0.0_f32; 64];
        for word in text
            .split(|c: char| !c.is_alphanumeric())
            .filter(|w| w.len() >= 2)
        {
            let lower = word.to_ascii_lowercase();
            let mut h: usize = 5381;
            for b in lower.as_bytes() {
                h = h.wrapping_mul(33).wrapping_add(*b as usize);
            }
            vec[h % 64] += 1.0;
        }
        let norm: f32 = vec.iter().map(|x| x * x).sum::<f32>().sqrt();
        if norm > 0.0 {
            for x in &mut vec {
                *x /= norm;
            }
        }
        vec
    }
}

impl EmbeddingProvider for MockEmbeddingProvider {
    fn embed(&self, texts: &[String]) -> BoxFuture<'_, Result<Vec<Vec<f32>>, LlmError>> {
        let texts = texts.to_vec();
        let fail = self.fail;
        Box::pin(async move {
            if fail {
                return Err(LlmError::Unavailable("mock embedding offline".into()));
            }
            Ok(texts.iter().map(|t| Self::embed_text(t)).collect())
        })
    }

    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }

    fn status(&self) -> BoxFuture<'_, EmbeddingStatus> {
        Box::pin(async {
            EmbeddingStatus {
                running: !self.fail,
                healthy: !self.fail,
                models_dir: "models".into(),
                model_id: "mock-qwen3-embedding-0.6b".into(),
                model_path: "mock".into(),
                port: 8082,
                compute_backend: ComputeBackend::Cpu,
                active_backend: "CPU".into(),
                discovered_models: vec![],
            }
        })
    }

    fn update_models_dir(&self, _models_dir: &str) -> BoxFuture<'_, ()> {
        Box::pin(async {})
    }

    fn configure(
        &self,
        _models_dir: Option<String>,
        _model_path: Option<String>,
        _restart: bool,
    ) -> BoxFuture<'_, Result<EmbeddingStatus, LlmError>> {
        Box::pin(async move { Ok(self.status().await) })
    }

    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>> {
        Box::pin(async { Ok(()) })
    }
}
