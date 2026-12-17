import asyncio

from fastapi import APIRouter, Depends, Query
from backend.app.api.dependencies import get_app_settings
from backend.app.core.config import Settings
from backend.app.core.logging import get_recent_logs
from backend.app.core.security_scrubber import scrub_secrets
from backend.app.models.health import HealthCheckResponse

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("", response_model=HealthCheckResponse, summary="Backend health check")
async def health_check(settings: Settings = Depends(get_app_settings)) -> HealthCheckResponse:
    """
    Returns operational health of the FastAPI backend.
    This check succeeds independently of whether any local GGUF model is installed.
    """
    return HealthCheckResponse(
        status="ok",
        app_name=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
    )


def _read_log_tail(log_file, limit: int) -> list[str]:
    if not log_file.exists():
        return []
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            return [ln.rstrip("\r\n") for ln in f.readlines()[-limit:]]
    except OSError:
        return []


@router.get("/logs", summary="Get recent sanitized backend logs")
async def get_backend_logs(
    limit: int = Query(default=200, ge=1, le=500),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, object]:
    """Return recent secret-scrubbed backend log lines for the in-app Settings log viewer."""
    log_file = settings.get_log_file_path()
    lines = get_recent_logs(limit=limit)
    if not lines:
        lines = await asyncio.to_thread(_read_log_tail, log_file, limit)
    scrubbed = [scrub_secrets(ln) for ln in lines]
    return {
        "log_file": str(log_file),
        "count": len(scrubbed),
        "lines": scrubbed,
    }
