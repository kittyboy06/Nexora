import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { SystemStatus, ThemeMode } from "../types";

interface SettingsViewProps {
  status: SystemStatus | null;
  theme: ThemeMode;
  onThemeChange: (theme: ThemeMode) => void;
}

export function SettingsView({ status, theme, onThemeChange }: SettingsViewProps) {
  const [logs, setLogs] = useState<string[]>([]);
  const [logError, setLogError] = useState<string | null>(null);
  const [opsStatus, setOpsStatus] = useState<string | null>(null);

  const loadLogs = () => {
    setLogError(null);
    api.getAppLogs(200).then(setLogs).catch((e) => setLogError(String(e)));
  };

  useEffect(() => {
    loadLogs();
  }, []);

  const handleClearLogs = async () => {
    await api.clearLogs();
    setLogs([]);
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto", alignContent: "start" }}>
      <h2 style={{ margin: 0 }}>Settings & System Diagnostics</h2>

      <section className="neo-card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Theme</strong>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          {(["light", "dark", "high-contrast"] as ThemeMode[]).map((mode) => (
            <button
              key={mode}
              className={`btn ${theme === mode ? "highlight" : "secondary"}`}
              onClick={() => onThemeChange(mode)}
            >
              {mode}
            </button>
          ))}
        </div>
      </section>

      {status && (
        <section className="neo-card" style={{ display: "grid", gap: "0.4rem", fontSize: "0.9rem" }}>
          <strong>Runtime Environment</strong>
          <div>App: {status.app_name} v{status.version}</div>
          <div>Platform: {status.os} ({status.arch})</div>
          <div>Data Dir: <code>{status.data_dir}</code></div>
          <div>Models Dir: <code>{status.models_dir}</code></div>
          <div>Workspace Dir: <code>{status.workspace_dir}</code></div>
        </section>
      )}

      <section className="neo-card" style={{ display: "grid", gap: "0.75rem" }}>
        <strong>Backup & Diagnostics</strong>
        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <button
            className="btn highlight"
            onClick={() => {
              setOpsStatus(null);
              void api
                .runBackup()
                .then((dir) => setOpsStatus(`Backup saved to ${dir}`))
                .catch((e) => setOpsStatus(`Backup failed: ${String(e)}`));
            }}
          >
            Create Backup
          </button>
          <button
            className="btn secondary"
            onClick={() => {
              setOpsStatus(null);
              void api
                .exportDiagnostics()
                .then((json) => {
                  void navigator.clipboard?.writeText(json);
                  setOpsStatus("Sanitized diagnostics copied to clipboard.");
                })
                .catch((e) => setOpsStatus(`Diagnostics failed: ${String(e)}`));
            }}
          >
            Export Diagnostics
          </button>
        </div>
        {opsStatus && <div style={{ fontSize: "12.5px", fontFamily: "monospace" }}>{opsStatus}</div>}
      </section>

      <section className="neo-card" style={{ display: "grid", gap: "0.75rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <strong>Application Logs (Secret-Scrubbed)</strong>
          <div style={{ display: "flex", gap: "8px" }}>
            <button className="btn secondary" onClick={loadLogs}>
              Refresh
            </button>
            <button className="btn danger" onClick={() => void handleClearLogs()}>
              Clear
            </button>
          </div>
        </div>

        {logError && <div style={{ color: "var(--danger)", fontSize: "13px" }}>{logError}</div>}

        <pre
          style={{
            background: "var(--surface-2)",
            border: "1.5px solid var(--border)",
            borderRadius: "8px",
            padding: "10px 12px",
            margin: 0,
            maxHeight: "260px",
            overflowY: "auto",
            fontSize: "12px",
            whiteSpace: "pre-wrap",
          }}
        >
          {logs.length === 0 ? "No log entries yet." : logs.join("\n")}
        </pre>
      </section>
    </div>
  );
}
