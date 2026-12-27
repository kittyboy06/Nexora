pub mod continuity;
pub mod error;
pub mod migrations;
pub mod rag;
pub mod settings;
pub mod store;
pub mod system;
pub mod user_pool;

pub use continuity::CombinedLearning;
pub use error::StorageError;
pub use nexora_domain::UserRole;
pub use rag::{RagChunkInput, RagHit, RagKindCount, RagStats};
pub use settings::PersistedModelSettings;
pub use store::SqliteStore;
pub use system::SystemStore;
pub use user_pool::UserStorePool;

use std::path::{Path, PathBuf};

fn copy_dir_recursive(src: &Path, dst: &Path) {
    let Ok(entries) = std::fs::read_dir(src) else {
        return;
    };
    let _ = std::fs::create_dir_all(dst);
    for entry in entries.flatten() {
        let src_path = entry.path();
        let dst_path = dst.join(entry.file_name());
        if src_path.is_dir() {
            copy_dir_recursive(&src_path, &dst_path);
        } else if !dst_path.exists() {
            let _ = std::fs::copy(&src_path, &dst_path);
        }
    }
}

/// Returns the canonical NEXORA data directory shared by `nexora-server` and `nexora-desktop`.
/// Honors `NEXORA_DATA_DIR`, otherwise uses `%LOCALAPPDATA%\Nexora\data` on Windows or
/// `$XDG_DATA_HOME/nexora/data` / `~/.local/share/nexora/data` on Unix.
/// On first run, seeds from `./data/system.db` if present in the current working directory.
pub fn resolve_data_dir() -> PathBuf {
    let target = if let Ok(custom) = std::env::var("NEXORA_DATA_DIR")
        && !custom.trim().is_empty()
    {
        PathBuf::from(custom.trim())
    } else {
        #[cfg(windows)]
        {
            std::env::var("LOCALAPPDATA")
                .map(|p| PathBuf::from(p).join("Nexora").join("data"))
                .unwrap_or_else(|_| PathBuf::from("data"))
        }
        #[cfg(not(windows))]
        {
            std::env::var("XDG_DATA_HOME")
                .map(|p| PathBuf::from(p).join("nexora").join("data"))
                .or_else(|_| {
                    std::env::var("HOME")
                        .map(|h| PathBuf::from(h).join(".local").join("share").join("nexora").join("data"))
                })
                .unwrap_or_else(|_| PathBuf::from("data"))
        }
    };

    let _ = std::fs::create_dir_all(&target);
    let target_sys = target.join("system.db");
    let cwd_data = Path::new("data");
    if !target_sys.exists() && cwd_data.join("system.db").exists() && cwd_data != target.as_path() {
        copy_dir_recursive(cwd_data, &target);
    }
    target
}
