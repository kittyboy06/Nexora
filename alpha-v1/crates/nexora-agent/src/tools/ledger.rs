use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, Result, RiskTier, scrub_secrets};

/// Audit record for a governed tool execution.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ToolLedgerEntry {
    pub id: String,
    pub tool_name: String,
    pub category: String,
    pub tier: String,
    pub approved: bool,
    pub success: bool,
    pub duration_ms: i64,
    pub summary: String,
    pub created_at: String,
}

/// Input record for [`ToolExecutionLedger::record`].
pub struct NewLedgerRecord<'a> {
    pub tool_name: &'a str,
    pub category: &'a str,
    pub tier: RiskTier,
    pub approved: bool,
    pub success: bool,
    pub duration_ms: i64,
    pub summary: &'a str,
}

/// Persistent SQLite audit ledger for all tool invocations.
#[derive(Clone)]
pub struct ToolExecutionLedger {
    db: Database,
}

impl ToolExecutionLedger {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn record(&self, rec: NewLedgerRecord<'_>) -> Result<()> {
        let id = Uuid::new_v4().to_string();
        let tier_str = format!("{:?}", rec.tier);
        let clean_summary = scrub_secrets(rec.summary);
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO tool_ledger (id, tool_name, category, tier, approved, success, duration_ms, summary)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
                params![
                    id,
                    rec.tool_name,
                    rec.category,
                    tier_str,
                    i64::from(rec.approved),
                    i64::from(rec.success),
                    rec.duration_ms,
                    clean_summary
                ],
            )?;
            Ok(())
        })
    }

    pub fn list_recent(&self, limit: usize) -> Result<Vec<ToolLedgerEntry>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, tool_name, category, tier, approved, success, duration_ms, summary, created_at
                 FROM tool_ledger
                 ORDER BY rowid DESC
                 LIMIT ?1",
            )?;
            let rows = stmt.query_map(params![limit as i64], |row| {
                Ok(ToolLedgerEntry {
                    id: row.get(0)?,
                    tool_name: row.get(1)?,
                    category: row.get(2)?,
                    tier: row.get(3)?,
                    approved: row.get::<_, i64>(4)? != 0,
                    success: row.get::<_, i64>(5)? != 0,
                    duration_ms: row.get(6)?,
                    summary: row.get(7)?,
                    created_at: row.get(8)?,
                })
            })?;
            let mut out = Vec::new();
            for r in rows {
                out.push(r?);
            }
            Ok(out)
        })
    }
}
