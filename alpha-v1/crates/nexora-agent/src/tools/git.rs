use std::path::Path;
use std::process::Command;

use nexora_core::{NexoraError, Result};

/// Workspace-scoped Git operations (`status`, `diff`, `log`, `commit`).
pub struct GitTool;

impl GitTool {
    pub fn status(workspace: &Path) -> Result<String> {
        run_git(workspace, &["status", "--short"])
    }

    pub fn diff(workspace: &Path) -> Result<String> {
        run_git(workspace, &["diff", "--stat"])
    }

    pub fn log(workspace: &Path, count: usize) -> Result<String> {
        run_git(workspace, &["log", &format!("-n{}", count.min(50)), "--oneline"])
    }

    pub fn commit(workspace: &Path, message: &str) -> Result<String> {
        run_git(workspace, &["commit", "-m", message])
    }
}

fn run_git(workspace: &Path, args: &[&str]) -> Result<String> {
    let out = Command::new("git")
        .args(args)
        .current_dir(workspace)
        .output()?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    if out.status.success() {
        Ok(if stdout.is_empty() { stderr } else { stdout })
    } else {
        Err(NexoraError::Llm(format!("git failed: {stderr}")))
    }
}
