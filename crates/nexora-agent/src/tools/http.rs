use std::collections::HashMap;

use nexora_core::{NexoraError, Result, scrub_secrets};

/// Governed HTTP API client tool (Tier 2).
pub struct HttpApiTool;

impl HttpApiTool {
    pub async fn request(
        method: &str,
        url: &str,
        headers: &HashMap<String, String>,
        body: Option<&str>,
    ) -> Result<String> {
        let parsed_method = method
            .parse::<reqwest::Method>()
            .map_err(|e| NexoraError::Config(format!("Invalid HTTP method '{method}': {e}")))?;
        let client = reqwest::Client::new();
        let mut req = client.request(parsed_method, url);
        for (k, v) in headers {
            req = req.header(k, v);
        }
        if let Some(b) = body {
            req = req.body(b.to_string());
        }
        let resp = req
            .send()
            .await
            .map_err(|e| NexoraError::Llm(scrub_secrets(&format!("HTTP request failed: {e}"))))?;
        let status = resp.status();
        let text = resp
            .text()
            .await
            .map_err(|e| NexoraError::Llm(format!("HTTP body read failed: {e}")))?;
        let truncated: String = text.chars().take(16_000).collect();
        Ok(format!("HTTP {status}\n{truncated}"))
    }
}
