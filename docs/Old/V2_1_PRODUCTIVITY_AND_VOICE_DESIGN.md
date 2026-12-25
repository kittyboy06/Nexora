# NEXORA v2.1 Productivity, Context & Offline Voice Design

**Date:** 2026-12-18  
**Status:** Design Validated (Ready for Implementation)  
**Target Stack:** Rust Workspace (`nexora-core`, `nexora-llm`, `nexora-agent`, `src-tauri`) + React / TypeScript / Vite (`ui/`)

---

## 1. Understanding Summary

- **Goal:** Expand NEXORA with 5 high-value capabilities inspired by Odysseus while keeping NEXORA's native Rust + Tauri v2 performance and fail-closed security:
  1. **Context Compaction & Session Approval Scopes**
  2. **Notes, Todos & Calendar/Reminders**
  3. **Workspace Document Editor (AI-assisted edits)**
  4. **Email Inbox (IMAP/SMTP triage & drafts)**
  5. **Offline Voice (STT & TTS via local voice models)**
- **Target Users:** Single-user local operators on Windows, macOS, and Linux.
- **Key Constraints:**
  - Voice must run **100% offline** using local voice models.
  - `fs_*` and Document Editor file operations remain jailed to `data/workspace`.
  - Email sending (`SMTP`) requires explicit Tier 2 user approval; email credentials live in `EncryptedFileVault`.
- **Explicit Non-Goals:** Multi-user web auth/2FA, Docker server mode, or cloud-required voice APIs.

---

## 2. Assumptions (Non-Functional Requirements)

- **Performance:** Context compaction triggers only when prompt tokens exceed 75% of `ctx_size`; offline STT/TTS runs asynchronously without blocking the UI.
- **Scale:** Single-user local workload (hundreds of notes/reminders, thousands of cached email headers, long multi-turn conversations).
- **Security & Privacy:** Email credentials encrypted in `EncryptedFileVault`; email bodies fenced with `fence_untrusted_content` before LLM processing; secrets scrubbed from logs/exports; `AllowForSession` approvals reset on app restart.
- **Reliability:** Offline voice binaries/models are SHA-256 verified on download; SQLite WAL stores notes, reminders, email cache, and conversation summaries atomically.
- **Maintenance:** All new capabilities live inside `nexora-core`, `nexora-llm`, `nexora-agent`, `src-tauri`, and `ui/`, with agent tools indexed into `RagPipeline` (`tool://<name>`).

---

## 3. Decision Log

| ID | Decision | Alternatives Considered | Rationale |
| :--- | :--- | :--- | :--- |
| **D1** | **On-demand SHA-256-verified `whisper-cli` + `piper` sidecars for offline voice** | In-process `whisper-rs` + `ort` crates; standalone MCP servers | Keeps Rust builds fast without C++/CMake/ONNX compile pain across 3 OSes while remaining 100% offline. |
| **D2** | **Integrated `nexora-agent` modules + SQLite WAL for Notes, Calendar, Docs & Email** | Separate microservices or standalone MCP binaries | Enables direct UI views, shared SQLite WAL transactions, and clean RAG tool indexing. |
| **D3** | **Memory-only `AllowForSession` scope (always prompt for `email_send`)** | Persistent allow-always rules for all tools | Reduces prompt fatigue on repetitive workspace tasks without weakening restart fail-closed guarantees or risking accidental emails. |

---

## 4. Final Design

### 1. Context Compaction & Session Approval Scopes
- **`ContextCompactor` (`nexora-agent/src/compaction.rs`)**: Estimates prompt tokens (`chars / 4`) against `ctx_size`. When history exceeds 75% of budget, keeps the latest 6 messages verbatim and summarizes older turns via `llama-server` (or deterministic extractive fallback), persisting to `conversation_summaries`.
- **Session Approvals (`nexora-core/src/permissions.rs`, `runtime.rs`, `ApprovalModal.tsx`)**: Extends approval decisions to `AllowOnce | AllowForSession | Deny`, caching `(conversation_id, tool_name)` in memory (except `email_send`, which always prompts).

### 2. Notes, Calendar & Document Editor
- **Notes & Calendar (`nexora-agent/src/notes.rs`)**: SQLite WAL tables (`notes`, `calendar_events`), optional CalDAV `.ics` sync, and RAG-indexed tools (`note_create`, `note_search`, `reminder_add`, `calendar_list`).
- **Workspace Document Editor (`ui/src/views/DocsView.tsx`)**: Jailed to `data/workspace`, featuring split Edit/Preview, syntax highlighting, and an inline **"AI Edit"** prompt bar with diff preview before saving.

### 3. Email Inbox (IMAP/SMTP)
- **`EmailService` (`nexora-agent/src/email.rs`)**: Reads encrypted IMAP/SMTP credentials from `EncryptedFileVault`, caches headers/bodies in `email_messages`, strips HTML, and fences untrusted bodies with `fence_untrusted_content` before LLM triage/summarization.
- **Tier 2 Send Gate**: `email_send` (`lettre` over TLS) always previews recipient, subject, and body in `ApprovalModal` before transmission.
- **Agent Tools & UI**: `email_sync`, `email_search`, `email_draft_reply`, `email_send` + clean **Inbox** UI view.

### 4. Offline Voice (STT & TTS)
- **Voice Manager (`nexora-llm/src/voice.rs`)**: Downloads and SHA-256-verifies `whisper-cli` + GGML STT models and `piper` + ONNX TTS voice models into `<data_dir>/voice/`, managed under `ModelsView`.
- **Audio Flow**: `ChatView` records 16kHz mono WAV -> Tauri `transcribe_audio` -> `whisper-cli` -> chat input; assistant messages have a **Speak** button -> Tauri `synthesize_speech` -> `piper` -> WAV playback in WebView.
- **Agent Tools**: `voice_transcribe` and `voice_speak` indexed in `RagPipeline`.
