import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { SkillMetadata } from "../types";

type StatusFilter = "all" | "active" | "disabled";

export function SkillsView() {
  const [skills, setSkills] = useState<SkillMetadata[]>([]);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [filter, setFilter] = useState("");
  const [importPath, setImportPath] = useState("");
  const [showImportBar, setShowImportBar] = useState(true);
  const [selected, setSelected] = useState<SkillMetadata | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api.listSkills().then(setSkills).catch((e) => setError(String(e)));
  };

  useEffect(() => {
    load();
  }, []);

  const toggleSkill = async (skill: SkillMetadata) => {
    setError(null);
    try {
      await api.setSkillEnabled(skill.name, !skill.enabled);
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  const handleImport = async () => {
    if (!importPath.trim()) return;
    setError(null);
    try {
      await api.importSkillFolder(importPath.trim());
      setImportPath("");
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  const handleDelete = async (name: string) => {
    setError(null);
    try {
      await api.deleteSkill(name);
      if (selected?.name === name) setSelected(null);
      load();
    } catch (e) {
      setError(String(e));
    }
  };

  const activeCount = skills.filter((s) => s.enabled).length;

  const filtered = skills.filter((s) => {
    if (statusFilter === "active" && !s.enabled) return false;
    if (statusFilter === "disabled" && s.enabled) return false;
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q);
  });

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "12px", overflowY: "auto", alignContent: "start" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <h2 style={{ margin: 0 }}>Skills</h2>
          <span className="status-pill" style={{ background: "var(--highlight)", color: "var(--highlight-fg)" }}>
            {skills.length} installed · {activeCount} active
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
          <input
            className="input"
            style={{ width: "210px" }}
            placeholder="Filter skills"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <button className="btn secondary" onClick={load}>
            Refresh
          </button>
          <button className="btn highlight" onClick={() => setShowImportBar((v) => !v)}>
            Import
          </button>
          <span className="btn highlight" style={{ cursor: "default" }}>
            Installed
          </span>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div style={{ display: "flex", gap: "8px" }}>
          {(["all", "active", "disabled"] as StatusFilter[]).map((mode) => (
            <button
              key={mode}
              className={`btn ${statusFilter === mode ? "highlight" : "secondary"}`}
              style={{ padding: "4px 12px", fontSize: "12px", textTransform: "capitalize" }}
              onClick={() => setStatusFilter(mode)}
            >
              {mode}
            </button>
          ))}
        </div>
        <span style={{ fontSize: "12px", fontFamily: "monospace", color: "var(--muted)" }}>
          Loaded {skills.length} installed skills.
        </span>
      </div>

      {showImportBar && (
        <div
          className="neo-card"
          style={{
            background: "var(--surface-2)",
            padding: "10px 12px",
            display: "flex",
            alignItems: "center",
            gap: "8px",
          }}
        >
          <input
            className="input"
            style={{ flex: 1 }}
            placeholder="Local skill folder path (must contain SKILL.md)"
            value={importPath}
            onChange={(e) => setImportPath(e.target.value)}
          />
          <button className="btn" onClick={() => void handleImport()}>
            Import folder
          </button>
          <button className="btn secondary" onClick={() => void api.openSkillsFolder()}>
            Open folder
          </button>
        </div>
      )}

      {error && (
        <div className="neo-card" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
          {error}
        </div>
      )}

      {filtered.length === 0 ? (
        <div className="neo-card" style={{ color: "var(--muted)" }}>
          No skills match the current filter.
        </div>
      ) : (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))",
            gap: "12px",
          }}
        >
          {filtered.map((s) => (
            <div
              key={s.name}
              className="neo-card"
              style={{
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                gap: "12px",
                minHeight: "160px",
              }}
            >
              <div style={{ display: "grid", gap: "8px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="suggestion-tag" style={{ background: "var(--scrap-vintage)" }}>
                    skill
                  </span>
                  <span
                    className="suggestion-tag"
                    style={{
                      background: s.enabled ? "var(--ok)" : "var(--scrap-lavender)",
                      color: "var(--ink)",
                    }}
                  >
                    {s.enabled ? "ACTIVE" : "DISABLED"}
                  </span>
                </div>
                <strong style={{ fontSize: "14px" }}>{s.name}</strong>
                <div style={{ fontSize: "12px", color: "var(--muted)" }}>{s.description}</div>
              </div>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "6px" }}>
                <span style={{ fontSize: "11px", fontFamily: "monospace", color: "var(--muted)" }}>
                  SKILL.md
                </span>
                <div style={{ display: "flex", gap: "6px" }}>
                  <button
                    className="btn secondary"
                    style={{ padding: "4px 8px", fontSize: "11px" }}
                    onClick={() => setSelected(s)}
                  >
                    Inspect
                  </button>
                  <button
                    className="btn"
                    style={{ padding: "4px 8px", fontSize: "11px" }}
                    onClick={() => void toggleSkill(s)}
                  >
                    {s.enabled ? "Disable" : "Enable"}
                  </button>
                  <button
                    className="btn danger"
                    style={{ padding: "4px 8px", fontSize: "11px" }}
                    title="Delete skill"
                    onClick={() => void handleDelete(s.name)}
                  >
                    Del
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {selected && (
        <div className="neo-card" style={{ display: "grid", gap: "8px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong>{selected.name}</strong>
            <button className="btn secondary" onClick={() => setSelected(null)}>
              Close
            </button>
          </div>
          <pre style={{ whiteSpace: "pre-wrap", fontSize: "12px", margin: 0 }}>{selected.instructions}</pre>
        </div>
      )}
    </div>
  );
}
