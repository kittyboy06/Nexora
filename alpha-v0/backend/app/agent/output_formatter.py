"""Deterministic tool output formatting and internal reference abstraction helpers."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from backend.app.models.agent import StepResult, StepStatus

_UNTRUSTED_TAG_RE = re.compile(r"</?untrusted_web_evidence[^>]*>", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json|python)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)
_DICT_REPR_PREFIX_RE = re.compile(r"^\{\s*['\"][a-zA-Z0-9_]+['\"]\s*:")
_QUARANTINE_REF_RE = re.compile(r"\bdata/quarantine/task_[A-Za-z0-9_-]+/")
_TASK_ID_REF_RE = re.compile(r"\btask_[A-Za-z0-9_-]+\b")


def clean_evidence_text(text: str) -> str:
    """Strip internal `<untrusted_web_evidence>` tags from tool output text."""
    return _UNTRUSTED_TAG_RE.sub("", text).strip()


def abstract_internal_refs(value: str) -> str:
    """Replace internal task IDs and quarantine subpaths with user-safe labels."""
    cleaned = _QUARANTINE_REF_RE.sub("quarantine storage/", value)
    return _TASK_ID_REF_RE.sub("work-item", cleaned)


def looks_like_raw_json_or_dict(text: str) -> bool:
    """Return True if text appears to be raw JSON or a serialized Python dict/list repr."""
    s = (text or "").strip()
    if not s:
        return False
    if s.startswith("```"):
        s = _CODE_FENCE_RE.sub("", s).strip()
    if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
        try:
            json.loads(s)
            return True
        except Exception:
            pass
        try:
            if isinstance(ast.literal_eval(s), (dict, list)):
                return True
        except Exception:
            pass
    return bool(_DICT_REPR_PREFIX_RE.match(s))


def format_dict_as_text(prompt: str, tool_name: str, data: dict[str, Any]) -> str:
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
                d for d in dirs if str(d.get("name", "")) not in {"$RECYCLE.BIN", "System Volume Information"}
            ] or dirs
            if not visible_dirs:
                return f"No folders were found in `{loc}`."
            lines = [f"Here are the folders in `{loc}` ({len(visible_dirs)} total):"]
            lines.extend(f"- **{d.get('name')}**" for d in visible_dirs[:40])
            return "\n".join(lines)
        lines = [f"Contents of `{loc}` ({len(entries)} items):"]
        lines.extend(f"- **{d.get('name')}/** (Folder)" for d in dirs[:25])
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

    lines = []
    for k, v in data.items():
        if v in (None, "", []):
            continue
        label = k.replace("_", " ").capitalize()
        if isinstance(v, list):
            preview = ", ".join(
                str(x.get("name") or x.get("title") or x) if isinstance(x, dict) else str(x)
                for x in v[:10]
            )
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
            sections.append(format_dict_as_text(prompt, res.tool_name, out))
        elif isinstance(out, list):
            items = [
                str(x.get("name") or x.get("title") or x) if isinstance(x, dict) else str(x)
                for x in out[:20]
            ]
            sections.append(
                "\n".join(f"- {item}" for item in items) if items else f"Completed `{res.tool_name}` (0 items)."
            )
        else:
            cleaned = clean_evidence_text(str(out))
            if looks_like_raw_json_or_dict(cleaned):
                try:
                    parsed = json.loads(cleaned)
                except Exception:
                    try:
                        parsed = ast.literal_eval(cleaned)
                    except Exception:
                        parsed = None
                if isinstance(parsed, dict):
                    sections.append(format_dict_as_text(prompt, res.tool_name, parsed))
                    continue
            sections.append(cleaned[:1800])

    if (
        len(sections) > 1
        and sections[-1]
        and not succeeded[-1].tool_name.startswith(("file_list", "file_search", "desktop_list"))
    ):
        return sections[-1]
    return "\n\n".join(s for s in sections if s) or None
