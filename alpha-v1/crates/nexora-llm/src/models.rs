use std::fs::File;
use std::io::{BufReader, Read};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use nexora_core::{NexoraError, Result};

/// Metadata for a locally discovered `.gguf` model file.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LocalModelInfo {
    pub id: String,
    pub name: String,
    pub path: PathBuf,
    pub size_bytes: u64,
}

/// Recursively scan `models_dir` for `.gguf` files (case-insensitive) and return them sorted by name.
pub fn scan_gguf_models(models_dir: &Path) -> Result<Vec<LocalModelInfo>> {
    let mut models = Vec::new();
    if !models_dir.exists() {
        return Ok(models);
    }

    collect_gguf_recursive(models_dir, &mut models)?;
    models.sort_by_key(|a| a.name.to_lowercase());
    Ok(models)
}

fn collect_gguf_recursive(dir: &Path, out: &mut Vec<LocalModelInfo>) -> Result<()> {
    for entry in std::fs::read_dir(dir)? {
        let entry = entry?;
        let path = entry.path();
        if path.is_dir() {
            collect_gguf_recursive(&path, out)?;
        } else if path
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("gguf"))
        {
            let meta = entry.metadata()?;
            let file_name = path
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("unknown")
                .to_string();
            out.push(LocalModelInfo {
                id: file_name.clone(),
                name: file_name,
                path,
                size_bytes: meta.len(),
            });
        }
    }
    Ok(())
}

/// Compute lowercase hex SHA-256 digest of a file.
pub fn sha256_file(path: &Path) -> Result<String> {
    let file = File::open(path)?;
    let mut reader = BufReader::new(file);
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];

    loop {
        let n = reader.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }

    let digest = hasher.finalize();
    Ok(bytes_to_lower_hex(&digest))
}

/// Verify that `path` matches `expected_hex` (case-insensitive).
pub fn verify_sha256_file(path: &Path, expected_hex: &str) -> Result<()> {
    let actual = sha256_file(path)?;
    let expected = expected_hex.trim().to_ascii_lowercase();
    if actual != expected {
        return Err(NexoraError::ChecksumMismatch { expected, actual });
    }
    Ok(())
}

pub(crate) fn bytes_to_lower_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scans_gguf_models_recursively() {
        let dir = std::env::temp_dir().join(format!("nexora_gguf_scan_{}", std::process::id()));
        let sub = dir.join("qwen");
        std::fs::create_dir_all(&sub).unwrap();
        std::fs::write(sub.join("Qwen2.5-3B.GGUF"), b"gguf").unwrap();
        std::fs::write(dir.join("readme.txt"), b"ignore").unwrap();

        let models = scan_gguf_models(&dir).unwrap();
        assert_eq!(models.len(), 1);
        assert_eq!(models[0].name, "Qwen2.5-3B");
        assert_eq!(models[0].size_bytes, 4);

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn verify_sha256_detects_mismatch() {
        let path = std::env::temp_dir().join(format!("nexora_sha_test_{}.bin", std::process::id()));
        std::fs::write(&path, b"nexora").unwrap();

        let digest = sha256_file(&path).unwrap();
        assert!(verify_sha256_file(&path, &digest).is_ok());

        let err = verify_sha256_file(&path, "0000").unwrap_err();
        assert!(matches!(err, NexoraError::ChecksumMismatch { .. }));

        let _ = std::fs::remove_file(&path);
    }
}
