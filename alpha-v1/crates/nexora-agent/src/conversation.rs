use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, NexoraError, Result};

/// Persistent conversation thread metadata.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Conversation {
    pub id: String,
    pub title: String,
    pub model_id: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// Persistent message inside a conversation thread.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StoredMessage {
    pub id: String,
    pub conversation_id: String,
    pub role: String,
    pub content: String,
    pub created_at: String,
}

/// SQLite-backed store for conversations and messages.
#[derive(Clone)]
pub struct ConversationStore {
    db: Database,
}

impl ConversationStore {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn create_conversation(&self, title: &str, model_id: Option<&str>) -> Result<Conversation> {
        let id = Uuid::new_v4().to_string();
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO conversations (id, title, model_id) VALUES (?1, ?2, ?3)",
                params![id, title, model_id],
            )?;
            let conv = conn.query_row(
                "SELECT id, title, model_id, created_at, updated_at FROM conversations WHERE id = ?1",
                params![id],
                |row| {
                    Ok(Conversation {
                        id: row.get(0)?,
                        title: row.get(1)?,
                        model_id: row.get(2)?,
                        created_at: row.get(3)?,
                        updated_at: row.get(4)?,
                    })
                },
            )?;
            Ok(conv)
        })
    }

    pub fn list_conversations(&self) -> Result<Vec<Conversation>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, title, model_id, created_at, updated_at
                 FROM conversations
                 ORDER BY updated_at DESC, rowid DESC",
            )?;
            let rows = stmt.query_map([], |row| {
                Ok(Conversation {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    model_id: row.get(2)?,
                    created_at: row.get(3)?,
                    updated_at: row.get(4)?,
                })
            })?;

            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            Ok(out)
        })
    }

    pub fn append_message(
        &self,
        conversation_id: &str,
        role: &str,
        content: &str,
    ) -> Result<StoredMessage> {
        let msg_id = Uuid::new_v4().to_string();
        self.db.with_conn(|conn| {
            let exists: bool = conn
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM conversations WHERE id = ?1)",
                    params![conversation_id],
                    |row| row.get(0),
                )?;
            if !exists {
                return Err(NexoraError::Config(format!(
                    "Conversation not found: {conversation_id}"
                )));
            }

            conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content) VALUES (?1, ?2, ?3, ?4)",
                params![msg_id, conversation_id, role, content],
            )?;
            conn.execute(
                "UPDATE conversations SET updated_at = datetime('now') WHERE id = ?1",
                params![conversation_id],
            )?;

            let msg = conn.query_row(
                "SELECT id, conversation_id, role, content, created_at FROM messages WHERE id = ?1",
                params![msg_id],
                |row| {
                    Ok(StoredMessage {
                        id: row.get(0)?,
                        conversation_id: row.get(1)?,
                        role: row.get(2)?,
                        content: row.get(3)?,
                        created_at: row.get(4)?,
                    })
                },
            )?;
            Ok(msg)
        })
    }

    pub fn get_messages(&self, conversation_id: &str) -> Result<Vec<StoredMessage>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, conversation_id, role, content, created_at
                 FROM messages
                 WHERE conversation_id = ?1
                 ORDER BY rowid ASC",
            )?;
            let rows = stmt.query_map(params![conversation_id], |row| {
                Ok(StoredMessage {
                    id: row.get(0)?,
                    conversation_id: row.get(1)?,
                    role: row.get(2)?,
                    content: row.get(3)?,
                    created_at: row.get(4)?,
                })
            })?;

            let mut out = Vec::new();
            for row in rows {
                out.push(row?);
            }
            Ok(out)
        })
    }

    pub fn delete_conversation(&self, conversation_id: &str) -> Result<()> {
        self.db.with_conn(|conn| {
            conn.execute("DELETE FROM conversations WHERE id = ?1", params![conversation_id])?;
            Ok(())
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn crud_conversations_and_messages() {
        let db = Database::open_in_memory().unwrap();
        let store = ConversationStore::new(db);

        let conv = store.create_conversation("Test Chat", Some("qwen2.5")).unwrap();
        store.append_message(&conv.id, "user", "Hello").unwrap();
        store.append_message(&conv.id, "assistant", "Hi there!").unwrap();

        let list = store.list_conversations().unwrap();
        assert_eq!(list.len(), 1);

        let msgs = store.get_messages(&conv.id).unwrap();
        assert_eq!(msgs.len(), 2);
        assert_eq!(msgs[0].role, "user");
        assert_eq!(msgs[1].content, "Hi there!");

        store.delete_conversation(&conv.id).unwrap();
        assert!(store.list_conversations().unwrap().is_empty());
        assert!(store.get_messages(&conv.id).unwrap().is_empty());
    }
}
