use nexora_core::AppConfig;

/// Top-level agent runtime coordinating tools, memory, and local LLM inference.
pub struct AgentRuntime {
    pub config: AppConfig,
}

impl AgentRuntime {
    pub fn new(config: AppConfig) -> Self {
        Self { config }
    }
}
