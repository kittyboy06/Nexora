pub mod download;
pub mod models;
pub mod sidecar;
pub mod variants;

pub use download::{DownloadProgress, download_verified};
pub use models::{LocalModelInfo, scan_gguf_models, sha256_file, verify_sha256_file};
pub use sidecar::{BackendStatus, ChatMessage, LlamaSidecarConfig, LlamaSidecarSupervisor};
pub use variants::{
    SidecarManifestEntry, SidecarVariant, available_variants_for_os, ensure_executable,
    install_sidecar_variant, resolve_sidecar_binary,
};
