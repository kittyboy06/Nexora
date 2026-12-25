import logging
import re
from typing import Any
from pydantic import ValidationError
from backend.app.core.config import Settings
from backend.app.core.exceptions import PlanValidationException
from backend.app.models.agent import PlanStep, TaskPlan
from backend.app.tools.registry import ToolRegistry

logger = logging.getLogger("nexora.plan_validator")
_STEP_REF_RE = re.compile(r"^\{\{\s*step_(\d+)\.([a-zA-Z0-9_.\[\]]+)\s*\}\}$")


class PlanValidator:
    """Pure Python rule engine validating TaskPlans before execution."""

    def __init__(self, registry: ToolRegistry, settings: Settings):
        self.registry = registry
        self.settings = settings

    def _check_cycles(self, steps: list[PlanStep]) -> None:
        """Check for cycles in step dependency graph using DFS."""
        adj: dict[int, list[int]] = {s.step_id: s.dependencies for s in steps}
        visited: dict[int, int] = {}  # 0: unvisited, 1: visiting, 2: visited

        for step_id in adj:
            visited[step_id] = 0

        def dfs(node: int, path: list[int]) -> None:
            visited[node] = 1
            for neighbor in adj.get(node, []):
                if neighbor not in visited:
                    continue  # Invalid reference handled separately
                if visited[neighbor] == 1:
                    cycle = path + [neighbor]
                    raise PlanValidationException(
                        f"Cyclic dependency detected: {' -> '.join(map(str, cycle))}",
                        details={"cycle": cycle},
                    )
                if visited[neighbor] == 0:
                    dfs(neighbor, path + [neighbor])
            visited[node] = 2

        for step_id in adj:
            if visited[step_id] == 0:
                dfs(step_id, [step_id])

    def validate(self, plan: TaskPlan) -> TaskPlan:
        """Thoroughly validate plan structure, tool names, arguments, and dependencies."""
        errors: list[str] = []

        # 1. Step count check
        if not (1 <= len(plan.steps) <= self.settings.MAX_PLAN_STEPS):
            errors.append(f"Plan step count ({len(plan.steps)}) exceeds allowed limit [1, {self.settings.MAX_PLAN_STEPS}].")

        # 2. Unique Step IDs check
        step_ids = [s.step_id for s in plan.steps]
        if len(step_ids) != len(set(step_ids)):
            errors.append(f"Duplicate step IDs found: {step_ids}")

        step_id_set = set(step_ids)

        # 3. Tool and Argument Validation
        for step in plan.steps:
            tool_name = step.tool_call.tool_name
            tool = self.registry.get(tool_name)
            if not tool:
                errors.append(f"Step {step.step_id}: Tool '{tool_name}' is not registered in ToolRegistry.")
                continue

            # Ensure step risk level reflects registered tool risk level
            step.risk_level = tool.risk_level

            # Validate arguments against Pydantic schema (allowing {{step_N.field}} for prior steps)
            args_for_validation = dict(step.tool_call.arguments)
            schema_props = (tool.args_schema.model_json_schema().get("properties") or {}) if hasattr(tool, "args_schema") else {}
            for arg_k, arg_v in list(args_for_validation.items()):
                if isinstance(arg_v, str):
                    m_ref = _STEP_REF_RE.match(arg_v.strip())
                    if m_ref:
                        ref_step_id = int(m_ref.group(1))
                        if ref_step_id >= step.step_id or ref_step_id not in step_id_set:
                            errors.append(
                                f"Step {step.step_id}: Template '{arg_v}' references invalid or non-preceding step {ref_step_id}."
                            )
                            continue
                        prop_spec = schema_props.get(arg_k, {})
                        prop_type = prop_spec.get("type") or next(
                            (o.get("type") for o in prop_spec.get("anyOf", []) if o.get("type") and o.get("type") != "null"),
                            "string",
                        )
                        if prop_type == "integer":
                            args_for_validation[arg_k] = 1
                        elif prop_type == "number":
                            args_for_validation[arg_k] = 1.0
                        elif prop_type == "boolean":
                            args_for_validation[arg_k] = True

            try:
                tool.validate_args(args_for_validation)
            except ValidationError as ve:
                errors.append(f"Step {step.step_id}: Invalid arguments for '{tool_name}': {ve.errors()}")

            # 4. Dependency integrity check (dependencies must point to valid prior steps)
            for dep_id in step.dependencies:
                if dep_id not in step_id_set:
                    errors.append(f"Step {step.step_id}: Dependency step {dep_id} does not exist in plan.")
                elif dep_id >= step.step_id:
                    errors.append(f"Step {step.step_id}: Dependency step {dep_id} must precede step {step.step_id}.")

        if errors:
            logger.warning("Plan validation failed with %d error(s): %s", len(errors), errors)
            raise PlanValidationException(
                message=f"Plan validation failed: {'; '.join(errors)}",
                details={"errors": errors},
            )

        # 5. Dependency acyclic check
        self._check_cycles(plan.steps)

        logger.info("Plan %s passed validation (%d steps).", plan.plan_id, len(plan.steps))
        return plan
