import type {
  Approval,
  HealthResponse,
  Objective,
  ObjectiveDetail,
  ObjectiveState,
  OperatingMode,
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
