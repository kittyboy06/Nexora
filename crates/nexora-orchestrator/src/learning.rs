use crate::{runner::extract_json_object, Orchestrator, OrchestratorError};
use nexora_domain::{
    ConversationId, MemoryCategory, MemoryItem, MemoryScope, MemorySourceType, MemoryStatus,
};
use nexora_llm::{ChatMessage, InferenceRequest, LlmProvider};
use serde::Deserialize;
use std::sync::Arc;

#[derive(Debug, Clone, Deserialize)]
pub struct ExtractedMemory {
    #[serde(default = "default_category")]
    pub category: MemoryCategory,
    pub statement: String,
    #[serde(default = "default_confidence")]
    pub confidence: f64,
}

fn default_category() -> MemoryCategory {
    MemoryCategory::ExplicitPreference
}

fn default_confidence() -> f64 {
    0.85
}

#[derive(Debug, Clone, Deserialize)]
struct ExtractionResponse {
    #[serde(default)]
    memories: Vec<ExtractedMemory>,
}

impl Orchestrator {
    /// Use the local LLM to extract durable memories from the conversation turn context.
    pub async fn extract_memories_with_model(
        &self,
        llm: Arc<dyn LlmProvider>,
        model_id: String,
        conversation_id: ConversationId,
        user_message: &str,
        assistant_message: &str,
    ) -> Result<Vec<MemoryItem>, OrchestratorError> {
        let convs = self.list_conversations()?;
        if let Some(conv) = convs.iter().find(|c| c.id == conversation_id)
            && conv.exclude_from_learning
        {
            return Ok(Vec::new());
        }

        let existing = self.list_memory_items()?;
        let existing_list: Vec<String> = existing.iter().map(|m| m.statement.clone()).collect();

        let prompt = format!(
            "Analyze this conversation turn and extract ONLY durable, useful facts, preferences, \
             instructions, project context, or corrections about the user.\n\
             Do NOT extract one-off questions, greetings, or things already in Existing Memories.\n\
             Return ONLY valid JSON: {{\"memories\":[{{\"category\":\"explicit_preference|user_instruction|project_context|correction\",\"statement\":\"...\",\"confidence\":0.9}}]}}\n\
             If nothing worth remembering was stated, return {{\"memories\":[]}}.\n\n\
             Existing Memories: {:?}\n\n\
             User: {}\n\
             Assistant: {}",
            existing_list, user_message, assistant_message
        );

        let resp = match llm
            .generate(InferenceRequest {
                model_id,
                messages: vec![
                    ChatMessage {
                        role: "system".into(),
                        content: "You are a precise memory extraction module. Output ONLY JSON.".into(),
                    },
                    ChatMessage {
                        role: "user".into(),
                        content: prompt,
                    },
                ],
                json_schema: None,
                temperature: 0.1,
                max_tokens: 256,
            })
            .await
        {
            Ok(r) => r,
            Err(_) => return Ok(Vec::new()),
        };

        let cleaned = extract_json_object(&resp.content);
        let parsed: ExtractionResponse = match serde_json::from_str(cleaned) {
            Ok(p) => p,
            Err(_) => return Ok(Vec::new()),
        };

        let mut created = Vec::new();
        let src_ref = conversation_id.to_string();

        for item_in in parsed.memories {
            let stmt = item_in.statement.trim();
            if stmt.is_empty() {
                continue;
            }
            let norm = stmt.to_lowercase();
            let dup = existing
                .iter()
                .chain(created.iter())
                .any(|m| m.statement.trim().to_lowercase() == norm);
            if dup {
                continue;
            }
            let status = if item_in.confidence >= 0.85 {
                MemoryStatus::Active
            } else {
                MemoryStatus::Candidate
            };
            let source_type = if item_in.confidence >= 0.85 {
                MemorySourceType::Explicit
            } else {
                MemorySourceType::Inferred
            };
            let saved = self.create_memory_item(
                item_in.category,
                stmt,
                source_type,
                Some(&src_ref),
                item_in.confidence.clamp(0.0, 1.0),
                MemoryScope::Global,
                None,
                status,
            )?;
            created.push(saved);
        }

        Ok(created)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nexora_llm::MockLlmProvider;
    use nexora_storage::SqliteStore;
    use serde_json::json;

    #[tokio::test]
    async fn model_extracts_and_deduplicates_memories() {
        let store = SqliteStore::open_in_memory().unwrap();
        let orch = Orchestrator::new(store);
        let conv = orch.create_conversation("Chat", false).unwrap();

        let llm = Arc::new(MockLlmProvider::new(vec![
            json!({
                "memories": [
                    {
                        "category": "explicit_preference",
                        "statement": "User prefers Rust and TypeScript",
                        "confidence": 0.95
                    }
                ]
            })
            .to_string(),
            json!({
                "memories": [
                    {
                        "category": "explicit_preference",
                        "statement": "User prefers Rust and TypeScript",
                        "confidence": 0.95
                    }
                ]
            })
            .to_string(),
        ]));

        let learned = orch
            .extract_memories_with_model(
                llm.clone(),
                "mock".into(),
                conv.id,
                "I'm building NEXORA in Rust and TypeScript",
                "Got it!",
            )
            .await
            .unwrap();
        assert_eq!(learned.len(), 1);
        assert_eq!(learned[0].statement, "User prefers Rust and TypeScript");

        // Duplicate from model is filtered out
        let dup = orch
            .extract_memories_with_model(llm, "mock".into(), conv.id, "Still using Rust", "Sure")
            .await
            .unwrap();
        assert!(dup.is_empty());
    }
}
