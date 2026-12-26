use crate::{SqliteStore, StorageError};
use std::{
    collections::HashMap,
    path::PathBuf,
    sync::{Arc, Mutex},
};

/// Isolated per-user SQLite store pool (`data/users/<username>/user.db`).
#[derive(Clone)]
pub struct UserStorePool {
    data_root: PathBuf,
    in_memory: bool,
    stores: Arc<Mutex<HashMap<String, SqliteStore>>>,
}

impl UserStorePool {
    pub fn new(data_root: impl Into<PathBuf>) -> Self {
        Self {
            data_root: data_root.into(),
            in_memory: false,
            stores: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    pub fn new_in_memory() -> Self {
        Self {
            data_root: PathBuf::from("."),
            in_memory: true,
            stores: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    /// Seed the default/fallback user id with a pre-opened store (used for legacy single-user mode).
    pub fn with_default_store(self, user_id: &str, store: SqliteStore) -> Self {
        self.stores
            .lock()
            .expect("user store pool mutex poisoned")
            .insert(user_id.to_string(), store);
        self
    }

    pub fn normalize_user_key(user_key: &str) -> Result<String, StorageError> {
        let clean = user_key.trim().to_ascii_lowercase();
        let valid = !clean.is_empty()
            && clean.len() <= 64
            && clean
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_');
        if !valid {
            return Err(StorageError::InvalidData("invalid user folder key".into()));
        }
        Ok(clean)
    }

    pub fn user_workspace_dir(&self, user_key: &str) -> Result<PathBuf, StorageError> {
        let key = Self::normalize_user_key(user_key)?;
        let dir = self.data_root.join("users").join(key).join("workspace");
        if !self.in_memory {
            std::fs::create_dir_all(&dir)
                .map_err(|e| StorageError::InvalidData(format!("create user workspace: {e}")))?;
        }
        Ok(dir)
    }

    pub fn for_user(&self, user_key: &str) -> Result<SqliteStore, StorageError> {
        let key = Self::normalize_user_key(user_key)?;
        let mut map = self.stores.lock().expect("user store pool mutex poisoned");
        if let Some(existing) = map.get(&key) {
            return Ok(existing.clone());
        }
        let store = if self.in_memory {
            SqliteStore::open_in_memory()?
        } else {
            let user_dir = self.data_root.join("users").join(&key);
            std::fs::create_dir_all(user_dir.join("workspace"))
                .map_err(|e| StorageError::InvalidData(format!("create user dir: {e}")))?;
            SqliteStore::open(user_dir.join("user.db"))?
        };
        map.insert(key, store.clone());
        Ok(store)
    }
}
