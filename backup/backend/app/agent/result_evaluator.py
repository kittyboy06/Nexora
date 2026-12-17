import json
import logging
from typing import Any
from pydantic import BaseModel, Field

from backend.app.agent.output_formatter import (
    abstract_internal_refs,
    clean_evidence_text,
    format_tool_outputs_as_text,
    looks_like_raw_json_or_dict,
)
from backend.app.agent.planner import compact_tool_specs, prioritize_specs_by_rag
from backend.app.core.guard import InferenceGuard
from backend.app.core.json_utils import extract_json_object
from backend.app.models.agent import AgentTask, PlanStep, StepResult, StepStatus, ToolCall
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.services.model_provider import ModelProvider
from backend.app.tools.registry import ToolRegistry

logger = logging.getLogger("nexora.result_evaluator")

__all__ = [
    "RecoveryDecision",
    "ResultEvaluator",
    "format_tool_outputs_as_text",
    "looks_like_raw_json_or_dict",
]


class RecoveryDecision(BaseModel):
    can_recover: bool = Field(..., description="Whether execution can be recovered with a revised tool call or safe skip")
    explanation: str = Field(..., description="Rationale for the recovery decision")
    revised_tool_call: ToolCall | None = Field(default=None, description="Revised tool call if recoverable")
    skip_step: bool = Field(
        default=False,
        description="True when a redundant trailing read/list step failed after prior steps already gathered evidence",
    )


EVALUATOR_PROMPT = """You are NEXORA's Execution Result Evaluator.
A tool execution has failed after retries. Analyze the failure and determine if the step can be recovered with revised arguments, skipped because prior steps already gathered sufficient evidence, or if the task should abort.

Task Goal: {goal}
Prior Succeeded Steps: {prior_succeeded}
Failed Step: {step_description}
Tool Called: {tool_name}
Tool Arguments: {arguments}
Error Message: {error_message}

Guidance:
- If the failed step tried to access a fabricated local path (such as "repo", "src/read_webpage.py", "scripts/summarize_results.py"), called a print/echo command (`echo`), or a redundant trailing `file_*`/`terminal_run_*` step failed AFTER prior steps ALREADY completed the user's goal, you MUST set `"can_recover": true, "skip_step": true, "revised_tool_call": null`! Never write "can be skipped" in `explanation` while setting `"can_recover": false` or `"skip_step": false`.
- If a revised web or file tool call can retrieve missing data, set "can_recover": true, "skip_step": false, and provide "revised_tool_call".
- If a local `file_read`, `file_read_document`, `file_list`, or `file_search` step failed because a file/README does not exist locally (e.g. "does not exist", "not found"), and `Prior Succeeded Steps` already discovered items (such as model filenames, folders, libraries, or tools) and `web_search` is available, you MUST set `"can_recover": true, "skip_step": false` and provide `"revised_tool_call": {{"tool_name": "web_search", "arguments": {{"query": "<concise search query using discovered names and task goal>"}}}}` to retrieve information online instead of failing!

Available Tools:
{tools_spec}

Respond with valid JSON adhering to this schema:
{{
  "can_recover": true / false,
  "skip_step": true / false,
  "explanation": "Why this can or cannot be recovered",
  "revised_tool_call": {{
    "tool_name": "tool_name",
    "arguments": {{ ... }}
  }} or null
}}
"""


class ResultEvaluator:
    """Evaluates failed tool execution logs and queries local model for recovery suggestions."""

    def __init__(
        self,
        model_service: ModelProvider,
        registry: ToolRegistry,
        guard: InferenceGuard,
        rag_service: Any | None = None,
    ):
        self.model_service = model_service
        self.registry = registry
        self.guard = guard
        self.rag_service = rag_service

    async def evaluate_failure(
        self,
        task: AgentTask,
        step: PlanStep,
        result: StepResult,
    ) -> RecoveryDecision:
        """Prompt LLM to evaluate failure trace and recommend recovery action."""
        prior_succeeded = [
            f"{r.tool_name} ({str(r.output)[:240]})"
            for r in (task.execution_trace or [])
            if r.status == StepStatus.SUCCEEDED and r.output not in (None, "")
        ]
        specs = prioritize_specs_by_rag(
            self.registry.get_specs(),
            self.rag_service,
            f"{task.prompt} {step.description} {result.error or ''}",
            top_k=10,
        )
        prompt = EVALUATOR_PROMPT.format(
            goal=task.plan.goal if task.plan else task.prompt,
            prior_succeeded="; ".join(prior_succeeded) if prior_succeeded else "None",
            step_description=step.description,
            tool_name=step.tool_call.tool_name,
            arguments=json.dumps(step.tool_call.arguments),
            error_message=result.error or "Unknown failure",
            tools_spec=compact_tool_specs(specs),
        )

        messages = [
            ChatMessage(role="system", content="You are a strict technical evaluator. Output ONLY the JSON object immediately."),
            ChatMessage(role="user", content=prompt),
        ]

        try:
            async with self.guard.acquire():
                resp = await self.model_service.generate_chat(
                    ChatRequest(
                        messages=messages,
                        model=task.routing.model if task.routing else None,
                        temperature=0.1,
                    )
                )

            data = extract_json_object(resp.message.content.strip())
            return RecoveryDecision(**data)
        except Exception as exc:
            logger.warning("Result evaluator failed to parse LLM recovery response: %s", exc)
            err_lower = (result.error or "").lower()
            if (
                prior_succeeded
                and step.tool_call.tool_name in ("file_read", "file_read_document", "file_search")
                and any(k in err_lower for k in ("does not exist", "not found"))
                and self.registry.get("web_search") is not None
            ):
                query = self._build_fallback_web_query(task.prompt, prior_succeeded)
                return RecoveryDecision(
                    can_recover=True,
                    skip_step=False,
                    explanation="Local file not found; pivoting to web_search using gathered evidence.",
                    revised_tool_call=ToolCall(tool_name="web_search", arguments={"query": query}),
                )
            return RecoveryDecision(
                can_recover=False,
                explanation=f"Automatic failure recovery could not be formulated: {exc}",
                revised_tool_call=None,
            )

    @staticmethod
    def _build_fallback_web_query(prompt: str, prior_succeeded: list[str]) -> str:
        import re
        names = re.findall(r"[\w.\-]+\.gguf", " ".join(prior_succeeded), re.IGNORECASE)
        if names:
            unique = list(dict.fromkeys(names))[:4]
            return " ".join(unique) + " capabilities specifications"
        return f"{prompt[:120]} specifications capabilities".strip()

    _DETERMINISTIC_TEXT_TOOLS = frozenset({
        "file_list", "file_search", "file_copy", "file_move", "file_rename",
        "file_delete", "file_create", "file_edit", "file_compress",
        "file_extract_archive", "file_write_xlsx",
    })

    async def synthesize_result(self, task: AgentTask) -> str | None:
        """Synthesize a conversational, ChatGPT/Claude-style answer grounded in relevant tool outputs."""
        succeeded_steps = [
            res for res in (task.execution_trace or [])
            if res.status == StepStatus.SUCCEEDED and res.output not in (None, "")
        ]
        if not succeeded_steps:
            return None

        if len(succeeded_steps) == 1 and succeeded_steps[0].tool_name in self._DETERMINISTIC_TEXT_TOOLS:
            return format_tool_outputs_as_text(task.prompt, succeeded_steps)

        evidence_blocks: list[str] = []
        total_chars = 0
        for res in succeeded_steps:
            raw_text = (
                clean_evidence_text(res.output)
                if isinstance(res.output, str)
                else json.dumps(res.output, ensure_ascii=False, indent=2)
            ).strip()
            if not raw_text:
                continue
            snippet = raw_text[:3500]
            block = f"[Step {res.step_id} - {res.tool_name}]\n{snippet}"
            if total_chars + len(block) > 9000 and evidence_blocks:
                break
            evidence_blocks.append(block)
            total_chars += len(block)

        if not evidence_blocks:
            return None

        messages = [
            ChatMessage(
                role="system",
                content=(
                    "You are NEXORA's conversational assistant (like ChatGPT or Claude). "
                    "Write a helpful, clear natural-language response in clean Markdown answering the user's request based ONLY on the tool outputs.\n"
                    "STRICT RULES:\n"
                    "1. Output ONLY the final user-facing Markdown response directly (do NOT include 'Thinking Process:', self-correction notes, or drafting plans). NEVER output raw JSON objects, Python dicts ({'key': ...}), code-fenced JSON, or internal XML tags.\n"
                    "2. Evaluate relevance: include ONLY the items/facts from tool outputs that directly answer the user's request (for example, if asked for folders, list folders clearly and omit unrelated files or noisy metadata).\n"
                    "3. If a search or lookup returned empty results or 'No search results found', state that clearly and honestly in plain English — NEVER invent facts or emit vague 1-3 word titles like 'Benchmark summary'.\n"
                    "4. Keep high-level data abstraction: NEVER include internal task IDs (like task_1 or task_abc123) or raw internal paths like data/quarantine/task_1/."
                ),
            ),
            ChatMessage(
                role="user",
                content=(
                    f"User Request: {task.prompt}\n\n"
                    f"Collected Tool Outputs:\n\n" + "\n\n---\n\n".join(evidence_blocks)
                ),
            ),
        ]

        try:
            async with self.guard.acquire():
                resp = await self.model_service.generate_chat(
                    ChatRequest(
                        messages=messages,
                        model=task.routing.model if task.routing else None,
                        temperature=0.2,
                    )
                )
            raw_content = (resp.message.content or "").strip()
            if "</think>" in raw_content:
                after_think = raw_content.split("</think>", 1)[1].strip()
                if after_think:
                    raw_content = after_think
            text = abstract_internal_refs(clean_evidence_text(raw_content))
            if not text or looks_like_raw_json_or_dict(text) or len(text.split()) < 4:
                return abstract_internal_refs(format_tool_outputs_as_text(task.prompt, succeeded_steps) or "")
            return text
        except Exception as exc:
            logger.warning("Result synthesis fallback for task %s: %s", task.task_id, exc)
            return abstract_internal_refs(format_tool_outputs_as_text(task.prompt, succeeded_steps) or "")
