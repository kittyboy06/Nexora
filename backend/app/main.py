import logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.app.api.routes.agent import router as agent_router
from backend.app.api.routes.chat import router as chat_router
from backend.app.api.routes.conversation import router as conversation_router
from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.models import router as models_router
from backend.app.cache.router import router as cache_router
from backend.app.cache.store import CacheService
from backend.app.cache.tools import register_cache_tools
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.rag.database import RagDatabase
from backend.app.rag.router import router as rag_router
from backend.app.rag.service import RagService
from backend.app.rag.tools import register_rag_tools
from backend.app.services.airllm_service import AirLLMService
from backend.app.services.conversation_service import ConversationService
from backend.app.services.hf_downloader import HuggingFaceDownloader
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_router_service import ModelRouterService
from backend.app.skills.router import router as skills_router
from backend.app.skills.manager import SkillManager
from backend.app.skills.discovery import GitHubDiscoveryService
from backend.app.skills.composer import SkillPromptComposer
from backend.app.skills.tools import register_skill_tools
from backend.app.mcp.router import router as mcp_router
from backend.app.mcp.vault import McpVaultService
from backend.app.mcp.registry import McpServerRegistry
from backend.app.mcp.session import McpSessionPool
from backend.app.mcp.tools import register_mcp_tools
from backend.app.research.browser_tools import register_browser_tools
from backend.app.research.evidence import ResearchEvidenceStore
from backend.app.research.quarantine import QuarantineManager
from backend.app.research.router import router as research_router
from backend.app.research.service import BrowserResearchService
from backend.app.research.tools import register_research_tools
from backend.app.sandbox.bridge import GeneratedToolBridgeManager
from backend.app.sandbox.evidence import SandboxEvidenceStore
from backend.app.sandbox.registry import GeneratedToolRegistry
from backend.app.sandbox.router import router as sandbox_router
from backend.app.sandbox.runners.job_object import Win32JobObjectRunner
from backend.app.sandbox.service import SandboxOrchestrationService
from backend.app.sandbox.tools import register_sandbox_tools
from backend.app.sandbox.validator import AstSecurityValidator
from backend.app.memory.backup import MemoryBackupService
from backend.app.memory.database import MemoryDatabase
from backend.app.memory.retrieval import MemoryRetrievalEngine
from backend.app.memory.router import router as memory_router
from backend.app.memory.service import MemoryService
from backend.app.memory.store import DurableMemoryStore
from backend.app.memory.tools import register_memory_tools
from backend.app.desktop.router import router as desktop_router
from backend.app.desktop.service import DesktopService
from backend.app.desktop.extra_tools import register_desktop_extra_tools
from backend.app.desktop.tools import register_desktop_tools
from backend.app.scheduler.router import router as scheduler_router
from backend.app.scheduler.service import SchedulerService
from backend.app.scheduler.tools import register_scheduler_tools
from backend.app.agent.executor import Executor
from backend.app.agent.fleet.coordinator import FleetCoordinator
from backend.app.agent.orchestrator import AgentOrchestrator
from backend.app.agent.plan_validator import PlanValidator
from backend.app.agent.planner import Planner
from backend.app.agent.result_evaluator import ResultEvaluator
from backend.app.agent.state_manager import StateManager
from backend.app.agent.task_manager import TaskManager
from backend.app.core.config import get_settings
from backend.app.core.exceptions import NexoraException
from backend.app.core.guard import InferenceGuard
from backend.app.core.logging import setup_logging
from backend.app.core.pruner import QuarantinePruner
from backend.app.models.common import ErrorDetail, ErrorResponse
from backend.app.permissions.manager import PermissionManager
from backend.app.services.app_service import AppService
from backend.app.services.filesystem_service import FilesystemService
from backend.app.services.model_registry import ModelProfileRegistry
from backend.app.services.terminal_service import TerminalService
from backend.app.tools.code import register_code_tools
from backend.app.tools.filesystem import register_filesystem_tools
from backend.app.tools.connectors import register_connector_tools
from backend.app.tools.git import register_git_tools
from backend.app.tools.http_api import register_http_tools
from backend.app.tools.app_integrations import register_app_integration_tools
from backend.app.tools.data_docs import register_data_docs_tools
from backend.app.tools.database import register_database_tools
from backend.app.tools.ledger import ToolExecutionLedger
from backend.app.tools.media import register_media_tools
from backend.app.tools.registry import ToolRegistry
from backend.app.tools.router import router as tools_router
from backend.app.tools.system import register_system_tools
from backend.app.tools.terminal import register_terminal_tools
from backend.app.tools.windows import register_windows_tools
from backend.app.tools.workflow_tools import register_workflow_tools

logger = logging.getLogger("nexora.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan managing logger, local GGUF runtime, and concurrency guard."""
    settings = get_settings()
    setup_logging(settings)
    logger.info("Starting %s v%s in %s mode", settings.APP_NAME, settings.APP_VERSION, settings.APP_ENV)

    # Initialize inference concurrency guard
    guard = InferenceGuard(
        limit=settings.INFERENCE_CONCURRENCY_LIMIT,
        timeout=settings.INFERENCE_SEMAPHORE_TIMEOUT_SECONDS,
    )
    app.state.inference_guard = guard
    logger.info("Inference guard initialized with concurrency limit: %d", guard.limit)

    # Initialize StateManager & Run Startup Recovery Sweep
    state_manager = StateManager(settings=settings)
    recovered_count = await state_manager.recover_on_startup()
    app.state.state_manager = state_manager
    if recovered_count > 0:
        logger.warning("Startup recovery: %d unfinalized tasks marked INTERRUPTED.", recovered_count)

    local_model_service = LocalModelService(settings=settings)

    # Initialize Cache & Hybrid RAG Systems
    cache_service = CacheService(
        db_path=settings.get_cache_data_dir() / "nexora_cache.db",
        l1_max_entries=settings.CACHE_L1_MAX_ENTRIES,
        l1_max_bytes=settings.CACHE_L1_MAX_BYTES,
        l2_max_bytes=settings.CACHE_L2_MAX_BYTES,
    )
    cache_service.prune_expired()
    rag_db = RagDatabase(db_path=settings.get_rag_data_dir() / "nexora_rag.db")
    rag_service = RagService(
        database=rag_db,
        cache_service=cache_service,
        workspace_root=settings.get_workspace_dir(),
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
        chunk_size_chars=settings.RAG_CHUNK_SIZE_CHARS,
        chunk_overlap_chars=settings.RAG_CHUNK_OVERLAP_CHARS,
        auto_index_threshold_bytes=settings.RAG_AUTO_INDEX_THRESHOLD_BYTES,
        embedding_model_path=settings.RAG_EMBEDDING_MODEL,
        models_dir_provider=lambda: local_model_service.models_dir,
        settings_file=settings.get_local_model_settings_file(),
    )
    app.state.cache_service = cache_service
    app.state.rag_db = rag_db
    app.state.rag_service = rag_service

    # Initialize Phase 2 & 3 Agent Engine Components + Wave 1 Tool Ecosystem
    tools_root = settings.get_generated_tools_dir().parent
    tool_registry = ToolRegistry(overrides_file=tools_root / "tool_overrides.json")
    tool_ledger = ToolExecutionLedger(db_path=tools_root / "execution_history.db")

    fs_service = FilesystemService(
        workspace_root=settings.get_workspace_dir(),
        max_file_size_bytes=settings.MAX_FILE_SIZE_BYTES,
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
        cache_service=cache_service,
        rag_service=rag_service,
    )
    register_filesystem_tools(tool_registry, fs_service)
    register_cache_tools(tool_registry, cache_service)
    register_rag_tools(tool_registry, rag_service)
    app_service = AppService(settings=settings)
    register_windows_tools(tool_registry, app_service)
    terminal_service = TerminalService(
        settings=settings,
        workspace_root=settings.get_workspace_dir(),
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
        allow_arbitrary_commands=settings.ALLOW_ARBITRARY_COMMANDS,
    )
    register_terminal_tools(tool_registry, terminal_service)
    register_code_tools(tool_registry, settings.get_workspace_dir(), settings.ALLOW_UNRESTRICTED_FILESYSTEM)
    register_git_tools(tool_registry, settings.get_workspace_dir(), settings.ALLOW_UNRESTRICTED_FILESYSTEM)
    register_http_tools(tool_registry)
    register_system_tools(tool_registry)
    register_database_tools(tool_registry, settings.get_workspace_dir(), settings.ALLOW_UNRESTRICTED_FILESYSTEM)
    register_data_docs_tools(tool_registry, settings.get_workspace_dir(), settings.ALLOW_UNRESTRICTED_FILESYSTEM)
    register_media_tools(tool_registry, settings.get_workspace_dir(), settings.ALLOW_UNRESTRICTED_FILESYSTEM)
    register_app_integration_tools(tool_registry, settings.get_workspace_dir(), settings.ALLOW_UNRESTRICTED_FILESYSTEM)
    app.state.filesystem_service = fs_service
    app.state.app_service = app_service
    app.state.terminal_service = terminal_service
    app.state.tool_registry = tool_registry
    app.state.tool_ledger = tool_ledger

    # Initialize Phase 11 Memory and Persistence Platform
    memory_db = MemoryDatabase(db_path=settings.get_memory_data_dir() / "nexora_memory.db")
    memory_store = DurableMemoryStore(database=memory_db)
    memory_retrieval_engine = MemoryRetrievalEngine(store=memory_store, database=memory_db, rag_service=rag_service)
    memory_backup_service = MemoryBackupService(database=memory_db, backup_dir=settings.get_memory_data_dir() / "backups")
    memory_service = MemoryService(
        store=memory_store,
        retrieval_engine=memory_retrieval_engine,
        backup_service=memory_backup_service,
        database=memory_db,
        rag_service=rag_service,
    )
    register_memory_tools(tool_registry, memory_retrieval_engine, memory_store)

    app.state.memory_db = memory_db
    app.state.memory_store = memory_store
    app.state.memory_retrieval_engine = memory_retrieval_engine
    app.state.memory_backup_service = memory_backup_service
    app.state.memory_service = memory_service

    # Initialize Phase 12 Desktop Vision and Interaction Platform
    desktop_service = DesktopService(
        quarantine_dir=settings.get_desktop_quarantine_dir(),
    )
    register_desktop_tools(
        tool_registry=tool_registry,
        session_manager=desktop_service.session_manager,
        tree_inspector=desktop_service.tree_inspector,
        capture_broker=desktop_service.capture_broker,
        executor=desktop_service.executor,
        emergency_manager=desktop_service.emergency_manager,
    )
    register_desktop_extra_tools(tool_registry)
    app.state.desktop_service = desktop_service

    # Initialize Phase 7 Skills & GitHub Discovery
    skill_manager = SkillManager(settings.get_skills_data_dir())
    github_discovery = GitHubDiscoveryService(token=settings.GITHUB_TOKEN)
    skill_composer = SkillPromptComposer(manager=skill_manager)
    app.state.skill_manager = skill_manager
    app.state.github_discovery = github_discovery
    app.state.skill_composer = skill_composer
    register_skill_tools(tool_registry, skill_manager)

    airllm_service = AirLLMService(
        settings=settings,
        token_provider=lambda: (
            app.state.mcp_vault.get_secret("hf_token")
            if getattr(app.state, "mcp_vault", None) is not None
            else None
        ),
    )
    model_router_service = ModelRouterService(
        settings=settings,
        local_service=local_model_service,
        airllm_service=airllm_service,
    )
    app.state.local_model_service = local_model_service
    app.state.airllm_service = airllm_service
    app.state.model_router_service = model_router_service
    plan_validator = PlanValidator(registry=tool_registry, settings=settings)
    model_profile_registry = ModelProfileRegistry(settings)
    app.state.model_profile_registry = model_profile_registry
    planner = Planner(
        model_service=model_router_service,
        validator=plan_validator,
        registry=tool_registry,
        settings=settings,
        guard=guard,
        model_profiles=model_profile_registry,
        memory_service=memory_service,
        skill_manager=skill_manager,
        skill_composer=skill_composer,
        rag_service=rag_service,
        cache_service=cache_service,
    )
    permission_manager = PermissionManager(settings=settings)
    executor = Executor(
        registry=tool_registry,
        permissions=permission_manager,
        state_manager=state_manager,
        settings=settings,
        ledger=tool_ledger,
    )
    evaluator = ResultEvaluator(
        model_service=model_router_service,
        registry=tool_registry,
        guard=guard,
        rag_service=rag_service,
    )

    # Initialize Phase 8 Universal MCP Platform
    mcp_vault = McpVaultService(settings.get_mcp_data_dir())
    mcp_registry = McpServerRegistry(settings.get_mcp_data_dir())
    mcp_session_pool = McpSessionPool(
        registry=mcp_registry,
        vault=mcp_vault,
        idle_timeout_seconds=settings.MCP_IDLE_TIMEOUT_SECONDS,
    )
    app.state.mcp_vault = mcp_vault
    app.state.mcp_registry = mcp_registry
    app.state.mcp_session_pool = mcp_session_pool
    register_mcp_tools(tool_registry, mcp_registry)
    register_connector_tools(tool_registry, mcp_vault)

    # Initialize Hugging Face GGUF Downloader
    hf_downloader = HuggingFaceDownloader(
        settings=settings,
        models_dir_provider=lambda: local_model_service.models_dir,
        token_provider=lambda: mcp_vault.get_secret("hf_token"),
    )
    app.state.hf_downloader = hf_downloader

    # Initialize Phase 9 Browser and Internet Research Service
    research_evidence_store = ResearchEvidenceStore(settings.get_research_data_dir())
    quarantine_manager = QuarantineManager(settings.get_quarantine_data_dir())
    research_service = BrowserResearchService(
        evidence_store=research_evidence_store,
        quarantine_mgr=quarantine_manager,
        vault=mcp_vault,
        cache_service=cache_service,
        rag_service=rag_service,
        cache_ttl_seconds=settings.CACHE_WEB_TTL_SECONDS,
    )
    register_research_tools(tool_registry, research_service)
    _, interactive_browser_session = register_browser_tools(tool_registry)
    app.state.research_evidence_store = research_evidence_store
    app.state.quarantine_manager = quarantine_manager
    app.state.research_service = research_service
    app.state.interactive_browser_session = interactive_browser_session

    # Initialize Phase 10 Generated Tools and Sandbox Platform
    sandbox_validator = AstSecurityValidator()
    sandbox_runner = Win32JobObjectRunner(base_sandbox_dir=settings.get_sandbox_data_dir())
    sandbox_evidence_store = SandboxEvidenceStore(runs_dir=settings.get_sandbox_data_dir() / "runs")
    sandbox_service = SandboxOrchestrationService(
        validator=sandbox_validator,
        runner=sandbox_runner,
        evidence_store=sandbox_evidence_store,
    )
    generated_tool_registry = GeneratedToolRegistry(catalog_dir=settings.get_generated_tools_dir())
    generated_tool_bridge = GeneratedToolBridgeManager(
        generated_registry=generated_tool_registry,
        tool_registry=tool_registry,
        runner=sandbox_runner,
    )
    generated_tool_bridge.sync_all()
    register_sandbox_tools(
        tool_registry,
        sandbox_service,
        generated_registry=generated_tool_registry,
        bridge_manager=generated_tool_bridge,
    )

    app.state.sandbox_validator = sandbox_validator
    app.state.sandbox_runner = sandbox_runner
    app.state.sandbox_evidence_store = sandbox_evidence_store
    app.state.sandbox_service = sandbox_service
    app.state.generated_tool_registry = generated_tool_registry
    app.state.generated_tool_bridge = generated_tool_bridge

    fleet_coordinator = FleetCoordinator(
        tool_registry=tool_registry,
        guard=guard,
        skill_composer=skill_composer,
        rag_service=rag_service,
        cache_service=cache_service,
    )
    app.state.fleet_coordinator = fleet_coordinator
    register_workflow_tools(
        tool_registry,
        memory_store=memory_store,
        fleet_coordinator=fleet_coordinator,
    )
    orchestrator = AgentOrchestrator(
        state_manager=state_manager,
        planner=planner,
        executor=executor,
        evaluator=evaluator,
        settings=settings,
        fleet_coordinator=fleet_coordinator,
        rag_service=rag_service,
    )
    task_manager = TaskManager(
        state_manager=state_manager,
        orchestrator=orchestrator,
        permissions=permission_manager,
    )
    app.state.task_manager = task_manager
    scheduler_service = SchedulerService.create_default(task_manager=task_manager)
    register_scheduler_tools(tool_registry, scheduler_service)
    await scheduler_service.start()
    app.state.scheduler_service = scheduler_service

    # Automated Quarantine Pruner
    quarantine_dir = Path(settings.QUARANTINE_DATA_DIR)
    quarantine_pruner = QuarantinePruner(quarantine_dir=quarantine_dir)
    quarantine_pruner.prune()
    quarantine_pruner.start_background_sweep()
    app.state.quarantine_pruner = quarantine_pruner

    # Phase 15 Chat-First Conversation Service
    from backend.app.desktop.autonomy import AutonomousSessionController
    from backend.app.mcp.onboarding import McpOnboardingService
    from backend.app.skills.importer import SkillImporterService

    autonomy_controller = AutonomousSessionController(desktop_service=desktop_service)
    app.state.autonomy_controller = autonomy_controller
    skill_importer = SkillImporterService(manager=skill_manager)
    mcp_onboarding = McpOnboardingService(registry=mcp_registry, vault=mcp_vault)

    intent_classifier = IntentClassifier(
        model_service=model_router_service,
        guard=guard,
        cache_service=cache_service,
        cache_ttl_seconds=settings.CACHE_LLM_TTL_SECONDS,
    )
    conversation_service = ConversationService(
        settings=settings,
        model_service=model_router_service,
        guard=guard,
        intent_classifier=intent_classifier,
        task_manager=task_manager,
        skill_importer=skill_importer,
        mcp_onboarding=mcp_onboarding,
        desktop_service=desktop_service,
        autonomy_controller=autonomy_controller,
        scheduler_service=scheduler_service,
        memory_service=memory_service,
        rag_service=rag_service,
        cache_service=cache_service,
    )
    app.state.conversation_service = conversation_service

    # Incrementally index existing conversations and capabilities (tools, MCP, skills) on startup
    try:
        tool_registry.attach_rag_service(rag_service)
        rag_service.sync_tools(tool_registry)
        rag_service.sync_mcp_servers(mcp_registry)
        rag_service.sync_skills(skill_manager)
        existing_convs = await conversation_service.list_conversations()
        for existing_conv in existing_convs:
            if existing_conv.messages:
                rag_service.ingest_conversation(existing_conv)
    except Exception as exc:
        logger.debug("Startup RAG capability/conversation sync skipped: %s", exc)

    logger.info("Phase 2, 3, 6, 7, 8, 14, and 15 components initialized.")

    yield

    # Clean shutdown
    logger.info("Shutting down %s...", settings.APP_NAME)
    await quarantine_pruner.stop_background_sweep()
    await interactive_browser_session.close()
    await mcp_session_pool.disconnect_all()
    await scheduler_service.stop()
    rag_service.close()
    await local_model_service.unload_model()
    await airllm_service.unload_model()
    logger.info("Application shutdown complete.")


def create_app() -> FastAPI:
    """Factory function creating and configuring the FastAPI instance."""
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Local Autonomous Intelligence - Core Backend API",
        lifespan=lifespan,
    )

    # Local CORS Configuration
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Global Exception Handlers
    @app.exception_handler(NexoraException)
    async def nexora_exception_handler(_: Request, exc: NexoraException):
        error_resp = ErrorResponse(
            error=ErrorDetail(code=exc.code, message=exc.message, details=exc.details)
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_resp.model_dump(mode="json"),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError):
        field_errors = []
        for err in exc.errors():
            loc = " -> ".join(str(p) for p in err.get("loc", []))
            msg = err.get("msg", "Invalid value")
            field_errors.append(f"{loc}: {msg}")
        summary_msg = f"Request validation failed: {'; '.join(field_errors)}" if field_errors else "Request validation failed."

        error_resp = ErrorResponse(
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message=summary_msg,
                details=exc.errors(),
            )
        )
        return JSONResponse(status_code=422, content=error_resp.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(_: Request, exc: StarletteHTTPException):
        error_resp = ErrorResponse(
            error=ErrorDetail(
                code=f"HTTP_{exc.status_code}",
                message=str(exc.detail),
            )
        )
        return JSONResponse(status_code=exc.status_code, content=error_resp.model_dump(mode="json"))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception):
        logger.exception("Unhandled server exception: %s", exc)
        error_resp = ErrorResponse(
            error=ErrorDetail(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected server error occurred.",
            )
        )
        return JSONResponse(status_code=500, content=error_resp.model_dump(mode="json"))

    # Register API Routers
    app.include_router(health_router, prefix="/api")
    app.include_router(models_router, prefix="/api")
    app.include_router(chat_router, prefix="/api")
    app.include_router(conversation_router, prefix="/api")
    app.include_router(agent_router, prefix="/api")
    app.include_router(skills_router, prefix="/api")
    app.include_router(mcp_router, prefix="/api")
    app.include_router(tools_router)
    app.include_router(research_router)
    app.include_router(sandbox_router)
    app.include_router(memory_router)
    app.include_router(rag_router)
    app.include_router(cache_router)
    app.include_router(desktop_router)
    app.include_router(scheduler_router)

    return app


app = create_app()
