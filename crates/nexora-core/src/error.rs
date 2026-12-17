use thiserror::Error;

pub type Result<T> = std::result::Result<T, NexoraError>;

#[derive(Debug, Error)]
pub enum NexoraError {
    #[error("Configuration error: {0}")]
    Config(String),

    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),

    #[error("Database error: {0}")]
    Database(#[from] rusqlite::Error),

    #[error("LLM sidecar error: {0}")]
    Llm(String),
}
