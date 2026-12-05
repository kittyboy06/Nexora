# NEXORA — Project Chat History & New-PC Handoff Guide

This document consolidates the complete history, architectural decisions, implemented changes, test results, and remaining tasks extracted from all **7 prior project chats** so you can seamlessly understand and continue development on a new PC.

---

## 1. Chat Index

| # | Date (UTC) | Title | Chat ID | Document |
|---|---|---|---|---|
| 1 | 2026-11-03 | Technical Specification Brainstorming Phase (Phases 1–3) | `30b684eb-0743-4ca7-9e55-30d64fa71239` | [01_technical_specification_and_phases_1_to_3.md](chats/01_technical_specification_and_phases_1_to_3.md) |
| 2 | 2026-11-10 | Project Analysis Request (Architecture & Health Audit) | `4673c222-9bdb-4c9a-9aab-ea20568493df` | [02_project_analysis_and_health_audit.md](chats/02_project_analysis_and_health_audit.md) |
| 3 | 2026-11-27 | Task Progress Status Review (HF GGUF Migration & Core UX) | `f18ea213-11a2-40a3-8047-ea4b180506eb` | [03_gguf_migration_and_core_fixes.md](chats/03_gguf_migration_and_core_fixes.md) |
| 4 | 2026-11-27 – 2026-11-29 | AI Agent Task Testing Matrix (44 Tools, 60/60 + 30/30 Eval & UI Abstraction) | `c17c0252-5036-44de-9f1e-968715660fe7` | [04_tool_task_matrix_and_ui_abstraction.md](chats/04_tool_task_matrix_and_ui_abstraction.md) |
| 5 | 2026-11-29 | Project Status & Remaining Tasks (Phase 15 Completion & v1.2 Docs) | `b7dbd79a-a4f6-4842-8271-4365f8242e12` | [05_phase15_completion_and_remaining_tasks.md](chats/05_phase15_completion_and_remaining_tasks.md) |
| 6 | 2026-11-30 | Dynamic Hardware Allocation For Models (`gpu` / `shared` / `cpu`) | `1d2b2b75-c370-4b93-93ca-c8ad3ef348cb` | [06_dynamic_hardware_allocation.md](chats/06_dynamic_hardware_allocation.md) |
| 7 | 2026-12-05 | Project Analysis Overview (Live Thinking, Concurrent Chat & 80-Tool Ecosystem) | `3b6b7340-6083-42da-9801-1a0b339a74a7` | [07_project_analysis_overview.md](chats/07_project_analysis_overview.md) |

*(Note: Every chat file preserves the full turn-by-turn user requests, design locks, decision logs, file paths, symbol names, and verification outputs using portable `../../...` relative links.)*

---

## 2. Major Architectural Evolution Across Chats

1. **Phases 0–14 Baseline (Chats 1–2):**
   - Built the local-first FastAPI backend (`127.0.0.1:8000`), `InferenceGuard(limit=1)`, FSM/DAG multi-agent engine (`TaskManager`, `PlanValidator`, `PermissionManager`, `AgentOrchestrator`), 30 tools, WinUI 3 (.NET 8) desktop shell, and standalone `Nexora.exe`.
2. **Ollama Removal → Local Hugging Face GGUF Runtime & Dynamic Hardware (Chats 3 & 6):**
   - Completely removed Ollama (`OllamaService`, `/api/ollama/*`) and replaced it with in-process `llama-cpp-python` + `huggingface_hub` downloader (`LocalModelService`, `ModelDirectoryScanner`, `HuggingFaceDownloader`, `/api/models/*`, `ModelsViewModel`).
   - Added dynamic `gpu` / `shared` / `cpu` compute selection (`_query_gpu_vram_mb()`, `_select_compute_strategy()`, 3-step fallback `gpu` → `shared` → `cpu`).
   - Added optional `AirLLMService` (`Plans/AIRLLM_Integration_Design.md`) routed via `ModelRouterService`.
   - Added one-command dev launcher (`launch_dev.bat` / `scripts/dev.ps1`).
3. **Host System Access & Evaluation Suites (Chats 3–4):**
   - Removed the strict workspace filesystem jail at runtime (`ALLOW_UNRESTRICTED_FILESYSTEM=True`, `ALLOW_ARBITRARY_COMMANDS=True` in `Settings`, while keeping constructor defaults `False` for isolated unit tests and `RiskLevel.SENSITIVE` Tier-2 approval for arbitrary commands).
   - Expanded `ToolRegistry` from **30 → 44 built-in tools**, seeded 5 operational skills (`scripts/seed_nexora_skills.py`), and verified **60/60 (100%)** across Suite 1 & Suite 2 + **30/30 (100%)** across the Easy/Medium/Hard Chat Tiered benchmark (`scripts/eval_nexora_chat_tiered.py`).
4. **Chat-First UX, Phase 15/16 & Startup Fix (Chats 4–5):**
   - Model-driven `IntentClassifier`, dynamic conversation titles, live progress bars, inline turn ordering, high-level UI abstraction (no raw JSON, internal tool names, or `task_*` IDs), SSE token streaming + cancel (`Stop`), cross-module work-item confirmation/dispatch, `Ctrl+Shift+X` global emergency stop, sanitized Markdown export, and Warm Utility WinUI 3 theme (`DangerBrush` → `StatusDangerBrush` startup fix).
5. **Live Thinking, Concurrent Chat, Remote MCP & 80-Tool Ecosystem (Chat 7):**
   - Added non-blocking UI streaming, live thinking/planning visibility, concurrent multi-conversation chat processing, inline approval controls, `%LOCALAPPDATA%\Nexora\skills` discovery, commandless/remote MCP support (e.g., Stitch), and in-app Settings logs.
   - Implemented the **3-Wave NEXORA AI Agent Tool Ecosystem** (`Plans/Tool_Ecosystem_Design.md`), expanding `ToolRegistry` from **44 → 80 registered tools** across all **15 categories** (SQLite DB, PDF tables/data conversion, Vision/OCR/Audio/Video, Win32 displays & clipboard, VS Code/Docker/app presets, memory consolidation, fleet delegation), backed by `ToolExecutionLedger`, `/api/tools/*`, and the WinUI 3 **Tools** workspace.

---

## 3. Latest Verified Status (as of Chat 7 — 2026-12-05)

- **Live `/api/tools` Registry Check:** **80 tools** registered across all 15 categories (`MISSING=[]`).
- **Targeted Backend Suite (`tools`, `agent`, `desktop`, `memory`, `research`):** **197 passed, 1 skipped, 0 failed** (note: in Turn 34, `test_conversation_lifecycle_and_modes` had a pre-existing expectation mismatch `'SQLite WAL checkpointing'` vs `'New Conversation'` alongside uncommitted edits in `conversation_service.py` / `local_model_service.py`).
- **Desktop Unit Tests (`dotnet test desktop\Nexora.Desktop.Tests\Nexora.Desktop.Tests.csproj --no-restore`):** **95 passed, 0 failed, 0 skipped**.
- **WinUI 3 Desktop Builds (`Debug|x64` & `Release|x64`):** **0 warnings, 0 errors** (verified in Chat 4 Turn 19; re-verify after Wave 2/3 & Tools UI edits).

---

## 4. Remaining Work & New-PC Setup Checklist

### On the New PC (First-Time Setup)
1. **Prerequisites:** Python 3.13+ (with `llama-cpp-python` Vulkan/CPU wheel & `requirements.txt`), .NET 8 SDK / Windows App SDK for WinUI 3, and at least one `.gguf` model (e.g., `Qwen2.5-Coder-7B-Instruct.Q4_K_M.gguf` or `Qwen3.5-2B-Q4_K_M.gguf`) placed in `data/models/` or downloaded via the **Models** tab.
2. **Quick Start & Verify:**
   - `.\launch_dev.bat doctor` — verify Python, `llama_cpp`, .NET SDK, SQLite WAL, and `MODELS_DIR`.
   - `.\launch_dev.bat test` — run all backend + desktop tests and build check.
   - `.\launch_dev.bat` — start FastAPI backend (`127.0.0.1:8000`) + WinUI 3 Desktop app.
   - `python scripts/seed_nexora_skills.py` — seed the built-in operational skills into `data/skills/` if needed.

### Immediate Remaining Items
1. **Run Full Backend `pytest` & Check `test_conversation_lifecycle_and_modes`:**
   - Verify the full `backend/tests` suite after Chat 7's Wave 2/3 changes and resolve the `test_conversation_lifecycle_and_modes` title assertion (`'SQLite WAL checkpointing'` vs `'New Conversation'`) if still failing.
2. **Rebuild Standalone `Nexora.exe`:**
   - Run `.\scripts\package-standalone.ps1` (configured with `--collect-all llama_cpp --collect-submodules huggingface_hub`) and verify `dist\standalone\Nexora.exe`.
3. **Live GGUF & Live Desktop Opt-In Validation:**
   - Place a `.gguf` model in `data/models/` and verify live chat streaming, Wave 2/3 tools, and `NEXORA_LIVE_DESKTOP=1` fixture tests.
4. **Git Hygiene:**
   - Review and commit pending working-tree changes (`git status -s`), excluding local runtime state (`data/mcp/servers.json`, `data/conversations/`, `data/local_model_settings.json`) as appropriate.
5. **Optional `NEXORA 1.2` UI Spec Extras (if desired):**
   - Global search bar, notifications flyout, chat file attachments, and vertical "signal spine" timeline (`Plans/NEXORA 1.2 — UI Screen, Controls, and Settings Specification.md`).
