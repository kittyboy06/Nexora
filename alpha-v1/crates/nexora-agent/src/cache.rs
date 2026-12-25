use rusqlite::params;
use sha2::{Digest, Sha256};

use nexora_core::{Database, Result};

/// SQLite-backed TTL semantic/response cache.
#[derive(Clone)]
pub struct SemanticCache {
    db: Database,
}

impl SemanticCache {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn key_for(query: &str) -> String {
        let mut hasher = Sha256::new();
        hasher.update(query.trim().to_lowercase().as_bytes());
        hasher.finalize().iter().map(|b| format!("{b:02x}")).collect()
    }

    pub fn put(&self, query: &str, response: &str, now_epoch: i64, ttl_secs: i64) -> Result<()> {
        let key = Self::key_for(query);
        let expires = now_epoch + ttl_secs.max(1);
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO semantic_cache (cache_key, query, response, expires_epoch)
                 VALUES (?1, ?2, ?3, ?4)
                 ON CONFLICT(cache_key) DO UPDATE SET response = excluded.response, expires_epoch = excluded.expires_epoch",
                params![key, query, response, expires],
            )?;
            Ok(())
        })
    }

    pub fn get(&self, query: &str, now_epoch: i64) -> Result<Option<String>> {
        let key = Self::key_for(query);
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT response FROM semantic_cache WHERE cache_key = ?1 AND expires_epoch > ?2",
            )?;
            let mut rows = stmt.query(params![key, now_epoch])?;
            if let Some(row) = rows.next()? {
                Ok(Some(row.get(0)?))
            } else {
                Ok(None)
            }
        })
    }

    pub fn prune_expired(&self, now_epoch: i64) -> Result<usize> {
        self.db.with_conn(|conn| {
            let count = conn.execute(
                "DELETE FROM semantic_cache WHERE expires_epoch <= ?1",
                params![now_epoch],
            )?;
            Ok(count)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn caches_and_expires_by_ttl() {
        let db = Database::open_in_memory().unwrap();
        let cache = SemanticCache::new(db);
        cache.put("hello world", "cached reply", 1000, 60).unwrap();
        assert_eq!(cache.get("Hello World", 1030).unwrap().as_deref(), Some("cached reply"));
        assert_eq!(cache.get("hello world", 1060).unwrap(), None);
        assert_eq!(cache.prune_expired(1060).unwrap(), 1);
    }
}
