import { useState } from "react";
import type { NexoraClient } from "../api";
import type { AuthSessionResponse } from "../types";
import { NexoraLogo } from "./Icons";
import type { ThemeMode } from "./Topbar";

interface AuthGateProps {
  client: NexoraClient;
  baseUrl: string;
  needsSetup: boolean;
  theme: ThemeMode;
  initialError: string | null;
  onSaveBaseUrl: (url: string) => void;
  onToggleTheme: () => void;
  onAuthSuccess: (session: AuthSessionResponse) => void;
}

export function AuthGate({
  client,
  baseUrl,
  needsSetup,
  theme,
  initialError,
  onSaveBaseUrl,
  onToggleTheme,
  onAuthSuccess,
}: AuthGateProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [draftUrl, setDraftUrl] = useState(baseUrl);
  const [showServer, setShowServer] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(initialError);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) {
      setError("Enter both username and password.");
      return;
    }
    setError(null);
    setBusy(true);
    try {
      const autoDevice = navigator.userAgent.includes("Windows")
        ? "Windows Desktop"
        : navigator.userAgent.includes("Linux")
          ? "Linux Client"
          : "Desktop Client";
      const session = needsSetup
        ? await client.authSetup(username.trim(), password, autoDevice)
        : await client.authLogin(username.trim(), password, autoDevice);
      setPassword("");
      onAuthSuccess(session);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="app-shell"
      style={{
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
        background: "var(--bg)",
      }}
    >
      <div className="loading-card" style={{ maxWidth: 420 }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div className="row" style={{ gap: 10 }}>
            <NexoraLogo size={36} />
            <div>
              <div style={{ fontWeight: 800, fontSize: 17 }}>NEXORA</div>
              <div className="muted" style={{ fontSize: 12 }}>
                {needsSetup ? "Create Owner Account" : "Sign in to your workspace"}
              </div>
            </div>
          </div>
          <button type="button" className="btn" onClick={onToggleTheme}>
            {theme === "dark" ? "Light" : "Dark"}
          </button>
        </div>

        {(error || initialError) && (
          <div className="error-banner">{error || initialError}</div>
        )}

        <form
          onSubmit={(e) => void handleSubmit(e)}
          style={{ display: "flex", flexDirection: "column", gap: 10 }}
        >
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>
              {needsSetup ? "Username" : "Username or Email"}
            </div>
            <input
              id="auth-username"
              className="neo-input"
              autoFocus
              autoComplete="username"
              placeholder={needsSetup ? "Enter username" : "Username or email"}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Password</div>
            <input
              id="auth-password"
              className="neo-input"
              type="password"
              autoComplete={needsSetup ? "new-password" : "current-password"}
              placeholder={needsSetup ? "Create password (min 6 chars)" : "Enter password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          <button className="btn btn-yellow" type="submit" disabled={busy} style={{ justifyContent: "center", padding: "9px 14px", fontSize: 13 }}>
            {busy
              ? "Authenticating..."
              : needsSetup
                ? "Create Owner Account & Enter"
                : "Sign In"}
          </button>
        </form>

        <div className="row" style={{ justifyContent: "space-between", marginTop: 2 }}>
          <button
            type="button"
            className="btn"
            style={{ fontSize: 11, padding: "4px 8px" }}
            onClick={() => setShowServer((v) => !v)}
          >
            {showServer ? "Hide Server URL" : "Server URL"}
          </button>
          <span className="muted" style={{ fontSize: 11 }}>
            {needsSetup
              ? "First-run setup · Self-registration locks after Owner creation"
              : "Registered accounts only"}
          </span>
        </div>

        {showServer && (
          <div className="row" style={{ marginTop: 4 }}>
            <input
              className="neo-input"
              style={{ flex: 1 }}
              value={draftUrl}
              onChange={(e) => setDraftUrl(e.target.value)}
              placeholder="http://127.0.0.1:8420"
            />
            <button
              type="button"
              className="btn btn-blue"
              onClick={() => onSaveBaseUrl(draftUrl)}
            >
              Save
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
