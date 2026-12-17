use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, Result, scrub_secrets};

/// Stored memory entry with optional embedding vector.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryEntry {
    pub id: String,
    pub namespace: String,
    pub content: String,
    pub created_at: String,
}

/// SQLite FTS5 + optional cosine-vector memory store with automatic secret scrubbing.
#[derive(Clone)]
pub struct MemoryStore {
    db: Database,
}

impl MemoryStore {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    /// Persist a memory after scrubbing secrets from `content`.
    pub fn add_memory(
        &self,
        namespace: &str,
        content: &str,
        embedding: Option<&[f32]>,
    ) -> Result<MemoryEntry> {
        let id = Uuid::new_v4().to_string();
        let clean = scrub_secrets(content);
        let emb_json = embedding.map(serde_json::to_string).transpose()?;

        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO memories (id, namespace, content, embedding_json) VALUES (?1, ?2, ?3, ?4)",
                params![id, namespace, clean, emb_json],
            )?;
            conn.execute(
                "INSERT INTO memories_fts (id, namespace, content) VALUES (?1, ?2, ?3)",
                params![id, namespace, clean],
            )?;
            let entry = conn.query_row(
                "SELECT id, namespace, content, created_at FROM memories WHERE id = ?1",
                params![id],
                |row| {
                    Ok(MemoryEntry {
                        id: row.get(0)?,
                        namespace: row.get(1)?,
                        content: row.get(2)?,
                        created_at: row.get(3)?,
                    })
                },
            )?;
            Ok(entry)
        })
    }

    /// Full-text search memories using SQLite FTS5.
    pub fn search_fts(&self, query: &str, limit: usize) -> Result<Vec<MemoryEntry>> {
        let trimmed = query.trim();
        if trimmed.is_empty() {
            return Ok(Vec::new());
        }
        // Quote each whitespace-delimited token so FTS5 special characters do not cause syntax errors.
        let fts_query = trimmed
            .split_whitespace()
            .map(|t| format!("\"{}\"", t.replace('"', "")))
            .collect::<Vec<_>>()
            .join(" ");

        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT m.id, m.namespace, m.content, m.created_at
                 FROM memories_fts f
                 JOIN memories m ON m.id = f.id
                 WHERE memories_fts MATCH ?1
                 ORDER BY rank
                 LIMIT ?2",
            )?;
            let rows = stmt.query_map(params![fts_query, limit as i64], |row| {
                Ok(MemoryEntry {
                    id: row.get(0)?,
                    namespace: row.get(1)?,
                    content: row.get(2)?,
                    created_at: row.get(3)?,
                })
            })?;

            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            Ok(out)
        })
    }
}

/// Compute cosine similarity between two equal-length vectors.
pub fn cosine_similarity(a: &[f32], b: &[f32]) -> f32 {
    if a.len() != b.len() || a.is_empty() {
        return 0.0;
    }
    let mut dot = 0.0_f32;
    let mut norm_a = 0.0_f32;
    let mut norm_b = 0.0_f32;
    for (&x, &y) in a.iter().zip(b.iter()) {
        dot += x * y;
        norm_a += x * x;
        norm_b += y * y;
    }
    let denom = norm_a.sqrt() * norm_b.sqrt();
    if denom == 0.0 { 0.0 } else { dot / denom }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scrubs_secrets_and_searches_fts5() {
        let db = Database::open_in_memory().unwrap();
        let store = MemoryStore::new(db);

        store
            .add_memory("default", "User prefers Rust and Tauri with hf_secretToken123", None)
            .unwrap();

        let hits = store.search_fts("Rust Tauri", 5).unwrap();
        assert_eq!(hits.len(), 1);
        assert!(!hits[0].content.contains("secretToken123"));
        assert!(hits[0].content.contains("hf_[REDACTED]"));
    }

    #[test]
    fn cosine_similarity_handles_orthogonal_and_identical() {
        assert!((cosine_similarity(&[1.0, 0.0], &[1.0, 0.0]) - 1.0).abs() < 1e-5);
        assert!(cosine_similarity(&[1.0, 0.0], &[0.0, 1.0]).abs() < 1e-5);
    }
}
