# Nexora 30×30 Task-to-Tool Many-to-Many Evaluation Design

**Date:** 2026-11-27  
**Status:** Approved for Implementation

---

## 1. Understanding Summary
- **Goal:** Source **30 diverse real-world AI agent tasks** (20 aligned across Nexora's 6 active tool sectors + 10 cross-sector/stretch tasks) and evaluate **every registered Nexora tool against every task** (30 × 30 = **900 pairs**), plus a **30-task feasibility audit** determining whether each task is executable end-to-end in Nexora and why blocked/unexecutable tasks fail.
- **Target Audience:** Nexora maintainers diagnosing tool coverage, planner routing constraints, permission/policy friction, and missing capabilities.
- **Outputs:**
  1. Runnable Python evaluator: `scripts/eval_nexora_matrix.py`
  2. Structured JSON matrix & diagnostics: `diagnostics/nexora_matrix_results.json`
  3. Comprehensive Markdown report: `diagnostics/NEXORA_TOOL_TASK_EVALUATION.md`
  4. Filterable Interactive HTML Matrix Dashboard: `diagnostics/nexora_matrix_dashboard.html`

## 2. Assumptions & Non-Functional Requirements
- **Isolated Execution:** All 900 tool calls run inside a temporary isolated workspace (`tempfile.TemporaryDirectory`) with disposable targets for destructive tools (`file_delete`, `app_close`, `desktop_execute_action`), and deterministic HTTP/UIA/process fixtures so the host OS and repo files remain untouched.
- **Real Governance Preserved:** `PlanValidator`, `PermissionManager` (`RiskLevel.SAFE` / `CONTROLLED` / `SENSITIVE`), `FilesystemService` workspace jail, `TerminalService` command allowlist (`python`, `pip`, `git`, `node`, `npm`, `pytest`, `systeminfo`, `whoami`, `ipconfig`), `AppService` protected-process filter, `WindowFocusGuard` shielded-window filter, and `DomainPolicy` Anti-SSRF checks remain active so real policy failures are faithfully captured.
- **Performance:** Full 900-pair run completes in under 30 seconds with a 5-second per-cell timeout.
- **Reproducibility:** Deterministic task fixtures and controlled stubs (`--live-web` optional toggle if live network probing is desired later).

## 3. Decision Log
| Decision | Alternatives Considered | Why Chosen |
| :--- | :--- | :--- |
| Dual-Layer Evaluator (900 Tool×Task Execution Matrix + 30 Task Feasibility Audit) | Pytest-only binary matrix; Live Ollama E2E loop | Distinguishes tool-level execution failures from planner routing, approval-gate blocks, and missing tool capabilities |
| Balanced 30-Task Catalog (20 sector-aligned + 10 stretch tasks) | 30 purely internal tasks; 30 purely external benchmarks | Tests every existing Nexora tool sector thoroughly while exposing real capability boundaries |
| Isolated deterministic fixtures by default (+ optional `--live-web`) | Live internet & live host desktop automation | Prevents destructive side effects and network flakiness while exercising real Nexora service/validation code |
| Static single-file HTML dashboard + Markdown + JSON in `diagnostics/` | Terminal output only | Provides immediate visual filtering across 900 cells and durable machine/human-readable artifacts |

## 4. Failure & Feasibility Taxonomy
### Cell-Level Status (`PASS` / `FAIL`) & Reason Codes
- `PASS` — Tool semantically fits the task (or is an active primary/supporting step) and executes cleanly in the isolated harness.
- `FAIL_CAPABILITY_MISMATCH` — Tool's domain cannot satisfy the task's intent (e.g., `file_delete` on a web research task).
- `FAIL_SCHEMA_OR_ARG` — Tool requires structured inputs (`pid`, `hwnd`, `url`, `source`/`destination`) that the task does not supply or cannot ground.
- `FAIL_PERMISSION_GATE` — Blocked by `PermissionManager` (`RiskLevel.SENSITIVE` requires explicit human Tier-2 approval).
- `FAIL_SECURITY_POLICY` — Blocked by workspace jail (`PathTraversalException`), terminal allowlist (`CommandNotAllowedException`), shielded window (`ShieldedWindowException`), protected process guard, or Anti-SSRF (`SsrfSecurityError`).
- `FAIL_RUNTIME_OR_ENV` — Tool applicable in principle, but fails due to missing runtime state/dependency/fixture (e.g., no bound window, empty memory store, missing package, unavailable binary).

### Task-Level Feasibility Verdicts
- `POSSIBLE_AUTO` — Executable autonomously via `SAFE`/`CONTROLLED` tools with `AUTO_APPROVE_CONTROLLED=True`.
- `POSSIBLE_WITH_APPROVAL` — Executable end-to-end, but pauses at `PermissionManager` Tier-2 `WAITING_APPROVAL` gate (`SENSITIVE` tools).
- `PARTIALLY_POSSIBLE` — Core read/prep steps work, but full completion is blocked by planner routing (`TaskKind.RESEARCH` tool-filtering), workspace jail, allowlist, or missing sub-capability.
- `NOT_POSSIBLE_MISSING_TOOL` — Requires capabilities not present in Nexora's 30 built-in tools (requires external `mcp__*` server, `gen__*` generated tool, or new native subsystem).
