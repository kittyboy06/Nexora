-- 0003_model_settings.sql: Persist llama-server sidecar & model folder settings across restarts

CREATE TABLE IF NOT EXISTS sidecar_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    compute_backend TEXT NOT NULL,
    binary_path TEXT NOT NULL,
    models_dir TEXT NOT NULL,
    model_path TEXT NOT NULL,
    model_id TEXT NOT NULL,
    quantization TEXT NOT NULL,
    context_size INTEGER NOT NULL,
    gpu_layers INTEGER NOT NULL,
    port INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
