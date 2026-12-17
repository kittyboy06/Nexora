"""Capability RAG synchronization and recommendation for Tools, MCP Servers, and Skills."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.app.core.json_utils import extract_schema_type
from backend.app.rag.models import RagSearchHit, RagSourceType


class RagCapabilitySync:
    """Indexes and retrieves Tools, MCP servers, and Skills via RagService."""

    def __init__(self, rag_service: Any) -> None:
        self.rag = rag_service

    @staticmethod
    def format_tool_doc(tool: Any, registry: Any) -> tuple[str, dict[str, Any]]:
        """Render a Tool instance into rich searchable text + metadata for RAG."""
        source, source_id = (
            registry.infer_source(tool) if hasattr(registry, "infer_source") else ("native", None)
        )
        category = registry.infer_category(tool) if hasattr(registry, "infer_category") else ""
        risk = (
            registry.get_effective_risk(tool).value
            if hasattr(registry, "get_effective_risk")
            else tool.risk_level.value
        )
        spec = tool.get_spec() if hasattr(tool, "get_spec") else {}
        params = spec.get("parameters") or {}
        props = params.get("properties") or {}
        required = set(params.get("required") or [])

        param_lines: list[str] = []
        for pname, pspec in props.items():
            ptype = extract_schema_type(pspec) if isinstance(pspec, dict) else "any"
            req_tag = "required" if pname in required else "optional"
            pdesc = (pspec.get("description") or "").strip() if isinstance(pspec, dict) else ""
            param_lines.append(f"- {pname} ({ptype}, {req_tag}): {pdesc}" if pdesc else f"- {pname} ({ptype}, {req_tag})")

        readable_name = tool.name.replace("_", " ")
        lines = [
            f"Tool: {tool.name} ({readable_name})",
            f"Category: {category}",
            f"Source: {source}" + (f" ({source_id})" if source_id else ""),
            f"Risk Level: {risk}",
            f"Description: {(tool.description or '').strip()}",
        ]
        if param_lines:
            lines.append("Parameters:")
            lines.extend(param_lines)

        meta = {
            "tool_name": tool.name,
            "category": category,
            "source": source,
            "source_id": source_id,
            "risk_level": risk,
            "parameters": list(props.keys()),
        }
        return "\n".join(lines), meta

    def sync_single_tool(self, tool: Any, registry: Any) -> None:
        """Index or remove a single tool in RAG when registered/updated/disabled."""
        if tool is None or not getattr(tool, "name", None):
            return
        if hasattr(registry, "is_enabled") and not registry.is_enabled(tool.name):
            self.rag.delete_by_source(RagSourceType.TOOL, tool.name)
            return
        doc_text, meta = self.format_tool_doc(tool, registry)
        self.rag.ingest_text(
            source_type=RagSourceType.TOOL,
            source_id=tool.name,
            title=tool.name,
            text=doc_text,
            metadata=meta,
        )

    def _sync_collection(
        self,
        source_type: RagSourceType,
        records: Iterable[tuple[str, str, str, dict[str, Any]]],
    ) -> dict[str, int]:
        """Synchronize an arbitrary capability collection and prune stale documents."""
        active_ids: set[str] = set()
        indexed = 0
        skipped = 0

        for source_id, title, text, meta in records:
            active_ids.add(source_id)
            res = self.rag.ingest_text(
                source_type=source_type,
                source_id=source_id,
                title=title,
                text=text,
                metadata=meta,
            )
            if res.skipped_unchanged:
                skipped += 1
            else:
                indexed += 1

        removed = 0
        for existing in self.rag.list_documents(source_type=source_type.value, limit=10_000):
            if existing.source_id not in active_ids and self.rag.delete_document(existing.doc_id):
                removed += 1
        return {"indexed": indexed, "skipped": skipped, "removed": removed}

    def sync_tools(self, registry: Any) -> dict[str, int]:
        if registry is None:
            return {"indexed": 0, "skipped": 0, "removed": 0}
        tools = registry.list_tools() if hasattr(registry, "list_tools") else []
        items = []
        for tool in tools:
            if hasattr(registry, "is_enabled") and not registry.is_enabled(tool.name):
                continue
            doc_text, meta = self.format_tool_doc(tool, registry)
            items.append((tool.name, tool.name, doc_text, meta))
        return self._sync_collection(RagSourceType.TOOL, items)

    def sync_mcp_servers(self, mcp_registry: Any) -> dict[str, int]:
        if mcp_registry is None or not hasattr(mcp_registry, "list_servers"):
            return {"indexed": 0, "skipped": 0, "removed": 0}
        items = []
        for rec in mcp_registry.list_servers():
            cfg = rec.config
            if not getattr(cfg, "is_enabled", True):
                continue
            tool_lines = [
                f"- mcp__{cfg.id}__{t.name}: {t.description or 'MCP tool'}"
                for t in (rec.advertised_tools or [])
            ]
            status_val = getattr(rec.status, "value", str(rec.status))
            lines = [
                f"MCP Server: {cfg.name} (id={cfg.id})",
                f"Transport: {cfg.transport}, Status: {status_val}, Approved: {cfg.is_approved}",
                f"Description: {(cfg.description or '').strip()}",
            ]
            if cfg.url:
                lines.append(f"URL: {cfg.url}")
            if tool_lines:
                lines.append(f"Advertised Tools ({len(tool_lines)}):")
                lines.extend(tool_lines)
            items.append((
                cfg.id,
                f"MCP: {cfg.name} ({cfg.id})",
                "\n".join(lines),
                {
                    "server_id": cfg.id,
                    "status": status_val,
                    "transport": cfg.transport,
                    "tool_count": len(tool_lines),
                },
            ))
        return self._sync_collection(RagSourceType.MCP, items)

    def sync_skills(self, skill_manager: Any) -> dict[str, int]:
        if skill_manager is None or not hasattr(skill_manager, "list_skills"):
            return {"indexed": 0, "skipped": 0, "removed": 0}
        items = []
        for summary in skill_manager.list_skills(enabled_only=True):
            bundle = skill_manager.get_skill(summary.id)
            if not bundle or not bundle.is_valid or not bundle.is_enabled:
                continue
            m = bundle.manifest
            text = (
                f"Skill: {m.name} (id={m.id}, v{m.version})\n"
                f"Description: {m.description}\n"
                f"Tags: {', '.join(m.tags or [])}\n"
                f"Target Roles: {', '.join(m.target_roles or [])}\n"
                f"Required Tools: {', '.join(m.required_tools or [])}\n\n"
                f"{bundle.instructions}"
            )
            items.append((
                m.id,
                f"Skill: {m.name}",
                text,
                {
                    "skill_id": m.id,
                    "tags": list(m.tags or []),
                    "required_tools": list(m.required_tools or []),
                },
            ))
        return self._sync_collection(RagSourceType.SKILL, items)

    def recommend_tools(self, query_text: str, top_k: int = 12) -> list[RagSearchHit]:
        if not query_text or not query_text.strip():
            return []
        return self.rag.query(
            query_text=query_text,
            top_k=top_k,
            source_types=[RagSourceType.TOOL.value],
            max_tokens=2400,
        ).hits

    def recommend_skills(self, query_text: str, top_k: int = 4) -> list[str]:
        if not query_text or not query_text.strip():
            return []
        resp = self.rag.query(
            query_text=query_text,
            top_k=top_k,
            source_types=[RagSourceType.SKILL.value],
            max_tokens=1200,
        )
        seen: list[str] = []
        for h in resp.hits:
            if h.source_id and h.source_id not in seen:
                seen.append(h.source_id)
        return seen

    def format_capability_guidance(
        self,
        query_text: str,
        max_tools: int = 10,
        max_mcp: int = 3,
        max_tokens: int = 900,
    ) -> str:
        """Build a focused capability recommendation block (tool specs + MCP servers) for prompts."""
        if not query_text or not query_text.strip():
            return ""
        tool_hits = self.recommend_tools(query_text, top_k=max_tools)
        mcp_resp = self.rag.query(
            query_text=query_text,
            top_k=max_mcp,
            source_types=[RagSourceType.MCP.value],
            max_tokens=500,
        )
        if not tool_hits and not mcp_resp.hits:
            return ""

        char_budget = max_tokens * 4
        used = 0
        lines: list[str] = []
        seen_tools: set[str] = set()

        for h in tool_hits:
            if h.source_id in seen_tools:
                continue
            seen_tools.add(h.source_id)
            snippet = h.text.strip()[:700]
            if used + len(snippet) > char_budget and lines:
                break
            lines.append(snippet)
            used += len(snippet)

        for mh in mcp_resp.hits:
            snippet = mh.text.strip()[:500]
            if used + len(snippet) > char_budget and lines:
                break
            lines.append(snippet)
            used += len(snippet)

        if not lines:
            return ""
        return (
            "[RAG-MATCHED TOOLS & MCP CAPABILITIES]\n"
            "Most relevant tools and MCP servers retrieved for this request (with full parameter details):\n\n"
            + "\n\n---\n\n".join(lines)
        )
