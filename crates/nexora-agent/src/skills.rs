use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use nexora_core::Result;

/// Parsed markdown skill definition.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SkillMetadata {
    pub name: String,
    pub description: String,
    pub path: PathBuf,
    pub instructions: String,
}

/// Discovers and formats markdown skills (`<skill>/SKILL.md`).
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

    /// Render skills into an XML prompt block for system-prompt injection.
    pub fn render_xml_prompt(skills: &[SkillMetadata]) -> String {
        let mut xml = String::from("<available_skills>\n");
        for s in skills {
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

        let _ = std::fs::remove_dir_all(&dir);
    }
}
