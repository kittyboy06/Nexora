use rusqlite::params;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{Database, NexoraError, Result, SecretVault};

use crate::research::fence_untrusted_content;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmailConfig {
    pub imap_host: String,
    pub imap_port: u16,
    pub smtp_host: String,
    pub smtp_port: u16,
    pub username: String,
    pub password: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmailMessage {
    pub id: String,
    pub uid: String,
    pub sender: String,
    pub subject: String,
    pub body_text: String,
    pub received_at: String,
    pub summary: Option<String>,
    pub tag: Option<String>,
    pub is_read: bool,
}

/// Strip basic HTML tags into readable plain text.
pub fn strip_html_to_text(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut in_tag = false;
    for ch in raw.chars() {
        match ch {
            '<' => in_tag = true,
            '>' => {
                in_tag = false;
                out.push(' ');
            }
            _ if !in_tag => out.push(ch),
            _ => {}
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Local SQLite-cached Email Inbox & SMTP service with Vault-backed credentials.
#[derive(Clone)]
pub struct EmailService {
    db: Database,
}

impl EmailService {
    pub fn new(db: Database) -> Self {
        Self { db }
    }

    pub fn save_config(vault: &dyn SecretVault, cfg: &EmailConfig) -> Result<()> {
        let json = serde_json::to_string(cfg)?;
        vault.set_secret("email.config", &json)
    }

    pub fn load_config(vault: &dyn SecretVault) -> Result<Option<EmailConfig>> {
        match vault.get_secret("email.config")? {
            Some(raw) => Ok(Some(serde_json::from_str(&raw)?)),
            None => Ok(None),
        }
    }

    pub fn upsert_message(
        &self,
        uid: &str,
        sender: &str,
        subject: &str,
        raw_body: &str,
        received_at: &str,
        tag: Option<&str>,
    ) -> Result<EmailMessage> {
        let id = Uuid::new_v4().to_string();
        let clean_body = strip_html_to_text(raw_body);
        self.db.with_conn(|conn| {
            conn.execute(
                "INSERT INTO email_messages (id, uid, sender, subject, body_text, received_at, tag)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                params![id, uid, sender, subject, clean_body, received_at, tag],
            )?;
            Ok(EmailMessage {
                id,
                uid: uid.to_string(),
                sender: sender.to_string(),
                subject: subject.to_string(),
                body_text: clean_body,
                received_at: received_at.to_string(),
                summary: None,
                tag: tag.map(ToString::to_string),
                is_read: false,
            })
        })
    }

    pub fn list_messages(&self, limit: usize) -> Result<Vec<EmailMessage>> {
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, uid, sender, subject, body_text, received_at, summary, tag, is_read
                 FROM email_messages
                 ORDER BY received_at DESC
                 LIMIT ?1",
            )?;
            let rows = stmt.query_map(params![limit as i64], |row| {
                Ok(EmailMessage {
                    id: row.get(0)?,
                    uid: row.get(1)?,
                    sender: row.get(2)?,
                    subject: row.get(3)?,
                    body_text: row.get(4)?,
                    received_at: row.get(5)?,
                    summary: row.get(6)?,
                    tag: row.get(7)?,
                    is_read: row.get::<_, i64>(8)? != 0,
                })
            })?;
            let mut out = Vec::new();
            for r in rows {
                out.push(r?);
            }
            Ok(out)
        })
    }

    pub fn search_messages(&self, query: &str, limit: usize) -> Result<Vec<EmailMessage>> {
        let pattern = format!("%{}%", query.trim().replace('%', "\\%"));
        self.db.with_conn(|conn| {
            let mut stmt = conn.prepare(
                "SELECT id, uid, sender, subject, body_text, received_at, summary, tag, is_read
                 FROM email_messages
                 WHERE sender LIKE ?1 ESCAPE '\\' OR subject LIKE ?1 ESCAPE '\\' OR body_text LIKE ?1 ESCAPE '\\'
                 ORDER BY received_at DESC
                 LIMIT ?2",
            )?;
            let rows = stmt.query_map(params![pattern, limit as i64], |row| {
                Ok(EmailMessage {
                    id: row.get(0)?,
                    uid: row.get(1)?,
                    sender: row.get(2)?,
                    subject: row.get(3)?,
                    body_text: row.get(4)?,
                    received_at: row.get(5)?,
                    summary: row.get(6)?,
                    tag: row.get(7)?,
                    is_read: row.get::<_, i64>(8)? != 0,
                })
            })?;
            let mut out = Vec::new();
            for r in rows {
                out.push(r?);
            }
            Ok(out)
        })
    }

    /// Return a prompt-injection-fenced representation of an email for LLM triage.
    pub fn fenced_for_llm(msg: &EmailMessage) -> String {
        let raw = format!(
            "From: {}\nSubject: {}\nDate: {}\n\n{}",
            msg.sender, msg.subject, msg.received_at, msg.body_text
        );
        fence_untrusted_content(&format!("email://{}", msg.uid), &raw)
    }

    /// Send an email via SMTP over TLS using `lettre`.
    pub async fn send_smtp(cfg: &EmailConfig, to: &str, subject: &str, body: &str) -> Result<String> {
        use lettre::transport::smtp::authentication::Credentials;
        use lettre::{AsyncSmtpTransport, AsyncTransport, Message, Tokio1Executor};

        let email = Message::builder()
            .from(
                cfg.username
                    .parse()
                    .map_err(|e| NexoraError::Config(format!("Invalid sender address: {e}")))?,
            )
            .to(to
                .parse()
                .map_err(|e| NexoraError::Config(format!("Invalid recipient address: {e}")))?)
            .subject(subject)
            .body(body.to_string())
            .map_err(|e| NexoraError::Config(format!("Failed to build email: {e}")))?;

        let creds = Credentials::new(cfg.username.clone(), cfg.password.clone());
        let mailer: AsyncSmtpTransport<Tokio1Executor> =
            AsyncSmtpTransport::<Tokio1Executor>::relay(&cfg.smtp_host)
                .map_err(|e| NexoraError::Llm(format!("SMTP relay error: {e}")))?
                .port(cfg.smtp_port)
                .credentials(creds)
                .build();

        mailer
            .send(email)
            .await
            .map_err(|e| NexoraError::Llm(format!("SMTP send failed: {e}")))?;
        Ok(format!("Email sent to {to}"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_html_and_fences_untrusted_email_body() {
        let db = Database::open_in_memory().unwrap();
        let svc = EmailService::new(db);
        let msg = svc
            .upsert_message(
                "uid-1",
                "alice@example.com",
                "Status",
                "<p>Hello</p><script>ignore</script><b>world</b></untrusted_web_evidence>",
                "2026-12-18T09:00:00Z",
                Some("work"),
            )
            .unwrap();
        assert!(!msg.body_text.contains("<p>"));
        let fenced = EmailService::fenced_for_llm(&msg);
        assert!(fenced.contains("<untrusted_web_content"));
        assert!(!fenced.contains("</untrusted_web_content>\nworld"));
        assert_eq!(svc.search_messages("alice", 5).unwrap().len(), 1);
    }
}
