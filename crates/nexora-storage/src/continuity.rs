use crate::{SqliteStore, StorageError};
use chrono::{DateTime, Utc};
use nexora_domain::{
    ArchiveMessage, Conversation, ConversationId, MemoryCategory, MemoryId, MemoryItem,
    MemoryScope, MemorySourceType, MemoryStatus, MessageId, ObjectiveId, PolicyRule, StepId,
};
use rusqlite::{params, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CombinedLearning {
    pub summary: String,
    pub version: i64,
    pub updated_at: String,
}

impl SqliteStore {
    // ── Conversation Archive ────────────────────────────────────────────────

    pub fn create_conversation(
        &self,
        title: &str,
        exclude_from_learning: bool,
    ) -> Result<Conversation, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let now = Utc::now();
        let conv = Conversation {
            id: ConversationId::new(),
            title: title.to_string(),
            exclude_from_learning,
            archived: false,
            deleted: false,
            created_at: now,
            updated_at: now,
        };
        conn.execute(
            "INSERT INTO conversations (id, title, exclude_from_learning, archived, deleted, created_at, updated_at)
             VALUES (?1, ?2, ?3, 0, 0, ?4, ?5)",
            params![
                conv.id.to_string(),
                conv.title,
                conv.exclude_from_learning as i64,
                conv.created_at.to_rfc3339(),
                conv.updated_at.to_rfc3339(),
            ],
        )?;
        Ok(conv)
    }

    pub fn list_conversations(&self) -> Result<Vec<Conversation>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, title, exclude_from_learning, archived, deleted, created_at, updated_at
             FROM conversations WHERE deleted = 0 ORDER BY updated_at DESC",
        )?;
        let rows = stmt.query_map([], row_to_conversation)?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn set_conversation_learning_excluded(
        &self,
        id: ConversationId,
        excluded: bool,
    ) -> Result<Conversation, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let now = Utc::now().to_rfc3339();
        let affected = conn.execute(
            "UPDATE conversations SET exclude_from_learning = ?1, updated_at = ?2 WHERE id = ?3 AND deleted = 0",
            params![excluded as i64, now, id.to_string()],
        )?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!("conversation {id}")));
        }
        conn.query_row(
            "SELECT id, title, exclude_from_learning, archived, deleted, created_at, updated_at
             FROM conversations WHERE id = ?1",
            [id.to_string()],
            row_to_conversation,
        )
        .map_err(Into::into)
    }

    pub fn delete_conversation(&self, id: ConversationId) -> Result<(), StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let now = Utc::now().to_rfc3339();
        let affected = tx.execute(
            "UPDATE conversations SET deleted = 1, updated_at = ?1 WHERE id = ?2",
            params![now, id.to_string()],
        )?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!("conversation {id}")));
        }
        tx.execute(
            "UPDATE messages SET deleted = 1 WHERE conversation_id = ?1",
            [id.to_string()],
        )?;
        tx.commit()?;
        Ok(())
    }

    pub fn append_message(
        &self,
        conversation_id: ConversationId,
        role: &str,
        content: &str,
        objective_id: Option<ObjectiveId>,
        step_id: Option<StepId>,
        model_id: Option<&str>,
    ) -> Result<ArchiveMessage, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let exists: bool = tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM conversations WHERE id = ?1 AND deleted = 0)",
            [conversation_id.to_string()],
            |r| r.get(0),
        )?;
        if !exists {
            return Err(StorageError::NotFound(format!(
                "conversation {conversation_id}"
            )));
        }

        let next_seq: i64 = tx.query_row(
            "SELECT COALESCE(MAX(seq_order), 0) + 1 FROM messages WHERE conversation_id = ?1",
            [conversation_id.to_string()],
            |r| r.get(0),
        )?;
        let now = Utc::now();
        let msg = ArchiveMessage {
            id: MessageId::new(),
            conversation_id,
            seq_order: next_seq,
            role: role.to_string(),
            content: content.to_string(),
            objective_id,
            step_id,
            model_id: model_id.map(str::to_string),
            deleted: false,
            created_at: now,
        };

        tx.execute(
            "INSERT INTO messages (id, conversation_id, seq_order, role, content, objective_id, step_id, model_id, deleted, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, 0, ?9)",
            params![
                msg.id.to_string(),
                msg.conversation_id.to_string(),
                msg.seq_order,
                msg.role,
                msg.content,
                msg.objective_id.map(|id| id.to_string()),
                msg.step_id.map(|id| id.to_string()),
                msg.model_id,
                msg.created_at.to_rfc3339(),
            ],
        )?;
        tx.execute(
            "UPDATE conversations SET updated_at = ?1 WHERE id = ?2",
            params![now.to_rfc3339(), conversation_id.to_string()],
        )?;
        tx.commit()?;
        Ok(msg)
    }

    pub fn list_messages(
        &self,
        conversation_id: ConversationId,
        limit: usize,
    ) -> Result<Vec<ArchiveMessage>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, conversation_id, seq_order, role, content, objective_id, step_id, model_id, deleted, created_at
             FROM messages
             WHERE conversation_id = ?1 AND deleted = 0
             ORDER BY seq_order ASC
             LIMIT ?2",
        )?;
        let rows = stmt.query_map(params![conversation_id.to_string(), limit as i64], row_to_message)?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn search_messages(
        &self,
        query: &str,
        limit: usize,
    ) -> Result<Vec<ArchiveMessage>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let pattern = format!("%{}%", query.trim());
        let mut stmt = conn.prepare(
            "SELECT m.id, m.conversation_id, m.seq_order, m.role, m.content, m.objective_id, m.step_id, m.model_id, m.deleted, m.created_at
             FROM messages m
             JOIN conversations c ON c.id = m.conversation_id
             WHERE m.deleted = 0 AND c.deleted = 0 AND m.content LIKE ?1
             ORDER BY m.created_at DESC
             LIMIT ?2",
        )?;
        let rows = stmt.query_map(params![pattern, limit as i64], row_to_message)?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    // ── Personalization & Learning Engine ───────────────────────────────────

    pub fn create_memory_item(
        &self,
        category: MemoryCategory,
        statement: &str,
        source_type: MemorySourceType,
        source_ref: Option<&str>,
        confidence: f64,
        scope: MemoryScope,
        scope_ref: Option<&str>,
        status: MemoryStatus,
    ) -> Result<MemoryItem, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let now = Utc::now();
        let item = MemoryItem {
            id: MemoryId::new(),
            category,
            statement: statement.to_string(),
            source_type,
            source_ref: source_ref.map(str::to_string),
            confidence,
            scope,
            scope_ref: scope_ref.map(str::to_string),
            status,
            version: 1,
            superseded_by: None,
            created_at: now,
            updated_at: now,
            last_confirmed_at: if status == MemoryStatus::Active {
                Some(now)
            } else {
                None
            },
        };

        tx.execute(
            "INSERT INTO memory_items (
                id, category, statement, source_type, source_ref, confidence,
                scope, scope_ref, status, version, superseded_by,
                created_at, updated_at, last_confirmed_at
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, 1, NULL, ?10, ?11, ?12)",
            params![
                item.id.to_string(),
                item.category.to_string(),
                item.statement,
                item.source_type.to_string(),
                item.source_ref,
                item.confidence,
                item.scope.to_string(),
                item.scope_ref,
                item.status.to_string(),
                item.created_at.to_rfc3339(),
                item.updated_at.to_rfc3339(),
                item.last_confirmed_at.map(|d| d.to_rfc3339()),
            ],
        )?;

        tx.execute(
            "INSERT INTO memory_versions (id, memory_id, version, statement, status, reason, created_at)
             VALUES (?1, ?2, 1, ?3, ?4, 'initial capture', ?5)",
            params![
                Uuid::new_v4().to_string(),
                item.id.to_string(),
                item.statement,
                item.status.to_string(),
                now.to_rfc3339(),
            ],
        )?;
        tx.commit()?;
        Ok(item)
    }

    pub fn list_memory_items(&self) -> Result<Vec<MemoryItem>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, category, statement, source_type, source_ref, confidence,
                    scope, scope_ref, status, version, superseded_by,
                    created_at, updated_at, last_confirmed_at
             FROM memory_items ORDER BY updated_at DESC",
        )?;
        let rows = stmt.query_map([], row_to_memory)?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    /// Retrieve only active memories relevant to the current task keywords and scope.
    pub fn retrieve_relevant_memories(
        &self,
        query: &str,
        scope_ref: Option<&str>,
        limit: usize,
    ) -> Result<Vec<MemoryItem>, StorageError> {
        let all = self.list_memory_items()?;
        let words: Vec<String> = query
            .split_whitespace()
            .map(|w| w.trim_matches(|c: char| !c.is_alphanumeric()).to_lowercase())
            .filter(|w| w.len() >= 3)
            .collect();

        let mut scored: Vec<(i32, MemoryItem)> = all
            .into_iter()
            .filter(|m| m.status == MemoryStatus::Active)
            .filter(|m| match m.scope {
                MemoryScope::Global => true,
                MemoryScope::Project | MemoryScope::Task => {
                    m.scope_ref.as_deref() == scope_ref
                }
            })
            .filter_map(|m| {
                let stmt_lower = m.statement.to_lowercase();
                let hits = words.iter().filter(|w| stmt_lower.contains(w.as_str())).count() as i32;
                if hits == 0 && !words.is_empty() {
                    return None;
                }
                let source_bonus = match m.source_type {
                    MemorySourceType::Explicit => 10,
                    MemorySourceType::Verified => 6,
                    MemorySourceType::Inferred => 2,
                };
                Some((hits * 5 + source_bonus, m))
            })
            .collect();

        scored.sort_by(|a, b| b.0.cmp(&a.0));
        Ok(scored.into_iter().take(limit).map(|(_, m)| m).collect())
    }

    pub fn confirm_memory_item(&self, id: MemoryId) -> Result<MemoryItem, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let now = Utc::now().to_rfc3339();
        let affected = tx.execute(
            "UPDATE memory_items
             SET status = 'active', version = version + 1, updated_at = ?1, last_confirmed_at = ?1
             WHERE id = ?2",
            params![now, id.to_string()],
        )?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!("memory {id}")));
        }
        let item = tx.query_row(
            "SELECT id, category, statement, source_type, source_ref, confidence,
                    scope, scope_ref, status, version, superseded_by,
                    created_at, updated_at, last_confirmed_at
             FROM memory_items WHERE id = ?1",
            [id.to_string()],
            row_to_memory,
        )?;
        tx.execute(
            "INSERT INTO memory_versions (id, memory_id, version, statement, status, reason, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, 'user confirmed', ?6)",
            params![
                Uuid::new_v4().to_string(),
                item.id.to_string(),
                item.version,
                item.statement,
                item.status.to_string(),
                now,
            ],
        )?;
        tx.commit()?;
        Ok(item)
    }

    pub fn delete_memory_item(&self, id: MemoryId) -> Result<(), StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let affected = conn.execute("DELETE FROM memory_items WHERE id = ?1", [id.to_string()])?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!("memory {id}")));
        }
        Ok(())
    }

    // ── Combined Learning (Separate from Explicit Memories) ─────────────────

    pub fn get_combined_learning(&self) -> Result<Option<CombinedLearning>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        conn.query_row(
            "SELECT summary, version, updated_at FROM combined_learning WHERE id = 'default'",
            [],
            |row| {
                Ok(CombinedLearning {
                    summary: row.get(0)?,
                    version: row.get(1)?,
                    updated_at: row.get(2)?,
                })
            },
        )
        .optional()
        .map_err(Into::into)
    }

    pub fn upsert_combined_learning(&self, summary: &str) -> Result<CombinedLearning, StorageError> {
        let mut conn = self.conn.lock().expect("sqlite mutex poisoned");
        let tx = conn.transaction()?;
        let existing_version: Option<i64> = tx
            .query_row(
                "SELECT version FROM combined_learning WHERE id = 'default'",
                [],
                |row| row.get(0),
            )
            .optional()?;
        let version = existing_version.map(|v| v + 1).unwrap_or(1);
        let updated_at = Utc::now().to_rfc3339();
        tx.execute(
            "INSERT INTO combined_learning (id, summary, version, updated_at)
             VALUES ('default', ?1, ?2, ?3)
             ON CONFLICT(id) DO UPDATE SET
                summary = excluded.summary,
                version = excluded.version,
                updated_at = excluded.updated_at",
            params![summary, version, updated_at],
        )?;
        tx.commit()?;
        Ok(CombinedLearning {
            summary: summary.to_string(),
            version,
            updated_at,
        })
    }

    pub fn clear_combined_learning(&self) -> Result<(), StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        conn.execute("DELETE FROM combined_learning WHERE id = 'default'", [])?;
        Ok(())
    }

    // ── Behavioral Brain ────────────────────────────────────────────────────

    pub fn list_policy_rules(&self) -> Result<Vec<PolicyRule>, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, title, domain, statement, effect, priority, scope,
                    enabled, immutable, version, rationale, created_at, updated_at
             FROM policy_rules ORDER BY priority DESC, id ASC",
        )?;
        let rows = stmt.query_map([], row_to_policy_rule)?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn create_user_policy_rule(
        &self,
        id: &str,
        title: &str,
        domain: &str,
        statement: &str,
        effect: &str,
        priority: i32,
        rationale: &str,
    ) -> Result<PolicyRule, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let now = Utc::now();
        let existing_immutable: Option<bool> = conn
            .query_row(
                "SELECT immutable FROM policy_rules WHERE id = ?1",
                [id],
                |r| Ok(r.get::<_, i64>(0)? != 0),
            )
            .optional()?;
        if existing_immutable == Some(true) {
            return Err(StorageError::CorruptData(format!(
                "cannot overwrite immutable system rule '{id}'"
            )));
        }

        let rule = PolicyRule {
            id: id.to_string(),
            title: title.to_string(),
            domain: domain.to_string(),
            statement: statement.to_string(),
            effect: effect.to_string(),
            priority: priority.min(800), // User rules cannot outrank system invariants (>= 900)
            scope: "user".to_string(),
            enabled: true,
            immutable: false,
            version: 1,
            rationale: rationale.to_string(),
            created_at: now,
            updated_at: now,
        };
        conn.execute(
            "INSERT INTO policy_rules (
                id, title, domain, statement, effect, priority, scope,
                enabled, immutable, version, rationale, created_at, updated_at
            ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, 1, 0, 1, ?8, ?9, ?10)",
            params![
                rule.id,
                rule.title,
                rule.domain,
                rule.statement,
                rule.effect,
                rule.priority,
                rule.scope,
                rule.rationale,
                rule.created_at.to_rfc3339(),
                rule.updated_at.to_rfc3339(),
            ],
        )?;
        Ok(rule)
    }

    pub fn toggle_policy_rule(&self, id: &str, enabled: bool) -> Result<PolicyRule, StorageError> {
        let conn = self.conn.lock().expect("sqlite mutex poisoned");
        let immutable: bool = conn
            .query_row(
                "SELECT immutable FROM policy_rules WHERE id = ?1",
                [id],
                |r| Ok(r.get::<_, i64>(0)? != 0),
            )
            .optional()?
            .ok_or_else(|| StorageError::NotFound(format!("policy rule {id}")))?;
        if immutable && !enabled {
            return Err(StorageError::CorruptData(format!(
                "cannot disable immutable system rule '{id}'"
            )));
        }
        let now = Utc::now().to_rfc3339();
        conn.execute(
            "UPDATE policy_rules SET enabled = ?1, version = version + 1, updated_at = ?2 WHERE id = ?3",
            params![enabled as i64, now, id],
        )?;
        conn.query_row(
            "SELECT id, title, domain, statement, effect, priority, scope,
                    enabled, immutable, version, rationale, created_at, updated_at
             FROM policy_rules WHERE id = ?1",
            [id],
            row_to_policy_rule,
        )
        .map_err(Into::into)
    }
}

fn parse_uuid<T: std::str::FromStr>(s: &str) -> Result<T, rusqlite::Error> {
    s.parse::<T>().map_err(|_| {
        rusqlite::Error::FromSqlConversionFailure(
            0,
            rusqlite::types::Type::Text,
            Box::new(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!("invalid uuid: {s}"),
            )),
        )
    })
}

fn parse_dt(s: &str) -> Result<DateTime<Utc>, rusqlite::Error> {
    DateTime::parse_from_rfc3339(s)
        .map(|dt| dt.with_timezone(&Utc))
        .map_err(|e| {
            rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
        })
}

fn parse_enum<T: serde::de::DeserializeOwned>(s: &str) -> Result<T, rusqlite::Error> {
    serde_json::from_str(&format!("\"{s}\"")).map_err(|e| {
        rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(e))
    })
}

fn row_to_conversation(row: &Row<'_>) -> Result<Conversation, rusqlite::Error> {
    let id_s: String = row.get(0)?;
    let ex_i: i64 = row.get(2)?;
    let ar_i: i64 = row.get(3)?;
    let del_i: i64 = row.get(4)?;
    let cr_s: String = row.get(5)?;
    let up_s: String = row.get(6)?;
    Ok(Conversation {
        id: parse_uuid(&id_s)?,
        title: row.get(1)?,
        exclude_from_learning: ex_i != 0,
        archived: ar_i != 0,
        deleted: del_i != 0,
        created_at: parse_dt(&cr_s)?,
        updated_at: parse_dt(&up_s)?,
    })
}

fn row_to_message(row: &Row<'_>) -> Result<ArchiveMessage, rusqlite::Error> {
    let id_s: String = row.get(0)?;
    let conv_s: String = row.get(1)?;
    let obj_s: Option<String> = row.get(5)?;
    let step_s: Option<String> = row.get(6)?;
    let del_i: i64 = row.get(8)?;
    let cr_s: String = row.get(9)?;
    Ok(ArchiveMessage {
        id: parse_uuid(&id_s)?,
        conversation_id: parse_uuid(&conv_s)?,
        seq_order: row.get(2)?,
        role: row.get(3)?,
        content: row.get(4)?,
        objective_id: obj_s.map(|s| parse_uuid(&s)).transpose()?,
        step_id: step_s.map(|s| parse_uuid(&s)).transpose()?,
        model_id: row.get(7)?,
        deleted: del_i != 0,
        created_at: parse_dt(&cr_s)?,
    })
}

fn row_to_memory(row: &Row<'_>) -> Result<MemoryItem, rusqlite::Error> {
    let id_s: String = row.get(0)?;
    let cat_s: String = row.get(1)?;
    let src_s: String = row.get(3)?;
    let scope_s: String = row.get(6)?;
    let status_s: String = row.get(8)?;
    let sup_s: Option<String> = row.get(10)?;
    let cr_s: String = row.get(11)?;
    let up_s: String = row.get(12)?;
    let conf_s: Option<String> = row.get(13)?;
    Ok(MemoryItem {
        id: parse_uuid(&id_s)?,
        category: parse_enum(&cat_s)?,
        statement: row.get(2)?,
        source_type: parse_enum(&src_s)?,
        source_ref: row.get(4)?,
        confidence: row.get(5)?,
        scope: parse_enum(&scope_s)?,
        scope_ref: row.get(7)?,
        status: parse_enum(&status_s)?,
        version: row.get(9)?,
        superseded_by: sup_s.map(|s| parse_uuid(&s)).transpose()?,
        created_at: parse_dt(&cr_s)?,
        updated_at: parse_dt(&up_s)?,
        last_confirmed_at: conf_s.map(|s| parse_dt(&s)).transpose()?,
    })
}

fn row_to_policy_rule(row: &Row<'_>) -> Result<PolicyRule, rusqlite::Error> {
    let en_i: i64 = row.get(7)?;
    let imm_i: i64 = row.get(8)?;
    let cr_s: String = row.get(11)?;
    let up_s: String = row.get(12)?;
    Ok(PolicyRule {
        id: row.get(0)?,
        title: row.get(1)?,
        domain: row.get(2)?,
        statement: row.get(3)?,
        effect: row.get(4)?,
        priority: row.get(5)?,
        scope: row.get(6)?,
        enabled: en_i != 0,
        immutable: imm_i != 0,
        version: row.get(9)?,
        rationale: row.get(10)?,
        created_at: parse_dt(&cr_s)?,
        updated_at: parse_dt(&up_s)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn continuity_systems_preserve_separation_and_immutability() {
        let store = SqliteStore::open_in_memory().unwrap();

        // 1. Archive: append & search & delete
        let conv = store.create_conversation("Architecture chat", false).unwrap();
        store
            .append_message(conv.id, "user", "Prefer Rust with Axum", None, None, None)
            .unwrap();
        let hits = store.search_messages("Axum", 10).unwrap();
        assert_eq!(hits.len(), 1);

        // 2. Personalization: relevant retrieval excludes unrelated memories
        store
            .create_memory_item(
                MemoryCategory::ExplicitPreference,
                "Use Rust and Axum for backend APIs",
                MemorySourceType::Explicit,
                Some(&conv.id.to_string()),
                0.95,
                MemoryScope::Global,
                None,
                MemoryStatus::Active,
            )
            .unwrap();
        store
            .create_memory_item(
                MemoryCategory::ExplicitPreference,
                "User likes dark roast coffee",
                MemorySourceType::Explicit,
                None,
                0.9,
                MemoryScope::Global,
                None,
                MemoryStatus::Active,
            )
            .unwrap();

        let relevant = store
            .retrieve_relevant_memories("Build Rust backend API", None, 5)
            .unwrap();
        assert_eq!(relevant.len(), 1);
        assert!(relevant[0].statement.contains("Axum"));

        // 3. Behavioral Brain: immutable system rules cannot be disabled
        let rules = store.list_policy_rules().unwrap();
        assert!(rules.iter().any(|r| r.id == "core.no_fabricated_completion"));
        assert!(store
            .toggle_policy_rule("core.no_fabricated_completion", false)
            .is_err());

        // 4. Deleting conversation removes it from search
        store.delete_conversation(conv.id).unwrap();
        assert!(store.search_messages("Axum", 10).unwrap().is_empty());

        // 5. Combined learning is stored separately from explicit memory_items
        assert!(store.get_combined_learning().unwrap().is_none());
        let cl1 = store
            .upsert_combined_learning("The user is Afsal and prefers Rust.")
            .unwrap();
        assert_eq!(cl1.version, 1);
        let cl2 = store
            .upsert_combined_learning("The user is Afsal, prefers Rust, and builds NEXORA.")
            .unwrap();
        assert_eq!(cl2.version, 2);
        assert_eq!(store.list_memory_items().unwrap().len(), 2);
        store.clear_combined_learning().unwrap();
        assert!(store.get_combined_learning().unwrap().is_none());
    }
}
