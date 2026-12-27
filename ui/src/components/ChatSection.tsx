import { useEffect, useState } from "react";
import type { NexoraClient } from "../api";
import type { ArchiveMessage, Conversation, RagStatusResponse, SidecarStatus } from "../types";
import { formatModelInfo } from "../utils/modelFormat";
import { IconSidebar, NexoraLogo } from "./Icons";
import { MarkdownText } from "./MarkdownText";

export type EffortLevel = "low" | "medium" | "high";

interface ChatSectionProps {
  client: NexoraClient;
  conversations: Conversation[];
  activeConvId: string | null;
  chatMessages: ArchiveMessage[];
  chatBusy: boolean;
  sidecar: SidecarStatus | null;
  ragStatus: RagStatusResponse | null;
  modelPath: string;
  error: string | null;
  onSelectConversation: (id: string | null) => void;
  onSetChatMessages: (msgs: ArchiveMessage[]) => void;
  onSendChat: (text: string, effort: EffortLevel) => Promise<void>;
  onSwitchModel: (modelPath: string, modelId: string) => Promise<void>;
  onStartEmbeddings: () => Promise<void>;
  onOpenModels: () => void;
  onCreateTask: (title: string, description: string) => Promise<void>;
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function ChatSection({
  client,
  conversations,
  activeConvId,
  chatMessages,
  chatBusy,
  sidecar,
  ragStatus,
  modelPath,
  error,
  onSelectConversation,
  onSetChatMessages,
  onSendChat,
  onSwitchModel,
  onStartEmbeddings,
  onOpenModels,
  onCreateTask,
  onRefresh,
  onError,
}: ChatSectionProps) {
  const [chatInput, setChatInput] = useState("");
  const [effort, setEffort] = useState<EffortLevel>(
    () => (localStorage.getItem("nexora_effort") as EffortLevel) ?? "medium",
  );
  const [chatSidebarOpen, setChatSidebarOpen] = useState(
    () => localStorage.getItem("nexora_chat_sidebar_open") !== "false",
  );

  useEffect(() => {
    localStorage.setItem("nexora_effort", effort);
  }, [effort]);

  useEffect(() => {
    localStorage.setItem("nexora_chat_sidebar_open", String(chatSidebarOpen));
  }, [chatSidebarOpen]);

  return (
    <div className="chat-split">
      <button
        type="button"
        className={`btn chat-sidebar-opener ${chatSidebarOpen ? "" : "visible"}`}
        title="Open chat history"
        aria-label="Open chat history"
        onClick={() => setChatSidebarOpen(true)}
      >
        <IconSidebar />
      </button>

      <aside
        className={`chat-history-drawer ${chatSidebarOpen ? "" : "closed"}`}
        aria-hidden={!chatSidebarOpen}
      >
        <div className="chat-history-inner">
          <div className="row" style={{ justifyContent: "space-between", flexWrap: "nowrap" }}>
            <strong>Chats ({conversations.length})</strong>
            <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
              <button
                className="btn btn-yellow"
                onClick={() => {
                  onSelectConversation(null);
                  onSetChatMessages([]);
                }}
              >
                + New
              </button>
              <button
                type="button"
                className="btn"
                style={{ padding: "5px 7px", display: "inline-flex", alignItems: "center" }}
                title="Close chat history"
                aria-label="Close chat history"
                onClick={() => setChatSidebarOpen(false)}
              >
                <IconSidebar />
              </button>
            </div>
          </div>
          {conversations.length === 0 ? (
            <div className="muted">No conversations yet.</div>
          ) : (
            conversations.map((c) => (
              <div
                key={c.id}
                className={`task-row ${activeConvId === c.id ? "active" : ""}`}
                onClick={() => {
                  onSelectConversation(c.id);
                  void client
                    .listMessages(c.id)
                    .then(onSetChatMessages)
                    .catch((e) => onError(e instanceof Error ? e.message : String(e)));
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
                          onSelectConversation(null);
                          onSetChatMessages([]);
                        }
                        return onRefresh();
                      });
                    }}
                  >
                    ×
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </aside>

      <div className={`chat-screen ${chatSidebarOpen ? "" : "sidebar-closed"}`}>
        {error && (
          <div className="error-banner" style={{ width: "100%", maxWidth: 720, marginBottom: 10 }}>
            {error}
          </div>
        )}
        {(() => {
          const hasChatModel = Boolean(
            modelPath || sidecar?.healthy || (sidecar?.discovered_models.length ?? 0) > 0,
          );
          const hasEmbeddingModel = Boolean(ragStatus?.sidecar.model_path);
          const embeddingReady = Boolean(ragStatus?.sidecar.healthy);
          if (!hasChatModel || !hasEmbeddingModel) {
            return (
              <div
                className="error-banner"
                style={{
                  width: "100%",
                  maxWidth: 720,
                  marginBottom: 10,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 12,
                }}
              >
                <span>
                  {!hasChatModel && !hasEmbeddingModel
                    ? "Chat and Embedding RAG models are required to proceed. Add a chat GGUF and an embedding GGUF (e.g. Qwen3-Embedding-0.6B-Q8_0.gguf) in Models."
                    : !hasChatModel
                      ? "A chat GGUF model is required to proceed. Select a model in Models."
                      : "An embedding GGUF model (e.g. Qwen3-Embedding-0.6B-Q8_0.gguf) is required for RAG before chatting."}
                </span>
                <button type="button" className="btn btn-blue" onClick={onOpenModels}>
                  Open Models
                </button>
              </div>
            );
          }
          if (!embeddingReady) {
            return (
              <div
                className="error-banner"
                style={{
                  width: "100%",
                  maxWidth: 720,
                  marginBottom: 10,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 12,
                }}
              >
                <span>
                  Embedding RAG sidecar ({ragStatus?.sidecar.model_id || "embedding model"}) must be running to proceed.
                </span>
                <button type="button" className="btn btn-blue" onClick={() => void onStartEmbeddings()}>
                  Start Embeddings
                </button>
              </div>
            );
          }
          return null;
        })()}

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
                  void onCreateTask(
                    "Organize Workspace",
                    "Inspect and organize files in my workspace",
                  )
                }
              >
                <span className="tag tag-workspace">WORKSPACE</span>
                <div style={{ fontWeight: 700, marginTop: 8 }}>Organize Workspace</div>
                <div className="muted" style={{ marginTop: 4 }}>
                  Organize files in my workspace
                </div>
              </button>

              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Search Knowledge",
                    "Search my indexed notes and summarize key architecture decisions",
                  )
                }
              >
                <span className="tag tag-memory">MEMORY &amp; RAG</span>
                <div style={{ fontWeight: 700, marginTop: 8 }}>Search Knowledge</div>
                <div className="muted" style={{ marginTop: 4 }}>
                  Search my indexed notes and summarize key architecture decisions
                </div>
              </button>

              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Run Governed Command",
                    "Check the workspace directory and run diagnostics",
                  )
                }
              >
                <span className="tag tag-auto">AUTOMATION</span>
                <div style={{ fontWeight: 700, marginTop: 8 }}>Run Governed Command</div>
                <div className="muted" style={{ marginTop: 4 }}>
                  Check the workspace directory and run diagnostics
                </div>
              </button>

              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Local Code Research",
                    "Read and summarize local documentation safely",
                  )
                }
              >
                <span className="tag tag-research">RESEARCH</span>
                <div style={{ fontWeight: 700, marginTop: 8 }}>Local Code Research</div>
                <div className="muted" style={{ marginTop: 4 }}>
                  Read and summarize local documentation safely
                </div>
              </button>
            </div>
          </div>
        ) : (
          <div className="chat-thread">
            <div className="chat-thread-inner">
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
                      <strong>NEXORA{m.model_id ? ` · ${m.model_id}` : ""}</strong>
                    )}
                  </div>
                  <MarkdownText text={m.content} />
                </div>
              ))}
            </div>
          </div>
        )}

        <form
          className="composer-dock"
          autoComplete="off"
          onSubmit={(e) => {
            e.preventDefault();
            const canProceed = Boolean(
              (modelPath || sidecar?.healthy || (sidecar?.discovered_models.length ?? 0) > 0) &&
                ragStatus?.sidecar.model_path &&
                ragStatus?.sidecar.healthy,
            );
            if (!canProceed || !chatInput.trim() || chatBusy) return;
            const text = chatInput.trim();
            setChatInput("");
            void onSendChat(text, effort);
          }}
        >
          <input
            id="chat-composer-input"
            type="text"
            autoComplete="off"
            disabled={
              !Boolean(
                (modelPath || sidecar?.healthy || (sidecar?.discovered_models.length ?? 0) > 0) &&
                  ragStatus?.sidecar.model_path &&
                  ragStatus?.sidecar.healthy,
              )
            }
            placeholder={
              !ragStatus?.sidecar.model_path || !ragStatus?.sidecar.healthy
                ? "Embedding RAG model required to chat..."
                : !(modelPath || sidecar?.healthy || (sidecar?.discovered_models.length ?? 0) > 0)
                  ? "Select a chat model in Models..."
                  : "Ask NEXORA anything..."
            }
            value={chatInput}
            onChange={(e) => setChatInput(e.target.value)}
          />
          <select
            id="composer-model-select"
            className="composer-select"
            title="Switch active model"
            disabled={chatBusy}
            value={modelPath}
            onChange={(e) => {
              const nextPath = e.target.value;
              const match = sidecar?.discovered_models.find((m) => m.path === nextPath);
              const nextId = (match?.name ?? nextPath.split(/[\\/]/).pop() ?? "model").replace(
                /\.gguf$/i,
                "",
              );
              void onSwitchModel(nextPath, nextId);
            }}
          >
            {(sidecar?.discovered_models ?? []).length === 0 ? (
              <option value={modelPath}>
                {sidecar?.model_id ? formatModelInfo(sidecar.model_id).shortName : "No model"}
              </option>
            ) : (
              sidecar!.discovered_models.map((m) => (
                <option key={m.path} value={m.path}>
                  {formatModelInfo(m.name).shortName}
                </option>
              ))
            )}
          </select>
          <div className="effort-bar" role="group" aria-label="Reasoning effort">
            {(
              [
                ["low", "Low"],
                ["medium", "Med"],
                ["high", "High"],
              ] as Array<[EffortLevel, string]>
            ).map(([level, label]) => (
              <button
                key={level}
                type="button"
                className={`effort-btn ${effort === level ? "active" : ""}`}
                disabled={chatBusy}
                title={`Reasoning effort: ${level}`}
                onClick={() => setEffort(level)}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            className="btn btn-yellow"
            type="submit"
            disabled={
              chatBusy ||
              !(
                (modelPath || sidecar?.healthy || (sidecar?.discovered_models.length ?? 0) > 0) &&
                ragStatus?.sidecar.model_path &&
                ragStatus?.sidecar.healthy
              )
            }
          >
            {chatBusy ? "Thinking..." : "Send"}
          </button>
        </form>
      </div>
    </div>
  );
}
