import { useEffect, useState } from "react";
import { api } from "./api/tauri";
import type { BackendStatus, NavTab, SystemStatus, ThemeMode } from "./types";
import { ChatView } from "./views/ChatView";
import { CompanionView } from "./views/CompanionView";
import { McpView } from "./views/McpView";
import { ModelsView } from "./views/ModelsView";
import { SettingsView } from "./views/SettingsView";
import { SkillsView } from "./views/SkillsView";
import { ToolsView } from "./views/ToolsView";

function formatBackendStatus(status: BackendStatus): string {
  if (typeof status === "string") return status;
  if ("Ready" in status) return `Ready :${status.Ready.port}`;
  return `Degraded`;
}

export default function App() {
  const [tab, setTab] = useState<NavTab>("chat");
  const [theme, setTheme] = useState<ThemeMode>("dark");
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [backend, setBackend] = useState<BackendStatus>("Stopped");

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  useEffect(() => {
    api.getSystemStatus().then(setStatus).catch(() => {});
    api.getBackendStatus().then(setBackend).catch(() => {});
  }, []);

  const isCompanion = new URLSearchParams(window.location.search).get("window") === "companion";
  if (isCompanion) {
    return <CompanionView />;
  }

  return (
    <div className="app-shell">
      <nav className="nav-rail">
        <div className="brand">
          <span>NEXORA</span>
          <span className="status-pill">{formatBackendStatus(backend)}</span>
        </div>

        <button className={`nav-btn ${tab === "chat" ? "active" : ""}`} onClick={() => setTab("chat")}>
          Chat
        </button>
        <button className={`nav-btn ${tab === "models" ? "active" : ""}`} onClick={() => setTab("models")}>
          Models
        </button>
        <button className={`nav-btn ${tab === "tools" ? "active" : ""}`} onClick={() => setTab("tools")}>
          Tools & Memory
        </button>
        <button className={`nav-btn ${tab === "skills" ? "active" : ""}`} onClick={() => setTab("skills")}>
          Skills
        </button>
        <button className={`nav-btn ${tab === "mcp" ? "active" : ""}`} onClick={() => setTab("mcp")}>
          MCP & Vault
        </button>
        <button className={`nav-btn ${tab === "settings" ? "active" : ""}`} onClick={() => setTab("settings")}>
          Settings
        </button>
        <div style={{ flex: 1 }} />
        <button className="btn secondary" onClick={() => void api.toggleCompanionWindow()}>
          Companion
        </button>
      </nav>

      <main className="main-pane">
        {tab === "chat" && <ChatView />}
        {tab === "models" && <ModelsView />}
        {tab === "tools" && <ToolsView />}
        {tab === "skills" && <SkillsView />}
        {tab === "mcp" && <McpView />}
        {tab === "settings" && (
          <SettingsView status={status} theme={theme} onThemeChange={setTheme} />
        )}
      </main>
    </div>
  );
}
