use rusqlite::params;

use nexora_core::{Database, Result};
use nexora_llm::ChatMessage;

use crate::conversation::StoredMessage;

/// Rough token estimate (~4 chars per token).
pub fn estimate_tokens(text: &str) -> usize {
    text.chars().count().div_ceil(4)
}

/// Manages context budget and automatic extractive compaction for long conversations.
pub struct ContextCompactor;

impl ContextCompactor {
    pub fn load_summary(db: &Database, conversation_id: &str) -> Result<Option<String>> {
        db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT summary FROM conversation_summaries WHERE conversation_id = ?1",
            )?;
            let mut rows = stmt.query(params![conversation_id])?;
            if let Some(row) = rows.next()? {
                Ok(Some(row.get(0)?))
            } else {
                Ok(None)
            }
        })
    }

    pub fn save_summary(
        db: &Database,
        conversation_id: &str,
        summary: &str,
        compacted_count: usize,
    ) -> Result<()> {
        db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO conversation_summaries (conversation_id, summary, compacted_count, updated_at)
                 VALUES (?1, ?2, ?3, datetime('now'))
                 ON CONFLICT(conversation_id) DO UPDATE SET
                    summary = excluded.summary,
                    compacted_count = excluded.compacted_count,
                    updated_at = datetime('now')",
                params![conversation_id, summary, compacted_count as i64],
            )?;
            Ok(())
        })
    }

    /// Build a bounded `ChatMessage` window from `history` against `ctx_size` (75% budget).
    pub fn prepare_window(
        db: &Database,
        conversation_id: &str,
        history: &[StoredMessage],
        ctx_size: u32,
    ) -> Result<Vec<ChatMessage>> {
        let budget = ((ctx_size as usize) * 3) / 4;
        let total_tokens: usize = history
            .iter()
            .map(|m| estimate_tokens(&m.content) + 8)
            .sum();

        if total_tokens <= budget || history.len() <= 6 {
            return Ok(history
                .iter()
                .map(|m| ChatMessage {
                    role: m.role.clone(),
                    content: m.content.clone(),
                })
                .collect());
        }

        let split_at = history.len() - 6;
        let older = &history[..split_at];
        let recent = &history[split_at..];

        let mut summary_lines = Vec::new();
        for m in older {
            if m.role == "user" && m.content.starts_with("<tool_result") {
                continue;
            }
            let snippet: String = m.content.chars().take(160).collect();
            let clean = snippet.replace('\n', " ");
            summary_lines.push(format!("- {}: {}", m.role, clean));
        }
        let mut summary = summary_lines.join("\n");
        if summary.chars().count() > 2400 {
            summary = summary.chars().rev().take(2400).collect::<String>().chars().rev().collect();
        }
        let _ = Self::save_summary(db, conversation_id, &summary, older.len());

        let mut out = Vec::with_capacity(recent.len() + 1);
        if !summary.is_empty() {
            out.push(ChatMessage {
                role: "system".to_string(),
                content: format!("Earlier conversation summary ({} messages compacted):\n{}", older.len(), summary),
            });
        }
        for m in recent {
            out.push(ChatMessage {
                role: m.role.clone(),
                content: m.content.clone(),
            });
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compacts_long_history_and_preserves_recent_turns() {
        let db = Database::open_in_memory().unwrap();
        db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO conversations (id, title) VALUES ('c1', 'Long Chat')",
                [],
            )?;
            Ok(())
        })
        .unwrap();

        let mut history = Vec::new();
        for i in 0..12 {
            history.push(StoredMessage {
                id: format!("m{i}"),
                conversation_id: "c1".into(),
                role: if i % 2 == 0 { "user".into() } else { "assistant".into() },
                content: format!("Turn {i}: {}", "x".repeat(400)),
                created_at: "2026-12-18".into(),
            });
        }

        let window = ContextCompactor::prepare_window(&db, "c1", &history, 512).unwrap();
        assert_eq!(window.len(), 7); // 1 summary + 6 recent
        assert_eq!(window[0].role, "system");
        assert!(window[0].content.contains("Earlier conversation summary"));
        assert!(ContextCompactor::load_summary(&db, "c1").unwrap().is_some());
    }
}
