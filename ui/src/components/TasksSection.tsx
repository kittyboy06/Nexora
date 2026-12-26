import { useState } from "react";
import type { NexoraClient } from "../api";
import type { Objective, ObjectiveDetail, OperatingMode } from "../types";

interface TasksSectionProps {
  client: NexoraClient;
  objectives: Objective[];
  selectedId: string | null;
  detail: ObjectiveDetail | null;
  showNewComposer: boolean;
  error: string | null;
  onSelectObjective: (id: string | null) => void;
  onSetShowNewComposer: (show: boolean) => void;
  onCreateTask: (
    title: string,
    description: string,
    mode: OperatingMode,
  ) => Promise<void>;
  onProposeDemoPlan: () => Promise<void>;
  onRefresh: () => Promise<void>;
}

export function TasksSection({
  client,
  objectives,
  selectedId,
  detail,
  showNewComposer,
  error,
  onSelectObjective,
  onSetShowNewComposer,
  onCreateTask,
  onProposeDemoPlan,
  onRefresh,
}: TasksSectionProps) {
  const [taskSearch, setTaskSearch] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newMode, setNewMode] = useState<OperatingMode>("supervised");

  const filteredObjectives = objectives.filter((o) =>
    o.title.toLowerCase().includes(taskSearch.toLowerCase()),
  );

  return (
    <div className="tasks-split">
      <aside className="tasks-list-pane">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <strong>Tasks</strong>
          <button
            className="btn btn-yellow"
            onClick={() => {
              onSelectObjective(null);
              onSetShowNewComposer(true);
            }}
          >
            + New
          </button>
        </div>
        <input
          id="task-search-input"
          name="taskSearch"
          className="neo-input"
          placeholder="Search tasks"
          value={taskSearch}
          onChange={(e) => setTaskSearch(e.target.value)}
        />
        {filteredObjectives.length === 0 ? (
          <div className="muted">No tasks yet.</div>
        ) : (
          filteredObjectives.map((o) => (
            <div
              key={o.id}
              className={`task-row ${selectedId === o.id ? "active" : ""}`}
              onClick={() => {
                onSelectObjective(o.id);
                onSetShowNewComposer(false);
              }}
            >
              <div style={{ fontWeight: 700, fontSize: 13 }}>{o.title}</div>
              <div className="muted" style={{ marginTop: 4 }}>
                {o.status} · {o.operating_mode}
              </div>
            </div>
          ))
        )}
      </aside>

      <section className="tasks-detail-pane">
        {error && <div className="error-banner">{error}</div>}

        {(showNewComposer || !detail) && (
          <form
            className="neo-card"
            onSubmit={(e) => {
              e.preventDefault();
              if (newTitle.trim()) {
                void onCreateTask(newTitle, newDesc, newMode).then(() => {
                  setNewTitle("");
                  setNewDesc("");
                });
              }
            }}
          >
            <div className="row" style={{ marginBottom: 12 }}>
              <strong>New Task</strong>
              <span className="tag tag-yellow">COMPOSER</span>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <input
                id="new-task-title"
                name="taskTitle"
                className="neo-input"
                placeholder="Task title"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
              />
              <textarea
                id="new-task-description"
                name="taskDescription"
                className="neo-textarea"
                rows={4}
                placeholder="Describe the task..."
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
              />
              <div className="row" style={{ justifyContent: "space-between" }}>
                <select
                  id="new-task-mode"
                  name="operatingMode"
                  className="neo-select"
                  style={{ width: 180 }}
                  value={newMode}
                  onChange={(e) => setNewMode(e.target.value as OperatingMode)}
                >
                  <option value="supervised">Supervised</option>
                  <option value="autopilot">Autopilot</option>
                  <option value="collaborative">Collaborative</option>
                  <option value="chat">Chat / Explain</option>
                </select>
                <button className="btn btn-blue" type="submit">
                  Create Task
                </button>
              </div>
            </div>
          </form>
        )}

        {detail && !showNewComposer && (
          <>
            <div className="neo-card">
              <div className="row" style={{ justifyContent: "space-between" }}>
                <div>
                  <div style={{ fontSize: 18, fontWeight: 800 }}>
                    {detail.objective.title}
                  </div>
                  <div className="muted" style={{ marginTop: 4 }}>
                    {detail.objective.description || "No description"} · v
                    {detail.objective.version}
                  </div>
                </div>
                <div className="row">
                  <span className="tag tag-yellow">{detail.objective.status}</span>
                  {detail.objective.status === "created" && (
                    <button
                      className="btn btn-blue"
                      onClick={() => void onProposeDemoPlan()}
                    >
                      Propose Plan
                    </button>
                  )}
                  {detail.objective.status === "ready" && (
                    <button
                      className="btn btn-yellow"
                      onClick={() =>
                        void client.runObjective(detail.objective.id).then(onRefresh)
                      }
                    >
                      Run Agent Loop
                    </button>
                  )}
                  {detail.objective.status === "running" && (
                    <button
                      className="btn"
                      onClick={() =>
                        void client
                          .transitionObjective(
                            detail.objective.id,
                            "paused",
                            "user paused",
                          )
                          .then(onRefresh)
                      }
                    >
                      Pause
                    </button>
                  )}
                  {detail.objective.status === "paused" && (
                    <button
                      className="btn btn-yellow"
                      onClick={() =>
                        void client
                          .transitionObjective(
                            detail.objective.id,
                            "running",
                            "user resumed",
                          )
                          .then(onRefresh)
                      }
                    >
                      Resume
                    </button>
                  )}
                  {!["completed", "cancelled", "failed"].includes(
                    detail.objective.status,
                  ) && (
                    <button
                      className="btn btn-red"
                      onClick={() =>
                        void client
                          .transitionObjective(
                            detail.objective.id,
                            "cancelled",
                            "user cancelled",
                          )
                          .then(onRefresh)
                      }
                    >
                      Cancel
                    </button>
                  )}
                </div>
              </div>
            </div>

            <div className="neo-card">
              <div
                className="row"
                style={{ justifyContent: "space-between", marginBottom: 10 }}
              >
                <strong>Plan &amp; Steps ({detail.steps.length})</strong>
                {detail.objective.status === "awaiting_plan_approval" &&
                  detail.plans.length > 0 && (
                    <button
                      className="btn btn-blue"
                      onClick={() =>
                        void client
                          .approvePlan(
                            detail.objective.id,
                            detail.plans[detail.plans.length - 1].id,
                          )
                          .then(onRefresh)
                      }
                    >
                      Approve Plan v{detail.plans[detail.plans.length - 1].version}
                    </button>
                  )}
              </div>
              {detail.steps.length === 0 ? (
                <div className="muted">No plan proposed yet.</div>
              ) : (
                detail.steps.map((s) => (
                  <div
                    key={s.id}
                    className="row"
                    style={{
                      justifyContent: "space-between",
                      padding: "8px 0",
                      borderBottom: "1px solid rgba(128,128,128,0.2)",
                    }}
                  >
                    <div>
                      <div style={{ fontWeight: 600 }}>{s.goal}</div>
                      <div className="muted">
                        {s.description} · risk: {s.risk_tier}
                      </div>
                    </div>
                    <span className="tag">{s.status}</span>
                  </div>
                ))
              )}
            </div>

            {detail.approvals.length > 0 && (
              <div className="neo-card">
                <strong>Approvals</strong>
                {detail.approvals.map((a) => (
                  <div
                    key={a.id}
                    className="row"
                    style={{
                      justifyContent: "space-between",
                      padding: "8px 0",
                      borderBottom: "1px solid rgba(128,128,128,0.2)",
                    }}
                  >
                    <div>
                      <div>
                        <strong>{a.action_summary}</strong> → <code>{a.target}</code>
                      </div>
                      <div className="muted">
                        Risk: {a.risk_tier} · Policy: {a.matched_policy} ·{" "}
                        {a.consequences}
                      </div>
                    </div>
                    {a.status === "pending" ? (
                      <div className="row">
                        <button
                          className="btn btn-blue"
                          onClick={() =>
                            void client.decideApproval(a.id, true).then(onRefresh)
                          }
                        >
                          Approve
                        </button>
                        <button
                          className="btn btn-red"
                          onClick={() =>
                            void client.decideApproval(a.id, false).then(onRefresh)
                          }
                        >
                          Reject
                        </button>
                      </div>
                    ) : (
                      <span className="tag">{a.status}</span>
                    )}
                  </div>
                ))}
              </div>
            )}

            {detail.evidence.length > 0 && (
              <div className="neo-card">
                <strong>Verified Evidence ({detail.evidence.length})</strong>
                {detail.evidence.map((ev) => (
                  <div key={ev.id} style={{ padding: "6px 0" }}>
                    <span className="tag tag-auto">{ev.kind}</span>{" "}
                    <span style={{ fontSize: 13 }}>{ev.summary}</span>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
