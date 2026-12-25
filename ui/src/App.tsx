import { useEffect, useMemo, useRef, useState } from "react";
import { NexoraClient } from "./api";
import type {
  EventEnvelope,
  HealthResponse,
  Objective,
  ObjectiveDetail,
  OperatingMode,
} from "./types";

export function App() {
  const [baseUrl, setBaseUrl] = useState(
    () => localStorage.getItem("nexora_url") ?? "http://127.0.0.1:8420",
  );
  const [token, setToken] = useState(
    () => localStorage.getItem("nexora_token") ?? "",
  );
  const client = useMemo(
    () => new NexoraClient(baseUrl.replace(/\/$/, ""), token),
    [baseUrl, token],
  );

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [objectives, setObjectives] = useState<Objective[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ObjectiveDetail | null>(null);
  const [events, setEvents] = useState<EventEnvelope[]>([]);
  const [error, setError] = useState<string | null>(null);

  const [newTitle, setNewTitle] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newMode, setNewMode] = useState<OperatingMode>("supervised");

  const lastSeqRef = useRef(0);

  const saveConnection = () => {
    localStorage.setItem("nexora_url", baseUrl);
    localStorage.setItem("nexora_token", token);
    void refreshAll();
  };

  const refreshAll = async () => {
    setError(null);
    try {
      const h = await client.health();
      setHealth(h);
      if (!token) return;
      const list = await client.listObjectives();
      setObjectives(list);
      if (selectedId) {
        const d = await client.getObjectiveDetail(selectedId);
        setDetail(d);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  useEffect(() => {
    void refreshAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client]);

  useEffect(() => {
    if (!selectedId || !token) {
      setDetail(null);
      return;
    }
    void client
      .getObjectiveDetail(selectedId)
      .then(setDetail)
      .catch((e) => setError(String(e)));
  }, [client, selectedId, token]);

  // WebSocket live stream with sequence replay & deduplication
  useEffect(() => {
    if (!token) return;
    let closed = false;
    let ws: WebSocket | null = null;

    const connect = () => {
      if (closed) return;
      ws = new WebSocket(client.wsUrl(lastSeqRef.current));
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) setTimeout(connect, 2000);
      };
      ws.onmessage = (msg) => {
        try {
          const ev = JSON.parse(msg.data) as EventEnvelope;
          if (ev.sequence <= lastSeqRef.current) return;
          lastSeqRef.current = ev.sequence;
          setEvents((prev) => [ev, ...prev].slice(0, 100));
          void refreshAll();
        } catch {
          // ignore malformed frames
        }
      };
    };

    connect();
    return () => {
      closed = true;
      ws?.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, token]);

  const handleCreateObjective = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    try {
      const created = await client.createObjective({
        title: newTitle.trim(),
        description: newDesc.trim(),
        operating_mode: newMode,
        workspace_scope: "/workspace",
      });
      setNewTitle("");
      setNewDesc("");
      setSelectedId(created.id);
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleProposeDemoPlan = async () => {
    if (!detail) return;
    await client.proposePlan(detail.objective.id, "Initial structured plan", [
      {
        client_ref: "inspect",
        goal: "Inspect workspace state",
        description: "Verify target workspace and prerequisites",
        depends_on_refs: [],
      },
      {
        client_ref: "execute",
        goal: "Execute primary task",
        description: "Run scoped action after inspection",
        depends_on_refs: ["inspect"],
      },
    ]);
    await refreshAll();
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span>NEXORA 2.0</span>
          <span className="badge">{health ? `v${health.version}` : "offline"}</span>
          <span className={`badge ${wsConnected ? "ok" : "warn"}`}>
            {wsConnected ? "WS Live" : "WS Disconnected"}
          </span>
        </div>
        <div className="conn-bar">
          <input
            aria-label="Backend URL"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="http://127.0.0.1:8420"
            style={{ width: 200 }}
          />
          <input
            aria-label="API Token"
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="Bearer API token"
            style={{ width: 220 }}
          />
          <button className="primary" onClick={saveConnection}>
            Connect
          </button>
        </div>
      </header>

      <div className="main-grid">
        <aside className="sidebar">
          <form className="card" onSubmit={handleCreateObjective}>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>New Objective</div>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <input
                placeholder="Objective title"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
              />
              <textarea
                placeholder="Description & constraints"
                rows={2}
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
              />
              <select
                value={newMode}
                onChange={(e) => setNewMode(e.target.value as OperatingMode)}
              >
                <option value="supervised">Supervised</option>
                <option value="autopilot">Autopilot</option>
                <option value="collaborative">Collaborative</option>
                <option value="chat">Chat / Explain</option>
              </select>
              <button className="primary" type="submit" disabled={!token}>
                Create Objective
              </button>
            </div>
          </form>

          <div>
            <div className="muted" style={{ marginBottom: 6 }}>
              OBJECTIVES ({objectives.length})
            </div>
            {objectives.map((o) => (
              <div
                key={o.id}
                className={`obj-item ${selectedId === o.id ? "active" : ""}`}
                onClick={() => setSelectedId(o.id)}
              >
                <div style={{ fontWeight: 600, fontSize: 13 }}>{o.title}</div>
                <div className="row" style={{ marginTop: 4 }}>
                  <span className="badge">{o.status}</span>
                  <span className="muted">{o.operating_mode}</span>
                </div>
              </div>
            ))}
          </div>
        </aside>

        <main className="workspace">
          {error && (
            <div className="card" style={{ borderColor: "var(--danger)" }}>
              <strong>Error:</strong> {error}
            </div>
          )}

          {!detail ? (
            <div className="card">
              <div style={{ fontWeight: 600 }}>Command Center</div>
              <p className="muted">
                Connect with your backend token and select or create an objective to
                inspect plans, steps, approvals, and live durable events.
              </p>
            </div>
          ) : (
            <>
              <div className="card">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <div>
                    <h2 style={{ margin: 0, fontSize: 18 }}>{detail.objective.title}</h2>
                    <div className="muted" style={{ marginTop: 4 }}>
                      {detail.objective.description || "No description"} · v
                      {detail.objective.version}
                    </div>
                  </div>
                  <div className="row">
                    <span className="badge ok">{detail.objective.status}</span>
                    {detail.objective.status === "created" && (
                      <button className="primary" onClick={handleProposeDemoPlan}>
                        Propose Plan
                      </button>
                    )}
                    {detail.objective.status === "ready" && (
                      <button
                        className="primary"
                        onClick={() =>
                          client
                            .transitionObjective(
                              detail.objective.id,
                              "running",
                              "user started",
                            )
                            .then(refreshAll)
                        }
                      >
                        Start
                      </button>
                    )}
                    {detail.objective.status === "running" && (
                      <button
                        onClick={() =>
                          client
                            .transitionObjective(
                              detail.objective.id,
                              "paused",
                              "user paused",
                            )
                            .then(refreshAll)
                        }
                      >
                        Pause
                      </button>
                    )}
                    {detail.objective.status === "paused" && (
                      <button
                        className="primary"
                        onClick={() =>
                          client
                            .transitionObjective(
                              detail.objective.id,
                              "running",
                              "user resumed",
                            )
                            .then(refreshAll)
                        }
                      >
                        Resume
                      </button>
                    )}
                    {!["completed", "cancelled", "failed"].includes(
                      detail.objective.status,
                    ) && (
                      <button
                        className="danger"
                        onClick={() =>
                          client
                            .transitionObjective(
                              detail.objective.id,
                              "cancelled",
                              "user cancelled",
                            )
                            .then(refreshAll)
                        }
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </div>
              </div>

              <div className="card">
                <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                  <strong>Plan & Steps ({detail.steps.length})</strong>
                  {detail.objective.status === "awaiting_plan_approval" &&
                    detail.plans.length > 0 && (
                      <button
                        className="primary"
                        onClick={() =>
                          client
                            .approvePlan(
                              detail.objective.id,
                              detail.plans[detail.plans.length - 1].id,
                            )
                            .then(refreshAll)
                        }
                      >
                        Approve Plan v{detail.plans[detail.plans.length - 1].version}
                      </button>
                    )}
                </div>
                {detail.steps.length === 0 ? (
                  <div className="muted">No plan proposed yet.</div>
                ) : (
                  detail.steps.map((s) => (
                    <div
                      key={s.id}
                      className="row"
                      style={{
                        justifyContent: "space-between",
                        padding: "8px 0",
                        borderBottom: "1px solid var(--border)",
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 500 }}>{s.goal}</div>
                        <div className="muted">
                          {s.description} · risk: {s.risk_tier}
                        </div>
                      </div>
                      <span className="badge">{s.status}</span>
                    </div>
                  ))
                )}
              </div>

              {detail.approvals.length > 0 && (
                <div className="card">
                  <strong>Approvals</strong>
                  {detail.approvals.map((a) => (
                    <div
                      key={a.id}
                      className="row"
                      style={{
                        justifyContent: "space-between",
                        padding: "8px 0",
                        borderBottom: "1px solid var(--border)",
                      }}
                    >
                      <div>
                        <div>
                          <strong>{a.action_summary}</strong> → <code>{a.target}</code>
                        </div>
                        <div className="muted">
                          Risk: {a.risk_tier} · Policy: {a.matched_policy} ·{" "}
                          {a.consequences}
                        </div>
                      </div>
                      {a.status === "pending" ? (
                        <div className="row">
                          <button
                            className="primary"
                            onClick={() =>
                              client.decideApproval(a.id, true).then(refreshAll)
                            }
                          >
                            Approve
                          </button>
                          <button
                            className="danger"
                            onClick={() =>
                              client.decideApproval(a.id, false).then(refreshAll)
                            }
                          >
                            Reject
                          </button>
                        </div>
                      ) : (
                        <span className="badge">{a.status}</span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          <div className="card">
            <strong>Durable Event Stream ({events.length})</strong>
            <div style={{ maxHeight: 240, overflowY: "auto", marginTop: 8 }}>
              {events.length === 0 ? (
                <div className="muted">Waiting for events...</div>
              ) : (
                events.map((ev) => (
                  <div key={ev.event_id} className="event-row">
                    <span>#{ev.sequence}</span> <strong>{ev.event_type}</strong>{" "}
                    <span className="muted">
                      [{ev.aggregate_type}:{ev.aggregate_id.slice(0, 8)}]
                    </span>{" "}
                    <span className="muted">{JSON.stringify(ev.payload)}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
