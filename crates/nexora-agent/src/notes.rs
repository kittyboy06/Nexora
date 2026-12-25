use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, Result};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NoteEntry {
    pub id: String,
    pub title: String,
    pub body_md: String,
    pub tags: String,
    pub pinned: bool,
    pub updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CalendarEvent {
    pub id: String,
    pub title: String,
    pub due_epoch: i64,
    pub completed: bool,
    pub rrule: Option<String>,
    pub source: String,
    pub created_at: String,
}

#[derive(Clone)]
pub struct NotesStore {
    db: Database,
}

impl NotesStore {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn create_note(&self, title: &str, body_md: &str, tags: &str) -> Result<NoteEntry> {
        let id = Uuid::new_v4().to_string();
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO notes (id, title, body_md, tags) VALUES (?1, ?2, ?3, ?4)",
                params![id, title, body_md, tags],
            )?;
            let mut stmt = conn.prepare(
                "SELECT id, title, body_md, tags, pinned, updated_at FROM notes WHERE id = ?1",
            )?;
            Ok(stmt.query_row(params![id], |row| {
                Ok(NoteEntry {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    body_md: row.get(2)?,
                    tags: row.get(3)?,
                    pinned: row.get::<_, i64>(4)? != 0,
                    updated_at: row.get(5)?,
                })
            })?)
        })
    }

    pub fn list_notes(&self) -> Result<Vec<NoteEntry>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, title, body_md, tags, pinned, updated_at
                 FROM notes
                 ORDER BY pinned DESC, updated_at DESC",
            )?;
            let rows = stmt.query_map([], |row| {
                Ok(NoteEntry {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    body_md: row.get(2)?,
                    tags: row.get(3)?,
                    pinned: row.get::<_, i64>(4)? != 0,
                    updated_at: row.get(5)?,
                })
            })?;
            let mut out = Vec::new();
            for r in rows {
                out.push(r?);
            }
            Ok(out)
        })
    }

    pub fn search_notes(&self, query: &str, limit: usize) -> Result<Vec<NoteEntry>> {
        let pattern = format!("%{}%", query.trim().replace('%', "\\%"));
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, title, body_md, tags, pinned, updated_at
                 FROM notes
                 WHERE title LIKE ?1 ESCAPE '\\' OR body_md LIKE ?1 ESCAPE '\\' OR tags LIKE ?1 ESCAPE '\\'
                 ORDER BY updated_at DESC
                 LIMIT ?2",
            )?;
            let rows = stmt.query_map(params![pattern, limit as i64], |row| {
                Ok(NoteEntry {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    body_md: row.get(2)?,
                    tags: row.get(3)?,
                    pinned: row.get::<_, i64>(4)? != 0,
                    updated_at: row.get(5)?,
                })
            })?;
            let mut out = Vec::new();
            for r in rows {
                out.push(r?);
            }
            Ok(out)
        })
    }

    pub fn delete_note(&self, id: &str) -> Result<bool> {
        self.db.with_conn(|conn| {
            let n = conn.execute("DELETE FROM notes WHERE id = ?1", params![id])?;
            Ok(n > 0)
        })
    }

    pub fn add_event(&self, title: &str, due_epoch: i64, rrule: Option<&str>) -> Result<CalendarEvent> {
        let id = Uuid::new_v4().to_string();
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO calendar_events (id, title, due_epoch, rrule) VALUES (?1, ?2, ?3, ?4)",
                params![id, title, due_epoch, rrule],
            )?;
            let mut stmt = conn.prepare(
                "SELECT id, title, due_epoch, completed, rrule, source, created_at FROM calendar_events WHERE id = ?1",
            )?;
            Ok(stmt.query_row(params![id], |row| {
                Ok(CalendarEvent {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    due_epoch: row.get(2)?,
                    completed: row.get::<_, i64>(3)? != 0,
                    rrule: row.get(4)?,
                    source: row.get(5)?,
                    created_at: row.get(6)?,
                })
            })?)
        })
    }

    pub fn list_events(&self) -> Result<Vec<CalendarEvent>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, title, due_epoch, completed, rrule, source, created_at
                 FROM calendar_events
                 ORDER BY completed ASC, due_epoch ASC",
            )?;
            let rows = stmt.query_map([], |row| {
                Ok(CalendarEvent {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    due_epoch: row.get(2)?,
                    completed: row.get::<_, i64>(3)? != 0,
                    rrule: row.get(4)?,
                    source: row.get(5)?,
                    created_at: row.get(6)?,
                })
            })?;
            let mut out = Vec::new();
            for r in rows {
                out.push(r?);
            }
            Ok(out)
        })
    }

    pub fn toggle_event_completed(&self, id: &str) -> Result<bool> {
        self.db.with_conn(|conn| {
            let n = conn.execute(
                "UPDATE calendar_events SET completed = CASE WHEN completed = 0 THEN 1 ELSE 0 END WHERE id = ?1",
                params![id],
            )?;
            Ok(n > 0)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn crud_notes_and_calendar_events() {
        let db = Database::open_in_memory().unwrap();
        let store = NotesStore::new(db);

        let note = store.create_note("Arch", "Use Rust + Tauri v2", "rust,arch").unwrap();
        assert_eq!(store.search_notes("Tauri", 5).unwrap().len(), 1);
        assert!(store.delete_note(&note.id).unwrap());

        let ev = store.add_event("Release v2.1", 1_800_000_000, None).unwrap();
        assert_eq!(store.list_events().unwrap().len(), 1);
        assert!(store.toggle_event_completed(&ev.id).unwrap());
        assert!(store.list_events().unwrap()[0].completed);
    }
}
