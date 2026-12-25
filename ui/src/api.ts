import type {
  Approval,
  Conversation,
  HealthResponse,
  MemoryItem,
  Objective,
  ObjectiveDetail,
  ObjectiveState,
  OperatingMode,
  PolicyRule,
  SidecarStatus,
  StepState,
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

  listRules(): Promise<PolicyRule[]> {
    return this.request("/api/v1/rules");
  }

  toggleRule(id: string, enabled: boolean): Promise<PolicyRule> {
    return this.request(`/api/v1/rules/${id}/toggle`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
  }

  modelsStatus(): Promise<SidecarStatus> {
    return this.request("/api/v1/models/status");
  }

  startSidecar(): Promise<SidecarStatus> {
    return this.request("/api/v1/models/start", { method: "POST" });
  }

  stopSidecar(): Promise<SidecarStatus> {
    return this.request("/api/v1/models/stop", { method: "POST" });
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
