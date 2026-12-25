# NEXORA Cross-Platform Rust & Tauri v2 Architecture

**Status:** Validated Architecture Design (Ready for Phase 1)  
**Date:** 2026-12-17  
**Legacy Backup:** `backup/` (archived; untracked in `.gitignore`)

---

## 1. Understanding Summary & Scope

- **Goal:** Build NEXORA v2.0 — a local-first, cross-platform AI desktop agent and workspace on a Rust workspace (`nexora-core`, `nexora-llm`, `nexora-agent`, `src-tauri`) with a React + TypeScript + Vite UI (`ui/`) inside Tauri v2.
- **Target Platforms:** Equal Day-1 parity across **Windows, macOS, and Linux** (including native installers and desktop vision/automation on all 3 OSes).
- **Distribution Strategy:** Lightweight per-OS installers bundling a baseline `llama-server` binary (CPU/Vulkan or Metal), with **on-demand, SHA-256-verified downloads** for heavier GPU-accelerated variants (e.g., CUDA).
- **Explicit Non-Goals (v2.0):**
  - Mobile (iOS/Android) and cloud-hosted multi-user server modes.
  - Headless `nexora-cli` (deferred post-v2.0).
  - Automatic migration of legacy Python/WinUI 3 databases and configs (deferred post-v2.0).

### Assumptions & Non-Functional Requirements
- **Performance:** Sub-100ms core/UI startup; smooth token streaming via Tauri IPC channels; SQLite WAL mode for concurrent reads/writes.
- **Scale:** Single-user local desktop workload (thousands of messages/memories, tens of local GGUF models, tens of MCP tools/skills).
- **Security & Privacy:** Local-first by default; external network calls only for explicit user-triggered actions (HF downloads, web research, remote MCPs); fail-closed Tier 1/2 approval gates; secret-scrubbed logs; OS keyring + encrypted fallback for secrets.
- **Reliability:** Supervised `llama-server` with health polling and bounded auto-restart; atomic SQLite leases for scheduled tasks; SHA-256 verification for all downloaded binaries and models.
- **Maintenance:** Single Rust + TypeScript workspace with OS-specific code isolated behind traits in `nexora-core` and verified by a 3-OS CI matrix.

---

## 2. Decision Log

| ID | Decision | Alternatives Considered | Rationale |
| :--- | :--- | :--- | :--- |
| **D1** | **Trait-isolated `nexora-core` + Pure Tauri v2 IPC/Channels** | Embedded local `axum` HTTP/SSE daemon; separate per-OS crates/helper binaries | Lowest complexity, zero local HTTP port/auth attack surface for UI, compiler-enforced 3-OS trait parity, and avoids premature abstraction (YAGNI). |
| **D2** | **Managed `llama-server` sidecar over loopback HTTP/SSE** | In-process `llama-cpp-2` Rust bindings | Keeps Rust builds fast (no C++/LLVM/CMake on every build) and allows modular GPU backend switching. |
| **D3** | **Lightweight installer + on-demand SHA-256 GPU binaries** | Bundling all GPU variants in installer; requiring manual user install | Keeps installers small while giving users one-click verified GPU acceleration. |
| **D4** | **Day-1 Windows/macOS/Linux parity behind `nexora-core` traits** | Windows-first with deferred macOS/Linux | Ensures cross-platform abstractions (`ProcessSandbox`, `ScreenCapture`, `UiTree`, `SecretVault`) are designed cleanly from Phase 1. |

---

## 3. Why Rewrite in Rust + Tauri v2?

| Area | Legacy Stack (Python + WinUI 3) | Target Stack (Rust + Tauri v2) |
| :--- | :--- | :--- |
| **Platform Support** | Windows-only (WinUI 3, Win32 GDI/UIA, Job Objects) | Cross-platform (Windows, macOS, Linux) via Tauri v2 + OS-specific adapters |
| **Cold Startup & Packaging** | PyInstaller extraction + Python interpreter boot + .NET 8 host | Native compiled Rust binary; sub-50ms core startup, smaller footprint |
| **Concurrency & Memory** | Python GIL, FastAPI/Pydantic runtime overhead | Zero-GIL async (`tokio`), lower idle RAM, fast SSE/IPC streaming |
| **Local LLM Inference** | In-process `llama-cpp-python` | Managed `llama-server` sidecar binary (fast Rust builds, easy CUDA/Vulkan/Metal/CPU switching) |
| **Desktop UI** | C# / XAML (WinUI 3) | React + TypeScript + Vite inside Tauri v2 WebView |

### Key Architectural Choices

1. **Tauri v2 + React/TypeScript UI**: Uses native OS webviews (WebView2 on Windows, WebKit on macOS/Linux) with a Rust core, avoiding Electron's memory overhead while enabling a single cross-platform UI codebase.
2. **Managed `llama-server` Sidecar**: Instead of compiling `llama.cpp` directly into Rust via `llama-cpp-2` (which requires heavy C++/LLVM/CMake toolchains on every build), NEXORA supervises `llama-server` as a managed sidecar process over loopback HTTP/SSE. This keeps Rust builds fast and makes GPU backend selection (CUDA, Vulkan, Metal, CPU) modular.
3. **Incremental Cargo Workspace**: Existing legacy code (`backend/`, `desktop/`, `scripts/`, etc.) is preserved in `backup/`, while `docs/` remains in the root directory. The new Rust workspace is built cleanly in the project root.

---

## 4. Crate Boundaries & Workspace Structure

```text
ui/ (React + TypeScript + Vite + Zustand)
        │  Tauri v2 invoke() + Channel<AgentEvent>
        ▼
src-tauri/ (App state, IPC commands, window/tray, sidecar lifecycle)
        │
        ├──► nexora-agent (Conversations, FSM/DAG planner, tools, FTS5/vector memory, RAG, MCP, scheduler, vision)
        │         │
        │         ├──► nexora-llm (llama-server supervisor, GGUF scanner, HF & GPU-binary SHA-256 downloader)
        │         │
        └─────────┴──► nexora-core (Config, AppPaths, SQLite WAL pool, Tier 1/2 permissions, OS traits, crypto/vault)
```

```text
Nexora/
├── docs/                       # Project documentation (kept at root)
├── Cargo.toml                  # Rust workspace manifest
├── crates/
│   ├── nexora-core/            # Config, error types, SQLite WAL, permissions, OS adapters
│   ├── nexora-llm/             # Managed llama-server sidecar, GGUF discovery, HF/GPU SHA-256 downloads
│   └── nexora-agent/           # Conversations, planner, tools, RAG/memory (FTS5), MCP, scheduler
├── src-tauri/                  # Tauri v2 host (IPC commands, lifecycle, sidecar supervision)
└── ui/                         # React + TypeScript + Vite frontend
```

---

## 5. Data Flow & Sidecar/Streaming Lifecycle

1. **App Boot & Sidecar Resolution:** `src-tauri` initializes `AppPaths`, `AppConfig`, SQLite WAL pool (running migrations), and `SecretVault`. `nexora-llm` resolves the active `llama-server` binary in `AppPaths::binaries_dir()` (defaulting to the bundled baseline CPU/Vulkan/Metal binary). On-demand GPU variants (e.g., CUDA) are downloaded from a pinned manifest, **SHA-256 verified** prior to extraction, marked executable on Unix, and atomically activated.
2. **Supervised `llama-server`:** Spawned inside `ProcessSandbox` on `127.0.0.1:0` (ephemeral loopback port). `nexora-llm` polls `/health` with exponential backoff and monitors the child handle, emitting `BackendStatus::Degraded` and performing bounded auto-restart (up to 2 retries) on unexpected exit.
3. **Chat & Agent Streaming:** `ui/` invokes `send_message(threadId, content, Channel<AgentEvent>)`. `nexora-agent` persists the message, retrieves FTS5/vector memory + skills, and streams SSE tokens (`Token`, `Thinking`, `ToolRequest`, `ToolResult`, `Done`, `Error`) over the Tauri channel. Cancellation aborts both the SSE stream and any sandboxed tool via `CancellationToken`.

---

## 6. Cross-Platform Strategy, Security & Error Handling

- **`ProcessSandbox`:**
  - *Windows*: Win32 Job Objects (`KILL_ON_JOB_CLOSE`, memory/CPU quotas) via `windows` crate.
  - *macOS / Linux*: Process groups (`setpgid`) + `setrlimit` quotas via `nix`, killing `-pgid` on cancel/drop.
- **`ScreenCapture` & `UiTree` (Desktop Vision & Automation):**
  - *Windows*: GDI DIB capture + Win32 UI Automation (`IUIAutomation`).
  - *macOS*: CoreGraphics (`CGWindowListCreateImage` / `ScreenCaptureKit`) + Accessibility (`AXUIElement`).
  - *Linux*: `xcap` (X11 + PipeWire/Wayland portal) + AT-SPI2 (`zbus` D-Bus).
  - *OS Permission UX*: macOS TCC and Linux Wayland portal denials return `NexoraError::PermissionDenied { os_setting, instructions }` so `ui/` can guide the user.
- **`SecretVault`:** OS keyring (`keyring` crate) for master key storage, with an `argon2` + `aes-gcm` encrypted local fallback for headless/minimal Linux environments.
- **Fail-Closed Permissions & Errors:** Tool calls pass through `PermissionPolicy` (Tier 0 auto-runs; Tier 1/2 awaits `approve_tool`/`deny_tool` IPC with timeout defaulting to **deny**). Errors use `thiserror` and serialize to `{ code, message, recoverable }` without raw stack traces or un-scrubbed secrets.

---

## 7. Testing Strategy & 3-OS CI Matrix

- **Rust (`cargo test --workspace`):** In-memory SQLite WAL/migration tests, `PermissionPolicy` fail-closed matrix, secret-scrubber tests, `ProcessSandbox` child-tree kill smoke tests across all 3 OSes, mock HTTP/SSE tests for `nexora-llm` (including SHA-256 mismatch rejection), and workspace-jail path-traversal tests in `nexora-agent`.
- **Frontend (`ui/`):** Vitest + React Testing Library for stores and parsers with mocked `@tauri-apps/api` channels.
- **CI Matrix (GitHub Actions):** `windows-latest`, `macos-latest`, and `ubuntu-latest` running `cargo clippy --workspace --all-targets -- -D warnings`, `cargo test --workspace`, and `npm --prefix ui ci && npm --prefix ui run build`. Release builds produce `.msi`/`.exe`, `.dmg`, and `.AppImage`/`.deb`.

---

## 8. Current Implementation Status

- [x] **Legacy Codebase Archived**: Legacy Python + WinUI 3 codebase archived in `backup/` (gitignored).
- [x] **Documentation Preserved**: `docs/` kept at root and updated with this validated architecture record.
- [x] **Phase 0**: Cargo workspace, `src-tauri`, and `ui/` scaffolded; `cargo check --workspace` and `npm --prefix ui run build` verified.
- [x] **Phase 1**: Core config, SQLite WAL storage + migrations, secret-scrubbed logging, `ProcessSandbox` / `PermissionAuthority`, `.gguf` discovery, SHA-256 verified downloads, and `llama-server` sidecar streaming.
- [x] **Phase 2**: `ConversationStore`, `ThinkingBlockParser`, `AgentRuntime` FSM + fail-closed Tier 1/2 approval gate, jailed `FilesystemTool`, tokenized `TerminalTool`, and Tauri IPC streaming commands.
- [x] **Phase 3**: `SecretVault` (AES-256-GCM), `ScreenCapture`/`UiTree` traits, `MemoryStore` (FTS5 + vector), `RagPipeline`, `McpStdioClient`, `SchedulerService`, `SkillManager`, `ResearchService`, and React + TypeScript UI (`ChatView`, `ModelsView`, `ToolsView`, `SettingsView`, `ApprovalModal`).
- [x] **Phase 4**: Sidecar variant resolver (`resolve_sidecar_binary`, `available_variants_for_os`), Tauri v2 bundle configuration, `start_model`/`stop_sidecar`/`get_sidecar_info` IPC & UI controls, and 3-OS release installer workflow (`.github/workflows/release.yml`).
