use crate::{SqliteStore, StorageError};
use chrono::Utc;
use rusqlite::{params, OptionalExtension};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct PersistedModelSettings {
    pub compute_backend: String,
    pub binary_path: String,
    pub models_dir: String,
    pub model_path: String,
    pub model_id: String,
    pub quantization: String,
    pub context_size: u32,
    pub gpu_layers: i32,
    pub port: u16,
    #[serde(default)]
    pub rag_models_dir: String,
    #[serde(default)]
    pub rag_model_path: String,
}

impl SqliteStore {
    pub fn save_model_settings(&self, s: &PersistedModelSettings) -> Result<(), StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let now = Utc::now().to_rfc3339();
        conn.execute(
            "INSERT INTO sidecar_settings (
                id, compute_backend, binary_path, models_dir, model_path,
                model_id, quantization, context_size, gpu_layers, port,
                rag_models_dir, rag_model_path, updated_at
             ) VALUES (1, ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12)
             ON CONFLICT(id) DO UPDATE SET
                compute_backend = excluded.compute_backend,
                binary_path = excluded.binary_path,
                models_dir = excluded.models_dir,
                model_path = excluded.model_path,
                model_id = excluded.model_id,
                quantization = excluded.quantization,
                context_size = excluded.context_size,
                gpu_layers = excluded.gpu_layers,
                port = excluded.port,
                rag_models_dir = excluded.rag_models_dir,
                rag_model_path = excluded.rag_model_path,
                updated_at = excluded.updated_at",
            params![
                s.compute_backend,
                s.binary_path,
                s.models_dir,
                s.model_path,
                s.model_id,
                s.quantization,
                s.context_size as i64,
                s.gpu_layers,
                s.port as i64,
                s.rag_models_dir,
                s.rag_model_path,
                now,
            ],
        )?;
        Ok(())
    }

    pub fn load_model_settings(&self) -> Result<Option<PersistedModelSettings>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        conn.query_row(
            "SELECT compute_backend, binary_path, models_dir, model_path,
                    model_id, quantization, context_size, gpu_layers, port,
                    rag_models_dir, rag_model_path
             FROM sidecar_settings WHERE id = 1",
            [],
            |row| {
                let ctx: i64 = row.get(6)?;
                let port: i64 = row.get(8)?;
                Ok(PersistedModelSettings {
                    compute_backend: row.get(0)?,
                    binary_path: row.get(1)?,
                    models_dir: row.get(2)?,
                    model_path: row.get(3)?,
                    model_id: row.get(4)?,
                    quantization: row.get(5)?,
                    context_size: ctx.max(512) as u32,
                    gpu_layers: row.get(7)?,
                    port: port.clamp(1, 65535) as u16,
                    rag_models_dir: row.get(9)?,
                    rag_model_path: row.get(10)?,
                })
            },
        )
        .optional()
        .map_err(Into::into)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn persists_model_settings_across_reopen() {
        let dir = std::env::temp_dir().join(format!("nexora_settings_test_{}", uuid::Uuid::new_v4()));
        let db_path = dir.join("nexora.db");
        let saved = PersistedModelSettings {
            compute_backend: "cpu".into(),
            binary_path: "bin/cpu/llama-server.exe".into(),
            models_dir: r"D:\Apps\AI and Models\Models".into(),
            model_path: r"D:\Apps\AI and Models\Models\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf".into(),
            model_id: "Qwen2.5-Coder-7B-Instruct-Q4_K_M".into(),
            quantization: "Q4_K_M".into(),
            context_size: 8192,
            gpu_layers: -1,
            port: 8081,
            rag_models_dir: r"D:\Apps\AI and Models\Embeddings".into(),
            rag_model_path: r"D:\Apps\AI and Models\Embeddings\Qwen3-Embedding-0.6B-Q8_0.gguf".into(),
        };
        {
            let store = SqliteStore::open(&db_path).unwrap();
            store.save_model_settings(&saved).unwrap();
        }
        let reopened = SqliteStore::open(&db_path).unwrap();
        let loaded = reopened.load_model_settings().unwrap().unwrap();
        assert_eq!(loaded, saved);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
