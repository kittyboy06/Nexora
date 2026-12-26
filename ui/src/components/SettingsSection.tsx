import { useState } from "react";
import type { NexoraClient } from "../api";
import type { CombinedLearning, MemoryItem, PolicyRule } from "../types";
import type { ThemeMode } from "./Topbar";

type SettingsSubSection = "connection" | "appearance" | "memory" | "brain";

interface SettingsSectionProps {
  client: NexoraClient;
  baseUrl: string;
  token: string;
  wsConnected: boolean;
  theme: ThemeMode;
  memories: MemoryItem[];
  learning: CombinedLearning | null;
  rules: PolicyRule[];
  error: string | null;
  onSaveConnection: (url: string, token: string) => void;
  onSetTheme: (theme: ThemeMode) => void;
  onRefresh: () => Promise<void>;
}

export function SettingsSection({
  client,
  baseUrl,
  token,
  wsConnected,
  theme,
  memories,
  learning,
  rules,
  error,
  onSaveConnection,
  onSetTheme,
  onRefresh,
}: SettingsSectionProps) {
  const [section, setSection] = useState<SettingsSubSection>("connection");
  const [draftUrl, setDraftUrl] = useState(baseUrl);
  const [draftToken, setDraftToken] = useState(token);
  const [newMemory, setNewMemory] = useState("");

  return (
    <div className="tasks-split">
      <aside className="tasks-list-pane">
        <strong>Settings</strong>
        {(
          [
            ["connection", "Backend Connection", wsConnected ? "WS Live" : "Token / URL"],
            ["appearance", "Appearance", theme],
            ["memory", "Personalization", `${memories.length} memories`],
            ["brain", "Behavioral Brain", `${rules.length} rules`],
          ] as Array<[SettingsSubSection, string, string]>
        ).map(([key, label, sub]) => (
          <div
            key={key}
            className={`task-row ${section === key ? "active" : ""}`}
            onClick={() => setSection(key)}
          >
            <div style={{ fontWeight: 700, fontSize: 13 }}>{label}</div>
            <div className="muted" style={{ marginTop: 2 }}>{sub}</div>
          </div>
        ))}
      </aside>

      <section className="tasks-detail-pane">
        {error && <div className="error-banner">{error}</div>}

        {section === "connection" && (
          <div className="neo-card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <strong>Backend Connection (LAN / VPN / Localhost)</strong>
              <span className={`tag ${wsConnected ? "tag-yellow" : ""}`}>
                {wsConnected
                  ? "Authenticated · WS Live"
                  : token
                    ? "Token set · Connecting..."
                    : "Token required"}
              </span>
            </div>
            <form
              className="row"
              style={{ marginTop: 12 }}
              onSubmit={(e) => {
                e.preventDefault();
                onSaveConnection(draftUrl, draftToken);
              }}
            >
              <input
                id="backend-url"
                name="backendUrl"
                className="neo-input"
                style={{ maxWidth: 260 }}
                value={draftUrl}
                onChange={(e) => setDraftUrl(e.target.value)}
                placeholder="http://127.0.0.1:8420"
              />
              <input
                id="backend-token"
                name="backendToken"
                autoComplete="current-password"
                className="neo-input"
                type="password"
                style={{ maxWidth: 280 }}
                value={draftToken}
                onChange={(e) => setDraftToken(e.target.value)}
                placeholder="Bearer API token"
              />
              <button className="btn btn-blue" type="submit">
                Connect
              </button>
            </form>
          </div>
        )}

        {section === "appearance" && (
          <div className="neo-card">
            <strong>Theme</strong>
            <div className="row" style={{ marginTop: 12 }}>
              {(["light", "dark", "high-contrast"] as ThemeMode[]).map((mode) => (
                <button
                  key={mode}
                  className={`btn ${theme === mode ? "btn-yellow" : ""}`}
                  onClick={() => onSetTheme(mode)}
                >
                  {mode}
                </button>
              ))}
            </div>
          </div>
        )}

        {section === "memory" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="neo-card">
              <div className="row" style={{ justifyContent: "space-between" }}>
                <div>
                  <strong>Combined Learning</strong>
                  <div className="muted" style={{ fontSize: 12 }}>
                    Compiled automatically from your conversations into a single unified profile.
                  </div>
                </div>
                {learning && (
                  <button
                    className="btn btn-red"
                    onClick={() => void client.clearLearning().then(onRefresh)}
                  >
                    Clear Learning
                  </button>
                )}
              </div>
              <div
                style={{
                  marginTop: 12,
                  padding: "12px 14px",
                  border: "1.5px solid var(--border)",
                  borderRadius: 10,
                  background: "var(--surface-alt)",
                  fontSize: 13.5,
                  lineHeight: 1.6,
                }}
              >
                {learning && learning.summary.trim() ? (
                  <>
                    <p style={{ margin: 0 }}>{learning.summary}</p>
                    <div className="muted" style={{ marginTop: 8, fontSize: 11.5 }}>
                      v{learning.version} · Updated{" "}
                      {new Date(learning.updated_at).toLocaleString()}
                    </div>
                  </>
                ) : (
                  <span className="muted">
                    No combined learning compiled yet. Chat with NEXORA and it will compile
                    what it learns about you into a single paragraph here.
                  </span>
                )}
              </div>
            </div>

            <div className="neo-card">
              <strong>Personalization Memories ({memories.length})</strong>
              <form
                className="row"
                style={{ marginTop: 12 }}
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!newMemory.trim() || !token) return;
                  void client.createMemory(newMemory.trim()).then(() => {
                    setNewMemory("");
                    return onRefresh();
                  });
                }}
              >
                <input
                  id="new-memory-input"
                  name="newMemory"
                  className="neo-input"
                  style={{ maxWidth: 420 }}
                  placeholder="Add explicit preference or instruction..."
                  value={newMemory}
                  onChange={(e) => setNewMemory(e.target.value)}
                />
                <button className="btn btn-blue" type="submit" disabled={!token}>
                  Save Memory
                </button>
              </form>
              <div style={{ marginTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
                {memories.length === 0 ? (
                  <div className="muted">
                    No explicit memories added yet. Add a preference or instruction above.
                  </div>
                ) : (
                  memories.map((m) => (
                    <div
                      key={m.id}
                      className="row"
                      style={{
                        justifyContent: "space-between",
                        padding: "8px 10px",
                        border: "1.5px solid var(--border)",
                        borderRadius: 8,
                      }}
                    >
                      <div>
                        <div style={{ fontSize: 13.5, fontWeight: 600 }}>{m.statement}</div>
                        <div className="row" style={{ marginTop: 4 }}>
                          <span className="tag tag-memory">{m.category}</span>
                          <span className="muted">
                            {m.source_type} · {Math.round(m.confidence * 100)}% · {m.status} · v
                            {m.version}
                          </span>
                        </div>
                      </div>
                      <div className="row">
                        {m.status === "candidate" && (
                          <button
                            className="btn btn-blue"
                            onClick={() => void client.confirmMemory(m.id).then(onRefresh)}
                          >
                            Confirm
                          </button>
                        )}
                        <button
                          className="btn btn-red"
                          onClick={() => void client.deleteMemory(m.id).then(onRefresh)}
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        )}

        {section === "brain" && (
          <div className="neo-card">
            <strong>Behavioral Brain &amp; Policy Rules ({rules.length})</strong>
            <div style={{ marginTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
              {rules.map((r) => (
                <div key={r.id} className="row" style={{ justifyContent: "space-between" }}>
                  <div>
                    <span className={`tag ${r.immutable ? "tag-yellow" : "tag-auto"}`}>
                      {r.effect} · p{r.priority}
                    </span>{" "}
                    <strong>{r.title}</strong> — <span className="muted">{r.statement}</span>
                  </div>
                  <button
                    className="btn"
                    disabled={r.immutable}
                    onClick={() => void client.toggleRule(r.id, !r.enabled).then(onRefresh)}
                  >
                    {r.immutable ? "Immutable" : r.enabled ? "Enabled" : "Disabled"}
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
