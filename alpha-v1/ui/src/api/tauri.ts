import { Channel, invoke } from "@tauri-apps/api/core";
import type {
  AgentEvent,
  BackendStatus,
  CalendarEvent,
  Conversation,
  DownloadProgressPayload,
  EmailConfig,
  EmailMessage,
  GgufMetadata,
  HfModelSummary,
  LocalModelInfo,
  McpServerConfig,
  McpToolInfo,
  MemoryEntry,
  NoteEntry,
  RagChunk,
  ScheduledTask,
  ScreenFrame,
  SidecarInfo,
  SkillMetadata,
  StoredMessage,
  SystemStatus,
  TaskRecord,
  TaskStepRecord,
  ToolDescriptor,
  ToolLedgerEntry,
  UiElement,
  VoiceStatus,
} from "../types";

export const api = {
  getSystemStatus: () => invoke<SystemStatus>("get_system_status"),
  getBackendStatus: () => invoke<BackendStatus>("get_backend_status"),
  getBackendLogs: () => invoke<string[]>("get_backend_logs"),
  getSidecarInfo: () => invoke<SidecarInfo>("get_sidecar_info"),
  setActiveSidecarVariant: (variant: string | null) =>
    invoke<void>("set_active_sidecar_variant", { variant }),
  startModel: (modelPath: string) => invoke<BackendStatus>("start_model", { modelPath }),
  stopSidecar: () => invoke<BackendStatus>("stop_sidecar"),
  listModels: () => invoke<LocalModelInfo[]>("list_models"),
  getModelsDir: () => invoke<string>("get_models_dir"),
  setModelsDir: (modelsDir: string) => invoke<LocalModelInfo[]>("set_models_dir", { modelsDir }),
  pickModelsFolder: () => invoke<string | null>("pick_models_folder"),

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

  resolveToolApproval: (requestId: string, approved: boolean, allowSession?: boolean) =>
    invoke<boolean>("resolve_tool_approval", { requestId, approved, allowSession: allowSession ?? false }),
  cancelRun: (conversationId?: string) =>
    invoke<void>("cancel_run", { conversationId: conversationId ?? null }),
  exportConversationMarkdown: (conversationId: string) =>
    invoke<string>("export_conversation_markdown", { conversationId }),
  runBackup: () => invoke<string>("run_backup"),
  exportDiagnostics: () => invoke<string>("export_diagnostics"),
  getAppLogs: (limit = 200) => invoke<string[]>("get_app_logs", { limit }),
  clearLogs: () => invoke<void>("clear_logs"),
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
  setSkillEnabled: (name: string, enabled: boolean) =>
    invoke<void>("set_skill_enabled", { name, enabled }),
  importSkillFolder: (folderPath: string) =>
    invoke<SkillMetadata>("import_skill_folder", { folderPath }),
  openSkillsFolder: () => invoke<void>("open_skills_folder"),
  deleteSkill: (name: string) => invoke<void>("delete_skill", { name }),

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
  listTools: () => invoke<ToolDescriptor[]>("list_tools"),
  getToolLedger: (limit = 50) => invoke<ToolLedgerEntry[]>("get_tool_ledger", { limit }),
  listTasks: () => invoke<TaskRecord[]>("list_tasks"),
  createTask: (title: string, prompt: string) =>
    invoke<TaskRecord>("create_task", { title, prompt }),
  getTaskSteps: (taskId: string) => invoke<TaskStepRecord[]>("get_task_steps", { taskId }),
  cancelTask: (taskId: string) => invoke<void>("cancel_task", { taskId }),
  searchHfModels: (query: string) => invoke<HfModelSummary[]>("search_hf_models", { query }),
  getGgufMetadata: (path: string) => invoke<GgufMetadata>("get_gguf_metadata", { path }),
  downloadHfModel: (
    repoId: string,
    filename: string,
    onProgress: (p: DownloadProgressPayload) => void,
  ) => {
    const channel = new Channel<DownloadProgressPayload>();
    channel.onmessage = onProgress;
    return invoke<string>("download_hf_model", {
      repoId,
      filename,
      onProgress: channel,
    });
  },

  listNotes: () => invoke<NoteEntry[]>("list_notes"),
  createNote: (title: string, bodyMd: string, tags: string) =>
    invoke<NoteEntry>("create_note", { title, bodyMd, tags }),
  deleteNote: (id: string) => invoke<boolean>("delete_note", { id }),
  listCalendarEvents: () => invoke<CalendarEvent[]>("list_calendar_events"),
  addCalendarEvent: (title: string, dueEpoch: number) =>
    invoke<CalendarEvent>("add_calendar_event", { title, dueEpoch }),
  toggleCalendarEvent: (id: string) => invoke<boolean>("toggle_calendar_event", { id }),

  listWorkspaceFiles: () => invoke<string[]>("list_workspace_files"),
  readWorkspaceFile: (path: string) => invoke<string>("read_workspace_file", { path }),
  writeWorkspaceFile: (path: string, content: string) =>
    invoke<string>("write_workspace_file", { path, content }),

  hasEmailConfig: () => invoke<boolean>("has_email_config"),
  saveEmailConfig: (cfg: EmailConfig) => invoke<void>("save_email_config", { cfg }),
  listEmailMessages: () => invoke<EmailMessage[]>("list_email_messages"),
  sendEmailSmtp: (to: string, subject: string, body: string) =>
    invoke<string>("send_email_smtp", { to, subject, body }),

  getVoiceStatus: () => invoke<VoiceStatus>("get_voice_status"),
  transcribeAudioWav: (wavBytes: number[]) =>
    invoke<string>("transcribe_audio_wav", { wavBytes }),
  synthesizeSpeechWav: (text: string) =>
    invoke<number[]>("synthesize_speech_wav", { text }),
};
