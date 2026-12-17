"""Wave 3 Memory Consolidation & Fleet Delegation Tools."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

from backend.app.agent.fleet.coordinator import FleetCoordinator
from backend.app.agent.fleet.models import FleetNode, FleetPlan
from backend.app.memory.models import MemoryCategory, MemoryStatus
from backend.app.memory.service import MemoryService
from backend.app.memory.store import DurableMemoryStore
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class MemoryConsolidateArgs(BaseModel):
    category: Optional[Literal["user_preference", "project_fact", "system_constraint"]] = Field(
        default=None,
        description="Optional memory category to scope consolidation",
    )
    apply: bool = Field(
        default=False,
        description="If false, returns a dry-run deduplication report; if true, revokes duplicate older entries.",
    )


class MemoryConsolidateTool(BaseTool):
    name = "memory_consolidate"
    description = "Analyze durable memory for duplicate/stale entries and optionally revoke duplicates."
    risk_level = RiskLevel.SENSITIVE
    category = "09 Memory & Context"
    args_schema = MemoryConsolidateArgs

    def __init__(
        self,
        store: DurableMemoryStore,
        memory_service: Optional[MemoryService] = None,
    ) -> None:
        self.store = store
        self.memory_service = memory_service

    def _consolidate_sync(self, category: Optional[str], apply: bool) -> dict[str, Any]:
        cat_enum = MemoryCategory(category.lower()) if category else None
        records = self.store.list_records(category=cat_enum, status=MemoryStatus.ACTIVE, limit=500)

        by_normalized_value: dict[str, list[Any]] = defaultdict(list)
        for rec in records:
            by_normalized_value[" ".join(rec.value.lower().split())].append(rec)

        duplicate_groups: list[dict[str, Any]] = []
        revoked_ids: list[str] = []
        for group in by_normalized_value.values():
            if len(group) <= 1:
                continue
            keeper, stale = group[0], group[1:]
            duplicate_groups.append({
                "kept_id": keeper.id,
                "kept_key": keeper.key,
                "duplicate_ids": [d.id for d in stale],
                "value_preview": keeper.value[:120],
            })
            if apply:
                for dup in stale:
                    reason = f"Consolidated duplicate of {keeper.id}"
                    ok = (
                        self.memory_service.revoke_memory(dup.id, actor="agent", reason=reason)
                        if self.memory_service is not None
                        else self.store.revoke_record(dup.id, actor="agent", reason=reason)
                    )
                    if ok:
                        revoked_ids.append(dup.id)

        return {
            "active_scanned": len(records),
            "duplicate_groups": len(duplicate_groups),
            "applied": apply,
            "revoked_count": len(revoked_ids),
            "revoked_ids": revoked_ids,
            "groups": duplicate_groups[:30],
        }

    async def execute(
        self,
        category: Optional[str] = None,
        apply: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self._consolidate_sync, category, apply)


class FleetDelegateSubtaskArgs(BaseModel):
    role: Literal["planner", "researcher", "coder", "auditor_verifier"] = Field(
        default="researcher",
        description="Specialist role from SpecialistCatalog",
    )
    objective: str = Field(..., min_length=3, description="Bounded subtask objective for the specialist node")
    parent_task_id: str = Field(default="task_delegate", description="Parent task ID for lineage")


class FleetDelegateSubtaskTool(BaseTool):
    name = "fleet_delegate_subtask"
    description = "Delegate a bounded specialist subtask (researcher, coder, planner, auditor) via FleetCoordinator."
    risk_level = RiskLevel.CONTROLLED
    category = "15 Workflow & Skills"
    args_schema = FleetDelegateSubtaskArgs

    def __init__(self, coordinator: FleetCoordinator) -> None:
        self.coordinator = coordinator

    async def execute(
        self,
        objective: str,
        role: str = "researcher",
        parent_task_id: str = "task_delegate",
        **kwargs: Any,
    ) -> dict[str, Any]:
        node = FleetNode(node_id="subtask_1", role=role, objective=objective)
        plan = FleetPlan(parent_task_id=parent_task_id, goal=objective, nodes={"subtask_1": node})
        result = await self.coordinator.execute_fleet(plan)
        return {
            "fleet_id": result.fleet_id,
            "is_verified": result.is_verified,
            "summary": result.summary,
            "error": result.error,
            "artifacts": [
                {
                    "artifact_id": art.artifact_id,
                    "producer_role": art.producer_role,
                    "content": art.content,
                }
                for art in result.artifacts
            ],
        }


def register_workflow_tools(
    registry: ToolRegistry,
    memory_store: Optional[DurableMemoryStore] = None,
    fleet_coordinator: Optional[FleetCoordinator] = None,
    memory_service: Optional[MemoryService] = None,
) -> list[str]:
    registered: list[str] = []
    if memory_store is not None:
        t_mem = MemoryConsolidateTool(memory_store, memory_service=memory_service)
        registry.register(t_mem)
        registered.append(t_mem.name)
    if fleet_coordinator is not None:
        t_fleet = FleetDelegateSubtaskTool(fleet_coordinator)
        registry.register(t_fleet)
        registered.append(t_fleet.name)
    return registered
