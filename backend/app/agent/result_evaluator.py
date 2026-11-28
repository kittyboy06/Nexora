import json
import logging
from typing import Any
from pydantic import BaseModel, Field

from backend.app.agent.planner import compact_tool_specs
from backend.app.core.guard import InferenceGuard
from backend.app.core.json_utils import extract_json_object
from backend.app.models.agent import AgentTask, PlanStep, StepResult, StepStatus, ToolCall
from backend.app.models.chat import ChatMessage, ChatRequest
from backend.app.services.model_provider import ModelProvider
from backend.app.tools.registry import ToolRegistry

logger = logging.getLogger("nexora.result_evaluator")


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
- If the failed step tried to access a fabricated local path (such as "repo", "src/read_webpage.py", or a remote filename) or a redundant `file_*`/`terminal_run_script` step failed AFTER prior `web_fetch`/`web_search` steps already retrieved the required webpage content, set "can_recover": true, "skip_step": true, "revised_tool_call": null.
- If a revised web tool call (e.g., web_fetch on a cleaned URL without .git) can retrieve missing data, set "can_recover": true, "skip_step": false, and provide "revised_tool_call".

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
    ):
        self.model_service = model_service
        self.registry = registry
        self.guard = guard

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
        prompt = EVALUATOR_PROMPT.format(
            goal=task.plan.goal if task.plan else task.prompt,
            prior_succeeded="; ".join(prior_succeeded) if prior_succeeded else "None",
            step_description=step.description,
            tool_name=step.tool_call.tool_name,
            arguments=json.dumps(step.tool_call.arguments),
            error_message=result.error or "Unknown failure",
            tools_spec=compact_tool_specs(self.registry.get_specs()),
        )

        messages = [
            ChatMessage(role="system", content="You are a strict technical evaluator. Output JSON only."),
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
            return RecoveryDecision(
                can_recover=False,
                explanation=f"Automatic failure recovery could not be formulated: {exc}",
                revised_tool_call=None,
            )

    async def synthesize_result(self, task: AgentTask) -> str | None:
        """Synthesize a concise final explanation/answer grounded in succeeded tool outputs."""
        evidence_blocks: list[str] = []
        total_chars = 0
        for res in task.execution_trace:
            if res.status != StepStatus.SUCCEEDED or res.output in (None, ""):
                continue
            raw_text = (
                res.output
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
                    "You are NEXORA's Result Synthesizer. Answer the user's request clearly and directly based ONLY "
                    "on the provided tool outputs. Ignore navigation chrome or login boilerplate and do not invent facts."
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
            text = (resp.message.content or "").strip()
            return text or None
        except Exception as exc:
            logger.warning("Result synthesis skipped for task %s: %s", task.task_id, exc)
            return None
