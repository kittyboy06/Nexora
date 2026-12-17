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
