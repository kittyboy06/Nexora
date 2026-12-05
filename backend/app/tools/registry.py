import json
import logging
from pathlib import Path
from typing import Any
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool

logger = logging.getLogger("nexora.tools")

_CATEGORY_PREFIX_MAP: list[tuple[str, str]] = [
    ("desktop_", "01 Computer Control"),
    ("app_", "01 Computer Control"),
    ("browser_", "02 Browser & Internet"),
    ("web_", "02 Browser & Internet"),
    ("file_", "03 Filesystem & Docs"),
    ("terminal_", "04 Terminal & Dev"),
    ("code_", "05 Software Engineering"),
    ("git_", "07 Git & Repo"),
    ("github_", "07 Git & Repo"),
    ("db_", "08 Database & Data"),
    ("memory_", "09 Memory & Knowledge"),
    ("rag_", "09 Memory & Knowledge"),
    ("cache_", "09 Memory & Knowledge"),
    ("vision_", "10 Vision & Image"),
    ("audio_", "11 Audio & Video"),
    ("video_", "11 Audio & Video"),
    ("media_", "11 Audio & Video"),
    ("system_", "12 System & Hardware"),
    ("http_", "13 API & MCP"),
    ("mcp_", "13 API & MCP"),
    ("mcp__", "13 API & MCP"),
    ("scheduler_", "14 Scheduling & Automation"),
    ("email_", "06 Application Integration"),
    ("skill_", "15 Workflow & Skills"),
    ("sandbox_", "15 Workflow & Skills"),
    ("gen__", "15 Workflow & Skills"),
]


class ToolRegistry:
    """Central governed registry maintaining Native, MCP, and Generated tools."""

    def __init__(self, overrides_file: Path | None = None):
        self._tools: dict[str, BaseTool] = {}
        self._overrides_file = overrides_file
        self._overrides: dict[str, dict[str, Any]] = {}
        self._rag_service: Any = None
        if self._overrides_file:
            self._load_overrides()

    def attach_rag_service(self, rag_service: Any) -> None:
        """Attach a RagService for automatic live tool indexing on registry changes."""
        self._rag_service = rag_service

    def _sync_tool_rag(self, name: str) -> None:
        if self._rag_service is None:
            return
        try:
            tool = self._tools.get(name)
            if tool is not None:
                self._rag_service.sync_single_tool(tool, self)
            else:
                self._rag_service.delete_by_source("tool", name)
        except Exception as exc:
            logger.debug("Tool->RAG live sync skipped for %s: %s", name, exc)

    def _load_overrides(self) -> None:
        if not self._overrides_file or not self._overrides_file.exists():
            return
        try:
            data = json.loads(self._overrides_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._overrides = data
        except Exception as exc:
            logger.warning("Could not load tool overrides %s: %s", self._overrides_file, exc)

    def _save_overrides(self) -> None:
        if not self._overrides_file:
            return
        try:
            self._overrides_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._overrides_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._overrides, indent=2), encoding="utf-8")
            tmp.replace(self._overrides_file)
        except Exception as exc:
            logger.warning("Could not persist tool overrides %s: %s", self._overrides_file, exc)

    @staticmethod
    def infer_source(tool: BaseTool) -> tuple[str, str | None]:
        explicit_source = getattr(tool, "source", "") or ""
        explicit_sid = getattr(tool, "source_id", None)
        if explicit_source:
            return explicit_source, explicit_sid
        if tool.name.startswith("mcp__"):
            parts = tool.name.split("__", 2)
            return "mcp", parts[1] if len(parts) >= 2 else getattr(tool, "server_id", None)
        if tool.name.startswith("gen__"):
            return "generated", tool.name[len("gen__"):]
        return "native", None

    @staticmethod
    def infer_category(tool: BaseTool) -> str:
        explicit = getattr(tool, "category", "") or ""
        if explicit:
            return explicit
        for prefix, cat in _CATEGORY_PREFIX_MAP:
            if tool.name.startswith(prefix):
                return cat
        return "15 Workflow & Skills"

    def register(self, tool: BaseTool) -> None:
        """Register a new tool instance."""
        if tool.name in self._tools:
            logger.warning("Overwriting existing tool registration: %s", tool.name)
        self._tools[tool.name] = tool
        logger.debug("Registered tool: %s (risk=%s)", tool.name, tool.risk_level.value)
        self._sync_tool_rag(tool.name)

    def unregister(self, name: str) -> bool:
        """Unregister a tool by name."""
        if name in self._tools:
            del self._tools[name]
            logger.debug("Unregistered tool: %s", name)
            self._sync_tool_rag(name)
            return True
        return False

    def get(self, name: str) -> BaseTool | None:
        """Lookup a registered tool by name."""
        return self._tools.get(name)

    def is_enabled(self, name: str) -> bool:
        override = self._overrides.get(name) or {}
        return bool(override.get("enabled", True))

    def set_enabled(self, name: str, enabled: bool) -> bool:
        if name not in self._tools:
            return False
        entry = dict(self._overrides.get(name) or {})
        entry["enabled"] = bool(enabled)
        self._overrides[name] = entry
        self._save_overrides()
        self._sync_tool_rag(name)
        return True

    def get_effective_risk(self, tool: BaseTool) -> RiskLevel:
        override = self._overrides.get(tool.name) or {}
        raw = override.get("risk_level")
        if raw:
            try:
                return RiskLevel(str(raw))
            except ValueError:
                pass
        return tool.risk_level

    def set_risk_override(self, name: str, risk_level: RiskLevel) -> bool:
        if name not in self._tools:
            return False
        entry = dict(self._overrides.get(name) or {})
        entry["risk_level"] = risk_level.value
        self._overrides[name] = entry
        self._save_overrides()
        self._sync_tool_rag(name)
        return True

    def list_tools(self) -> list[BaseTool]:
        """Return list of all registered tools."""
        return list(self._tools.values())

    def get_tool_names(self) -> list[str]:
        """Return list of registered tool names."""
        return list(self._tools.keys())

    def get_specs(self, enabled_only: bool = True) -> list[dict[str, Any]]:
        """Return tool specifications formatted for LLM planning prompts."""
        specs: list[dict[str, Any]] = []
        for tool in self._tools.values():
            if enabled_only and not self.is_enabled(tool.name):
                continue
            spec = tool.get_spec()
            spec["risk_level"] = self.get_effective_risk(tool).value
            specs.append(spec)
        return specs

    def list_metadata(self) -> list[dict[str, Any]]:
        """Return rich metadata for all registered tools for the Tool Marketplace UI."""
        items: list[dict[str, Any]] = []
        for tool in sorted(self._tools.values(), key=lambda t: t.name):
            source, source_id = self.infer_source(tool)
            category = self.infer_category(tool)
            eff_risk = self.get_effective_risk(tool)
            spec = tool.get_spec()
            props = (spec.get("parameters") or {}).get("properties") or {}
            items.append({
                "name": tool.name,
                "description": tool.description,
                "source": source,
                "source_id": source_id,
                "category": category,
                "risk_level": eff_risk.value,
                "default_risk_level": tool.risk_level.value,
                "enabled": self.is_enabled(tool.name),
                "parameters": list(props.keys()),
            })
        return items
