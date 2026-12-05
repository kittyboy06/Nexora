"""Agent tool wrapping Phase 10 SandboxOrchestrationService for isolated Python tool execution."""

import ast
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.sandbox.bridge import GeneratedToolBridgeManager
from backend.app.sandbox.models import (
    GeneratedToolProposal,
    SandboxRunStatus,
    TestCase,
)
from backend.app.sandbox.registry import GeneratedToolRegistry
from backend.app.sandbox.service import SandboxOrchestrationService
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class SandboxRunCodeArgs(BaseModel):
    name: str = Field(..., pattern=r"^[a-z0-9_]+$", description="Slug function name defined in code")
    description: str = Field(..., min_length=1, description="Brief description of what the code does")
    code: str = Field(..., min_length=1, description="Python source code defining a function matching `name`")
    runtime_arguments: dict[str, Any] = Field(default_factory=dict, description="Keyword arguments passed to function")
    promote: bool = Field(default=False, description="If true and execution passes, promote into ToolRegistry as gen__<name>")


class SandboxRunCodeTool(BaseTool):
    """Validate Python code with AST security checks and execute it in the Win32 Job Object sandbox."""

    def __init__(
        self,
        sandbox_service: SandboxOrchestrationService,
        generated_registry: Optional[GeneratedToolRegistry] = None,
        bridge_manager: Optional[GeneratedToolBridgeManager] = None,
    ) -> None:
        self.sandbox_service = sandbox_service
        self.generated_registry = generated_registry
        self.bridge_manager = bridge_manager
        self.name = "sandbox_run_code"
        self.description = (
            "Validate Python function code against AST security rules, run it inside an isolated sandbox, "
            "and optionally promote it as a reusable generated tool."
        )
        self.risk_level = RiskLevel.SENSITIVE
        self.args_schema = SandboxRunCodeArgs

    async def execute(
        self,
        name: str,
        description: str,
        code: str,
        runtime_arguments: Optional[dict[str, Any]] = None,
        promote: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        args = runtime_arguments or {}
        try:
            tree = ast.parse(code)
        except SyntaxError as exc:
            raise ValueError(f"Invalid Python syntax in sandbox code: {exc}") from exc

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                positional = [a.arg for a in node.args.posonlyargs] + [a.arg for a in node.args.args]
                num_defaults = len(node.args.defaults)
                req_pos = positional[: len(positional) - num_defaults] if num_defaults else positional
                req_kw = [
                    a.arg for a, default in zip(node.args.kwonlyargs, node.args.kw_defaults) if default is None
                ]
                missing = [param for param in req_pos + req_kw if param not in args]
                if missing:
                    raise ValueError(
                        f"Missing required runtime_arguments for '{name}': {missing}. "
                        "Provide concrete values for every parameter in runtime_arguments."
                    )
                break

        proposal = GeneratedToolProposal(
            name=name,
            description=description,
            code=code,
            test_cases=[
                TestCase(name="smoke", inputs=args),
                TestCase(name="invalid_args_negative", inputs={"__unexpected_arg__": None}, is_negative=True),
            ],
        )
        result = await self.sandbox_service.run_trial(
            proposal=proposal,
            mode="run",
            runtime_arguments=args,
        )
        if result.status != SandboxRunStatus.EXECUTION_SUCCESS:
            detail = result.stderr.strip() if result.stderr else ""
            if not detail and result.test_results:
                detail = "; ".join(
                    tr.error for tr in result.test_results if getattr(tr, "error", None)
                )
            msg = detail or f"Sandbox execution failed with status {result.status.value}"
            if result.stderr and result.stderr.startswith("AST Security Validation Failed"):
                raise ValueError(msg)
            raise RuntimeError(msg)

        promoted_name: Optional[str] = None
        if promote and self.generated_registry and self.bridge_manager:
            record = self.generated_registry.promote(
                proposal=proposal,
                evidence=result,
                reviewer="agent",
            )
            self.bridge_manager.register_tool(record)
            promoted_name = f"gen__{name}"

        return {
            "run_id": result.run_id,
            "status": result.status.value,
            "output": result.output,
            "execution_time_ms": result.execution_time_ms,
            "promoted_tool": promoted_name,
        }


class SandboxProposeToolArgs(BaseModel):
    name: str = Field(..., pattern=r"^[a-z0-9_]+$", description="Slug function name defined in code")
    description: str = Field(..., min_length=1, description="Clear description of the reusable tool")
    code: str = Field(..., min_length=1, description="Python source defining function matching `name`")
    test_inputs: dict[str, Any] = Field(default_factory=dict, description="Concrete test kwargs for sandbox trial")
    args_schema_json: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional JSON Schema for tool parameters",
    )


class SandboxProposeTool(BaseTool):
    """Propose, AST-validate, sandbox-trial, and register a new reusable gen__<name> tool."""

    def __init__(
        self,
        sandbox_service: SandboxOrchestrationService,
        generated_registry: Optional[GeneratedToolRegistry] = None,
        bridge_manager: Optional[GeneratedToolBridgeManager] = None,
    ) -> None:
        self.sandbox_service = sandbox_service
        self.generated_registry = generated_registry
        self.bridge_manager = bridge_manager
        self.name = "sandbox_propose_tool"
        self.description = (
            "Generate a new reusable Python tool when no built-in/MCP tool exists: "
            "AST-validates, runs a sandbox trial, and registers gen__<name> upon approval."
        )
        self.risk_level = RiskLevel.SENSITIVE
        self.args_schema = SandboxProposeToolArgs

    async def execute(
        self,
        name: str,
        description: str,
        code: str,
        test_inputs: Optional[dict[str, Any]] = None,
        args_schema_json: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if not self.generated_registry or not self.bridge_manager:
            raise RuntimeError("GeneratedToolRegistry and BridgeManager are required for sandbox_propose_tool.")
        if self.bridge_manager.tool_registry.get(name) is not None and not name.startswith("gen__"):
            # Native tools live under <name>; generated tools are safely namespaced as gen__<name>
            pass

        inputs = test_inputs or {}
        try:
            ast.parse(code)
        except SyntaxError as exc:
            raise ValueError(f"Invalid Python syntax in proposed tool '{name}': {exc}") from exc

        proposal = GeneratedToolProposal(
            name=name,
            description=description,
            code=code,
            input_schema=args_schema_json or {},
            test_cases=[
                TestCase(name="trial_positive", inputs=inputs),
                TestCase(name="trial_negative", inputs={"__unexpected_arg__": None}, is_negative=True),
            ],
        )
        result = await self.sandbox_service.run_trial(
            proposal=proposal,
            mode="run",
            runtime_arguments=inputs,
        )
        if result.status != SandboxRunStatus.EXECUTION_SUCCESS:
            detail = result.stderr.strip() if result.stderr else ""
            if not detail and result.test_results:
                detail = "; ".join(tr.error for tr in result.test_results if getattr(tr, "error", None))
            msg = detail or f"Sandbox trial failed with status {result.status.value}"
            if result.stderr and result.stderr.startswith("AST Security Validation Failed"):
                raise ValueError(msg)
            raise RuntimeError(msg)

        record = self.generated_registry.promote(
            proposal=proposal,
            evidence=result,
            reviewer="operator",
        )
        self.bridge_manager.register_tool(record)
        gen_name = f"gen__{name}"
        return {
            "run_id": result.run_id,
            "status": result.status.value,
            "registered_tool": gen_name,
            "output": result.output,
            "execution_time_ms": result.execution_time_ms,
        }


def register_sandbox_tools(
    registry: ToolRegistry,
    sandbox_service: SandboxOrchestrationService,
    generated_registry: Optional[GeneratedToolRegistry] = None,
    bridge_manager: Optional[GeneratedToolBridgeManager] = None,
) -> list[str]:
    """Register Sandbox execution/proposal tools into ToolRegistry."""
    run_tool = SandboxRunCodeTool(
        sandbox_service=sandbox_service,
        generated_registry=generated_registry,
        bridge_manager=bridge_manager,
    )
    propose_tool = SandboxProposeTool(
        sandbox_service=sandbox_service,
        generated_registry=generated_registry,
        bridge_manager=bridge_manager,
    )
    registry.register(run_tool)
    registry.register(propose_tool)
    return [run_tool.name, propose_tool.name]
