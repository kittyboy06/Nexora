use crate::{runner::extract_json_object, Orchestrator, OrchestratorError};
use nexora_domain::ConversationId;
use nexora_llm::{ChatMessage, InferenceRequest, LlmProvider};
use nexora_storage::CombinedLearning;
use serde::Deserialize;
use std::sync::Arc;

#[derive(Debug, Clone, Deserialize)]
struct CombinedLearningResponse {
    #[serde(default)]
    changed: bool,
    #[serde(default)]
    summary: String,
}

fn strip_think_tags(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(start) = rest.find("<think>") {
        out.push_str(&rest[..start]);
        if let Some(end) = rest[start..].find("</think>") {
            rest = &rest[start + end + "</think>".len()..];
        } else {
            rest = "";
            break;
        }
    }
    out.push_str(rest);
    out.trim().to_string()
}

fn collapse_to_single_paragraph(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

impl Orchestrator {
    pub fn get_combined_learning(&self) -> Result<Option<CombinedLearning>, OrchestratorError> {
        self.store().get_combined_learning().map_err(Into::into)
    }

    pub fn upsert_combined_learning(
        &self,
        summary: &str,
    ) -> Result<CombinedLearning, OrchestratorError> {
        let clean = collapse_to_single_paragraph(summary);
        self.store()
            .upsert_combined_learning(&clean)
            .map_err(Into::into)
    }

    pub fn clear_combined_learning(&self) -> Result<(), OrchestratorError> {
        self.store().clear_combined_learning().map_err(Into::into)
    }

    /// Use the local LLM to compile everything durable learned about the user into
    /// a single cohesive paragraph stored separately from explicit memories.
    pub async fn update_combined_learning_with_model(
        &self,
        llm: Arc<dyn LlmProvider>,
        model_id: String,
        conversation_id: ConversationId,
        user_message: &str,
        assistant_message: &str,
    ) -> Result<Option<CombinedLearning>, OrchestratorError> {
        let convs = self.list_conversations()?;
        if let Some(conv) = convs.iter().find(|c| c.id == conversation_id)
            && conv.exclude_from_learning
        {
            return Ok(None);
        }

        let existing = self
            .get_combined_learning()?
            .map(|c| c.summary)
            .unwrap_or_default();
        let clean_assistant = strip_think_tags(assistant_message);

        let prompt = format!(
            "You maintain a single-paragraph long-term user profile compiled from conversations.\n\
             Given the Existing Combined Learning and the latest conversation turn, decide if anything \
             new, durable, and useful about the user (identity, name, preferences, projects, tools, \
             instructions, or corrections) was learned.\n\
             - Do NOT include one-off questions, greetings, or temporary chatter.\n\
             - If nothing new and durable was learned, return ONLY: {{\"changed\":false,\"summary\":\"\"}}\n\
             - Otherwise, merge the Existing Combined Learning and the new facts into ONE single, \
               concise, cohesive paragraph (no bullet points, no line breaks), and return ONLY:\n\
               {{\"changed\":true,\"summary\":\"<single compiled paragraph>\"}}\n\n\
             Existing Combined Learning:\n{}\n\n\
             Latest Turn:\nUser: {}\nAssistant: {}",
            if existing.is_empty() {
                "(none yet)"
            } else {
                existing.as_str()
            },
            user_message,
            clean_assistant
        );

        let resp = match llm
            .generate(InferenceRequest {
                model_id,
                messages: vec![
                    ChatMessage {
                        role: "system".into(),
                        content: "You are a precise learning compiler. Do NOT output <think> tags. Output ONLY valid JSON."
                            .into(),
                    },
                    ChatMessage {
                        role: "user".into(),
                        content: prompt,
                    },
                ],
                json_schema: None,
                temperature: 0.1,
                max_tokens: 1024,
            })
            .await
        {
            Ok(r) => r,
            Err(e) => {
                tracing::warn!(error = %e, "combined learning LLM call failed");
                return Ok(None);
            }
        };

        let no_think = strip_think_tags(&resp.content);
        let cleaned = extract_json_object(&no_think);
        let parsed: CombinedLearningResponse = match serde_json::from_str(cleaned) {
            Ok(p) => p,
            Err(e) => {
                tracing::warn!(error = %e, raw = %cleaned, "combined learning JSON parse failed");
                return Ok(None);
            }
        };

        if !parsed.changed {
            return Ok(None);
        }

        let summary = collapse_to_single_paragraph(&parsed.summary);
        if summary.is_empty() || summary.eq_ignore_ascii_case(existing.trim()) {
            return Ok(None);
        }

        let saved = self.store().upsert_combined_learning(&summary)?;
        Ok(Some(saved))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nexora_llm::MockLlmProvider;
    use nexora_storage::SqliteStore;
    use serde_json::json;

    #[tokio::test]
    async fn model_compiles_combined_learning_separately_from_explicit_memories() {
        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let conv = orch.create_conversation("Chat", false).unwrap();

        let llm = Arc::new(MockLlmProvider::new(vec![
            json!({
                "changed": true,
                "summary": "The user's name is Afsal and they prefer Rust."
            })
            .to_string(),
            json!({
                "changed": true,
                "summary": "The user's name is Afsal, they prefer Rust and TypeScript, and they are building NEXORA."
            })
            .to_string(),
            json!({
                "changed": false,
                "summary": ""
            })
            .to_string(),
        ]));

        let first = orch
            .update_combined_learning_with_model(
                llm.clone(),
                "mock".into(),
                conv.id,
                "My name is Afsal and I prefer Rust.",
                "<think>ok</think>Nice to meet you, Afsal!",
            )
            .await
            .unwrap()
            .unwrap();
        assert_eq!(first.version, 1);
        assert_eq!(first.summary, "The user's name is Afsal and they prefer Rust.");

        let second = orch
            .update_combined_learning_with_model(
                llm.clone(),
                "mock".into(),
                conv.id,
                "I'm building NEXORA with TypeScript too.",
                "Got it!",
            )
            .await
            .unwrap()
            .unwrap();
        assert_eq!(second.version, 2);
        assert!(second.summary.contains("NEXORA"));

        let unchanged = orch
            .update_combined_learning_with_model(
                llm,
                "mock".into(),
                conv.id,
                "What time is it?",
                "I don't have a clock.",
            )
            .await
            .unwrap();
        assert!(unchanged.is_none());

        // Stored separately from explicit memory_items
        assert!(orch.list_memory_items().unwrap().is_empty());
        assert_eq!(orch.get_combined_learning().unwrap().unwrap().version, 2);
    }
}
