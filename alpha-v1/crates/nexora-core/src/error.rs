use serde::Serialize;
use thiserror::Error;

pub type Result<T> = std::result::Result<T, NexoraError>;

/// Structured, UI-safe error payload returned over Tauri IPC.
#[derive(Debug, Clone, Serialize)]
pub struct ErrorPayload {
    pub code: &'static str,
    pub message: String,
    pub recoverable: bool,
}

#[derive(Debug, Error)]
pub enum NexoraError {
    #[error("Configuration error: {0}")]
    Config(String),

    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),

    #[error("Database error: {0}")]
    Database(#[from] rusqlite::Error),

    #[error("Serialization error: {0}")]
    Serialization(#[from] serde_json::Error),

    #[error("LLM sidecar error: {0}")]
    Llm(String),

    #[error("Checksum mismatch: expected {expected}, got {actual}")]
    ChecksumMismatch { expected: String, actual: String },

    #[error("OS permission denied ({os_setting}): {instructions}")]
    PermissionDenied {
        os_setting: String,
        instructions: String,
    },
}

impl NexoraError {
    /// Convert into a secret-scrubbed, structured payload safe for the frontend.
    pub fn to_payload(&self) -> ErrorPayload {
        let (code, recoverable) = match self {
            Self::Config(_) => ("CONFIG_ERROR", true),
            Self::Io(_) => ("IO_ERROR", true),
            Self::Database(_) => ("DATABASE_ERROR", false),
            Self::Serialization(_) => ("SERIALIZATION_ERROR", true),
            Self::Llm(_) => ("LLM_ERROR", true),
            Self::ChecksumMismatch { .. } => ("CHECKSUM_MISMATCH", true),
            Self::PermissionDenied { .. } => ("PERMISSION_DENIED", true),
        };
        ErrorPayload {
            code,
            message: crate::logging::scrub_secrets(&self.to_string()),
            recoverable,
        }
    }
}
