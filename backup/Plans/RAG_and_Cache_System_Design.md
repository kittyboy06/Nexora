# NEXORA — Hybrid RAG & Multi-Tier Cache System Design

**Status:** Validated (Brainstorming Exit Criteria Met)  
**Date:** 2026-12-05  
**Target:** Local-first FastAPI Backend (`127.0.0.1:8000`) + WinUI 3 Desktop App (`Nexora.exe`)

---

## 1. Understanding Summary

- **What is being built:** A local-first **Hybrid RAG System** (SQLite FTS5 BM25 + dense vector similarity with Reciprocal Rank Fusion) and a **Two-Tier Cache System** (L1 in-memory LRU + L2 persistent SQLite WAL) integrated across NEXORA's backend and WinUI 3 desktop client.
- **Why it exists:**
  - `ConversationService._build_answer_messages` previously only passed the last 6 messages (`conv.messages[-6:]`) and last 3 work-item summaries, dropping earlier context in long chats and across prior conversations.
  - `FilesystemService.read_file` rejects files above `MAX_FILE_SIZE_BYTES` (5 MB) and `FileReadDocumentTool` truncates extracted documents at `50,000` characters, exceeding `MODEL_N_CTX=8192` while losing the rest of large files.
  - Repeated document parsing, embeddings, deterministic LLM routing (`IntentClassifier`), and web fetches recomputed work unnecessarily.
- **Who it is for:** Single local NEXORA operator on Windows running local GGUF / AirLLM models (`Nexora.exe` standalone or dev mode).
- **Recall Scope:** Unified knowledge index spanning:
  1. Active conversation's older turns (outside the recent sliding window)
  2. Past conversations
  3. Large files & directory code/docs (automatic above threshold + explicit ingestion)
  4. Completed agent task summaries & fleet outputs
  5. Fetched web research evidence
  6. Durable memory records (`MemoryService`)
- **Explicit Non-Goals:**
  - No external cloud vector DBs or network-required embedding APIs.
  - No mandatory heavy PyTorch/SentenceTransformers bundle inside `Nexora.exe`.
  - No breaking changes to `FilesystemService` path/size safety contracts or existing REST schemas.

---

## 2. Non-Functional Assumptions

- **Performance:** L1 cache hits < 1 ms; L2 SQLite cache hits < 10 ms; hybrid RAG queries < 50–100 ms on workstation knowledge bases; large-file ingestion streams line/page batches so chat SSE streaming never stalls.
- **Scale & Budgets:**
  - L1 cache: max `512` entries / `32 MB` (`CACHE_L1_MAX_ENTRIES`, `CACHE_L1_MAX_BYTES`); items > 50% of L1 budget bypass L1 into L2.
  - L2 cache: max `256 MB` (`CACHE_L2_MAX_BYTES`) with automatic LRU eviction to 85% watermark + TTL expiration.
  - RAG chunks: `~1,200` chars (~300 tokens) with `~180`-char overlap; auto-index threshold `16 KB` (`RAG_AUTO_INDEX_THRESHOLD_BYTES`); prompt context strictly bounded to fit within `MODEL_N_CTX=8192`.
- **Security & Privacy:** All RAG chunks and cached string payloads pass through `scrub_secrets()` prior to SQLite persistence. Vault secrets are never cached or indexed. Deleting a conversation or document cascades chunk deletions and bumps retrieval cache versions.
- **Reliability:** SQLite WAL mode with `timeout=15.0` and `PRAGMA integrity_check`; stale file caches auto-invalidate via canonical path + `mtime_ns` + `size_bytes`; RAG/cache errors degrade gracefully with warning logs.

---

## 3. Decision Log

| # | Decision | Alternatives Considered | Rationale |
|---|---|---|---|
| D1 | **Dedicated `nexora_cache.db` & `nexora_rag.db` (Approach A)** | Extending `nexora_memory.db` (Approach B); External vector daemon/package (Approach C) | Isolates high-churn caches & multi-MB file chunks from audited durable memory locks/backups while avoiding heavy PyInstaller dependencies. |
| D2 | **Zero-dependency `LocalHybridHashEmbedder` (384-d NumPy) + SQLite FTS5 + optional `LlamaCppEmbeddingProvider`** | Mandatory neural embedding model; Pure lexical FTS5 only | Works 100% offline in `Nexora.exe` with zero extra downloads while supporting `snake_case`/code subword matching and optional GGUF neural embeddings (`RAG_EMBEDDING_MODEL`). |
| D3 | **Optional dependency injection hooks across all services** | Hard coupling into constructors | Preserves full backward compatibility with all existing unit tests while enabling seamless whole-app wiring in `main.py` and `dependencies.py`. |
| D4 | **Keep `FilesystemService.read_file` `FileTooLargeException` contract; add `file_read_chunk` + auto-RAG in `FileReadDocumentTool`** | Changing `read_file` to silently truncate | Preserves existing security/size-limit test guarantees while enabling arbitrary-size file inspection and recall. |

---

## 4. Final Architecture & Components

### 4.1 Multi-Tier Cache System (`backend/app/cache/`)
- **`CacheService` (`store.py`):** Thread-safe L1 `OrderedDict` LRU + L2 SQLite (`data/cache/nexora_cache.db`).
- **6 Namespaces (`models.py`):**
  1. `file_content` — Parsed/extracted files keyed by `(canonical_path, mtime_ns, size_bytes, extra_key)`.
  2. `embeddings` — Vector BLOBs keyed by `(embedder_id, sha256(text))`.
  3. `rag_retrieval` — Ranked RAG hits keyed by normalized query + filters + `cache_versions["rag_retrieval"]` (bumped on index mutation).
  4. `llm_response` — Deterministic `temperature=0` outputs (`IntentClassifier`), TTL `1800s`.
  5. `web_research` — `web_search` / `web_fetch` results, TTL `900s`.
  6. `conversation_context` — Compiled older-turn summaries keyed by `conversation_id` + message count.
- **API & Tools:** `/api/cache/stats`, `/api/cache/clear`, `/api/cache/prune`; tools `cache_stats` (`SAFE`) and `cache_clear` (`CONTROLLED`).

### 4.2 Hybrid RAG System (`backend/app/rag/`)
- **Database (`database.py`):** `data/rag/nexora_rag.db` (SQLite WAL) with `rag_documents`, `rag_chunks` (float32 embedding BLOBs), and `rag_chunks_fts` (FTS5 `unicode61` synced via triggers).
- **Chunkers (`chunker.py`):**
  - Streaming line-batched reader (`stream_text_file_chunks`) for large logs/text/code so multi-MB files ingest without RAM spikes.
  - Code chunker (function/class boundaries + line numbers), Markdown/prose chunker (heading/paragraph boundaries + section titles), PDF page-aware chunker, XLSX sheet-aware chunker, CSV header-preserving chunker, and conversation turn + work-item chunker.
- **Embeddings (`embeddings.py`):** `LocalHybridHashEmbedder` (word unigrams + bigrams + char 3–5-grams + identifier sub-tokens) and optional `LlamaCppEmbeddingProvider`, wrapped in `CachedEmbeddingService`.
- **Service (`service.py`):** Incremental ingestion (`content_hash` / `mtime_ns` / `size_bytes` skip), hybrid FTS5 BM25 + NumPy cosine similarity fused via **Reciprocal Rank Fusion**, deduplication, token-budget enforcement, and prompt formatters (`format_conversation_context`, `format_planner_context`).
- **API & Tools:** `/api/rag/status`, `/api/rag/documents`, `/api/rag/ingest/file`, `/api/rag/ingest/directory`, `/api/rag/ingest/text`, `/api/rag/query`, `/api/rag/documents/{doc_id}`, `/api/rag/reindex/conversations`; tools `rag_ingest_file`, `rag_ingest_directory`, `rag_query`, `rag_list_documents`, `rag_remove_document`.

### 4.3 System-Wide Integrations
1. **Chat (`ConversationService` + `IntentClassifier`):** Auto-indexes turns/work items, purges on delete, injects bounded recalled earlier-chat + cross-chat + file/task/research context into `_build_answer_messages`, and caches `temperature=0` intent classification.
2. **Large File Reading (`FilesystemService`, `file_read_document`, `file_read_chunk`):** Caches extracted document text, supports `start_char` pagination, auto-indexes large files above `16 KB` (or `max_chars`) into RAG, and adds `file_read_chunk` for windowed line/byte reads on multi-MB files.
3. **Memory, Planner, Orchestrator, Fleet & Research:** Syncs `MemoryService` records with RAG; injects `RagService.format_planner_context` into `Planner`; indexes completed `AgentOrchestrator` task summaries; exposes RAG context to `FleetCoordinator`; caches `BrowserResearchService` search/fetch results and indexes fetched pages.
4. **WinUI 3 Desktop & Doctor:** `MemoryViewModel` + Settings/Knowledge UI expose RAG document management, search, file/folder ingestion, and Cache stats/clear/prune; `doctor.py` validates `nexora_rag.db` and `nexora_cache.db`.

---

## 5. Verification Plan

- **Backend (`pytest`):** Unit tests for `CacheService` (L1/L2, LRU, TTL, file mtime invalidation, scrubbing, routes, tools), `RagService` (streaming/code/doc/conversation chunking, incremental skip, FTS5+vector RRF, routes, tools), and integration tests across `ConversationService`, `IntentClassifier`, `FileReadDocumentTool`/`FileReadChunkTool`, `Planner`, `AgentOrchestrator`, `MemoryService`, `BrowserResearchService`, and `doctor.py`.
- **Desktop (`dotnet test`):** DTO serialization, `NexoraApiClient` RAG/Cache endpoints, and `MemoryViewModel`/`MainViewModel` commands + WinUI 3 compilation check.
