"""Robust JSON, frontmatter, schema, and atomic file persistence utilities."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4


def clean_llm_text(text: str) -> str:
    """Strip reasoning/thought tags (<think>...</think>) from model outputs."""
    if not text:
        return ""
    cleaned = re.sub(r"(?is)<think>.*?</think>", "", text)
    if "<think>" in cleaned.lower():
        cleaned = re.sub(r"(?is)<think>.*", "", cleaned)
    return cleaned.strip()


def read_json_file(path: Path, default: Any = None) -> Any:
    """Read and parse a JSON file, returning `default` if missing or invalid."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json_atomic(
    path: Path,
    payload: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    default: Any = str,
) -> None:
    """Atomically write JSON payload to `path` using a temporary sibling file and replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{uuid4().hex[:8]}.tmp")
    try:
        serialized = json.dumps(payload, indent=indent, ensure_ascii=ensure_ascii, default=default)
        tmp_path.write_text(serialized, encoding="utf-8")
        tmp_path.replace(path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def parse_markdown_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    """Extract YAML frontmatter metadata and Markdown body from a document."""
    text = raw_text or ""
    if not text.startswith("---"):
        return {}, text

    lines = text.splitlines()
    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx == -1:
        return {}, text

    import yaml

    fm_raw = "\n".join(lines[1:end_idx])
    try:
        meta = yaml.safe_load(fm_raw) or {}
    except yaml.YAMLError:
        try:
            docs = [doc for doc in yaml.safe_load_all(fm_raw) if isinstance(doc, dict)]
            meta = docs[0] if docs else {}
        except yaml.YAMLError:
            meta = {}
    if not isinstance(meta, dict):
        meta = {}
    body = "\n".join(lines[end_idx + 1 :]).lstrip()
    return meta, body


def extract_schema_type(prop_schema: dict[str, Any], default: str = "any") -> str:
    """Extract a readable type name from JSON Schema property definitions (supporting anyOf)."""
    if not isinstance(prop_schema, dict):
        return default
    direct = prop_schema.get("type")
    if direct:
        return str(direct)
    any_of = prop_schema.get("anyOf")
    if isinstance(any_of, list):
        types = [str(sub["type"]) for sub in any_of if isinstance(sub, dict) and sub.get("type") and sub.get("type") != "null"]
        if types:
            return "|".join(types)
    return default


def parse_json_or_literal(raw_text: str) -> Any:
    """Parse JSON or Python literal strings safely, returning None when neither parses."""
    stripped = (raw_text or "").strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except Exception:
        pass
    try:
        return ast.literal_eval(stripped)
    except Exception:
        return None


def _repair_json_strings(candidate: str) -> str:
    """Repair unescaped double quotes inside JSON string values when standard json.loads fails."""
    out: list[str] = []
    n = len(candidate)
    i = 0
    in_str = False
    is_key = False
    prev_sig = ""
    stack: list[str] = []

    def _next_non_ws(pos: int) -> tuple[int, str]:
        while pos < n and candidate[pos].isspace():
            pos += 1
        return pos, (candidate[pos] if pos < n else "")

    while i < n:
        ch = candidate[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
                is_key = (not stack or stack[-1] == "{") and prev_sig in ("{", ",", "")
            elif ch in "{[":
                stack.append(ch)
                prev_sig = ch
            elif ch in "}]":
                if stack:
                    stack.pop()
                prev_sig = ch
            elif not ch.isspace():
                prev_sig = ch
            i += 1
        else:
            if ch == "\\" and i + 1 < n:
                out.append(ch)
                out.append(candidate[i + 1])
                i += 2
            elif ch == '"':
                npos, nch = _next_non_ws(i + 1)
                if is_key:
                    looks_like_end = nch == ":"
                elif nch in ("}", "]") or nch == "":
                    looks_like_end = True
                elif nch == ",":
                    if not stack or stack[-1] == "{":
                        _, nnch = _next_non_ws(npos + 1)
                        looks_like_end = nnch in ('"', "}", "")
                    else:
                        looks_like_end = True
                else:
                    looks_like_end = False

                if looks_like_end:
                    out.append('"')
                    in_str = False
                    prev_sig = '"'
                else:
                    out.append('\\"')
                i += 1
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def _try_parse_dict(candidate: str) -> dict[str, Any] | None:
    """Attempt parsing a JSON object with trailing-comma, strict=False, and unescaped-quote repair."""
    attempts = [candidate]
    no_trailing = re.sub(r",\s*([}\]])", r"\1", candidate)
    if no_trailing != candidate:
        attempts.append(no_trailing)
    repaired = _repair_json_strings(no_trailing)
    if repaired != no_trailing:
        attempts.append(repaired)
    for text_variant in attempts:
        for strict_flag in (True, False):
            try:
                val = json.loads(text_variant, strict=strict_flag)
                if isinstance(val, dict):
                    return val
            except json.JSONDecodeError:
                continue
    return None


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """
    Extract and parse a JSON dictionary from arbitrary LLM output.

    Handles pure JSON, markdown fences, <think> tags, surrounding prose,
    trailing commas, and unescaped double quotes inside string values.
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("Cannot extract JSON from empty text")

    text = clean_llm_text(raw_text)

    val = _try_parse_dict(text)
    if val is not None:
        return val

    fence_pattern = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
    for block in fence_pattern.findall(text):
        val = _try_parse_dict(block.strip())
        if val is not None:
            return val

    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1].strip()
        val = _try_parse_dict(candidate)
        if val is not None:
            return val

    try:
        val = json.loads(text)
        if isinstance(val, dict):
            return val
        raise ValueError(f"Extracted JSON is {type(val).__name__}, expected dict")
    except Exception as exc:
        raise ValueError(f"Could not parse valid JSON object from LLM response: {exc}") from exc
