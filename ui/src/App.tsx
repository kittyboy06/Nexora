import { useEffect, useMemo, useRef, useState } from "react";
import { NexoraClient } from "./api";
import {
  IconChat,
  IconMcp,
  IconModels,
  IconSettings,
  IconSkills,
  IconTasks,
  IconTools,
  NexoraLogo,
} from "./components/Icons";
import type {
  Conversation,
  EventEnvelope,
  HealthResponse,
  MemoryItem,
  Objective,
  ObjectiveDetail,
  OperatingMode,
  PolicyRule,
  SidecarStatus,
} from "./types";

type NavTab = "chat" | "tasks" | "mcp" | "skills" | "models" | "tools" | "settings";
type ThemeMode = "light" | "dark" | "high-contrast";

export function App() {
  const [tab, setTab] = useState<NavTab>("chat");
  const [theme, setTheme] = useState<ThemeMode>(
    () => (localStorage.getItem("nexora_theme") as ThemeMode) ?? "light",
  );
  const [baseUrl, setBaseUrl] = useState(
    () => localStorage.getItem("nexora_url") ?? "http://127.0.0.1:8420",
  );
  const [token, setToken] = useState(
    () => localStorage.getItem("nexora_token") ?? "",
  );
  const [draftUrl, setDraftUrl] = useState(baseUrl);
  const [draftToken, setDraftToken] = useState(token);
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
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [rules, setRules] = useState<PolicyRule[]>([]);
  const [sidecar, setSidecar] = useState<SidecarStatus | null>(null);
  const [newMemory, setNewMemory] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [chatInput, setChatInput] = useState("");
  const [taskSearch, setTaskSearch] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newMode, setNewMode] = useState<OperatingMode>("supervised");
  const [showNewComposer, setShowNewComposer] = useState(false);

  const lastSeqRef = useRef(0);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("nexora_theme", theme);
  }, [theme]);

  const saveConnection = (e?: React.FormEvent) => {
    e?.preventDefault();
    const cleanUrl = draftUrl.trim().replace(/\/$/, "");
    const cleanToken = draftToken.trim();
    localStorage.setItem("nexora_url", cleanUrl);
    localStorage.setItem("nexora_token", cleanToken);
    setBaseUrl(cleanUrl);
    setToken(cleanToken);
  };

  const refreshAll = async () => {
    setError(null);
    try {
      const h = await client.health();
      setHealth(h);
      if (!token) return;
      const [list, convs, mems, polRules, sc] = await Promise.all([
        client.listObjectives(),
        client.listConversations(),
        client.listMemories(),
        client.listRules(),
        client.modelsStatus(),
      ]);
      setObjectives(list);
      setConversations(convs);
      setMemories(mems);
      setRules(polRules);
      setSidecar(sc);
      if (selectedId) {
        const d = await client.getObjectiveDetail(selectedId);
        setDetail(d);
      }
    } catch (e) {
      setHealth(null);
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
          setEvents((prev) => [ev, ...prev].slice(0, 150));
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

  const createAndOpenTask = async (title: string, description: string) => {
    if (!token) {
      setError("Set your Backend API Token in Settings to create tasks.");
      setTab("settings");
      return;
    }
    try {
      const created = await client.createObjective({
        title: title.trim(),
        description: description.trim(),
        operating_mode: newMode,
        workspace_scope: ".",
      });
      // Persist user message to Conversation Archive (M3)
      const conv = await client.createConversation(created.title);
      await client.appendMessage(conv.id, "user", description.trim() || title.trim(), created.id);
      // Automatically propose an initial structured plan so the task is immediately actionable
      await client.proposePlan(created.id, "Initial structured plan", [
        {
          client_ref: "inspect",
          goal: `Inspect workspace for: ${created.title}`,
          description: "List workspace files and verify prerequisites",
          depends_on_refs: [],
        },
        {
          client_ref: "execute",
          goal: `Complete: ${created.title}`,
          description: created.description || "Execute and verify evidence",
          depends_on_refs: ["inspect"],
        },
      ]);
      if (newMode === "autopilot") {
        await client.runObjective(created.id);
      }
      setNewTitle("");
      setNewDesc("");
      setShowNewComposer(false);
      setSelectedId(created.id);
      setTab("tasks");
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
        description: "List workspace files and verify prerequisites",
        depends_on_refs: [],
      },
      {
        client_ref: "execute",
        goal: "Synthesize findings",
        description: "Verify evidence and report completion",
        depends_on_refs: ["inspect"],
      },
    ]);
    await refreshAll();
  };

  const filteredObjectives = objectives.filter((o) =>
    o.title.toLowerCase().includes(taskSearch.toLowerCase()),
  );

  const isOnline = health?.status === "ok";

  return (
    <div className="app-shell">
      {/* Top Bar */}
      <header className="topbar">
        <div className="topbar-left">
          <div className="logo-mark">
            <NexoraLogo size={24} />
            <span>NEXORA</span>
          </div>
          <span className="divider-v" />
          <button
            className="btn btn-yellow"
            onClick={() => {
              setTab("tasks");
              setSelectedId(null);
              setShowNewComposer(true);
            }}
          >
            + New
          </button>
        </div>

        <div className="topbar-right">
          <button className="btn" onClick={() => void refreshAll()}>
            <span className={`status-dot ${isOnline ? "online" : ""}`} />
            {isOnline ? "Online" : "Offline"}
          </button>
          <button
            className="btn"
            title="Live Event Stream & Diagnostics"
            onClick={() => setTab("settings")}
          >
            {wsConnected ? "WS Live" : "Settings"}
          </button>
          <button
            className="btn"
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          >
            {theme === "dark" ? "Light" : "Dark"}
          </button>
        </div>
      </header>

      <div className="body-layout">
        {/* Left Navigation Rail */}
        <nav className="icon-rail" aria-label="Primary navigation">
          <div className="rail-group">
            <button
              className={`rail-btn ${tab === "chat" ? "active" : ""}`}
              title="Chat / Command Center"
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
              title="MCP & Vault"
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
              title="Models (llama.cpp)"
              onClick={() => setTab("models")}
            >
              <IconModels />
            </button>
            <button
              className={`rail-btn ${tab === "tools" ? "active" : ""}`}
              title="Tools"
              onClick={() => setTab("tools")}
            >
              <IconTools />
            </button>
          </div>

          <div className="rail-group">
            <button
              className={`rail-btn ${tab === "settings" ? "active" : ""}`}
              title="Settings & Diagnostics"
              onClick={() => setTab("settings")}
            >
              <IconSettings />
            </button>
          </div>
        </nav>

        {/* Main View */}
        <main className="content-area">
          {tab === "chat" && (
            <div className="chat-screen">
              <div className="chat-hero">
                <div className="hero-title">
                  <NexoraLogo size={52} />
                  <div>
                    <div style={{ fontSize: 22, fontWeight: 800 }}>NEXORA</div>
                    <div className="muted">Local autonomous intelligence</div>
                  </div>
                </div>

                <div className="hero-grid">
                  <button
                    className="prompt-card"
                    onClick={() =>
                      void createAndOpenTask(
                        "Organize Workspace",
                        "Inspect and organize files in my workspace",
                      )
                    }
                  >
                    <span className="tag tag-workspace">WORKSPACE</span>
                    <div style={{ fontWeight: 700, marginTop: 8 }}>
                      Organize Workspace
                    </div>
                    <div className="muted" style={{ marginTop: 4 }}>
                      Organize files in my workspace
                    </div>
                  </button>

                  <button
                    className="prompt-card"
                    onClick={() =>
                      void createAndOpenTask(
                        "Search Knowledge",
                        "Search my indexed notes and summarize key architecture decisions",
                      )
                    }
                  >
                    <span className="tag tag-memory">MEMORY &amp; RAG</span>
                    <div style={{ fontWeight: 700, marginTop: 8 }}>
                      Search Knowledge
                    </div>
                    <div className="muted" style={{ marginTop: 4 }}>
                      Search my indexed notes and summarize key architecture decisions
                    </div>
                  </button>

                  <button
                    className="prompt-card"
                    onClick={() =>
                      void createAndOpenTask(
                        "Run Governed Command",
                        "Check the workspace directory and run diagnostics",
                      )
                    }
                  >
                    <span className="tag tag-auto">AUTOMATION</span>
                    <div style={{ fontWeight: 700, marginTop: 8 }}>
                      Run Governed Command
                    </div>
                    <div className="muted" style={{ marginTop: 4 }}>
                      Check the workspace directory and run diagnostics
                    </div>
                  </button>

                  <button
                    className="prompt-card"
                    onClick={() =>
                      void createAndOpenTask(
                        "Local Code Research",
                        "Read and summarize local documentation safely",
                      )
                    }
                  >
                    <span className="tag tag-research">RESEARCH</span>
                    <div style={{ fontWeight: 700, marginTop: 8 }}>
                      Local Code Research
                    </div>
                    <div className="muted" style={{ marginTop: 4 }}>
                      Read and summarize local documentation safely
                    </div>
                  </button>
                </div>
              </div>

              <form
                className="composer-dock"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!chatInput.trim()) return;
                  const text = chatInput.trim();
                  setChatInput("");
                  void createAndOpenTask(text, text);
                }}
              >
                <input
                  id="chat-composer-input"
                  name="chatPrompt"
                  placeholder="Ask NEXORA anything..."
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                />
                <span className="btn" style={{ cursor: "default" }}>
                  {isOnline ? "Ready" : "Idle"}
                </span>
                <button className="btn btn-yellow" type="submit">
                  Send
                </button>
              </form>
            </div>
          )}

          {tab === "tasks" && (
            <div className="tasks-split">
              <aside className="tasks-list-pane">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>Tasks</strong>
                  <button
                    className="btn btn-yellow"
                    onClick={() => {
                      setSelectedId(null);
                      setShowNewComposer(true);
                    }}
                  >
                    + New
                  </button>
                </div>
                <input
                  id="task-search-input"
                  name="taskSearch"
                  className="neo-input"
                  placeholder="Search tasks"
                  value={taskSearch}
                  onChange={(e) => setTaskSearch(e.target.value)}
                />
                {filteredObjectives.length === 0 ? (
                  <div className="muted">No tasks yet.</div>
                ) : (
                  filteredObjectives.map((o) => (
                    <div
                      key={o.id}
                      className={`task-row ${selectedId === o.id ? "active" : ""}`}
                      onClick={() => {
                        setSelectedId(o.id);
                        setShowNewComposer(false);
                      }}
                    >
                      <div style={{ fontWeight: 700, fontSize: 13 }}>{o.title}</div>
                      <div className="muted" style={{ marginTop: 4 }}>
                        {o.status} · {o.operating_mode}
                      </div>
                    </div>
                  ))
                )}
              </aside>

              <section className="tasks-detail-pane">
                {error && <div className="error-banner">{error}</div>}

                {(showNewComposer || !detail) && (
                  <form
                    className="neo-card"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (newTitle.trim()) {
                        void createAndOpenTask(newTitle, newDesc);
                      }
                    }}
                  >
                    <div className="row" style={{ marginBottom: 12 }}>
                      <strong>New Task</strong>
                      <span className="tag tag-yellow">COMPOSER</span>
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      <input
                        id="new-task-title"
                        name="taskTitle"
                        className="neo-input"
                        placeholder="Task title"
                        value={newTitle}
                        onChange={(e) => setNewTitle(e.target.value)}
                      />
                      <textarea
                        id="new-task-description"
                        name="taskDescription"
                        className="neo-textarea"
                        rows={4}
                        placeholder="Describe the task..."
                        value={newDesc}
                        onChange={(e) => setNewDesc(e.target.value)}
                      />
                      <div className="row" style={{ justifyContent: "space-between" }}>
                        <select
                          id="new-task-mode"
                          name="operatingMode"
                          className="neo-select"
                          style={{ width: 180 }}
                          value={newMode}
                          onChange={(e) =>
                            setNewMode(e.target.value as OperatingMode)
                          }
                        >
                          <option value="supervised">Supervised</option>
                          <option value="autopilot">Autopilot</option>
                          <option value="collaborative">Collaborative</option>
                          <option value="chat">Chat / Explain</option>
                        </select>
                        <button className="btn btn-blue" type="submit">
                          Create Task
                        </button>
                      </div>
                    </div>
                  </form>
                )}

                {detail && !showNewComposer && (
                  <>
                    <div className="neo-card">
                      <div
                        className="row"
                        style={{ justifyContent: "space-between" }}
                      >
                        <div>
                          <div style={{ fontSize: 18, fontWeight: 800 }}>
                            {detail.objective.title}
                          </div>
                          <div className="muted" style={{ marginTop: 4 }}>
                            {detail.objective.description || "No description"} · v
                            {detail.objective.version}
                          </div>
                        </div>
                        <div className="row">
                          <span className="tag tag-yellow">
                            {detail.objective.status}
                          </span>
                          {detail.objective.status === "created" && (
                            <button
                              className="btn btn-blue"
                              onClick={() => void handleProposeDemoPlan()}
                            >
                              Propose Plan
                            </button>
                          )}
                          {detail.objective.status === "ready" && (
                            <button
                              className="btn btn-yellow"
                              onClick={() =>
                                void client
                                  .runObjective(detail.objective.id)
                                  .then(refreshAll)
                              }
                            >
                              Run Agent Loop
                            </button>
                          )}
                          {detail.objective.status === "running" && (
                            <button
                              className="btn"
                              onClick={() =>
                                void client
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
                              className="btn btn-yellow"
                              onClick={() =>
                                void client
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
                              className="btn btn-red"
                              onClick={() =>
                                void client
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

                    <div className="neo-card">
                      <div
                        className="row"
                        style={{
                          justifyContent: "space-between",
                          marginBottom: 10,
                        }}
                      >
                        <strong>Plan &amp; Steps ({detail.steps.length})</strong>
                        {detail.objective.status === "awaiting_plan_approval" &&
                          detail.plans.length > 0 && (
                            <button
                              className="btn btn-blue"
                              onClick={() =>
                                void client
                                  .approvePlan(
                                    detail.objective.id,
                                    detail.plans[detail.plans.length - 1].id,
                                  )
                                  .then(refreshAll)
                              }
                            >
                              Approve Plan v
                              {detail.plans[detail.plans.length - 1].version}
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
                              borderBottom: "1px solid rgba(128,128,128,0.2)",
                            }}
                          >
                            <div>
                              <div style={{ fontWeight: 600 }}>{s.goal}</div>
                              <div className="muted">
                                {s.description} · risk: {s.risk_tier}
                              </div>
                            </div>
                            <span className="tag">{s.status}</span>
                          </div>
                        ))
                      )}
                    </div>

                    {detail.approvals.length > 0 && (
                      <div className="neo-card">
                        <strong>Approvals</strong>
                        {detail.approvals.map((a) => (
                          <div
                            key={a.id}
                            className="row"
                            style={{
                              justifyContent: "space-between",
                              padding: "8px 0",
                              borderBottom: "1px solid rgba(128,128,128,0.2)",
                            }}
                          >
                            <div>
                              <div>
                                <strong>{a.action_summary}</strong> →{" "}
                                <code>{a.target}</code>
                              </div>
                              <div className="muted">
                                Risk: {a.risk_tier} · Policy: {a.matched_policy} ·{" "}
                                {a.consequences}
                              </div>
                            </div>
                            {a.status === "pending" ? (
                              <div className="row">
                                <button
                                  className="btn btn-blue"
                                  onClick={() =>
                                    void client
                                      .decideApproval(a.id, true)
                                      .then(refreshAll)
                                  }
                                >
                                  Approve
                                </button>
                                <button
                                  className="btn btn-red"
                                  onClick={() =>
                                    void client
                                      .decideApproval(a.id, false)
                                      .then(refreshAll)
                                  }
                                >
                                  Reject
                                </button>
                              </div>
                            ) : (
                              <span className="tag">{a.status}</span>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    {detail.evidence.length > 0 && (
                      <div className="neo-card">
                        <strong>Verified Evidence ({detail.evidence.length})</strong>
                        {detail.evidence.map((ev) => (
                          <div key={ev.id} style={{ padding: "6px 0" }}>
                            <span className="tag tag-auto">{ev.kind}</span>{" "}
                            <span style={{ fontSize: 13 }}>{ev.summary}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </section>
            </div>
          )}

          {tab === "models" && (
            <div className="page-pad">
              <div className="page-header">
                <div className="row">
                  <h2 style={{ margin: 0 }}>Models</h2>
                  <span className="tag tag-yellow">
                    {sidecar
                      ? `${sidecar.available_models.length} models · ${sidecar.healthy ? "Sidecar Healthy" : sidecar.running ? "Starting..." : "Stopped"}`
                      : "llama.cpp · GGUF"}
                  </span>
                </div>
                <div className="row">
                  <button
                    className="btn btn-blue"
                    disabled={!token}
                    onClick={() =>
                      void client
                        .startSidecar()
                        .then(setSidecar)
                        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
                    }
                  >
                    Start Sidecar
                  </button>
                  <button
                    className="btn btn-red"
                    disabled={!token}
                    onClick={() => void client.stopSidecar().then(setSidecar)}
                  >
                    Stop Sidecar
                  </button>
                  <button className="btn" onClick={() => void refreshAll()}>
                    Scan
                  </button>
                </div>
              </div>

              {error && <div className="error-banner">{error}</div>}

              <div className="neo-card">
                <strong>Embedded llama-server Sidecar</strong>
                <div className="muted" style={{ marginTop: 6 }}>
                  Binary: <code>{sidecar?.binary_path ?? "bin/llama-server"}</code> · Port:{" "}
                  <code>127.0.0.1:{sidecar?.port ?? 8081}</code> · CUDA GPU Layers:{" "}
                  <code>{sidecar?.gpu_layers ?? -1}</code>
                </div>
                <div className="muted" style={{ marginTop: 4 }}>
                  Active Model: <code>{sidecar?.model_path ?? "models/*.gguf"}</code>
                </div>
              </div>

              <div className="neo-card">
                <strong>Installed Models (models/*.gguf)</strong>
                <div style={{ marginTop: 8 }}>
                  {!sidecar || sidecar.available_models.length === 0 ? (
                    <div className="muted">
                      No <code>.gguf</code> files found in <code>models/</code>. Place a GGUF model in{" "}
                      <code>models/</code> and <code>llama-server</code> in <code>bin/</code>, then restart{" "}
                      <code>nexora-server</code> or click <strong>Start Sidecar</strong>.
                    </div>
                  ) : (
                    sidecar.available_models.map((m) => (
                      <div key={m} style={{ padding: "4px 0", fontSize: 13 }}>
                        <code>{m}</code>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}

          {tab === "tools" && (
            <div className="page-pad">
              <div className="page-header">
                <div className="row">
                  <h2 style={{ margin: 0 }}>Tools</h2>
                  <span className="tag tag-yellow">3 M2 read-only tools</span>
                </div>
              </div>
              <div className="neo-card">
                <strong>Registered M2 Read-Only Tools</strong>
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                  <div>
                    <span className="tag tag-auto">fs.list</span> — List directory entries inside approved workspace
                  </div>
                  <div>
                    <span className="tag tag-auto">fs.read</span> — Read bounded UTF-8 file contents (symlink-escape protected)
                  </div>
                  <div>
                    <span className="tag tag-auto">fs.search</span> — Search text across workspace files
                  </div>
                </div>
              </div>
            </div>
          )}

          {(tab === "skills" || tab === "mcp") && (
            <div className="page-pad">
              <div className="page-header">
                <h2 style={{ margin: 0 }}>
                  {tab === "skills" ? "Skills Registry" : "MCP & Secret Vault"}
                </h2>
                <span className="tag tag-memory">Planned in M4</span>
              </div>
              <div className="neo-card">
                <div className="muted">
                  {tab === "skills"
                    ? "Skill discovery, dependency resolution, and policy-subordinate instruction injection will be wired in Milestone M4."
                    : "MCP server lifecycle, schema validation, and OS-protected secret vault integration will be wired in Milestone M4."}
                </div>
              </div>
            </div>
          )}

          {tab === "settings" && (
            <div className="page-pad">
              <h2 style={{ margin: 0 }}>Settings &amp; System Diagnostics</h2>
              {error && <div className="error-banner">{error}</div>}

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
                <form className="row" style={{ marginTop: 10 }} onSubmit={saveConnection}>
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

              <div className="neo-card">
                <strong>Theme</strong>
                <div className="row" style={{ marginTop: 10 }}>
                  {(["light", "dark", "high-contrast"] as ThemeMode[]).map(
                    (mode) => (
                      <button
                        key={mode}
                        className={`btn ${theme === mode ? "btn-yellow" : ""}`}
                        onClick={() => setTheme(mode)}
                      >
                        {mode}
                      </button>
                    ),
                  )}
                </div>
              </div>

              <div className="neo-card">
                <strong>Personalization Memories ({memories.length})</strong>
                <form
                  className="row"
                  style={{ marginTop: 10 }}
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!newMemory.trim() || !token) return;
                    void client.createMemory(newMemory.trim()).then(() => {
                      setNewMemory("");
                      return refreshAll();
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
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
                  {memories.length === 0 ? (
                    <div className="muted">No learned preferences stored yet.</div>
                  ) : (
                    memories.map((m) => (
                      <div key={m.id} className="row" style={{ justifyContent: "space-between" }}>
                        <div>
                          <span className="tag tag-memory">{m.category}</span>{" "}
                          <span style={{ fontSize: 13 }}>{m.statement}</span>{" "}
                          <span className="muted">({m.status} · v{m.version})</span>
                        </div>
                        <div className="row">
                          {m.status === "candidate" && (
                            <button
                              className="btn btn-blue"
                              onClick={() => void client.confirmMemory(m.id).then(refreshAll)}
                            >
                              Confirm
                            </button>
                          )}
                          <button
                            className="btn btn-red"
                            onClick={() => void client.deleteMemory(m.id).then(refreshAll)}
                          >
                            Delete
                          </button>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="neo-card">
                <strong>Behavioral Brain &amp; Policy Rules ({rules.length})</strong>
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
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
                        onClick={() => void client.toggleRule(r.id, !r.enabled).then(refreshAll)}
                      >
                        {r.immutable ? "Immutable" : r.enabled ? "Enabled" : "Disabled"}
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              <div className="neo-card">
                <strong>Conversation Archive ({conversations.length})</strong>
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
                  {conversations.length === 0 ? (
                    <div className="muted">No archived conversations yet.</div>
                  ) : (
                    conversations.map((c) => (
                      <div key={c.id} className="row" style={{ justifyContent: "space-between" }}>
                        <div>
                          <strong>{c.title}</strong>{" "}
                          <span className="muted">
                            {c.exclude_from_learning ? "· Learning Excluded" : ""}
                          </span>
                        </div>
                        <div className="row">
                          <button
                            className="btn"
                            onClick={() =>
                              void client
                                .excludeConversation(c.id, !c.exclude_from_learning)
                                .then(refreshAll)
                            }
                          >
                            {c.exclude_from_learning ? "Allow Learning" : "Exclude Learning"}
                          </button>
                          <button
                            className="btn btn-red"
                            onClick={() => void client.deleteConversation(c.id).then(refreshAll)}
                          >
                            Delete
                          </button>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="neo-card">
                <div
                  className="row"
                  style={{ justifyContent: "space-between", marginBottom: 8 }}
                >
                  <strong>Durable Event Stream ({events.length})</strong>
                  <button
                    className="btn btn-red"
                    onClick={() => setEvents([])}
                  >
                    Clear
                  </button>
                </div>
                <div className="mono-log">
                  {events.length === 0 ? (
                    <div className="muted">No events captured yet.</div>
                  ) : (
                    events.map((ev) => (
                      <div key={ev.event_id} className="log-line">
                        <strong>#{ev.sequence}</strong> {ev.event_type}{" "}
                        <span className="muted">
                          [{ev.aggregate_type}:{ev.aggregate_id.slice(0, 8)}]
                        </span>{" "}
                        {JSON.stringify(ev.payload)}
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
