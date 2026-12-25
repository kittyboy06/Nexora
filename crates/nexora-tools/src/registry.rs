use nexora_domain::RiskTier;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ToolDescriptor {
    pub id: String,
    pub name: String,
    pub description: String,
    pub version: String,
    pub risk_tier: RiskTier,
    pub side_effects: bool,
    pub input_schema: Value,
    pub timeout_secs: u64,
    pub max_output_bytes: usize,
}

#[derive(Debug, Clone)]
pub struct ToolRegistry {
    tools: HashMap<String, ToolDescriptor>,
}

impl ToolRegistry {
    /// Registry populated with M2 read-only workspace tools.
    pub fn m2_readonly() -> Self {
        let mut tools = HashMap::new();
        tools.insert(
            "fs.list".to_string(),
            ToolDescriptor {
                id: "fs.list".to_string(),
                name: "List Directory".to_string(),
                description: "List files and directories inside the workspace".to_string(),
                version: "1.0.0".to_string(),
                risk_tier: RiskTier::Low,
                side_effects: false,
                input_schema: json!({
                    "type": "object",
                    "properties": { "path": { "type": "string" } },
                    "required": ["path"]
                }),
                timeout_secs: 10,
                max_output_bytes: 64 * 1024,
            },
        );
        tools.insert(
            "fs.read".to_string(),
            ToolDescriptor {
                id: "fs.read".to_string(),
                name: "Read File".to_string(),
                description: "Read a UTF-8 file inside the workspace (bounded)".to_string(),
                version: "1.0.0".to_string(),
                risk_tier: RiskTier::Low,
                side_effects: false,
                input_schema: json!({
                    "type": "object",
                    "properties": {
                        "path": { "type": "string" },
                        "max_bytes": { "type": "integer" }
                    },
                    "required": ["path"]
                }),
                timeout_secs: 10,
                max_output_bytes: 64 * 1024,
            },
        );
        tools.insert(
            "fs.search".to_string(),
            ToolDescriptor {
                id: "fs.search".to_string(),
                name: "Search Files".to_string(),
                description: "Search for a substring in files under a workspace directory".to_string(),
                version: "1.0.0".to_string(),
                risk_tier: RiskTier::Low,
                side_effects: false,
                input_schema: json!({
                    "type": "object",
                    "properties": {
                        "path": { "type": "string" },
                        "query": { "type": "string" }
                    },
                    "required": ["path", "query"]
                }),
                timeout_secs: 15,
                max_output_bytes: 64 * 1024,
            },
        );
        Self { tools }
    }

    pub fn get(&self, id: &str) -> Option<&ToolDescriptor> {
        self.tools.get(id)
    }

    pub fn list(&self) -> Vec<&ToolDescriptor> {
        self.tools.values().collect()
    }
}
