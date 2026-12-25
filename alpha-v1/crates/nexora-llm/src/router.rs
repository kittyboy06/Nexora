use serde::{Deserialize, Serialize};

use crate::models::LocalModelInfo;

/// Task intent used by [`ModelRouter`] to select the best local `.gguf` model.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ModelProfile {
    General,
    Coding,
    Embedding,
    Vision,
}

/// Routes task profiles to the best matching local `.gguf` model.
pub struct ModelRouter;

impl ModelRouter {
    pub fn select_best(
        models: &[LocalModelInfo],
        profile: ModelProfile,
    ) -> Option<&LocalModelInfo> {
        let keywords: &[&str] = match profile {
            ModelProfile::Embedding => &["embed", "bge", "nomic"],
            ModelProfile::Coding => &["coder", "code", "deepseek", "qwen"],
            ModelProfile::Vision => &["vl", "vision", "llava", "image"],
            ModelProfile::General => &["instruct", "chat", "qwen", "llama"],
        };

        for kw in keywords {
            if let Some(found) = models
                .iter()
                .find(|m| m.name.to_ascii_lowercase().contains(kw))
            {
                return Some(found);
            }
        }
        models.first()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    #[test]
    fn routes_embedding_and_coding_profiles() {
        let models = vec![
            LocalModelInfo {
                id: "qwen".into(),
                name: "Qwen3.5-4B-Q4_K_M".into(),
                path: PathBuf::from("qwen.gguf"),
                size_bytes: 100,
            },
            LocalModelInfo {
                id: "emb".into(),
                name: "Qwen3-Embedding-0.6B-f16".into(),
                path: PathBuf::from("emb.gguf"),
                size_bytes: 50,
            },
        ];

        assert_eq!(
            ModelRouter::select_best(&models, ModelProfile::Embedding).unwrap().id,
            "emb"
        );
        assert_eq!(
            ModelRouter::select_best(&models, ModelProfile::Coding).unwrap().id,
            "qwen"
        );
    }
}
