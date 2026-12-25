import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import { ApprovalModal } from "../components/ApprovalModal";
import { IconPlus, IconSidebar, NexoraLogo } from "../components/Icons";
import { MessageContent } from "../components/MessageContent";
import type { Conversation, RiskTier, StoredMessage } from "../types";

interface PendingApproval {
  requestId: string;
  toolName: string;
  tier: RiskTier;
  reason: string;
}

interface ChatViewProps {
  newChatSignal?: number;
}

const CAPABILITY_CARDS = [
  {
    tag: "WORKSPACE",
    bg: "var(--scrap-vintage)",
    title: "Organize Workspace",
    prompt: "Organize files in my workspace",
  },
  {
    tag: "MEMORY & RAG",
    bg: "var(--scrap-lavender)",
    title: "Search Knowledge",
    prompt: "Search my indexed notes and summarize key architecture decisions",
  },
  {
    tag: "AUTOMATION",
    bg: "var(--scrap-mint)",
    title: "Run Governed Command",
    prompt: "Check the workspace directory and run diagnostics",
  },
  {
    tag: "RESEARCH",
    bg: "var(--scrap-peach)",
    title: "Web Research",
    prompt: "Fetch and summarize documentation safely",
  },
];

function formatTime(iso: string): string {
  if (!iso) return "";
  const match = iso.match(/(\d{2}:\d{2})/);
  return match ? match[1] : "";
}

export function ChatView({ newChatSignal = 0 }: ChatViewProps) {
  const [historyOpen, setHistoryOpen] = useState(
    () => localStorage.getItem("nexora.historyOpen") === "true",
  );
  const [historyFilter, setHistoryFilter] = useState("");
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<StoredMessage[]>([]);
  const [input, setInput] = useState("");
  const [agentState, setAgentState] = useState("Idle");
  const [streamThinking, setStreamThinking] = useState("");
  const [streamContent, setStreamContent] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [approval, setApproval] = useState<PendingApproval | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listConversations()
      .then((list) => {
        setConversations(list);
        if (!activeId && list.length > 0) {
          setActiveId(list[0].id);
        }
      })
      .catch((e) => setError(String(e)));
  }, []);

  useEffect(() => {
    if (newChatSignal > 0) {
      void handleNewChat();
    }
  }, [newChatSignal]);

  useEffect(() => {
    if (!activeId) {
      setMessages([]);
      return;
    }
    api
      .getMessages(activeId)
      .then(setMessages)
      .catch((e) => setError(String(e)));
  }, [activeId]);

  useEffect(() => {
    localStorage.setItem("nexora.historyOpen", String(historyOpen));
  }, [historyOpen]);

  const handleDeleteChat = async (id: string) => {
    await api.deleteConversation(id);
    setConversations((prev) => {
      const next = prev.filter((c) => c.id !== id);
      if (activeId === id) {
        setActiveId(next[0]?.id ?? null);
      }
      return next;
    });
  };

  const handleExportMarkdown = () => {
    if (messages.length === 0) return;
    const title = conversations.find((c) => c.id === activeId)?.title ?? "nexora-chat";
    const md = messages
      .map((m) => `### ${m.role.toUpperCase()} (${m.created_at})\n\n${m.content}`)
      .join("\n\n---\n\n");
    const blob = new Blob([`# ${title}\n\n${md}\n`], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title.replace(/[^a-z0-9_-]+/gi, "_")}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleNewChat = async () => {
    const conv = await api.createConversation(`Chat ${conversations.length + 1}`);
    setConversations((prev) => [conv, ...prev]);
    setActiveId(conv.id);
    setMessages([]);
  };

  const handleSend = async (overridePrompt?: string) => {
    const prompt = (overridePrompt ?? input).trim();
    if (!prompt || streaming) return;

    setError(null);
    let targetId = activeId;
    if (!targetId) {
      const conv = await api.createConversation(prompt.slice(0, 40));
      setConversations((prev) => [conv, ...prev]);
      setActiveId(conv.id);
      targetId = conv.id;
    }

    if (!overridePrompt) setInput("");
    setStreamThinking("");
    setStreamContent("");
    setStreaming(true);

    try {
      await api.sendMessage(targetId, prompt, (ev) => {
        if (ev.type === "StateChanged") {
          setAgentState(ev.payload.state);
        } else if (ev.type === "ThinkingDelta") {
          setStreamThinking((prev) => prev + ev.payload.text);
        } else if (ev.type === "ContentDelta") {
          setStreamContent((prev) => prev + ev.payload.text);
        } else if (ev.type === "ToolApprovalRequired") {
          setApproval({
            requestId: ev.payload.request_id,
            toolName: ev.payload.tool_name,
            tier: ev.payload.tier,
            reason: ev.payload.reason,
          });
        } else if (ev.type === "ToolResult") {
          const status = ev.payload.success ? "ok" : "failed";
          setStreamContent(
            (prev) =>
              `${prev}\n\n**Tool \`${ev.payload.tool_name}\` (${status}):**\n\`\`\`\n${ev.payload.output}\n\`\`\`\n\n`,
          );
        } else if (ev.type === "Error") {
          setError(`${ev.payload.code}: ${ev.payload.message}`);
        }
      });
      const updated = await api.getMessages(targetId);
      setMessages(updated);
    } catch (e) {
      setError(String(e));
    } finally {
      setStreaming(false);
      setStreamThinking("");
      setStreamContent("");
    }
  };

  const handleApproval = async (requestId: string, approved: boolean, allowSession?: boolean) => {
    setApproval(null);
    await api.resolveToolApproval(requestId, approved, allowSession);
  };

  const filteredConversations = conversations.filter((c) =>
    c.title.toLowerCase().includes(historyFilter.toLowerCase()),
  );
  const isEmpty = messages.length === 0 && !streaming;

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: historyOpen ? "264px 1fr" : "1fr",
        height: "100%",
        minHeight: 0,
        overflow: "hidden",
      }}
    >
      {/* Collapsible Chat History Notebook Drawer */}
      {historyOpen && (
        <aside
          style={{
            borderRight: "2px solid var(--border)",
            background: "var(--surface-2)",
            padding: "16px",
            display: "flex",
            flexDirection: "column",
            gap: "12px",
            overflowY: "auto",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" }}>
            <strong style={{ fontSize: "16px" }}>History</strong>
            <div style={{ display: "flex", gap: "6px" }}>
              <button
                className="icon-btn"
                title="Hide chat history"
                onClick={() => setHistoryOpen(false)}
              >
                <IconSidebar />
              </button>
              <button
                className="btn highlight"
                style={{ padding: "4px 10px", display: "inline-flex", alignItems: "center", gap: "4px" }}
                onClick={() => void handleNewChat()}
              >
                <IconPlus />
                <span>New</span>
              </button>
            </div>
          </div>

          <input
            className="input"
            placeholder="Search history"
            value={historyFilter}
            onChange={(e) => setHistoryFilter(e.target.value)}
          />

          <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
            {filteredConversations.map((c) => (
              <div key={c.id} style={{ display: "flex", gap: "4px", alignItems: "center" }}>
                <button
                  className={`nav-btn ${c.id === activeId ? "active" : ""}`}
                  style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                  onClick={() => setActiveId(c.id)}
                >
                  {c.title}
                </button>
                <button
                  className="btn danger"
                  style={{ padding: "4px 7px", fontSize: "11px" }}
                  title="Delete conversation"
                  onClick={() => void handleDeleteChat(c.id)}
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        </aside>
      )}

      {/* Center Content + Composer */}
      <section style={{ display: "flex", flexDirection: "column", overflow: "hidden", position: "relative", minHeight: 0 }}>
        {!historyOpen && (
          <button
            className="icon-btn"
            style={{ position: "absolute", left: "16px", top: "12px", zIndex: 10 }}
            title="Show chat history"
            onClick={() => setHistoryOpen(true)}
          >
            <IconSidebar />
          </button>
        )}

        <div style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: "24px 20px" }}>
          {isEmpty ? (
            <div
              style={{
                maxWidth: "720px",
                margin: "0 auto",
                minHeight: "100%",
                display: "flex",
                flexDirection: "column",
                justifyContent: "center",
                gap: "24px",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: "16px" }}>
                <NexoraLogo size={52} />
                <div>
                  <h1 style={{ margin: 0, fontSize: "28px", fontWeight: 800 }}>NEXORA</h1>
                  <div style={{ color: "var(--muted)", fontSize: "13px", fontWeight: 500 }}>
                    Local autonomous intelligence
                  </div>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px" }}>
                {CAPABILITY_CARDS.map((card) => (
                  <button
                    key={card.title}
                    className="neo-card"
                    style={{ textAlign: "left", cursor: "pointer", display: "grid", gap: "8px" }}
                    onClick={() => void handleSend(card.prompt)}
                  >
                    <span className="suggestion-tag" style={{ background: card.bg, justifySelf: "start" }}>
                      {card.tag}
                    </span>
                    <strong style={{ fontSize: "14px" }}>{card.title}</strong>
                    <span style={{ fontSize: "12px", color: "var(--muted)" }}>{card.prompt}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div style={{ maxWidth: "760px", margin: "0 auto", display: "grid", gap: "12px" }}>
              {error && (
                <div className="neo-card" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
                  {error}
                </div>
              )}

              {messages.map((m) =>
                m.role === "user" && m.content.startsWith("<tool_result") ? (
                  <details
                    key={m.id}
                    className="neo-card"
                    style={{ background: "var(--surface-2)", padding: "10px 14px" }}
                  >
                    <summary style={{ cursor: "pointer", fontSize: "12px", fontWeight: 700 }}>
                      Tool Result
                    </summary>
                    <pre
                      style={{
                        margin: "8px 0 0",
                        fontSize: "11px",
                        whiteSpace: "pre-wrap",
                        wordBreak: "break-word",
                        fontFamily: "monospace",
                      }}
                    >
                      {m.content}
                    </pre>
                  </details>
                ) : m.role === "user" ? (
                  <div
                    key={m.id}
                    className="neo-card"
                    style={{
                      background: "var(--surface-2)",
                      justifySelf: "end",
                      minWidth: "240px",
                      maxWidth: "82%",
                      display: "grid",
                      gap: "6px",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: "11px" }}>
                      <strong>You</strong>
                      <span style={{ color: "var(--muted)", fontFamily: "monospace" }}>
                        {formatTime(m.created_at)}
                      </span>
                    </div>
                    <MessageContent text={m.content} />
                  </div>
                ) : (
                  <div key={m.id} className="neo-card" style={{ display: "grid", gap: "10px" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                        <span
                          style={{
                            background: "var(--accent)",
                            color: "#fff",
                            border: "2px solid var(--border)",
                            borderRadius: "6px",
                            padding: "2px 8px",
                            fontSize: "11px",
                            fontWeight: 700,
                          }}
                        >
                          Nexora
                        </span>
                        <span style={{ fontSize: "12px", color: "var(--muted)", fontFamily: "monospace" }}>
                          local-llm
                        </span>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                        <button
                          className="btn secondary"
                          style={{ padding: "2px 8px", fontSize: "11px" }}
                          title="Speak message offline (Piper TTS)"
                          onClick={() => {
                            void api
                              .synthesizeSpeechWav(m.content)
                              .then((bytes) => {
                                const blob = new Blob([new Uint8Array(bytes)], { type: "audio/wav" });
                                const url = URL.createObjectURL(blob);
                                const audio = new Audio(url);
                                audio.onended = () => URL.revokeObjectURL(url);
                                void audio.play();
                              })
                              .catch((e) => setError(String(e)));
                          }}
                        >
                          Speak
                        </button>
                        <span style={{ fontSize: "11px", color: "var(--muted)", fontFamily: "monospace" }}>
                          {formatTime(m.created_at)}
                        </span>
                      </div>
                    </div>
                    <MessageContent text={m.content} />
                  </div>
                ),
              )}

              {streaming && (
                <div className="neo-card" style={{ display: "grid", gap: "10px" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                      <span
                        style={{
                          background: "var(--accent)",
                          color: "#fff",
                          border: "2px solid var(--border)",
                          borderRadius: "6px",
                          padding: "2px 8px",
                          fontSize: "11px",
                          fontWeight: 700,
                        }}
                      >
                        Nexora
                      </span>
                      <span style={{ fontSize: "12px", color: "var(--muted)", fontFamily: "monospace" }}>
                        {agentState}
                      </span>
                    </div>
                  </div>

                  {streamThinking && (
                    <details
                      open
                      style={{
                        background: "var(--surface-2)",
                        border: "1.5px solid var(--border)",
                        borderRadius: "8px",
                        padding: "8px 12px",
                      }}
                    >
                      <summary style={{ fontWeight: 700, fontSize: "12px", cursor: "pointer" }}>
                        Work process · Thinking
                      </summary>
                      <pre style={{ whiteSpace: "pre-wrap", margin: "8px 0 0", fontSize: "12px", color: "var(--muted)" }}>
                        {streamThinking}
                      </pre>
                    </details>
                  )}

                  {streamContent ? (
                    <MessageContent text={streamContent} />
                  ) : (
                    <div
                      style={{
                        background: "var(--surface-2)",
                        border: "2px solid var(--border)",
                        borderRadius: "8px",
                        padding: "10px 12px",
                        display: "grid",
                        gap: "8px",
                      }}
                    >
                      <div style={{ fontSize: "12px", fontWeight: 700, fontFamily: "monospace" }}>
                        {agentState}...
                      </div>
                      <div style={{ height: "4px", background: "var(--border)", borderRadius: "2px", overflow: "hidden" }}>
                        <div style={{ width: "35%", height: "100%", background: "var(--accent)" }} />
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Bottom Neo-Brutalist Composer */}
        <footer style={{ padding: "12px 20px 18px" }}>
          <div
            className="neo-card"
            style={{
              maxWidth: "760px",
              margin: "0 auto",
              padding: "8px 10px",
              display: "flex",
              alignItems: "center",
              gap: "8px",
            }}
          >
            <input
              style={{
                flex: 1,
                background: "transparent",
                border: "none",
                outline: "none",
                color: "var(--text)",
                font: "inherit",
                padding: "4px 6px",
              }}
              placeholder="Ask NEXORA anything..."
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void handleSend();
                }
              }}
            />
            <label
              className="btn secondary"
              style={{ padding: "5px 10px", fontSize: "12px", cursor: "pointer" }}
              title="Attach text file to RAG context"
            >
              Attach
              <input
                type="file"
                accept=".txt,.md,.csv,.json,.rs,.py,.log"
                style={{ display: "none" }}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  void file.text().then(async (content) => {
                    await api.indexRagText(`attachment/${file.name}`, content);
                    setInput((prev) => (prev ? `${prev}\n[Attached: ${file.name}]` : `[Attached: ${file.name}] `));
                  });
                  e.target.value = "";
                }}
              />
            </label>
            <span className="status-pill">{agentState}</span>
            {messages.length > 0 && (
              <button className="btn secondary" onClick={handleExportMarkdown} title="Export Markdown">
                Export
              </button>
            )}
            {streaming ? (
              <button className="btn danger" onClick={() => void api.cancelRun(activeId ?? undefined)}>
                Stop
              </button>
            ) : (
              <button className="btn highlight" onClick={() => void handleSend()}>
                Send
              </button>
            )}
          </div>
        </footer>
      </section>

      {approval && (
        <ApprovalModal
          requestId={approval.requestId}
          toolName={approval.toolName}
          tier={approval.tier}
          reason={approval.reason}
          onResolve={(id, ok) => void handleApproval(id, ok)}
        />
      )}
    </div>
  );
}
