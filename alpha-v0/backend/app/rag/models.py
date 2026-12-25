"""Domain models and request/response schemas for NEXORA's Hybrid RAG system."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class RagSourceType(str, Enum):
    """Supported knowledge source types in the unified RAG index."""

    FILE = "file"
    CONVERSATION = "conversation"
    MEMORY = "memory"
    TASK = "task"
    RESEARCH = "research"
    NOTE = "note"
    TOOL = "tool"
    MCP = "mcp"
    SKILL = "skill"


class RagDocumentRecord(BaseModel):
    """Indexed document metadata stored in SQLite."""

    doc_id: str
    source_type: str
    source_id: str
    title: str
    content_hash: str
    file_mtime_ns: Optional[int] = None
    file_size_bytes: Optional[int] = None
    chunk_count: int = 0
    total_chars: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class RagSearchHit(BaseModel):
    """Ranked retrieval result from hybrid FTS5 + vector search."""

    chunk_id: str
    doc_id: str
    source_type: str
    source_id: str
    title: str
    chunk_index: int
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    section_title: str = ""
    text: str
    score: float
    bm25_rank: Optional[int] = None
    vector_rank: Optional[int] = None
    vector_score: Optional[float] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RagQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Natural language or keyword search query")
    top_k: int = Field(default=6, ge=1, le=30)
    source_types: Optional[list[str]] = Field(default=None, description="Optional filter: file, conversation, memory, task, research")
    source_ids: Optional[list[str]] = Field(default=None, description="Optional filter to specific source IDs / paths / conversation IDs")
    max_tokens: int = Field(default=1600, ge=100, le=8000)
    use_cache: bool = Field(default=True)


class RagQueryResponse(BaseModel):
    query: str
    count: int
    cache_hit: bool = False
    hits: list[RagSearchHit] = Field(default_factory=list)


class RagIngestFileRequest(BaseModel):
    path: str = Field(..., min_length=1, description="Absolute or workspace-relative file path")
    force: bool = Field(default=False, description="Force re-indexing even if file hash/mtime is unchanged")


class RagIngestDirectoryRequest(BaseModel):
    path: str = Field(default=".", description="Directory path to scan and index")
    file_glob: str = Field(default="*", description="Filename glob filter (e.g. '*.py', '*.md')")
    recursive: bool = Field(default=True)
    max_files: int = Field(default=200, ge=1, le=2000)
    force: bool = Field(default=False)


class RagIngestTextRequest(BaseModel):
    source_type: str = Field(default="note")
    source_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    force: bool = Field(default=False)


class RagIngestResult(BaseModel):
    doc_id: str
    source_type: str
    source_id: str
    title: str
    chunk_count: int = 0
    total_chars: int = 0
    skipped_unchanged: bool = False
    from_cache: bool = False


class RagDirectoryIngestResult(BaseModel):
    directory: str
    files_scanned: int = 0
    files_indexed: int = 0
    files_skipped_unchanged: int = 0
    files_failed: int = 0
    total_chunks: int = 0
    errors: list[str] = Field(default_factory=list)


class RagStatusResponse(BaseModel):
    db_path: str
    embedder_id: str
    dimension: int
    rag_model: str = ""
    is_custom_model: bool = False
    document_count: int = 0
    chunk_count: int = 0
    total_chars: int = 0
    by_source_type: dict[str, int] = Field(default_factory=dict)


class RagModelConfigRequest(BaseModel):
    model: str = Field(
        default="",
        description="Optional GGUF embedding model name in models_dir or file path. Empty or 'builtin' uses the zero-download LocalHybridHashEmbedder.",
    )
    reembed_existing: bool = Field(
        default=True,
        description="Re-embed existing RAG chunks when switching embedding dimensions/models.",
    )


class RagModelConfigResponse(BaseModel):
    status: str = "ok"
    model: str = ""
    embedder_id: str
    dimension: int
    is_custom_model: bool = False
    reembedded_chunks: int = 0
    available_models: list[str] = Field(default_factory=list)
