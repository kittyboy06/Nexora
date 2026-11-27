"""FastAPI endpoints for local GGUF model inventory, activation, and Hugging Face downloads."""

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.api.dependencies import (
    get_hf_downloader,
    get_inference_guard,
    get_local_model_service,
    get_model_profile_registry,
)
from backend.app.core.guard import InferenceGuard
from backend.app.models.local_models import (
    HuggingFaceRepoFilesResponse,
    LocalModelStatusResponse,
    ModelDownloadJob,
    ModelDownloadRequest,
    ModelListResponse,
    SetActiveModelRequest,
    SetActiveModelResponse,
    SetModelsDirectoryRequest,
    SetModelsDirectoryResponse,
)
from backend.app.models.model_profile import ModelProfileListResponse
from backend.app.services.hf_downloader import HuggingFaceDownloader
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_registry import ModelProfileRegistry

router = APIRouter(prefix="/models", tags=["Models"])


@router.get("/status", response_model=LocalModelStatusResponse, summary="Local GGUF runtime and inventory status")
async def get_models_status(
    service: LocalModelService = Depends(get_local_model_service),
) -> LocalModelStatusResponse:
    """Return embedded llama.cpp readiness, active model, directory, and installed GGUFs."""
    return await service.get_status()


@router.get("", response_model=ModelListResponse, summary="List installed local GGUF models")
async def list_local_models(
    service: LocalModelService = Depends(get_local_model_service),
) -> ModelListResponse:
    """Scan the configured models directory and return validated GGUF models."""
    models = await service.list_models()
    return ModelListResponse(models=models, count=len(models), models_dir=str(service.models_dir))


@router.get("/active", response_model=SetActiveModelResponse, summary="Get active local GGUF model")
async def get_active_model(
    service: LocalModelService = Depends(get_local_model_service),
) -> SetActiveModelResponse:
    """Return the currently active or auto-discovered local GGUF model."""
    active = await service.resolve_active_model()
    return SetActiveModelResponse(status="ok", active_model=active)


@router.post("/active", response_model=SetActiveModelResponse, summary="Set and load active local GGUF model")
async def set_active_model(
    payload: SetActiveModelRequest,
    service: LocalModelService = Depends(get_local_model_service),
    guard: InferenceGuard = Depends(get_inference_guard),
) -> SetActiveModelResponse:
    """Switch the active local GGUF model and load it into memory."""
    async with guard.acquire():
        resolved, loaded, backend = await service.activate_and_load(payload.model)
    return SetActiveModelResponse(
        status="ok",
        active_model=resolved,
        loaded=loaded,
        accel_backend=backend,
    )


@router.delete("/item", summary="Delete a local GGUF model")
async def delete_local_model(
    model: str = Query(..., min_length=1, description="Logical model name to delete"),
    service: LocalModelService = Depends(get_local_model_service),
) -> dict[str, str]:
    """Unload (if loaded) and remove a local GGUF model from the models directory."""
    deleted = await service.delete_model(model)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Model '{model}' not found.")
    return {"status": "deleted", "model": model}


@router.post("/directory", response_model=SetModelsDirectoryResponse, summary="Set local GGUF models directory")
async def set_models_directory(
    payload: SetModelsDirectoryRequest,
    service: LocalModelService = Depends(get_local_model_service),
) -> SetModelsDirectoryResponse:
    """Change the directory scanned for local GGUF models and rescan immediately."""
    new_dir, models = await service.set_models_directory(payload.models_dir)
    return SetModelsDirectoryResponse(
        status="ok",
        models_dir=str(new_dir),
        model_count=len(models),
    )


@router.get("/profiles", response_model=ModelProfileListResponse, summary="List specialist profiles and local availability")
async def list_model_profiles(
    refresh: bool = False,
    service: LocalModelService = Depends(get_local_model_service),
    registry: ModelProfileRegistry = Depends(get_model_profile_registry),
) -> ModelProfileListResponse:
    """Show configured specialist profiles and whether each target model is installed locally."""
    if refresh:
        registry.reload()
    return await registry.list_profiles(service)


@router.post("/profiles/reload", response_model=ModelProfileListResponse, summary="Reload specialist profiles from disk")
async def reload_model_profiles(
    service: LocalModelService = Depends(get_local_model_service),
    registry: ModelProfileRegistry = Depends(get_model_profile_registry),
) -> ModelProfileListResponse:
    """Reload profile definitions from disk and return updated availability."""
    registry.reload()
    return await registry.list_profiles(service)


@router.get("/hf/files", response_model=HuggingFaceRepoFilesResponse, summary="List GGUF files in a Hugging Face repo")
async def list_hf_repo_files(
    repo_id: str = Query(..., min_length=3, description="Hugging Face repository ID (owner/repo)"),
    revision: str = Query("main", min_length=1, description="Git branch, tag, or commit"),
    downloader: HuggingFaceDownloader = Depends(get_hf_downloader),
) -> HuggingFaceRepoFilesResponse:
    """Inspect a Hugging Face repository for downloadable GGUF files without downloading weights."""
    return await downloader.list_repo_gguf_files(repo_id=repo_id, revision=revision)


@router.post("/download", response_model=ModelDownloadJob, summary="Download a GGUF model from Hugging Face")
async def start_hf_download(
    payload: ModelDownloadRequest,
    downloader: HuggingFaceDownloader = Depends(get_hf_downloader),
) -> ModelDownloadJob:
    """Start a quarantine-staged, SHA-256-verified Hugging Face GGUF download."""
    return await downloader.start_download(
        repo_id=payload.repo_id,
        filename=payload.filename,
        revision=payload.revision,
    )


@router.get("/downloads", response_model=list[ModelDownloadJob], summary="List Hugging Face download jobs")
async def list_hf_downloads(
    downloader: HuggingFaceDownloader = Depends(get_hf_downloader),
) -> list[ModelDownloadJob]:
    """Return active and historical Hugging Face download jobs."""
    return downloader.list_jobs()


@router.get("/downloads/{job_id}", response_model=ModelDownloadJob, summary="Get Hugging Face download job status")
async def get_hf_download(
    job_id: str,
    downloader: HuggingFaceDownloader = Depends(get_hf_downloader),
) -> ModelDownloadJob:
    """Return progress and status for a specific download job."""
    job = downloader.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Download job '{job_id}' not found.")
    return job


@router.post("/downloads/{job_id}/cancel", response_model=ModelDownloadJob, summary="Cancel a Hugging Face download job")
async def cancel_hf_download(
    job_id: str,
    downloader: HuggingFaceDownloader = Depends(get_hf_downloader),
) -> ModelDownloadJob:
    """Cancel an in-flight Hugging Face download job and purge quarantine staging files."""
    job = await downloader.cancel_download(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Download job '{job_id}' not found.")
    return job
