use serde::{Deserialize, Serialize};
use std::path::PathBuf;

/// Cross-platform application configuration for NEXORA.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AppConfig {
    pub app_name: String,
    pub version: String,
    pub data_dir: PathBuf,
    pub models_dir: PathBuf,
    pub llama_server_port: u16,
}

impl AppConfig {
    /// Resolve default cross-platform data and model directories.
    pub fn load_default() -> crate::Result<Self> {
        let proj_dirs = directories::ProjectDirs::from("ai", "nexora", "Nexora")
            .ok_or_else(|| crate::NexoraError::Config("Unable to resolve OS project directories".into()))?;

        let data_dir = proj_dirs.data_local_dir().to_path_buf();
        let models_dir = data_dir.join("models");

        Ok(Self {
            app_name: "NEXORA".to_string(),
            version: env!("CARGO_PKG_VERSION").to_string(),
            data_dir,
            models_dir,
            llama_server_port: 8081,
        })
    }
}
