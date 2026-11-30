# NEXORA — Project Chat History & New-PC Handoff Guide

This document consolidates the complete history, architectural decisions, implemented changes, test results, and remaining tasks extracted from all project chats so you can seamlessly understand and continue development on a new PC.

---

## 1. Chat Index

| # | Date (UTC) | Title | Chat ID | Document |
|---|---|---|---|---|
| 1 | 2026-11-03 | Technical Specification Brainstorming Phase (Phases 1–3) | `30b684eb-0743-4ca7-9e55-30d64fa71239` | [01_technical_specification_and_phases_1_to_3.md](chats/01_technical_specification_and_phases_1_to_3.md) |
| 2 | 2026-11-10 | Project Analysis Request (Architecture & Health Audit) | `4673c222-9bdb-4c9a-9aab-ea20568493df` | [02_project_analysis_and_health_audit.md](chats/02_project_analysis_and_health_audit.md) |
| 3 | 2026-11-27 | Task Progress Status Review (HF GGUF Migration & Core UX) | `f18ea213-11a2-40a3-8047-ea4b180506eb` | [03_gguf_migration_and_core_fixes.md](chats/03_gguf_migration_and_core_fixes.md) |
| 4 | 2026-11-27 – 2026-11-29 | AI Agent Task Testing Matrix (44 Tools, 60/60 Eval & UI Abstraction) | `c17c0252-5036-44de-9f1e-968715660fe7` | [04_tool_task_matrix_and_ui_abstraction.md](chats/04_tool_task_matrix_and_ui_abstraction.md) |
| 5 | 2026-11-29 | Project Status & Remaining Tasks (Phase 15 Streaming, Dispatch & v1.2 Docs) | `b7dbd79a-a4f6-4842-8271-4365f8242e12` | [05_phase15_completion_and_remaining_tasks.md](chats/05_phase15_completion_and_remaining_tasks.md) |

*(Note: In Chat #4, Turn 18 completed the 30-prompt tiered Chat benchmark in [eval_nexora_chat_tiered.py](../scripts/eval_nexora_chat_tiered.py) at **30/30 (100%)** across Easy/Medium/Hard tiers, and Turn 19 fixed the WinUI 3 startup XAML `DangerBrush` → `StatusDangerBrush` crash; all 19 turns are captured in full detail.)*

---

## 2. Major Architectural Evolution Across Chats

1. **Phases 0–14 Baseline (Chats 1–2):**
   - Built the local-first FastAPI backend (`127.0.0.1:8000`), `InferenceGuard(limit=1)`, FSM/DAG multi-agent engine (`TaskManager`, `PlanValidator`, `PermissionManager`, `AgentOrchestrator`), 30 tools, WinUI 3 (.NET 8) desktop shell, and standalone `Nexora.exe`.
2. **Ollama Removal → Local Hugging Face GGUF Runtime (Chat 3):**
   - Completely removed Ollama (`OllamaService`, `/api/ollama/*`) and replaced it with in-process `llama-cpp-python` + `huggingface_hub` downloader (`LocalModelService`, `ModelDirectoryScanner`, `HuggingFaceDownloader`, `/api/models/*`, `ModelsViewModel`).
   - Added one-command dev launcher (`launch_dev.bat` / `scripts/dev.ps1`).
3. **Host System Access & 44-Tool Expansion (Chats 3–4):**
   - Removed the strict workspace filesystem jail at runtime (`ALLOW_UNRESTRICTED_FILESYSTEM=True`, `ALLOW_ARBITRARY_COMMANDS=True` in `Settings`, while keeping constructor defaults `False` for isolated unit tests and `RiskLevel.SENSITIVE` Tier-2 approval for arbitrary commands).
   - Expanded `ToolRegistry` from **30 → 44 built-in tools** (`memory_propose`, `scheduler_list_jobs`, `scheduler_create_job`, `sandbox_run_code`, `file_read_document`, `file_compress`, `file_extract_archive`, `file_write_xlsx`, `github_get_pr`, `github_post_pr_comment`, `email_list_inbox`, `email_send`, `skill_list`, `mcp_list_servers`).
   - Seeded 5 operational skills (`scripts/seed_nexora_skills.py`) and verified **60/60 (100%)** live local-AI pass, natural-text formatting, and prompt relevance across Suite 1 (`T01–T30`) and Suite 2 (`S01–S30`).
4. **Chat-First UX, High-Level Abstraction & Phase 15 Completion (Chats 3–5):**
   - Model-driven `IntentClassifier` (no hardcoded discourse/greeting lists), dynamic conversation titles, live progress bars, inline turn ordering (`User Prompt -> Assistant Response`), and high-level UI abstraction (no raw JSON, internal tool names, or `task_*` IDs shown in Chat/Tasks UI).
   - Implemented **Phase 15**: SSE token streaming + cancel (`Stop`), cross-module work-item confirmation & dispatch (`Confirm`/`Dismiss` for `SKILL_IMPORT`, `MCP_ONBOARD`, `DESKTOP_VISION`, `SCHEDULE`), global Emergency Stop (`Ctrl+Shift+X`), sanitized Markdown conversation export, and v1.2.0 docs (`README.md`, `CHANGELOG.md`, `RELEASE_NOTES.md`).
   - Applied **Phase 16**: Warm Utility WinUI 3 design system (`SystemDefault` / `Light` / `Dark`) and responsive `ResponsiveSplit` layout.

---

## 3. Latest Verified Status (as of Chat 5 — 2026-11-29)

- **Python Backend Tests (`python -m pytest backend/tests -q --tb=short`):** **390 passed, 3 skipped** (opt-in live tests skipped).
- **WinUI 3 Desktop Release Build (`dotnet build desktop/Nexora.Desktop/Nexora.Desktop.csproj -c Release -p:Platform=x64 --no-restore`):** **0 warnings, 0 errors**.
- **Desktop Unit Tests (`dotnet test desktop/Nexora.Desktop.Tests/Nexora.Desktop.Tests.csproj`):** **74 passed, 1 failed** (see Remaining Items #1 below).
- **Security Audit (`scripts/security-audit.ps1`):** **All 4 gates passed**.
- **Doctor (`scripts/doctor.ps1`):** **Compatible with warnings** (no `.gguf` file in `data/models/` by default).

---

## 4. Remaining Work & New-PC Setup Checklist

### On the New PC (First-Time Setup)
1. **Prerequisites:** Python 3.13+ (with `llama-cpp-python` Vulkan/CPU wheel & `requirements.txt`), .NET 8 SDK / Windows App SDK for WinUI 3, and at least one `.gguf` model (e.g., `Qwen2.5-Coder-7B-Instruct.Q4_K_M.gguf` or `Qwen3.5-2B-Q4_K_M.gguf`) placed in `data/models/` or downloaded via the **Models** tab.
2. **Quick Start & Verify:**
   - `.\launch_dev.bat doctor` — verify Python, `llama_cpp`, .NET SDK, SQLite WAL, and `MODELS_DIR`.
   - `.\launch_dev.bat test` — run all backend + desktop tests and build check.
   - `.\launch_dev.bat` — start FastAPI backend (`127.0.0.1:8000`) + WinUI 3 Desktop app.
   - `python scripts/seed_nexora_skills.py` — seed the 5 built-in operational skills into `data/skills/` if needed.

### Immediate Remaining Items
1. **Fix 1 Failing Desktop Unit Test (`ModelsViewModelTests.ActivateAndDeleteModel_UpdatesState`):**
   - `desktop/Nexora.Core/ViewModels/ModelsViewModel.cs` (`DeleteModelAsync`) calls `LocalModels.Remove(item)` using record equality after `ActivateModelAsync` refreshed `LocalModels` with updated `IsActive`/`IsLoaded` properties. Match by `Name` (or refresh inventory) to fix.
2. **Rebuild Standalone `Nexora.exe`:**
   - Run `.\scripts\package-standalone.ps1` (already configured with `--collect-all llama_cpp --collect-submodules huggingface_hub`) and verify `dist\standalone\Nexora.exe`.
3. **Live GGUF & Live Desktop Opt-In Validation:**
   - Place a `.gguf` model in `data/models/` and test live SSE streaming + `NEXORA_LIVE_DESKTOP=1` fixture validation.
4. **Git Hygiene:**
   - Review and commit pending working-tree changes (`git status -s`), excluding local runtime state (`data/mcp/servers.json`, `data/conversations/`, `data/local_model_settings.json`) as appropriate.
5. **Optional `NEXORA 1.2` UI Spec Extras (if desired):**
   - Global search bar, notifications flyout, chat file attachments, and vertical "signal spine" timeline from `Plans/NEXORA 1.2 — UI Screen, Controls, and Settings Specification.md`.
