use serde::{Deserialize, Serialize};
use std::path::PathBuf;

use crate::{AppPaths, Result};

/// Cross-platform application configuration for NEXORA.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AppConfig {
    pub app_name: String,
    pub version: String,
    pub data_dir: PathBuf,
    pub models_dir: PathBuf,
    pub llama_server_port: u16,
    #[serde(default)]
    pub active_sidecar_variant: Option<String>,
}

impl AppConfig {
    /// Resolve default cross-platform configuration without touching disk.
    pub fn load_default() -> Result<Self> {
        let paths = AppPaths::resolve()?;
        Ok(Self::from_paths(&paths))
    }

    /// Build default configuration from resolved [`AppPaths`].
    pub fn from_paths(paths: &AppPaths) -> Self {
        let mut cfg = Self {
            app_name: "NEXORA".to_string(),
            version: env!("CARGO_PKG_VERSION").to_string(),
            data_dir: paths.data_dir.clone(),
            models_dir: paths.models_dir.clone(),
            llama_server_port: 8081,
            active_sidecar_variant: None,
        };
        cfg.apply_env_overrides();
        cfg
    }

    /// Load `config.json` from `paths.config_file`, or create it with defaults if missing.
    pub fn load_or_init(paths: &AppPaths) -> Result<Self> {
        paths.ensure_dirs()?;
        let mut cfg = if paths.config_file.exists() {
            let raw = std::fs::read_to_string(&paths.config_file)?;
            serde_json::from_str::<Self>(&raw)?
        } else {
            let default_cfg = Self::from_paths(paths);
            default_cfg.save(paths)?;
            default_cfg
        };
        cfg.apply_env_overrides();
        Ok(cfg)
    }

    /// Persist configuration to `paths.config_file`.
    pub fn save(&self, paths: &AppPaths) -> Result<()> {
        if let Some(parent) = paths.config_file.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let json = serde_json::to_string_pretty(self)?;
        std::fs::write(&paths.config_file, json)?;
        Ok(())
    }

    fn apply_env_overrides(&mut self) {
        if let Ok(port_str) = std::env::var("NEXORA_LLAMA_PORT")
            && let Ok(port) = port_str.parse::<u16>()
        {
            self.llama_server_port = port;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn load_or_init_round_trips_config() {
        let root = std::env::temp_dir().join(format!("nexora_cfg_test_{}", uuid::Uuid::new_v4()));
        let paths = AppPaths::from_roots(root.join("data"), root.join("cfg"));

        let cfg = AppConfig::load_or_init(&paths).expect("init config");
        assert!(paths.config_file.exists());
        assert_eq!(cfg.llama_server_port, 8081);

        let loaded = AppConfig::load_or_init(&paths).expect("reload config");
        assert_eq!(loaded.app_name, "NEXORA");

        let _ = std::fs::remove_dir_all(&root);
    }
}
