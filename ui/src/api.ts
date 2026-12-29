import type {
  Approval,
  AuthMeResponse,
  AuthSessionResponse,
  BrowseResponse,
  ChatTurnResponse,
  CombinedLearning,
  Conversation,
  EmbeddingStatus,
  HealthResponse,
  MemoryItem,
  Objective,
  ObjectiveDetail,
  ObjectiveState,
  OperatingMode,
  PairedDevice,
  PolicyRule,
  RagHit,
  RagStats,
  RagStatusResponse,
  RuntimeStatus,
  SidecarStatus,
  StepState,
  UserAccount,
  UserRole,
} from "./types";

export class NexoraClient {
  constructor(
    public readonly baseUrl: string,
    public readonly token: string,
  ) {}

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${this.token}`,
        ...(init?.headers ?? {}),
      },
    });
    if (!res.ok) {
      const body = await res.text();
      throw new Error(`${res.status} ${res.statusText}: ${body}`);
    }
    return res.json() as Promise<T>;
  }

  health(): Promise<HealthResponse> {
    return fetch(`${this.baseUrl}/api/v1/health`).then((r) => r.json());
  }

  listObjectives(): Promise<Objective[]> {
    return this.request("/api/v1/objectives");
  }

  createObjective(input: {
    title: string;
    description: string;
    operating_mode: OperatingMode;
    workspace_scope: string;
  }): Promise<Objective> {
    return this.request("/api/v1/objectives", {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  getObjectiveDetail(id: string): Promise<ObjectiveDetail> {
    return this.request(`/api/v1/objectives/${id}`);
  }

  transitionObjective(
    id: string,
    status: ObjectiveState,
    reason: string,
  ): Promise<Objective> {
    return this.request(`/api/v1/objectives/${id}/transition`, {
      method: "POST",
      body: JSON.stringify({ status, reason }),
    });
  }

  runObjective(id: string): Promise<{ status: string; objective_id: string }> {
    return this.request(`/api/v1/objectives/${id}/run`, {
      method: "POST",
    });
  }

  proposePlan(
    id: string,
    reason: string,
    steps: Array<{
      client_ref: string;
      goal: string;
      description: string;
      depends_on_refs: string[];
    }>,
  ) {
    return this.request(`/api/v1/objectives/${id}/plans`, {
      method: "POST",
      body: JSON.stringify({ reason, steps }),
    });
  }

  approvePlan(objectiveId: string, planId: string): Promise<Objective> {
    return this.request(
      `/api/v1/objectives/${objectiveId}/plans/${planId}/approve`,
      {
        method: "POST",
        body: JSON.stringify({ approved_by: "user" }),
      },
    );
  }

  transitionStep(stepId: string, status: StepState, reason: string) {
    return this.request(`/api/v1/steps/${stepId}/transition`, {
      method: "POST",
      body: JSON.stringify({ status, reason }),
    });
  }

  decideApproval(approvalId: string, granted: boolean): Promise<Approval> {
    return this.request(`/api/v1/approvals/${approvalId}/decide`, {
      method: "POST",
      body: JSON.stringify({ granted, decided_by: "user" }),
    });
  }

  // ── Continuity Systems (M3) ──
  listConversations(): Promise<Conversation[]> {
    return this.request("/api/v1/conversations");
  }

  createConversation(title: string): Promise<Conversation> {
    return this.request("/api/v1/conversations", {
      method: "POST",
      body: JSON.stringify({ title, exclude_from_learning: false }),
    });
  }

  listMessages(conversationId: string): Promise<import("./types").ArchiveMessage[]> {
    return this.request(`/api/v1/conversations/${conversationId}/messages`);
  }

  appendMessage(
    conversationId: string,
    role: string,
    content: string,
    objective_id?: string,
  ) {
    return this.request(`/api/v1/conversations/${conversationId}/messages`, {
      method: "POST",
      body: JSON.stringify({ role, content, objective_id }),
    });
  }

  excludeConversation(id: string, excluded: boolean): Promise<Conversation> {
    return this.request(`/api/v1/conversations/${id}/exclude`, {
      method: "POST",
      body: JSON.stringify({ excluded }),
    });
  }

  deleteConversation(id: string): Promise<void> {
    return fetch(`${this.baseUrl}/api/v1/conversations/${id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${this.token}` },
    }).then(() => undefined);
  }

  listMemories(): Promise<MemoryItem[]> {
    return this.request("/api/v1/memories");
  }

  createMemory(statement: string, category = "explicit_preference"): Promise<MemoryItem> {
    return this.request("/api/v1/memories", {
      method: "POST",
      body: JSON.stringify({ category, statement }),
    });
  }

  confirmMemory(id: string): Promise<MemoryItem> {
    return this.request(`/api/v1/memories/${id}/confirm`, { method: "POST" });
  }

  deleteMemory(id: string): Promise<void> {
    return fetch(`${this.baseUrl}/api/v1/memories/${id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${this.token}` },
    }).then(() => undefined);
  }

  getLearning(): Promise<CombinedLearning | null> {
    return this.request("/api/v1/learning");
  }

  updateLearning(summary: string): Promise<CombinedLearning> {
    return this.request("/api/v1/learning", {
      method: "PUT",
      body: JSON.stringify({ summary }),
    });
  }

  clearLearning(): Promise<void> {
    return fetch(`${this.baseUrl}/api/v1/learning`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${this.token}` },
    }).then(() => undefined);
  }

  listRules(): Promise<PolicyRule[]> {
    return this.request("/api/v1/rules");
  }

  toggleRule(id: string, enabled: boolean): Promise<PolicyRule> {
    return this.request(`/api/v1/rules/${id}/toggle`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
  }

  authStatus(): Promise<{ needs_setup: boolean }> {
    return fetch(`${this.baseUrl}/api/v1/auth/status`).then((r) => r.json());
  }

  authSetup(
    username: string,
    password: string,
    device_name?: string,
  ): Promise<AuthSessionResponse> {
    return this.request("/api/v1/auth/setup", {
      method: "POST",
      body: JSON.stringify({ username, password, device_name }),
    });
  }

  authLogin(
    username: string,
    password: string,
    device_name?: string,
  ): Promise<AuthSessionResponse> {
    return this.request("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password, device_name }),
    });
  }

  authRefresh(refresh_token: string): Promise<AuthSessionResponse> {
    return this.request("/api/v1/auth/refresh", {
      method: "POST",
      body: JSON.stringify({ refresh_token }),
    });
  }

  authLogout(refresh_token: string): Promise<void> {
    return fetch(`${this.baseUrl}/api/v1/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token }),
    }).then(() => undefined);
  }

  authMe(): Promise<AuthMeResponse> {
    return this.request("/api/v1/auth/me");
  }

  pairDevice(device_name: string, platform = "windows"): Promise<PairedDevice> {
    return this.request("/api/v1/devices/pair", {
      method: "POST",
      body: JSON.stringify({ device_name, platform }),
    });
  }

  revokeDevice(id: string): Promise<void> {
    return fetch(`${this.baseUrl}/api/v1/devices/${id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${this.token}` },
    }).then(() => undefined);
  }

  adminListUsers(): Promise<UserAccount[]> {
    return this.request("/api/v1/admin/users");
  }

  adminCreateUser(
    username: string,
    password: string,
    role: UserRole = "user",
    email?: string,
  ): Promise<UserAccount> {
    return this.request("/api/v1/admin/users", {
      method: "POST",
      body: JSON.stringify({ username, email: email || undefined, password, role }),
    });
  }

  adminToggleUser(id: string, disabled: boolean): Promise<UserAccount> {
    return this.request(`/api/v1/admin/users/${id}/toggle`, {
      method: "POST",
      body: JSON.stringify({ disabled }),
    });
  }

  ragStatus(): Promise<RagStatusResponse> {
    return this.request("/api/v1/rag/status");
  }

  updateRagConfig(cfg: {
    models_dir?: string;
    model_path?: string;
    restart?: boolean;
  }): Promise<EmbeddingStatus> {
    return this.request("/api/v1/rag/config", {
      method: "POST",
      body: JSON.stringify(cfg),
    });
  }

  browseModelsDir(path = ""): Promise<BrowseResponse> {
    return this.request(`/api/v1/models/browse?path=${encodeURIComponent(path)}`);
  }

  ragStart(): Promise<{ healthy: boolean }> {
    return this.request("/api/v1/rag/start", { method: "POST" });
  }

  ragIndexDocs(): Promise<{ indexed_chunks: number; stats: RagStats }> {
    return this.request("/api/v1/rag/index-docs", { method: "POST" });
  }

  ragSearch(q: string, limit = 8): Promise<RagHit[]> {
    return this.request(
      `/api/v1/rag/search?q=${encodeURIComponent(q)}&limit=${limit}`,
    );
  }

  modelsStatus(): Promise<SidecarStatus> {
    return this.request("/api/v1/models/status");
  }

  runtimeStatus(): Promise<RuntimeStatus> {
    return this.request("/api/v1/models/runtime");
  }

  downloadRuntime(variant: "cpu" | "cuda", tag?: string): Promise<RuntimeStatus> {
    return this.request("/api/v1/models/runtime/download", {
      method: "POST",
      body: JSON.stringify({ variant, tag }),
    });
  }

  updateModelsConfig(cfg: {
    compute_backend?: "auto" | "cuda" | "cpu";
    binary_path?: string;
    models_dir?: string;
    model_path?: string;
    model_id?: string;
    quantization?: "Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS";
    context_size?: number;
    gpu_layers?: number;
    port?: number;
    restart?: boolean;
  }): Promise<SidecarStatus> {
    return this.request("/api/v1/models/config", {
      method: "POST",
      body: JSON.stringify(cfg),
    });
  }

  startSidecar(): Promise<SidecarStatus> {
    return this.request("/api/v1/models/start", { method: "POST" });
  }

  stopSidecar(): Promise<SidecarStatus> {
    return this.request("/api/v1/models/stop", { method: "POST" });
  }

  sendChat(
    message: string,
    conversation_id?: string | null,
    effort: "low" | "medium" | "high" = "medium",
  ): Promise<ChatTurnResponse> {
    return this.request("/api/v1/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        conversation_id: conversation_id ?? null,
        effort,
      }),
    });
  }

  async streamChat(
    message: string,
    conversation_id: string | null | undefined,
    onDelta: (delta: string) => void,
    onDone: (res: ChatTurnResponse) => void,
    effort: "low" | "medium" | "high" = "medium",
  ): Promise<void> {
    const res = await fetch(`${this.baseUrl}/api/v1/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${this.token}`,
      },
      body: JSON.stringify({
        message,
        conversation_id: conversation_id ?? null,
        effort,
      }),
    });
    if (!res.ok || !res.body) {
      const body = await res.text();
      throw new Error(`${res.status} ${res.statusText}: ${body}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let currentEvent = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let nlIdx: number;
      while ((nlIdx = buffer.indexOf("\n")) !== -1) {
        const line = buffer.slice(0, nlIdx).replace(/\r$/, "");
        buffer = buffer.slice(nlIdx + 1);

        if (line.startsWith("event:")) {
          currentEvent = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          const dataStr = line.slice(5).trim();
          if (!dataStr) continue;
          const parsed = JSON.parse(dataStr);
          if (currentEvent === "token" && typeof parsed.delta === "string") {
            onDelta(parsed.delta);
          } else if (currentEvent === "done") {
            onDone(parsed as ChatTurnResponse);
            return;
          } else if (currentEvent === "error") {
            throw new Error(parsed.error || "Stream error");
          }
        } else if (line === "") {
          currentEvent = "message";
        }
      }
    }
  }

  wsUrl(sinceSequence: number, objectiveId?: string): string {
    const url = new URL(`${this.baseUrl}/api/v1/events/ws`);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("since_sequence", String(sinceSequence));
    url.searchParams.set("token", this.token);
    if (objectiveId) {
      url.searchParams.set("objective_id", objectiveId);
    }
    return url.toString();
  }
}
