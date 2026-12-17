"""Agent tool exposing installed Skills metadata from SkillManager."""

from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.skills.manager import SkillManager
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class SkillListArgs(BaseModel):
    enabled_only: bool = Field(default=True, description="Filter to enabled skills only")
    role: Optional[str] = Field(default=None, description="Optional target role filter (e.g. 'coder', 'researcher')")


class SkillListTool(BaseTool):
    """List installed NEXORA skills and their active versions."""

    name = "skill_list"
    description = "List installed NEXORA skills, active versions, and target roles."
    risk_level = RiskLevel.SAFE
    args_schema = SkillListArgs

    def __init__(self, manager: SkillManager) -> None:
        self.manager = manager

    async def execute(self, enabled_only: bool = True, role: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        skills = self.manager.list_skills(enabled_only=enabled_only, role=role)
        return {
            "count": len(skills),
            "skills": [
                {
                    "id": s.id,
                    "name": s.name,
                    "version": s.version,
                    "description": s.description,
                    "is_enabled": s.is_enabled,
                    "target_roles": s.target_roles,
                }
                for s in skills
            ],
        }


def register_skill_tools(registry: ToolRegistry, manager: SkillManager) -> list[str]:
    """Register skill inspection tools into ToolRegistry."""
    tool = SkillListTool(manager)
    registry.register(tool)
    return [tool.name]
