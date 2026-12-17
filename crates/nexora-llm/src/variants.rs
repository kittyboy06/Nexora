use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use nexora_core::{AppPaths, Result};

use crate::download::{DownloadProgress, download_verified};

/// Supported `llama-server` hardware acceleration variants.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum SidecarVariant {
    Cpu,
    Vulkan,
    Cuda,
    Metal,
}

impl SidecarVariant {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Cpu => "cpu",
            Self::Vulkan => "vulkan",
            Self::Cuda => "cuda",
            Self::Metal => "metal",
        }
    }

    pub fn from_name(name: &str) -> Option<Self> {
        match name.trim().to_ascii_lowercase().as_str() {
            "cpu" => Some(Self::Cpu),
            "vulkan" => Some(Self::Vulkan),
            "cuda" => Some(Self::Cuda),
            "metal" => Some(Self::Metal),
            _ => None,
        }
    }
}

/// Pinned release manifest entry for an on-demand `llama-server` binary.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarManifestEntry {
    pub variant: SidecarVariant,
    pub os: String,
    pub arch: String,
    pub url: String,
    pub sha256: String,
    pub binary_name: String,
}

/// Resolve the `llama-server` binary path in priority order:
/// 1. Installed on-demand variant in `paths.binaries_dir/<variant>/llama-server[.exe]`
/// 2. Bundled binary next to the current executable
/// 3. Fallback to `llama-server` on `PATH`
pub fn resolve_sidecar_binary(paths: &AppPaths, active_variant: Option<&str>) -> PathBuf {
    let exe_name = if cfg!(windows) {
        "llama-server.exe"
    } else {
        "llama-server"
    };

    if let Some(variant) = active_variant.and_then(SidecarVariant::from_name) {
        let candidate = paths.binaries_dir.join(variant.as_str()).join(exe_name);
        if candidate.is_file() {
            return candidate;
        }
    }

    if let Ok(current_exe) = std::env::current_exe()
        && let Some(exe_dir) = current_exe.parent()
    {
        let bundled = exe_dir.join(exe_name);
        if bundled.is_file() {
            return bundled;
        }
    }

    PathBuf::from(exe_name)
}

/// Return the default baseline and available on-demand variants for the current OS.
pub fn available_variants_for_os(os: &str) -> Vec<SidecarVariant> {
    match os {
        "windows" => vec![SidecarVariant::Vulkan, SidecarVariant::Cpu, SidecarVariant::Cuda],
        "macos" => vec![SidecarVariant::Metal, SidecarVariant::Cpu],
        "linux" => vec![SidecarVariant::Vulkan, SidecarVariant::Cpu, SidecarVariant::Cuda],
        _ => vec![SidecarVariant::Cpu],
    }
}

/// Ensure a downloaded Unix binary has executable permissions (`0o755`).
pub fn ensure_executable(path: &Path) -> nexora_core::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mut perms = std::fs::metadata(path)?.permissions();
        perms.set_mode(0o755);
        std::fs::set_permissions(path, perms)?;
    }
    #[cfg(not(unix))]
    {
        let _ = path;
    }
    Ok(())
}

/// Download and SHA-256-verify an on-demand `llama-server` binary variant into
/// `paths.binaries_dir/<variant>/llama-server[.exe]`.
pub async fn install_sidecar_variant<F>(
    client: &reqwest::Client,
    paths: &AppPaths,
    entry: &SidecarManifestEntry,
    on_progress: F,
) -> Result<PathBuf>
where
    F: FnMut(DownloadProgress),
{
    let exe_name = if cfg!(windows) {
        "llama-server.exe"
    } else {
        "llama-server"
    };
    let dest = paths
        .binaries_dir
        .join(entry.variant.as_str())
        .join(exe_name);
    download_verified(client, &entry.url, &dest, &entry.sha256, on_progress).await?;
    ensure_executable(&dest)?;
    Ok(dest)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_on_demand_variant_before_fallback() {
        let root = std::env::temp_dir().join(format!("nexora_sidecar_res_{}", std::process::id()));
        let paths = AppPaths::from_roots(root.join("data"), root.join("cfg"));
        let cuda_dir = paths.binaries_dir.join("cuda");
        std::fs::create_dir_all(&cuda_dir).unwrap();

        let exe_name = if cfg!(windows) {
            "llama-server.exe"
        } else {
            "llama-server"
        };
        let cuda_bin = cuda_dir.join(exe_name);
        std::fs::write(&cuda_bin, b"stub").unwrap();

        let resolved = resolve_sidecar_binary(&paths, Some("cuda"));
        assert_eq!(resolved, cuda_bin);

        let fallback = resolve_sidecar_binary(&paths, Some("vulkan"));
        assert_eq!(fallback, PathBuf::from(exe_name));

        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn lists_os_specific_variants() {
        assert!(available_variants_for_os("macos").contains(&SidecarVariant::Metal));
        assert!(available_variants_for_os("windows").contains(&SidecarVariant::Cuda));
        assert!(available_variants_for_os("linux").contains(&SidecarVariant::Vulkan));
    }
}
