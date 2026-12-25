from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Type

from pydantic import BaseModel

from backend.app.core.exceptions import PathTraversalException
from backend.app.core.paths import resolve_workspace_path
from backend.app.models.agent import RiskLevel


class BaseTool(ABC):
    """Abstract base class for all NEXORA tools."""

    name: str
    description: str
    risk_level: RiskLevel
    args_schema: Type[BaseModel]
    source: str = ""
    category: str = ""
    source_id: str | None = None

    def validate_args(self, raw_args: dict[str, Any]) -> BaseModel:
        """Validate input arguments against tool's Pydantic schema."""
        return self.args_schema(**raw_args)

    def get_risk_level(self, raw_args: dict[str, Any]) -> RiskLevel:
        """Dynamically evaluate effective risk level based on specific operation arguments."""
        return self.risk_level

    def get_spec(self) -> dict[str, Any]:
        """Return standardized tool specification for LLM planning."""
        return {
            "name": self.name,
            "description": self.description,
            "risk_level": self.risk_level.value,
            "parameters": self.args_schema.model_json_schema(),
        }

    @abstractmethod
    async def execute(self, **kwargs: Any) -> Any:
        """Execute the tool logic."""
        pass


class WorkspaceTool(BaseTool, ABC):
    """Shared base for workspace-scoped tools with containment-guarded path resolution."""

    def __init__(self, workspace_root: Path, allow_unrestricted: bool = True) -> None:
        self.workspace_root = workspace_root
        self.allow_unrestricted = allow_unrestricted

    def resolve_path(self, raw_path: str, *, must_exist: bool = False) -> Path:
        """Resolve `raw_path` relative to `workspace_root`, enforcing sandbox rules when restricted."""
        if not self.allow_unrestricted:
            candidate = Path(raw_path)
            if candidate.is_absolute():
                root = self.workspace_root.resolve()
                resolved = candidate.resolve()
                if not resolved.is_relative_to(root):
                    raise PathTraversalException(
                        message=f"Access denied: path '{raw_path}' escapes workspace sandbox.",
                        details={"requested_path": raw_path, "resolved_path": str(resolved)},
                    )
                if must_exist and not resolved.exists():
                    raise FileNotFoundError(f"File or directory '{raw_path}' does not exist.")
                return resolved
        return resolve_workspace_path(
            self.workspace_root,
            raw_path,
            allow_unrestricted=self.allow_unrestricted,
            must_exist=must_exist,
        )
