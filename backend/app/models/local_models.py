"""Pydantic models for local GGUF model inventory, status, and Hugging Face downloads."""

from datetime import datetime, timezone
from enum import Enum
from pydantic import BaseModel, Field


class ModelItem(BaseModel):
    """Represents a validated local GGUF model discovered in the models directory."""

    name: str = Field(..., description="Logical model identifier (relative path within models directory)")
    filename: str = Field(..., description="Primary .gguf filename")
    path: str = Field(..., description="Absolute path to the primary .gguf file")
    size_bytes: int | None = Field(default=None, description="Total size in bytes across all shards")
    modified_at: str | None = Field(default=None, description="ISO timestamp of last modification")
    digest: str | None = Field(default=None, description="SHA-256 digest when recorded in metadata")
    repo_id: str | None = Field(default=None, description="Origin Hugging Face repository ID, if any")
    quantization: str | None = Field(default=None, description="Inferred quantization tag (e.g. Q4_K_M)")
    shard_count: int = Field(default=1, ge=1, description="Number of GGUF shard files for this model")
    is_active: bool = Field(default=False, description="Whether this model is currently selected as active")
    is_loaded: bool = Field(default=False, description="Whether this model is currently loaded in memory")


class ModelListResponse(BaseModel):
    """Inventory response listing all local GGUF models."""

    models: list[ModelItem] = Field(default_factory=list, description="Discovered local GGUF models")
    count: int = Field(..., description="Total discovered model count")
    models_dir: str = Field(..., description="Configured local models directory")


class LocalModelStatusResponse(BaseModel):
    """Status summary for the embedded local GGUF runtime and inventory."""

    ready: bool = Field(..., description="Whether the local GGUF inference engine is importable and ready")
    model_available: bool = Field(..., description="Whether at least one valid .gguf model is installed")
    active_model: str = Field(default="", description="Currently active or auto-discovered model identifier")
    loaded_model: str | None = Field(default=None, description="Model currently resident in memory, if loaded")
    models_dir: str = Field(..., description="Configured local models directory path")
    accel_backend: str = Field(default="cpu", description="Active compute backend (vulkan, cuda, or cpu)")
    installed_models: list[str] = Field(default_factory=list, description="Installed logical model names")
    error: str | None = Field(default=None, description="Initialization warning or error if engine unavailable")
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SetActiveModelRequest(BaseModel):
    model: str = Field(..., min_length=1, description="Local GGUF model name to activate")


class SetActiveModelResponse(BaseModel):
    status: str = "ok"
    active_model: str
    loaded: bool = False
    accel_backend: str = "cpu"


class SetModelsDirectoryRequest(BaseModel):
    models_dir: str = Field(..., min_length=1, description="Absolute or workspace-relative directory for .gguf files")


class SetModelsDirectoryResponse(BaseModel):
    status: str = "ok"
    models_dir: str
    model_count: int


class HuggingFaceFileEntry(BaseModel):
    """Describes a downloadable GGUF artifact (or split-shard group) in a Hugging Face repository."""

    filename: str = Field(..., description="Primary .gguf filename in the repository")
    size_bytes: int | None = Field(default=None, description="Total size in bytes")
    sha256: str | None = Field(default=None, description="Expected LFS SHA-256 digest of primary file")
    quantization: str | None = Field(default=None, description="Detected quantization label")
    shard_files: list[str] = Field(default_factory=list, description="All shard files if this is a split GGUF")


class HuggingFaceRepoFilesResponse(BaseModel):
    repo_id: str = Field(..., description="Hugging Face repository ID (owner/repo)")
    revision: str = Field(default="main", description="Repository branch or commit revision")
    files: list[HuggingFaceFileEntry] = Field(default_factory=list)


class ModelDownloadRequest(BaseModel):
    repo_id: str = Field(..., min_length=3, description="Hugging Face repository ID (owner/repo)")
    filename: str = Field(..., min_length=5, description="Primary .gguf filename in the repository")
    revision: str = Field(default="main", min_length=1, description="Git ref/branch/commit")


class ModelDownloadStatus(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    VERIFYING = "verifying"
    READY = "ready"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ModelDownloadJob(BaseModel):
    job_id: str
    repo_id: str
    filename: str
    revision: str = "main"
    status: ModelDownloadStatus = ModelDownloadStatus.QUEUED
    bytes_downloaded: int = 0
    total_bytes: int | None = None
    progress_percent: float = 0.0
    error_message: str | None = None
    model_name: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
