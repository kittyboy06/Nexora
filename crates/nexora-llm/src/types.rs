use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::future::Future;
use std::pin::Pin;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum LlmError {
    #[error("provider unavailable: {0}")]
    Unavailable(String),

    #[error("http error: {0}")]
    Http(#[from] reqwest::Error),

    #[error("invalid structured output: {0}")]
    InvalidOutput(String),

    #[error("process error: {0}")]
    Process(#[from] std::io::Error),
}

/// Supported GGUF quantization tiers from 10 — Model Intelligence & Local Inference.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum QuantizationTier {
    #[serde(rename = "Q4_K_M")]
    Q4KM,
    #[serde(rename = "IQ4_XS")]
    Iq4Xs,
    #[serde(rename = "UD-IQ3_XXS")]
    UdIq3Xxs,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ModelConfig {
    pub model_id: String,
    pub model_path: String,
    pub quantization: QuantizationTier,
    pub context_size: u32,
    /// CUDA-first GPU layer offload (-1 = all layers on GPU when NVIDIA CUDA is available).
    pub gpu_layers: i32,
    pub port: u16,
}

impl Default for ModelConfig {
    fn default() -> Self {
        Self {
            model_id: "qwen3-8b".to_string(),
            model_path: "models/qwen3-8b-q4_k_m.gguf".to_string(),
            quantization: QuantizationTier::Q4KM,
            context_size: 8192,
            gpu_layers: -1,
            port: 8081,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatMessage {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Clone)]
pub struct InferenceRequest {
    pub model_id: String,
    pub messages: Vec<ChatMessage>,
    pub json_schema: Option<Value>,
    pub temperature: f32,
    pub max_tokens: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InferenceResponse {
    pub model_id: String,
    pub content: String,
    pub finish_reason: String,
    pub latency_ms: u64,
}

/// Compute backend selection for llama-server.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ComputeBackend {
    Auto,
    Cuda,
    Cpu,
}

impl Default for ComputeBackend {
    fn default() -> Self {
        Self::Auto
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiscoveredModel {
    pub path: String,
    pub name: String,
    pub size_bytes: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarStatus {
    pub running: bool,
    pub healthy: bool,
    pub compute_backend: ComputeBackend,
    pub active_backend: String,
    pub nvidia_gpu_detected: bool,
    pub binary_path: String,
    pub models_dir: String,
    pub model_path: String,
    pub model_id: String,
    pub quantization: QuantizationTier,
    pub context_size: u32,
    pub port: u16,
    pub gpu_layers: i32,
    pub available_models: Vec<String>,
    pub discovered_models: Vec<DiscoveredModel>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct UpdateSidecarConfig {
    pub compute_backend: Option<ComputeBackend>,
    pub binary_path: Option<String>,
    pub models_dir: Option<String>,
    pub model_path: Option<String>,
    pub model_id: Option<String>,
    pub quantization: Option<QuantizationTier>,
    pub context_size: Option<u32>,
    pub gpu_layers: Option<i32>,
    pub port: Option<u16>,
    #[serde(default)]
    pub restart: bool,
}

pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

/// Provider-independent local inference interface.
pub trait LlmProvider: Send + Sync {
    fn health_check(&self) -> BoxFuture<'_, Result<(), LlmError>>;
    fn generate(&self, req: InferenceRequest) -> BoxFuture<'_, Result<InferenceResponse, LlmError>>;
    fn generate_stream(
        &self,
        req: InferenceRequest,
        on_token: tokio::sync::mpsc::Sender<String>,
    ) -> BoxFuture<'_, Result<InferenceResponse, LlmError>>;
    fn start_sidecar(&self) -> BoxFuture<'_, Result<(), LlmError>>;
    fn sidecar_status(&self) -> BoxFuture<'_, SidecarStatus>;
    fn update_config(
        &self,
        update: UpdateSidecarConfig,
    ) -> BoxFuture<'_, Result<SidecarStatus, LlmError>>;
    fn unload(&self) -> BoxFuture<'_, Result<(), LlmError>>;
}
