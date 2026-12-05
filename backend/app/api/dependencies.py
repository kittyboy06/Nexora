from functools import lru_cache
from fastapi import Depends, Request

from backend.app.agent.executor import Executor
from backend.app.agent.orchestrator import AgentOrchestrator
from backend.app.agent.plan_validator import PlanValidator
from backend.app.agent.planner import Planner
from backend.app.agent.result_evaluator import ResultEvaluator
from backend.app.agent.state_manager import StateManager
from backend.app.agent.task_manager import TaskManager
from backend.app.core.config import Settings, get_settings
from backend.app.core.guard import InferenceGuard
from backend.app.mcp.vault import McpVaultService
from backend.app.permissions.manager import PermissionManager
from backend.app.services.app_service import AppService
from backend.app.services.filesystem_service import FilesystemService
from backend.app.services.hf_downloader import HuggingFaceDownloader
from backend.app.services.airllm_service import AirLLMService
from backend.app.services.local_model_service import LocalModelService
from backend.app.services.model_router_service import ModelRouterService
from backend.app.services.model_registry import ModelProfileRegistry
from backend.app.services.terminal_service import TerminalService
from backend.app.tools.filesystem import register_filesystem_tools
from backend.app.tools.registry import ToolRegistry
from backend.app.tools.terminal import register_terminal_tools
from backend.app.tools.windows import register_windows_tools


def get_app_settings() -> Settings:
    """Dependency provider for cached application settings."""
    return get_settings()


def get_filesystem_service(
    settings: Settings = Depends(get_app_settings),
) -> FilesystemService:
    """Dependency provider for FilesystemService."""
    return FilesystemService(
        workspace_root=settings.get_workspace_dir(),
        max_file_size_bytes=settings.MAX_FILE_SIZE_BYTES,
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
    )


def get_app_service(
    settings: Settings = Depends(get_app_settings),
) -> AppService:
    """Dependency provider for AppService."""
    return AppService(settings=settings)


def get_terminal_service(
    settings: Settings = Depends(get_app_settings),
) -> TerminalService:
    """Dependency provider for TerminalService."""
    return TerminalService(
        settings=settings,
        workspace_root=settings.get_workspace_dir(),
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
    )


def get_inference_guard(request: Request) -> InferenceGuard:
    """Dependency provider for the inference concurrency guard."""
    guard: InferenceGuard = getattr(request.app.state, "inference_guard", None)
    if guard is None:
        raise RuntimeError("InferenceGuard has not been initialized in lifespan.")
    return guard


def get_local_model_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> LocalModelService:
    """Dependency provider for LocalModelService instance."""
    service: LocalModelService = getattr(request.app.state, "local_model_service", None)
    if service is None:
        service = LocalModelService(settings=settings)
        request.app.state.local_model_service = service
    return service


def get_airllm_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> AirLLMService:
    """Dependency provider for optional AirLLMService instance."""
    service: AirLLMService = getattr(request.app.state, "airllm_service", None)
    if service is None:
        vault = getattr(request.app.state, "mcp_vault", None) or McpVaultService(settings.get_mcp_data_dir())
        service = AirLLMService(
            settings=settings,
            token_provider=lambda: vault.get_secret("hf_token"),
        )
        request.app.state.airllm_service = service
    return service


def get_model_router_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    local_service: LocalModelService = Depends(get_local_model_service),
    airllm_service: AirLLMService = Depends(get_airllm_service),
) -> ModelRouterService:
    """Dependency provider for unified ModelRouterService (GGUF + AirLLM)."""
    router_service: ModelRouterService = getattr(request.app.state, "model_router_service", None)
    if router_service is None:
        router_service = ModelRouterService(
            settings=settings,
            local_service=local_service,
            airllm_service=airllm_service,
        )
        request.app.state.model_router_service = router_service
    return router_service


def get_hf_downloader(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    model_service: LocalModelService = Depends(get_local_model_service),
) -> HuggingFaceDownloader:
    """Dependency provider for HuggingFaceDownloader instance."""
    downloader: HuggingFaceDownloader = getattr(request.app.state, "hf_downloader", None)
    if downloader is None:
        vault = getattr(request.app.state, "mcp_vault", None) or McpVaultService(settings.get_mcp_data_dir())
        downloader = HuggingFaceDownloader(
            settings=settings,
            models_dir_provider=lambda: model_service.models_dir,
            token_provider=lambda: vault.get_secret("hf_token"),
        )
        request.app.state.hf_downloader = downloader
    return downloader


@lru_cache
def get_tool_registry() -> ToolRegistry:
    """Singleton ToolRegistry populated with Phase 2 mock tools and Phase 3 real tools."""
    settings = get_settings()
    registry = ToolRegistry()
    fs_service = FilesystemService(
        workspace_root=settings.get_workspace_dir(),
        max_file_size_bytes=settings.MAX_FILE_SIZE_BYTES,
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
    )
    register_filesystem_tools(registry, fs_service)
    app_service = AppService(settings=settings)
    register_windows_tools(registry, app_service)
    terminal_service = TerminalService(
        settings=settings,
        workspace_root=settings.get_workspace_dir(),
        allow_unrestricted_paths=settings.ALLOW_UNRESTRICTED_FILESYSTEM,
    )
    register_terminal_tools(registry, terminal_service)
    return registry


def get_state_manager(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> StateManager:
    """Dependency provider for application StateManager."""
    sm: StateManager = getattr(request.app.state, "state_manager", None)
    if sm is None:
        sm = StateManager(settings=settings)
        request.app.state.state_manager = sm
    return sm


def get_permission_manager(
    settings: Settings = Depends(get_app_settings),
) -> PermissionManager:
    """Dependency provider for PermissionManager."""
    return PermissionManager(settings=settings)


def get_plan_validator(
    registry: ToolRegistry = Depends(get_tool_registry),
    settings: Settings = Depends(get_app_settings),
) -> PlanValidator:
    """Dependency provider for PlanValidator."""
    return PlanValidator(registry=registry, settings=settings)


_model_profile_registry: ModelProfileRegistry | None = None


def get_model_profile_registry(
    settings: Settings = Depends(get_app_settings),
) -> ModelProfileRegistry:
    """Dependency provider for ModelProfileRegistry."""
    global _model_profile_registry
    if _model_profile_registry is None or _model_profile_registry.settings.MODEL_PROFILES_FILE != settings.MODEL_PROFILES_FILE:
        _model_profile_registry = ModelProfileRegistry(settings)
    return _model_profile_registry


def get_planner(
    model_service: ModelRouterService = Depends(get_model_router_service),
    validator: PlanValidator = Depends(get_plan_validator),
    registry: ToolRegistry = Depends(get_tool_registry),
    settings: Settings = Depends(get_app_settings),
    guard: InferenceGuard = Depends(get_inference_guard),
    model_profiles: ModelProfileRegistry = Depends(get_model_profile_registry),
) -> Planner:
    """Dependency provider for Planner."""
    return Planner(
        model_service=model_service,
        validator=validator,
        registry=registry,
        settings=settings,
        guard=guard,
        model_profiles=model_profiles,
    )


def get_executor(
    registry: ToolRegistry = Depends(get_tool_registry),
    permissions: PermissionManager = Depends(get_permission_manager),
    state_manager: StateManager = Depends(get_state_manager),
    settings: Settings = Depends(get_app_settings),
) -> Executor:
    """Dependency provider for Executor."""
    return Executor(
        registry=registry,
        permissions=permissions,
        state_manager=state_manager,
        settings=settings,
    )


def get_result_evaluator(
    model_service: ModelRouterService = Depends(get_model_router_service),
    registry: ToolRegistry = Depends(get_tool_registry),
    guard: InferenceGuard = Depends(get_inference_guard),
) -> ResultEvaluator:
    """Dependency provider for ResultEvaluator."""
    return ResultEvaluator(
        model_service=model_service,
        registry=registry,
        guard=guard,
    )


def get_orchestrator(
    state_manager: StateManager = Depends(get_state_manager),
    planner: Planner = Depends(get_planner),
    executor: Executor = Depends(get_executor),
    evaluator: ResultEvaluator = Depends(get_result_evaluator),
    settings: Settings = Depends(get_app_settings),
) -> AgentOrchestrator:
    """Dependency provider for AgentOrchestrator."""
    return AgentOrchestrator(
        state_manager=state_manager,
        planner=planner,
        executor=executor,
        evaluator=evaluator,
        settings=settings,
    )


def get_task_manager(
    request: Request,
    state_manager: StateManager = Depends(get_state_manager),
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    permissions: PermissionManager = Depends(get_permission_manager),
) -> TaskManager:
    """Dependency provider for application TaskManager."""
    tm: TaskManager = getattr(request.app.state, "task_manager", None)
    if tm is None:
        tm = TaskManager(
            state_manager=state_manager,
            orchestrator=orchestrator,
            permissions=permissions,
        )
        request.app.state.task_manager = tm
    return tm


from backend.app.conversation.intent_classifier import IntentClassifier
from backend.app.services.conversation_service import ConversationService


def get_conversation_service(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    model_service: ModelRouterService = Depends(get_model_router_service),
    guard: InferenceGuard = Depends(get_inference_guard),
) -> ConversationService:
    """Dependency provider for Phase 15 ConversationService."""
    service: ConversationService = getattr(request.app.state, "conversation_service", None)
    if service is None:
        classifier = IntentClassifier(
            model_service=model_service,
            guard=guard,
            cache_service=getattr(request.app.state, "cache_service", None),
            cache_ttl_seconds=settings.CACHE_LLM_TTL_SECONDS,
        )
        task_manager = getattr(request.app.state, "task_manager", None)
        skill_manager = getattr(request.app.state, "skill_manager", None)
        mcp_registry = getattr(request.app.state, "mcp_registry", None)
        mcp_session_pool = getattr(request.app.state, "mcp_session_pool", None)
        desktop_service = getattr(request.app.state, "desktop_service", None)
        autonomy_controller = getattr(request.app.state, "autonomy_controller", None)
        scheduler_service = getattr(request.app.state, "scheduler_service", None)
        memory_service = getattr(request.app.state, "memory_service", None)
        rag_service = getattr(request.app.state, "rag_service", None)
        cache_service = getattr(request.app.state, "cache_service", None)

        skill_importer = None
        if skill_manager is not None:
            from backend.app.skills.importer import SkillImporterService
            skill_importer = SkillImporterService(manager=skill_manager)

        mcp_onboarding = None
        if mcp_registry is not None and mcp_session_pool is not None:
            from backend.app.mcp.onboarding import McpOnboardingService
            mcp_vault = getattr(request.app.state, "mcp_vault", None)
            if mcp_vault is not None:
                mcp_onboarding = McpOnboardingService(registry=mcp_registry, vault=mcp_vault)

        service = ConversationService(
            settings=settings,
            model_service=model_service,
            guard=guard,
            intent_classifier=classifier,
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
        request.app.state.conversation_service = service
    return service
