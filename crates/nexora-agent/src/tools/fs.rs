use std::path::{Component, Path, PathBuf};

use nexora_core::{NexoraError, Result};

/// Workspace-jailed filesystem tool.
/// All paths are canonicalized and verified to remain inside `workspace_root`.
#[derive(Debug, Clone)]
pub struct FilesystemTool {
    workspace_root: PathBuf,
}

impl FilesystemTool {
    pub fn new(workspace_root: impl AsRef<Path>) -> Result<Self> {
        std::fs::create_dir_all(workspace_root.as_ref())?;
        let canonical = std::fs::canonicalize(workspace_root.as_ref())?;
        Ok(Self {
            workspace_root: canonical,
        })
    }

    pub fn workspace_root(&self) -> &Path {
        &self.workspace_root
    }

    /// Resolve `relative_path` strictly inside `workspace_root`, rejecting `..` and symlink escapes.
    pub fn resolve_jailed_path(&self, candidate: &Path) -> Result<PathBuf> {
        if candidate.is_absolute() {
            let canonical = canonicalize_with_missing_leaf(candidate)?;
            if !canonical.starts_with(&self.workspace_root) {
                return Err(NexoraError::PermissionDenied {
                    os_setting: "Workspace Jail".into(),
                    instructions: format!(
                        "Path '{}' is outside workspace '{}'",
                        candidate.display(),
                        self.workspace_root.display()
                    ),
                });
            }
            return Ok(canonical);
        }

        // Reject explicit parent-dir components before joining.
        for comp in candidate.components() {
            if matches!(comp, Component::ParentDir) {
                return Err(NexoraError::PermissionDenied {
                    os_setting: "Workspace Jail".into(),
                    instructions: "Parent directory traversal ('..') is not allowed".into(),
                });
            }
        }

        let joined = self.workspace_root.join(candidate);
        let canonical = canonicalize_with_missing_leaf(&joined)?;
        if !canonical.starts_with(&self.workspace_root) {
            return Err(NexoraError::PermissionDenied {
                os_setting: "Workspace Jail".into(),
                instructions: format!(
                    "Resolved path '{}' escapes workspace '{}'",
                    canonical.display(),
                    self.workspace_root.display()
                ),
            });
        }
        Ok(canonical)
    }

    pub fn read_file(&self, path: &Path) -> Result<String> {
        let jailed = self.resolve_jailed_path(path)?;
        Ok(std::fs::read_to_string(jailed)?)
    }

    pub fn write_file(&self, path: &Path, content: &str) -> Result<PathBuf> {
        let jailed = self.resolve_jailed_path(path)?;
        if let Some(parent) = jailed.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::write(&jailed, content)?;
        Ok(jailed)
    }

    pub fn list_dir(&self, path: &Path) -> Result<Vec<String>> {
        let jailed = self.resolve_jailed_path(path)?;
        let mut entries = Vec::new();
        for entry in std::fs::read_dir(jailed)? {
            let entry = entry?;
            let name = entry.file_name().to_string_lossy().to_string();
            entries.push(name);
        }
        entries.sort();
        Ok(entries)
    }

    pub fn edit_file(&self, path: &Path, find: &str, replace: &str) -> Result<String> {
        let content = self.read_file(path)?;
        if !content.contains(find) {
            return Err(NexoraError::Config(format!(
                "Target text not found in {}",
                path.display()
            )));
        }
        let updated = content.replacen(find, replace, 1);
        self.write_file(path, &updated)?;
        Ok(format!("Edited {}", path.display()))
    }

    pub fn delete_file(&self, path: &Path) -> Result<String> {
        let jailed = self.resolve_jailed_path(path)?;
        if jailed.is_dir() {
            std::fs::remove_dir_all(&jailed)?;
        } else if jailed.exists() {
            std::fs::remove_file(&jailed)?;
        }
        Ok(format!("Deleted {}", path.display()))
    }

    pub fn copy_file(&self, src: &Path, dst: &Path) -> Result<String> {
        let jailed_src = self.resolve_jailed_path(src)?;
        let jailed_dst = self.resolve_jailed_path(dst)?;
        if let Some(parent) = jailed_dst.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::copy(&jailed_src, &jailed_dst)?;
        Ok(format!("Copied {} -> {}", src.display(), dst.display()))
    }

    pub fn move_file(&self, src: &Path, dst: &Path) -> Result<String> {
        let jailed_src = self.resolve_jailed_path(src)?;
        let jailed_dst = self.resolve_jailed_path(dst)?;
        if let Some(parent) = jailed_dst.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::rename(&jailed_src, &jailed_dst)?;
        Ok(format!("Moved {} -> {}", src.display(), dst.display()))
    }

    pub fn search_files(&self, query: &str, max_hits: usize) -> Result<Vec<String>> {
        let needle = query.to_ascii_lowercase();
        let mut hits = Vec::new();
        self.search_recursive(&self.workspace_root, &needle, max_hits, &mut hits)?;
        Ok(hits)
    }

    fn search_recursive(
        &self,
        dir: &Path,
        needle: &str,
        max_hits: usize,
        hits: &mut Vec<String>,
    ) -> Result<()> {
        if hits.len() >= max_hits {
            return Ok(());
        }
        for entry in std::fs::read_dir(dir)? {
            let entry = entry?;
            let path = entry.path();
            if path.is_dir() {
                self.search_recursive(&path, needle, max_hits, hits)?;
            } else if let Ok(text) = std::fs::read_to_string(&path)
                && text.to_ascii_lowercase().contains(needle)
            {
                hits.push(
                    path.strip_prefix(&self.workspace_root)
                        .unwrap_or(&path)
                        .display()
                        .to_string(),
                );
                if hits.len() >= max_hits {
                    break;
                }
            }
        }
        Ok(())
    }

    pub fn compress_zip(&self, src_files: &[&Path], archive_path: &Path) -> Result<String> {
        use std::io::Write;
        let jailed_out = self.resolve_jailed_path(archive_path)?;
        if let Some(parent) = jailed_out.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let file = std::fs::File::create(&jailed_out)?;
        let mut zip = zip::ZipWriter::new(file);
        let options = zip::write::SimpleFileOptions::default()
            .compression_method(zip::CompressionMethod::Deflated);

        for src in src_files {
            let jailed_src = self.resolve_jailed_path(src)?;
            if jailed_src.is_file() {
                let name = jailed_src
                    .strip_prefix(&self.workspace_root)
                    .unwrap_or(&jailed_src)
                    .to_string_lossy()
                    .replace('\\', "/");
                zip.start_file(name, options)
                    .map_err(|e| NexoraError::Llm(format!("ZIP start_file error: {e}")))?;
                let bytes = std::fs::read(&jailed_src)?;
                zip.write_all(&bytes)?;
            }
        }
        zip.finish()
            .map_err(|e| NexoraError::Llm(format!("ZIP finish error: {e}")))?;
        Ok(format!("Created archive {}", archive_path.display()))
    }

    pub fn extract_zip(&self, archive_path: &Path, dest_dir: &Path) -> Result<String> {
        let jailed_arc = self.resolve_jailed_path(archive_path)?;
        let jailed_dst = self.resolve_jailed_path(dest_dir)?;
        std::fs::create_dir_all(&jailed_dst)?;
        let file = std::fs::File::open(&jailed_arc)?;
        let mut archive = zip::ZipArchive::new(file)
            .map_err(|e| NexoraError::Llm(format!("Invalid ZIP archive: {e}")))?;

        for i in 0..archive.len() {
            let mut entry = archive
                .by_index(i)
                .map_err(|e| NexoraError::Llm(format!("ZIP entry error: {e}")))?;
            let Some(rel) = entry.enclosed_name() else {
                continue;
            };
            let out_path = jailed_dst.join(rel);
            if entry.is_dir() {
                std::fs::create_dir_all(&out_path)?;
            } else {
                if let Some(parent) = out_path.parent() {
                    std::fs::create_dir_all(parent)?;
                }
                let mut out_file = std::fs::File::create(&out_path)?;
                std::io::copy(&mut entry, &mut out_file)?;
            }
        }
        Ok(format!("Extracted {} into {}", archive_path.display(), dest_dir.display()))
    }

    /// Extract plain text from PDF, DOCX/XLSX (XML inside ZIP), or UTF-8 files.
    pub fn read_document(&self, path: &Path) -> Result<String> {
        let jailed = self.resolve_jailed_path(path)?;
        let ext = jailed
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();

        match ext.as_str() {
            "pdf" => {
                let doc = lopdf::Document::load(&jailed)
                    .map_err(|e| NexoraError::Llm(format!("PDF load error: {e}")))?;
                let pages: Vec<u32> = doc.get_pages().keys().copied().collect();
                doc.extract_text(&pages)
                    .map_err(|e| NexoraError::Llm(format!("PDF extract error: {e}")))
            }
            "docx" | "xlsx" => extract_office_xml_text(&jailed),
            _ => Ok(std::fs::read_to_string(&jailed)?),
        }
    }
}

fn extract_office_xml_text(path: &Path) -> Result<String> {
    let file = std::fs::File::open(path)?;
    let mut archive = zip::ZipArchive::new(file)
        .map_err(|e| NexoraError::Llm(format!("Office archive error: {e}")))?;
    let mut out = String::new();
    for i in 0..archive.len() {
        let mut entry = archive
            .by_index(i)
            .map_err(|e| NexoraError::Llm(format!("Office entry error: {e}")))?;
        let name = entry.name().to_string();
        if name.ends_with(".xml") && (name.contains("document") || name.contains("sharedStrings") || name.contains("sheet")) {
            let mut xml = String::new();
            std::io::Read::read_to_string(&mut entry, &mut xml)?;
            let mut in_tag = false;
            for ch in xml.chars() {
                match ch {
                    '<' => in_tag = true,
                    '>' => {
                        in_tag = false;
                        out.push(' ');
                    }
                    _ if !in_tag => out.push(ch),
                    _ => {}
                }
            }
            out.push('\n');
        }
    }
    Ok(out.split_whitespace().collect::<Vec<_>>().join(" "))
}

fn canonicalize_with_missing_leaf(path: &Path) -> Result<PathBuf> {
    if path.exists() {
        return Ok(std::fs::canonicalize(path)?);
    }
    let parent = path.parent().ok_or_else(|| {
        NexoraError::Config(format!("Invalid path without parent: {}", path.display()))
    })?;
    let file_name = path.file_name().ok_or_else(|| {
        NexoraError::Config(format!("Invalid path without filename: {}", path.display()))
    })?;

    // Walk up until an existing ancestor is found, canonicalize it, and re-append remaining segments.
    let mut missing_segments = vec![file_name.to_os_string()];
    let mut cursor = parent;
    while !cursor.exists() {
        let name = cursor.file_name().ok_or_else(|| {
            NexoraError::Config(format!("Path ancestor does not exist: {}", cursor.display()))
        })?;
        missing_segments.push(name.to_os_string());
        cursor = cursor.parent().ok_or_else(|| {
            NexoraError::Config(format!("Invalid ancestor for path: {}", path.display()))
        })?;
    }

    let mut base = std::fs::canonicalize(cursor)?;
    for seg in missing_segments.into_iter().rev() {
        base.push(seg);
    }
    Ok(base)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn jails_reads_writes_and_blocks_traversal() {
        let root = std::env::temp_dir().join(format!("nexora_fs_jail_{}", uuid::Uuid::new_v4()));
        let fs_tool = FilesystemTool::new(&root).unwrap();

        fs_tool.write_file(Path::new("notes/hello.txt"), "world").unwrap();
        assert_eq!(fs_tool.read_file(Path::new("notes/hello.txt")).unwrap(), "world");

        let err = fs_tool.resolve_jailed_path(Path::new("../escape.txt")).unwrap_err();
        assert!(matches!(err, NexoraError::PermissionDenied { .. }));

        let outside = std::env::temp_dir().join("outside.txt");
        let err_abs = fs_tool.resolve_jailed_path(&outside).unwrap_err();
        assert!(matches!(err_abs, NexoraError::PermissionDenied { .. }));

        let _ = std::fs::remove_dir_all(&root);
    }
}
