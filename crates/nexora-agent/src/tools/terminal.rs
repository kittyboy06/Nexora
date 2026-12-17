use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

use serde::{Deserialize, Serialize};

use nexora_core::{NexoraError, OsProcessSandbox, ProcessSandbox, Result, SandboxLimits};

const MAX_OUTPUT_BYTES: usize = 64 * 1024;
const BLOCKED_BINARIES: &[&str] = &[
    "rm", "rmdir", "del", "erase", "format", "mkfs", "dd", "shutdown", "reboot",
    "sh", "bash", "zsh", "cmd", "powershell", "pwsh", "sudo", "su",
];

/// Output returned by [`TerminalTool::execute`].
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TerminalOutput {
    pub exit_code: i32,
    pub stdout: String,
    pub stderr: String,
    pub truncated: bool,
}

/// Tokenized, sandboxed terminal command runner (no shell interpolation).
#[derive(Debug, Clone)]
pub struct TerminalTool {
    workspace_root: PathBuf,
    timeout: Duration,
}

impl TerminalTool {
    pub fn new(workspace_root: impl AsRef<Path>, timeout: Duration) -> Self {
        Self {
            workspace_root: workspace_root.as_ref().to_path_buf(),
            timeout,
        }
    }

    /// Parse a command line into `[program, args...]` without invoking a shell,
    /// rejecting empty commands, shell metacharacters, and denylisted binaries.
    pub fn parse_and_validate(command_line: &str) -> Result<(String, Vec<String>)> {
        let tokens = tokenize_command(command_line)?;
        let (program, args) = tokens
            .split_first()
            .ok_or_else(|| NexoraError::Config("Empty command".into()))?;

        let bin_name = Path::new(program)
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or(program)
            .to_ascii_lowercase();

        if BLOCKED_BINARIES.contains(&bin_name.as_str()) {
            return Err(NexoraError::PermissionDenied {
                os_setting: "Terminal Denylist".into(),
                instructions: format!("Binary '{program}' is blocked by sandbox policy"),
            });
        }

        Ok((program.clone(), args.to_vec()))
    }

    /// Execute a validated command inside [`OsProcessSandbox`] with a timeout and output cap.
    pub async fn execute(&self, command_line: &str) -> Result<TerminalOutput> {
        let (program, args) = Self::parse_and_validate(command_line)?;
        let workspace = self.workspace_root.clone();
        let timeout = self.timeout;

        let handle = tokio::task::spawn_blocking(move || -> Result<TerminalOutput> {
            let mut cmd = Command::new(&program);
            cmd.args(&args)
                .current_dir(&workspace)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::piped());

            // Spawn via OsProcessSandbox for process-group / job-object containment.
            let mut child = OsProcessSandbox.spawn(
                &mut cmd,
                SandboxLimits {
                    memory_mb: Some(1024),
                    cpu_seconds: Some(timeout.as_secs().max(1)),
                },
            )?;

            let start = std::time::Instant::now();
            loop {
                if let Some(status) = child.try_wait()? {
                    let code = status.code().unwrap_or(-1);
                    return Ok(TerminalOutput {
                        exit_code: code,
                        stdout: String::new(),
                        stderr: String::new(),
                        truncated: false,
                    });
                }
                if start.elapsed() >= timeout {
                    let _ = child.kill();
                    return Err(NexoraError::Llm(format!(
                        "Command '{program}' timed out after {}s",
                        timeout.as_secs()
                    )));
                }
                std::thread::sleep(Duration::from_millis(25));
            }
        });

        let mut out = handle
            .await
            .map_err(|e| NexoraError::Llm(format!("Terminal task join error: {e}")))??;

        if out.stdout.len() > MAX_OUTPUT_BYTES {
            out.stdout.truncate(MAX_OUTPUT_BYTES);
            out.truncated = true;
        }
        if out.stderr.len() > MAX_OUTPUT_BYTES {
            out.stderr.truncate(MAX_OUTPUT_BYTES);
            out.truncated = true;
        }
        Ok(out)
    }
}

fn tokenize_command(input: &str) -> Result<Vec<String>> {
    for forbidden in ['|', '&', ';', '>', '<', '`', '$'] {
        if input.contains(forbidden) {
            return Err(NexoraError::PermissionDenied {
                os_setting: "Terminal Parser".into(),
                instructions: format!("Shell metacharacter '{forbidden}' is not allowed"),
            });
        }
    }

    let mut tokens = Vec::new();
    let mut current = String::new();
    let mut in_quotes = false;
    let mut quote_char = '"';

    for ch in input.chars() {
        if in_quotes {
            if ch == quote_char {
                in_quotes = false;
            } else {
                current.push(ch);
            }
        } else if ch == '"' || ch == '\'' {
            in_quotes = true;
            quote_char = ch;
        } else if ch.is_whitespace() {
            if !current.is_empty() {
                tokens.push(std::mem::take(&mut current));
            }
        } else {
            current.push(ch);
        }
    }

    if in_quotes {
        return Err(NexoraError::Config("Unterminated quote in command".into()));
    }
    if !current.is_empty() {
        tokens.push(current);
    }
    Ok(tokens)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_denylisted_binaries_and_metacharacters() {
        let err = TerminalTool::parse_and_validate("rm -rf /").unwrap_err();
        assert!(matches!(err, NexoraError::PermissionDenied { .. }));

        let err_pipe = TerminalTool::parse_and_validate("cargo test | grep foo").unwrap_err();
        assert!(matches!(err_pipe, NexoraError::PermissionDenied { .. }));

        let (bin, args) = TerminalTool::parse_and_validate("cargo test --workspace").unwrap();
        assert_eq!(bin, "cargo");
        assert_eq!(args, vec!["test", "--workspace"]);
    }
}
