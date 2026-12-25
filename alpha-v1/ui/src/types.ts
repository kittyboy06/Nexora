export type ThemeMode = "dark" | "light" | "high-contrast";
export type NavTab = "chat" | "tasks" | "tools" | "skills" | "models" | "mcp" | "notes" | "docs" | "inbox" | "settings";

export interface NoteEntry {
  id: string;
  title: string;
  body_md: string;
  tags: string;
  pinned: boolean;
  updated_at: string;
}

export interface CalendarEvent {
  id: string;
  title: string;
  due_epoch: number;
  completed: boolean;
  rrule: string | null;
  source: string;
  created_at: string;
}

export interface EmailConfig {
  imap_host: string;
  imap_port: number;
  smtp_host: string;
  smtp_port: number;
  username: string;
  password: string;
}

export interface EmailMessage {
  id: string;
  uid: string;
  sender: string;
  subject: string;
  body_text: string;
  received_at: string;
  summary: string | null;
  tag: string | null;
  is_read: boolean;
}

export interface VoiceStatus {
  voice_dir: string;
  stt_ready: boolean;
  tts_ready: boolean;
  stt_binary: string | null;
  stt_model: string | null;
  tts_binary: string | null;
  tts_model: string | null;
}

export interface SystemStatus {
  app_name: string;
  version: string;
  os: string;
  arch: string;
  data_dir: string;
  models_dir: string;
  workspace_dir: string;
}

export type BackendStatus =
  | "Stopped"
  | "DownloadingSidecar"
  | "Starting"
  | { LoadingModel: { model_name: string } }
  | { Online: { port: number } }
  | { Ready: { port: number } }
  | { Degraded: { reason: string } };

export interface LocalModelInfo {
  id: string;
  name: string;
  path: string;
  size_bytes: number;
}

export interface SidecarInfo {
  binary_path: string;
  active_variant: string | null;
  active_model_path: string | null;
  available_variants: string[];
  status: BackendStatus;
}

export interface Conversation {
  id: string;
  title: string;
  model_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface StoredMessage {
  id: string;
  conversation_id: string;
  role: string;
  content: string;
  created_at: string;
}

export type RiskTier =
  | "Tier0ReadOnly"
  | "Tier1WorkspaceWrite"
  | "Tier2DestructiveOrExternal";

export type AgentEvent =
  | { type: "StateChanged"; payload: { state: string } }
  | { type: "ThinkingDelta"; payload: { text: string } }
  | { type: "ContentDelta"; payload: { text: string } }
  | {
      type: "ToolApprovalRequired";
      payload: {
        request_id: string;
        tool_name: string;
        tier: RiskTier;
        reason: string;
      };
    }
  | {
      type: "ToolResult";
      payload: { tool_name: string; success: boolean; output: string };
    }
  | {
      type: "Error";
      payload: { code: string; message: string; recoverable: boolean };
    }
  | { type: "Done"; payload: { message_id: string } };

export interface MemoryEntry {
  id: string;
  namespace: string;
  content: string;
  created_at: string;
}

export interface RagChunk {
  id: string;
  source_path: string;
  chunk_index: number;
  content: string;
}

export interface SkillMetadata {
  name: string;
  description: string;
  path: string;
  instructions: string;
  enabled: boolean;
}

export interface ScheduledTask {
  id: string;
  name: string;
  interval_secs: number;
  prompt: string;
  enabled: boolean;
  next_run_epoch: number;
}

export interface McpServerConfig {
  name: string;
  command: string;
  args: string[];
  env: Record<string, string>;
}

export interface McpToolInfo {
  name: string;
  description: string | null;
  input_schema: unknown;
}

export interface ScreenFrame {
  width: number;
  height: number;
  png_base64: string;
}

export interface UiElement {
  role: string;
  name: string;
  bounds: [number, number, number, number] | null;
  children: UiElement[];
}

export interface ToolDescriptor {
  name: string;
  category: string;
  tier: RiskTier;
  description: string;
}

export interface ToolLedgerEntry {
  id: string;
  tool_name: string;
  category: string;
  tier: string;
  approved: boolean;
  success: boolean;
  duration_ms: number;
  summary: string;
  created_at: string;
}

export interface TaskRecord {
  id: string;
  title: string;
  prompt: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface TaskStepRecord {
  id: string;
  task_id: string;
  step_index: number;
  description: string;
  tool_name: string | null;
  status: string;
  output: string | null;
  error: string | null;
}

export interface HfModelSummary {
  id: string;
  downloads: number;
  likes: number;
}

export interface GgufMetadata {
  version: number;
  tensor_count: number;
  architecture: string | null;
  name: string | null;
  context_length: number | null;
  quantization: string | null;
}

export interface DownloadProgressPayload {
  bytes_downloaded: number;
  total_bytes: number | null;
}
