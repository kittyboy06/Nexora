use crate::{SqliteStore, StorageError};
use chrono::Utc;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use uuid::Uuid;

#[derive(Debug, Clone)]
pub struct RagChunkInput {
    pub title: String,
    pub content: String,
    pub embedding: Option<Vec<f32>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RagHit {
    pub chunk_id: String,
    pub source_kind: String,
    pub source_id: String,
    pub title: String,
    pub snippet: String,
    pub rrf_score: f64,
    pub fts_rank: Option<usize>,
    pub vec_score: Option<f32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RagKindCount {
    pub source_kind: String,
    pub count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RagStats {
    pub total_chunks: i64,
    pub by_kind: Vec<RagKindCount>,
}

fn encode_f32_blob(vec: &[f32]) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(vec.len() * 4);
    for &f in vec {
        bytes.extend_from_slice(&f.to_le_bytes());
    }
    bytes
}

fn decode_f32_blob(bytes: &[u8]) -> Vec<f32> {
    bytes
        .chunks_exact(4)
        .map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        .collect()
}

fn cosine_similarity(a: &[f32], b: &[f32]) -> f32 {
    if a.is_empty() || a.len() != b.len() {
        return 0.0;
    }
    let mut dot = 0.0_f32;
    let mut na = 0.0_f32;
    let mut nb = 0.0_f32;
    for (x, y) in a.iter().zip(b.iter()) {
        dot += x * y;
        na += x * x;
        nb += y * y;
    }
    let denom = na.sqrt() * nb.sqrt();
    if denom <= 1e-8 { 0.0 } else { dot / denom }
}

fn sanitize_fts_query(query: &str) -> String {
    let terms: Vec<String> = query
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| w.len() >= 2)
        .map(|w| format!("\"{}\"", w.replace('"', "")))
        .collect();
    terms.join(" OR ")
}

fn make_snippet(content: &str, max_chars: usize) -> String {
    let compact: String = content.split_whitespace().collect::<Vec<_>>().join(" ");
    if compact.chars().count() <= max_chars {
        return compact;
    }
    let prefix: String = compact.chars().take(max_chars).collect();
    format!("{prefix}…")
}

impl SqliteStore {
    pub fn upsert_rag_source(
        &self,
        source_kind: &str,
        source_id: &str,
        chunks: &[RagChunkInput],
    ) -> Result<usize, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;

        tx.execute(
            "DELETE FROM rag_chunks_fts WHERE source_kind = ?1 AND source_id = ?2",
            params![source_kind, source_id],
        )?;
        tx.execute(
            "DELETE FROM rag_chunks WHERE source_kind = ?1 AND source_id = ?2",
            params![source_kind, source_id],
        )?;

        let now = Utc::now().to_rfc3339();
        let mut inserted = 0;

        for (idx, ch) in chunks.iter().enumerate() {
            if ch.content.trim().is_empty() {
                continue;
            }
            let chunk_id = Uuid::new_v4().simple().to_string();
            let blob = ch.embedding.as_ref().map(|v| encode_f32_blob(v));
            let dim = ch.embedding.as_ref().map(|v| v.len() as i64).unwrap_or(0);
            tx.execute(
                "INSERT INTO rag_chunks
                 (id, source_kind, source_id, chunk_index, title, content, embedding, embedding_dim, updated_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                params![
                    chunk_id,
                    source_kind,
                    source_id,
                    idx as i64,
                    ch.title,
                    ch.content,
                    blob,
                    dim,
                    now
                ],
            )?;
            tx.execute(
                "INSERT INTO rag_chunks_fts (chunk_id, source_kind, source_id, title, content)
                 VALUES (?1, ?2, ?3, ?4, ?5)",
                params![chunk_id, source_kind, source_id, ch.title, ch.content],
            )?;
            inserted += 1;
        }

        tx.commit()?;
        Ok(inserted)
    }

    pub fn delete_rag_source(
        &self,
        source_kind: &str,
        source_id: &str,
    ) -> Result<usize, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        tx.execute(
            "DELETE FROM rag_chunks_fts WHERE source_kind = ?1 AND source_id = ?2",
            params![source_kind, source_id],
        )?;
        let affected = tx.execute(
            "DELETE FROM rag_chunks WHERE source_kind = ?1 AND source_id = ?2",
            params![source_kind, source_id],
        )?;
        tx.commit()?;
        Ok(affected)
    }

    pub fn rag_stats(&self) -> Result<RagStats, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let total_chunks: i64 =
            conn.query_row("SELECT COUNT(*) FROM rag_chunks", [], |r| r.get(0))?;
        let mut stmt = conn.prepare(
            "SELECT source_kind, COUNT(*) FROM rag_chunks GROUP BY source_kind ORDER BY source_kind ASC",
        )?;
        let rows = stmt.query_map([], |r| {
            Ok(RagKindCount {
                source_kind: r.get(0)?,
                count: r.get(1)?,
            })
        })?;
        let mut by_kind = Vec::new();
        for r in rows {
            by_kind.push(r?);
        }
        Ok(RagStats {
            total_chunks,
            by_kind,
        })
    }

    /// Hybrid FTS5 + Vector cosine search fused with Reciprocal Rank Fusion (RRF, k = 60).
    pub fn hybrid_rag_search(
        &self,
        query: &str,
        query_embedding: Option<&[f32]>,
        kinds: Option<&[&str]>,
        limit: usize,
    ) -> Result<Vec<RagHit>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut fts_ranks: HashMap<String, usize> = HashMap::new();
        let fts_q = sanitize_fts_query(query);

        if !fts_q.is_empty() {
            let mut stmt = conn.prepare(
                "SELECT chunk_id, source_kind
                 FROM rag_chunks_fts
                 WHERE rag_chunks_fts MATCH ?1
                 ORDER BY bm25(rag_chunks_fts) ASC
                 LIMIT 64",
            )?;
            let rows = stmt.query_map([&fts_q], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })?;
            let mut rank = 1usize;
            for r in rows {
                let (cid, kind) = r?;
                if let Some(allowed) = kinds
                    && !allowed.iter().any(|k| *k == kind)
                {
                    continue;
                }
                fts_ranks.insert(cid, rank);
                rank += 1;
            }
        }

        // Load candidate chunks for vector similarity and metadata assembly
        let mut stmt = conn.prepare(
            "SELECT id, source_kind, source_id, title, content, embedding FROM rag_chunks",
        )?;
        let rows = stmt.query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, Option<Vec<u8>>>(5)?,
            ))
        })?;

        struct ChunkRow {
            id: String,
            kind: String,
            source_id: String,
            title: String,
            content: String,
            vec_score: Option<f32>,
        }

        let mut all_chunks = Vec::new();
        let mut vec_scored: Vec<(String, f32)> = Vec::new();

        for r in rows {
            let (id, kind, source_id, title, content, emb_blob) = r?;
            if let Some(allowed) = kinds
                && !allowed.iter().any(|k| *k == kind)
            {
                continue;
            }
            let vec_score = match (query_embedding, emb_blob.as_deref()) {
                (Some(q_vec), Some(blob)) if !blob.is_empty() => {
                    let c_vec = decode_f32_blob(blob);
                    let sim = cosine_similarity(q_vec, &c_vec);
                    if sim > 0.25 {
                        vec_scored.push((id.clone(), sim));
                    }
                    Some(sim)
                }
                _ => None,
            };
            all_chunks.push(ChunkRow {
                id,
                kind,
                source_id,
                title,
                content,
                vec_score,
            });
        }

        vec_scored.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
        let mut vec_ranks: HashMap<String, usize> = HashMap::new();
        for (idx, (cid, _)) in vec_scored.iter().take(64).enumerate() {
            vec_ranks.insert(cid.clone(), idx + 1);
        }

        const RRF_K: f64 = 60.0;
        let mut hits: Vec<RagHit> = all_chunks
            .into_iter()
            .filter_map(|c| {
                let f_rank = fts_ranks.get(&c.id).copied();
                let v_rank = vec_ranks.get(&c.id).copied();
                if f_rank.is_none() && v_rank.is_none() {
                    return None;
                }
                let mut score = 0.0;
                if let Some(r) = f_rank {
                    score += 1.0 / (RRF_K + r as f64);
                }
                if let Some(r) = v_rank {
                    score += 1.0 / (RRF_K + r as f64);
                }
                Some(RagHit {
                    chunk_id: c.id,
                    source_kind: c.kind,
                    source_id: c.source_id,
                    title: c.title,
                    snippet: make_snippet(&c.content, 240),
                    rrf_score: score,
                    fts_rank: f_rank,
                    vec_score: c.vec_score,
                })
            })
            .collect();

        hits.sort_by(|a, b| {
            b.rrf_score
                .partial_cmp(&a.rrf_score)
                .unwrap_or(std::cmp::Ordering::Equal)
        });
        hits.truncate(limit);
        Ok(hits)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hybrid_rag_fuses_fts5_and_vector_and_enforces_delete_hygiene() {
        let store = SqliteStore::open_in_memory().unwrap();
        store
            .upsert_rag_source(
                "doc",
                "arch.md",
                &[RagChunkInput {
                    title: "Architecture".into(),
                    content: "NEXORA uses SQLite FTS5 and vector search for hybrid retrieval.".into(),
                    embedding: Some(vec![1.0, 0.0, 0.0]),
                }],
            )
            .unwrap();
        store
            .upsert_rag_source(
                "chat",
                "conv-1",
                &[RagChunkInput {
                    title: "Coffee chat".into(),
                    content: "I like dark roast espresso in the morning.".into(),
                    embedding: Some(vec![0.0, 1.0, 0.0]),
                }],
            )
            .unwrap();

        let hits = store
            .hybrid_rag_search("SQLite retrieval", Some(&[0.95, 0.05, 0.0]), None, 5)
            .unwrap();
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].source_id, "arch.md");
        assert!(hits[0].fts_rank.is_some());
        assert!(hits[0].vec_score.unwrap() > 0.9);

        // Atomic delete hygiene removes both rag_chunks and rag_chunks_fts
        store.delete_rag_source("doc", "arch.md").unwrap();
        let after = store
            .hybrid_rag_search("SQLite retrieval", Some(&[1.0, 0.0, 0.0]), None, 5)
            .unwrap();
        assert!(after.is_empty());
    }
}
