import type { SystemStatus, ThemeMode } from "../types";

interface SettingsViewProps {
  status: SystemStatus | null;
  theme: ThemeMode;
  onThemeChange: (theme: ThemeMode) => void;
}

export function SettingsView({ status, theme, onThemeChange }: SettingsViewProps) {
  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto" }}>
      <h2 style={{ margin: 0 }}>Settings & System Diagnostics</h2>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Theme</strong>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          {(["dark", "light", "high-contrast"] as ThemeMode[]).map((mode) => (
            <button
              key={mode}
              className={`btn ${theme === mode ? "" : "secondary"}`}
              onClick={() => onThemeChange(mode)}
            >
              {mode}
            </button>
          ))}
        </div>
      </section>

      {status && (
        <section className="card" style={{ display: "grid", gap: "0.4rem", fontSize: "0.9rem" }}>
          <strong>Runtime Environment</strong>
          <div>App: {status.app_name} v{status.version}</div>
          <div>Platform: {status.os} ({status.arch})</div>
          <div>Data Dir: <code>{status.data_dir}</code></div>
          <div>Models Dir: <code>{status.models_dir}</code></div>
          <div>Workspace Dir: <code>{status.workspace_dir}</code></div>
        </section>
      )}
    </div>
  );
}
