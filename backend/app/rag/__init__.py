"""NEXORA Hybrid RAG Module."""

from backend.app.rag.chunker import (
    TextChunk,
    chunk_code,
    chunk_conversation_messages,
    chunk_markdown_or_text,
    chunk_text_auto,
    extract_document_chunks_and_text,
    stream_text_file_chunks,
)
from backend.app.rag.database import RagDatabase
from backend.app.rag.embeddings import (
    CachedEmbeddingService,
    EmbeddingProvider,
    LlamaCppEmbeddingProvider,
    LocalHybridHashEmbedder,
    create_embedding_provider,
    resolve_gguf_model_path,
)
from backend.app.rag.models import (
    RagDirectoryIngestResult,
    RagDocumentRecord,
    RagIngestDirectoryRequest,
    RagIngestFileRequest,
    RagIngestResult,
    RagIngestTextRequest,
    RagModelConfigRequest,
    RagModelConfigResponse,
    RagQueryRequest,
    RagQueryResponse,
    RagSearchHit,
    RagSourceType,
    RagStatusResponse,
)
from backend.app.rag.service import RagService

__all__ = [
    "CachedEmbeddingService",
    "EmbeddingProvider",
    "LlamaCppEmbeddingProvider",
    "LocalHybridHashEmbedder",
    "RagDatabase",
    "RagDirectoryIngestResult",
    "RagDocumentRecord",
    "RagIngestDirectoryRequest",
    "RagIngestFileRequest",
    "RagIngestResult",
    "RagIngestTextRequest",
    "RagQueryRequest",
    "RagQueryResponse",
    "RagSearchHit",
    "RagService",
    "RagSourceType",
    "RagStatusResponse",
    "TextChunk",
    "chunk_code",
    "chunk_conversation_messages",
    "chunk_markdown_or_text",
    "chunk_text_auto",
    "create_embedding_provider",
    "extract_document_chunks_and_text",
    "stream_text_file_chunks",
]
