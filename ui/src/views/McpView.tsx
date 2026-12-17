import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import { IconPlus, IconSidebar } from "../components/Icons";
import type { McpServerConfig, McpToolInfo } from "../types";

type RightMode = { kind: "server"; name: string } | { kind: "new" } | { kind: "vault" };

export function McpView() {
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [filter, setFilter] = useState("");
  const [servers, setServers] = useState<McpServerConfig[]>([]);
  const [mode, setMode] = useState<RightMode>({ kind: "vault" });

  const [name, setName] = useState("");
  const [command, setCommand] = useState("");
  const [argsText, setArgsText] = useState("");
  const [probedTools, setProbedTools] = useState<Record<string, McpToolInfo[]>>({});

  const [vaultKeys, setVaultKeys] = useState<string[]>([]);
  const [secretKey, setSecretKey] = useState("");
  const [secretVal, setSecretVal] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    api
      .listMcpServers()
      .then((list) => {
        setServers(list);
        if (list.length > 0 && mode.kind === "vault") {
          setMode({ kind: "server", name: list[0].name });
        }
      })
      .catch((e) => setError(String(e)));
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
    const serverName = name.trim();
    const updated = await api.addMcpServer({
      name: serverName,
      command: command.trim(),
      args,
      env: {},
    });
    setServers(updated);
    setMode({ kind: "server", name: serverName });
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
    setMode(updated.length > 0 ? { kind: "server", name: updated[0].name } : { kind: "new" });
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

  const filteredServers = servers.filter((s) =>
    s.name.toLowerCase().includes(filter.toLowerCase()),
  );
  const selectedServer =
    mode.kind === "server" ? servers.find((s) => s.name === mode.name) ?? null : null;

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: drawerOpen ? "264px 1fr" : "1fr",
        height: "100%",
      }}
    >
      {/* Left MCP & Vault Sidebar */}
      {drawerOpen && (
        <aside
          style={{
            borderRight: "2px solid var(--border)",
            background: "var(--surface-2)",
            padding: "16px",
            display: "flex",
            flexDirection: "column",
            gap: "12px",
            overflowY: "auto",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" }}>
            <strong style={{ fontSize: "16px" }}>MCP</strong>
            <div style={{ display: "flex", gap: "6px" }}>
              <button
                className="icon-btn"
                title="Hide MCP list"
                onClick={() => setDrawerOpen(false)}
              >
                <IconSidebar />
              </button>
              <button
                className="btn highlight"
                style={{ padding: "4px 10px", display: "inline-flex", alignItems: "center", gap: "4px" }}
                onClick={() => setMode({ kind: "new" })}
              >
                <IconPlus />
                <span>New</span>
              </button>
            </div>
          </div>

          <input
            className="input"
            placeholder="Search servers"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />

          <button
            className={`nav-btn ${mode.kind === "vault" ? "active" : ""}`}
            onClick={() => setMode({ kind: "vault" })}
          >
            <div style={{ fontWeight: 700 }}>Encrypted Vault</div>
            <div style={{ fontSize: "11px", opacity: 0.75 }}>{vaultKeys.length} secrets</div>
          </button>

          <div style={{ fontSize: "11px", fontWeight: 700, color: "var(--muted)", padding: "4px 4px 0" }}>
            Servers ({filteredServers.length})
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
            {filteredServers.length === 0 ? (
              <div style={{ fontSize: "12px", color: "var(--muted)", padding: "4px" }}>
                No MCP servers configured.
              </div>
            ) : (
              filteredServers.map((s) => (
                <button
                  key={s.name}
                  className={`nav-btn ${mode.kind === "server" && mode.name === s.name ? "active" : ""}`}
                  onClick={() => setMode({ kind: "server", name: s.name })}
                >
                  <div style={{ fontWeight: 700 }}>{s.name}</div>
                  <div style={{ fontSize: "11px", opacity: 0.75, fontFamily: "monospace" }}>{s.command}</div>
                </button>
              ))
            )}
          </div>
        </aside>
      )}

      {/* Right Detail Pane */}
      <section style={{ padding: "1.25rem", overflowY: "auto" }}>
        {!drawerOpen && (
          <button
            className="icon-btn"
            style={{ marginBottom: "12px" }}
            title="Show MCP list"
            onClick={() => setDrawerOpen(true)}
          >
            <IconSidebar />
          </button>
        )}

        {error && (
          <div className="neo-card" style={{ borderColor: "var(--danger)", color: "var(--danger)", marginBottom: "12px" }}>
            {error}
          </div>
        )}

        {mode.kind === "new" && (
          <div className="neo-card" style={{ display: "grid", gap: "14px", maxWidth: "760px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
              <h2 style={{ margin: 0, fontSize: "18px" }}>New MCP Server</h2>
              <span className="suggestion-tag" style={{ background: "var(--highlight)", color: "var(--highlight-fg)" }}>
                STDIO
              </span>
            </div>

            <div
              style={{
                background: "var(--surface-2)",
                border: "1.5px solid var(--border)",
                borderRadius: "8px",
                padding: "12px",
                display: "grid",
                gap: "10px",
              }}
            >
              <input className="input" placeholder="Server name (e.g. filesystem)" value={name} onChange={(e) => setName(e.target.value)} />
              <input className="input" placeholder="Command (e.g. npx)" value={command} onChange={(e) => setCommand(e.target.value)} />
              <input className="input" placeholder="Args (space-separated)" value={argsText} onChange={(e) => setArgsText(e.target.value)} />
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button className="btn" onClick={() => void handleAddServer()}>
                  Add Server
                </button>
              </div>
            </div>
          </div>
        )}

        {mode.kind === "server" && selectedServer && (
          <div className="neo-card" style={{ display: "grid", gap: "14px", maxWidth: "860px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                <h2 style={{ margin: 0, fontSize: "18px" }}>{selectedServer.name}</h2>
                <span className="suggestion-tag" style={{ background: "var(--ok)", color: "var(--ink)" }}>
                  STDIO
                </span>
              </div>
              <div style={{ display: "flex", gap: "8px" }}>
                <button className="btn highlight" onClick={() => void handleProbe(selectedServer.name)}>
                  Probe Tools
                </button>
                <button className="btn danger" onClick={() => void handleRemoveServer(selectedServer.name)}>
                  Remove
                </button>
              </div>
            </div>

            <div
              style={{
                background: "var(--surface-2)",
                border: "1.5px solid var(--border)",
                borderRadius: "8px",
                padding: "12px",
                display: "grid",
                gap: "4px",
              }}
            >
              <span style={{ fontSize: "11px", fontWeight: 700, color: "var(--muted)" }}>Command</span>
              <code style={{ fontSize: "13px" }}>
                {selectedServer.command} {selectedServer.args.join(" ")}
              </code>
            </div>

            <strong style={{ fontSize: "14px" }}>Discovered tools</strong>
            {probedTools[selectedServer.name]?.length ? (
              probedTools[selectedServer.name].map((t) => (
                <div
                  key={t.name}
                  style={{
                    background: "var(--surface-2)",
                    border: "1.5px solid var(--border)",
                    borderRadius: "8px",
                    padding: "10px 12px",
                  }}
                >
                  <strong style={{ fontFamily: "monospace", fontSize: "13px" }}>{t.name}</strong>
                  {t.description && (
                    <div style={{ fontSize: "12px", color: "var(--muted)", marginTop: "4px" }}>
                      {t.description}
                    </div>
                  )}
                </div>
              ))
            ) : (
              <div style={{ fontSize: "13px", color: "var(--muted)" }}>
                Click "Probe Tools" to initialize and list tools from this server.
              </div>
            )}
          </div>
        )}

        {mode.kind === "vault" && (
          <div className="neo-card" style={{ display: "grid", gap: "14px", maxWidth: "820px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
              <h2 style={{ margin: 0, fontSize: "18px" }}>Encrypted Secret Vault</h2>
              <span className="suggestion-tag" style={{ background: "var(--scrap-lavender)" }}>
                AES-256-GCM
              </span>
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: "8px" }}>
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
              <div style={{ color: "var(--muted)", fontSize: "13px" }}>No secrets stored.</div>
            ) : (
              vaultKeys.map((k) => (
                <div
                  key={k}
                  style={{
                    background: "var(--surface-2)",
                    border: "1.5px solid var(--border)",
                    borderRadius: "8px",
                    padding: "8px 12px",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                  }}
                >
                  <code>{k}</code>
                  <button className="btn danger" style={{ padding: "4px 10px", fontSize: "12px" }} onClick={() => void handleDeleteSecret(k)}>
                    Delete
                  </button>
                </div>
              ))
            )}
          </div>
        )}
      </section>
    </div>
  );
}
