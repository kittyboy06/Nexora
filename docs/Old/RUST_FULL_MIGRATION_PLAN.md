# NEXORA Full Rust + Tauri v2 Implementation Plan

**Target Stack:** Rust Workspace (`nexora-core`, `nexora-llm`, `nexora-agent`, `src-tauri`) + React / TypeScript / Vite (`ui/`)  
**Legacy Reference:** `backup/backend/app/` (18 subsystems) & `backup/desktop/` (WinUI 3 + `Nexora.Core`)  
**Architecture Record:** [CROSS_PLATFORM_RUST_ARCHITECTURE.md](./CROSS_PLATFORM_RUST_ARCHITECTURE.md)

---

## 1. Subsystem & UI Mapping

### 1.1 Backend (`backup/backend/app/` -> Rust Crates)

| Legacy Python Module | Target Rust Crate | Target Module(s) | Key Responsibilities |
| :--- | :--- | :--- | :--- |
| `core/` | `nexora-core` | `config`, `error`, `logging`, `crypto`, `paths` | App settings, structured errors, rotating secret-scrubbed logs, OS paths |
| `models/` | `nexora-core` / `nexora-llm` | `types`, `gguf`, `router`, `profiler` | Domain DTOs, GGUF metadata, dynamic model routing & latency calibration |
| `services/` | `nexora-llm` | `sidecar`, `hf_download`, `health` | `llama-server` lifecycle, Hugging Face SHA-256 downloads, GPU/CPU guard |
| `conversation/` | `nexora-agent` | `conversation`, `store` | Persistent threads, message history, SQLite WAL storage |
| `agent/` | `nexora-agent` | `runtime`, `planner`, `fleet`, `dag` | Finite state machine, plan validator, multi-agent DAG coordinator |
| `permissions/` | `nexora-core` | `permissions` | Tier 1 / Tier 2 approval gates, fail-closed policy enforcement |
| `tools/` | `nexora-agent` | `tools::fs`, `tools::terminal`, `tools::apps` | Workspace-jailed filesystem, tokenized shell runner, app lifecycle |
| `sandbox/` | `nexora-core` / `nexora-agent` | `sandbox` | AST/command validation, Win32 Job Objects / Unix `rlimit` quotas |
| `memory/` | `nexora-agent` | `memory` | SQLite FTS5 lexical search, vector embeddings, secret scrubbing |
| `rag/` | `nexora-agent` | `rag` | Document chunking (PDF/text/code), indexing, hybrid retrieval |
| `cache/` | `nexora-core` / `nexora-agent` | `cache` | Semantic & response caching with TTL and eviction |
| `skills/` | `nexora-agent` | `skills` | Markdown skill loader, GitHub discovery, semver, XML prompt builder |
| `mcp/` | `nexora-agent` | `mcp`, `vault` | Universal MCP stdio/SSE client, process supervision, encrypted vault |
| `research/` | `nexora-agent` | `research` | Web search, HTML extraction, XML anti-prompt-injection fencing |
| `desktop/` | `nexora-core` / `nexora-agent` | `vision`, `automation` | Cross-platform screen capture & UI tree traits (Win32 GDI/UIA on Windows) |
| `scheduler/` | `nexora-agent` | `scheduler` | Cron/interval background tasks, atomic SQLite leases, idempotency |
| `api/` | `src-tauri` | `commands`, `events` | Tauri IPC commands & streaming events (optional local Axum HTTP/SSE) |
| `cli/` | `crates/nexora-cli` (future) | `main` | Headless CLI, doctor diagnostics, backup/restore |

### 1.2 Frontend (`backup/desktop/` -> `ui/` React + TypeScript)

| Legacy WinUI 3 View / ViewModel | Target React Component / Store | Purpose |
| :--- | :--- | :--- |
| `MainViewModel` + `WorkspaceNavigationState` | `AppShell` + Router/Tabs | Top-level navigation, backend status indicator, theme switcher |
| `ChatView` + `ChatViewModel` + `ChatStreamingCoordinator` | `features/chat/` | Chat-first workspace, streaming tokens, `ThinkingBlockParser`, `MarkdownBlockParser` |
| `TasksView` + `TaskComposerViewModel` + `TaskDetailViewModel` | `features/tasks/` | Execution timeline, DAG progress, task composer, step inspection |
| `ApprovalDialogViewModel` | `components/ApprovalModal` | Tier 1/2 tool execution confirmation & diff/command preview |
| `ModelsView` + `ModelsViewModel` | `features/models/` | Local `.gguf` scanner, HF download manager, active model switcher |
| `ToolsView` + `GeneratedToolsViewModel` + `RagAndCacheViewModel` | `features/tools/` | Governed tool registry, sandboxed tool runner, RAG & cache stats |
| `SkillsView` + `SkillsViewModel` | `features/skills/` | Installed markdown skills, GitHub discovery, enable/disable toggles |
| `McpView` + `McpViewModel` | `features/mcp/` | MCP server connections, stdio status, encrypted vault management |
| `SettingsView` + `BackendStatusViewModel` | `features/settings/` | Theme (Light/Dark/High-Contrast), model/hardware config, diagnostics |
| `CompanionWindow` | `features/companion/` | Secondary Tauri compact floating window for quick prompts & vision |

---

## 2. Recommended Rust & Frontend Crates

| Concern | Rust / JS Choice |
| :--- | :--- |
| **Async Runtime & HTTP** | `tokio`, `reqwest` (`rustls-tls`), `axum` (if local HTTP/SSE needed) |
| **SQLite + FTS5** | `rusqlite` (`bundled` feature for zero external SQLite dependency) |
| **Serialization & Config** | `serde`, `serde_json`, `serde_yaml`, `directories` |
| **Crypto & Vault** | `ring` / `aes-gcm` + `argon2`, `sha2` |
| **HTML / PDF Parsing** | `scraper` / `html2text`, `lopdf` / `pdf-extract` |
| **Scheduling & Cron** | `cron` + `tokio::time` |
| **OS Isolation & Vision** | `windows` crate (Job Objects, GDI, UIA) gated by `#[cfg(target_os = "windows")]`; `nix` / `xcap` / platform traits for macOS & Linux |
| **Frontend UI** | React 19, TypeScript, Vite, Tailwind CSS, Zustand (state), `react-markdown` + `shiki` |

---

## 3. Phased Implementation Roadmap

### Phase 0 — Foundation & Toolchain (Completed)
- [x] Archive legacy Python + WinUI 3 codebase into `backup/`.
- [x] Keep `docs/` at root and document cross-platform Rust architecture.
- [x] Install Rust toolchain (`rustc` / `cargo`) and Node.js/npm.
- [x] Scaffold Cargo workspace (`Cargo.toml`, `nexora-core`, `nexora-llm`, `nexora-agent`, `src-tauri`) and `ui/` (React + TypeScript + Vite).
- [x] Verify `npm --prefix ui run build` and `cargo check --workspace`.

### Phase 1 — Core, Storage & `llama-server` Sidecar
**Goal:** App boots, initializes SQLite WAL database, discovers `.gguf` models, downloads models from Hugging Face with SHA-256 verification, and streams completions from `llama-server`.
1. **`nexora-core`**:
   - Implement `AppConfig` loading/saving (`config.json` / env overrides) and `data_dir` initialization (`models/`, `logs/`, `workspace/`, `nexora.db`).
   - Implement SQLite WAL connection pool (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`) and schema migration runner.
   - Implement rotating file logger with secret scrubbing.
2. **`nexora-llm`**:
   - Implement `LlamaSidecarManager`: spawn `llama-server` on `127.0.0.1:<port>`, attach OS job/process-group cleanup on drop, poll `/health`, support graceful restart on model switch.
   - Implement `ModelRegistry`: scan `models_dir` for `.gguf` files, read GGUF header metadata (quantization, context length, parameter count).
   - Implement `HfDownloader`: streaming download with progress events and SHA-256 verification.
   - Implement SSE streaming client (`/v1/chat/completions`) with cancellation tokens (`tokio_util::sync::CancellationToken`).
3. **`src-tauri` + `ui/`**:
   - Expose Tauri commands: `get_system_status`, `list_models`, `switch_model`, `download_model`, `get_settings`, `update_settings`.
   - Build `AppShell` (sidebar navigation, Warm Utility Light/Dark/High-Contrast themes) and `ModelsView` + `SettingsView`.

### Phase 2 — Conversations, Streaming & Agent Runtime
**Goal:** Full Chat-First experience with persistent threads, streaming thinking/markdown blocks, and task execution state machine.
1. **`nexora-agent`**:
   - Implement `ConversationStore` (SQLite tables for conversations, messages, attachments, metadata).
   - Implement `AgentRuntime` finite state machine (`Idle` -> `Planning` -> `AwaitingApproval` -> `Executing` -> `Verifying` -> `Completed`/`Failed`/`Cancelled`).
   - Implement `ThinkingBlockParser` (`<think>...</think>`) and structured plan parser/validator.
2. **`src-tauri` + `ui/`**:
   - Stream tokens and agent state transitions to `ui/` via Tauri `Channel` / `emit` events.
   - Build `ChatView` (thread sidebar, message list, markdown + syntax highlighting, collapsible thinking blocks, cancel button) and `TasksView` (execution timeline & step inspector).

### Phase 3 — Permissions & Governed Tool Ecosystem
**Goal:** Safe, fail-closed local tool execution with human-in-the-loop approval gates and OS sandboxing.
1. **`nexora-core`**:
   - Implement `PermissionAuthority` (Tier 0 read-only auto-allow, Tier 1 workspace write prompt, Tier 2 destructive/terminal/external prompt).
   - Implement `SandboxRunner`:
     - Windows: Win32 Job Objects (`KILL_ON_JOB_CLOSE`, memory/process limits) via `windows` crate.
     - macOS/Linux: `setpgid` + `rlimit` process isolation.
2. **`nexora-agent`**:
   - Implement `FilesystemTool` (canonical path jail inside workspace, symlink escape checks).
   - Implement `TerminalTool` (tokenized command parser, strict whitelist/denylist, timeout & output cap).
   - Implement `AppLifecycleTool` (launch/inspect/terminate managed apps cross-platform).
3. **`src-tauri` + `ui/`**:
   - Build `ApprovalModal` (shows exact tool, arguments, risk tier, allow once / deny).
   - Build `ToolsView` (registered tools, sandbox trial runner).

### Phase 4 — Memory, RAG & Semantic Cache
**Goal:** Long-term lexical + semantic memory, document ingestion, and response caching.
1. **`nexora-agent`**:
   - Implement `MemoryStore`: SQLite FTS5 virtual tables + vector cosine similarity + automated secret scrubbing before persistence.
   - Implement `RagPipeline`: PDF/Markdown/code chunking, embedding generation (via `llama-server /v1/embeddings`), hybrid FTS5 + vector retrieval.
   - Implement `SemanticCache`: query/response caching with configurable TTL.
2. **`ui/`**:
   - Add Memory & RAG inspector tab inside `ToolsView` (index workspace folder, search memory, clear cache).

### Phase 5 — Skills & Universal MCP Platform
**Goal:** Extensible markdown skills and Model Context Protocol (MCP) tool servers with encrypted secrets.
1. **`nexora-agent`**:
   - Implement `SkillManager`: parse YAML frontmatter + markdown skills, semver validation, GitHub skill discovery, XML prompt injection.
   - Implement `McpClient` & `McpSupervisor`: spawn stdio MCP servers, JSON-RPC 2.0 tool discovery & invocation, reconnect/kill lifecycle.
   - Implement `SecretsVault`: AES-256-GCM encrypted key-value store with OS keyring or master-key derivation (`argon2`).
2. **`ui/`**:
   - Build `SkillsView` and `McpView` (server list, live logs, vault key management).

### Phase 6 — Research, Desktop Vision & Background Scheduler
**Goal:** Complete autonomous capabilities across web research, UI automation, and scheduled background jobs.
1. **`nexora-agent`**:
   - Implement `ResearchService`: web search/fetch, HTML-to-markdown extraction, XML fencing against prompt injection, 24h quarantine pruner.
   - Implement `SchedulerService`: cron/interval parser, atomic SQLite lease acquisition, idempotent execution, missed-run handling.
2. **`nexora-core` (Vision)**:
   - Define `DesktopVisionProvider` trait:
     - Windows (`#[cfg(target_os = "windows")]`): GDI DIB screen capture, UIA tree inspection, `WindowFocusGuard`.
     - macOS/Linux: Cross-platform screen capture (`xcap`) + accessibility stub/adapter.
3. **`ui/`**:
   - Add Scheduler drawer/panel, Research citations view, and `CompanionWindow` (secondary Tauri window).

### Phase 7 — CLI, Packaging & Full Verification
**Goal:** Production-ready cross-platform installers, diagnostics, and automated test suite.
1. **CLI & Operations (`crates/nexora-cli`)**:
   - `doctor` pre-flight check, `backup` (`PRAGMA wal_checkpoint(TRUNCATE)` + SHA-256 ZIP), `restore`, and secret-scrubbed `export-diagnostics`.
2. **Bundling (`src-tauri/tauri.conf.json`)**:
   - Configure Tauri `externalBin` for `llama-server` sidecar per target triple (`x86_64-pc-windows-msvc`, `aarch64-apple-darwin`, `x86_64-unknown-linux-gnu`).
   - Enable NSIS/MSI (Windows), DMG/App (macOS), and AppImage/Deb (Linux) bundles.
3. **Verification**:
   - `cargo test --workspace` (unit, SQLite migration, sandbox escape, permission gate, and MCP protocol tests).
   - `npm --prefix ui run build` + Vitest component tests.
   - Cross-platform CI workflow (`.github/workflows/ci.yml`) building and testing Windows, macOS, and Linux.
