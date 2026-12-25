import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import { IconPlus, IconSidebar } from "../components/Icons";
import type { TaskRecord, TaskStepRecord } from "../types";

export function TasksView() {
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [filter, setFilter] = useState("");
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [steps, setSteps] = useState<TaskStepRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .listTasks()
      .then((list) => {
        setTasks(list);
        if (!selectedId && list.length > 0 && !creating) {
          setSelectedId(list[0].id);
        }
      })
      .catch((e) => setError(String(e)));
  };

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setSteps([]);
      return;
    }
    api.getTaskSteps(selectedId).then(setSteps).catch(() => {});
  }, [selectedId]);

  const handleCreate = async () => {
    if (!title.trim() || !prompt.trim()) return;
    setError(null);
    try {
      const created = await api.createTask(title.trim(), prompt.trim());
      setTasks((prev) => [created, ...prev]);
      setSelectedId(created.id);
      setCreating(false);
      setTitle("");
      setPrompt("");
    } catch (e) {
      setError(String(e));
    }
  };

  const handleCancel = async (id: string) => {
    await api.cancelTask(id);
    load();
  };

  const filteredTasks = tasks.filter(
    (t) =>
      t.title.toLowerCase().includes(filter.toLowerCase()) ||
      t.prompt.toLowerCase().includes(filter.toLowerCase()),
  );
  const selectedTask = tasks.find((t) => t.id === selectedId) ?? null;

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: drawerOpen ? "264px 1fr" : "1fr",
        height: "100%",
      }}
    >
      {drawerOpen && (
        <aside
          style={{
            borderRight: "2px solid var(--border)",
            background: "var(--surface-2)",
            padding: "16px",
            display: "flex",
            flexDirection: "column",
            gap: "12px",
            overflowY: "auto",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" }}>
            <strong style={{ fontSize: "16px" }}>Tasks</strong>
            <div style={{ display: "flex", gap: "6px" }}>
              <button className="icon-btn" title="Hide tasks list" onClick={() => setDrawerOpen(false)}>
                <IconSidebar />
              </button>
              <button
                className="btn highlight"
                style={{ padding: "4px 10px", display: "inline-flex", alignItems: "center", gap: "4px" }}
                onClick={() => {
                  setCreating(true);
                  setSelectedId(null);
                }}
              >
                <IconPlus />
                <span>New</span>
              </button>
            </div>
          </div>

          <input
            className="input"
            placeholder="Search tasks"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />

          <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
            {filteredTasks.length === 0 ? (
              <div style={{ fontSize: "12px", color: "var(--muted)", padding: "6px 4px" }}>
                No tasks yet.
              </div>
            ) : (
              filteredTasks.map((t) => (
                <button
                  key={t.id}
                  className={`nav-btn ${!creating && t.id === selectedId ? "active" : ""}`}
                  onClick={() => {
                    setCreating(false);
                    setSelectedId(t.id);
                  }}
                >
                  <div style={{ fontWeight: 700 }}>{t.title}</div>
                  <div style={{ fontSize: "11px", opacity: 0.75 }}>{t.status}</div>
                </button>
              ))
            )}
          </div>
        </aside>
      )}

      <section style={{ padding: "1.25rem", overflowY: "auto", position: "relative" }}>
        {!drawerOpen && (
          <button
            className="icon-btn"
            style={{ marginBottom: "12px" }}
            title="Show tasks list"
            onClick={() => setDrawerOpen(true)}
          >
            <IconSidebar />
          </button>
        )}

        {error && (
          <div className="neo-card" style={{ borderColor: "var(--danger)", color: "var(--danger)", marginBottom: "12px" }}>
            {error}
          </div>
        )}

        {creating || !selectedTask ? (
          <div className="neo-card" style={{ display: "grid", gap: "14px", maxWidth: "820px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                <h2 style={{ margin: 0, fontSize: "18px" }}>New Task</h2>
                <span className="suggestion-tag" style={{ background: "var(--highlight)", color: "var(--highlight-fg)" }}>
                  COMPOSER
                </span>
              </div>
              {selectedTask && (
                <button className="btn secondary" onClick={() => setCreating(false)}>
                  Cancel
                </button>
              )}
            </div>

            <div
              style={{
                background: "var(--surface-2)",
                border: "1.5px solid var(--border)",
                borderRadius: "8px",
                padding: "12px",
                display: "grid",
                gap: "10px",
              }}
            >
              <input
                className="input"
                placeholder="Task title"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
              <textarea
                className="textarea"
                rows={4}
                placeholder="Describe the task..."
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button className="btn" onClick={() => void handleCreate()}>
                  Create Task
                </button>
              </div>
            </div>
          </div>
        ) : (
          <div className="neo-card" style={{ display: "grid", gap: "14px", maxWidth: "860px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                <h2 style={{ margin: 0, fontSize: "18px" }}>Task detail</h2>
                <span className="suggestion-tag" style={{ background: "var(--highlight)", color: "var(--highlight-fg)" }}>
                  {selectedTask.status}
                </span>
              </div>
              <div style={{ display: "flex", gap: "8px" }}>
                <button className="btn secondary" onClick={load}>
                  Refresh
                </button>
                <button className="btn danger" onClick={() => void handleCancel(selectedTask.id)}>
                  Cancel task
                </button>
              </div>
            </div>

            <div
              style={{
                background: "var(--surface-2)",
                border: "1.5px solid var(--border)",
                borderRadius: "8px",
                padding: "12px",
                display: "grid",
                gap: "6px",
              }}
            >
              <span style={{ fontSize: "11px", fontWeight: 700, color: "var(--muted)" }}>Prompt</span>
              <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: "13px" }}>
                {selectedTask.prompt}
              </pre>
            </div>

            <strong style={{ fontSize: "14px" }}>Execution steps</strong>

            {steps.map((s) => (
              <div
                key={s.id}
                style={{
                  background: "var(--surface-2)",
                  border: "1.5px solid var(--border)",
                  borderRadius: "8px",
                  padding: "10px 12px",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                }}
              >
                <span style={{ fontSize: "13px" }}>{s.description}</span>
                <span style={{ fontSize: "11px", fontFamily: "monospace", color: "var(--muted)" }}>
                  {s.status}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
