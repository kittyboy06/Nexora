use std::path::{Path, PathBuf};

use nexora_core::Result;

use crate::mcp::McpServerConfig;

/// JSON-backed store for configured MCP stdio servers.
#[derive(Debug, Clone)]
pub struct McpRegistry {
    path: PathBuf,
}

impl McpRegistry {
    pub fn new(data_dir: impl AsRef<Path>) -> Self {
        Self {
            path: data_dir.as_ref().join("mcp_servers.json"),
        }
    }

    pub fn list(&self) -> Result<Vec<McpServerConfig>> {
        if !self.path.exists() {
            return Ok(Vec::new());
        }
        let raw = std::fs::read_to_string(&self.path)?;
        Ok(serde_json::from_str(&raw)?)
    }

    pub fn upsert(&self, server: McpServerConfig) -> Result<Vec<McpServerConfig>> {
        let mut servers = self.list()?;
        if let Some(existing) = servers.iter_mut().find(|s| s.name == server.name) {
            *existing = server;
        } else {
            servers.push(server);
        }
        self.save(&servers)?;
        Ok(servers)
    }

    pub fn remove(&self, name: &str) -> Result<Vec<McpServerConfig>> {
        let mut servers = self.list()?;
        servers.retain(|s| s.name != name);
        self.save(&servers)?;
        Ok(servers)
    }

    fn save(&self, servers: &[McpServerConfig]) -> Result<()> {
        if let Some(parent) = self.path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::write(&self.path, serde_json::to_string_pretty(servers)?)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    #[test]
    fn upserts_and_removes_mcp_servers() {
        let dir = std::env::temp_dir().join(format!("nexora_mcp_reg_{}", uuid::Uuid::new_v4()));
        let reg = McpRegistry::new(&dir);

        let list = reg
            .upsert(McpServerConfig {
                name: "fs".into(),
                transport: "stdio".into(),
                command: "npx".into(),
                args: vec!["-y".into(), "@modelcontextprotocol/server-filesystem".into()],
                env: HashMap::new(),
                url: None,
                auth_vault_key: None,
            })
            .unwrap();
        assert_eq!(list.len(), 1);

        let after = reg.remove("fs").unwrap();
        assert!(after.is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
