import json
import logging
from typing import Any
from uuid import uuid4

from backend.app.agent.plan_validator import PlanValidator
from backend.app.core.config import Settings
from backend.app.core.exceptions import PlanValidationException
from backend.app.core.guard import InferenceGuard
from backend.app.core.json_utils import extract_json_object
from backend.app.models.agent import TaskPlan
from backend.app.models.model_profile import RouteSelection, TaskKind
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.services.model_registry import HybridModelRouter, ModelProfileRegistry
from backend.app.services.model_provider import ModelProvider
from backend.app.tools.registry import ToolRegistry

logger = logging.getLogger("nexora.planner")

PLANNER_SYSTEM_PROMPT = """You are NEXORA's Autonomous Task Planner.
Your job is to break down the user's objective into a structured, step-by-step TaskPlan.

You MUST follow these rules strictly:
1. Output valid JSON only, adhering to the TaskPlan schema.
2. Select only from the registered tools provided below.
3. Keep the plan focused and minimal (maximum 10 steps).
4. Step IDs must be sequential positive integers starting from 1.
5. If a step depends on previous steps, list their step IDs in "dependencies". Dependencies must precede the step.
6. Provide valid, well-formed arguments matching each tool's parameter schema.
7. File tools accept both relative workspace paths and absolute paths (e.g. "D:\\folder\\file.txt", "C:\\Users\\..."). Use absolute paths when the user specifies a drive or full path.
8. Web tools (web_search, web_fetch, web_extract_citations) read remote URLs in memory and NEVER clone repositories or save files to disk. NEVER follow web steps with file_list, file_search, or file_read on invented local names like "repo" or remote filenames.
9. For remote repository URLs (e.g. GitHub .git links), fetch the repository web page (without trailing .git) or its raw README URL in 1-3 web steps and stop; NEXORA synthesizes the final explanation automatically from tool outputs.
10. When a later step needs a dynamic output from an earlier step, use {{step_1.url}}, {{step_1.pid}}, {{step_1.hwnd}}, {{step_1.path}}, or {{step_1.content}} (never invent angle-bracket placeholders like <URL_FROM_STEP_1>).

Available Tools:
{tools_spec}

Expected JSON Schema:
{{
  "plan_id": "plan_<id>",
  "goal": "Description of overall goal",
  "steps": [
    {{
      "step_id": 1,
      "description": "Clear explanation of this step",
      "tool_call": {{
        "tool_name": "tool_name_here",
        "arguments": {{ ... }}
      }},
      "dependencies": []
    }}
  ]
}}
"""


_RESEARCH_PROMPT_TOOLS = frozenset({
    "web_search",
    "web_fetch",
    "web_extract_citations",
    "web_download_quarantine",
    "memory_query",
})

_RESEARCH_LOCAL_OUTPUT_TOOLS = frozenset({
    "file_create",
    "file_edit",
    "file_read",
    "file_list",
    "memory_propose",
})

_MIXED_RESEARCH_LOCAL_CUES = (
    "save ", "write ", "create ", "export ", "report", ".md", ".txt", ".json", ".csv",
    "workspace", "local file", "disk",
)


def compact_tool_specs(specs: list[dict[str, Any]]) -> str:
    """Serialize tool specs compactly so all registered tools fit comfortably inside 8K context."""
    compact: list[dict[str, Any]] = []
    for spec in specs:
        params = spec.get("parameters") or {}
        props = params.get("properties") or {}
        required = set(params.get("required") or [])
        args_summary: dict[str, str] = {}
        for pname, pspec in props.items():
            ptype = pspec.get("type")
            if not ptype and "anyOf" in pspec:
                types = [opt.get("type") for opt in pspec["anyOf"] if opt.get("type") and opt.get("type") != "null"]
                ptype = types[0] if types else "any"
            ptype = ptype or "any"
            args_summary[pname] = f"{ptype}{'*' if pname in required else ''}"
        compact.append({
            "name": spec["name"],
            "risk": spec.get("risk_level", "SAFE"),
            "desc": spec.get("description", ""),
            "args": args_summary,
        })
    return json.dumps(compact, separators=(",", ":"))


class Planner:
    """Generates structured plans using the local model provider with self-correction retry."""

    def __init__(
        self,
        model_service: ModelProvider,
        validator: PlanValidator,
        registry: ToolRegistry,
        settings: Settings,
        guard: InferenceGuard,
        model_profiles: ModelProfileRegistry | None = None,
        memory_service: Any | None = None,
        skill_manager: Any | None = None,
        skill_composer: Any | None = None,
    ):
        self.model_service = model_service
        self.validator = validator
        self.registry = registry
        self.settings = settings
        self.guard = guard
        self.model_profiles = model_profiles or ModelProfileRegistry(settings)
        self.model_router = HybridModelRouter(self.model_profiles, settings, model_service, guard)
        self.memory_service = memory_service
        self.skill_manager = skill_manager
        self.skill_composer = skill_composer

    def _select_skill_ids(self, prompt: str) -> list[str]:
        if not self.skill_manager:
            return []
        try:
            summaries = self.skill_manager.list_skills(enabled_only=True)
        except Exception:
            return []
        if not prompt.strip():
            return []
        lowered = prompt.casefold()
        selected: list[str] = []
        for summary in summaries:
            bundle = self.skill_manager.get_skill(summary.id)
            if not bundle or not bundle.is_valid:
                continue
            tags = [t.lower() for t in (bundle.manifest.tags or [])]
            if "always" in tags or any(tag in lowered for tag in tags):
                selected.append(summary.id)
        return selected[:4]

    def _scoped_specs_for(self, task_kind: TaskKind | None, prompt: str) -> list[dict[str, Any]]:
        all_specs = self.registry.get_specs()
        if task_kind == TaskKind.RESEARCH:
            lowered = prompt.casefold()
            allowed_names = set(_RESEARCH_PROMPT_TOOLS)
            if any(cue in lowered for cue in _MIXED_RESEARCH_LOCAL_CUES):
                allowed_names.update(_RESEARCH_LOCAL_OUTPUT_TOOLS)
            research_specs = [spec for spec in all_specs if spec.get("name") in allowed_names]
            return research_specs or all_specs
        return all_specs

    def _build_system_prompt(
        self,
        profile_instruction: str = "",
        task_kind: TaskKind | None = None,
        prompt: str = "",
    ) -> str:
        specs = self._scoped_specs_for(task_kind, prompt)
        tools_spec = compact_tool_specs(specs)
        base_prompt = PLANNER_SYSTEM_PROMPT.format(tools_spec=tools_spec)
        if profile_instruction:
            base_prompt += f"\n\nSpecialist instructions:\n{profile_instruction}"
        if self.skill_composer and self.skill_manager:
            skill_ids = self._select_skill_ids(prompt)
            if skill_ids:
                guidance, _, _ = self.skill_composer.compose_guidance(
                    skill_ids=skill_ids,
                    role="planner",
                    available_tools=[s.get("name", "") for s in specs],
                )
                if guidance:
                    base_prompt += f"\n\n{guidance}"
        return base_prompt

    async def route_task(self, prompt: str, profile_override: str | None = None) -> RouteSelection:
        """Classify task and select a model profile with escalation and fallback."""
        self.model_router.model_provider = self.model_service
        selection = await self.model_router.route(prompt, profile_override=profile_override)
        logger.info(
            "Routed planning task to profile=%s model=%s kind=%s escalated=%s reason=%s",
            selection.profile_id,
            selection.model,
            selection.task_kind.value,
            selection.escalated,
            selection.reason,
        )
        return selection

    async def generate_plan_for_route(self, prompt: str, selection: RouteSelection) -> TaskPlan:
        """Generate, validate, and return a TaskPlan using the routed specialist profile."""
        profile = self.model_profiles.profile(selection.profile_id)
        system_prompt = self._build_system_prompt(
            profile.system_instruction,
            task_kind=selection.task_kind,
            prompt=prompt,
        )
        user_prompt_content = f"Generate a task plan for this objective: {prompt}"
        if self.memory_service:
            recalled_ctx = self.memory_service.format_planner_prompt_context(prompt)
            if recalled_ctx:
                user_prompt_content += f"\n\n{recalled_ctx}"

        messages = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=user_prompt_content),
        ]

        last_error = ""
        for attempt in range(1, self.settings.MAX_PLANNING_ATTEMPTS + 1):
            logger.info("Generating task plan (attempt %d of %d)", attempt, self.settings.MAX_PLANNING_ATTEMPTS)

            if attempt > 1:
                # Inject corrective feedback
                messages.append(
                    ChatMessage(
                        role="user",
                        content=(
                            f"Your previous plan was invalid with error: {last_error}. "
                            "Return ONLY a single valid JSON object starting with '{' (no prose, and escape any inner double quotes inside string values as \\\")."
                        ),
                    )
                )

            # Enforce GPU/CPU inference lock
            async with self.guard.acquire():
                chat_resp = await self.model_service.generate_chat(
                    ChatRequest(
                        messages=messages,
                        model=selection.model,
                        temperature=0.2,  # Low temperature for deterministic planning
                    )
                )

            content = chat_resp.message.content.strip()
            # Parse JSON robustly
            try:
                raw_json = extract_json_object(content)
                if "plan_id" not in raw_json:
                    raw_json["plan_id"] = f"plan_{uuid4().hex[:8]}"

                plan = TaskPlan(**raw_json)
                # Run complete Python validation
                validated_plan = self.validator.validate(plan)
                return validated_plan
            except (json.JSONDecodeError, Exception) as exc:
                last_error = str(exc)
                logger.warning("Planning attempt %d failed: %s", attempt, last_error)

        raise PlanValidationException(
            message=f"Failed to generate a valid plan after {self.settings.MAX_PLANNING_ATTEMPTS} attempts: {last_error}",
            details={"prompt": prompt, "last_error": last_error},
        )

    async def generate_plan(self, prompt: str, profile_override: str | None = None) -> TaskPlan:
        """Backward-compatible helper that routes and generates a plan."""
        selection = await self.route_task(prompt, profile_override=profile_override)
        return await self.generate_plan_for_route(prompt, selection)
