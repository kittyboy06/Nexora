# NEXORA — Hybrid Autonomous Agent Backend

NEXORA is a local-first autonomous AI computer agent engineered for Windows 11.

It combines **FastAPI**, **Pydantic v2**, and an **in-process local GGUF runtime (`llama-cpp-python` + optional AirLLM)** using a **Hybrid Planning Architecture**:
* **Local GGUF Models**: Cognitive reasoning, structured JSON task planning, tool selection, and failure log evaluation loaded from `MODELS_DIR` (`data/models/`) or downloaded via Hugging Face.
* **Deterministic Python Engine**: Strict plan validation, execution limit enforcement, permission authorization, tri-state retries, state machine management, and atomic persistence.

> **Execution Rule**: NEXORA never allows the LLM to execute code or tools directly. **Local models propose; Python validates, authorizes, and executes.**

---

## 1. System Requirements

* **Operating System**: Windows 11
* **Python**: 3.13+
* **Local LLM Runtime**: In-process `llama-cpp-python` with at least one `.gguf` quantization in `data/models/` (no external daemon required)

---

## 2. Environment Setup (PowerShell)

### 2.1 Virtual Environment
From the workspace root (`NEXORA/`):

```powershell
# Create virtual environment
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1
```

### 2.2 Install Dependencies
```powershell
pip install -r backend/requirements.txt
```

### 2.3 Configuration
Copy the configuration template:
```powershell
Copy-Item backend\.env.example backend\.env
```

Key configuration parameters (`backend/.env`):

| Variable | Default | Description |
|---|---|---|
| `HOST` | `127.0.0.1` | Bind address |
| `PORT` | `8000` | Port for the FastAPI server |
| `MODELS_DIR` | `data/models` | Directory scanned for local `.gguf` models |
| `ACTIVE_MODEL` | `""` | Active GGUF model name (empty = auto-discover) |
| `MODEL_N_CTX` | `8192` | Context window size for local GGUF inference |
| `MODEL_N_GPU_LAYERS` | `-1` | GPU layer offload count (`-1` = auto/all) |
| `MODEL_INFERENCE_TIMEOUT_SECONDS` | `180.0` | Per-inference timeout in seconds |
| `MODEL_ROUTER_MODEL` | `""` | Optional lightweight routing model identifier |
| `MODEL_ROUTER_CONFIDENCE_THRESHOLD` | `0.65` | Confidence below which routing escalates to the primary model |
| `MODEL_PROFILES_FILE` | `data/model_profiles.json` | Specialist profile catalogue (multiple profiles may share a model) |
| `INFERENCE_CONCURRENCY_LIMIT` | `4` | Max concurrent model generations |
| `INFERENCE_SEMAPHORE_TIMEOUT_SECONDS` | `30.0` | Max wait time before returning HTTP 503 `INFERENCE_BUSY` |
| `MAX_PLAN_STEPS` | `10` | Maximum steps permitted in a generated plan |
| `MAX_EXECUTION_ITERATIONS` | `15` | Maximum tool execution iterations per task |
| `MAX_RETRIES_PER_STEP` | `2` | Maximum transient retries per step |
| `APPROVAL_EXPIRATION_SECONDS` | `600.0` | Human approval window (10 minutes) |
| `AUTO_APPROVE_CONTROLLED` | `True` | Automatically permit CONTROLLED actions in sandbox |
| `WORKSPACE_DIR` | `data/workspace` | Designated sandboxed workspace directory |
| `MAX_FILE_SIZE_BYTES` | `5000000` | Maximum file read/write threshold (5 MB) |
| `ALLOWED_TERMINAL_COMMANDS` | `["python", ...]` | Allowlisted terminal command binaries |
| `TERMINAL_TIMEOUT_SECONDS` | `30.0` | Subprocess execution timeout |
| `MAX_TERMINAL_OUTPUT_BYTES` | `51200` | Output capture limit before truncation (50 KB) |
| `TASK_DATA_DIR` | `data/tasks` | Atomic task snapshot directory |

---

## 3. Running the Backend Server

Start the Uvicorn server:

```powershell
$env:PYTHONPATH="."
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

Interactive OpenAPI Swagger documentation:  
👉 `http://127.0.0.1:8000/docs`

---

## 4. Running the Automated Test Suite

All tests execute completely offline without requiring a live model file or GPU:

```powershell
$env:PYTHONPATH="."
python -m pytest backend/tests -v
```

---

## 5. API Endpoints

### 5.1 Health, Models & Conversations
* **`GET /api/health`**: Fast health check (independent of model loading state).
* **`GET /api/models/status`**: Local GGUF and optional AirLLM runtime readiness and inventory.
* **`GET /api/models`**: List installed local GGUF and registered AirLLM models.
* **`POST /api/models/active`**: Activate and load a local model.
* **`GET /api/models/profiles`**: List configured specialist profiles and local model availability.
* **`POST /api/models/download`**: Start a quarantine-staged, SHA-256-verified Hugging Face `.gguf` download.
* **`POST /api/conversations/{id}/messages/stream`**: Stateful Chat-First conversation turn with SSE token streaming and work-item drafting.
* **`POST /api/conversations/{id}/cancel`**: Cancel an active in-flight generation.
* **`POST /api/conversations/{id}/work-items/{work_item_id}/confirm`**: Confirm or reject a draft work item across Tasks, Research, Skills, MCP, Desktop Vision, and Scheduler.
* **`GET /api/conversations/{id}/export`**: Export a secret-scrubbed Markdown transcript.

### 5.2 Autonomous Agent Engine (Phase 2)
* **`POST /api/agent/tasks`**:
  Submit an autonomous user goal. Enforces maximum 1 active task limit.
  ```json
  { "prompt": "Calculate 25 * 4, then summarize the outcome." }
  ```
  Optional `model_profile_id` selects a configured specialist profile manually; if omitted, the hybrid router selects one.
  Returns `201 Created` with task details and background execution ID.

Edit `data/model_profiles.json` to add specialist profiles or point them at other installed models. Restart the backend for task routing to reload profile changes.

* **`GET /api/agent/tasks`**:
  List all historical and active agent tasks.

* **`GET /api/agent/tasks/{task_id}`**:
  Inspect full task status, generated plan steps, and real-time execution trace.

* **`POST /api/agent/tasks/{task_id}/approve`**:
  Submit a human-in-the-loop authorization decision for steps in `WAITING_APPROVAL` status:
  ```json
  {
    "approval_id": "appr_a1b2c3d4",
    "approved": true
  }
  ```

* **`POST /api/agent/tasks/{task_id}/cancel`**:
  Cancel an active or paused task.

### 5.3 Real-World Tool Suite (Phase 3)

#### Filesystem Tools (`data/workspace/` Sandbox Jail)
* **`file_list`** (`SAFE`): List folder contents with size, type, and modification dates.
* **`file_search`** (`SAFE`): Recursive glob search within workspace.
* **`file_read`** (`SAFE`): Read text content with byte limits.
* **`file_create`** (`CONTROLLED` / `SENSITIVE` if overwrite): Create files with overwrite protection.
* **`file_edit`** (`CONTROLLED`): Target/replacement text substitution.
* **`file_rename`** (`CONTROLLED`): Safe file/directory renaming within workspace.
* **`file_copy`** (`CONTROLLED` / `SENSITIVE` if overwrite): File copy with overwrite protection.
* **`file_move`** (`CONTROLLED` / `SENSITIVE` if overwrite): File move with overwrite protection.
* **`file_delete`** (`SENSITIVE`): Delete files or directories (**Always requires human approval**).

#### Windows Application Control Tools
* **`app_list_installed`** (`SAFE`): Enumerate desktop applications via Registry and Start Menu.
* **`app_find`** (`SAFE`): Search applications by name, alias, publisher, or PATH binary.
* **`app_launch`** (`CONTROLLED`): Launch validated desktop `.exe` in detached mode with PID tracking.
* **`app_get_running`** (`SAFE`): List active processes with CPU, memory, and status.
* **`app_get_details`** (`SAFE`): Detailed runtime telemetry for a specific PID.
* **`app_close`** (`SENSITIVE`): Close a process (**Requires human approval; system processes strictly protected**).

#### Terminal Intelligence Tools
* **`terminal_get_system_info`** (`SAFE`): Host CPU, RAM, OS version, and uptime telemetry.
* **`terminal_get_directory`** (`SAFE`): Host CWD and designated workspace path.
* **`terminal_run_allowlisted`** (`CONTROLLED`): Execute allowlisted command (`python`, `pip`, `git`, `node`, `npm`, `pytest`, `systeminfo`, `whoami`, `ipconfig`).
* **`terminal_run_script`** (`CONTROLLED`): Run sandboxed Python script inside workspace.
* **`terminal_install_package`** (`SENSITIVE`): Install package via `pip` or `npm` (**Requires human approval**).

---

## 6. Architecture & Security Controls

* **State Machine**: 12 deterministic states (`SUBMITTED`, `PARSING`, `PLANNING`, `EXECUTING`, `WAITING_APPROVAL`, `APPROVED`, `REJECTED`, `EXPIRED`, `COMPLETED`, `FAILED`, `CANCELLED`, `INTERRUPTED`).
* **Action-Scoped Approvals**: Bound to `(task_id, step_id, tool_name, argument_hash, expires_at)` with 10-minute expiry. Tampering with plan arguments invalidates the token.
* **Tri-State Retry Protocol**:
  * `TRANSIENT`: Retries automatically up to 2 times with backoff.
  * `PERMANENT`: Aborts to LLM `ResultEvaluator` for re-planning or fails.
  * `UNCERTAIN`: **Never blindly retried** to avoid duplicate side effects.
* **Atomic Persistence & Restart Recovery**:
  * Snapshots written atomically (`.tmp` $\rightarrow$ `.json` rename).
  * On application boot, any previously active tasks are transitioned to `INTERRUPTED`.
* **Hardware Guards**:
  * Single active task lock (`TaskManager`).
  * Single LLM generation semaphore (`InferenceGuard`).
