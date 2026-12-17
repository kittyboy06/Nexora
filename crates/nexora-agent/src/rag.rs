use std::path::Path;

use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, Result};

/// Indexed document chunk for Retrieval-Augmented Generation.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RagChunk {
    pub id: String,
    pub source_path: String,
    pub chunk_index: i64,
    pub content: String,
}

/// Chunking and SQLite-backed retrieval pipeline.
#[derive(Clone)]
pub struct RagPipeline {
    db: Database,
}

impl RagPipeline {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    /// Split `text` into overlapping character chunks respecting UTF-8 boundaries.
    pub fn chunk_text(text: &str, chunk_size: usize, overlap: usize) -> Vec<String> {
        if text.is_empty() || chunk_size == 0 {
            return Vec::new();
        }
        let chars: Vec<char> = text.chars().collect();
        let step = chunk_size.saturating_sub(overlap).max(1);
        let mut chunks = Vec::new();
        let mut start = 0;

        while start < chars.len() {
            let end = (start + chunk_size).min(chars.len());
            chunks.push(chars[start..end].iter().collect());
            if end == chars.len() {
                break;
            }
            start += step;
        }
        chunks
    }

    /// Index a file's text into `rag_chunks`, replacing any prior chunks for `source_path`.
    pub fn index_document(&self, source_path: &Path, text: &str) -> Result<usize> {
        let source = source_path.display().to_string();
        let chunks = Self::chunk_text(text, 800, 120);
        let count = chunks.len();

        self.db.with_conn(|conn| {
            conn.execute("DELETE FROM rag_chunks WHERE source_path = ?1", params![source])?;
            for (idx, chunk) in chunks.into_iter().enumerate() {
                let id = Uuid::new_v4().to_string();
                conn.execute(
                    "INSERT INTO rag_chunks (id, source_path, chunk_index, content) VALUES (?1, ?2, ?3, ?4)",
                    params![id, source, idx as i64, chunk],
                )?;
            }
            Ok(())
        })?;

        Ok(count)
    }

    /// Retrieve matching chunks by case-insensitive keyword overlap.
    pub fn query(&self, query: &str, limit: usize) -> Result<Vec<RagChunk>> {
        let trimmed = query.trim();
        if trimmed.is_empty() {
            return Ok(Vec::new());
        }
        let pattern = format!("%{}%", trimmed.replace('%', "\\%"));

        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, source_path, chunk_index, content
                 FROM rag_chunks
                 WHERE content LIKE ?1 ESCAPE '\\'
                 LIMIT ?2",
            )?;
            let rows = stmt.query_map(params![pattern, limit as i64], |row| {
                Ok(RagChunk {
                    id: row.get(0)?,
                    source_path: row.get(1)?,
                    chunk_index: row.get(2)?,
                    content: row.get(3)?,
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn indexes_and_queries_chunks() {
        let db = Database::open_in_memory().unwrap();
        let rag = RagPipeline::new(db);
        let count = rag
            .index_document(Path::new("docs/arch.md"), "NEXORA uses Tauri v2 and Rust workspaces.")
            .unwrap();
        assert_eq!(count, 1);

        let hits = rag.query("Tauri v2", 5).unwrap();
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].source_path, "docs/arch.md");
    }
}
