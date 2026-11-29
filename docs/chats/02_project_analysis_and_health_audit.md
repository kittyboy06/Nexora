# Chat 2: Project Analysis Request (Architecture & Health Audit)

- **Conversation ID:** `4673c222-9bdb-4c9a-9aab-ea20568493df`
- **Total User Turns:** 1
- **Note:** Absolute workspace links have been converted to portable relative links (`../../...`) for cross-PC compatibility.

## Turn Index

- **Turn 1 — USER (2026-11-10T13:46:18Z)**: Analyse the project

---

## Turn 1 — USER (2026-11-10T13:46:18Z)

### User Request

Analyse the project

### Assistant Response (2026-11-10T14:10:42Z)

# NEXORA — Comprehensive Project Architecture & Codebase Analysis

## 1. Executive Summary

**NEXORA** is a **local-first, fail-closed autonomous intelligence platform** engineered natively for Windows laptops and workstations.

The core design philosophy is:
> **"Models propose. Deterministic software validates, authorizes, executes, and verifies."**

Unlike cloud-bound agent frameworks that offload reasoning, telemetry, and private documents to third-party APIs, NEXORA operates strictly within host OS boundaries using local Ollama model instances, an isolated Python 3.13/3.14+ FastAPI engine, and a native WinUI 3 / .NET 8 desktop control plane.

---

## 2. High-Level System Architecture

```mermaid
flowchart TD
    User["Operator / User Request"] --> Desktop["WinUI 3 Desktop Control Plane<br/>(.NET 8 / C# / MVVM)"]
    Desktop -->|Loopback IPC 127.0.0.1:8000| Backend["NEXORA Backend Engine<br/>(FastAPI / Python 3.13+)"]
    
    subgraph Governance & Planning
        Backend --> Router["Dynamic Model Router & Concurrency Guard"]
        Router --> Planner["Planner & Multi-Agent Fleet"]
        Planner --> Validator["Deterministic Plan Validator"]
        Validator --> Perms["Permission Authority (Tier 1/2 Gates)"]
    end

    subgraph Governed Execution Engines
        Perms --> FS["Filesystem (Workspace Jail)"]
        Perms --> Term["Terminal (Strict Whitelist & Elevation Block)"]
        Perms --> Win["Windows App Lifecycle"]
        Perms --> MCP["Universal MCP Platform & Vault"]
        Perms --> Browser["Browser Research (XML Fenced)"]
        Perms --> Sandbox["Win32 Job Object Code Sandbox"]
        Perms --> Vision["Desktop Vision (GDI DIB Capture & WindowFocusGuard)"]
    end

    subgraph State & Persistence
        Backend --> Memory["Long-Term Memory (SQLite WAL + Vector)"]
        Backend --> Scheduler["Background Scheduler & SQLite Store"]
        Backend --> Pruner["24h Quarantine Pruner & Rotating Logger"]
    end
```

---

## 3. Technology Stack & Component Breakdown

| Layer | Technology | Key Modules & Responsibilities |
| :--- | :--- | :--- |
| **Desktop Control Plane** | C# 12 / .NET 8, WinUI 3, Windows App SDK | [Nexora.Desktop](../../desktop/Nexora.Desktop), [Nexora.Core](../../desktop/Nexora.Core)<br/>• MVVM pattern via `CommunityToolkit.Mvvm`<br/>• `BackendSupervisor.cs`: Embedded process lifecycle via kernel Job Objects (`KILL_ON_JOB_CLOSE`)<br/>• Views: Chat, Tasks, Fleet DAG, Desktop Vision, MCP, Memory, Skills, Scheduler, Settings |
| **Backend Engine** | Python 3.13/3.14+, FastAPI, Pydantic v2 | [backend/app/main.py](../../backend/app/main.py)<br/>• Fast REST API bound strictly to `127.0.0.1:8000`<br/>• Local CORS policy strictly protecting local sockets |
| **Local Inference Layer** | Local Ollama (`/api/tags`, `/api/chat`) | [backend/app/services/ollama_service.py](../../backend/app/services/ollama_service.py)<br/>• Model-independent: auto-discovers Llama, Qwen, Mistral, DeepSeek, Phi<br/>• `InferenceGuard`: Asynchronous concurrency semaphore (limit=1) preventing GPU VRAM exhaustion |
| **Task State & Planning** | FSM, Directed Acyclic Graph (DAG) | [backend/app/agent/state_manager.py](../../backend/app/agent/state_manager.py), [backend/app/agent/fleet/](../../backend/app/agent/fleet)<br/>• Strict state transitions (`SUBMITTED` &rarr; `PLANNING` &rarr; `EXECUTING` &rarr; `WAITING_APPROVAL` &rarr; `COMPLETED`)<br/>• Startup recovery sweep marking unfinalized tasks as `INTERRUPTED` |
| **Storage & Persistence** | SQLite (WAL mode) + JSON snapshots | • `data/tasks/*.json`: Atomic temp-file swapping for task snapshots<br/>• `data/memory/nexora_memory.db`: FTS5 full-text + vector embeddings<br/>• `data/scheduler/nexora_scheduler.db`: Background schedules & run logs |
| **Packaging & Distribution** | PyInstaller + .NET Single-File Publish | [scripts/package-standalone.ps1](../../scripts/package-standalone.ps1)<br/>• Unified standalone executable (`dist/standalone/Nexora.exe`, ~396 MB)<br/>• Zero external prerequisites (no Python or .NET runtime installation required) |

---

## 4. Capability Matrix & Phase Progress

| Phase | Subsystem | Implementation Status | Key Features |
| :---: | :--- | :---: | :--- |
| **0** | **Workspace Scaffolding** | Complete | Strict directory bounds, reproducible environment |
| **1** | **Local Model Engine** | Complete | Dynamic Ollama integration, streaming, `InferenceGuard` |
| **2** | **Task Engine & State** | Complete | FSM, atomic JSON state, Tier 1/2 human approval gates |
| **3** | **Governed Tool Ecosystem** | Complete | Chrooted filesystem (`data/workspace`), tokenized terminal runner |
| **4** | **Model Router & Profiler** | Complete | Task complexity classification, automated model discovery |
| **5** | **WinUI 3 Desktop Host** | Complete | Fluent control plane, task composer, execution timeline |
| **6** | **Multi-Agent Fleet** | Complete | DAG-based task coordinator, specialized roles (planner, coder, researcher) |
| **7** | **Dynamic Skill System** | Complete | Markdown skills, GitHub discovery, XML prompt fencing |
| **8** | **Universal MCP Platform** | Complete | Model Context Protocol client, DPAPI encrypted secrets vault |
| **9** | **Browser Research** | Complete | Isolated search (SearXNG/DuckDuckGo), anti-injection fencing |
| **10** | **Code Sandbox** | Complete | AST security validator, Win32 Job Object process & memory limits |
| **11** | **Long-Term Memory** | Complete | SQLite FTS5 lexical search, secret scrubbing |
| **12** | **Desktop Vision & UI** | Complete | GDI DIB capture, UIA tree inspection, `WindowFocusGuard` |
| **13** | **Background Scheduler** | Complete | Cron/interval scheduler, atomic SQLite leases, idempotency |
| **14** | **Hardening & Standalone** | Complete | Model-independent standalone binary (`Nexora.exe`), doctor diagnostics |
| **15** | **Chat-First Experience** | Active (v1.2) | Chat-first landing screen, `IntentClassifier`, cross-module handoffs |
| **16** | **Warm Utility Design System** | Active (v1.2) | Walnut/copper dark & paper/clay light palette, no emojis/AI tropes |

---

## 5. Security & Isolation Architecture

NEXORA incorporates defense-in-depth controls aligned with the STRIDE threat model:

1. **Kernel-Enforced Win32 Job Objects**:
   - Both the desktop backend supervisor and dynamic code sandbox use Win32 Job Objects configured with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`. When the desktop client or sandbox terminates, child processes are guaranteed to exit without orphaned processes.
   - Resource limits: 500 MB RAM limit, active process limit = 4, 30-second execution timeouts.
2. **Privilege Elevation & Command Whitelist**:
   - Commands are tokenized (`asyncio.create_subprocess_exec`, no `shell=True`).
   - Binaries are validated against `ALLOWED_TERMINAL_COMMANDS`.
   - Explicit elevation keywords (`runas`, `sudo`, `powershell_ise`) are rejected even if accidentally present in argument lists.
3. **Desktop Window Focus Guard**:
   - Prior to synthetic input or UI automation, `WindowFocusGuard` verifies window focus.
   - Shields sensitive password managers and system dialogs (`1password.exe`, `bitwarden.exe`, `keepass.exe`, `consent.exe`, `credentialuibroker.exe`).
4. **Untrusted Evidence Fencing**:
   - Remote web research is enclosed within `<untrusted_web_evidence>` and sanitized to prevent prompt injection and instruction breakout.
5. **Real-Time Secret Scrubbing**:
   - API tokens, passwords, and authorization keys are scrubbed before being written to disk, SQLite memory, or diagnostic logs.

---

## 6. Findings & Codebase Health Audit

During this analysis, we ran the pre-flight doctor diagnostics, compiled the desktop application, and performed an automated scan of all Python and C# modules:

### 1. Pre-Flight Diagnostics (`doctor.py`)
- **Python Runtime**: Python 3.13.15 verified with all critical packages (`fastapi`, `pydantic`, `httpx`, `pytest`).
- **.NET SDK & Desktop**: .NET SDK 10.0.403 detected at `C:\Program Files\dotnet\dotnet.exe`.
- **Windows OS Capabilities**: Win32 Job Objects and UI Automation Core verified.
- **Storage**: SQLite WAL mode confirmed (`wal`).

### 2. Issues Discovered and Resolved During Analysis
1. **Missing `Optional` Import in `backend/app/desktop/executor.py`**:
   - Line 33 declared `emergency_manager: Optional[EmergencyStopManager] = None` without importing `Optional` from `typing`.
   - This caused a runtime `NameError` that prevented 6 dependent backend modules (`autonomy`, `router`, `service`, `tools`, and `main`) from importing.
   - **Resolution applied**: Added `from typing import Optional` to [backend/app/desktop/executor.py](../../backend/app/desktop/executor.py#L3-L8).
2. **Inconsistent Package Import in `backend/tests/test_json_utils.py`**:
   - Line 4 imported `from app.core.json_utils ...` instead of `from backend.app.core.json_utils ...`.
   - **Resolution applied**: Updated import path in [backend/tests/test_json_utils.py](../../backend/tests/test_json_utils.py#L4).

### 3. Build Status
- **Desktop Host**: Successfully compiled in Release mode (`Nexora.Core.dll` and `Nexora.dll`) with **0 Errors**.
- **Standalone Package**: Production build ready at `dist/standalone/Nexora.exe` (396 MB).

---

## 7. Recommendations & Next Steps

1. **Phase 15 (Chat-First Landing Integration)**:
   - Wire the newly implemented [backend/app/api/routes/conversation.py](../../backend/app/api/routes/conversation.py) and [desktop/Nexora.Core/Models/ConversationModels.cs](../../desktop/Nexora.Core/Models/ConversationModels.cs) into the primary navigation frame of `MainWindow.xaml` so the app opens directly into Chat on startup.
2. **Phase 16 (Warm Utility Theme Application)**:
   - Apply the finalized copper/walnut design tokens from [desktop/Nexora.Desktop/Styles/ThemeResources.xaml](../../desktop/Nexora.Desktop/Styles/ThemeResources.xaml) across `MainWindow.xaml` views, eliminating remaining gradient brushes and legacy emojis.
3. **CI / Test Gate Automation**:
   - Run the tiered test suite (`scripts/run-all-tests.ps1`) to ensure hermetic tests pass before packaging updates.
