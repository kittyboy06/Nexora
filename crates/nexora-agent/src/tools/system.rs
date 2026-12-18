use serde_json::json;
use sysinfo::{Disks, System};

use nexora_core::{NexoraError, Result};

/// Pure-Rust cross-platform system telemetry & clipboard tools.
pub struct SystemTools;

impl SystemTools {
    /// Collect CPU, memory, and disk telemetry without spawning external tools.
    pub fn system_info() -> Result<String> {
        let mut sys = System::new_all();
        sys.refresh_all();

        let total_ram_mb = sys.total_memory() / (1024 * 1024);
        let used_ram_mb = sys.used_memory() / (1024 * 1024);
        let cpu_count = sys.cpus().len();
        let cpu_usage: f32 = if cpu_count > 0 {
            sys.cpus().iter().map(|c| c.cpu_usage()).sum::<f32>() / cpu_count as f32
        } else {
            0.0
        };

        let disks = Disks::new_with_refreshed_list();
        let disk_list: Vec<_> = disks
            .iter()
            .map(|d| {
                json!({
                    "mount": d.mount_point().display().to_string(),
                    "total_gb": d.total_space() / (1024 * 1024 * 1024),
                    "available_gb": d.available_space() / (1024 * 1024 * 1024),
                })
            })
            .collect();

        let report = json!({
            "os": std::env::consts::OS,
            "arch": std::env::consts::ARCH,
            "cpu_cores": cpu_count,
            "cpu_usage_pct": (cpu_usage * 10.0).round() / 10.0,
            "ram_used_mb": used_ram_mb,
            "ram_total_mb": total_ram_mb,
            "disks": disk_list,
        });
        Ok(serde_json::to_string_pretty(&report)?)
    }

    pub fn clipboard_read() -> Result<String> {
        let mut cb = arboard::Clipboard::new()
            .map_err(|e| NexoraError::Config(format!("Clipboard unavailable: {e}")))?;
        cb.get_text()
            .map_err(|e| NexoraError::Config(format!("Clipboard read failed: {e}")))
    }

    pub fn clipboard_write(text: &str) -> Result<String> {
        let mut cb = arboard::Clipboard::new()
            .map_err(|e| NexoraError::Config(format!("Clipboard unavailable: {e}")))?;
        cb.set_text(text.to_string())
            .map_err(|e| NexoraError::Config(format!("Clipboard write failed: {e}")))?;
        Ok(format!("Copied {} chars to clipboard", text.chars().count()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn system_info_returns_valid_json() {
        let info = SystemTools::system_info().unwrap();
        let val: serde_json::Value = serde_json::from_str(&info).unwrap();
        assert!(val["cpu_cores"].as_u64().unwrap_or(0) >= 1);
        assert!(val["ram_total_mb"].as_u64().unwrap_or(0) >= 1);
    }
}
