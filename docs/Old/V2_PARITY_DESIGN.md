# NEXORA v2.0 Parity Design Specification

**Date:** 2026-12-18  
**Status:** Design Validated (Ready for Implementation)  
**Target Stack:** Rust Workspace (`nexora-core`, `nexora-llm`, `nexora-agent`, `nexora-cli`, `src-tauri`) + React / TypeScript / Vite (`ui/`)

---

## 1. Understanding Summary

- **Goal:** Bring the Rust + Tauri v2 rewrite of NEXORA to full feature, UX, and security parity with `docs/` across 4 areas:
  1. **LLM Runtime, Semantic Wiring & Remote MCP**
  2. **Pure-Rust Tool Ecosystem & Multi-Agent DAG Fleet**
  3. **Chat UX, Concurrency & Settings Operations**
  4. **Security (`WindowFocusGuard`), Tiered Eval & Release Bundling**
- **Target Users:** Single-user local operators on Windows, macOS, and Linux running local `.gguf` models.
- **Key Constraints:**
  - `fs_*` tools remain strictly jailed to `data/workspace`; external paths use Tier 2 `terminal` with user approval.
  - Pure-Rust / OS-native implementations only (no required external binaries beyond the `llama-server` sidecar).
- **Explicit Non-Goals:** Bundling or requiring Tesseract/FFmpeg/Whisper binaries, cloud telemetry, or multi-user server authentication.

---

## 2. Assumptions (Non-Functional Requirements)

- **Performance:** Sub-100ms UI/IPC startup; RAG tool & memory retrieval under ~10ms per turn; embeddings & semantic cache degrade gracefully when `llama-server` is offline or lacks `/v1/embeddings`.
- **Scale:** Single-user local desktop workload (thousands of messages/memories, tens of local GGUF models, up to ~50–80 tools indexed in SQLite RAG).
- **Security & Privacy:** Loopback-only binding, fail-closed Tier 1/2 approvals (60s timeout = deny), secret-scrubbed logs/diagnostics, and `WindowFocusGuard` blocking credential/UAC windows.
- **Reliability:** Bounded auto-restart (max 2 retries) on unexpected `llama-server` exit, atomic SQLite WAL checkpoints for backups, and SHA-256 verification for downloads/backups.
- **Maintenance:** Single Cargo + Vite workspace; OS-specific code isolated behind `nexora-core` traits and verified by the 3-OS CI matrix.

---

## 3. Decision Log

| ID | Decision | Alternatives Considered | Rationale |
| :--- | :--- | :--- | :--- |
| **D1** | **Keep `fs_*` jailed to `data/workspace`; use Tier 2 `terminal` for external paths** | Host-wide read-only `fs_*`; full unrestricted `fs_*` | Simplest security boundary with zero path-jail bypass risk while still supporting external drives via explicit Tier 2 approval. |
| **D2** | **Pure-Rust / OS-native tools only (zero extra external binaries)** | Bundling/wrapping OCR + Whisper/FFmpeg CLIs; minimal core + MCP only | Preserves lightweight cross-platform installers and avoids fragile external binary dependencies. |
| **D3** | **Phased Vertical Slices rollout** | Backend-first monolithic port; splitting into micro-crates | Keeps `cargo test --workspace` and `vite build` green at every step, avoids IPC drift, and follows YAGNI. |
| **D4** | **Separate `src-tauri/tauri.bundle.conf.json` for release sidecar bundling** | Putting `externalBin` in base `tauri.conf.json` | Keeps local `cargo tauri dev` working with on-demand sidecar downloads while CI release builds bundle the baseline `llama-server`. |

---

## 4. Final Design (4 Phased Vertical Slices)

### Slice 1 — LLM Runtime, Semantic Wiring & Remote MCP
1. **Dynamic VRAM Fallback & Auto-Restart (`nexora-llm/src/sidecar.rs`)**:
   - Probe GPU VRAM before spawn and map to `ComputeStrategy`: `Gpu (gpu_layers = -1)` -> `Shared (gpu_layers = 16)` -> `Cpu (gpu_layers = 0)`.
   - On unexpected exit or startup failure, step down `ComputeStrategy` and retry up to 2 times before reporting `BackendStatus::Degraded`.
2. **Embeddings & Semantic Cache (`nexora-agent/src/runtime.rs`)**:
   - Check `SemanticCache::get(prompt)` on `run_chat_turn` when no tools are pending; stream cached response on hit.
   - Compute `/v1/embeddings` when supported by the active model to combine FTS5/keyword scoring with `cosine_similarity`; fall back silently to FTS5/keyword if unavailable.
3. **Remote HTTP/SSE MCP (`nexora-agent/src/mcp.rs`)**:
   - Extend `McpServerConfig` with `transport: "stdio" | "http"` and `url: Option<String>` + Vault bearer token support.
   - Unify `McpStdioClient` and `McpHttpClient` behind an `McpClient` trait and index discovered MCP tools into `RagPipeline` (`tool://mcp/<server>/<tool>`).

### Slice 2 — Pure-Rust Tool Ecosystem & Multi-Agent DAG Fleet
1. **New Pure-Rust / OS-Native Tools**:
   - **Clipboard & Display (`nexora-core`)**: `clipboard_read` (Tier 0), `clipboard_write` (Tier 1) via `arboard`; `desktop_displays`, `desktop_list_windows` (Tier 0), `desktop_hotkey`, `desktop_scroll` (Tier 2).
   - **System Telemetry (`tools/system.rs`)**: `system_info` (Tier 0) via `sysinfo` for CPU, RAM, disk, and GPU/VRAM summary.
   - **Data & Document Extraction (`tools/data.rs`)**: `csv_query` / `csv_transform` and `pdf_tables` (Tier 0) using `csv` and `lopdf`.
   - **Agent Self-Service (`tools/agent_tools.rs`)**: `memory_save` (Tier 1), `memory_search` (Tier 0), `rag_query` (Tier 0), `schedule_create` (Tier 1).
   - All tools register in `ToolRegistry` with `args_schema` and index into `RagPipeline` (`tool://<name>`).
2. **Multi-Agent DAG Fleet (`nexora-agent/src/fleet.rs`)**:
   - `FleetCoordinator` executes a validated `TaskDag` (cycle detection, `depends_on` edges, `researcher | coder | reviewer | executor` roles) concurrently via `tokio::JoinSet`, passing upstream outputs as `<upstream_context>`.
   - Exposed via `fleet_delegate` (Tier 1) in `ToolRegistry`.

### Slice 3 — Chat UX, Concurrency & Settings Operations
1. **Per-Conversation Concurrency (`nexora-agent/src/runtime.rs`, `src-tauri`)**:
   - Replace shared `cancel_flag` with `active_runs: Arc<Mutex<HashMap<String, CancellationToken>>>` keyed by `conversation_id`, allowing concurrent chat streams and targeted cancellation (or global `Ctrl+Shift+X`).
2. **Clean High-Level Tool Cards (`ui/src/views/ChatView.tsx`, `MessageContent.tsx`)**:
   - Hide raw `<tool_call>{...}</tool_call>` JSON in assistant bubbles and render compact, collapsible **Action Cards** (`Running...` -> `Completed` / `Denied`).
   - Auto-generate concise conversation titles after the first assistant response.
3. **Attachments & Markdown Export (`ui/src/views/ChatView.tsx`, `src-tauri`)**:
   - Composer attachment picker (`pdf`, `txt`, `md`, `csv`, `png/jpg`) indexing text/docs into thread RAG and attaching images as base64.
   - Secret-scrubbed Markdown conversation export.
4. **Settings Operations (`ui/src/views/SettingsView.tsx`, `src-tauri`)**:
   - Expose `run_backup`, `run_restore`, and `export_diagnostics` Tauri commands in `SettingsView`.

### Slice 4 — Security, Tiered Eval & Release Bundling
1. **`WindowFocusGuard` Shielding (`nexora-core/src/vision.rs` & `autonomy.rs`)**:
   - Enforce process and title blocklists (`1password`, `bitwarden`, `keepass`, `consent`, `credentialuibroker`, `taskmgr`, `sudo`, `securityagent`; `windows security`, `credential manager`, `user account control`, `master password`, `keychain`) before any desktop vision/input tool runs, returning `NexoraError::PermissionDenied`.
2. **Rust Tiered Agent Eval Harness (`crates/nexora-agent/tests/eval_suite.rs`)**:
   - Deterministic offline Easy/Medium/Hard prompt-to-tool routing + `<tool_call>` + fail-closed Tier 1/2 approval verification.
3. **Release Sidecar Bundling (`.github/workflows/release.yml`, `src-tauri/tauri.bundle.conf.json`)**:
   - Bundle baseline `llama-server` per OS via `tauri.bundle.conf.json` during CI releases while keeping `tauri.conf.json` clean for local `cargo tauri dev`.

---

## 5. Key Risks & Mitigations

- **Small local models emitting malformed `<tool_call>` JSON:** Mitigate with fence-tolerant parsing, clear single-tool instructions, and the Slice 4 eval suite.
- **Cross-platform CI breakage from OS-specific crates (`arboard`, `sysinfo`):** Mitigate by isolating OS adapters behind `nexora-core` traits and gating on the 3-OS GitHub Actions matrix.
- **Embedding endpoint unavailability on chat-only GGUFs:** Mitigate by treating `/v1/embeddings` as best-effort with automatic fallback to FTS5 + keyword scoring.
