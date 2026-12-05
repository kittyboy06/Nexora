import asyncio
import pytest
from backend.app.agent.executor import Executor
from backend.app.agent.state_manager import StateManager
from backend.app.core.config import Settings
from backend.app.models.agent import (
    PlanStep,
    RetryClassification,
    RiskLevel,
    StepStatus,
    TaskStatus,
    ToolCall,
)
from backend.app.permissions.manager import PermissionManager
from backend.app.tools.base import BaseTool
from backend.tests.fixtures.mock_tools import register_mock_tools
from backend.app.tools.registry import ToolRegistry
from pydantic import BaseModel


class FlakyTool(BaseTool):
    name = "flaky_tool"
    description = "Fails once with TimeoutError then succeeds"
    risk_level = RiskLevel.SAFE
    args_schema = BaseModel

    def __init__(self):
        self.calls = 0

    async def execute(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            raise TimeoutError("Temporary simulated network timeout")
        return {"status": "recovered"}


class BrokenTool(BaseTool):
    name = "broken_tool"
    description = "Fails with permanent ValueError"
    risk_level = RiskLevel.SAFE
    args_schema = BaseModel

    async def execute(self, **kwargs):
        raise ValueError("Invalid mathematical state")


class UncertainTool(BaseTool):
    name = "uncertain_tool"
    description = "Fails with ambiguous RuntimeError"
    risk_level = RiskLevel.SAFE
    args_schema = BaseModel

    async def execute(self, **kwargs):
        raise RuntimeError("I/O pipe abruptly severed mid-write")


@pytest.fixture
def executor_setup(tmp_path):
    settings = Settings(TASK_DATA_DIR=str(tmp_path / "tasks"), MAX_RETRIES_PER_STEP=2)
    registry = ToolRegistry()
    register_mock_tools(registry)
    permissions = PermissionManager(settings)
    state_manager = StateManager(settings)
    executor = Executor(registry, permissions, state_manager, settings)
    return executor, registry, state_manager


@pytest.mark.asyncio
async def test_execute_step_success(executor_setup):
    executor, registry, state_manager = executor_setup
    task = await state_manager.create_task("Run calc")
    step = PlanStep(
        step_id=1,
        description="Calc 5+5",
        tool_call=ToolCall(tool_name="mock_calculate", arguments={"expression": "5 + 5"}),
        risk_level=RiskLevel.SAFE,
    )
    res, is_paused = await executor.execute_step(task, step)
    assert not is_paused
    assert res.status == StepStatus.SUCCEEDED
    assert res.output["result"] == 10


@pytest.mark.asyncio
async def test_execute_step_transient_retry_recovers(executor_setup):
    executor, registry, state_manager = executor_setup
    flaky = FlakyTool()
    registry.register(flaky)

    task = await state_manager.create_task("Run flaky")
    step = PlanStep(
        step_id=1,
        description="Flaky call",
        tool_call=ToolCall(tool_name="flaky_tool", arguments={}),
        risk_level=RiskLevel.SAFE,
    )
    res, is_paused = await executor.execute_step(task, step)
    assert not is_paused
    assert res.status == StepStatus.SUCCEEDED
    assert res.output["status"] == "recovered"
    assert flaky.calls == 2
    assert step.retries_attempted == 1


@pytest.mark.asyncio
async def test_execute_step_permanent_error_no_retry(executor_setup):
    executor, registry, state_manager = executor_setup
    broken = BrokenTool()
    registry.register(broken)

    task = await state_manager.create_task("Run broken")
    step = PlanStep(
        step_id=1,
        description="Broken call",
        tool_call=ToolCall(tool_name="broken_tool", arguments={}),
        risk_level=RiskLevel.SAFE,
    )
    res, is_paused = await executor.execute_step(task, step)
    assert not is_paused
    assert res.status == StepStatus.FAILED
    assert res.retry_classification == RetryClassification.PERMANENT
    assert step.retries_attempted == 0


@pytest.mark.asyncio
async def test_execute_step_uncertain_error_never_retries(executor_setup):
    executor, registry, state_manager = executor_setup
    uncertain = UncertainTool()
    registry.register(uncertain)

    task = await state_manager.create_task("Run uncertain")
    step = PlanStep(
        step_id=1,
        description="Uncertain call",
        tool_call=ToolCall(tool_name="uncertain_tool", arguments={}),
        risk_level=RiskLevel.SAFE,
    )
    res, is_paused = await executor.execute_step(task, step)
    assert not is_paused
    assert res.status == StepStatus.FAILED
    assert res.retry_classification == RetryClassification.UNCERTAIN


@pytest.mark.asyncio
async def test_execute_step_pauses_for_sensitive_approval(executor_setup):
    executor, registry, state_manager = executor_setup
    task = await state_manager.create_task("Read file")
    task = await state_manager.transition_state(task.task_id, TaskStatus.PARSING)
    task = await state_manager.transition_state(task.task_id, TaskStatus.PLANNING)
    task = await state_manager.transition_state(task.task_id, TaskStatus.EXECUTING)

    step = PlanStep(
        step_id=1,
        description="Read file",
        tool_call=ToolCall(tool_name="mock_file_read", arguments={"filepath": "config.json"}),
        risk_level=RiskLevel.SENSITIVE,
    )
    res, is_paused = await executor.execute_step(task, step)
    assert is_paused is True
    assert res is None

    updated_task = await state_manager.get_task(task.task_id)
    assert updated_task.status == TaskStatus.WAITING_APPROVAL
    assert updated_task.pending_approval is not None
    assert updated_task.pending_approval.tool_name == "mock_file_read"


class MissingPathTool(BaseTool):
    name = "file_list"
    description = "Raises FileNotFoundError like filesystem lookups on missing folders"
    risk_level = RiskLevel.SAFE
    args_schema = BaseModel

    async def execute(self, **kwargs):
        raise FileNotFoundError("File or directory 'repo' does not exist.")


class OkEvidenceTool(BaseTool):
    name = "web_fetch"
    description = "Returns fetched evidence text"
    risk_level = RiskLevel.SAFE
    args_schema = BaseModel

    async def execute(self, **kwargs):
        return "Fetched Strawberry repo: CLI/TUI lab retrieval system & React admin portal."


@pytest.mark.asyncio
async def test_orchestrator_skips_trailing_missing_file_and_synthesizes(tmp_path):
    from backend.app.agent.orchestrator import AgentOrchestrator
    from backend.app.agent.result_evaluator import RecoveryDecision
    from backend.app.models.agent import TaskPlan

    settings = Settings(TASK_DATA_DIR=str(tmp_path / "tasks"), MAX_RETRIES_PER_STEP=1)
    registry = ToolRegistry()
    registry.register(OkEvidenceTool())
    registry.register(MissingPathTool())
    permissions = PermissionManager(settings)
    state_manager = StateManager(settings)
    executor = Executor(registry, permissions, state_manager, settings)

    class StubEvaluator:
        async def evaluate_failure(self, task, step, res):
            return RecoveryDecision(
                can_recover=True,
                skip_step=True,
                explanation="Prior web fetch already succeeded; local 'repo' step is unnecessary.",
                revised_tool_call=None,
            )

        async def synthesize_result(self, task):
            return "Strawberry is a CLI/TUI laboratory program retrieval system with a React admin portal."

    class StubPlanner:
        async def route_task(self, prompt, profile_override=None):
            raise AssertionError("Not needed for pre-planned EXECUTING task")

    orchestrator = AgentOrchestrator(
        state_manager=state_manager,
        planner=StubPlanner(),
        executor=executor,
        evaluator=StubEvaluator(),
        settings=settings,
    )

    task = await state_manager.create_task("Explain Strawberry repo")
    plan = TaskPlan(
        plan_id="plan_skip1",
        goal="Fetch and explain repo",
        steps=[
            PlanStep(
                step_id=1,
                description="Fetch repo",
                tool_call=ToolCall(tool_name="web_fetch", arguments={}),
                dependencies=[],
                risk_level=RiskLevel.SAFE,
            ),
            PlanStep(
                step_id=2,
                description="Bogus local list",
                tool_call=ToolCall(tool_name="file_list", arguments={}),
                dependencies=[1],
                risk_level=RiskLevel.SAFE,
            ),
        ],
    )
    await state_manager.update_plan(task.task_id, plan)
    await state_manager.transition_state(task.task_id, TaskStatus.PARSING)
    await state_manager.transition_state(task.task_id, TaskStatus.PLANNING)
    await state_manager.transition_state(task.task_id, TaskStatus.EXECUTING)

    await orchestrator.run_task(task.task_id)
    finished = await state_manager.get_task(task.task_id)
    assert finished.status == TaskStatus.COMPLETED
    assert finished.result_summary is not None
    assert "Strawberry" in finished.result_summary


def test_planner_research_prompt_scopes_out_local_file_tools(tmp_path):
    from backend.app.agent.plan_validator import PlanValidator
    from backend.app.agent.planner import Planner
    from backend.app.core.guard import InferenceGuard
    from backend.app.models.model_profile import TaskKind
    from backend.app.services.local_model_service import LocalModelService

    class _EmptyArgs(BaseModel):
        pass

    class WebFetchStub(BaseTool):
        name = "web_fetch"
        description = "Fetch web URL"
        risk_level = RiskLevel.SAFE
        args_schema = _EmptyArgs

        async def execute(self, **kwargs):
            return ""

    class FileSearchStub(BaseTool):
        name = "file_search"
        description = "Search local files"
        risk_level = RiskLevel.SAFE
        args_schema = _EmptyArgs

        async def execute(self, **kwargs):
            return []

    settings = Settings(TASK_DATA_DIR=str(tmp_path / "tasks"))
    registry = ToolRegistry()
    registry.register(WebFetchStub())
    registry.register(FileSearchStub())
    guard = InferenceGuard(limit=1)
    planner = Planner(
        model_service=LocalModelService(settings),
        validator=PlanValidator(registry, settings),
        registry=registry,
        settings=settings,
        guard=guard,
    )

    research_prompt = planner._build_system_prompt("Research instructions", task_kind=TaskKind.RESEARCH)
    assert '"web_fetch"' in research_prompt
    assert '"file_search"' in research_prompt

    registry.set_enabled("file_search", False)
    disabled_prompt = planner._build_system_prompt("General instructions", task_kind=TaskKind.GENERAL)
    assert '"web_fetch"' in disabled_prompt
    assert '"file_search"' not in disabled_prompt
