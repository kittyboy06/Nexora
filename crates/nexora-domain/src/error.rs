use thiserror::Error;

/// Errors raised when domain invariants or state transitions are violated.
#[derive(Debug, Error, Clone, PartialEq, Eq)]
pub enum DomainError {
    #[error("invalid objective state transition from {from} to {to}")]
    InvalidObjectiveTransition { from: String, to: String },

    #[error("invalid step state transition from {from} to {to}")]
    InvalidStepTransition { from: String, to: String },

    #[error("validation error: {0}")]
    Validation(String),

    #[error("invalid identifier: {0}")]
    InvalidId(String),
}
