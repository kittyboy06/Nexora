import { useEffect, useState } from "react";
import type { NexoraClient } from "../api";
import type { ArchiveMessage, Conversation, RagStatusResponse, SidecarStatus } from "../types";
import { formatModelInfo } from "../utils/modelFormat";
import { IconClose, IconPlus, IconSidebar, NexoraLogo } from "./Icons";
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
            <span style={{ fontWeight: 500, fontSize: 13 }}>
              Chats <span className="mono muted">({conversations.length})</span>
            </span>
            <div className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
              <button
                className="btn btn-yellow btn-sm"
                onClick={() => {
                  onSelectConversation(null);
                  onSetChatMessages([]);
                }}
              >
                <IconPlus />
                <span>New</span>
              </button>
              <button
                type="button"
                className="btn btn-icon"
                style={{ width: 28, height: 28 }}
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
                      fontWeight: 500,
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
                    className="btn btn-red btn-icon"
                    style={{ width: 24, height: 24, flexShrink: 0 }}
                    aria-label="Delete conversation"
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
                    <IconClose />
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
                    ? "Select a chat model and an embedding model in Models to continue"
                    : !hasChatModel
                      ? "Select a chat model in Models to continue"
                      : "Select an embedding model in Models to enable RAG before chatting"}
                </span>
                <button type="button" className="btn btn-blue" onClick={onOpenModels}>
                  Open Models
                </button>
              </div>
            );
          }
          if (!embeddingReady) {
            const embeddingStarting = Boolean(ragStatus?.sidecar.running);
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
                  {embeddingStarting
                    ? `Starting embedding sidecar (${ragStatus?.sidecar.model_id || "embedding model"})…`
                    : `Embedding RAG sidecar (${ragStatus?.sidecar.model_id || "embedding model"}) must be running to proceed.`}
                </span>
                {!embeddingStarting && (
                  <button type="button" className="btn btn-blue" onClick={() => void onStartEmbeddings()}>
                    Start Embeddings
                  </button>
                )}
              </div>
            );
          }
          return null;
        })()}

        {chatMessages.length === 0 ? (
          <div className="chat-hero">
            <div className="hero-title">
              <NexoraLogo size={40} />
              <div>
                <div style={{ fontSize: 22, fontWeight: 500, lineHeight: 1.2 }}>NEXORA</div>
                <div className="muted">Local autonomous intelligence</div>
              </div>
            </div>

            <div className="hero-grid">
              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Organize workspace",
                    "Inspect and organize files in my workspace",
                  )
                }
              >
                <div className="prompt-card-meta">Workspace</div>
                <div className="prompt-card-title">Organize workspace</div>
                <div className="prompt-card-desc">
                  Inspect files and tidy folders under policy
                </div>
              </button>

              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Search knowledge",
                    "Search my indexed notes and summarize key architecture decisions",
                  )
                }
              >
                <div className="prompt-card-meta">Memory and RAG</div>
                <div className="prompt-card-title">Search knowledge</div>
                <div className="prompt-card-desc">
                  Retrieve notes and summarize architecture decisions
                </div>
              </button>

              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Run diagnostics",
                    "Check the workspace directory and run diagnostics",
                  )
                }
              >
                <div className="prompt-card-meta">Automation</div>
                <div className="prompt-card-title">Run diagnostics</div>
                <div className="prompt-card-desc">
                  Inspect workspace health and verify tool access
                </div>
              </button>

              <button
                className="prompt-card"
                onClick={() =>
                  void onCreateTask(
                    "Read local docs",
                    "Read and summarize local documentation safely",
                  )
                }
              >
                <div className="prompt-card-meta">Research</div>
                <div className="prompt-card-title">Read local docs</div>
                <div className="prompt-card-desc">
                  Summarize local documentation with citations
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
                  <div className="chat-role-label">
                    {m.role === "user" ? (
                      <span>You</span>
                    ) : (
                      <span>
                        NEXORA
                        {m.model_id ? (
                          <span className="mono"> · {m.model_id}</span>
                        ) : null}
                      </span>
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
