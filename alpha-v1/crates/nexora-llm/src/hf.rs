use serde::{Deserialize, Serialize};

use nexora_core::{NexoraError, Result};

/// Summary of a Hugging Face Hub GGUF repository.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HfModelSummary {
    pub id: String,
    pub downloads: u64,
    pub likes: u64,
}

/// Search Hugging Face Hub for GGUF models matching `query`.
pub async fn search_hf_gguf(
    client: &reqwest::Client,
    query: &str,
    limit: usize,
) -> Result<Vec<HfModelSummary>> {
    let resp = client
        .get("https://huggingface.co/api/models")
        .query(&[
            ("search", query),
            ("filter", "gguf"),
            ("sort", "downloads"),
            ("limit", &limit.to_string()),
        ])
        .header("User-Agent", "nexora-desktop")
        .send()
        .await
        .map_err(|e| NexoraError::Llm(format!("HF search failed: {e}")))?;

    if !resp.status().is_success() {
        return Err(NexoraError::Llm(format!(
            "HF API returned HTTP {}",
            resp.status()
        )));
    }

    let items: Vec<serde_json::Value> = resp
        .json()
        .await
        .map_err(|e| NexoraError::Llm(format!("HF JSON parse failed: {e}")))?;

    Ok(items
        .into_iter()
        .filter_map(|v| {
            let id = v.get("id")?.as_str()?.to_string();
            let downloads = v.get("downloads").and_then(|d| d.as_u64()).unwrap_or(0);
            let likes = v.get("likes").and_then(|l| l.as_u64()).unwrap_or(0);
            Some(HfModelSummary {
                id,
                downloads,
                likes,
            })
        })
        .collect())
}

/// Construct a direct Hugging Face `resolve/main` download URL.
pub fn hf_resolve_url(repo_id: &str, filename: &str) -> String {
    format!("https://huggingface.co/{repo_id}/resolve/main/{filename}")
}
