use serde::{Deserialize, Serialize};
use std::path::PathBuf;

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
