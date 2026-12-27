use crate::{Orchestrator, OrchestratorError};
use nexora_domain::{ConversationId, MemoryItem};
use nexora_llm::EmbeddingProvider;
use nexora_storage::{RagChunkInput, RagHit, RagStats};
use std::path::Path;

fn chunk_text(text: &str, max_chars: usize) -> Vec<String> {
    let mut chunks = Vec::new();
    let mut current = String::new();
    for para in text.split("\n\n") {
        let p = para.trim();
        if p.is_empty() {
            continue;
        }
        if !current.is_empty() && current.len() + p.len() + 2 > max_chars {
            chunks.push(current.trim().to_string());
            current.clear();
        }
        if p.len() > max_chars {
            if !current.is_empty() {
                chunks.push(current.trim().to_string());
                current.clear();
            }
            for start in (0..p.len()).step_by(max_chars) {
                let mut end = (start + max_chars).min(p.len());
                while end > start && !p.is_char_boundary(end) {
                    end -= 1;
                }
                if end > start {
                    chunks.push(p[start..end].to_string());
                }
            }
        } else {
            if !current.is_empty() {
                current.push_str("\n\n");
            }
            current.push_str(p);
        }
    }
    if !current.trim().is_empty() {
        chunks.push(current.trim().to_string());
    }
    chunks
}

fn should_skip_dir(name: &str) -> bool {
    matches!(
        name,
        ".git"
            | "target"
            | "node_modules"
            | "dist"
            | "dist-windows"
            | "data"
            | "bin"
            | "models"
            | "alpha-v0"
            | "alpha-v1"
    )
}

fn is_indexable_doc(path: &Path) -> bool {
    matches!(
        path.extension().and_then(|e| e.to_str()).map(|s| s.to_ascii_lowercase()).as_deref(),
        Some("md" | "txt" | "rs" | "ts" | "tsx" | "toml" | "json")
    )
}

async fn embed_required(
    embedder: &dyn EmbeddingProvider,
    texts: &[String],
) -> Result<Vec<Vec<f32>>, OrchestratorError> {
    if texts.is_empty() {
        return Ok(Vec::new());
    }
    let vecs = embedder.embed(texts).await.map_err(|e| {
        OrchestratorError::EmbeddingUnavailable(format!(
            "Embedding model is required for RAG: {e}"
        ))
    })?;
    if vecs.len() != texts.len() {
        return Err(OrchestratorError::EmbeddingUnavailable(format!(
            "Embedding provider returned {} vectors for {} texts",
            vecs.len(),
            texts.len()
        )));
    }
    Ok(vecs)
}

impl Orchestrator {
    pub fn rag_stats(&self) -> Result<RagStats, OrchestratorError> {
        self.store().rag_stats().map_err(Into::into)
    }

    pub async fn index_conversation_for_rag(
        &self,
        embedder: &dyn EmbeddingProvider,
        conversation_id: ConversationId,
    ) -> Result<usize, OrchestratorError> {
        let convs = self.list_conversations()?;
        let Some(conv) = convs.into_iter().find(|c| c.id == conversation_id) else {
            self.store()
                .delete_rag_source("chat", &conversation_id.to_string())?;
            return Ok(0);
        };
        if conv.exclude_from_learning || conv.deleted {
            self.store()
                .delete_rag_source("chat", &conversation_id.to_string())?;
            return Ok(0);
        }

        let msgs = self.list_messages(conversation_id, 100)?;
        if msgs.is_empty() {
            return Ok(0);
        }
        let combined = msgs
            .iter()
            .map(|m| format!("{}: {}", m.role, m.content))
            .collect::<Vec<_>>()
            .join("\n");
        let pieces = chunk_text(&combined, 900);
        let embeddings = embed_required(embedder, &pieces).await?;
        let inputs: Vec<RagChunkInput> = pieces
            .into_iter()
            .zip(embeddings)
            .map(|(content, embedding)| RagChunkInput {
                title: conv.title.clone(),
                content,
                embedding: Some(embedding),
            })
            .collect();
        self.store()
            .upsert_rag_source("chat", &conversation_id.to_string(), &inputs)
            .map_err(Into::into)
    }

    pub async fn index_memory_for_rag(
        &self,
        embedder: &dyn EmbeddingProvider,
        item: &MemoryItem,
    ) -> Result<usize, OrchestratorError> {
        let texts = vec![item.statement.clone()];
        let embs = embed_required(embedder, &texts).await?;
        let inputs = vec![RagChunkInput {
            title: format!("Memory ({:?})", item.category),
            content: item.statement.clone(),
            embedding: embs.into_iter().next(),
        }];
        self.store()
            .upsert_rag_source("memory", &item.id.to_string(), &inputs)
            .map_err(Into::into)
    }

    pub async fn index_workspace_docs(
        &self,
        embedder: &dyn EmbeddingProvider,
        root: &Path,
    ) -> Result<usize, OrchestratorError> {
        let mut files = Vec::new();
        let mut stack = vec![root.to_path_buf()];
        while let Some(dir) = stack.pop() {
            let Ok(entries) = std::fs::read_dir(&dir) else {
                continue;
            };
            for entry in entries.flatten() {
                let path = entry.path();
                if path.is_dir() {
                    if let Some(name) = path.file_name().and_then(|s| s.to_str())
                        && !should_skip_dir(name)
                    {
                        stack.push(path);
                    }
                } else if is_indexable_doc(&path) {
                    files.push(path);
                }
                if files.len() >= 120 {
                    break;
                }
            }
        }

        let mut total_chunks = 0usize;
        for path in files {
            let Ok(meta) = std::fs::metadata(&path) else {
                continue;
            };
            if meta.len() > 48 * 1024 {
                continue;
            }
            let Ok(raw) = std::fs::read_to_string(&path) else {
                continue;
            };
            let rel = path
                .strip_prefix(root)
                .unwrap_or(&path)
                .to_string_lossy()
                .replace('\\', "/");
            let pieces = chunk_text(&raw, 900);
            if pieces.is_empty() {
                continue;
            }
            let embs = embed_required(embedder, &pieces).await?;
            let inputs: Vec<RagChunkInput> = pieces
                .into_iter()
                .zip(embs)
                .map(|(content, embedding)| RagChunkInput {
                    title: rel.clone(),
                    content,
                    embedding: Some(embedding),
                })
                .collect();
            total_chunks += self.store().upsert_rag_source("doc", &rel, &inputs)?;
        }

        // Index registered read-only tools for tool discovery
        let tool_docs = [
            ("fs.list", "List directory entries inside approved workspace"),
            ("fs.read", "Read bounded UTF-8 file contents (symlink-escape protected)"),
            ("fs.search", "Search text across workspace files"),
        ];
        for (tool_id, desc) in tool_docs {
            let texts = vec![format!("{tool_id}: {desc}")];
            let embs = embed_required(embedder, &texts).await?;
            total_chunks += self.store().upsert_rag_source(
                "tool",
                tool_id,
                &[RagChunkInput {
                    title: tool_id.to_string(),
                    content: texts[0].clone(),
                    embedding: embs.into_iter().next(),
                }],
            )?;
        }

        Ok(total_chunks)
    }

    pub async fn hybrid_rag_search(
        &self,
        embedder: &dyn EmbeddingProvider,
        query: &str,
        kinds: Option<&[&str]>,
        limit: usize,
    ) -> Result<Vec<RagHit>, OrchestratorError> {
        let mut vecs = embed_required(embedder, &[query.to_string()]).await?;
        let q_emb = vecs.pop();
        self.store()
            .hybrid_rag_search(query, q_emb.as_deref(), kinds, limit)
            .map_err(Into::into)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nexora_llm::MockEmbeddingProvider;
    use nexora_storage::SqliteStore;

    #[tokio::test]
    async fn indexes_chats_and_purges_on_exclusion_or_delete() {
        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let embedder = MockEmbeddingProvider::default();

        let conv = orch.create_conversation("Rust RAG", false).unwrap();
        orch.append_message(conv.id, "user", "We use SQLite FTS5 and vector search.", None)
            .unwrap();
        let count = orch
            .index_conversation_for_rag(&embedder, conv.id)
            .await
            .unwrap();
        assert_eq!(count, 1);

        let hits = orch
            .hybrid_rag_search(&embedder, "SQLite vector search", None, 5)
            .await
            .unwrap();
        assert_eq!(hits.len(), 1);

        // Excluding from learning atomically purges its RAG index
        orch.set_conversation_learning_excluded(conv.id, true)
            .unwrap();
        let after_exclude = orch
            .hybrid_rag_search(&embedder, "SQLite vector search", None, 5)
            .await
            .unwrap();
        assert!(after_exclude.is_empty());
    }

    #[tokio::test]
    async fn rag_requires_embedding_model_to_proceed() {
        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let offline = MockEmbeddingProvider { fail: true };

        let conv = orch.create_conversation("Offline RAG", false).unwrap();
        orch.append_message(conv.id, "user", "Need embedding model", None)
            .unwrap();

        let idx_err = orch.index_conversation_for_rag(&offline, conv.id).await;
        assert!(idx_err.is_err());

        let search_err = orch.hybrid_rag_search(&offline, "embedding", None, 5).await;
        assert!(search_err.is_err());
    }
}
