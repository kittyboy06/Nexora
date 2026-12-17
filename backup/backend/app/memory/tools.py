"""Core tools providing on-demand memory recall and proposal to agents."""

from __future__ import annotations

import asyncio
from typing import Any, Optional
from pydantic import BaseModel, Field

from backend.app.memory.models import MemoryCategory, MemoryProposal, SensitivityLevel
from backend.app.memory.retrieval import MemoryRetrievalEngine
from backend.app.memory.service import MemoryService
from backend.app.memory.store import DurableMemoryStore
from backend.app.models.agent import RiskLevel
from backend.app.tools.base import BaseTool
from backend.app.tools.registry import ToolRegistry


class MemoryQueryArgs(BaseModel):
    """Input parameters for memory query tool."""

    query: str = Field(..., min_length=1, description="Keywords or topic to recall from long-term memory")
    category: Optional[str] = Field(
        default=None,
        description="Optional category filter: 'user_preference', 'project_fact', or 'system_constraint'",
    )
    max_results: int = Field(default=5, ge=1, le=20, description="Maximum number of memory items to return")


class MemoryQueryTool(BaseTool):
    """Enables agents to query active durable preferences and verified project facts."""

    name = "memory_query"
    description = (
        "Query long-term persistent memory for saved user preferences, coding conventions, "
        "and project facts recorded in prior sessions."
    )
    risk_level = RiskLevel.SAFE
    args_schema = MemoryQueryArgs

    def __init__(self, retrieval_engine: MemoryRetrievalEngine, store: DurableMemoryStore) -> None:
        self.retrieval_engine = retrieval_engine
        self.store = store

    def _query_sync(self, query: str, category: Optional[str], max_results: int) -> dict[str, Any]:
        cat_enum: Optional[MemoryCategory] = None
        if category:
            try:
                cat_enum = MemoryCategory(category.lower())
            except ValueError:
                pass

        results = self.retrieval_engine.search(query=query, category=cat_enum, limit=max_results)
        self.store.record_audit(
            memory_id="query_batch",
            action="RECALL",
            actor="agent",
            details={"query": query, "recalled_count": len(results), "ids": [r.id for r in results]},
        )
        return {
            "query": query,
            "count": len(results),
            "memories": [
                {
                    "id": r.id,
                    "key": r.key,
                    "category": r.category.value,
                    "value": r.value,
                    "provenance": r.provenance_reason,
                    "created_at": r.created_at,
                }
                for r in results
            ],
        }

    async def execute(
        self,
        query: str,
        category: Optional[str] = None,
        max_results: int = 5,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self._query_sync, query, category, max_results)


class MemoryProposeArgs(BaseModel):
    """Input parameters for proposing a durable memory record."""

    key: str = Field(..., min_length=1, max_length=120, description="Short unique memory key")
    value: str = Field(..., min_length=1, description="Fact or user preference text to store")
    category: str = Field(
        default="user_preference",
        description="Memory category: 'user_preference', 'project_fact', or 'system_constraint'",
    )
    provenance_reason: str = Field(
        default="Recorded by agent tool execution",
        description="Reason or evidence supporting this memory",
    )


class MemoryProposeTool(BaseTool):
    """Proposes and screens a new durable memory item for persistent recall and RAG sync."""

    name = "memory_propose"
    description = (
        "Propose a new user preference, project fact, or system constraint to long-term memory "
        "(screened against secret leakage)."
    )
    risk_level = RiskLevel.SENSITIVE
    args_schema = MemoryProposeArgs

    def __init__(
        self,
        store: DurableMemoryStore,
        memory_service: Optional[MemoryService] = None,
    ) -> None:
        self.store = store
        self.memory_service = memory_service

    def _propose_sync(self, key: str, value: str, category: str, provenance_reason: str) -> dict[str, Any]:
        cat_enum = MemoryCategory(category.lower())
        proposal = MemoryProposal(
            key=key,
            category=cat_enum,
            value=value,
            sensitivity=SensitivityLevel.LOW,
            provenance_reason=provenance_reason,
        )
        if self.memory_service is not None:
            record = self.memory_service.propose_memory(proposal, auto_approve=True, actor="agent")
        else:
            record = self.store.create_record(proposal, auto_approve=True, actor="agent")
        return {
            "id": record.id,
            "key": record.key,
            "category": record.category.value,
            "status": record.status.value,
            "value": record.value,
        }

    async def execute(
        self,
        key: str,
        value: str,
        category: str = "user_preference",
        provenance_reason: str = "Recorded by agent tool execution",
        **kwargs: Any,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self._propose_sync, key, value, category, provenance_reason)


def register_memory_tools(
    tool_registry: ToolRegistry,
    retrieval_engine: MemoryRetrievalEngine,
    store: DurableMemoryStore,
    memory_service: Optional[MemoryService] = None,
) -> list[str]:
    """Register memory query and proposal tools into NEXORA central tool registry."""
    tools = [
        MemoryQueryTool(retrieval_engine=retrieval_engine, store=store),
        MemoryProposeTool(store=store, memory_service=memory_service),
    ]
    for tool in tools:
        tool_registry.register(tool)
    return [t.name for t in tools]
