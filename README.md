# NEXORA 2.0

**NEXORA** is a local-first autonomous intelligence platform combining multi-step planning, governed tool execution, evidence verification, persistent per-user memory, and local `llama.cpp` inference inside a modular Rust + React + Tauri v2 workspace.

---

## Key Capabilities (Implemented: M0–M5)

### 1. Local Inference & Hardware-Aware Sidecar (`nexora-llm`)
- **Managed `llama-server` Sidecar**: Automatically starts, monitors, and unloads `llama-server` alongside the backend (hidden background process on Windows via `CREATE_NO_WINDOW`).
- **Dual Compute Backends**: Auto-detects NVIDIA CUDA GPUs (`nvidia-smi -L`) and selects `bin/cuda/llama-server` when available, falling back cleanly to `bin/cpu/llama-server`.
- **Dynamic Model Discovery**: Scans any user-selected models folder for `.gguf` files, displays short model names with an expandable info panel (filename, quantization, size, role, path), and persists settings in SQLite.
- **Fair GPU Queue**: `FairInferenceQueue` schedules concurrent multi-user inference requests round-robin with stateless per-turn isolation.

### 2. Multi-User Auth & Strict Per-User Isolation (`nexora-domain`, `nexora-storage`, `nexora-api`)
- **Mandatory Login Gate (`AuthGate`)**: Supports sign-in by `username` or `email` with **Argon2id** password hashing, short-lived **HS256 JWT** access tokens (15-min TTL), and SHA-256 hashed rotating **refresh tokens**.
- **Roles & Admin Controls**: `Owner`, `Admin`, and `User` roles; self-registration locks automatically after initial Owner setup. Includes Admin User Management (create/enable/disable users) and user-bound device pairing.
- **Hybrid SQLite Layout**:
  - `data/system.db` — user accounts, roles, refresh tokens, paired devices, JWT signing secret, and daily token usage (`user_daily_tokens`).
  - `data/users/<username>/user.db` + `workspace/` — strictly isolated per-user conversations, messages, Combined Learning, explicit memories, objectives, plans, and event logs.
- **Daily Token Usage Tracking**: Records per-user daily and all-time token consumption, displayed next to the user's nickname in the top bar and visualized in a monthly **Daily Token Usage Calendar** in Settings.

### 3. Three Continuity Systems (`nexora-storage`, `nexora-orchestrator`, `nexora-context`)
- **Conversation Archive**: Multi-thread chat history with search, deletion, and per-conversation `exclude_from_learning` control.
- **Personalization & Learning Engine**:
  - **Combined Learning (`combined_learning` table)**: Background LLM compiler strips `<think>` tags and merges durable user context into a single cohesive paragraph (never mixed with manual items).
  - **Explicit Personalization Memories (`memory_items` table)**: User-managed preferences and instructions with keyword retrieval and active-memory fallback.
- **Behavioral Brain (`policy_rules`)**: Immutable core safety rules (`core.no_fabricated_completion`, default-deny unscoped side effects, approval gates) plus user-toggleable policies.
- **9-Layer `ContextAssembler`**: Deterministic prompt assembly keeping untrusted content wrapped and separated from system rules.

### 4. Governed Autonomous Task Loop (`nexora-orchestrator`, `nexora-tools`, `nexora-verify`, `nexora-policy`)
- **Objective & Step State Machines**: Optimistic-concurrency-checked transitions (`created` → `awaiting_plan_approval` → `ready` → `running` → `verifying` → `completed`).
- **Scoped Read-Only Tools**: `fs.list`, `fs.read`, and `fs.search` with symlink-escape and path-traversal protection.
- **Verification & Loop Guard**: Blocks false completion without recorded evidence and halts repeated identical actions.
- **Durable Event Stream**: Append-only event log with WebSocket replay (`/api/v1/events/ws?since_sequence=...`).

### 5. Hybrid RAG & Vector Retrieval (`nexora-llm`, `nexora-storage`, `nexora-orchestrator`)
- **Dedicated Embedding Sidecar**: `LlamaEmbeddingSidecar` (`llama-server --embeddings` on port `8082`, CUDA-first with CPU fallback) supporting auto-discovery or explicit **Use for RAG** model selection in an optional separate RAG folder (`/api/v1/rag/config`, Admin-only `/api/v1/models/browse`).
- **Per-User Hybrid Index**: `rag_chunks` + `rag_chunks_fts` (SQLite FTS5 `porter unicode61` + vector cosine similarity fused with Reciprocal Rank Fusion `k=60`) inside `users/<username>/user.db` across chats, memories, local docs, and tool discovery. *(Vector similarity currently runs as a pure-Rust cosine scan over `f32` blobs stored in SQLite; `sqlite-vec` can be introduced later if chunk volume warrants it.)*
- **Atomic Hygiene & Agent Integration**: Deleting or excluding a conversation from learning purges its RAG chunks atomically. `AgentRunner` injects top Hybrid RAG excerpts inside `<untrusted_data>` during autonomous step execution.

### 6. Desktop & Web Workspace (`src-tauri`, `ui/`)
- **Standalone Native Windows App**: Tauri v2 desktop binary (`dist-windows/NEXORA.exe`) with `ui/dist` embedded directly into the Axum server via `rust-embed`.
- **Modular React + TypeScript UI**: Code-split lazy-loaded sections (`ChatSection`, `TasksSection`, `ModelsSection`, `ToolsSection`, `SettingsSection`, `AuthGate`, `LoadingScreen`).
- **Chat Experience**:
  - Animated collapsible chat history sidebar.
  - Inline model switcher dropdown and uncapped reasoning **Effort** selector (`Low` / `Med` / `High`).
  - Live token-by-token SSE streaming (`/api/v1/chat/stream`), collapsible `<think>` **Thinking Process** panel, Markdown tables, headings, lists, blockquotes, and syntax-fenced code blocks with copy buttons.
  - Dynamic `LoadingScreen` (`0%–100%`) for app startup and sidecar model loading.

---

## Workspace Architecture

```text
Nexora/
├── Cargo.toml                  # Rust workspace manifest
├── build-windows.bat           # One-click standalone Windows build (UI + Tauri release)
├── start-nexora.bat            # Dev launcher (backend + Vite dev server)
├── scripts/
│   └── build-windows.ps1       # Packages target/release/nexora-desktop.exe -> dist-windows/NEXORA.exe
├── crates/
│   ├── nexora-domain/          # Core IDs, entities, state machines, auth & continuity types
│   ├── nexora-storage/         # SQLite migrations, SystemStore, UserStorePool, Hybrid RAG (rag.rs)
│   ├── nexora-llm/             # LlmProvider, LlamaServerProvider, LlamaEmbeddingSidecar, FairInferenceQueue, MockLlmProvider
│   ├── nexora-policy/          # Deterministic path-escape & policy gate
│   ├── nexora-tools/           # ExecutionRuntime & M2 read-only filesystem tools
│   ├── nexora-verify/          # Evidence completion gate & loop guard
│   ├── nexora-context/         # 9-layer ContextAssembler (with untrusted RAG & chat wrappers)
│   ├── nexora-orchestrator/    # AgentRunner, DAG planning, Combined Learning compiler, Hybrid RAG (rag.rs)
│   ├── nexora-api/             # Axum HTTP/SSE/WS router, JWT/Bearer middleware, embedded UI assets
│   └── nexora-server/          # Standalone HTTP server + `enroll_user` CLI utility
├── src-tauri/                  # Tauri v2 native desktop wrapper (nexora-desktop)
├── ui/                         # React 19 + TypeScript + Vite frontend
├── bin/                        # Place cpu/ and cuda/ llama-server binaries here
├── models/                     # Default GGUF models directory (configurable in UI)
└── dist-windows/               # Packaged standalone NEXORA.exe output
```

---

## Quick Start

### Prerequisites
- **Rust** (stable toolchain, Edition 2024)
- **Node.js** (v18+ / npm)
- **llama.cpp binaries**: Place `llama-server.exe` (and CUDA DLLs if using GPU) under `bin/cpu/` and/or `bin/cuda/` (or `dist-windows/bin/`).
- **GGUF Models**: Place `.gguf` models in `models/` or any folder you select in **Models → Models folder**.

### Option 1: Build Standalone Windows Application
Run the root build script (builds `ui/dist`, compiles `nexora-desktop` in release mode, and outputs `dist-windows/NEXORA.exe`):

```bat
build-windows.bat
```

Then launch `dist-windows\NEXORA.exe`.

### Option 2: Local Development Mode (Backend + Vite HMR)
```bat
start-nexora.bat
```
Or run manually in two terminals:
```powershell
# Terminal 1 — Backend
$env:NEXORA_API_TOKEN = "dev-token"
cargo run -p nexora-server

# Terminal 2 — Frontend
cd ui
npm install
npm run dev
```

### Enrolling an Admin / User via CLI
On first launch, the login screen prompts you to create the initial **Owner** account. You can also enroll users directly into `system.db` via CLI:

```powershell
cargo run -p nexora-server --bin enroll_user -- "dist-windows/data" "<username>" "<email>" "<password>" owner
```

---

## Testing

Run the full Rust workspace test suite (unit, storage, orchestrator, queue fairness, and API multi-user isolation contract tests):

```powershell
cargo test --workspace
```

Build and type-check the frontend:

```powershell
cd ui
npm run build
```

---

## Roadmap Status

| Milestone | Scope | Status |
|---|---|---|
| **M0** | Specification, threat model, module boundaries | Complete |
| **M1** | Durable SQLite core, event log, state machines, Axum API, Task View | Complete |
| **M2** | Embedded `llama-server` sidecar (CPU/CUDA), agent loop, read-only tools, evidence & policy gates | Complete |
| **M3** | Conversation archive, Combined Learning + explicit memories, behavioral brain, `ContextAssembler`, native Tauri v2 app | Complete |
| **M4** | Multi-user Argon2id + JWT auth, `system.db` + `users/<username>/user.db` isolation, `FairInferenceQueue`, daily token calendar | Complete |
| **M5** | Hybrid RAG & vector retrieval (`llama-server --embeddings`, FTS5 + cosine vector RRF `k=60`; pure-Rust blob scan today, `sqlite-vec` optional for scale) | Complete |
| **M6** | Per-user skills registry & MCP servers with trust controls | Next |
| **M7–M10** | Persistent background scheduler, model capability routing, bounded replanning, product polish | Planned |
