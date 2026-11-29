"""Robust JSON extraction utilities for diverse local LLM outputs."""

from __future__ import annotations

import json
import re
from typing import Any


def clean_llm_text(text: str) -> str:
    """Strip reasoning/thought tags (<think>...</think>) from model outputs."""
    if not text:
        return ""
    # Strip <think>...</think> blocks (case-insensitive, multiline)
    cleaned = re.sub(r"(?is)<think>.*?</think>", "", text)
    # Also handle unclosed <think> if the model got cut off or omitted closing tag
    if "<think>" in cleaned.lower():
        cleaned = re.sub(r"(?is)<think>.*", "", cleaned)
    return cleaned.strip()


def _repair_json_strings(candidate: str) -> str:
    """Repair unescaped double quotes inside JSON string values when standard json.loads fails."""
    out: list[str] = []
    n = len(candidate)
    i = 0
    in_str = False
    is_key = False
    prev_sig = ""
    stack: list[str] = []  # tracks '{' or '['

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
                # Inside an object after '{' or ',', a quoted token is a key; after ':' or '[' it is a value.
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
                else:
                    if nch in ("}", "]") or nch == "":
                        looks_like_end = True
                    elif nch == ",":
                        # After a comma separating object members, the next token must start with '"', '}' or ']'.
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
    
    Handles:
    - Pure JSON strings
    - Markdown fenced blocks (```json ... ``` or ``` ... ```)
    - Reasoning model outputs (<think> tags from DeepSeek R1, etc.)
    - Conversational text preceding or trailing the JSON
    - Trailing commas before closing braces/brackets
    - Unescaped double quotes inside string values
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("Cannot extract JSON from empty text")

    text = clean_llm_text(raw_text)

    # 1. Try direct parsing first
    val = _try_parse_dict(text)
    if val is not None:
        return val

    # 2. Extract from markdown code fences ```json ... ``` or ``` ... ```
    fence_pattern = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
    matches = fence_pattern.findall(text)
    for block in matches:
        val = _try_parse_dict(block.strip())
        if val is not None:
            return val

    # 3. Search for outermost { ... }
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1].strip()
        val = _try_parse_dict(candidate)
        if val is not None:
            return val

    # 4. Fallback: report the exact json.loads error on cleaned text
    try:
        val = json.loads(text)
        if isinstance(val, dict):
            return val
        raise ValueError(f"Extracted JSON is {type(val).__name__}, expected dict")
    except Exception as exc:
        raise ValueError(f"Could not parse valid JSON object from LLM response: {exc}") from exc
