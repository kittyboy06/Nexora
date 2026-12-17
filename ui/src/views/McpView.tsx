import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { McpServerConfig, McpToolInfo } from "../types";

export function McpView() {
  const [servers, setServers] = useState<McpServerConfig[]>([]);
  const [name, setName] = useState("");
  const [command, setCommand] = useState("");
  const [argsText, setArgsText] = useState("");
  const [probedTools, setProbedTools] = useState<Record<string, McpToolInfo[]>>({});

  const [vaultKeys, setVaultKeys] = useState<string[]>([]);
  const [secretKey, setSecretKey] = useState("");
  const [secretVal, setSecretVal] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    api.listMcpServers().then(setServers).catch((e) => setError(String(e)));
    api.vaultListKeys().then(setVaultKeys).catch((e) => setError(String(e)));
  };

  useEffect(() => {
    load();
  }, []);

  const handleAddServer = async () => {
    if (!name.trim() || !command.trim()) return;
    setError(null);
    const args = argsText
      .split(/\s+/)
      .map((a) => a.trim())
      .filter(Boolean);
    const updated = await api.addMcpServer({
      name: name.trim(),
      command: command.trim(),
      args,
      env: {},
    });
    setServers(updated);
    setName("");
    setCommand("");
    setArgsText("");
  };

  const handleProbe = async (serverName: string) => {
    setError(null);
    try {
      const tools = await api.probeMcpTools(serverName);
      setProbedTools((prev) => ({ ...prev, [serverName]: tools }));
    } catch (e) {
      setError(String(e));
    }
  };

  const handleRemoveServer = async (serverName: string) => {
    const updated = await api.removeMcpServer(serverName);
    setServers(updated);
  };

  const handleSetSecret = async () => {
    if (!secretKey.trim() || !secretVal) return;
    await api.vaultSetSecret(secretKey.trim(), secretVal);
    setSecretKey("");
    setSecretVal("");
    setVaultKeys(await api.vaultListKeys());
  };

  const handleDeleteSecret = async (key: string) => {
    await api.vaultDeleteSecret(key);
    setVaultKeys(await api.vaultListKeys());
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto" }}>
      <h2 style={{ margin: 0 }}>Universal MCP Servers & Encrypted Vault</h2>

      {error && (
        <div className="card" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
          {error}
        </div>
      )}

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Add MCP Stdio Server</strong>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 2fr auto", gap: "0.5rem" }}>
          <input className="input" placeholder="Name (e.g. fs)" value={name} onChange={(e) => setName(e.target.value)} />
          <input className="input" placeholder="Command (e.g. npx)" value={command} onChange={(e) => setCommand(e.target.value)} />
          <input className="input" placeholder="Args (space-separated)" value={argsText} onChange={(e) => setArgsText(e.target.value)} />
          <button className="btn" onClick={() => void handleAddServer()}>
            Add
          </button>
        </div>

        {servers.map((s) => (
          <div key={s.name} style={{ borderTop: "1px solid var(--border)", paddingTop: "0.6rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div>
                <strong>{s.name}</strong>{" "}
                <code style={{ color: "var(--muted)" }}>
                  {s.command} {s.args.join(" ")}
                </code>
              </div>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button className="btn secondary" onClick={() => void handleProbe(s.name)}>
                  Probe Tools
                </button>
                <button className="btn danger" onClick={() => void handleRemoveServer(s.name)}>
                  Remove
                </button>
              </div>
            </div>
            {probedTools[s.name] && (
              <div style={{ marginTop: "0.4rem", fontSize: "0.85rem", color: "var(--muted)" }}>
                Tools: {probedTools[s.name].map((t) => t.name).join(", ") || "none"}
              </div>
            )}
          </div>
        ))}
      </section>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Encrypted Secret Vault (AES-256-GCM)</strong>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: "0.5rem" }}>
          <input
            className="input"
            placeholder="Secret key (e.g. GITHUB_TOKEN)"
            value={secretKey}
            onChange={(e) => setSecretKey(e.target.value)}
          />
          <input
            className="input"
            type="password"
            placeholder="Secret value"
            value={secretVal}
            onChange={(e) => setSecretVal(e.target.value)}
          />
          <button className="btn" onClick={() => void handleSetSecret()}>
            Store
          </button>
        </div>

        {vaultKeys.length === 0 ? (
          <div style={{ color: "var(--muted)", fontSize: "0.88rem" }}>No secrets stored.</div>
        ) : (
          vaultKeys.map((k) => (
            <div key={k} style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <code>{k}</code>
              <button className="btn secondary" onClick={() => void handleDeleteSecret(k)}>
                Delete
              </button>
            </div>
          ))
        )}
      </section>
    </div>
  );
}
