use nexora_domain::DomainError;
use nexora_storage::StorageError;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum OrchestratorError {
    #[error("domain error: {0}")]
    Domain(#[from] DomainError),

    #[error("storage error: {0}")]
    Storage(#[from] StorageError),

    #[error("invalid plan: {0}")]
    InvalidPlan(String),

    #[error("embedding unavailable: {0}")]
    EmbeddingUnavailable(String),
}
