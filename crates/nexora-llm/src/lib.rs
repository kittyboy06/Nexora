pub mod embeddings;
pub mod llama_server;
pub mod mock;
pub mod queue;
pub mod runtime;
pub mod types;

pub use embeddings::{EmbeddingProvider, EmbeddingStatus, LlamaEmbeddingSidecar, MockEmbeddingProvider};
pub use llama_server::LlamaServerProvider;
pub use mock::MockLlmProvider;
pub use queue::FairInferenceQueue;
pub use runtime::{
    detect_active_backend, download_runtime, ensure_embedded_runtime, is_embedded_bundled,
    resolve_runtime_dir, runtime_status, variant_binary_path, DEFAULT_LLAMA_TAG, RuntimeStatus,
};
pub use types::*;
