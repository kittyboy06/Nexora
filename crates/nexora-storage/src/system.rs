use crate::StorageError;
use argon2::{
    password_hash::{PasswordHash, PasswordHasher, PasswordVerifier, SaltString},
    Argon2,
};
use chrono::{DateTime, Duration, Local, Utc};
use nexora_domain::{DailyTokenUsage, PairedDevice, UserAccount, UserRole};
use rusqlite::{params, Connection, OptionalExtension};
use sha2::{Digest, Sha256};
use std::{
    path::Path,
    sync::{Arc, Mutex},
};
use uuid::Uuid;

#[derive(Clone)]
pub struct SystemStore {
    conn: Arc<Mutex<Connection>>,
}

const SYSTEM_SCHEMA_SQL: &str = "
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    disabled INTEGER NOT NULL DEFAULT 0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paired_devices (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS refresh_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    device_id TEXT,
    revoked INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_secrets (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_daily_tokens (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
";

fn today_key() -> String {
    Local::now().format("%Y-%m-%d").to_string()
}

fn hash_password(password: &str) -> Result<String, StorageError> {
    let salt = SaltString::encode_b64(Uuid::new_v4().as_bytes())
        .map_err(|e| StorageError::InvalidData(format!("salt encode failed: {e}")))?;
    Argon2::default()
        .hash_password(password.as_bytes(), &salt)
        .map(|h| h.to_string())
        .map_err(|e| StorageError::InvalidData(format!("password hash failed: {e}")))
}

fn verify_password(password: &str, hash: &str) -> bool {
    let Ok(parsed) = PasswordHash::new(hash) else {
        return false;
    };
    Argon2::default()
        .verify_password(password.as_bytes(), &parsed)
        .is_ok()
}

fn hash_token(raw: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(raw.as_bytes());
    format!("{:x}", hasher.finalize())
}

fn parse_dt(raw: &str) -> DateTime<Utc> {
    DateTime::parse_from_rfc3339(raw)
        .map(|d| d.with_timezone(&Utc))
        .unwrap_or_else(|_| Utc::now())
}

impl SystemStore {
    pub fn open(path: impl AsRef<Path>) -> Result<Self, StorageError> {
        if let Some(parent) = path.as_ref().parent()
            && !parent.as_os_str().is_empty()
        {
            std::fs::create_dir_all(parent)
                .map_err(|e| StorageError::InvalidData(format!("create system db dir: {e}")))?;
        }
        let conn = Connection::open(path)?;
        conn.execute_batch(SYSTEM_SCHEMA_SQL)?;
        let _ = conn.execute(
            "ALTER TABLE users ADD COLUMN tokens_used INTEGER NOT NULL DEFAULT 0",
            [],
        );
        let _ = conn.execute("ALTER TABLE users ADD COLUMN email TEXT", []);
        Ok(Self {
            conn: Arc::new(Mutex::new(conn)),
        })
    }

    pub fn open_in_memory() -> Result<Self, StorageError> {
        let conn = Connection::open_in_memory()?;
        conn.execute_batch(SYSTEM_SCHEMA_SQL)?;
        Ok(Self {
            conn: Arc::new(Mutex::new(conn)),
        })
    }

    pub fn get_or_create_jwt_secret(&self) -> Result<String, StorageError> {
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let existing: Option<String> = conn
            .query_row(
                "SELECT value FROM system_secrets WHERE key = 'jwt_secret'",
                [],
                |row| row.get(0),
            )
            .optional()?;
        if let Some(secret) = existing {
            return Ok(secret);
        }
        let secret = format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
        conn.execute(
            "INSERT INTO system_secrets (key, value) VALUES ('jwt_secret', ?1)",
            [&secret],
        )?;
        Ok(secret)
    }

    pub fn has_any_users(&self) -> Result<bool, StorageError> {
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let count: i64 = conn.query_row("SELECT COUNT(*) FROM users", [], |r| r.get(0))?;
        Ok(count > 0)
    }

    pub fn create_user(
        &self,
        username: &str,
        password: &str,
        role: UserRole,
    ) -> Result<UserAccount, StorageError> {
        self.create_user_with_email(username, None, password, role)
    }

    pub fn create_user_with_email(
        &self,
        username: &str,
        email: Option<&str>,
        password: &str,
        role: UserRole,
    ) -> Result<UserAccount, StorageError> {
        let clean_user = username.trim();
        if clean_user.len() < 2
            || clean_user.len() > 32
            || !clean_user
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
        {
            return Err(StorageError::InvalidData(
                "username must be 2-32 characters (letters, numbers, '-' or '_')".into(),
            ));
        }
        if password.len() < 6 {
            return Err(StorageError::InvalidData(
                "password must be at least 6 characters".into(),
            ));
        }
        let clean_email = email
            .map(|e| e.trim().to_string())
            .filter(|e| !e.is_empty());
        let id = Uuid::new_v4().simple().to_string();
        let password_hash = hash_password(password)?;
        let now = Utc::now();
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        conn.execute(
            "INSERT INTO users (id, username, email, password_hash, role, disabled, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, 0, ?6)",
            params![
                id,
                clean_user,
                clean_email,
                password_hash,
                role.as_str(),
                now.to_rfc3339()
            ],
        )
        .map_err(|e| StorageError::InvalidData(format!("create user failed: {e}")))?;

        Ok(UserAccount {
            id,
            username: clean_user.to_string(),
            email: clean_email,
            role,
            disabled: false,
            tokens_used: 0,
            today_tokens_used: 0,
            created_at: now,
        })
    }

    pub fn authenticate_user(
        &self,
        username_or_email: &str,
        password: &str,
    ) -> Result<UserAccount, StorageError> {
        let identifier = username_or_email.trim();
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let row: Option<(String, String, Option<String>, String, String, i64, i64, String)> = conn
            .query_row(
                "SELECT id, username, email, password_hash, role, disabled, tokens_used, created_at
                 FROM users WHERE username = ?1 OR (email IS NOT NULL AND lower(email) = lower(?1))",
                [identifier],
                |r| {
                    Ok((
                        r.get(0)?,
                        r.get(1)?,
                        r.get(2)?,
                        r.get(3)?,
                        r.get(4)?,
                        r.get(5)?,
                        r.get(6)?,
                        r.get(7)?,
                    ))
                },
            )
            .optional()?;

        let Some((id, uname, email, p_hash, role_str, disabled_i, tokens_used, created_str)) = row
        else {
            return Err(StorageError::NotFound("invalid username or password".into()));
        };
        if disabled_i != 0 {
            return Err(StorageError::InvalidData("user account is disabled".into()));
        }
        if !verify_password(password, &p_hash) {
            return Err(StorageError::NotFound("invalid username or password".into()));
        }
        let today = today_key();
        let today_tokens_used: i64 = conn
            .query_row(
                "SELECT COALESCE((SELECT tokens FROM user_daily_tokens WHERE user_id = ?1 AND day = ?2), 0)",
                params![id, today],
                |r| r.get(0),
            )
            .unwrap_or(0);
        Ok(UserAccount {
            id,
            username: uname,
            email,
            role: UserRole::from_str_lossy(&role_str),
            disabled: false,
            tokens_used,
            today_tokens_used,
            created_at: parse_dt(&created_str),
        })
    }

    pub fn get_user(&self, user_id: &str) -> Result<UserAccount, StorageError> {
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let row: Option<(String, String, Option<String>, String, i64, i64, String)> = conn
            .query_row(
                "SELECT id, username, email, role, disabled, tokens_used, created_at FROM users WHERE id = ?1",
                [user_id],
                |r| {
                    Ok((
                        r.get(0)?,
                        r.get(1)?,
                        r.get(2)?,
                        r.get(3)?,
                        r.get(4)?,
                        r.get(5)?,
                        r.get(6)?,
                    ))
                },
            )
            .optional()?;
        let Some((id, username, email, role_str, disabled_i, tokens_used, created_str)) = row
        else {
            return Err(StorageError::NotFound(format!("user {user_id}")));
        };
        let today = today_key();
        let today_tokens_used: i64 = conn
            .query_row(
                "SELECT COALESCE((SELECT tokens FROM user_daily_tokens WHERE user_id = ?1 AND day = ?2), 0)",
                params![id, today],
                |r| r.get(0),
            )
            .unwrap_or(0);
        Ok(UserAccount {
            id,
            username,
            email,
            role: UserRole::from_str_lossy(&role_str),
            disabled: disabled_i != 0,
            tokens_used,
            today_tokens_used,
            created_at: parse_dt(&created_str),
        })
    }

    pub fn list_users(&self) -> Result<Vec<UserAccount>, StorageError> {
        let today = today_key();
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT u.id, u.username, u.email, u.role, u.disabled, u.tokens_used,
                    COALESCE(d.tokens, 0), u.created_at
             FROM users u
             LEFT JOIN user_daily_tokens d ON d.user_id = u.id AND d.day = ?1
             ORDER BY u.created_at ASC",
        )?;
        let rows = stmt.query_map([today], |r| {
            Ok(UserAccount {
                id: r.get(0)?,
                username: r.get(1)?,
                email: r.get(2)?,
                role: UserRole::from_str_lossy(&r.get::<_, String>(3)?),
                disabled: r.get::<_, i64>(4)? != 0,
                tokens_used: r.get(5)?,
                today_tokens_used: r.get(6)?,
                created_at: parse_dt(&r.get::<_, String>(7)?),
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn record_user_tokens(&self, user_id: &str, tokens: i64) -> Result<(), StorageError> {
        if tokens <= 0 {
            return Ok(());
        }
        let today = today_key();
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        conn.execute(
            "UPDATE users SET tokens_used = tokens_used + ?1 WHERE id = ?2",
            params![tokens, user_id],
        )?;
        conn.execute(
            "INSERT INTO user_daily_tokens (user_id, day, tokens)
             VALUES (?1, ?2, ?3)
             ON CONFLICT(user_id, day) DO UPDATE SET tokens = tokens + excluded.tokens",
            params![user_id, today, tokens],
        )?;
        Ok(())
    }

    pub fn get_user_daily_tokens(
        &self,
        user_id: &str,
    ) -> Result<Vec<DailyTokenUsage>, StorageError> {
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT day, tokens FROM user_daily_tokens WHERE user_id = ?1 ORDER BY day ASC",
        )?;
        let rows = stmt.query_map([user_id], |r| {
            Ok(DailyTokenUsage {
                day: r.get(0)?,
                tokens: r.get(1)?,
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn set_user_disabled(
        &self,
        user_id: &str,
        disabled: bool,
    ) -> Result<UserAccount, StorageError> {
        let user = self.get_user(user_id)?;
        if user.role == UserRole::Owner && disabled {
            return Err(StorageError::InvalidData(
                "owner account cannot be disabled".into(),
            ));
        }
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        conn.execute(
            "UPDATE users SET disabled = ?1 WHERE id = ?2",
            params![if disabled { 1 } else { 0 }, user_id],
        )?;
        if disabled {
            conn.execute(
                "UPDATE refresh_tokens SET revoked = 1 WHERE user_id = ?1",
                [user_id],
            )?;
        }
        drop(conn);
        self.get_user(user_id)
    }

    pub fn issue_refresh_token(
        &self,
        user_id: &str,
        device_id: Option<&str>,
    ) -> Result<String, StorageError> {
        let raw = format!("nxr_{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
        let token_hash = hash_token(&raw);
        let id = Uuid::new_v4().simple().to_string();
        let now = Utc::now();
        let expires_at = now + Duration::days(30);
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        conn.execute(
            "INSERT INTO refresh_tokens (id, user_id, token_hash, device_id, revoked, expires_at, created_at)
             VALUES (?1, ?2, ?3, ?4, 0, ?5, ?6)",
            params![
                id,
                user_id,
                token_hash,
                device_id,
                expires_at.to_rfc3339(),
                now.to_rfc3339()
            ],
        )?;
        Ok(raw)
    }

    pub fn rotate_refresh_token(
        &self,
        raw_token: &str,
    ) -> Result<(UserAccount, String), StorageError> {
        let token_hash = hash_token(raw_token);
        let (token_id, user_id, device_id, revoked, expires_str): (
            String,
            String,
            Option<String>,
            i64,
            String,
        ) = {
            let conn = self.conn.lock().expect("system sqlite mutex poisoned");
            conn.query_row(
                "SELECT id, user_id, device_id, revoked, expires_at
                 FROM refresh_tokens WHERE token_hash = ?1",
                [&token_hash],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
            )
            .optional()?
            .ok_or_else(|| StorageError::NotFound("invalid refresh token".into()))?
        };

        if revoked != 0 || parse_dt(&expires_str) < Utc::now() {
            return Err(StorageError::InvalidData("refresh token expired or revoked".into()));
        }

        let user = self.get_user(&user_id)?;
        if user.disabled {
            return Err(StorageError::InvalidData("user account is disabled".into()));
        }

        {
            let conn = self.conn.lock().expect("system sqlite mutex poisoned");
            conn.execute(
                "UPDATE refresh_tokens SET revoked = 1 WHERE id = ?1",
                [&token_id],
            )?;
        }

        let next = self.issue_refresh_token(&user.id, device_id.as_deref())?;
        Ok((user, next))
    }

    pub fn revoke_refresh_token(&self, raw_token: &str) -> Result<(), StorageError> {
        let token_hash = hash_token(raw_token);
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        conn.execute(
            "UPDATE refresh_tokens SET revoked = 1 WHERE token_hash = ?1",
            [&token_hash],
        )?;
        Ok(())
    }

    pub fn pair_device(
        &self,
        user_id: &str,
        device_name: &str,
        platform: &str,
    ) -> Result<PairedDevice, StorageError> {
        let id = Uuid::new_v4().simple().to_string();
        let now = Utc::now();
        let clean_name = if device_name.trim().is_empty() {
            "Local Client"
        } else {
            device_name.trim()
        };
        let clean_platform = if platform.trim().is_empty() {
            std::env::consts::OS
        } else {
            platform.trim()
        };
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        conn.execute(
            "INSERT INTO paired_devices (id, user_id, device_name, platform, revoked, last_seen_at, created_at)
             VALUES (?1, ?2, ?3, ?4, 0, ?5, ?5)",
            params![id, user_id, clean_name, clean_platform, now.to_rfc3339()],
        )?;
        Ok(PairedDevice {
            id,
            user_id: user_id.to_string(),
            device_name: clean_name.to_string(),
            platform: clean_platform.to_string(),
            revoked: false,
            last_seen_at: now,
            created_at: now,
        })
    }

    pub fn list_devices(&self, user_id: &str) -> Result<Vec<PairedDevice>, StorageError> {
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let mut stmt = conn.prepare(
            "SELECT id, user_id, device_name, platform, revoked, last_seen_at, created_at
             FROM paired_devices WHERE user_id = ?1 ORDER BY created_at DESC",
        )?;
        let rows = stmt.query_map([user_id], |r| {
            Ok(PairedDevice {
                id: r.get(0)?,
                user_id: r.get(1)?,
                device_name: r.get(2)?,
                platform: r.get(3)?,
                revoked: r.get::<_, i64>(4)? != 0,
                last_seen_at: parse_dt(&r.get::<_, String>(5)?),
                created_at: parse_dt(&r.get::<_, String>(6)?),
            })
        })?;
        let mut out = Vec::new();
        for r in rows {
            out.push(r?);
        }
        Ok(out)
    }

    pub fn revoke_device(&self, user_id: &str, device_id: &str) -> Result<(), StorageError> {
        let conn = self.conn.lock().expect("system sqlite mutex poisoned");
        let affected = conn.execute(
            "UPDATE paired_devices SET revoked = 1 WHERE id = ?1 AND user_id = ?2",
            params![device_id, user_id],
        )?;
        if affected == 0 {
            return Err(StorageError::NotFound(format!("device {device_id}")));
        }
        conn.execute(
            "UPDATE refresh_tokens SET revoked = 1 WHERE device_id = ?1 AND user_id = ?2",
            params![device_id, user_id],
        )?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn argon2_auth_and_refresh_rotation_work() {
        let sys = SystemStore::open_in_memory().unwrap();
        assert!(!sys.has_any_users().unwrap());
        let owner = sys.create_user("afsal", "secret123", UserRole::Owner).unwrap();
        assert!(sys.has_any_users().unwrap());
        assert_eq!(owner.role, UserRole::Owner);

        let authed = sys.authenticate_user("afsal", "secret123").unwrap();
        assert_eq!(authed.id, owner.id);
        assert!(sys.authenticate_user("afsal", "wrong").is_err());

        let rt1 = sys.issue_refresh_token(&owner.id, None).unwrap();
        let (u2, rt2) = sys.rotate_refresh_token(&rt1).unwrap();
        assert_eq!(u2.id, owner.id);
        // Re-using rotated token fails
        assert!(sys.rotate_refresh_token(&rt1).is_err());
        // Revoking rt2 invalidates it
        sys.revoke_refresh_token(&rt2).unwrap();
        assert!(sys.rotate_refresh_token(&rt2).is_err());
    }
}
