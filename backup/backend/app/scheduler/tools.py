"""Agent tools wrapping Phase 13 SchedulerService for autonomous job listing and creation."""

from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.models.agent import RiskLevel
from backend.app.scheduler.models import ScheduleCreate, ScheduleStatus, TriggerType
from backend.app.scheduler.service import SchedulerService
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class SchedulerListJobsArgs(BaseModel):
    status: Optional[str] = Field(
        default=None,
        description="Optional status filter: 'ACTIVE', 'PAUSED', 'PAUSED_INVALIDATED', or 'COMPLETED'",
    )


class SchedulerListJobsTool(BaseTool):
    """List scheduled background jobs registered in NEXORA SchedulerService."""

    def __init__(self, service: SchedulerService) -> None:
        self.service = service
        self.name = "scheduler_list_jobs"
        self.description = "List recurring or one-shot background schedules registered in NEXORA."
        self.risk_level = RiskLevel.SAFE
        self.args_schema = SchedulerListJobsArgs

    async def execute(self, status: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        normalized = status.strip().upper() if isinstance(status, str) else ""
        status_enum = (
            None
            if not normalized or normalized in {"ALL", "ANY", "*"}
            else ScheduleStatus(normalized)
        )
        schedules = self.service.list_schedules(status=status_enum)
        return {
            "count": len(schedules),
            "schedules": [
                {
                    "id": s.id,
                    "name": s.name,
                    "trigger_type": s.trigger_type.value,
                    "trigger_expression": s.trigger_expression,
                    "status": s.status.value,
                    "next_run_at": s.next_run_at.isoformat() if s.next_run_at else None,
                }
                for s in schedules
            ],
        }


class SchedulerCreateJobArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, description="Descriptive schedule name")
    prompt_template: str = Field(..., min_length=1, description="Task prompt to execute on each run")
    trigger_type: str = Field(default="CRON", description="Trigger type: 'CRON', 'INTERVAL', or 'ONE_SHOT'")
    trigger_expression: str = Field(..., min_length=1, description="Cron string (e.g. '0 9 * * *'), interval seconds, or ISO timestamp")
    timezone: str = Field(default="UTC", description="IANA timezone name (e.g. 'UTC')")


class SchedulerCreateJobTool(BaseTool):
    """Create a validated recurring or one-shot background task schedule."""

    def __init__(self, service: SchedulerService) -> None:
        self.service = service
        self.name = "scheduler_create_job"
        self.description = "Create a background cron, interval, or one-shot task schedule in NEXORA."
        self.risk_level = RiskLevel.SENSITIVE
        self.args_schema = SchedulerCreateJobArgs

    async def execute(
        self,
        name: str,
        prompt_template: str,
        trigger_expression: str,
        trigger_type: str = "CRON",
        timezone: str = "UTC",
        **kwargs: Any,
    ) -> dict[str, Any]:
        payload = ScheduleCreate(
            name=name,
            prompt_template=prompt_template,
            trigger_type=TriggerType(trigger_type.upper()),
            trigger_expression=trigger_expression,
            timezone=timezone,
        )
        schedule = self.service.create_schedule(payload)
        return {
            "id": schedule.id,
            "name": schedule.name,
            "trigger_type": schedule.trigger_type.value,
            "trigger_expression": schedule.trigger_expression,
            "status": schedule.status.value,
            "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
        }


def register_scheduler_tools(registry: ToolRegistry, service: SchedulerService) -> list[str]:
    """Register Scheduler tools into ToolRegistry."""
    tools = [
        SchedulerListJobsTool(service),
        SchedulerCreateJobTool(service),
    ]
    for tool in tools:
        registry.register(tool)
    return [t.name for t in tools]
