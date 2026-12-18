use std::collections::HashSet;
use std::path::Path;

use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, Result};

use crate::tools::ToolDescriptor;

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

    /// Save all tool definitions and their properties into `rag_chunks` under `tool://<name>`.
    pub fn index_tools(&self, tools: &[ToolDescriptor]) -> Result<usize> {
        let mut indexed = 0;
        self.db.with_conn(|conn| {
            conn.execute("DELETE FROM rag_chunks WHERE source_path LIKE 'tool://%'", [])?;
            for tool in tools {
                let source = format!("tool://{}", tool.name);
                let content = format!(
                    "tool: {}\ncategory: {}\ntier: {:?}\ndescription: {}\nargs: {}",
                    tool.name, tool.category, tool.tier, tool.description, tool.args_schema
                );
                let id = Uuid::new_v4().to_string();
                conn.execute(
                    "INSERT INTO rag_chunks (id, source_path, chunk_index, content) VALUES (?1, ?2, 0, ?3)",
                    params![id, source, content],
                )?;
                indexed += 1;
            }
            Ok(())
        })?;
        Ok(indexed)
    }

    /// Retrieve the most relevant tools and their properties from RAG for a given task prompt.
    pub fn retrieve_tools(&self, task_query: &str, limit: usize) -> Result<Vec<RagChunk>> {
        if limit == 0 {
            return Ok(Vec::new());
        }

        let tokens = tokenize_task_query(task_query);
        let all_tools = self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, source_path, chunk_index, content
                 FROM rag_chunks
                 WHERE source_path LIKE 'tool://%'",
            )?;
            let rows = stmt.query_map([], |row| {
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
        })?;

        let mut scored: Vec<(i32, usize, RagChunk)> = all_tools
            .into_iter()
            .enumerate()
            .map(|(idx, chunk)| {
                let lower = chunk.content.to_lowercase();
                let mut score = 0i32;
                for tok in &tokens {
                    if lower.contains(tok.as_str()) {
                        score += if chunk.source_path.to_lowercase().contains(tok.as_str()) {
                            4
                        } else {
                            2
                        };
                    }
                }
                // Slight baseline boost for versatile core tools when scores tie.
                if chunk.source_path == "tool://terminal"
                    || chunk.source_path == "tool://fs_list"
                    || chunk.source_path == "tool://fs_read"
                    || chunk.source_path == "tool://web_search"
                {
                    score += 1;
                }
                (score, idx, chunk)
            })
            .collect();

        scored.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
        Ok(scored.into_iter().take(limit).map(|(_, _, c)| c).collect())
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

fn tokenize_task_query(query: &str) -> Vec<String> {
    const STOP: &[&str] = &[
        "the", "and", "for", "with", "from", "this", "that", "all", "are", "can", "you", "please",
        "show", "display", "give", "tell", "what", "how", "into", "about",
    ];
    let mut set = HashSet::new();
    for raw in query.split(|c: char| !c.is_alphanumeric() && c != '_') {
        let w = raw.to_lowercase();
        if w.len() >= 2 && !STOP.contains(&w.as_str()) {
            set.insert(w.clone());
            // Light intent expansion for common user phrasing
            match w.as_str() {
                "folder" | "folders" | "dir" | "directory" | "directories" => {
                    set.insert("directory".into());
                    set.insert("folders".into());
                    set.insert("list".into());
                }
                "drive" | "disk" | "c:" | "d:" | "e:" | "system" | "windows" | "powershell" | "cmd" => {
                    set.insert("drives".into());
                    set.insert("shell".into());
                    set.insert("command".into());
                }
                "file" | "files" => {
                    set.insert("file".into());
                    set.insert("workspace".into());
                }
                "search" | "find" | "lookup" | "google" | "online" | "web" => {
                    set.insert("search".into());
                    set.insert("web".into());
                }
                "url" | "link" | "website" | "page" | "fetch" => {
                    set.insert("url".into());
                    set.insert("fetch".into());
                }
                "screen" | "screenshot" | "window" | "ui" | "click" => {
                    set.insert("desktop".into());
                }
                _ => {}
            }
        }
    }
    set.into_iter().collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tools::ToolRegistry;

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

    #[test]
    fn indexes_and_retrieves_tools_for_task() {
        let db = Database::open_in_memory().unwrap();
        let rag = RagPipeline::new(db);
        let indexed = rag.index_tools(&ToolRegistry::list_tools()).unwrap();
        assert!(indexed >= 20);

        let hits = rag.retrieve_tools("Display all the folders in d drive", 6).unwrap();
        assert_eq!(hits.len(), 6);
        assert!(hits.iter().any(|h| h.source_path == "tool://terminal"));
        assert!(hits.iter().any(|h| h.source_path == "tool://fs_list"));
    }
}
