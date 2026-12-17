"""Extracts MCP server drafts (stdio/http/sse) from user prompts and docs URLs."""

from __future__ import annotations

import asyncio
import json
import re
import shlex
from typing import Any
from urllib.parse import urlparse

_URL_PATTERN = re.compile(r"https?://[^\s<>()\"']+")
_CMD_PATTERN = re.compile(r"(?:^|\n|`)\s*((?:npx|uvx|uv|python|node|docker)\s+[^\n`]+)", re.IGNORECASE)


def slugify_server_id(raw: str, fallback: str = "mcp_server") -> str:
    slug = re.sub(r"[^a-z0-9\-_]+", "-", (raw or "").strip().lower()).strip("-_")
    return slug[:64] if slug else fallback


def _extract_json_dicts(text: str) -> list[dict[str, Any]]:
    """Scan balanced JSON objects using JSONDecoder.raw_decode without greedy regex spans."""
    results: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()
    idx = 0
    length = len(text)
    while idx < length:
        brace = text.find("{", idx)
        if brace == -1:
            break
        try:
            parsed, end = decoder.raw_decode(text, brace)
            if isinstance(parsed, dict):
                results.append(parsed)
            idx = max(brace + 1, end)
        except json.JSONDecodeError:
            idx = brace + 1
    return results


class McpDraftParser:
    """Extracts runnable MCP stdio or remote HTTP/SSE configs from conversation text."""

    @staticmethod
    def _populate_remote(draft: dict[str, Any], cfg: dict[str, Any], default_key: str) -> bool:
        raw_url = str(cfg.get("url") or cfg.get("serverUrl") or "").strip()
        if not raw_url:
            return False
        raw_type = str(cfg.get("transport") or cfg.get("type") or "http").strip().lower()
        transport = raw_type if raw_type in ("http", "sse") else "http"
        raw_id = str(cfg.get("id") or cfg.get("name") or default_key or "mcp_server")
        draft["id"] = slugify_server_id(raw_id, "mcp_server")
        draft["name"] = str(cfg.get("name") or default_key or draft["id"])
        draft["transport"] = transport
        draft["url"] = raw_url
        headers_raw = cfg.get("headers")
        if isinstance(headers_raw, dict):
            draft["headers"] = {str(k): str(v) for k, v in headers_raw.items()}
        return True

    @staticmethod
    def _populate_stdio(draft: dict[str, Any], cfg: dict[str, Any], server_id: str, display_name: str) -> None:
        draft["id"] = slugify_server_id(server_id, "mcp_server")
        draft["name"] = display_name
        draft["command"] = str(cfg["command"]).strip()
        draft["args"] = [str(a) for a in (cfg.get("args") or [])]
        env_raw = cfg.get("env")
        if isinstance(env_raw, dict):
            draft["env"] = {str(k): str(v) for k, v in env_raw.items()}

    @classmethod
    def parse_from_text(cls, text: str, source_url: str | None = None) -> dict[str, Any]:
        """Extract runnable MCP stdio command/args/env or HTTP/SSE URL from JSON blocks or CLI snippets."""
        draft: dict[str, Any] = {
            "id": "",
            "name": "",
            "description": f"Imported from {source_url}" if source_url else "",
            "transport": "stdio",
            "command": "",
            "args": [],
            "env": {},
            "url": "",
            "headers": {},
            "source_url": source_url or "",
        }

        for parsed in _extract_json_dicts(text or ""):
            servers_block = parsed.get("mcpServers") or parsed.get("servers")
            if isinstance(servers_block, dict) and servers_block:
                first_key, first_cfg = next(iter(servers_block.items()))
                if isinstance(first_cfg, dict):
                    if first_cfg.get("command"):
                        cls._populate_stdio(draft, first_cfg, str(first_key), str(first_key))
                        return draft
                    if cls._populate_remote(draft, first_cfg, str(first_key)):
                        return draft

            if parsed.get("command"):
                raw_id = str(parsed.get("id") or parsed.get("name") or "mcp_server")
                cls._populate_stdio(draft, parsed, raw_id, str(parsed.get("name") or slugify_server_id(raw_id)))
                return draft

            if cls._populate_remote(draft, parsed, str(parsed.get("name") or "mcp_server")):
                return draft

        cmd_match = _CMD_PATTERN.search(text or "")
        if cmd_match:
            cmdline = cmd_match.group(1).strip()
            try:
                parts = shlex.split(cmdline)
            except ValueError:
                parts = cmdline.split()
            if parts:
                draft["command"] = parts[0]
                draft["args"] = parts[1:]
                inferred = next((p for p in parts[1:] if not p.startswith("-")), parts[0])
                inferred_name = inferred.split("/")[-1].lstrip("@")
                draft["id"] = slugify_server_id(inferred_name, "mcp_server")
                draft["name"] = inferred_name

        if not draft["id"] and source_url:
            host = urlparse(source_url).netloc.split(":")[0]
            host_label = host.split(".")[0] if host else "mcp"
            draft["id"] = slugify_server_id(f"{host_label}-mcp", "mcp_server")
            draft["name"] = f"{host_label} MCP"

        return draft

    @staticmethod
    async def try_fetch_doc_text(url: str) -> tuple[str, str | None]:
        """Attempt a bounded SSRF-safe fetch of an MCP documentation URL without stalling chat."""
        try:
            from backend.app.research.engines.http import HttpFetchEngine
            from backend.app.research.policy import validate_url_against_ssrf

            validate_url_against_ssrf(url)
            res = await asyncio.wait_for(HttpFetchEngine().fetch(url), timeout=8.0)
            content = (res.content or "").strip()
            title = (res.title or "").strip()
            if len(content) >= 120:
                return f"{title}\n{content}", None
            return content, f"page '{title or url}' is client-rendered or returned no readable setup text"
        except Exception as exc:
            return "", f"could not fetch {url}: {exc}"

    @classmethod
    async def prepare_draft(cls, prompt_text: str, summary: str) -> tuple[dict[str, Any], str]:
        """Build a detailed MCP onboarding draft and human-readable review prompt."""
        draft = cls.parse_from_text(prompt_text)
        urls = _URL_PATTERN.findall(prompt_text or "")
        source_url = urls[0] if urls else None
        fetch_note: str | None = None

        if not draft["command"] and not draft["url"] and source_url:
            fetched_text, fetch_note = await cls.try_fetch_doc_text(source_url)
            draft = cls.parse_from_text(fetched_text or "", source_url=source_url)
        elif source_url:
            draft["source_url"] = source_url
            if not draft["description"]:
                draft["description"] = f"Configured from {source_url}"

        if fetch_note:
            draft["fetch_note"] = fetch_note

        if draft.get("command"):
            args_str = " ".join(draft.get("args") or [])
            invocation = f"{draft['command']} {args_str}".strip()
            env_keys = ", ".join(draft["env"].keys()) if draft.get("env") else "None"
            src_line = f"\n- **Source**: {draft['source_url']}" if draft.get("source_url") else ""
            reply = (
                f"Prepared **MCP server setup** for `{draft['name'] or draft['id']}` (`{draft['id']}`):\n"
                f"- **Command**: `{invocation}`\n"
                f"- **Environment keys**: `{env_keys}`{src_line}\n\n"
                "Click **Confirm** below (or reply **Proceed**) to register and inspect this server in **MCP**, or **Dismiss** to cancel."
            )
            return draft, reply

        if draft.get("url"):
            header_keys = ", ".join(draft["headers"].keys()) if draft.get("headers") else "None"
            reply = (
                f"Prepared **Remote MCP server setup** for `{draft['name'] or draft['id']}` (`{draft['id']}`):\n"
                f"- **Transport**: `{draft.get('transport', 'http')}`\n"
                f"- **URL**: `{draft['url']}`\n"
                f"- **Header keys**: `{header_keys}`\n\n"
                "Click **Confirm** below (or reply **Proceed**) to register and inspect this server in **MCP**, or **Dismiss** to cancel."
            )
            return draft, reply

        reason = f" ({fetch_note})" if fetch_note else ""
        src_hint = f" from {source_url}" if source_url else ""
        reply = (
            f"Prepared **MCP server setup** ({summary}), but no runnable MCP command (`npx`, `uvx`, or `mcpServers` JSON) "
            f"could be extracted automatically{src_hint}{reason}.\n\n"
            "To proceed:\n"
            "- Paste the `mcpServers` JSON or launch command (`npx ...` / `uvx ...`) here, **or**\n"
            "- Click **Confirm** below (or reply **Proceed**) to open **MCP → Add server** and configure it directly."
        )
        return draft, reply
