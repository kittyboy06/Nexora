use std::path::Path;

use sha2::{Digest, Sha256};
use tokio::io::AsyncWriteExt;

use nexora_core::{NexoraError, Result};

use crate::models::bytes_to_lower_hex;

/// Progress snapshot emitted during a verified download.
#[derive(Debug, Clone, Copy)]
pub struct DownloadProgress {
    pub bytes_downloaded: u64,
    pub total_bytes: Option<u64>,
}

/// Download `url` to `dest_path`, streaming through a `.part` file and verifying `expected_sha256`
/// before atomically moving into place.
pub async fn download_verified<F>(
    client: &reqwest::Client,
    url: &str,
    dest_path: &Path,
    expected_sha256: &str,
    mut on_progress: F,
) -> Result<()>
where
    F: FnMut(DownloadProgress),
{
    if let Some(parent) = dest_path.parent() {
        tokio::fs::create_dir_all(parent).await?;
    }

    let part_path = dest_path.with_extension("part");
    let mut resp = client
        .get(url)
        .send()
        .await
        .map_err(|e| NexoraError::Llm(format!("Download request failed: {e}")))?;

    if !resp.status().is_success() {
        return Err(NexoraError::Llm(format!(
            "Download failed with HTTP {}",
            resp.status()
        )));
    }

    let total_bytes = resp.content_length();
    let mut file = tokio::fs::File::create(&part_path).await?;
    let mut hasher = Sha256::new();
    let mut bytes_downloaded: u64 = 0;

    while let Some(chunk) = resp
        .chunk()
        .await
        .map_err(|e| NexoraError::Llm(format!("Download stream error: {e}")))?
    {
        file.write_all(&chunk).await?;
        hasher.update(&chunk);
        bytes_downloaded += chunk.len() as u64;
        on_progress(DownloadProgress {
            bytes_downloaded,
            total_bytes,
        });
    }

    file.flush().await?;
    drop(file);

    let actual = bytes_to_lower_hex(&hasher.finalize());
    let expected = expected_sha256.trim().to_ascii_lowercase();
    if actual != expected {
        let _ = tokio::fs::remove_file(&part_path).await;
        return Err(NexoraError::ChecksumMismatch { expected, actual });
    }

    tokio::fs::rename(&part_path, dest_path).await?;
    Ok(())
}
