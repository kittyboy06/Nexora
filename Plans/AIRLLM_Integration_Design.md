# NEXORA — AirLLM Integration Design

> **Status:** Design Validated (Brainstorming Complete)  
> **Date:** 2026-11-30  
> **Reference:** [lyogavin/airllm](https://github.com/lyogavin/airllm)

---

## 1. Understanding Summary
- **What is being built:** An optional AirLLM inference backend integrated alongside Nexora's existing `llama-cpp-python` (GGUF) runtime, implementing the `ModelProvider` contract and exposed in the WinUI 3 **Models** tab for Chat and Agent execution.
- **Why it exists:** To allow Nexora to run very large Hugging Face models (e.g., 30B–70B+) on low-VRAM consumer GPUs (4–8 GB) via layer-wise loading when generation speed can be traded for model capacity.
- **Who it is for:** Local Nexora desktop users on Windows (with an NVIDIA CUDA GPU and fast NVMe SSD) who opt into installing AirLLM's extra Python dependencies.
- **Key constraints:**
  - AirLLM is an optional extra dependency (`airllm` + CUDA PyTorch + `transformers`/`accelerate`) in the dev/desktop Python environment — **not** bundled into standalone `Nexora.exe`.
  - Must coexist cleanly with GGUF (`LocalModelService`) and `InferenceGuard(limit=1)` without breaking existing GGUF-only setups.
  - Models are registered/pulled by Hugging Face Repo ID (with optional 4-bit/8-bit compression) and use a longer inference timeout plus a UI warning about slower layer-wise generation speed.
- **Explicit non-goals:**
  - Replacing `llama-cpp-python` / GGUF as the default runtime.
  - Bundling PyTorch/CUDA/AirLLM into the standalone PyInstaller `Nexora.exe` distribution.
  - Supporting multi-user concurrent AirLLM inference (remains single-user local with `InferenceGuard(limit=1)`).

---

## 2. Assumptions & Non-Functional Requirements
- **Performance:** Layer-wise AirLLM inference is disk/PCIe-bound and significantly slower than GGUF (seconds per token). SSE streaming will use `transformers.TextIteratorStreamer` when compatible with AirLLM's `generate()`, or fall back to chunked post-generation streaming.
- **Scale & Concurrency:** Single-user local desktop application; only one model (either GGUF or AirLLM) is active/loaded at a time under `InferenceGuard(limit=1)`.
- **Security & Privacy:** 100% local execution after Hugging Face model weights are downloaded; no external telemetry. Gated Hugging Face repositories rely on the user's local `HF_TOKEN`.
- **Reliability & Graceful Degradation:** If `airllm` or CUDA PyTorch is not installed, Nexora starts normally in GGUF-only mode and surfaces an actionable status/install hint if AirLLM is selected.
- **Maintenance:** AirLLM is isolated behind a dedicated `AirLLMService` implementing `ModelProvider` so core Chat/Agent orchestration remains runtime-agnostic.
- **Open Verification Item:** Verify `airllm` (and optional `bitsandbytes` for 4-bit/8-bit compression) wheel compatibility on Python 3.13+ / Windows CUDA before implementation.

---

## 3. Decision Log

| # | Decision | Alternatives Considered | Why Chosen |
|---|---|---|---|
| 1 | **Optional runtime alongside GGUF** | Replace GGUF; background-only batch runtime; external sidecar | Preserves fast GGUF for daily use while enabling 30B–70B+ models on low VRAM when needed. |
| 2 | **Optional Python env dependency (excluded from `Nexora.exe`)** | Bundle PyTorch+CUDA in `Nexora.exe`; WSL2 HTTP bridge | Keeps standalone `Nexora.exe` lean and avoids multi-GB CUDA packaging complexity. |
| 3 | **Selectable in Models tab for Chat & Agents** | Explicit deep-task-only routing; backend-only API | Gives users a unified model-selection UX across Chat and Agents with streaming/fallback. |
| 4 | **HF Repo ID registration/pull + compression flag + extended timeout** | Reuse GGUF downloader; local-cache-only | Matches AirLLM's `AutoModel.from_pretrained(repo_id)` workflow and prevents premature timeouts. |
| 5 | **Composite `ModelRouterService` + in-process `AirLLMService`** | Extend `LocalModelService` monolithically; out-of-process worker | Cleanly isolates AirLLM lifecycle, minimizes regression risk to GGUF, and keeps `ModelProvider` extensible. |

---

## 4. Final Design

### 4.1 Architecture & Components
1. **`AirLLMService` (`backend/app/services/airllm_service.py`):**
   - Implements `ModelProvider` (`list_models`, `generate_chat`, `model_matches`, `resolve_active_model`, `stream_chat`).
   - **Lazy Availability Check:** Probes `airllm`, `torch`, and `transformers` via `importlib` on demand. Missing packages set `ready=False` with install instructions without affecting GGUF startup.
   - **Repo Registry:** Persists registered AirLLM Hugging Face models in `data/airllm_models.json` (`repo_id`, `compression`: `"none" | "4bit" | "8bit"`, `max_seq_len`, local cache status).
   - **Inference:** Loads `airllm.AutoModel.from_pretrained(repo_id, compression=...)` on demand, applies `AutoTokenizer.apply_chat_template(...)`, and executes generation inside `asyncio.to_thread(...)` with `AIRLLM_INFERENCE_TIMEOUT_SECONDS` (default `600`).

2. **`ModelRouterService` (`backend/app/services/model_router_service.py`):**
   - Wraps `LocalModelService` (GGUF) and `AirLLMService` (AirLLM) behind `ModelProvider`.
   - Tracks the active runtime (`"gguf"` or `"airllm"`) and persists `active_model` + `active_runtime` in `data/local_model_settings.json`.
   - Enforces mutual-exclusion unloading: switching from GGUF → AirLLM or AirLLM → GGUF unloads the previous runtime (`unload_model()`, `gc.collect()`, `torch.cuda.empty_cache()` if applicable) before loading the new model.
   - Wired into `app.state.model_service` in `main.py` and `dependencies.py` (keeping `LocalModelService` accessible for GGUF-specific directory/download operations).

3. **API & WinUI 3 Updates:**
   - `ModelItem` (`backend/app/models/local_models.py`) adds `runtime: Literal["gguf", "airllm"] = "gguf"` and `compression: str | None = None`.
   - New routes in `backend/app/api/routes/models.py`:
     - `POST /api/models/airllm/register` (registers an HF Repo ID + optional compression)
     - `POST /api/models/airllm/pull` (pre-downloads/shards weights in background)
     - `DELETE /api/models/airllm/{repo_id}` (unregisters AirLLM model)
   - WinUI 3 **Models** tab (`ModelsViewModel` + view) adds an "Add AirLLM Model (HF Repo ID)" form with compression selector (`None`, `4-bit`, `8-bit`) and displays a slow-speed/VRAM badge on AirLLM entries.

### 4.2 Data Flow & Streaming
- **Discovery:** `GET /api/models` calls `ModelRouterService.list_models()`, merging GGUF and AirLLM `ModelItem` entries.
- **Activation:** `POST /api/models/active` resolves the target model's runtime, unloads the inactive runtime, persists the selection, and loads the target model.
- **Chat & Agent Inference:** `InferenceGuard(limit=1)` serializes all calls.
  - `generate_chat`: Tokenizes `ChatRequest.messages` via `apply_chat_template`, runs `model.generate(...)` in a worker thread, and returns `ChatResponse`.
  - `stream_chat`: Uses `transformers.TextIteratorStreamer` with `model.generate(..., streamer=streamer)` in a background thread feeding an `asyncio.Queue` for SSE streaming; falls back to chunked post-generation output if `streamer` is unsupported by the model wrapper.
  - **Cancellation / Emergency Stop (`Ctrl+Shift+X`):** Checks `cancel_event` between streamed tokens and aborts via a `StoppingCriteria` hook when supported.

### 4.3 Error Handling & Edge Cases
- **Missing Optional Dependencies:** `ready=False` and `ModelLoadException` with `pip install airllm` + CUDA PyTorch instructions when AirLLM is invoked.
- **No CUDA GPU / Low Disk Space:** Pre-flight checks `torch.cuda.is_available()` and `shutil.disk_usage(...)` on the HF cache drive, surfacing clear warnings before downloading/loading.
- **Gated Repos & Compression:** Honors `HF_TOKEN`; fails fast if `4bit`/`8bit` compression is requested without `bitsandbytes`.
- **Name Collisions:** Disambiguates GGUF vs. AirLLM models by `runtime` + full `repo_id`.
- **Standalone Packaging:** `airllm`, `torch`, and `transformers` remain excluded from `scripts/package-standalone.ps1`.

### 4.4 Testing Strategy
- **CI-Safe Unit Tests (Mocked `airllm`/`torch`):**
  - `AirLLMService`: registration/deletion, availability checks, chat-template formatting, extended timeout handling, `TextIteratorStreamer` + fallback streaming.
  - `ModelRouterService`: runtime routing, mutual-exclusion unloading, `ModelProvider` contract compliance.
  - API & Desktop: `/api/models/airllm/*` route tests and `ModelsViewModel` (.NET xUnit) tests for AirLLM items and warnings.
- **Opt-In Live Test:** Gated behind `NEXORA_LIVE_AIRLLM=1` for real GPU/sharded-checkpoint verification.
