use axum::{
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};
use nexora_domain::DomainError;
use nexora_orchestrator::OrchestratorError;
use nexora_storage::StorageError;
use serde_json::json;

pub struct ApiError {
    pub status: StatusCode,
    pub message: String,
}

impl From<OrchestratorError> for ApiError {
    fn from(err: OrchestratorError) -> Self {
        match err {
            OrchestratorError::Domain(DomainError::Validation(m)) => Self {
                status: StatusCode::BAD_REQUEST,
                message: m,
            },
            OrchestratorError::Domain(e) => Self {
                status: StatusCode::CONFLICT,
                message: e.to_string(),
            },
            OrchestratorError::InvalidPlan(m) => Self {
                status: StatusCode::BAD_REQUEST,
                message: m,
            },
            OrchestratorError::EmbeddingUnavailable(m) => Self {
                status: StatusCode::SERVICE_UNAVAILABLE,
                message: m,
            },
            OrchestratorError::Storage(StorageError::NotFound(m)) => Self {
                status: StatusCode::NOT_FOUND,
                message: m,
            },
            OrchestratorError::Storage(StorageError::VersionConflict { .. }) => Self {
                status: StatusCode::CONFLICT,
                message: err.to_string(),
            },
            OrchestratorError::Storage(StorageError::CorruptData(m)) => Self {
                status: StatusCode::FORBIDDEN,
                message: m,
            },
            OrchestratorError::Storage(e) => Self {
                status: StatusCode::INTERNAL_SERVER_ERROR,
                message: e.to_string(),
            },
        }
    }
}

impl From<StorageError> for ApiError {
    fn from(err: StorageError) -> Self {
        match err {
            StorageError::NotFound(m) => Self {
                status: StatusCode::NOT_FOUND,
                message: m,
            },
            StorageError::VersionConflict { .. } => Self {
                status: StatusCode::CONFLICT,
                message: err.to_string(),
            },
            StorageError::CorruptData(m) => Self {
                status: StatusCode::FORBIDDEN,
                message: m,
            },
            StorageError::InvalidData(m) => Self {
                status: StatusCode::BAD_REQUEST,
                message: m,
            },
            e => Self {
                status: StatusCode::INTERNAL_SERVER_ERROR,
                message: e.to_string(),
            },
        }
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.status, Json(json!({ "error": self.message }))).into_response()
    }
}
