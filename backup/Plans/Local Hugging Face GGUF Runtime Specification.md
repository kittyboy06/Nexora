# NEXORA — Local Hugging Face GGUF Runtime Specification

**Status:** Validated Design Specification (Brainstorming Complete; Implementation Pending)  
**Target Platform:** Windows 10/11 (x64)  
**Scope:** Complete removal of the Ollama daemon dependency, replaced by a local `.gguf` model directory, in-process `llama-cpp-python` inference runtime, and quarantine-verified `huggingface_hub` downloader. Remaining Phase 15 feature gaps (chat streaming/cancel, live cross-module work-item dispatch, multi-step Desktop Vision autonomy) will be addressed separately after this runtime migration.

---

## 1. Understanding Summary

* **What is being built:** Complete removal of Ollama from NEXORA, replaced by a local **GGUF model directory + Hugging Face Hub downloader** powered by in-process `llama-cpp-python` (`llama.cpp`) implementing NEXORA's `ModelProvider` contract, along with updated `/api/models/*` REST routes, WinUI 3 model-management UI, diagnostics (`doctor`), and standalone PyInstaller packaging.
* **Why it exists:** Make `Nexora.exe` genuinely self-contained without requiring operators to install, run, or manage a separate Ollama server—while allowing operators to download `.gguf` quantizations directly from Hugging Face or place `.gguf` files manually into a configurable directory.
* **Who it is for:** Single-operator Windows 10/11 desktop/laptop users running local AI chat and governed autonomous tasks in a privacy-first environment.
* **Key constraints:**
  * Completely remove Ollama code, routes, configuration, and health dependencies.
  * Support both an in-app Hugging Face GGUF downloader (with SHA-256 verification and background progress/cancellation) and automatic scanning of manually placed `.gguf` files in a configurable `MODELS_DIR`.
  * Support public Hugging Face Hub repositories out of the box (no account required), optional `hf_token` stored in the Windows DPAPI vault, and automatic CUDA/Vulkan GPU offload with CPU fallback.
  * Preserve `InferenceGuard(limit=1)`, `HybridModelRouter`, `ModelProfileRegistry` (`model: "auto"`), and Phase 0–15 contracts (`ChatRequest`/`ChatResponse`, `ConversationService`, `Planner`, `ResultEvaluator`).
* **Explicit non-goals (for this milestone):**
  * Completing remaining non-model Phase 15 workstreams (chat streaming/cancel, live module event bridge, full multi-step autonomous Desktop Vision loop).
  * Supporting PyTorch/safetensors or ONNX Runtime GenAI in this pass.
  * Cloud/remote LLM inference APIs.

---

## 2. Assumptions & Non-Functional Requirements

* **Performance & Memory:** At most **one** `.gguf` model is loaded in RAM/VRAM at a time; switching models unloads the prior `Llama` instance (`gc.collect()`) before loading the next. `InferenceGuard(limit=1)` continues serializing inference.
* **Scale:** Single local workstation user, serial inference, local filesystem inventory (`~1–50` `.gguf` files).
* **Security & Privacy:** Once downloaded, inference is 100% offline. `.gguf` files are weights-only (no pickle code execution). Downloads stage into `data/quarantine/models/<job_id>/`, verify SHA-256 against Hugging Face LFS metadata, and promote atomically into `MODELS_DIR`. Optional `hf_token` is stored in the DPAPI vault (`McpVaultService` / shared vault) and never logged or returned via API.
* **Reliability:** When `MODELS_DIR` contains no valid `.gguf` files, the backend and WinUI 3 client still boot cleanly in a clear `"No local model installed"` state while preserving operator drafts.
* **Packaging & Lifecycle:** `scripts/package-standalone.ps1` bundles `llama_cpp` native `.dll`/`.pyd` files and `huggingface_hub`; Win32 Job Object containment (`KILL_ON_JOB_CLOSE`) continues preventing orphaned processes on exit.

---

## 3. Key Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Native C++ OOM or corrupt GGUF crash during `Llama(...)` initialization | Backend process termination | Pre-validate `GGUF` magic header and file readability before load; unload previous model first; attempt GPU offload then cleanly fall back to `n_gpu_layers=0` (CPU); `BackendSupervisor` recovers crashed backend if needed |
| Python `3.13` / PyInstaller bundling of `llama_cpp` CUDA/Vulkan/CPU DLLs | Missing shared libraries in `Nexora.exe` | Explicitly collect `llama_cpp` binary libs in PyInstaller spec and validate `Nexora.exe` boot + `doctor` probe during packaging |
| Partial or tampered Hugging Face downloads | Corrupt weights or failed inference | Download into `data/quarantine/models/<job_id>/`, verify LFS SHA-256 before atomic move to `MODELS_DIR`, clean up failed/cancelled temp files |
| Path traversal in `repo_id`, `filename`, or `MODELS_DIR` | Arbitrary filesystem read/write | Strict path canonicalization verifying resolved targets stay within `MODELS_DIR` or quarantine |

---

## 4. Decision Log

| # | Decision | Alternatives Considered | Rationale |
|---|---|---|---|
| 1 | Completely remove Ollama; local Hugging Face GGUF only | Keep Ollama optional or fallback | Eliminates external daemon installation/management for standalone `Nexora.exe` |
| 2 | GGUF via in-process `llama-cpp-python` (`LocalModelService`) | Supervised `llama-server.exe` subprocess; `transformers` + PyTorch | Single process, low operational complexity, compact standalone size, CPU + GPU support |
| 3 | Configurable `MODELS_DIR` + HF downloader + manual `.gguf` directory scan | Manual folder only; curated catalog only | Easy onboarding via HF UI while supporting offline/manual `.gguf` placement |
| 4 | Public HF Hub default + optional DPAPI `hf_token`; GPU auto-offload + CPU fallback | CPU-only; CUDA-required | Runs reliably on both integrated-GPU laptops and CUDA/Vulkan workstations |
| 5 | Complete HF GGUF runtime migration first before remaining Phase 15 gaps | Combine all Phase 15 workstreams together | Isolates runtime architecture change and validates stability before expanding UX/autonomy |

---

## 5. Final Design

### 5.1 Architecture & Backend Components

```text
WinUI 3 Desktop  ──(127.0.0.1:8000 /api/models/*)──▶  FastAPI Backend
                                                         ├── ModelDirectoryScanner (scans MODELS_DIR for *.gguf)
                                                         ├── HuggingFaceDownloader (huggingface_hub → quarantine → SHA-256 → MODELS_DIR)
                                                         └── LocalModelService : ModelProvider
                                                               ├── Single active llama_cpp.Llama instance (lazy load / clean unload)
                                                               └── asyncio.to_thread() inside InferenceGuard(limit=1)
```

* **Ollama Removal:**
  * Delete `backend/app/services/ollama_service.py`, `backend/app/api/routes/ollama.py`, `backend/app/models/ollama.py` (migrate shared DTOs `ModelItem`, `LocalModelStatusResponse` to `backend/app/models/local_models.py`), `OllamaUnavailableException`, `OllamaMalformedResponseException`, and `OLLAMA_*` config fields.
  * Remove the Ollama `httpx.AsyncClient` initialization from `backend/app/main.py` lifespan.
  * Add `ModelLoadException`, `ModelNotInstalledException`, and `HuggingFaceDownloadException` in `backend/app/core/exceptions.py`.
* **Configuration (`backend/app/core/config.py`):**
  * `MODELS_DIR: Path` (default `data/models/`, overridable via settings/API/env).
  * `ACTIVE_MODEL: str = ""` (relative `.gguf` identifier; auto-discovers first valid model if empty).
  * `MODEL_N_CTX: int = 8192`
  * `MODEL_N_GPU_LAYERS: int = -1` (auto-offload with CPU fallback `0` if GPU initialization fails)
  * `MODEL_N_THREADS: int = 0` (`0` = auto)
  * `MODEL_INFERENCE_TIMEOUT_SECONDS: float = 180.0`
* **`LocalModelService` (`backend/app/services/local_model_service.py`):**
  * Implements `ModelProvider` (`list_models`, `generate_chat`, `model_matches`, `resolve_active_model`) so `ModelProfileRegistry`, `HybridModelRouter`, `Planner`, `ResultEvaluator`, `IntentClassifier`, and `ConversationService` work with no behavioral changes.
  * Maintains at most one loaded `llama_cpp.Llama` instance (`_loaded_model`, `_loaded_model_id`). Switching models closes/releases the active instance and invokes `gc.collect()` before loading the new `.gguf`.

### 5.2 Data Flow — Directory Scanning, HF Downloads & Inference

1. **Directory Scanning (`ModelDirectoryScanner`):**
   * Recursively scans `MODELS_DIR` for `*.gguf`, skipping `.tmp`/`.part` and quarantine directories.
   * Validates the 4-byte `GGUF` magic header (`b"GGUF"`), collects file size and modification timestamp, and reads optional sidecar `<filename>.meta.json` (`repo_id`, `revision`, `sha256`, `downloaded_at`).
   * Groups split-shard files (`*-00001-of-0000N.gguf`) under shard 1 so `llama.cpp` treats multi-part weights as a single logical model.
   * Manually placed `.gguf` files are discovered automatically without requiring `.meta.json`.
2. **Hugging Face Download Pipeline (`HuggingFaceDownloader`):**
   * **Browse:** `GET /api/models/hf/files?repo_id=...` uses `HfApi.repo_info(repo_id, files_metadata=True)` to return `.gguf` filenames, sizes, quantization labels, and LFS SHA-256 hashes without downloading weights.
   * **Download & Verify:** `POST /api/models/download` (`repo_id`, `filename`, optional `revision`) launches a background job downloading into `data/quarantine/models/<job_id>/` via `hf_hub_download` (attaching optional `hf_token` from the DPAPI vault if configured).
   * **Promote:** Verifies SHA-256 against HF LFS metadata, writes `.meta.json`, and atomically moves the verified file(s) into `MODELS_DIR/<owner>--<repo>/`. Cancelled or failed jobs purge their quarantine directory.
3. **Inference (`LocalModelService.generate_chat`):**
   * Resolves the target model (`request.model` or `resolve_active_model()`). Raises `ModelNotInstalledException` if `MODELS_DIR` has no valid `.gguf` files.
   * Loads the `Llama` instance if not already resident (trying `n_gpu_layers=MODEL_N_GPU_LAYERS`, falling back to `n_gpu_layers=0` on GPU init error).
   * Executes `create_chat_completion(...)` inside `asyncio.to_thread(...)` bounded by `asyncio.wait_for(..., timeout=MODEL_INFERENCE_TIMEOUT_SECONDS)`, mapping messages, temperature, and JSON response format into `ChatResponse`.

### 5.3 API Contracts, Desktop UI & Packaging

* **Backend Routes (`backend/app/api/routes/models.py`, prefix `/api/models`):**
  * `GET /api/models/status` → `LocalModelStatusResponse` (`ready`, `model_available`, `active_model`, `models_dir`, `accel_backend`, `installed_models`).
  * `GET /api/models` → list of local `.gguf` `ModelItem` entries.
  * `POST /api/models/active` → validate and switch active model (unloads previous, loads selected).
  * `DELETE /api/models/{model_id}` → unload if active and delete `.gguf` + `.meta.json`.
  * `POST /api/models/directory` → validate, persist, and rescan `MODELS_DIR`.
  * `GET /api/models/hf/files` → list downloadable `.gguf` entries in a Hugging Face repo.
  * `POST /api/models/download`, `GET /api/models/downloads`, `POST /api/models/downloads/{job_id}/cancel` → manage background HF downloads.
* **WinUI 3 Desktop Updates:**
  * Update `INexoraApiClient`, `NexoraApiClient`, `StatusModels.cs`, `MainViewModel.cs`, and `MainWindow.xaml` to replace Ollama status/commands with local GGUF engine readiness and model listing.
  * Add a **Local Models & Hugging Face** management section/dialog (from the top-bar model selector / Settings) to: choose `MODELS_DIR`, switch/delete local `.gguf` files, query a Hugging Face `repo_id`, pick a `.gguf` quantization, and track/cancel download progress.
* **Standalone Packaging (`scripts/package-standalone.ps1`):**
  * Update PyInstaller bundling to include `llama_cpp` native `.dll`/`.pyd` dependencies and `huggingface_hub`, and verify `Nexora.exe` startup + health check.

### 5.4 Testing & Diagnostics

* **Hermetic Unit & Integration Tests:**
  * `ModelDirectoryScanner`: `GGUF` magic header validation, sharded `.gguf` grouping, corrupt-file rejection, path-traversal/symlink containment.
  * `HuggingFaceDownloader`: mocked `HfApi` / `hf_hub_download`, quarantine staging, SHA-256 verification pass/fail, cancellation cleanup, DPAPI `hf_token` handling without secret leakage.
  * `LocalModelService`: mocked `llama_cpp.Llama`, lazy loading, clean unload-before-reload, GPU→CPU fallback, `InferenceGuard(limit=1)` serialization, timeout handling, `ChatRequest`→`ChatResponse` mapping.
  * **Migration of existing tests:** Update Ollama-referencing tests in `backend/tests/` (`test_ollama*.py`, `test_health.py`, `test_model_router.py`, `test_conversation_api.py`, `test_live_smoke.py`) and `desktop/Nexora.Desktop.Tests` to target `LocalModelService` and `/api/models/*`.
* **Live Opt-In Smoke Tests (`NEXORA_RUN_LIVE_TESTS=1`):**
  * Live `HfApi` file listing + real local `.gguf` inference when a model is present in `MODELS_DIR`.
* **Diagnostics (`backend/app/cli/doctor.py`, `scripts/doctor.ps1`):**
  * Replace Ollama reachability/tag checks with `llama_cpp` import & GPU/CPU backend detection, `MODELS_DIR` writability, and installed `.gguf` count.
