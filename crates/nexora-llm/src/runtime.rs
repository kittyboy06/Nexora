use crate::{ComputeBackend, LlamaServerProvider, LlmError};
use reqwest::Client;
use serde::{Deserialize, Serialize};
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::time::Duration;

pub const DEFAULT_LLAMA_TAG: &str = "b13710";

#[cfg(has_embedded_llama)]
const EMBEDDED_LLAMA_ZIP: &[u8] = include_bytes!("../embedded/llama-runtime.zip");

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RuntimeStatus {
    pub runtime_dir: String,
    pub embedded_bundled: bool,
    pub embedded_installed: bool,
    pub cpu_installed: bool,
    pub cuda_installed: bool,
    pub active_binary: String,
    pub active_backend: String,
    pub nvidia_gpu_detected: bool,
    pub default_tag: String,
    pub installed_cpu_tag: Option<String>,
    pub installed_cuda_tag: Option<String>,
}

/// Inspects the runtime directory next to `binary_path` and `gpu_layers` to report
/// whether `llama-server` runs on `"GPU (CUDA)"`, `"GPU (Vulkan)"`, or `"CPU"`.
pub fn detect_active_backend(binary_path: &str, gpu_layers: i32) -> String {
    if gpu_layers == 0 {
        return "CPU".to_string();
    }
    let dir = Path::new(binary_path).parent();
    if let Some(d) = dir {
        let has_cuda = d.join("ggml-cuda.dll").is_file()
            || d.join("libggml-cuda.so").is_file()
            || d.join("libggml-cuda.dylib").is_file();
        if has_cuda && LlamaServerProvider::has_nvidia_gpu() {
            return "GPU (CUDA)".to_string();
        }
        let has_vulkan = d.join("ggml-vulkan.dll").is_file()
            || d.join("libggml-vulkan.so").is_file()
            || d.join("libggml-vulkan.dylib").is_file();
        if has_vulkan {
            return "GPU (Vulkan)".to_string();
        }
        let has_metal = d.join("libggml-metal.dylib").is_file();
        if has_metal {
            return "GPU (Metal)".to_string();
        }
    }
    "CPU".to_string()
}

pub fn exe_suffix() -> &'static str {
    if cfg!(windows) {
        ".exe"
    } else {
        ""
    }
}

pub fn resolve_runtime_dir() -> PathBuf {
    if let Ok(custom) = std::env::var("NEXORA_RUNTIME_DIR")
        && !custom.trim().is_empty()
    {
        return PathBuf::from(custom.trim());
    }
    #[cfg(windows)]
    {
        std::env::var("LOCALAPPDATA")
            .map(|p| PathBuf::from(p).join("Nexora").join("runtime"))
            .unwrap_or_else(|_| PathBuf::from("runtime"))
    }
    #[cfg(not(windows))]
    {
        std::env::var("XDG_DATA_HOME")
            .map(|p| PathBuf::from(p).join("nexora").join("runtime"))
            .or_else(|_| {
                std::env::var("HOME")
                    .map(|h| PathBuf::from(h).join(".local").join("share").join("nexora").join("runtime"))
            })
            .unwrap_or_else(|_| PathBuf::from("runtime"))
    }
}

pub fn variant_dir(variant: &str) -> PathBuf {
    resolve_runtime_dir().join(variant)
}

pub fn variant_binary_path(variant: &str) -> PathBuf {
    variant_dir(variant).join(format!("llama-server{}", exe_suffix()))
}

pub fn is_embedded_bundled() -> bool {
    cfg!(has_embedded_llama)
}

fn read_stamp(dir: &Path, name: &str) -> Option<String> {
    std::fs::read_to_string(dir.join(name))
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

fn extract_zip_to_dir(bytes: &[u8], dest: &Path) -> Result<(), LlmError> {
    std::fs::create_dir_all(dest)?;
    let reader = Cursor::new(bytes);
    let mut archive = zip::ZipArchive::new(reader)
        .map_err(|e| LlmError::Unavailable(format!("invalid runtime archive: {e}")))?;

    for i in 0..archive.len() {
        let mut file = archive
            .by_index(i)
            .map_err(|e| LlmError::Unavailable(format!("failed to read archive entry: {e}")))?;
        let Some(rel_path) = file.enclosed_name().map(|p| p.to_path_buf()) else {
            continue;
        };
        // Normalize nested archive root if llama.cpp wraps files in a single folder
        let out_path = dest.join(&rel_path);
        if file.is_dir() {
            std::fs::create_dir_all(&out_path)?;
            continue;
        }
        if let Some(parent) = out_path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let mut out = std::fs::File::create(&out_path)?;
        std::io::copy(&mut file, &mut out)?;

        #[cfg(unix)]
        if out_path
            .file_name()
            .and_then(|s| s.to_str())
            .is_some_and(|n| n == "llama-server")
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&out_path, std::fs::Permissions::from_mode(0o755));
        }
    }

    // If archive extracted into a single subdirectory, promote its contents to `dest`
    let expected = dest.join(format!("llama-server{}", exe_suffix()));
    if !expected.is_file()
        && let Ok(entries) = std::fs::read_dir(dest)
    {
        for entry in entries.flatten() {
            let sub = entry.path();
            if sub.is_dir() && sub.join(format!("llama-server{}", exe_suffix())).is_file() {
                if let Ok(inner) = std::fs::read_dir(&sub) {
                    for f in inner.flatten() {
                        let target = dest.join(f.file_name());
                        let _ = std::fs::rename(f.path(), target);
                    }
                }
                let _ = std::fs::remove_dir_all(&sub);
                break;
            }
        }
    }

    if !expected.is_file() {
        return Err(LlmError::Unavailable(format!(
            "extracted archive did not contain {}",
            expected.display()
        )));
    }
    Ok(())
}

/// Ensures any compile-time embedded `llama-server` payload is extracted into
/// the app-managed runtime directory (`%LOCALAPPDATA%\Nexora\runtime\embedded`).
/// Guarded by a static mutex so concurrent chat & embedding sidecar boots never race.
pub fn ensure_embedded_runtime() -> Option<PathBuf> {
    static EXTRACT_LOCK: std::sync::OnceLock<std::sync::Mutex<()>> = std::sync::OnceLock::new();
    let _guard = EXTRACT_LOCK
        .get_or_init(|| std::sync::Mutex::new(()))
        .lock()
        .ok()?;

    #[cfg(has_embedded_llama)]
    {
        let dir = variant_dir("embedded");
        let bin = dir.join(format!("llama-server{}", exe_suffix()));
        let expected_stamp = format!("len:{}", EMBEDDED_LLAMA_ZIP.len());
        if bin.is_file() && read_stamp(&dir, ".embedded_stamp").as_deref() == Some(&expected_stamp)
        {
            return Some(bin);
        }
        tracing::info!(
            dest = %dir.display(),
            bytes = EMBEDDED_LLAMA_ZIP.len(),
            "Extracting embedded llama-server runtime"
        );
        if let Err(e) = extract_zip_to_dir(EMBEDDED_LLAMA_ZIP, &dir) {
            tracing::error!(error = %e, "Failed to extract embedded llama-server runtime");
            return None;
        }
        let _ = std::fs::write(dir.join(".embedded_stamp"), expected_stamp);
        return Some(bin);
    }
    #[cfg(not(has_embedded_llama))]
    {
        let bin = variant_binary_path("embedded");
        if bin.is_file() {
            Some(bin)
        } else {
            None
        }
    }
}

pub fn runtime_status(mode: ComputeBackend) -> RuntimeStatus {
    let dir = resolve_runtime_dir();
    let embedded_bin = variant_binary_path("embedded");
    let cpu_bin = variant_binary_path("cpu");
    let cuda_bin = variant_binary_path("cuda");
    let active_binary = LlamaServerProvider::resolve_binary_for(mode);
    let ngl = if mode == ComputeBackend::Cpu { 0 } else { -1 };
    let active_backend = detect_active_backend(&active_binary, ngl);
    RuntimeStatus {
        runtime_dir: dir.to_string_lossy().to_string(),
        embedded_bundled: is_embedded_bundled(),
        embedded_installed: embedded_bin.is_file(),
        cpu_installed: cpu_bin.is_file(),
        cuda_installed: cuda_bin.is_file(),
        active_binary,
        active_backend,
        nvidia_gpu_detected: LlamaServerProvider::has_nvidia_gpu(),
        default_tag: DEFAULT_LLAMA_TAG.to_string(),
        installed_cpu_tag: read_stamp(&variant_dir("cpu"), ".version"),
        installed_cuda_tag: read_stamp(&variant_dir("cuda"), ".version"),
    }
}

fn asset_name_for(variant: &str, tag: &str) -> Result<String, LlmError> {
    #[cfg(windows)]
    {
        let arch = match variant {
            "cpu" => "win-cpu-x64",
            "cuda" => "win-cuda-12.4-x64",
            other => {
                return Err(LlmError::Unavailable(format!(
                    "unsupported llama-server runtime variant: {other}"
                )));
            }
        };
        Ok(format!("llama-{tag}-bin-{arch}.zip"))
    }
    #[cfg(target_os = "linux")]
    {
        let arch = match variant {
            "cpu" => "ubuntu-x64",
            "cuda" => "ubuntu-vulkan-x64",
            other => {
                return Err(LlmError::Unavailable(format!(
                    "unsupported llama-server runtime variant: {other}"
                )));
            }
        };
        Ok(format!("llama-{tag}-bin-{arch}.zip"))
    }
    #[cfg(not(any(windows, target_os = "linux")))]
    {
        let _ = (variant, tag);
        Err(LlmError::Unavailable(
            "in-app llama-server download is currently supported on Windows and Linux".into(),
        ))
    }
}

/// Downloads a `llama.cpp` release archive directly through the app and installs it
/// into the app-managed embedded runtime directory (never the project `bin/` folder).
pub async fn download_runtime(
    variant: &str,
    tag: Option<&str>,
) -> Result<RuntimeStatus, LlmError> {
    let normalized = variant.trim().to_ascii_lowercase();
    if normalized != "cpu" && normalized != "cuda" {
        return Err(LlmError::Unavailable(format!(
            "variant must be 'cpu' or 'cuda', got '{variant}'"
        )));
    }
    let tag = tag
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(DEFAULT_LLAMA_TAG);
    let asset = asset_name_for(&normalized, tag)?;
    let url = format!("https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{asset}");

    tracing::info!(variant = %normalized, tag = %tag, url = %url, "Downloading embedded llama-server runtime");

    let client = Client::builder()
        .timeout(Duration::from_secs(600))
        .build()
        .map_err(|e| LlmError::Unavailable(format!("failed to create HTTP client: {e}")))?;

    let resp = client
        .get(&url)
        .send()
        .await
        .map_err(|e| LlmError::Unavailable(format!("download failed from {url}: {e}")))?;

    if !resp.status().is_success() {
        return Err(LlmError::Unavailable(format!(
            "download failed with HTTP {} from {url}",
            resp.status()
        )));
    }

    let bytes = resp
        .bytes()
        .await
        .map_err(|e| LlmError::Unavailable(format!("failed reading download body: {e}")))?;

    let dest = variant_dir(&normalized);
    let bytes_vec = bytes.to_vec();
    let dest_clone = dest.clone();
    tokio::task::spawn_blocking(move || extract_zip_to_dir(&bytes_vec, &dest_clone))
        .await
        .map_err(|e| LlmError::Unavailable(format!("extract task failed: {e}")))??;

    let _ = std::fs::write(dest.join(".version"), tag);
    let mode = if normalized == "cuda" {
        ComputeBackend::Cuda
    } else {
        ComputeBackend::Cpu
    };
    Ok(runtime_status(mode))
}
