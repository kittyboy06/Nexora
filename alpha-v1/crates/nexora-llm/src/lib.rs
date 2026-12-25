pub mod download;
pub mod gguf;
pub mod hf;
pub mod models;
pub mod router;
pub mod sidecar;
pub mod variants;
pub mod voice;

pub use download::{DownloadProgress, download_verified};
pub use gguf::{GgufMetadata, read_gguf_metadata};
pub use hf::{HfModelSummary, hf_resolve_url, search_hf_gguf};
pub use models::{LocalModelInfo, scan_gguf_models, sha256_file, verify_sha256_file};
pub use router::{ModelProfile, ModelRouter};
pub use sidecar::{
    BackendStatus, ChatMessage, ComputeStrategy, LlamaSidecarConfig, LlamaSidecarSupervisor,
    probe_vram_mb, select_compute_strategy,
};
pub use variants::{
    SidecarManifestEntry, SidecarVariant, available_variants_for_os, ensure_executable,
    ensure_sidecar_installed, install_sidecar_variant, resolve_sidecar_binary,
};
pub use voice::{
    VoiceStatus, resolve_voice_status, synthesize_wav_offline, transcribe_wav_offline,
    validate_wav_header,
};
