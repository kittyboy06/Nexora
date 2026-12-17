import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import { ApprovalModal } from "../components/ApprovalModal";
import { MessageContent } from "../components/MessageContent";
import type { Conversation, RiskTier, StoredMessage } from "../types";

interface PendingApproval {
  requestId: string;
  toolName: string;
  tier: RiskTier;
  reason: string;
}

export function ChatView() {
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

  const refreshConversations = async () => {
    const list = await api.listConversations();
    setConversations(list);
    if (!activeId && list.length > 0) {
      setActiveId(list[0].id);
    }
  };

  useEffect(() => {
    refreshConversations().catch((e) => setError(String(e)));
  }, []);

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

  const handleNewChat = async () => {
    const conv = await api.createConversation(`Chat ${conversations.length + 1}`);
    setConversations((prev) => [conv, ...prev]);
    setActiveId(conv.id);
    setMessages([]);
  };

  const handleSend = async () => {
    const prompt = input.trim();
    if (!prompt || streaming) return;

    setError(null);
    let targetId = activeId;
    if (!targetId) {
      const conv = await api.createConversation(prompt.slice(0, 40));
      setConversations((prev) => [conv, ...prev]);
      setActiveId(conv.id);
      targetId = conv.id;
    }

    setInput("");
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

  const handleApproval = async (requestId: string, approved: boolean) => {
    setApproval(null);
    await api.resolveToolApproval(requestId, approved);
  };

  return (
    <div style={{ display: "grid", gridTemplateColumns: "240px 1fr", height: "100%" }}>
      <aside
        style={{
          borderRight: "1px solid var(--border)",
          padding: "0.9rem",
          display: "flex",
          flexDirection: "column",
          gap: "0.5rem",
          overflowY: "auto",
        }}
      >
        <button className="btn" onClick={handleNewChat}>
          + New Chat
        </button>
        {conversations.map((c) => (
          <button
            key={c.id}
            className={`nav-btn ${c.id === activeId ? "active" : ""}`}
            onClick={() => setActiveId(c.id)}
          >
            {c.title}
          </button>
        ))}
      </aside>

      <section style={{ display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <header
          style={{
            padding: "0.75rem 1rem",
            borderBottom: "1px solid var(--border)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <strong>Chat Workspace</strong>
          <span className="status-pill">Agent: {agentState}</span>
        </header>

        <div style={{ flex: 1, overflowY: "auto", padding: "1rem", display: "grid", gap: "0.75rem", alignContent: "start" }}>
          {error && (
            <div className="card" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
              {error}
            </div>
          )}

          {messages.map((m) => (
            <div key={m.id} className="card">
              <div style={{ fontSize: "0.75rem", color: "var(--muted)", marginBottom: "0.25rem" }}>
                {m.role.toUpperCase()}
              </div>
              <MessageContent text={m.content} />
            </div>
          ))}

          {streaming && (streamThinking || streamContent) && (
            <div className="card">
              {streamThinking && (
                <details open style={{ marginBottom: "0.5rem", color: "var(--muted)" }}>
                  <summary>Thinking</summary>
                  <pre style={{ whiteSpace: "pre-wrap", margin: "0.35rem 0 0" }}>{streamThinking}</pre>
                </details>
              )}
              <MessageContent text={streamContent} />
            </div>
          )}
        </div>

        <footer style={{ padding: "0.9rem 1rem", borderTop: "1px solid var(--border)", display: "flex", gap: "0.6rem" }}>
          <input
            className="input"
            placeholder="Ask NEXORA..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSend();
              }
            }}
          />
          <button className="btn" disabled={streaming} onClick={() => void handleSend()}>
            {streaming ? "Running..." : "Send"}
          </button>
          {streaming && (
            <button className="btn danger" onClick={() => void api.cancelRun()}>
              Cancel
            </button>
          )}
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
