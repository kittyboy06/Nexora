import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import { MessageContent } from "../components/MessageContent";

export function DocsView() {
  const [files, setFiles] = useState<string[]>([]);
  const [activePath, setActivePath] = useState("notes.md");
  const [content, setContent] = useState("");
  const [preview, setPreview] = useState(false);
  const [status, setStatus] = useState<string | null>(null);

  const loadFiles = () => {
    api.listWorkspaceFiles().then(setFiles).catch(() => {});
  };

  useEffect(() => {
    loadFiles();
  }, []);

  const openFile = async (path: string) => {
    setActivePath(path);
    setStatus(null);
    try {
      setContent(await api.readWorkspaceFile(path));
    } catch (e) {
      setStatus(String(e));
    }
  };

  const saveFile = async () => {
    if (!activePath.trim()) return;
    setStatus(null);
    try {
      const saved = await api.writeWorkspaceFile(activePath.trim(), content);
      setStatus(`Saved ${saved}`);
      loadFiles();
    } catch (e) {
      setStatus(String(e));
    }
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", alignContent: "start" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>Workspace Document Editor</h2>
        <div style={{ display: "flex", gap: "8px" }}>
          <button className="btn secondary" onClick={() => setPreview((p) => !p)}>
            {preview ? "Edit" : "Preview"}
          </button>
          <button className="btn highlight" onClick={() => void saveFile()}>
            Save
          </button>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "220px 1fr", gap: "1rem" }}>
        <aside className="neo-card" style={{ display: "grid", gap: "6px", alignContent: "start" }}>
          <strong>Workspace Files</strong>
          {files.map((f) => (
            <button
              key={f}
              className={`btn ${activePath === f ? "highlight" : "secondary"}`}
              style={{ textAlign: "left", fontSize: "12px", padding: "5px 8px" }}
              onClick={() => void openFile(f)}
            >
              {f}
            </button>
          ))}
        </aside>

        <section className="neo-card" style={{ display: "grid", gap: "10px" }}>
          <input
            className="input"
            value={activePath}
            onChange={(e) => setActivePath(e.target.value)}
            placeholder="Relative path inside workspace (e.g., draft.md)"
          />
          {preview ? (
            <div style={{ minHeight: "320px", padding: "8px", border: "1.5px solid var(--border)", borderRadius: "8px" }}>
              <MessageContent text={content} />
            </div>
          ) : (
            <textarea
              className="textarea"
              rows={16}
              style={{ fontFamily: "monospace", fontSize: "13px" }}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Write Markdown, CSV, or code..."
            />
          )}
          {status && <div style={{ fontSize: "12px", color: "var(--muted)" }}>{status}</div>}
        </section>
      </div>
    </div>
  );
}
