# Chat 6: Dynamic Hardware Allocation For Models

- **Conversation ID:** `1d2b2b75-c370-4b93-93ca-c8ad3ef348cb`
- **Total User Turns:** 1
- **Note:** Absolute workspace links have been converted to portable relative links (`../../...`) for cross-PC compatibility.

## Turn Index

- **Turn 1 — USER (2026-11-30T10:00:07Z)**: The total process of local model should be dynamically selected. If gpu is available it sh...

---

## Turn 1 — USER (2026-11-30T10:00:07Z)

### User Request

The total process of local model should be dynamically selected. If gpu is available it should be in gpu. If small vram is available it should be shared. if no gpu only cpu is used. It should be dynamic

### Assistant Response (2026-11-30T10:02:45Z)

Dynamic compute backend selection (`gpu`, `shared`, or `cpu`) is now implemented for local GGUF models.

### Changes Made
- **[local_model_service.py](../../backend/app/services/local_model_service.py)**:
  - Added `_query_gpu_vram_mb()` to detect available GPU total/free VRAM via `nvidia-smi` or `torch.cuda.mem_get_info()`.
  - Added `_select_compute_strategy(model_path)` to dynamically choose:
    - **`gpu`** (`n_gpu_layers=-1`): when GPU offload is supported and free VRAM covers the model size + overhead (`model_size_mb * 1.15 + 300 MB`).
    - **`shared`** (`1 <= n_gpu_layers < 32`): when GPU offload is supported and usable VRAM (`> 512 MB`) is available, but smaller than the full model requirement.
    - **`cpu`** (`n_gpu_layers=0`): when no GPU is detected, `llama_supports_gpu_offload()` is `False`, or free VRAM is `<= 512 MB`.
  - Updated `get_status()` to report the dynamically selected `accel_backend` even before a model is loaded.
  - Updated `_instantiate_llama_sync()` to use `_select_compute_strategy()` and fall back from `gpu` → `shared` → `cpu` if initialization fails.
- **[test_local_models.py](../../backend/tests/test_local_models.py)**:
  - Added `test_dynamic_compute_strategy_gpu_shared_cpu` covering `gpu`, `shared`, and `cpu` selection, and updated `test_local_model_service_lazy_load_gpu_fallback_and_switch` for the 3-step fallback (`gpu` → `shared` → `cpu`).

### Verification
- Ran `python -m pytest backend/tests/test_local_models.py -q`: **4 passed**.
