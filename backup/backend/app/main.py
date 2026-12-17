"""FastAPI application entrypoint, middleware, error handlers, and router registry."""

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.app.api.routes.agent import router as agent_router
from backend.app.api.routes.conversation import router as conversation_router
from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.models import router as models_router
from backend.app.bootstrap import bootstrap_application, shutdown_application
from backend.app.cache.router import router as cache_router
from backend.app.core.config import get_settings
from backend.app.core.exceptions import NexoraException
from backend.app.desktop.router import router as desktop_router
from backend.app.mcp.router import router as mcp_router
from backend.app.memory.router import router as memory_router
from backend.app.models.common import ErrorDetail, ErrorResponse
from backend.app.rag.router import router as rag_router
from backend.app.research.router import router as research_router
from backend.app.sandbox.router import router as sandbox_router
from backend.app.scheduler.router import router as scheduler_router
from backend.app.skills.router import router as skills_router
from backend.app.tools.router import router as tools_router

logger = logging.getLogger("nexora.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage startup initialization and clean shutdown across all NEXORA subsystems."""
    settings = get_settings()
    await bootstrap_application(app, settings)
    try:
        yield
    finally:
        await shutdown_application(app, settings)


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(NexoraException)
    async def nexora_exception_handler(_: Request, exc: NexoraException):
        error_resp = ErrorResponse(
            error=ErrorDetail(code=exc.code, message=exc.message, details=exc.details)
        )
        return JSONResponse(status_code=exc.status_code, content=error_resp.model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError):
        field_errors = [
            f"{' -> '.join(str(p) for p in err.get('loc', []))}: {err.get('msg', 'Invalid value')}"
            for err in exc.errors()
        ]
        summary_msg = (
            f"Request validation failed: {'; '.join(field_errors)}"
            if field_errors
            else "Request validation failed."
        )
        error_resp = ErrorResponse(
            error=ErrorDetail(code="VALIDATION_ERROR", message=summary_msg, details=exc.errors())
        )
        return JSONResponse(status_code=422, content=error_resp.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(_: Request, exc: StarletteHTTPException):
        error_resp = ErrorResponse(
            error=ErrorDetail(code=f"HTTP_{exc.status_code}", message=str(exc.detail))
        )
        return JSONResponse(status_code=exc.status_code, content=error_resp.model_dump(mode="json"))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception):
        logger.exception("Unhandled server exception: %s", exc)
        error_resp = ErrorResponse(
            error=ErrorDetail(code="INTERNAL_SERVER_ERROR", message="An unexpected server error occurred.")
        )
        return JSONResponse(status_code=500, content=error_resp.model_dump(mode="json"))


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Local Autonomous Intelligence - Core Backend API",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    _register_exception_handlers(app)

    for router, prefix in (
        (health_router, "/api"),
        (models_router, "/api"),
        (conversation_router, "/api"),
        (agent_router, "/api"),
        (skills_router, "/api"),
        (mcp_router, "/api"),
        (tools_router, ""),
        (research_router, ""),
        (sandbox_router, ""),
        (memory_router, ""),
        (rag_router, ""),
        (cache_router, ""),
        (desktop_router, ""),
        (scheduler_router, ""),
    ):
        app.include_router(router, prefix=prefix)

    return app


app = create_app()
