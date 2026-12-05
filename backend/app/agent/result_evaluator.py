import ast
import json
import logging
import re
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

_UNTRUSTED_TAG_RE = re.compile(r"</?untrusted_web_evidence[^>]*>", re.IGNORECASE)


def looks_like_raw_json_or_dict(text: str) -> bool:
    """Return True if text appears to be raw JSON or a serialized Python dict/list repr."""
    s = (text or "").strip()
    if not s:
        return False
    if s.startswith("```"):
        inner = re.sub(r"^```(?:json|python)?\s*|\s*```$", "", s, flags=re.IGNORECASE | re.DOTALL).strip()
        s = inner
    if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
        try:
            json.loads(s)
            return True
        except Exception:
            pass
        try:
            parsed = ast.literal_eval(s)
            if isinstance(parsed, (dict, list)):
                return True
        except Exception:
            pass
    # Also catch truncated dict/list reprs like "{'path': 'D:\\', 'count': 9, 'entries': ["
    if re.match(r"^\{\s*['\"][a-zA-Z0-9_]+['\"]\s*:", s):
        return True
    return False


def _clean_evidence_text(text: str) -> str:
    return _UNTRUSTED_TAG_RE.sub("", text).strip()


def _format_dict_as_text(prompt: str, tool_name: str, data: dict[str, Any]) -> str:
    """Format a structured tool dict into concise human-readable Markdown prose/bullets."""
    p_low = (prompt or "").lower()
    folders_only = any(w in p_low for w in ("folder", "folders", "directory", "directories")) and "file" not in p_low

    if "entries" in data and isinstance(data["entries"], list):
        loc = data.get("path") or "."
        entries = data["entries"]
        dirs = [e for e in entries if isinstance(e, dict) and e.get("is_dir")]
        files = [e for e in entries if isinstance(e, dict) and not e.get("is_dir")]
        if folders_only:
            visible_dirs = [
                d for d in dirs
                if str(d.get("name", "")) not in {"$RECYCLE.BIN", "System Volume Information"}
            ] or dirs
            if not visible_dirs:
                return f"No folders were found in `{loc}`."
            lines = [f"Here are the folders in `{loc}` ({len(visible_dirs)} total):"]
            for d in visible_dirs[:40]:
                lines.append(f"- **{d.get('name')}**")
            return "\n".join(lines)
        lines = [f"Contents of `{loc}` ({len(entries)} items):"]
        for d in dirs[:25]:
            lines.append(f"- **{d.get('name')}/** (Folder)")
        for f in files[:25]:
            sz = f.get("size_bytes")
            sz_txt = f", {sz} bytes" if isinstance(sz, int) else ""
            lines.append(f"- `{f.get('name')}` (File{sz_txt})")
        return "\n".join(lines)

    if "matches" in data and isinstance(data["matches"], list):
        matches = data["matches"]
        if not matches:
            return f"No matching files found for pattern `{data.get('pattern', '')}`."
        lines = [f"Found {len(matches)} matching file(s):"]
        for m in matches[:30]:
            label = (m.get("path") or m.get("name") or str(m)) if isinstance(m, dict) else str(m)
            lines.append(f"- `{label}`")
        return "\n".join(lines)

    lines: list[str] = []
    for k, v in data.items():
        if v in (None, "", []):
            continue
        label = k.replace("_", " ").capitalize()
        if isinstance(v, list):
            preview = ", ".join(str(x.get("name") or x.get("title") or x) if isinstance(x, dict) else str(x) for x in v[:10])
            suffix = f" (+{len(v) - 10} more)" if len(v) > 10 else ""
            lines.append(f"- **{label}:** {preview}{suffix}")
        elif isinstance(v, dict):
            inner = ", ".join(f"{ik}: {iv}" for ik, iv in list(v.items())[:8])
            lines.append(f"- **{label}:** {inner}")
        else:
            val_str = str(v).strip()
            if len(val_str) > 600:
                val_str = val_str[:600].rstrip() + "..."
            lines.append(f"- **{label}:** {val_str}")
    return "\n".join(lines) if lines else f"Completed `{tool_name}` cleanly."


def format_tool_outputs_as_text(prompt: str, trace: list[StepResult]) -> str | None:
    """Build clean natural-language Markdown summary directly from succeeded trace steps."""
    succeeded = [
        r for r in (trace or [])
        if r.status == StepStatus.SUCCEEDED and r.output not in (None, "")
    ]
    if not succeeded:
        return None

    sections: list[str] = []
    for res in succeeded[-3:]:
        out = res.output
        if isinstance(out, dict):
            sections.append(_format_dict_as_text(prompt, res.tool_name, out))
        elif isinstance(out, list):
            items = [str(x.get("name") or x.get("title") or x) if isinstance(x, dict) else str(x) for x in out[:20]]
            sections.append("\n".join(f"- {item}" for item in items) if items else f"Completed `{res.tool_name}` (0 items).")
        else:
            cleaned = _clean_evidence_text(str(out))
            if looks_like_raw_json_or_dict(cleaned):
                try:
                    parsed = json.loads(cleaned)
                except Exception:
                    try:
                        parsed = ast.literal_eval(cleaned)
                    except Exception:
                        parsed = None
                if isinstance(parsed, dict):
                    sections.append(_format_dict_as_text(prompt, res.tool_name, parsed))
                    continue
            sections.append(cleaned[:1800])

    # Avoid duplicating redundant earlier step text if last step already captures final result cleanly
    if len(sections) > 1 and sections[-1] and not succeeded[-1].tool_name.startswith(("file_list", "file_search", "desktop_list")):
        return sections[-1]
    return "\n\n".join(s for s in sections if s) or None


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
        specs = self.registry.get_specs()
        if self.rag_service is not None and hasattr(self.rag_service, "recommend_tools"):
            try:
                rec_query = f"{task.prompt} {step.description} {result.error or ''}"
                hits = self.rag_service.recommend_tools(rec_query, top_k=10)
                rank_map = {h.source_id: idx for idx, h in enumerate(hits)}
                specs = sorted(specs, key=lambda s: (0, rank_map[s["name"]]) if s.get("name") in rank_map else (1, 0))
            except Exception:
                pass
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
                _clean_evidence_text(res.output)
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
                    "1. Output natural conversational prose and/or Markdown bullet lists. NEVER output raw JSON objects, Python dicts ({'key': ...}), code-fenced JSON, or internal XML tags.\n"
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

        def _abstract_internal_refs(value: str) -> str:
            cleaned = re.sub(r"\bdata/quarantine/task_[A-Za-z0-9_-]+/", "quarantine storage/", value)
            cleaned = re.sub(r"\btask_[A-Za-z0-9_-]+\b", "work-item", cleaned)
            return cleaned

        try:
            async with self.guard.acquire():
                resp = await self.model_service.generate_chat(
                    ChatRequest(
                        messages=messages,
                        model=task.routing.model if task.routing else None,
                        temperature=0.2,
                    )
                )
            text = _abstract_internal_refs(_clean_evidence_text((resp.message.content or "").strip()))
            # Reject raw JSON/dict dumps, empty replies, or ultra-short uninformative stubs
            if (
                not text
                or looks_like_raw_json_or_dict(text)
                or len(text.split()) < 4
            ):
                return _abstract_internal_refs(format_tool_outputs_as_text(task.prompt, succeeded_steps))
            return text
        except Exception as exc:
            logger.warning("Result synthesis fallback for task %s: %s", task.task_id, exc)
            return _abstract_internal_refs(format_tool_outputs_as_text(task.prompt, succeeded_steps))
