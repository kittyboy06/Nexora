import { Channel, invoke } from "@tauri-apps/api/core";
import type {
  AgentEvent,
  BackendStatus,
  Conversation,
  LocalModelInfo,
  McpServerConfig,
  McpToolInfo,
  MemoryEntry,
  RagChunk,
  ScheduledTask,
  ScreenFrame,
  SidecarInfo,
  SkillMetadata,
  StoredMessage,
  SystemStatus,
  UiElement,
} from "../types";

export const api = {
  getSystemStatus: () => invoke<SystemStatus>("get_system_status"),
  getBackendStatus: () => invoke<BackendStatus>("get_backend_status"),
  getSidecarInfo: () => invoke<SidecarInfo>("get_sidecar_info"),
  setActiveSidecarVariant: (variant: string | null) =>
    invoke<void>("set_active_sidecar_variant", { variant }),
  startModel: (modelPath: string) => invoke<BackendStatus>("start_model", { modelPath }),
  stopSidecar: () => invoke<BackendStatus>("stop_sidecar"),
  listModels: () => invoke<LocalModelInfo[]>("list_models"),

  listConversations: () => invoke<Conversation[]>("list_conversations"),
  createConversation: (title: string, modelId?: string) =>
    invoke<Conversation>("create_conversation", { title, modelId: modelId ?? null }),
  getMessages: (conversationId: string) =>
    invoke<StoredMessage[]>("get_messages", { conversationId }),
  deleteConversation: (conversationId: string) =>
    invoke<void>("delete_conversation", { conversationId }),

  sendMessage: (
    conversationId: string,
    content: string,
    onEvent: (event: AgentEvent) => void,
  ) => {
    const channel = new Channel<AgentEvent>();
    channel.onmessage = onEvent;
    return invoke<string>("send_message", {
      conversationId,
      content,
      onEvent: channel,
    });
  },

  resolveToolApproval: (requestId: string, approved: boolean) =>
    invoke<boolean>("resolve_tool_approval", { requestId, approved }),
  cancelRun: () => invoke<void>("cancel_run"),
  fetchResearch: (url: string) => invoke<string>("fetch_research", { url }),
  captureScreen: () => invoke<ScreenFrame>("capture_screen"),
  inspectUi: () => invoke<UiElement>("inspect_ui"),
  toggleCompanionWindow: () => invoke<boolean>("toggle_companion_window"),

  addMemory: (namespace: string, content: string) =>
    invoke<MemoryEntry>("add_memory", { namespace, content }),
  searchMemory: (query: string, limit = 10) =>
    invoke<MemoryEntry[]>("search_memory", { query, limit }),

  indexRagText: (sourcePath: string, text: string) =>
    invoke<number>("index_rag_text", { sourcePath, text }),
  queryRag: (query: string, limit = 10) =>
    invoke<RagChunk[]>("query_rag", { query, limit }),

  listSkills: () => invoke<SkillMetadata[]>("list_skills"),
  renderSkillsXml: () => invoke<string>("render_skills_xml"),

  vaultListKeys: () => invoke<string[]>("vault_list_keys"),
  vaultSetSecret: (key: string, value: string) =>
    invoke<void>("vault_set_secret", { key, value }),
  vaultDeleteSecret: (key: string) => invoke<boolean>("vault_delete_secret", { key }),

  listMcpServers: () => invoke<McpServerConfig[]>("list_mcp_servers"),
  addMcpServer: (server: McpServerConfig) =>
    invoke<McpServerConfig[]>("add_mcp_server", { server }),
  removeMcpServer: (name: string) => invoke<McpServerConfig[]>("remove_mcp_server", { name }),
  probeMcpTools: (name: string) => invoke<McpToolInfo[]>("probe_mcp_tools", { name }),

  listScheduledTasks: () => invoke<ScheduledTask[]>("list_scheduled_tasks"),
  createScheduledTask: (name: string, intervalSecs: number, prompt: string) =>
    invoke<ScheduledTask>("create_scheduled_task", { name, intervalSecs, prompt }),
};
