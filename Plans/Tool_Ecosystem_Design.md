# NEXORA — AI Agent Tool Ecosystem Design

> **Status:** Design Validated (Brainstorming Complete)  
> **Date:** 2026-12-05  
> **Source Specification:** [NEXORA_AI_Tool_Ecosystem.md](../docs/NEXORA_AI_Tool_Ecosystem.md)

---

## 1. Understanding Summary
- **What is being built:** A unified, centrally governed **NEXORA Tool Ecosystem** spanning Native tools, MCP tools (`stdio` + `http`/`sse`), and Agent-Generated tools, paired with a dedicated **Tools** left-rail workspace in the WinUI 3 app and a 3-wave roadmap across all 15 tool categories.
- **Why it exists:** To close capability gaps across NEXORA's 15 tool categories incrementally, automate safe missing-tool creation, and give operators one place to inspect tools, permissions, and execution history.
- **Who it is for:** Local Windows NEXORA operators and developers running local GGUF (and optional AirLLM) models on a single-user workstation.
- **Key constraints:**
  - **All enabled tools always injected:** Every enabled Native, MCP, and Generated tool is passed into agent prompts (`compact_tool_specs`) rather than dynamically hidden.
  - **Missing tool workflow:** Generate Python tool → Static AST Validation → Win32 Job Object Sandbox Trial → Explicit Operator Approval → Register in `ToolRegistry`.
  - **Incremental rollout:** 3-Wave roadmap across all 15 categories rather than building all 15 at once.
  - **Desktop UI:** Dedicated **Tools** icon in the WinUI 3 left navigation rail (`Installed Tools`, `Generated Tools`, `Permissions`, `Execution History`, linked to `MCP`).
  - **Fail-closed governance:** Models propose tool calls; deterministic Python validates schemas, enforces Tier 1/2 approvals, fences external outputs as untrusted, and logs executions.
- **Explicit non-goals:**
  - Implementing all 15 tool categories simultaneously in a single release.
  - Bypassing operator approval for `SENSITIVE` tools or newly generated tools.
  - Multi-user/cloud SaaS hosting or dynamic hiding/filtering of registered tools from prompts.

---

## 2. Assumptions & Non-Functional Requirements
- **Performance:** Injecting all tools into local GGUF prompts (`MODEL_N_CTX = 8192` default) relies on ultra-compact tool schemas (`compact_tool_specs`) so ~60–120 tools stay within budget; `/api/tools` catalog and history queries target `< 100ms` locally.
- **Scale:** Single-user local Windows desktop; up to ~150 combined Native + MCP + Generated tools, with `execution_history.db` bounded/pruned at 5,000 rows.
- **Security & Privacy:** 100% local execution by default; credentials stored only in DPAPI-protected `McpVaultService` (`ref:vault/<key>`) and scrubbed from logs/memory; generated tools constrained by `AstSecurityValidator` and Win32 Job Object quotas (500 MB RAM, max 4 processes, 30s timeout).
- **Reliability:** Atomic persistence for generated/approved tools and execution history; failing MCP or external tools return structured errors without crashing active tasks.
- **Maintenance:** Every tool conforms to `BaseTool` + Pydantic `args_schema` and modular `register_*_tools()` wiring so standalone PyInstaller (`Nexora.exe`) packaging and hermetic offline unit tests remain intact.

---

## 3. Decision Log

| # | Decision | Alternatives Considered | Why Chosen |
|---|---|---|---|
| D1 | **Inject all enabled tools into prompts** | Top-K dynamic discovery; static role-only subsets | Guarantees full capability visibility across turns; mitigated via compact spec encoding |
| D2 | **Generate → AST Validate → Sandbox Trial → Approve → Register** | Save disabled for manual review; disallow generation | Balances autonomous self-extension with fail-closed Win32 sandbox & human approval |
| D3 | **3-Wave incremental rollout across 15 categories** | Build all 15 categories at once; single category only | Delivers high-value dev/browser tools first while keeping a clear path for all 15 |
| D4 | **Dedicated "Tools" left-rail workspace** | Embed in Tasks/MCP; backend API only | Directly fulfills Section 6 Marketplace visibility & permission governance |
| D5 | **Approach A: Extend `ToolRegistry` in-place** | Parallel `ToolHubService`; out-of-process MCP plugins | Single source of truth, minimal complexity, clean standalone `.exe` packaging |

---

## 4. Final Design

### 4.1 Architecture & Central Registry
`ToolRegistry` (`backend/app/tools/registry.py`) acts as the single governed hub for all tools:

```text
[Native Packs] ──┐
[MCP Bridge]   ──┼─▶ ToolRegistry (source, category, risk_level, enabled)
[Gen Bridge]   ──┘         │
                           ├──▶ Planner (compact_tool_specs -> all enabled tools)
                           ├──▶ Executor -> PermissionManager -> Tool.execute() -> Ledger
                           └──▶ /api/tools/* -> WinUI 3 "Tools" Workspace
```

- **Unified Metadata:** `BaseTool` / `ToolRegistry` tracks `source` (`"native" | "mcp" | "generated"`), `category` (`"01"`–`"15"`), `source_id` (MCP server ID or generated tool ID), and `enabled` (persisted via `data/tools/tool_overrides.json`).
- **Context-Budget Protection:** `Planner` injects all enabled tools, and `compact_tool_specs()` limits descriptions (`<= 80` chars) and encodes parameter types concisely (`path:str*`, `limit:int`) to keep ~90 tools within ~3,000 tokens.
- **Uniform Governance:** `McpToolBridge` and `GeneratedToolBridgeManager` register/unregister directly into `ToolRegistry` so all tools share identical schema validation and `PermissionManager` gates.

### 4.2 Components & Data Flow

#### Missing-Tool Generation Loop (`sandbox_propose_tool`)
1. **Propose:** When no existing Native or MCP tool fits, `Planner` calls `sandbox_propose_tool(name, description, args_schema_json, python_code, test_inputs)` (`RiskLevel.SENSITIVE`).
2. **Validate & Trial:** `SandboxOrchestrationService` validates source via `AstSecurityValidator` and runs the trial inside the Win32 Job Object sandbox, recording immutable evidence in `SandboxEvidenceStore`.
3. **Approval Gate:** `PermissionManager` transitions the task to `WAITING_APPROVAL` and presents the code, AST report, and trial output to the operator.
4. **Promote:** Upon approval, `GeneratedToolRegistry` persists the tool (`source="generated"`, `is_approved=True`) and `GeneratedToolBridgeManager` hot-registers it into `ToolRegistry`.

#### Execution Ledger & Unified API (`backend/app/tools/router.py`)
- **`ToolExecutionLedger`:** SQLite WAL table (`data/tools/execution_history.db`, capped/pruned at 5,000 rows) recording `execution_id`, `task_id`, `tool_name`, `source`, `status`, `duration_ms`, `risk_level`, and secret-scrubbed summary on every `Executor` invocation.
- **API Endpoints:**
  - `GET /api/tools` — unified catalog across Native, MCP, and Generated tools.
  - `PATCH /api/tools/{tool_name}` — toggle `enabled` or update `risk_level` override.
  - `GET /api/tools/history` — paginated execution history filtered by tool or source.

### 4.3 3-Wave Category Roadmap (All 15 Categories)
Existing 45 tools (Filesystem, Windows/Desktop Vision, Terminal, Research, Memory, Sandbox, Scheduler, Skills, MCP, Connectors) are preserved and extended:

- **Wave 1 — Core Autonomy & Engineering:**
  - *02 Browser & Internet:* Stateful `browser_navigate`, `browser_click`, `browser_type`, `browser_dom_snapshot` (extending `PlaywrightBrowserEngine`).
  - *05 Software Engineering:* `code_search`, `code_patch_diff`, `code_run_tests`.
  - *07 Git & Repo:* `git_status`, `git_diff`, `git_log`, `git_branch_commit` (alongside `github_*`).
  - *13 API & MCP:* `http_request` (SSRF-guarded REST/GraphQL) + existing `mcp_*`.
  - *12 System & Hardware:* `system_gpu_vram`, `system_processes`, `system_network_status`.
- **Wave 2 — Data, Docs & Multimodal Intelligence:**
  - *03 Filesystem & Docs:* `file_pdf_tables`, `file_convert`.
  - *04 Terminal & Dev:* `terminal_tail_log`, `env_inspect`.
  - *08 Database & Data:* `db_sqlite_query` (read-only `PRAGMA query_only = ON` by default; `SENSITIVE` for writes), `db_schema_inspect` (+ optional Postgres/MySQL).
  - *10 Vision & Image:* `vision_ocr` (local Windows OCR / Tesseract), `vision_analyze_image`.
  - *11 Audio & Video:* `media_metadata`, `audio_transcribe`, `video_extract_frames`.
- **Wave 3 — Deep Integration & Fleet Coordination:**
  - *01 Computer Control:* Multi-monitor bounds, clipboard read/write, drag-and-drop.
  - *06 App Integrations:* Curated MCP presets & CLI wrappers (VS Code, Docker, Obsidian, Blender, Stitch).
  - *09 Memory, 14 Scheduling, 15 Workflow:* Memory consolidation, file-watcher triggers, and `fleet_delegate_subtask`.

### 4.4 Desktop UI — Dedicated "Tools" Workspace
Add a **Tools** icon to the WinUI 3 left navigation rail (`ToolsViewModel` in `Nexora.Core` + view in `MainWindow.xaml`) with 4 sub-tabs:
1. **Installed Tools:** Filterable by source (`All`, `Native`, `MCP`, `Generated`) and category (`01`–`15`), with enable/disable toggles.
2. **Generated Tools:** Source preview, AST validation status, sandbox trial evidence, approve/revoke controls.
3. **Permissions:** View and manage `SAFE` vs `SENSITIVE` approval policies per tool.
4. **Execution History:** Live filterable log from `/api/tools/history` + quick link to **MCP Servers**.

### 4.5 Error Handling, Edge Cases & Testing Strategy
- **Context Overflow Protection:** If total tool specs cross ~45% of `MODEL_N_CTX`, `compact_tool_specs()` automatically trims optional parameter descriptions while preserving all tool names and required parameters, and logs a warning.
- **Name Collisions:** MCP tools remain namespaced (`mcp_<server_id>_<tool>`); generated tools require `gen_<name>` and cannot shadow Native tools.
- **SSRF & DB Safety:** `browser_*` and `http_request` enforce `validate_url_against_ssrf()` and wrap responses in `<untrusted_web_evidence>`; `db_sqlite_query` enforces read-only by default.
- **Failure Isolation:** Failed sandbox trials never enter `GeneratedToolRegistry`; crashed MCP servers mark their bridged tools unavailable without crashing the orchestrator.
- **Verification:**
  - *Backend (`pytest`):* Tests for `ToolRegistry` metadata/overrides, `ToolExecutionLedger`, `compact_tool_specs()` bounds, `sandbox_propose_tool` AST/Job-Object flow, `/api/tools/*`, and offline mocked tests per Wave pack.
  - *Desktop (`.NET xUnit` + WinUI 3):* `ToolsViewModelTests` + `Release x64` build verification.
