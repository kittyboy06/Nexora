import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { SkillMetadata } from "../types";

export function SkillsView() {
  const [skills, setSkills] = useState<SkillMetadata[]>([]);
  const [selected, setSelected] = useState<SkillMetadata | null>(null);
  const [xmlPreview, setXmlPreview] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .listSkills()
      .then((list) => {
        setSkills(list);
        if (!selected && list.length > 0) setSelected(list[0]);
      })
      .catch((e) => setError(String(e)));
    api.renderSkillsXml().then(setXmlPreview).catch(() => {});
  };

  useEffect(() => {
    load();
  }, []);

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>Markdown Skills</h2>
        <button className="btn secondary" onClick={load}>
          Rescan
        </button>
      </div>

      {error && <div className="card">{error}</div>}

      <div style={{ display: "grid", gridTemplateColumns: "240px 1fr", gap: "1rem" }}>
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
          {skills.length === 0 ? (
            <div style={{ color: "var(--muted)", fontSize: "0.88rem" }}>
              No skills found in data_dir/skills.
            </div>
          ) : (
            skills.map((s) => (
              <button
                key={s.name}
                className={`nav-btn ${selected?.name === s.name ? "active" : ""}`}
                onClick={() => setSelected(s)}
              >
                {s.name}
              </button>
            ))
          )}
        </div>

        <div className="card" style={{ display: "grid", gap: "0.6rem" }}>
          {selected ? (
            <>
              <strong>{selected.name}</strong>
              <div style={{ color: "var(--muted)", fontSize: "0.88rem" }}>{selected.description}</div>
              <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.85rem", margin: 0 }}>
                {selected.instructions}
              </pre>
            </>
          ) : (
            <div style={{ color: "var(--muted)" }}>Select a skill to inspect its instructions.</div>
          )}
        </div>
      </div>

      {xmlPreview && (
        <details className="card">
          <summary>System Prompt XML Preview</summary>
          <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.8rem", marginTop: "0.5rem" }}>
            {xmlPreview}
          </pre>
        </details>
      )}
    </div>
  );
}
