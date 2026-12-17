"""Durable JSON repository and RAG/cache index synchronization for conversations."""

from __future__ import annotations

from collections import OrderedDict
import asyncio
import logging
from pathlib import Path
from typing import Any

from backend.app.core.exceptions import ConversationNotFoundException
from backend.app.core.json_utils import read_json_file, write_json_atomic
from backend.app.core.paths import sanitize_identifier_segment
from backend.app.models.conversation import Conversation

logger = logging.getLogger("nexora.conversation.repository")


class ConversationRepository:
    """Stores conversations as atomic JSON files with bounded in-memory caching."""

    def __init__(
        self,
        data_dir: Path,
        lock: asyncio.Lock,
        *,
        rag_service: Any = None,
        cache_service: Any = None,
        max_cached: int = 128,
    ):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = lock
        self.rag_service = rag_service
        self.cache_service = cache_service
        self._max_cached = max(16, max_cached)
        self._cache: OrderedDict[str, Conversation] = OrderedDict()

    def _conv_file(self, conversation_id: str) -> Path:
        safe_id = sanitize_identifier_segment(conversation_id, "conversation_id")
        return self.data_dir / f"{safe_id}.json"

    def cache_put(self, conv: Conversation) -> None:
        cid = conv.conversation_id
        self._cache[cid] = conv
        self._cache.move_to_end(cid)
        while len(self._cache) > self._max_cached:
            self._cache.popitem(last=False)

    def cache_get(self, conversation_id: str) -> Conversation | None:
        conv = self._cache.get(conversation_id)
        if conv is not None:
            self._cache.move_to_end(conversation_id)
        return conv

    def persist_atomic(self, conv: Conversation) -> None:
        """Write conversation state atomically to disk."""
        conv_file = self._conv_file(conv.conversation_id)
        try:
            write_json_atomic(conv_file, conv.model_dump(mode="json"))
            self.cache_put(conv)
        except Exception as exc:
            logger.error("Failed to persist conversation %s: %s", conv.conversation_id, exc)
            raise

    def load_from_disk(self, conversation_id: str) -> Conversation:
        """Load conversation from disk and populate cache."""
        conv_file = self._conv_file(conversation_id)
        if not conv_file.exists():
            raise ConversationNotFoundException(conversation_id)
        try:
            data = read_json_file(conv_file)
            if not isinstance(data, dict):
                raise ValueError("Invalid conversation JSON object")
            conv = Conversation.model_validate(data)
            self.cache_put(conv)
            return conv
        except ConversationNotFoundException:
            raise
        except Exception as exc:
            logger.error("Failed reading conversation file %s: %s", conv_file, exc)
            raise ConversationNotFoundException(conversation_id, details={"error": str(exc)}) from exc

    def get_or_load(self, conversation_id: str) -> Conversation:
        cached = self.cache_get(conversation_id)
        if cached is not None:
            return cached
        return self.load_from_disk(conversation_id)

    def list_active(self) -> list[Conversation]:
        """Discover any files on disk not yet cached and return active conversations."""
        for f in self.data_dir.glob("conv_*.json"):
            cid = f.stem
            if cid not in self._cache:
                try:
                    self.load_from_disk(cid)
                except Exception:
                    pass
        active = [c for c in self._cache.values() if not c.archived]
        active.sort(key=lambda c: c.updated_at, reverse=True)
        return active

    def delete_file_and_cache(self, conversation_id: str) -> bool:
        """Delete a conversation JSON file and evict it from memory and indexes."""
        conv = self.cache_get(conversation_id)
        if conv is None:
            try:
                conv = self.load_from_disk(conversation_id)
            except ConversationNotFoundException:
                return False
        self._cache.pop(conversation_id, None)
        conv_file = self._conv_file(conversation_id)
        conv_file.unlink(missing_ok=True)
        self.delete_rag_safe(conversation_id)
        logger.info("Deleted conversation %s", conversation_id)
        return True

    def index_conversation_safe(self, conv: Conversation) -> None:
        """Incrementally index conversation turns and work-item results into RAG."""
        if self.rag_service is None:
            return
        try:
            self.rag_service.ingest_conversation(conv)
        except Exception as exc:
            logger.debug("RAG conversation index skipped for %s: %s", conv.conversation_id, exc)

    def delete_rag_safe(self, conversation_id: str) -> None:
        """Purge deleted conversation chunks from RAG and conversation context cache."""
        if self.rag_service is not None:
            try:
                self.rag_service.delete_by_source("conversation", conversation_id)
            except Exception as exc:
                logger.debug("RAG conversation delete skipped for %s: %s", conversation_id, exc)
        if self.cache_service is not None:
            try:
                from backend.app.cache.models import CacheNamespace
                self.cache_service.clear_namespace(CacheNamespace.CONVERSATION_CONTEXT)
            except Exception:
                pass
