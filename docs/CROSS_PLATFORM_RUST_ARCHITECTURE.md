# NEXORA Cross-Platform Rust & Tauri v2 Architecture

**Status:** In Progress (Phase 0 — Toolchain & Workspace Setup)  
**Date:** 2026-12-17  
**Legacy Backup:** `backup/`

---

## 1. Decision Summary

NEXORA is transitioning from a Windows-only **Python (FastAPI + PyInstaller) + WinUI 3 (.NET 8)** stack to a **cross-platform Rust + Tauri v2** architecture.

### Why Rewrite in Rust + Tauri v2?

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

## 2. Target Workspace Structure

```text
Nexora/
├── backup/                     # Archived Python FastAPI + WinUI 3 codebase
├── docs/                       # Project documentation (kept at root)
├── Cargo.toml                  # Rust workspace manifest
├── crates/
│   ├── nexora-core/            # Config, error types, SQLite WAL, permissions, OS adapters
│   ├── nexora-llm/             # Managed llama-server sidecar, GGUF discovery, HF SHA-256 downloads
│   └── nexora-agent/           # Conversations, planner, tools, RAG/memory (FTS5), MCP, scheduler
├── src-tauri/                  # Tauri v2 host (IPC commands, lifecycle, sidecar supervision)
└── ui/                         # React + TypeScript + Vite frontend
```

---

## 3. Cross-Platform Strategy

To support Windows, macOS, and Linux without sacrificing Windows-specific capabilities:

- **Process Isolation & Sandboxing**:
  - *Windows*: Win32 Job Objects (`KILL_ON_JOB_CLOSE`, memory/CPU quotas) via `windows-rs`.
  - *macOS / Linux*: Process groups (`setpgid`) + `rlimit` / cgroup-compatible resource limits.
- **Desktop Vision & Automation**:
  - Abstracted behind a trait in `nexora-core` with `#[cfg(target_os = "windows")]` for GDI DIB capture + UIA, and platform-specific backends for macOS/Linux.
- **Storage & Persistence**:
  - Cross-platform SQLite (WAL + FTS5) via `rusqlite` / `sqlx` using OS-standard app data directories (`directories` crate).

---

## 4. Current Implementation Status

- [x] **Legacy Codebase Archived**: Existing `backend/`, `desktop/`, `build/`, `dist/`, `Plans/`, `scripts/`, and root config/batch files moved to `backup/`.
- [x] **Documentation Preserved**: `docs/` restored to the root directory and updated with this architecture record.
- [x] **Node.js & Rust Toolchains**: Node.js `v24.18.0` / npm `12.0.2` verified; Rustup (`cargo.exe`) installed.
- [ ] **Phase 0**: Scaffold Cargo workspace, `src-tauri`, and `ui/` (React + TypeScript + Vite), and verify native build/launch.
- [ ] **Phase 1**: Port core config, SQLite WAL storage, model discovery, and `llama-server` sidecar streaming.
- [ ] **Phase 2**: Port conversations, Tier 1/2 permission gates, filesystem/terminal tools, and process sandbox.
- [ ] **Phase 3**: Port Memory (FTS5 + vector), RAG, MCP client, scheduler, skills, research, and Desktop Vision.
- [ ] **Phase 4**: Bundle `llama-server` sidecar into Tauri v2 standalone installers for Windows, macOS, and Linux.
