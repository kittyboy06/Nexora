use std::path::{Path, PathBuf};

use crate::{NexoraError, Result};

/// Cross-platform filesystem paths used by NEXORA.
#[derive(Debug, Clone)]
pub struct AppPaths {
    pub data_dir: PathBuf,
    pub config_dir: PathBuf,
    pub config_file: PathBuf,
    pub models_dir: PathBuf,
    pub binaries_dir: PathBuf,
    pub logs_dir: PathBuf,
    pub workspace_dir: PathBuf,
    pub db_path: PathBuf,
}

impl AppPaths {
    /// Resolve OS-standard application directories, honoring `NEXORA_DATA_DIR` if set.
    pub fn resolve() -> Result<Self> {
        let proj_dirs = directories::ProjectDirs::from("ai", "nexora", "Nexora")
            .ok_or_else(|| NexoraError::Config("Unable to resolve OS project directories".into()))?;

        let data_dir = match std::env::var_os("NEXORA_DATA_DIR") {
            Some(custom) if !custom.is_empty() => PathBuf::from(custom),
            _ => proj_dirs.data_local_dir().to_path_buf(),
        };

        let config_dir = match std::env::var_os("NEXORA_DATA_DIR") {
            Some(_) => data_dir.clone(),
            None => proj_dirs.config_dir().to_path_buf(),
        };

        Ok(Self::from_roots(data_dir, config_dir))
    }

    /// Construct `AppPaths` from explicit root directories (useful for isolated tests).
    pub fn from_roots(data_dir: impl AsRef<Path>, config_dir: impl AsRef<Path>) -> Self {
        let data_dir = data_dir.as_ref().to_path_buf();
        let config_dir = config_dir.as_ref().to_path_buf();

        Self {
            config_file: config_dir.join("config.json"),
            models_dir: data_dir.join("models"),
            binaries_dir: data_dir.join("binaries"),
            logs_dir: data_dir.join("logs"),
            workspace_dir: data_dir.join("workspace"),
            db_path: data_dir.join("nexora.db"),
            data_dir,
            config_dir,
        }
    }

    /// Create all required application directories if they do not exist.
    pub fn ensure_dirs(&self) -> Result<()> {
        for dir in [
            &self.data_dir,
            &self.config_dir,
            &self.models_dir,
            &self.binaries_dir,
            &self.logs_dir,
            &self.workspace_dir,
        ] {
            std::fs::create_dir_all(dir)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn from_roots_builds_expected_subpaths() {
        let paths = AppPaths::from_roots("/tmp/nexora-data", "/tmp/nexora-cfg");
        assert_eq!(paths.config_file, PathBuf::from("/tmp/nexora-cfg/config.json"));
        assert_eq!(paths.models_dir, PathBuf::from("/tmp/nexora-data/models"));
        assert_eq!(paths.binaries_dir, PathBuf::from("/tmp/nexora-data/binaries"));
        assert_eq!(paths.db_path, PathBuf::from("/tmp/nexora-data/nexora.db"));
    }
}
