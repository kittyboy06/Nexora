"""Modular application bootstrap and shutdown orchestration for NEXORA."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import FastAPI

from backend.app.agent.executor import Executor
from backend.app.agent.fleet.coordinator import FleetCoordinator
from backend.app.agent.orchestrator import AgentOrchestrator
from backend.app.agent.plan_validator import PlanValidator
from backend.app.agent.planner import Planner
from backend.app.agent.result_evaluator import ResultEvaluator
from backend.app.agent.state_manager import StateManager
from backend.app.agent.task_manager import TaskManager
from backend.app.cache.store import CacheService
from backend.app.cache.tools import register_cache_tools
from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.core.config import Settings
from backend.app.core.guard import InferenceGuard
from backend.app.core.http_client import close_shared_async_client
from backend.app.core.logging import setup_logging
from backend.app.core.pruner import QuarantinePruner
from backend.app.desktop.autonomy import AutonomousSessionController
from backend.app.desktop.extra_tools import register_desktop_extra_tools
from backend.app.desktop.service import DesktopService
from backend.app.desktop.tools import register_desktop_tools
from backend.app.mcp.onboarding import McpOnboardingService
from backend.app.mcp.registry import McpServerRegistry
from backend.app.mcp.session import McpSessionPool
from backend.app.mcp.tools import register_mcp_tools
from backend.app.mcp.vault import McpVaultService
from backend.app.memory.backup import MemoryBackupService
from backend.app.memory.database import MemoryDatabase
from backend.app.memory.retrieval import MemoryRetrievalEngine
from backend.app.memory.service import MemoryService
from backend.app.memory.store import DurableMemoryStore
from backend.app.memory.tools import register_memory_tools
from backend.app.permissions.manager import PermissionManager
from backend.app.rag.database import RagDatabase
from backend.app.rag.service import RagService
from backend.app.rag.tools import register_rag_tools
from backend.app.research.browser_tools import register_browser_tools
from backend.app.research.evidence import ResearchEvidenceStore
from backend.app.research.quarantine import QuarantineManager
from backend.app.research.service import BrowserResearchService
from backend.app.research.tools import register_research_tools
from backend.app.sandbox.bridge import GeneratedToolBridgeManager
from backend.app.sandbox.evidence import SandboxEvidenceStore
from backend.app.sandbox.registry import GeneratedToolRegistry
from backend.app.sandbox.runners.job_object import Win32JobObjectRunner
from backend.app.sandbox.service import SandboxOrchestrationService
from backend.app.sandbox.tools import register_sandbox_tools
from backend.app.sandbox.validator import AstSecurityValidator
from backend.app.scheduler.service import SchedulerService
from backend.app.scheduler.tools import register_scheduler_tools
from backend.app.services.airllm_service import AirLLMService
from backend.app.services.app_service import AppService
from backend.app.services.conversation_service import ConversationService
from backend.app.services.filesystem_service import FilesystemService
from backend.app.services.hf_downloader import HuggingFaceDownloader
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_registry import ModelProfileRegistry
from backend.app.services.model_router_service import ModelRouterService
from backend.app.services.terminal_service import TerminalService
from backend.app.skills.composer import SkillPromptComposer
from backend.app.skills.discovery import GitHubDiscoveryService
from backend.app.skills.importer import SkillImporterService
from backend.app.skills.manager import SkillManager
from backend.app.skills.tools import register_skill_tools
from backend.app.tools.app_integrations import register_app_integration_tools
from backend.app.tools.code import register_code_tools
from backend.app.tools.connectors import register_connector_tools
from backend.app.tools.data_docs import register_data_docs_tools
from backend.app.tools.database import register_database_tools
from backend.app.tools.filesystem import register_filesystem_tools
from backend.app.tools.git import register_git_tools
from backend.app.tools.http_api import register_http_tools
from backend.app.tools.ledger import ToolExecutionLedger
from backend.app.tools.media import register_media_tools
from backend.app.tools.registry import ToolRegistry
from backend.app.tools.system import register_system_tools
from backend.app.tools.terminal import register_terminal_tools
from backend.app.tools.windows import register_windows_tools
from backend.app.tools.workflow_tools import register_workflow_tools

logger = logging.getLogger("nexora.bootstrap")


def _hf_token_from_state(state: Any) -> str | None:
    vault = getattr(state, "mcp_vault", None)
    return vault.get_secret("hf_token") if vault is not None else None


async def bootstrap_models_and_storage(app: FastAPI, settings: Settings) -> None:
    """Initialize inference concurrency guard, state recovery, cache/RAG DBs, and model runtimes."""
    guard = InferenceGuard(
        limit=settings.INFERENCE_CONCURRENCY_LIMIT,
        timeout=settings.INFERENCE_SEMAPHORE_TIMEOUT_SECONDS,
    )
    app.state.inference_guard = guard
    logger.info("Inference guard initialized with concurrency limit: %d", guard.limit)

    state_manager = StateManager(settings=settings)
    recovered_count = await state_manager.recover_on_startup()
    app.state.state_manager = state_manager
    if recovered_count > 0:
        logger.warning("Startup recovery: %d unfinalized tasks marked INTERRUPTED.", recovered_count)

    local_model_service = LocalModelService(settings=settings)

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

    airllm_service = AirLLMService(
        settings=settings,
        token_provider=lambda: _hf_token_from_state(app.state),
    )
    model_router_service = ModelRouterService(
        settings=settings,
        local_service=local_model_service,
        airllm_service=airllm_service,
    )
    hf_downloader = HuggingFaceDownloader(
        settings=settings,
        models_dir_provider=lambda: local_model_service.models_dir,
        token_provider=lambda: _hf_token_from_state(app.state),
    )

    app.state.cache_service = cache_service
    app.state.rag_db = rag_db
    app.state.rag_service = rag_service
    app.state.local_model_service = local_model_service
    app.state.airllm_service = airllm_service
    app.state.model_router_service = model_router_service
    app.state.model_profile_registry = ModelProfileRegistry(settings)
    app.state.hf_downloader = hf_downloader


def build_base_tool_registry(app: FastAPI, settings: Settings) -> ToolRegistry:
    """Create a baseline ToolRegistry for filesystem, terminal, and Windows tools."""
    state = app.state
    tools_root = settings.get_generated_tools_dir().parent
    tool_registry = ToolRegistry(overrides_file=tools_root / "tool_overrides.json")
    tool_ledger = ToolExecutionLedger(db_path=tools_root / "execution_history.db")

    cache_service = getattr(state, "cache_service", None)
    rag_service = getattr(state, "rag_service", None)

    fs_service = FilesystemService(
        workspace_root=settings.get_workspace_dir(),
        max_file_size_bytes=settings.MAX_FILE_SIZE_BYTES,
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
        cache_service=cache_service,
        rag_service=rag_service,
    )
    register_filesystem_tools(tool_registry, fs_service)
    if cache_service is not None:
        register_cache_tools(tool_registry, cache_service)
    if rag_service is not None:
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

    ws_dir = settings.get_workspace_dir()
    unrestricted = settings.ALLOW_UNRESTRICTED_FILESYSTEM
    register_code_tools(tool_registry, ws_dir, unrestricted)
    register_git_tools(tool_registry, ws_dir, unrestricted)
    register_http_tools(tool_registry)
    register_system_tools(tool_registry)
    register_database_tools(tool_registry, ws_dir, unrestricted)
    register_data_docs_tools(tool_registry, ws_dir, unrestricted)
    register_media_tools(tool_registry, ws_dir, unrestricted)
    register_app_integration_tools(tool_registry, ws_dir, unrestricted)

    state.filesystem_service = fs_service
    state.app_service = app_service
    state.terminal_service = terminal_service
    state.tool_registry = tool_registry
    state.tool_ledger = tool_ledger
    return tool_registry


def bootstrap_tools_and_platforms(app: FastAPI, settings: Settings) -> None:
    """Initialize tools, Memory, Desktop Vision, Skills, MCP, Research, Sandbox, and Fleet."""
    state = app.state
    cache_service = state.cache_service
    rag_service = state.rag_service
    guard = state.inference_guard

    tool_registry = build_base_tool_registry(app, settings)

    memory_db = MemoryDatabase(db_path=settings.get_memory_data_dir() / "nexora_memory.db")
    memory_store = DurableMemoryStore(database=memory_db)
    memory_retrieval_engine = MemoryRetrievalEngine(
        store=memory_store, database=memory_db, rag_service=rag_service
    )
    memory_backup_service = MemoryBackupService(
        database=memory_db, backup_dir=settings.get_memory_data_dir() / "backups"
    )
    memory_service = MemoryService(
        store=memory_store,
        retrieval_engine=memory_retrieval_engine,
        backup_service=memory_backup_service,
        database=memory_db,
        rag_service=rag_service,
    )
    register_memory_tools(
        tool_registry, memory_retrieval_engine, memory_store, memory_service=memory_service
    )
    state.memory_db = memory_db
    state.memory_store = memory_store
    state.memory_retrieval_engine = memory_retrieval_engine
    state.memory_backup_service = memory_backup_service
    state.memory_service = memory_service

    desktop_service = DesktopService(quarantine_dir=settings.get_desktop_quarantine_dir())
    register_desktop_tools(
        tool_registry=tool_registry,
        session_manager=desktop_service.session_manager,
        tree_inspector=desktop_service.tree_inspector,
        capture_broker=desktop_service.capture_broker,
        executor=desktop_service.executor,
        emergency_manager=desktop_service.emergency_manager,
    )
    register_desktop_extra_tools(tool_registry)
    autonomy_controller = AutonomousSessionController(desktop_service=desktop_service)
    state.desktop_service = desktop_service
    state.autonomy_controller = autonomy_controller
    state.desktop_autonomy = autonomy_controller

    skill_manager = SkillManager(settings.get_skills_data_dir())
    github_discovery = GitHubDiscoveryService(token=settings.GITHUB_TOKEN)
    skill_composer = SkillPromptComposer(manager=skill_manager)
    register_skill_tools(tool_registry, skill_manager)
    state.skill_manager = skill_manager
    state.github_discovery = github_discovery
    state.skill_composer = skill_composer

    mcp_vault = McpVaultService(settings.get_mcp_data_dir())
    mcp_registry = McpServerRegistry(settings.get_mcp_data_dir())
    mcp_session_pool = McpSessionPool(
        registry=mcp_registry,
        vault=mcp_vault,
        idle_timeout_seconds=settings.MCP_IDLE_TIMEOUT_SECONDS,
    )
    register_mcp_tools(tool_registry, mcp_registry)
    register_connector_tools(tool_registry, mcp_vault)
    state.mcp_vault = mcp_vault
    state.mcp_registry = mcp_registry
    state.mcp_session_pool = mcp_session_pool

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
    state.research_evidence_store = research_evidence_store
    state.quarantine_manager = quarantine_manager
    state.research_service = research_service
    state.interactive_browser_session = interactive_browser_session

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
    state.sandbox_validator = sandbox_validator
    state.sandbox_runner = sandbox_runner
    state.sandbox_evidence_store = sandbox_evidence_store
    state.sandbox_service = sandbox_service
    state.generated_tool_registry = generated_tool_registry
    state.generated_tool_bridge = generated_tool_bridge

    fleet_coordinator = FleetCoordinator(
        tool_registry=tool_registry,
        guard=guard,
        skill_composer=skill_composer,
        rag_service=rag_service,
        cache_service=cache_service,
        model_service=state.model_router_service,
    )
    state.fleet_coordinator = fleet_coordinator
    register_workflow_tools(
        tool_registry,
        memory_store=memory_store,
        fleet_coordinator=fleet_coordinator,
        memory_service=memory_service,
    )


def build_task_manager_from_state(app: FastAPI, settings: Settings) -> TaskManager:
    """Assemble TaskManager from initialized `app.state` (used in startup & lazy DI fallback)."""
    state = app.state
    tool_registry = getattr(state, "tool_registry", None) or build_base_tool_registry(app, settings)
    state_manager = getattr(state, "state_manager", None)
    if state_manager is None:
        state_manager = StateManager(settings=settings)
        state.state_manager = state_manager

    model_router_service = getattr(state, "model_router_service", None)
    guard = getattr(state, "inference_guard", None)
    if guard is None:
        guard = InferenceGuard(
            limit=settings.INFERENCE_CONCURRENCY_LIMIT,
            timeout=settings.INFERENCE_SEMAPHORE_TIMEOUT_SECONDS,
        )
        state.inference_guard = guard

    profile_registry = getattr(state, "model_profile_registry", None)
    if profile_registry is None:
        profile_registry = ModelProfileRegistry(settings)
        state.model_profile_registry = profile_registry

    permission_manager = PermissionManager(settings=settings)
    plan_validator = PlanValidator(registry=tool_registry, settings=settings)
    planner = Planner(
        model_service=model_router_service,
        validator=plan_validator,
        registry=tool_registry,
        settings=settings,
        guard=guard,
        model_profiles=profile_registry,
        memory_service=getattr(state, "memory_service", None),
        skill_manager=getattr(state, "skill_manager", None),
        skill_composer=getattr(state, "skill_composer", None),
        rag_service=getattr(state, "rag_service", None),
        cache_service=getattr(state, "cache_service", None),
    )
    executor = Executor(
        registry=tool_registry,
        permissions=permission_manager,
        state_manager=state_manager,
        settings=settings,
        ledger=getattr(state, "tool_ledger", None),
    )
    evaluator = ResultEvaluator(
        model_service=model_router_service,
        registry=tool_registry,
        guard=guard,
        rag_service=getattr(state, "rag_service", None),
    )
    orchestrator = AgentOrchestrator(
        state_manager=state_manager,
        planner=planner,
        executor=executor,
        evaluator=evaluator,
        settings=settings,
        fleet_coordinator=getattr(state, "fleet_coordinator", None),
        rag_service=getattr(state, "rag_service", None),
    )
    task_manager = TaskManager(
        state_manager=state_manager,
        orchestrator=orchestrator,
        permissions=permission_manager,
    )
    state.task_manager = task_manager
    return task_manager


def build_conversation_service_from_state(
    app: FastAPI,
    settings: Settings,
    model_service: ModelRouterService,
    guard: InferenceGuard,
) -> ConversationService:
    """Build and cache ConversationService from initialized `app.state`."""
    state = app.state
    skill_manager = getattr(state, "skill_manager", None)
    skill_importer = SkillImporterService(manager=skill_manager) if skill_manager is not None else None

    mcp_registry = getattr(state, "mcp_registry", None)
    mcp_vault = getattr(state, "mcp_vault", None)
    mcp_onboarding = (
        McpOnboardingService(registry=mcp_registry, vault=mcp_vault)
        if mcp_registry is not None and mcp_vault is not None
        else None
    )

    classifier = IntentClassifier(
        model_service=model_service,
        guard=guard,
        cache_service=getattr(state, "cache_service", None),
        cache_ttl_seconds=settings.CACHE_LLM_TTL_SECONDS,
    )
    service = ConversationService(
        settings=settings,
        model_service=model_service,
        guard=guard,
        intent_classifier=classifier,
        task_manager=getattr(state, "task_manager", None),
        skill_importer=skill_importer,
        mcp_onboarding=mcp_onboarding,
        desktop_service=getattr(state, "desktop_service", None),
        autonomy_controller=getattr(state, "autonomy_controller", None),
        scheduler_service=getattr(state, "scheduler_service", None),
        memory_service=getattr(state, "memory_service", None),
        rag_service=getattr(state, "rag_service", None),
        cache_service=getattr(state, "cache_service", None),
    )
    state.conversation_service = service
    return service


async def bootstrap_agent_and_chat(app: FastAPI, settings: Settings) -> None:
    """Wire agent orchestration, scheduler, quarantine pruner, conversation service, and RAG sync."""
    state = app.state
    task_manager = build_task_manager_from_state(app, settings)

    scheduler_service = SchedulerService.create_default(task_manager=task_manager)
    register_scheduler_tools(state.tool_registry, scheduler_service)
    await scheduler_service.start()
    state.scheduler_service = scheduler_service

    quarantine_pruner = QuarantinePruner(quarantine_dir=settings.get_quarantine_data_dir())
    quarantine_pruner.prune()
    quarantine_pruner.start_background_sweep()
    state.quarantine_pruner = quarantine_pruner

    conversation_service = build_conversation_service_from_state(
        app, settings, state.model_router_service, state.inference_guard
    )

    try:
        rag_service = state.rag_service
        state.tool_registry.attach_rag_service(rag_service)
        existing_convs = await conversation_service.list_conversations()

        def _sync_startup_rag() -> None:
            rag_service.sync_tools(state.tool_registry)
            rag_service.sync_mcp_servers(state.mcp_registry)
            rag_service.sync_skills(state.skill_manager)
            for conv in existing_convs:
                if conv.messages:
                    rag_service.ingest_conversation(conv)

        await asyncio.to_thread(_sync_startup_rag)
    except Exception as exc:
        logger.debug("Startup RAG capability/conversation sync skipped: %s", exc)

    logger.info("All NEXORA runtime subsystems initialized.")


async def bootstrap_application(app: FastAPI, settings: Settings) -> None:
    """Initialize logging and all NEXORA backend subsystems cleanly in order."""
    setup_logging(settings)
    logger.info("Starting %s v%s in %s mode", settings.APP_NAME, settings.APP_VERSION, settings.APP_ENV)
    await bootstrap_models_and_storage(app, settings)
    bootstrap_tools_and_platforms(app, settings)
    await bootstrap_agent_and_chat(app, settings)


async def shutdown_application(app: FastAPI, settings: Settings) -> None:
    """Gracefully shut down background loops, pools, DBs, HTTP clients, and loaded models."""
    logger.info("Shutting down %s...", settings.APP_NAME)
    state = app.state
    await state.quarantine_pruner.stop_background_sweep()
    await state.interactive_browser_session.close()
    await state.mcp_session_pool.disconnect_all()
    await state.scheduler_service.stop()
    state.rag_service.close()
    await state.local_model_service.unload_model()
    await state.airllm_service.unload_model()
    await close_shared_async_client()
    logger.info("Application shutdown complete.")
