from collections.abc import Awaitable, Callable
import inspect
import json
import logging
import re
import time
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


def compact_tool_specs(specs: list[dict[str, Any]], max_chars: int = 14000) -> str:
    """Serialize tool specs ultra-compactly so all enabled tools fit inside local context windows."""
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
        desc = (spec.get("description") or "").strip()
        if len(desc) > 80:
            desc = desc[:77].rstrip() + "..."
        compact.append({
            "name": spec["name"],
            "risk": spec.get("risk_level", "SAFE"),
            "desc": desc,
            "args": args_summary,
        })
    serialized = json.dumps(compact, separators=(",", ":"))
    if len(serialized) > max_chars:
        logger.warning(
            "Compact tool specs (%d chars across %d tools) exceeded budget %d; trimming descriptions.",
            len(serialized),
            len(compact),
            max_chars,
        )
        for entry in compact:
            entry["desc"] = entry["desc"][:36]
        serialized = json.dumps(compact, separators=(",", ":"))
    return serialized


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
        rag_service: Any | None = None,
        cache_service: Any | None = None,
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
        self.rag_service = rag_service
        self.cache_service = cache_service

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
        valid_ids: set[str] = set()
        for summary in summaries:
            bundle = self.skill_manager.get_skill(summary.id)
            if not bundle or not bundle.is_valid:
                continue
            valid_ids.add(summary.id)
            tags = [t.lower() for t in (bundle.manifest.tags or [])]
            if "always" in tags or any(tag in lowered for tag in tags):
                selected.append(summary.id)

        if self.rag_service is not None and hasattr(self.rag_service, "recommend_skills"):
            try:
                for sid in self.rag_service.recommend_skills(prompt, top_k=4):
                    if sid in valid_ids and sid not in selected:
                        selected.append(sid)
            except Exception as exc:
                logger.debug("Skill RAG recommendation skipped: %s", exc)

        return selected[:4]

    def _scoped_specs_for(self, task_kind: TaskKind | None, prompt: str) -> list[dict[str, Any]]:
        # Decision D1: Always inject all enabled registered tools (Native + MCP + Generated),
        # ordered so RAG-matched tools appear first for reliable small-model pickup.
        specs = self.registry.get_specs()
        if not prompt or self.rag_service is None or not hasattr(self.rag_service, "recommend_tools"):
            return specs
        try:
            hits = self.rag_service.recommend_tools(prompt, top_k=15)
            rank_map = {h.source_id: idx for idx, h in enumerate(hits)}
            return sorted(specs, key=lambda s: (0, rank_map[s["name"]]) if s.get("name") in rank_map else (1, 0))
        except Exception as exc:
            logger.debug("Tool RAG prioritization skipped: %s", exc)
            return specs

    def _build_system_prompt(
        self,
        profile_instruction: str = "",
        task_kind: TaskKind | None = None,
        prompt: str = "",
    ) -> str:
        specs = self._scoped_specs_for(task_kind, prompt)
        budget_chars = max(8000, int(self.settings.MODEL_N_CTX * 1.8))
        tools_spec = compact_tool_specs(specs, max_chars=budget_chars)
        base_prompt = PLANNER_SYSTEM_PROMPT.format(tools_spec=tools_spec)
        skills_count = len(self.skill_manager.list_skills(enabled_only=True)) if self.skill_manager else 0
        base_prompt += (
            "\n\n[LIVE NEXORA WORK STATE]\n"
            f"- Mode: Work (autonomous execution with human approvals)\n"
            f"- Workspace: {self.settings.get_workspace_dir()}\n"
            f"- Active tools in scope: {len(specs)}\n"
            f"- Enabled skills available: {skills_count}"
        )
        if profile_instruction:
            base_prompt += f"\n\nSpecialist instructions:\n{profile_instruction}"
        if self.rag_service is not None and prompt.strip() and hasattr(self.rag_service, "format_capability_guidance"):
            try:
                cap_guidance = self.rag_service.format_capability_guidance(
                    prompt, max_tools=10, max_mcp=3, max_tokens=900
                )
                if cap_guidance:
                    base_prompt += f"\n\n{cap_guidance}"
            except Exception as exc:
                logger.debug("Planner capability RAG guidance skipped: %s", exc)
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

    @staticmethod
    def _extract_thinking_text(raw: str) -> str:
        """Extract live <think>...</think> reasoning and streaming plan steps from planner output."""
        if not raw:
            return ""
        parts: list[str] = []
        open_idx = raw.find("<think>")
        close_idx = raw.find("</think>")
        json_part = raw

        if close_idx >= 0 and (open_idx < 0 or close_idx < open_idx):
            thought = raw[:close_idx].strip()
            if thought:
                parts.append(thought)
            json_part = raw[close_idx + len("</think>"):]
        elif open_idx >= 0:
            after_open = raw[open_idx + len("<think>"):]
            end_idx = after_open.find("</think>")
            thought = (after_open[:end_idx] if end_idx >= 0 else after_open).strip()
            if thought:
                parts.append(thought)
            json_part = after_open[end_idx + len("</think>"):] if end_idx >= 0 else ""

        if "{" not in raw and open_idx < 0 and close_idx < 0:
            return raw.strip()

        if json_part and "{" in json_part:
            goal_match = re.search(r'"goal"\s*:\s*"((?:[^"\\]|\\.)+)"', json_part)
            descs = re.findall(r'"description"\s*:\s*"((?:[^"\\]|\\.)+)"', json_part)
            step_lines: list[str] = []
            if goal_match:
                step_lines.append(f"Goal: {goal_match.group(1)}")
            for idx, d in enumerate(descs, 1):
                step_lines.append(f"Drafting step {idx}: {d}")
            if step_lines:
                parts.append("\n".join(step_lines))
            elif not parts:
                parts.append("Drafting execution plan...")

        return "\n\n".join(parts).strip()

    async def generate_plan_for_route(
        self,
        prompt: str,
        selection: RouteSelection,
        on_thinking: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> TaskPlan:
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
        if self.rag_service:
            try:
                rag_ctx = self.rag_service.format_planner_context(prompt, max_tokens=900)
                if rag_ctx:
                    user_prompt_content += f"\n\n{rag_ctx}"
            except Exception as exc:
                logger.debug("Planner RAG context skipped: %s", exc)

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
            svc_cls = type(self.model_service)
            can_stream = (
                on_thinking is not None
                and hasattr(self.model_service, "stream_chat")
                and (
                    svc_cls.__name__ in ("LocalModelService", "ModelRouterService")
                    or "stream_chat" in svc_cls.__dict__
                )
            )
            async with self.guard.acquire():
                if can_stream:
                    chunks: list[str] = []
                    last_emit = 0.0
                    last_sent = ""
                    req = ChatRequest(
                        messages=messages,
                        model=selection.model,
                        temperature=0.2,
                    )
                    async for delta in self.model_service.stream_chat(req):
                        chunks.append(delta)
                        now = time.monotonic()
                        if now - last_emit >= 0.12:
                            thinking = self._extract_thinking_text("".join(chunks))
                            if thinking and thinking != last_sent:
                                res = on_thinking(thinking)
                                if inspect.isawaitable(res):
                                    await res
                                last_sent = thinking
                            last_emit = now
                    content = "".join(chunks).strip()
                    final_thinking = self._extract_thinking_text(content)
                    if final_thinking and final_thinking != last_sent:
                        res = on_thinking(final_thinking)
                        if inspect.isawaitable(res):
                            await res
                else:
                    chat_resp = await self.model_service.generate_chat(
                        ChatRequest(
                            messages=messages,
                            model=selection.model,
                            temperature=0.2,  # Low temperature for deterministic planning
                        )
                    )
                    content = chat_resp.message.content.strip()
                    if on_thinking is not None:
                        final_thinking = self._extract_thinking_text(content)
                        if final_thinking:
                            res = on_thinking(final_thinking)
                            if inspect.isawaitable(res):
                                await res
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
