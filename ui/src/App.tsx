import { useEffect, useState } from "react";
import { api } from "./api/tauri";
import {
  IconChat,
  IconCompanion,
  IconMcp,
  IconModels,
  IconPlus,
  IconSettings,
  IconSkills,
  IconTasks,
  IconTools,
  NexoraLogo,
} from "./components/Icons";
import type { BackendStatus, NavTab, SystemStatus, ThemeMode } from "./types";
import { ChatView } from "./views/ChatView";
import { CompanionView } from "./views/CompanionView";
import { McpView } from "./views/McpView";
import { ModelsView } from "./views/ModelsView";
import { SettingsView } from "./views/SettingsView";
import { SkillsView } from "./views/SkillsView";
import { TasksView } from "./views/TasksView";
import { ToolsView } from "./views/ToolsView";

function statusColor(status: BackendStatus): string {
  if (typeof status === "string") {
    return status === "Starting" ? "var(--highlight)" : "var(--danger)";
  }
  return "Ready" in status ? "var(--ok)" : "var(--danger)";
}

function statusLabel(status: BackendStatus): string {
  if (typeof status === "string") return status;
  if ("Ready" in status) return `Ready :${status.Ready.port}`;
  return "Degraded";
}

export default function App() {
  const [tab, setTab] = useState<NavTab>(
    () => (localStorage.getItem("nexora.tab") as NavTab) || "chat",
  );
  const [theme, setTheme] = useState<ThemeMode>(
    () => (localStorage.getItem("nexora.theme") as ThemeMode) || "light",
  );
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [backend, setBackend] = useState<BackendStatus>("Stopped");
  const [newChatSignal, setNewChatSignal] = useState(0);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("nexora.theme", theme);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem("nexora.tab", tab);
  }, [tab]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "x") {
        e.preventDefault();
        void api.cancelRun();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    api.getSystemStatus().then(setStatus).catch(() => {});
    const poll = () => api.getBackendStatus().then(setBackend).catch(() => {});
    void poll();
    const timer = window.setInterval(() => void poll(), 1500);
    return () => window.clearInterval(timer);
  }, []);

  const isCompanion = new URLSearchParams(window.location.search).get("window") === "companion";
  if (isCompanion) {
    return <CompanionView />;
  }

  const cycleTheme = () => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  };

  return (
    <div className="app-root">
      {/* MODULAR TOP TITLE BAR */}
      <header className="modular-topbar">
        <div className="topbar-left">
          <button
            onClick={() => setTab("chat")}
            style={{
              background: "transparent",
              border: "none",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              cursor: "pointer",
              color: "var(--text)",
              padding: "0 4px",
            }}
            title="NEXORA Home"
          >
            <NexoraLogo size={24} />
            <strong style={{ fontSize: "14px", letterSpacing: "0.03em" }}>NEXORA</strong>
          </button>

          <div className="topbar-divider" />

          <button
            className="btn highlight"
            style={{ height: "32px", padding: "0 12px", display: "inline-flex", alignItems: "center", gap: "5px" }}
            onClick={() => {
              setTab("chat");
              setNewChatSignal((n) => n + 1);
            }}
            title="New chat"
          >
            <IconPlus />
            <span>New</span>
          </button>
        </div>

        <div className="topbar-right">
          <button
            className="btn secondary"
            style={{ height: "32px", padding: "0 12px", display: "inline-flex", alignItems: "center", gap: "8px" }}
            onClick={() => setTab("models")}
            title="Open models"
          >
            <span
              style={{
                width: "8px",
                height: "8px",
                borderRadius: "999px",
                background: statusColor(backend),
                border: "1px solid var(--border)",
              }}
            />
            <span>{statusLabel(backend)}</span>
          </button>

          <button
            className="icon-btn"
            title="Toggle Companion Window"
            onClick={() => void api.toggleCompanionWindow()}
          >
            <IconCompanion />
          </button>

          <button
            className="btn secondary"
            style={{ height: "32px", padding: "0 10px" }}
            onClick={cycleTheme}
            title="Switch Light / Dark Theme"
          >
            {theme === "dark" ? "Light" : "Dark"}
          </button>
        </div>
      </header>

      {/* WORKSPACE BODY: Left Rail + Active View */}
      <div className="workspace-body">
        <nav className="icon-rail" aria-label="Primary Navigation">
          <button
            className={`rail-btn ${tab === "chat" ? "active" : ""}`}
            title="Chat"
            onClick={() => setTab("chat")}
          >
            <IconChat />
          </button>
          <button
            className={`rail-btn ${tab === "tasks" ? "active" : ""}`}
            title="Tasks"
            onClick={() => setTab("tasks")}
          >
            <IconTasks />
          </button>
          <button
            className={`rail-btn ${tab === "mcp" ? "active" : ""}`}
            title="MCP"
            onClick={() => setTab("mcp")}
          >
            <IconMcp />
          </button>
          <button
            className={`rail-btn ${tab === "skills" ? "active" : ""}`}
            title="Skills"
            onClick={() => setTab("skills")}
          >
            <IconSkills />
          </button>
          <button
            className={`rail-btn ${tab === "models" ? "active" : ""}`}
            title="Models"
            onClick={() => setTab("models")}
          >
            <IconModels />
          </button>
          <button
            className={`rail-btn ${tab === "tools" ? "active" : ""}`}
            title="Tools Marketplace"
            onClick={() => setTab("tools")}
          >
            <IconTools />
          </button>

          <div style={{ flex: 1 }} />

          <button
            className={`rail-btn ${tab === "settings" ? "active" : ""}`}
            title="Settings"
            onClick={() => setTab("settings")}
          >
            <IconSettings />
          </button>
        </nav>

        <main className="main-pane">
          {tab === "chat" && <ChatView newChatSignal={newChatSignal} />}
          {tab === "tasks" && <TasksView />}
          {tab === "mcp" && <McpView />}
          {tab === "skills" && <SkillsView />}
          {tab === "models" && <ModelsView />}
          {tab === "tools" && <ToolsView />}
          {tab === "settings" && (
            <SettingsView status={status} theme={theme} onThemeChange={setTheme} />
          )}
        </main>
      </div>
    </div>
  );
}
