use serde::{Deserialize, Serialize};

use crate::{NexoraError, Result};

/// Running OS application descriptor.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RunningAppInfo {
    pub pid: u32,
    pub name: String,
    pub title: String,
}

/// Cross-platform desktop input & window focus abstraction (Tier 2 gated).
pub trait DesktopInput: Send + Sync {
    fn focus_window(&self, title_substring: &str) -> Result<()>;
    fn type_text(&self, text: &str) -> Result<()>;
    fn click_at(&self, x: i32, y: i32) -> Result<()>;
}

/// Cross-platform OS application lifecycle abstraction.
pub trait AppLifecycle: Send + Sync {
    fn list_running(&self) -> Result<Vec<RunningAppInfo>>;
    fn launch(&self, target: &str) -> Result<()>;
    fn close_by_name(&self, name: &str) -> Result<usize>;
}

/// Guards against inspecting or automating sensitive credential/security windows.
pub struct WindowFocusGuard;

impl WindowFocusGuard {
    const BLOCKED_PROCESSES: &[&str] = &[
        "1password",
        "bitwarden",
        "keepass",
        "consent",
        "credentialuibroker",
        "taskmgr",
        "sudo",
        "securityagent",
    ];

    const BLOCKED_TITLES: &[&str] = &[
        "windows security",
        "credential manager",
        "user account control",
        "master password",
        "keychain",
    ];

    /// Reject shielded process names or security-sensitive window titles.
    pub fn check_target(target: &str) -> Result<()> {
        let lower = target.to_lowercase();
        for proc_name in Self::BLOCKED_PROCESSES {
            if lower.contains(proc_name) {
                return Err(NexoraError::PermissionDenied {
                    os_setting: "WindowFocusGuard".into(),
                    instructions: format!("Blocked automated access to shielded process '{proc_name}'."),
                });
            }
        }
        for title in Self::BLOCKED_TITLES {
            if lower.contains(title) {
                return Err(NexoraError::PermissionDenied {
                    os_setting: "WindowFocusGuard".into(),
                    instructions: format!("Blocked automated access to shielded window '{title}'."),
                });
            }
        }
        Ok(())
    }
}

/// OS-native implementation of [`DesktopInput`] and [`AppLifecycle`].
#[derive(Debug, Default, Clone, Copy)]
pub struct OsDesktopAutonomy;

impl DesktopInput for OsDesktopAutonomy {
    fn focus_window(&self, title_substring: &str) -> Result<()> {
        WindowFocusGuard::check_target(title_substring)?;
        #[cfg(target_os = "windows")]
        {
            let script = format!(
                "(New-Object -ComObject WScript.Shell).AppActivate('{}')",
                title_substring.replace('\'', "''")
            );
            let status = std::process::Command::new("powershell")
                .args(["-NoProfile", "-Command", &script])
                .status()?;
            if status.success() {
                Ok(())
            } else {
                Err(NexoraError::Llm(format!("Failed to focus window '{title_substring}'")))
            }
        }
        #[cfg(target_os = "macos")]
        {
            let script = format!(
                "tell application \"{}\" to activate",
                title_substring.replace('"', "\\\"")
            );
            let status = std::process::Command::new("osascript")
                .args(["-e", &script])
                .status()?;
            if status.success() {
                Ok(())
            } else {
                Err(NexoraError::Llm(format!("Failed to focus '{title_substring}'")))
            }
        }
        #[cfg(target_os = "linux")]
        {
            let status = std::process::Command::new("wmctrl")
                .args(["-a", title_substring])
                .status()?;
            if status.success() {
                Ok(())
            } else {
                Err(NexoraError::Llm(format!("Failed to focus '{title_substring}'")))
            }
        }
    }

    fn type_text(&self, text: &str) -> Result<()> {
        #[cfg(target_os = "windows")]
        {
            let escaped = text.replace('\'', "''");
            let script = format!(
                "Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('{escaped}')"
            );
            let status = std::process::Command::new("powershell")
                .args(["-NoProfile", "-Command", &script])
                .status()?;
            if status.success() { Ok(()) } else { Err(NexoraError::Llm("SendKeys failed".into())) }
        }
        #[cfg(target_os = "macos")]
        {
            let script = format!(
                "tell application \"System Events\" to keystroke \"{}\"",
                text.replace('"', "\\\"")
            );
            let status = std::process::Command::new("osascript")
                .args(["-e", &script])
                .status()?;
            if status.success() { Ok(()) } else { Err(NexoraError::Llm("osascript keystroke failed".into())) }
        }
        #[cfg(target_os = "linux")]
        {
            let status = std::process::Command::new("xdotool")
                .args(["type", "--", text])
                .status()?;
            if status.success() { Ok(()) } else { Err(NexoraError::Llm("xdotool type failed".into())) }
        }
    }

    fn click_at(&self, x: i32, y: i32) -> Result<()> {
        #[cfg(target_os = "windows")]
        {
            win32_input::click_screen(x, y)
        }
        #[cfg(target_os = "macos")]
        {
            let _ = (x, y);
            Err(NexoraError::PermissionDenied {
                os_setting: "macOS Accessibility (TCC)".into(),
                instructions: "Grant Accessibility permission for pointer events.".into(),
            })
        }
        #[cfg(target_os = "linux")]
        {
            let status = std::process::Command::new("xdotool")
                .args(["mousemove", &x.to_string(), &y.to_string(), "click", "1"])
                .status()?;
            if status.success() { Ok(()) } else { Err(NexoraError::Llm("xdotool click failed".into())) }
        }
    }
}

impl AppLifecycle for OsDesktopAutonomy {
    fn list_running(&self) -> Result<Vec<RunningAppInfo>> {
        #[cfg(target_os = "windows")]
        {
            let out = std::process::Command::new("tasklist")
                .args(["/FO", "CSV", "/NH"])
                .output()?;
            let text = String::from_utf8_lossy(&out.stdout);
            let mut apps = Vec::new();
            for line in text.lines() {
                let cols: Vec<&str> = line.split("\",\"").collect();
                if cols.len() >= 2 {
                    let name = cols[0].trim_matches('"').to_string();
                    let pid = cols[1].trim_matches('"').parse::<u32>().unwrap_or(0);
                    if pid > 0 {
                        apps.push(RunningAppInfo {
                            pid,
                            name: name.clone(),
                            title: name,
                        });
                    }
                }
            }
            Ok(apps)
        }
        #[cfg(not(target_os = "windows"))]
        {
            let out = std::process::Command::new("ps")
                .args(["-eo", "pid=,comm="])
                .output()?;
            let text = String::from_utf8_lossy(&out.stdout);
            let mut apps = Vec::new();
            for line in text.lines() {
                let mut parts = line.split_whitespace();
                if let (Some(pid_s), Some(name)) = (parts.next(), parts.next())
                    && let Ok(pid) = pid_s.parse::<u32>()
                {
                    apps.push(RunningAppInfo {
                        pid,
                        name: name.to_string(),
                        title: name.to_string(),
                    });
                }
            }
            Ok(apps)
        }
    }

    fn launch(&self, target: &str) -> Result<()> {
        #[cfg(target_os = "windows")]
        {
            std::process::Command::new("cmd")
                .args(["/C", "start", "", target])
                .spawn()?;
            Ok(())
        }
        #[cfg(target_os = "macos")]
        {
            std::process::Command::new("open").arg(target).spawn()?;
            Ok(())
        }
        #[cfg(target_os = "linux")]
        {
            std::process::Command::new("xdg-open").arg(target).spawn()?;
            Ok(())
        }
    }

    fn close_by_name(&self, name: &str) -> Result<usize> {
        #[cfg(target_os = "windows")]
        {
            let out = std::process::Command::new("taskkill")
                .args(["/IM", name, "/F"])
                .output()?;
            Ok(usize::from(out.status.success()))
        }
        #[cfg(not(target_os = "windows"))]
        {
            let out = std::process::Command::new("pkill")
                .args(["-f", name])
                .output()?;
            Ok(usize::from(out.status.success()))
        }
    }
}

#[cfg(target_os = "windows")]
mod win32_input {
    use crate::Result;

    const MOUSEEVENTF_LEFTDOWN: u32 = 0x0002;
    const MOUSEEVENTF_LEFTUP: u32 = 0x0004;

    #[link(name = "user32")]
    unsafe extern "system" {
        fn SetCursorPos(x: i32, y: i32) -> i32;
        fn mouse_event(dw_flags: u32, dx: u32, dy: u32, dw_data: u32, dw_extra_info: usize);
    }

    pub fn click_screen(x: i32, y: i32) -> Result<()> {
        unsafe {
            SetCursorPos(x, y);
            mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0);
            mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lists_running_processes_cross_platform() {
        let apps = OsDesktopAutonomy.list_running().unwrap();
        assert!(!apps.is_empty());
    }
}
