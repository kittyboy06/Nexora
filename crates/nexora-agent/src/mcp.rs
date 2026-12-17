use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, Command, Stdio};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use nexora_core::{NexoraError, Result};

/// Configuration for a stdio Model Context Protocol (MCP) server.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct McpServerConfig {
    pub name: String,
    pub command: String,
    pub args: Vec<String>,
    #[serde(default)]
    pub env: HashMap<String, String>,
}

/// Tool descriptor returned by an MCP server's `tools/list`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct McpToolInfo {
    pub name: String,
    pub description: Option<String>,
    pub input_schema: Value,
}

/// Synchronous JSON-RPC 2.0 client over stdio for an MCP server process.
pub struct McpStdioClient {
    child: Child,
    next_id: u64,
}

impl McpStdioClient {
    pub fn spawn(cfg: &McpServerConfig) -> Result<Self> {
        let mut cmd = Command::new(&cfg.command);
        cmd.args(&cfg.args)
            .envs(&cfg.env)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());

        let child = cmd.spawn()?;
        Ok(Self { child, next_id: 1 })
    }

    /// Perform MCP `initialize` handshake.
    pub fn initialize(&mut self) -> Result<Value> {
        self.request(
            "initialize",
            serde_json::json!({
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": { "name": "nexora", "version": env!("CARGO_PKG_VERSION") }
            }),
        )
    }

    /// Request `tools/list` from the MCP server.
    pub fn list_tools(&mut self) -> Result<Vec<McpToolInfo>> {
        let res = self.request("tools/list", serde_json::json!({}))?;
        let tools = res
            .get("tools")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();

        let mut out = Vec::new();
        for t in tools {
            let name = t
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or_default()
                .to_string();
            let description = t
                .get("description")
                .and_then(|v| v.as_str())
                .map(ToString::to_string);
            let input_schema = t.get("inputSchema").cloned().unwrap_or(Value::Null);
            if !name.is_empty() {
                out.push(McpToolInfo {
                    name,
                    description,
                    input_schema,
                });
            }
        }
        Ok(out)
    }

    /// Invoke a tool on the MCP server via `tools/call`.
    pub fn call_tool(&mut self, name: &str, arguments: Value) -> Result<Value> {
        self.request(
            "tools/call",
            serde_json::json!({
                "name": name,
                "arguments": arguments
            }),
        )
    }

    fn request(&mut self, method: &str, params: Value) -> Result<Value> {
        let id = self.next_id;
        self.next_id += 1;

        let req = serde_json::json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params
        });

        let stdin = self
            .child
            .stdin
            .as_mut()
            .ok_or_else(|| NexoraError::Llm("MCP stdin closed".into()))?;
        let line = serde_json::to_string(&req)?;
        writeln!(stdin, "{line}")?;
        stdin.flush()?;

        let stdout = self
            .child
            .stdout
            .as_mut()
            .ok_or_else(|| NexoraError::Llm("MCP stdout closed".into()))?;
        let mut reader = BufReader::new(stdout);
        let mut resp_line = String::new();
        let read = reader.read_line(&mut resp_line)?;
        if read == 0 {
            return Err(NexoraError::Llm("MCP server closed stdout".into()));
        }

        let resp: Value = serde_json::from_str(&resp_line)?;
        if let Some(err) = resp.get("error") {
            return Err(NexoraError::Llm(format!("MCP error: {err}")));
        }
        Ok(resp.get("result").cloned().unwrap_or(Value::Null))
    }
}

impl Drop for McpStdioClient {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
