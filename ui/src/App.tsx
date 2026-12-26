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
import { MarkdownText } from "./components/MarkdownText";
import type {
  ArchiveMessage,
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
type SettingsSection = "connection" | "appearance" | "memory" | "brain";
type ThemeMode = "light" | "dark" | "high-contrast";

export function App() {
  const [tab, setTab] = useState<NavTab>("chat");
  const [settingsSection, setSettingsSection] = useState<SettingsSection>("connection");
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
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [rules, setRules] = useState<PolicyRule[]>([]);
  const [sidecar, setSidecar] = useState<SidecarStatus | null>(null);
  const [computeBackend, setComputeBackend] = useState<"auto" | "cuda" | "cpu">("auto");
  const [llamaBin, setLlamaBin] = useState("bin/cpu/llama-server.exe");
  const [modelsDir, setModelsDir] = useState(
    () => localStorage.getItem("nexora_models_dir") ?? "models",
  );
  const [modelPath, setModelPath] = useState("");
  const [modelId, setModelId] = useState("qwen3-8b");
  const [quantization, setQuantization] = useState<"Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS">("Q4_K_M");
  const [contextSize, setContextSize] = useState(8192);
  const [gpuLayers, setGpuLayers] = useState(-1);
  const [llamaPort, setLlamaPort] = useState(8081);
  const [newMemory, setNewMemory] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [chatInput, setChatInput] = useState("");
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [chatMessages, setChatMessages] = useState<ArchiveMessage[]>([]);
  const [chatBusy, setChatBusy] = useState(false);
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
      setComputeBackend(sc.compute_backend);
      setLlamaBin(sc.binary_path);
      setModelsDir(sc.models_dir);
      setModelPath(sc.model_path);
      setModelId(sc.model_id);
      setQuantization(sc.quantization);
      setContextSize(sc.context_size);
      setGpuLayers(sc.gpu_layers);
      setLlamaPort(sc.port);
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
      ws.onopen = () => {
        if (closed) {
          ws?.close();
          return;
        }
        setWsConnected(true);
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) setTimeout(connect, 2000);
      };
      ws.onmessage = (msg) => {
        try {
          const ev = JSON.parse(msg.data) as EventEnvelope;
          if (ev.sequence <= lastSeqRef.current) return;
          lastSeqRef.current = ev.sequence;
          void refreshAll();
        } catch {
          // ignore malformed frames
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.close();
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, token]);

  const handleSendChat = async (text: string) => {
    const clean = text.trim();
    if (!clean || chatBusy) return;
    if (!token) {
      setError("Set your Backend API Token in Settings to chat.");
      setTab("settings");
      return;
    }
    setError(null);
    setChatBusy(true);
    const tempUserId = `temp-user-${Date.now()}`;
    const tempBotId = `temp-bot-${Date.now()}`;
    const optimisticUser: ArchiveMessage = {
      id: tempUserId,
      conversation_id: activeConvId ?? "pending",
      seq_order: chatMessages.length + 1,
      role: "user",
      content: clean,
      model_id: null,
      created_at: new Date().toISOString(),
    };
    const streamingBot: ArchiveMessage = {
      id: tempBotId,
      conversation_id: activeConvId ?? "pending",
      seq_order: chatMessages.length + 2,
      role: "assistant",
      content: "<think>",
      model_id: modelId || null,
      created_at: new Date().toISOString(),
    };
    setChatMessages((prev) => [...prev, optimisticUser, streamingBot]);

    let accumulated = "";
    try {
      await client.streamChat(
        clean,
        activeConvId,
        (delta) => {
          accumulated += delta;
          setChatMessages((prev) =>
            prev.map((m) => (m.id === tempBotId ? { ...m, content: accumulated } : m)),
          );
        },
        (res) => {
          setActiveConvId(res.conversation_id);
          setChatMessages((prev) => [
            ...prev.filter((m) => m.id !== tempUserId && m.id !== tempBotId),
            res.user_message,
            res.assistant_message,
          ]);
          void refreshAll();
        },
      );
    } catch (err) {
      setChatMessages((prev) => prev.filter((m) => m.id !== tempBotId));
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setChatBusy(false);
    }
  };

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
              if (tab === "chat") {
                setActiveConvId(null);
                setChatMessages([]);
              } else {
                setTab("tasks");
                setSelectedId(null);
                setShowNewComposer(true);
              }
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
            <div className="chat-split">
              <aside className="tasks-list-pane">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>Chats ({conversations.length})</strong>
                  <button
                    className="btn btn-yellow"
                    onClick={() => {
                      setActiveConvId(null);
                      setChatMessages([]);
                    }}
                  >
                    + New
                  </button>
                </div>
                {conversations.length === 0 ? (
                  <div className="muted">No conversations yet.</div>
                ) : (
                  conversations.map((c) => (
                    <div
                      key={c.id}
                      className={`task-row ${activeConvId === c.id ? "active" : ""}`}
                      onClick={() => {
                        setActiveConvId(c.id);
                        void client
                          .listMessages(c.id)
                          .then(setChatMessages)
                          .catch((e) =>
                            setError(e instanceof Error ? e.message : String(e)),
                          );
                      }}
                    >
                      <div
                        className="row"
                        style={{
                          justifyContent: "space-between",
                          flexWrap: "nowrap",
                          gap: 8,
                        }}
                      >
                        <div
                          style={{
                            fontWeight: 700,
                            fontSize: 13,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                            minWidth: 0,
                            flex: 1,
                          }}
                          title={c.title}
                        >
                          {c.title}
                        </div>
                        <button
                          type="button"
                          className="btn btn-red"
                          style={{ padding: "2px 7px", fontSize: 10, flexShrink: 0 }}
                          onClick={(e) => {
                            e.stopPropagation();
                            void client.deleteConversation(c.id).then(() => {
                              if (activeConvId === c.id) {
                                setActiveConvId(null);
                                setChatMessages([]);
                              }
                              return refreshAll();
                            });
                          }}
                        >
                          ×
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </aside>

              <div className="chat-screen">
              {error && (
                <div className="error-banner" style={{ width: "100%", maxWidth: 720, marginBottom: 10 }}>
                  {error}
                </div>
              )}

              {chatMessages.length === 0 ? (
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
              ) : (
                <div className="chat-thread">
                  {chatMessages.map((m) => (
                    <div
                      key={m.id}
                      className={`chat-bubble ${m.role === "user" ? "user" : "assistant"}`}
                    >
                      <div
                        style={{
                          fontSize: 11,
                          fontWeight: 800,
                          letterSpacing: "0.04em",
                          marginBottom: 6,
                          color: m.role === "user" ? "#111827" : "var(--ink)",
                        }}
                      >
                        {m.role === "user" ? (
                          <strong>YOU</strong>
                        ) : (
                          <strong>
                            NEXORA{m.model_id ? ` · ${m.model_id}` : ""}
                          </strong>
                        )}
                      </div>
                      <MarkdownText text={m.content} />
                    </div>
                  ))}
                </div>
              )}

              <form
                className="composer-dock"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!chatInput.trim() || chatBusy) return;
                  const text = chatInput.trim();
                  setChatInput("");
                  void handleSendChat(text);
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
                  {chatBusy ? "Thinking" : isOnline ? "Ready" : "Idle"}
                </span>
                <button className="btn btn-yellow" type="submit" disabled={chatBusy}>
                  Send
                </button>
              </form>
              </div>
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
                  {sidecar && (
                    <span className="tag tag-auto">
                      {sidecar.nvidia_gpu_detected ? "NVIDIA CUDA Ready" : "CPU Mode"}
                    </span>
                  )}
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
                  <button
                    className="btn"
                    onClick={() =>
                      void client
                        .updateModelsConfig({ models_dir: modelsDir, restart: false })
                        .then((sc) => {
                          setSidecar(sc);
                          setModelsDir(sc.models_dir);
                        })
                        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
                    }
                  >
                    Scan
                  </button>
                </div>
              </div>

              {error && <div className="error-banner">{error}</div>}

              <div className="neo-card">
                <form
                  className="row"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!token) return;
                    const trimmed = modelsDir.trim();
                    localStorage.setItem("nexora_models_dir", trimmed);
                    void client
                      .updateModelsConfig({ models_dir: trimmed, restart: false })
                      .then((sc) => {
                        setSidecar(sc);
                        setModelsDir(sc.models_dir);
                      })
                      .catch((err) =>
                        setError(err instanceof Error ? err.message : String(err)),
                      );
                  }}
                >
                  <strong style={{ whiteSpace: "nowrap" }}>Models folder</strong>
                  <input
                    id="models-dir-top"
                    name="modelsDirTop"
                    className="neo-input"
                    style={{ flex: 1, minWidth: 220 }}
                    placeholder="Select or enter models folder path (e.g. D:\Models)"
                    value={modelsDir}
                    onChange={(e) => setModelsDir(e.target.value)}
                  />
                  <button className="btn btn-blue" type="submit" disabled={!token}>
                    Apply &amp; Scan
                  </button>
                </form>
              </div>

              <div className="neo-card">
                <strong>
                  Installed Models ({sidecar?.discovered_models.length ?? 0})
                </strong>
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                  {!sidecar || sidecar.discovered_models.length === 0 ? (
                    <div className="muted">
                      No <code>.gguf</code> files found in <code>{modelsDir}</code>. Enter a folder
                      containing <code>.gguf</code> files above and click <strong>Apply &amp; Scan</strong>.
                    </div>
                  ) : (
                    sidecar.discovered_models.map((m) => {
                      const isActive = m.path === modelPath;
                      const sizeLabel =
                        m.size_bytes >= 1024 * 1024 * 1024
                          ? `${(m.size_bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
                          : `${Math.max(1, Math.round(m.size_bytes / (1024 * 1024)))} MB`;
                      return (
                        <div
                          key={m.path}
                          className="row"
                          style={{
                            justifyContent: "space-between",
                            padding: "8px 10px",
                            border: "1.5px solid var(--border)",
                            borderRadius: 8,
                            background: isActive ? "var(--surface-alt)" : "transparent",
                          }}
                        >
                          <div>
                            <div style={{ fontWeight: 700, fontSize: 13 }}>{m.name}</div>
                            <div className="muted">
                              <code>{m.path}</code> · {sizeLabel}
                            </div>
                          </div>
                          <button
                            className={`btn ${isActive ? "btn-yellow" : "btn-blue"}`}
                            disabled={!token}
                            onClick={() => {
                              const derivedId = m.name.replace(/\.gguf$/i, "");
                              setModelPath(m.path);
                              setModelId(derivedId);
                              void client
                                .updateModelsConfig({
                                  compute_backend: computeBackend,
                                  models_dir: modelsDir,
                                  model_path: m.path,
                                  model_id: derivedId,
                                  quantization,
                                  context_size: contextSize,
                                  gpu_layers: gpuLayers,
                                  port: llamaPort,
                                  restart: true,
                                })
                                .then((sc) => {
                                  setSidecar(sc);
                                  setLlamaBin(sc.binary_path);
                                })
                                .catch((e) =>
                                  setError(e instanceof Error ? e.message : String(e)),
                                );
                            }}
                          >
                            {isActive ? "Active ✓" : "Use Model"}
                          </button>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>

              <div className="neo-card">
                <strong>llama.cpp Sidecar Configuration</strong>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                    gap: 10,
                    marginTop: 10,
                  }}
                >
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Compute Backend</div>
                    <select
                      id="compute-backend"
                      name="computeBackend"
                      className="neo-select"
                      value={computeBackend}
                      onChange={(e) =>
                        setComputeBackend(e.target.value as "auto" | "cuda" | "cpu")
                      }
                    >
                      <option value="auto">Auto (CUDA if NVIDIA GPU, else CPU)</option>
                      <option value="cuda">CUDA (bin/cuda/llama-server)</option>
                      <option value="cpu">CPU (bin/cpu/llama-server)</option>
                    </select>
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Models Folder</div>
                    <input
                      id="models-dir"
                      name="modelsDir"
                      className="neo-input"
                      value={modelsDir}
                      onChange={(e) => setModelsDir(e.target.value)}
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Select Discovered GGUF</div>
                    <select
                      id="model-select"
                      name="modelSelect"
                      className="neo-select"
                      value={modelPath}
                      onChange={(e) => setModelPath(e.target.value)}
                    >
                      <option value={modelPath}>{modelPath || "— select or enter path —"}</option>
                      {(sidecar?.available_models ?? [])
                        .filter((m) => m !== modelPath)
                        .map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                    </select>
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Model Path (.gguf)</div>
                    <input
                      id="model-path"
                      name="modelPath"
                      className="neo-input"
                      value={modelPath}
                      onChange={(e) => setModelPath(e.target.value)}
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Model ID</div>
                    <input
                      id="model-id"
                      name="modelId"
                      className="neo-input"
                      value={modelId}
                      onChange={(e) => setModelId(e.target.value)}
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Quantization Tier</div>
                    <select
                      id="model-quant"
                      name="quantization"
                      className="neo-select"
                      value={quantization}
                      onChange={(e) =>
                        setQuantization(e.target.value as "Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS")
                      }
                    >
                      <option value="Q4_K_M">Q4_K_M (4-bit primary)</option>
                      <option value="IQ4_XS">IQ4_XS (4-bit compact)</option>
                      <option value="UD-IQ3_XXS">UD-IQ3_XXS (3-bit dynamic)</option>
                    </select>
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Context Window (--ctx-size)</div>
                    <input
                      id="ctx-size"
                      name="contextSize"
                      type="number"
                      className="neo-input"
                      value={contextSize}
                      onChange={(e) => setContextSize(Number(e.target.value))}
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>CUDA GPU Layers (-ngl, -1 = all)</div>
                    <input
                      id="gpu-layers"
                      name="gpuLayers"
                      type="number"
                      className="neo-input"
                      value={gpuLayers}
                      onChange={(e) => setGpuLayers(Number(e.target.value))}
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>Sidecar Port (127.0.0.1)</div>
                    <input
                      id="llama-port"
                      name="llamaPort"
                      type="number"
                      className="neo-input"
                      value={llamaPort}
                      onChange={(e) => setLlamaPort(Number(e.target.value))}
                    />
                  </div>
                  <div>
                    <div className="muted" style={{ marginBottom: 4 }}>llama-server Binary Path</div>
                    <input
                      id="llama-bin"
                      name="llamaBin"
                      className="neo-input"
                      value={llamaBin}
                      onChange={(e) => setLlamaBin(e.target.value)}
                    />
                  </div>
                </div>
                <div className="row" style={{ marginTop: 12 }}>
                  <button
                    className="btn"
                    disabled={!token}
                    onClick={() =>
                      void client
                        .updateModelsConfig({
                          compute_backend: computeBackend,
                          models_dir: modelsDir,
                          model_path: modelPath,
                          model_id: modelId,
                          quantization,
                          context_size: contextSize,
                          gpu_layers: gpuLayers,
                          port: llamaPort,
                          restart: false,
                        })
                        .then((sc) => {
                          setSidecar(sc);
                          setLlamaBin(sc.binary_path);
                        })
                        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
                    }
                  >
                    Apply Settings
                  </button>
                  <button
                    className="btn btn-yellow"
                    disabled={!token}
                    onClick={() =>
                      void client
                        .updateModelsConfig({
                          compute_backend: computeBackend,
                          models_dir: modelsDir,
                          model_path: modelPath,
                          model_id: modelId,
                          quantization,
                          context_size: contextSize,
                          gpu_layers: gpuLayers,
                          port: llamaPort,
                          restart: true,
                        })
                        .then((sc) => {
                          setSidecar(sc);
                          setLlamaBin(sc.binary_path);
                        })
                        .catch((e) => setError(e instanceof Error ? e.message : String(e)))
                    }
                  >
                    Apply &amp; Restart Sidecar
                  </button>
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
            <div className="tasks-split">
              <aside className="tasks-list-pane">
                <strong>Settings</strong>
                {(
                  [
                    ["connection", "Backend Connection", wsConnected ? "WS Live" : "Token / URL"],
                    ["appearance", "Appearance", theme],
                    ["memory", "Personalization", `${memories.length} memories`],
                    ["brain", "Behavioral Brain", `${rules.length} rules`],
                  ] as Array<[SettingsSection, string, string]>
                ).map(([key, label, sub]) => (
                  <div
                    key={key}
                    className={`task-row ${settingsSection === key ? "active" : ""}`}
                    onClick={() => setSettingsSection(key)}
                  >
                    <div style={{ fontWeight: 700, fontSize: 13 }}>{label}</div>
                    <div className="muted" style={{ marginTop: 2 }}>{sub}</div>
                  </div>
                ))}
              </aside>

              <section className="tasks-detail-pane">
                {error && <div className="error-banner">{error}</div>}

                {settingsSection === "connection" && (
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
                    <form className="row" style={{ marginTop: 12 }} onSubmit={saveConnection}>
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

                {settingsSection === "appearance" && (
                  <div className="neo-card">
                    <strong>Theme</strong>
                    <div className="row" style={{ marginTop: 12 }}>
                      {(["light", "dark", "high-contrast"] as ThemeMode[]).map((mode) => (
                        <button
                          key={mode}
                          className={`btn ${theme === mode ? "btn-yellow" : ""}`}
                          onClick={() => setTheme(mode)}
                        >
                          {mode}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {settingsSection === "memory" && (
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
                    <div style={{ marginTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
                      {memories.length === 0 ? (
                        <div className="muted">
                          No memories learned yet. Share preferences in Chat (e.g. "I prefer Rust",
                          "Always answer concisely") or add one above.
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
                                  {m.source_type} · {Math.round(m.confidence * 100)}% · {m.status} · v{m.version}
                                </span>
                              </div>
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
                )}

                {settingsSection === "brain" && (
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
                            onClick={() => void client.toggleRule(r.id, !r.enabled).then(refreshAll)}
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
          )}
        </main>
      </div>
    </div>
  );
}
