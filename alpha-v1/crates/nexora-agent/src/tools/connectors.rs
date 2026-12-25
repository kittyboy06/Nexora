use nexora_core::{NexoraError, Result, SecretVault};

/// GitHub REST API connector backed by `GITHUB_TOKEN` in [`SecretVault`].
pub struct GitHubTool;

impl GitHubTool {
    pub async fn get_repo(vault: &dyn SecretVault, owner_repo: &str) -> Result<String> {
        let token = vault
            .get_secret("GITHUB_TOKEN")?
            .ok_or_else(|| NexoraError::PermissionDenied {
                os_setting: "Encrypted Vault".into(),
                instructions: "Store GITHUB_TOKEN in MCP & Vault before calling github_repo.".into(),
            })?;

        let url = format!("https://api.github.com/repos/{owner_repo}");
        let resp = reqwest::Client::new()
            .get(&url)
            .header("User-Agent", "nexora-desktop")
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| NexoraError::Llm(format!("GitHub API failed: {e}")))?;

        let status = resp.status();
        let body = resp
            .text()
            .await
            .map_err(|e| NexoraError::Llm(format!("GitHub body error: {e}")))?;
        Ok(format!("HTTP {status}\n{body}"))
    }
}

/// Email REST connector (Resend-compatible) backed by `EMAIL_API_KEY` in [`SecretVault`].
pub struct EmailTool;

impl EmailTool {
    pub async fn send_email(
        vault: &dyn SecretVault,
        from: &str,
        to: &str,
        subject: &str,
        text: &str,
    ) -> Result<String> {
        let api_key = vault
            .get_secret("EMAIL_API_KEY")?
            .ok_or_else(|| NexoraError::PermissionDenied {
                os_setting: "Encrypted Vault".into(),
                instructions: "Store EMAIL_API_KEY in MCP & Vault before calling email_send.".into(),
            })?;

        let resp = reqwest::Client::new()
            .post("https://api.resend.com/emails")
            .bearer_auth(api_key)
            .json(&serde_json::json!({
                "from": from,
                "to": [to],
                "subject": subject,
                "text": text
            }))
            .send()
            .await
            .map_err(|e| NexoraError::Llm(format!("Email API failed: {e}")))?;

        Ok(format!("Email API HTTP {}", resp.status()))
    }
}
