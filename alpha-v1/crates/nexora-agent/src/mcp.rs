use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, Command, Stdio};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use nexora_core::{NexoraError, Result};

fn default_transport() -> String {
    "stdio".to_string()
}

/// Configuration for a stdio or HTTP/SSE Model Context Protocol (MCP) server.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct McpServerConfig {
    pub name: String,
    #[serde(default = "default_transport")]
    pub transport: String,
    #[serde(default)]
    pub command: String,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub env: HashMap<String, String>,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub auth_vault_key: Option<String>,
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

/// JSON-RPC 2.0 client over HTTP/SSE for remote MCP servers.
pub struct McpHttpClient {
    url: String,
    bearer_token: Option<String>,
    client: reqwest::blocking::Client,
    next_id: u64,
}

impl McpHttpClient {
    pub fn new(url: String, bearer_token: Option<String>) -> Result<Self> {
        let client = reqwest::blocking::Client::builder()
            .timeout(std::time::Duration::from_secs(20))
            .build()
            .map_err(|e| NexoraError::Llm(format!("Failed to build MCP HTTP client: {e}")))?;
        Ok(Self {
            url,
            bearer_token,
            client,
            next_id: 1,
        })
    }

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

    pub fn list_tools(&mut self) -> Result<Vec<McpToolInfo>> {
        let res = self.request("tools/list", serde_json::json!({}))?;
        Ok(parse_mcp_tools(&res))
    }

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
        let payload = serde_json::json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params
        });

        let mut req = self
            .client
            .post(&self.url)
            .header("Accept", "application/json, text/event-stream")
            .json(&payload);
        if let Some(tok) = &self.bearer_token {
            req = req.bearer_auth(tok);
        }

        let resp = req
            .send()
            .map_err(|e| NexoraError::Llm(format!("MCP HTTP request failed: {e}")))?;
        if !resp.status().is_success() {
            return Err(NexoraError::Llm(format!(
                "MCP HTTP server returned status {}",
                resp.status()
            )));
        }
        let body = resp
            .text()
            .map_err(|e| NexoraError::Llm(format!("Failed to read MCP HTTP body: {e}")))?;

        let json_val: Value = if body.trim_start().starts_with('{') {
            serde_json::from_str(&body)?
        } else {
            let data_line = body
                .lines()
                .filter_map(|l| l.strip_prefix("data:"))
                .map(str::trim)
                .find(|d| !d.is_empty() && *d != "[DONE]")
                .ok_or_else(|| NexoraError::Llm("Missing JSON-RPC payload in MCP SSE response".into()))?;
            serde_json::from_str(data_line)?
        };

        if let Some(err) = json_val.get("error") {
            return Err(NexoraError::Llm(format!("MCP error: {err}")));
        }
        Ok(json_val.get("result").cloned().unwrap_or(Value::Null))
    }
}

fn parse_mcp_tools(res: &Value) -> Vec<McpToolInfo> {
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
    out
}

/// Unified MCP client session over stdio or HTTP/SSE.
pub enum McpClientSession {
    Stdio(McpStdioClient),
    Http(McpHttpClient),
}

impl McpClientSession {
    pub fn connect(cfg: &McpServerConfig, bearer_token: Option<String>) -> Result<Self> {
        if cfg.transport.eq_ignore_ascii_case("http")
            || (cfg.command.trim().is_empty() && cfg.url.is_some())
        {
            let url = cfg
                .url
                .clone()
                .filter(|u| !u.trim().is_empty())
                .ok_or_else(|| NexoraError::Config("HTTP MCP server requires a URL".into()))?;
            Ok(Self::Http(McpHttpClient::new(url, bearer_token)?))
        } else {
            Ok(Self::Stdio(McpStdioClient::spawn(cfg)?))
        }
    }

    pub fn initialize(&mut self) -> Result<Value> {
        match self {
            Self::Stdio(c) => c.initialize(),
            Self::Http(c) => c.initialize(),
        }
    }

    pub fn list_tools(&mut self) -> Result<Vec<McpToolInfo>> {
        match self {
            Self::Stdio(c) => c.list_tools(),
            Self::Http(c) => c.list_tools(),
        }
    }

    pub fn call_tool(&mut self, name: &str, arguments: Value) -> Result<Value> {
        match self {
            Self::Stdio(c) => c.call_tool(name, arguments),
            Self::Http(c) => c.call_tool(name, arguments),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mcp_config_defaults_to_stdio_and_supports_http() {
        let stdio: McpServerConfig =
            serde_json::from_str(r#"{"name":"fs","command":"npx","args":[]}"#).unwrap();
        assert_eq!(stdio.transport, "stdio");

        let http = McpServerConfig {
            name: "remote".into(),
            transport: "http".into(),
            command: String::new(),
            args: vec![],
            env: HashMap::new(),
            url: Some("http://127.0.0.1:9999/mcp".into()),
            auth_vault_key: None,
        };
        assert!(McpClientSession::connect(&http, None).is_ok());
    }
}
