use std::collections::HashMap;
use std::fs::File;
use std::io::{BufReader, Read};
use std::path::Path;

use serde::{Deserialize, Serialize};

use nexora_core::{NexoraError, Result};

/// Parsed GGUF binary header metadata (reads only the header, never the tensor weights).
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct GgufMetadata {
    pub version: u32,
    pub tensor_count: u64,
    pub architecture: Option<String>,
    pub name: Option<String>,
    pub context_length: Option<u32>,
    pub quantization: Option<String>,
}

/// Read GGUF magic/version/KV header from `path`.
pub fn read_gguf_metadata(path: &Path) -> Result<GgufMetadata> {
    let file = File::open(path)?;
    let mut r = BufReader::new(file);

    let mut magic = [0u8; 4];
    r.read_exact(&mut magic)?;
    if &magic != b"GGUF" {
        return Err(NexoraError::Config(format!(
            "Not a valid GGUF file: {}",
            path.display()
        )));
    }

    let version = read_u32(&mut r)?;
    let tensor_count = read_u64(&mut r)?;
    let kv_count = read_u64(&mut r)?.min(512);

    let mut kv = HashMap::new();
    for _ in 0..kv_count {
        let key = read_gguf_str(&mut r)?;
        let val_type = read_u32(&mut r)?;
        if let Some(val) = read_gguf_value(&mut r, val_type)? {
            kv.insert(key, val);
        } else {
            break; // Stop gracefully on complex nested array types.
        }
    }

    let architecture = kv.get("general.architecture").cloned();
    let name = kv.get("general.name").cloned();
    let ctx_key = architecture
        .as_deref()
        .map(|a| format!("{a}.context_length"));
    let context_length = ctx_key
        .and_then(|k| kv.get(&k))
        .and_then(|v| v.parse::<u32>().ok());
    let quantization = infer_quantization_from_filename(path);

    Ok(GgufMetadata {
        version,
        tensor_count,
        architecture,
        name,
        context_length,
        quantization,
    })
}

fn infer_quantization_from_filename(path: &Path) -> Option<String> {
    let stem = path.file_stem()?.to_str()?.to_ascii_uppercase();
    for q in [
        "Q4_K_M", "Q4_K_S", "Q5_K_M", "Q5_K_S", "Q6_K", "Q8_0", "Q3_K_M", "Q2_K", "F16", "BF16",
    ] {
        if stem.contains(q) {
            return Some(q.to_string());
        }
    }
    None
}

fn read_u32<R: Read>(r: &mut R) -> Result<u32> {
    let mut b = [0u8; 4];
    r.read_exact(&mut b)?;
    Ok(u32::from_le_bytes(b))
}

fn read_u64<R: Read>(r: &mut R) -> Result<u64> {
    let mut b = [0u8; 8];
    r.read_exact(&mut b)?;
    Ok(u64::from_le_bytes(b))
}

fn read_gguf_str<R: Read>(r: &mut R) -> Result<String> {
    let len = read_u64(r)? as usize;
    if len > 65_536 {
        return Err(NexoraError::Config("GGUF string exceeds 64KB".into()));
    }
    let mut buf = vec![0u8; len];
    r.read_exact(&mut buf)?;
    Ok(String::from_utf8_lossy(&buf).to_string())
}

fn read_gguf_value<R: Read>(r: &mut R, val_type: u32) -> Result<Option<String>> {
    match val_type {
        0 | 1 | 7 => {
            let mut b = [0u8; 1];
            r.read_exact(&mut b)?;
            Ok(Some(b[0].to_string()))
        }
        2 | 3 => {
            let mut b = [0u8; 2];
            r.read_exact(&mut b)?;
            Ok(Some(u16::from_le_bytes(b).to_string()))
        }
        4..=6 => Ok(Some(read_u32(r)?.to_string())),
        8 => Ok(Some(read_gguf_str(r)?)),
        10..=12 => Ok(Some(read_u64(r)?.to_string())),
        _ => Ok(None),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_gguf_v3_header() {
        let path = std::env::temp_dir().join(format!("nexora_test_{}-Q4_K_M.gguf", std::process::id()));
        let mut bytes = Vec::new();
        bytes.extend_from_slice(b"GGUF");
        bytes.extend_from_slice(&3u32.to_le_bytes());
        bytes.extend_from_slice(&42u64.to_le_bytes());
        bytes.extend_from_slice(&2u64.to_le_bytes());

        // KV 1: general.architecture = "llama"
        let k1 = b"general.architecture";
        bytes.extend_from_slice(&(k1.len() as u64).to_le_bytes());
        bytes.extend_from_slice(k1);
        bytes.extend_from_slice(&8u32.to_le_bytes());
        let v1 = b"llama";
        bytes.extend_from_slice(&(v1.len() as u64).to_le_bytes());
        bytes.extend_from_slice(v1);

        // KV 2: llama.context_length = 8192
        let k2 = b"llama.context_length";
        bytes.extend_from_slice(&(k2.len() as u64).to_le_bytes());
        bytes.extend_from_slice(k2);
        bytes.extend_from_slice(&4u32.to_le_bytes());
        bytes.extend_from_slice(&8192u32.to_le_bytes());

        std::fs::write(&path, bytes).unwrap();
        let meta = read_gguf_metadata(&path).unwrap();
        assert_eq!(meta.version, 3);
        assert_eq!(meta.tensor_count, 42);
        assert_eq!(meta.architecture.as_deref(), Some("llama"));
        assert_eq!(meta.context_length, Some(8192));
        assert_eq!(meta.quantization.as_deref(), Some("Q4_K_M"));

        let _ = std::fs::remove_file(&path);
    }
}
