"""Provider-independent contract used by model discovery and inference routing."""

from collections.abc import AsyncIterator
from typing import Any, Protocol

from backend.app.models.chat import ChatRequest, ChatResponse
from backend.app.models.local_models import ModelItem


class ModelProvider(Protocol):
    async def list_models(self) -> list[ModelItem]: ...

    async def generate_chat(self, request: ChatRequest) -> ChatResponse: ...

    def model_matches(self, target: str, available_models: list[str]) -> bool: ...

    async def resolve_active_model(self) -> str: ...

    def stream_chat(self, request: ChatRequest, cancel_event: Any = None) -> AsyncIterator[str]: ...
