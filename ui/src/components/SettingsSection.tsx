import { useEffect, useMemo, useState } from "react";
import type { NexoraClient } from "../api";
import type {
  AuthMeResponse,
  AuthSessionResponse,
  CombinedLearning,
  MemoryItem,
  PolicyRule,
  UserAccount,
  UserRole,
} from "../types";
import { formatCompactCount } from "../utils/modelFormat";
import type { BackendMode } from "../utils/tauriBridge";
import type { ThemeMode } from "./Topbar";

type SettingsSubSection = "account" | "connection" | "appearance" | "brain";

interface SettingsSectionProps {
  client: NexoraClient;
  baseUrl: string;
  backendMode: BackendMode;
  modeBusy: boolean;
  token: string;
  wsConnected: boolean;
  theme: ThemeMode;
  memories: MemoryItem[];
  learning: CombinedLearning | null;
  rules: PolicyRule[];
  authMe: AuthMeResponse | null;
  needsSetup: boolean;
  error: string | null;
  onSwitchBackendMode: (mode: BackendMode, remoteUrl?: string) => Promise<void>;
  onSaveConnection: (url: string, token: string) => void;
  onAuthSuccess: (session: AuthSessionResponse) => void;
  onSignOut: () => Promise<void>;
  onSetTheme: (theme: ThemeMode) => void;
  onRefresh: () => Promise<void>;
}

export function SettingsSection({
  client,
  baseUrl,
  backendMode,
  modeBusy,
  token,
  wsConnected,
  theme,
  memories,
  learning,
  rules,
  authMe,
  needsSetup,
  error,
  onSwitchBackendMode,
  onSaveConnection,
  onAuthSuccess,
  onSignOut,
  onSetTheme,
  onRefresh,
}: SettingsSectionProps) {
  const [section, setSection] = useState<SettingsSubSection>("account");
  const [draftUrl, setDraftUrl] = useState(baseUrl);
  const [draftToken, setDraftToken] = useState(token);
  const [newMemory, setNewMemory] = useState("");
  const [authUsername, setAuthUsername] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [deviceName, setDeviceName] = useState("Windows Desktop");
  const [authError, setAuthError] = useState<string | null>(null);
  const [adminUsers, setAdminUsers] = useState<UserAccount[]>([]);
  const [newUserUsername, setNewUserUsername] = useState("");
  const [newUserEmail, setNewUserEmail] = useState("");
  const [newUserPassword, setNewUserPassword] = useState("");
  const [newUserRole, setNewUserRole] = useState<UserRole>("user");
  const [calMonth, setCalMonth] = useState(() => {
    const now = new Date();
    return { year: now.getFullYear(), month: now.getMonth() };
  });
  const [selectedDay, setSelectedDay] = useState<string | null>(null);

  const isAdmin =
    authMe?.user.role === "owner" || authMe?.user.role === "admin";

  const dailyMap = useMemo(() => {
    const map = new Map<string, number>();
    for (const entry of authMe?.daily_tokens ?? []) {
      map.set(entry.day, entry.tokens);
    }
    return map;
  }, [authMe?.daily_tokens]);

  const calendarCells = useMemo(() => {
    const first = new Date(calMonth.year, calMonth.month, 1);
    const startOffset = first.getDay();
    const daysInMonth = new Date(calMonth.year, calMonth.month + 1, 0).getDate();
    const cells: Array<{ key: string; dayNum: number | null; dayKey: string | null }> = [];
    for (let i = 0; i < startOffset; i++) {
      cells.push({ key: `pad-${i}`, dayNum: null, dayKey: null });
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const mm = String(calMonth.month + 1).padStart(2, "0");
      const dd = String(d).padStart(2, "0");
      cells.push({
        key: `${calMonth.year}-${mm}-${dd}`,
        dayNum: d,
        dayKey: `${calMonth.year}-${mm}-${dd}`,
      });
    }
    return cells;
  }, [calMonth]);

  const todayKey = useMemo(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  }, []);

  const maxDailyTokens = useMemo(() => {
    let max = 0;
    for (const v of dailyMap.values()) {
      if (v > max) max = v;
    }
    return max;
  }, [dailyMap]);

  useEffect(() => {
    if (section === "account" && isAdmin && token) {
      void client
        .adminListUsers()
        .then(setAdminUsers)
        .catch(() => setAdminUsers([]));
    }
  }, [client, isAdmin, section, token]);

  return (
    <div className="tasks-split">
      <aside className="tasks-list-pane">
        <strong>Settings</strong>
        {(
          [
            [
              "account",
              "Account & Personalization",
              authMe ? `${authMe.user.username} · ${memories.length} memories` : "Sign in",
            ],
            ["connection", "Backend Connection", wsConnected ? "WS Live" : "Token / URL"],
            ["appearance", "Appearance", theme],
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
        {authError && <div className="error-banner">{authError}</div>}

        {section === "account" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="neo-card">
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>
                  {needsSetup
                    ? "Initial Owner Setup"
                    : authMe && authMe.user.id !== "default"
                      ? `Signed in as ${authMe.user.username}`
                      : "Sign In (Multi-User Isolation)"}
                </strong>
                {authMe && (
                  <div className="row" style={{ gap: 6 }}>
                    {authMe.user.id !== "default" && (
                      <span
                        className="tag tag-auto"
                        title={`All-time: ${authMe.user.tokens_used.toLocaleString()} tokens`}
                      >
                        {authMe.user.today_tokens_used.toLocaleString()} today
                      </span>
                    )}
                    <span className="tag tag-yellow">{authMe.user.role.toUpperCase()}</span>
                  </div>
                )}
              </div>

              {(!authMe || authMe.user.id === "default") && (
                <form
                  className="row"
                  style={{ marginTop: 12 }}
                  onSubmit={(e) => {
                    e.preventDefault();
                    setAuthError(null);
                    const req = needsSetup
                      ? client.authSetup(authUsername, authPassword, deviceName)
                      : client.authLogin(authUsername, authPassword, deviceName);
                    void req
                      .then((session) => {
                        setAuthPassword("");
                        onAuthSuccess(session);
                      })
                      .catch((err) =>
                        setAuthError(err instanceof Error ? err.message : String(err)),
                      );
                  }}
                >
                  <input
                    className="neo-input"
                    style={{ maxWidth: 180 }}
                    placeholder="Username"
                    value={authUsername}
                    onChange={(e) => setAuthUsername(e.target.value)}
                  />
                  <input
                    className="neo-input"
                    type="password"
                    style={{ maxWidth: 180 }}
                    placeholder="Password (min 6 chars)"
                    value={authPassword}
                    onChange={(e) => setAuthPassword(e.target.value)}
                  />
                  <input
                    className="neo-input"
                    style={{ maxWidth: 180 }}
                    placeholder="Device name"
                    value={deviceName}
                    onChange={(e) => setDeviceName(e.target.value)}
                  />
                  <button className="btn btn-blue" type="submit">
                    {needsSetup ? "Create Owner Account" : "Sign In"}
                  </button>
                </form>
              )}

              {authMe && authMe.user.id !== "default" && (
                <div className="row" style={{ marginTop: 12, justifyContent: "space-between" }}>
                  <div className="muted">
                    {authMe.user.email && (
                      <>
                        <span>{authMe.user.email}</span> ·{" "}
                      </>
                    )}
                    Isolated store: <code>users/{authMe.user.username.toLowerCase()}/user.db</code>
                  </div>
                  <button className="btn btn-red" onClick={() => void onSignOut()}>
                    Sign Out
                  </button>
                </div>
              )}
            </div>

            {authMe && authMe.user.id !== "default" && (
              <div className="neo-card">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <div>
                    <strong>Daily Token Usage</strong>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {selectedDay
                        ? `${selectedDay}: ${(dailyMap.get(selectedDay) ?? 0).toLocaleString()} tokens`
                        : `Today (${todayKey}): ${authMe.user.today_tokens_used.toLocaleString()} tokens · All-time: ${authMe.user.tokens_used.toLocaleString()}`}
                    </div>
                  </div>
                  <div className="row" style={{ gap: 6 }}>
                    <button
                      type="button"
                      className="btn"
                      onClick={() =>
                        setCalMonth((prev) =>
                          prev.month === 0
                            ? { year: prev.year - 1, month: 11 }
                            : { year: prev.year, month: prev.month - 1 },
                        )
                      }
                    >
                      ◀
                    </button>
                    <strong style={{ fontSize: 13, minWidth: 115, textAlign: "center" }}>
                      {new Date(calMonth.year, calMonth.month, 1).toLocaleString(undefined, {
                        month: "long",
                        year: "numeric",
                      })}
                    </strong>
                    <button
                      type="button"
                      className="btn"
                      onClick={() =>
                        setCalMonth((prev) =>
                          prev.month === 11
                            ? { year: prev.year + 1, month: 0 }
                            : { year: prev.year, month: prev.month + 1 },
                        )
                      }
                    >
                      ▶
                    </button>
                  </div>
                </div>

                <div className="token-calendar-grid">
                  {["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((wd) => (
                    <div key={wd} className="token-cal-head">
                      {wd}
                    </div>
                  ))}
                  {calendarCells.map((cell) => {
                    if (!cell.dayKey || cell.dayNum === null) {
                      return <div key={cell.key} className="token-cal-cell empty" />;
                    }
                    const count = dailyMap.get(cell.dayKey) ?? 0;
                    const ratio = maxDailyTokens > 0 ? count / maxDailyTokens : 0;
                    const lvl =
                      count === 0 ? "" : ratio >= 0.66 ? "lvl-3" : ratio >= 0.3 ? "lvl-2" : "lvl-1";
                    const isToday = cell.dayKey === todayKey;
                    return (
                      <button
                        key={cell.key}
                        type="button"
                        className={`token-cal-cell ${lvl} ${isToday ? "today" : ""}`}
                        title={`${cell.dayKey}: ${count.toLocaleString()} tokens`}
                        onClick={() => setSelectedDay(cell.dayKey)}
                      >
                        <span className="token-cal-day">{cell.dayNum}</span>
                        <span className="token-cal-val">
                          {count > 0 ? formatCompactCount(count) : "—"}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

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

            {authMe && authMe.user.id !== "default" && (
              <div className="neo-card">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>Paired Devices ({authMe.devices.length})</strong>
                  <button
                    className="btn btn-blue"
                    onClick={() =>
                      void client
                        .pairDevice(deviceName || "Local Client")
                        .then(onRefresh)
                        .catch((err) =>
                          setAuthError(err instanceof Error ? err.message : String(err)),
                        )
                    }
                  >
                    Pair This Device
                  </button>
                </div>
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                  {authMe.devices.length === 0 ? (
                    <div className="muted">No paired devices yet.</div>
                  ) : (
                    authMe.devices.map((d) => (
                      <div
                        key={d.id}
                        className="row"
                        style={{
                          justifyContent: "space-between",
                          padding: "8px 10px",
                          border: "1.5px solid var(--border)",
                          borderRadius: 8,
                        }}
                      >
                        <div>
                          <strong>{d.device_name}</strong> ·{" "}
                          <span className="muted">{d.platform}</span>
                          {d.revoked && <span className="tag">revoked</span>}
                        </div>
                        {!d.revoked && (
                          <button
                            className="btn btn-red"
                            onClick={() => void client.revokeDevice(d.id).then(onRefresh)}
                          >
                            Revoke
                          </button>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {isAdmin && (
              <div className="neo-card">
                <strong>Admin — User Management ({adminUsers.length})</strong>
                <form
                  className="row"
                  style={{ marginTop: 12 }}
                  onSubmit={(e) => {
                    e.preventDefault();
                    setAuthError(null);
                    void client
                      .adminCreateUser(
                        newUserUsername,
                        newUserPassword,
                        newUserRole,
                        newUserEmail,
                      )
                      .then(() => {
                        setNewUserUsername("");
                        setNewUserEmail("");
                        setNewUserPassword("");
                        return client.adminListUsers().then(setAdminUsers);
                      })
                      .catch((err) =>
                        setAuthError(err instanceof Error ? err.message : String(err)),
                      );
                  }}
                >
                  <input
                    className="neo-input"
                    style={{ maxWidth: 150 }}
                    placeholder="New username"
                    value={newUserUsername}
                    onChange={(e) => setNewUserUsername(e.target.value)}
                  />
                  <input
                    className="neo-input"
                    style={{ maxWidth: 190 }}
                    placeholder="Email (optional)"
                    value={newUserEmail}
                    onChange={(e) => setNewUserEmail(e.target.value)}
                  />
                  <input
                    className="neo-input"
                    type="password"
                    style={{ maxWidth: 150 }}
                    placeholder="Password"
                    value={newUserPassword}
                    onChange={(e) => setNewUserPassword(e.target.value)}
                  />
                  <select
                    className="neo-select"
                    style={{ width: 120 }}
                    value={newUserRole}
                    onChange={(e) => setNewUserRole(e.target.value as UserRole)}
                  >
                    <option value="user">User</option>
                    <option value="admin">Admin</option>
                  </select>
                  <button className="btn btn-yellow" type="submit">
                    Create User
                  </button>
                </form>

                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                  {adminUsers.map((u) => (
                    <div
                      key={u.id}
                      className="row"
                      style={{
                        justifyContent: "space-between",
                        padding: "8px 10px",
                        border: "1.5px solid var(--border)",
                        borderRadius: 8,
                      }}
                    >
                      <div>
                        <strong>{u.username}</strong>{" "}
                        {u.email && <span className="muted">({u.email}) </span>}
                        <span className="tag tag-auto">{u.role}</span>{" "}
                        <span className="muted">
                          · {u.today_tokens_used.toLocaleString()} today
                        </span>{" "}
                        {u.disabled && <span className="tag">disabled</span>}
                      </div>
                      {u.role !== "owner" && (
                        <button
                          className="btn"
                          onClick={() =>
                            void client
                              .adminToggleUser(u.id, !u.disabled)
                              .then(() => client.adminListUsers().then(setAdminUsers))
                          }
                        >
                          {u.disabled ? "Enable" : "Disable"}
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {section === "connection" && (
          <div className="neo-card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <strong>Backend Connection (Hybrid Mode)</strong>
              <span className={`tag ${wsConnected ? "tag-yellow" : ""}`}>
                {wsConnected
                  ? "Authenticated · WS Live"
                  : token
                    ? "Token set · Connecting..."
                    : "Token required"}
              </span>
            </div>
            <div className="row" style={{ justifyContent: "space-between", marginTop: 12 }}>
              <span className="muted" style={{ fontSize: 12 }}>
                {backendMode === "local"
                  ? "Local Embedded (Frontend + Backend running locally)"
                  : "Remote URL (Frontend-only client connected to remote backend)"}
              </span>
              <div className="effort-bar" role="group" aria-label="Backend mode">
                <button
                  type="button"
                  className={`effort-btn ${backendMode === "remote" ? "active" : ""}`}
                  disabled={modeBusy}
                  onClick={() => void onSwitchBackendMode("remote", draftUrl)}
                >
                  Remote URL
                </button>
                <button
                  type="button"
                  className={`effort-btn ${backendMode === "local" ? "active" : ""}`}
                  disabled={modeBusy}
                  onClick={() => void onSwitchBackendMode("local")}
                >
                  Local Embedded
                </button>
              </div>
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
