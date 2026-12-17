use std::collections::HashMap;
use std::path::{Path, PathBuf};

use rusqlite::params;
use serde::{Deserialize, Serialize};

use nexora_core::{Database, NexoraError, Result};

/// Parsed markdown skill definition.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SkillMetadata {
    pub name: String,
    pub description: String,
    pub path: PathBuf,
    pub instructions: String,
    pub enabled: bool,
}

/// Discovers, imports, persists enable/disable state, and formats markdown skills (`<skill>/SKILL.md`).
pub struct SkillManager {
    skills_dir: PathBuf,
}

impl SkillManager {
    pub fn new(skills_dir: impl AsRef<Path>) -> Self {
        Self {
            skills_dir: skills_dir.as_ref().to_path_buf(),
        }
    }

    /// Scan `skills_dir` for `<name>/SKILL.md` files and parse their frontmatter.
    pub fn list_skills(&self) -> Result<Vec<SkillMetadata>> {
        let mut out = Vec::new();
        if !self.skills_dir.exists() {
            return Ok(out);
        }

        for entry in std::fs::read_dir(&self.skills_dir)? {
            let entry = entry?;
            let skill_file = entry.path().join("SKILL.md");
            if skill_file.is_file() {
                let raw = std::fs::read_to_string(&skill_file)?;
                if let Some(parsed) = parse_skill_markdown(&raw, &skill_file) {
                    out.push(parsed);
                }
            }
        }
        out.sort_by_key(|s| s.name.to_lowercase());
        Ok(out)
    }

    /// List skills merged with persisted `skills_state` enable/disable flags.
    pub fn list_with_state(&self, db: &Database) -> Result<Vec<SkillMetadata>> {
        let mut skills = self.list_skills()?;
        let states = db.with_conn(|conn| {
            let mut stmt = conn.prepare("SELECT name, enabled FROM skills_state")?;
            let rows = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)? != 0)))?;
            let mut map = HashMap::new();
            for r in rows {
                let (k, v) = r?;
                map.insert(k, v);
            }
            Ok(map)
        })?;

        for skill in &mut skills {
            if let Some(&enabled) = states.get(&skill.name) {
                skill.enabled = enabled;
            }
        }
        Ok(skills)
    }

    /// Persist enabled/disabled state for a skill in `skills_state`.
    pub fn set_enabled(&self, db: &Database, name: &str, enabled: bool) -> Result<()> {
        let source_path = self.skills_dir.join(name).display().to_string();
        db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO skills_state (name, enabled, source_path)
                 VALUES (?1, ?2, ?3)
                 ON CONFLICT(name) DO UPDATE SET enabled = excluded.enabled",
                params![name, i64::from(enabled), source_path],
            )?;
            Ok(())
        })
    }

    /// Validate and import a local skill directory containing `SKILL.md` into `skills_dir`.
    pub fn import_skill_dir(&self, source_dir: &Path) -> Result<SkillMetadata> {
        let skill_file = source_dir.join("SKILL.md");
        if !skill_file.is_file() {
            return Err(NexoraError::Config(format!(
                "No SKILL.md found in {}",
                source_dir.display()
            )));
        }
        let raw = std::fs::read_to_string(&skill_file)?;
        let parsed = parse_skill_markdown(&raw, &skill_file).ok_or_else(|| {
            NexoraError::Config("Invalid SKILL.md frontmatter (missing name)".into())
        })?;

        let folder_name = parsed
            .name
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '-' })
            .collect::<String>();
        let dest_dir = self.skills_dir.join(folder_name);
        std::fs::create_dir_all(&dest_dir)?;
        std::fs::copy(&skill_file, dest_dir.join("SKILL.md"))?;

        Ok(SkillMetadata {
            path: dest_dir.join("SKILL.md"),
            ..parsed
        })
    }

    /// Delete a skill directory and its persisted state.
    pub fn delete_skill(&self, db: &Database, name: &str) -> Result<()> {
        if let Some(skill) = self.list_skills()?.into_iter().find(|s| s.name == name)
            && let Some(dir) = skill.path.parent()
            && dir.starts_with(&self.skills_dir)
        {
            let _ = std::fs::remove_dir_all(dir);
        }
        db.with_conn(|conn| {
            conn.execute("DELETE FROM skills_state WHERE name = ?1", params![name])?;
            Ok(())
        })
    }

    /// Render active skills into an XML prompt block for system-prompt injection.
    pub fn render_xml_prompt(skills: &[SkillMetadata]) -> String {
        let mut xml = String::from("<available_skills>\n");
        for s in skills.iter().filter(|s| s.enabled) {
            xml.push_str(&format!(
                "  <skill name=\"{}\" description=\"{}\" />\n",
                escape_xml(&s.name),
                escape_xml(&s.description)
            ));
        }
        xml.push_str("</available_skills>");
        xml
    }
}

fn parse_skill_markdown(raw: &str, path: &Path) -> Option<SkillMetadata> {
    let trimmed = raw.trim_start();
    if !trimmed.starts_with("---") {
        return None;
    }
    let after_open = &trimmed[3..];
    let end_idx = after_open.find("\n---")?;
    let frontmatter = &after_open[..end_idx];
    let instructions = after_open[end_idx + 4..].trim().to_string();

    let mut name = String::new();
    let mut description = String::new();
    for line in frontmatter.lines() {
        if let Some(v) = line.strip_prefix("name:") {
            name = v.trim().trim_matches('"').to_string();
        } else if let Some(v) = line.strip_prefix("description:") {
            description = v.trim().trim_matches('"').to_string();
        }
    }

    if name.is_empty() {
        return None;
    }

    Some(SkillMetadata {
        name,
        description,
        path: path.to_path_buf(),
        instructions,
        enabled: true,
    })
}

fn escape_xml(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('"', "&quot;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_skill_frontmatter_and_renders_xml() {
        let dir = std::env::temp_dir().join(format!("nexora_skills_{}", uuid::Uuid::new_v4()));
        let skill_dir = dir.join("rust-review");
        std::fs::create_dir_all(&skill_dir).unwrap();
        std::fs::write(
            skill_dir.join("SKILL.md"),
            "---\nname: rust-review\ndescription: \"Review Rust code\"\n---\nCheck clippy.\n",
        )
        .unwrap();

        let mgr = SkillManager::new(&dir);
        let skills = mgr.list_skills().unwrap();
        assert_eq!(skills.len(), 1);
        assert_eq!(skills[0].name, "rust-review");
        assert!(SkillManager::render_xml_prompt(&skills).contains("rust-review"));

        let db = Database::open_in_memory().unwrap();
        mgr.set_enabled(&db, "rust-review", false).unwrap();
        let with_state = mgr.list_with_state(&db).unwrap();
        assert!(!with_state[0].enabled);

        let _ = std::fs::remove_dir_all(&dir);
    }
}
