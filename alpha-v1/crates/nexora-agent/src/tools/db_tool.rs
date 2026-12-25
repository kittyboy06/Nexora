use rusqlite::Connection;
use serde_json::{Map, Value};

use nexora_core::{NexoraError, Result};

/// Workspace-jailed SQLite query tool (read-only `SELECT` / `PRAGMA` by default).
pub struct DatabaseTool;

impl DatabaseTool {
    pub fn query_readonly(db_path: &std::path::Path, sql: &str, limit: usize) -> Result<String> {
        let trimmed = sql.trim();
        let upper = trimmed.to_ascii_uppercase();
        if !(upper.starts_with("SELECT") || upper.starts_with("PRAGMA") || upper.starts_with("WITH")) {
            return Err(NexoraError::PermissionDenied {
                os_setting: "DatabaseTool ReadOnly".into(),
                instructions: "Only SELECT, WITH, and PRAGMA statements are allowed in read-only mode.".into(),
            });
        }

        let conn = Connection::open(db_path)?;
        let mut stmt = conn.prepare(trimmed)?;
        let col_names: Vec<String> = stmt.column_names().iter().map(|s| s.to_string()).collect();
        let mut rows = stmt.query([])?;
        let mut results = Vec::new();

        while let Some(row) = rows.next()? {
            if results.len() >= limit.min(200) {
                break;
            }
            let mut obj = Map::new();
            for (idx, name) in col_names.iter().enumerate() {
                let val = match row.get_ref(idx)? {
                    rusqlite::types::ValueRef::Null => Value::Null,
                    rusqlite::types::ValueRef::Integer(i) => Value::from(i),
                    rusqlite::types::ValueRef::Real(f) => Value::from(f),
                    rusqlite::types::ValueRef::Text(t) => {
                        Value::from(String::from_utf8_lossy(t).to_string())
                    }
                    rusqlite::types::ValueRef::Blob(b) => Value::from(format!("<blob {}B>", b.len())),
                };
                obj.insert(name.clone(), val);
            }
            results.push(Value::Object(obj));
        }

        Ok(serde_json::to_string_pretty(&results)?)
    }
}
