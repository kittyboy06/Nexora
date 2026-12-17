import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { MemoryEntry, RagChunk, ScheduledTask, ScreenFrame, SkillMetadata, UiElement } from "../types";

export function ToolsView() {
  const [memoryInput, setMemoryInput] = useState("");
  const [memoryQuery, setMemoryQuery] = useState("");
  const [memories, setMemories] = useState<MemoryEntry[]>([]);

  const [ragSource, setRagSource] = useState("notes/readme.md");
  const [ragText, setRagText] = useState("");
  const [ragQuery, setRagQuery] = useState("");
  const [ragHits, setRagHits] = useState<RagChunk[]>([]);

  const [skills, setSkills] = useState<SkillMetadata[]>([]);
  const [tasks, setTasks] = useState<ScheduledTask[]>([]);
  const [taskName, setTaskName] = useState("");
  const [taskInterval, setTaskInterval] = useState("60");
  const [taskPrompt, setTaskPrompt] = useState("");

  const [researchUrl, setResearchUrl] = useState("");
  const [researchResult, setResearchResult] = useState("");
  const [researchError, setResearchError] = useState<string | null>(null);

  const [visionFrame, setVisionFrame] = useState<ScreenFrame | null>(null);
  const [visionUi, setVisionUi] = useState<UiElement | null>(null);
  const [visionError, setVisionError] = useState<string | null>(null);

  useEffect(() => {
    api.listSkills().then(setSkills).catch(() => {});
    api.listScheduledTasks().then(setTasks).catch(() => {});
  }, []);

  const handleAddMemory = async () => {
    if (!memoryInput.trim()) return;
    const entry = await api.addMemory("default", memoryInput);
    setMemories((prev) => [entry, ...prev]);
    setMemoryInput("");
  };

  const handleSearchMemory = async () => {
    const hits = await api.searchMemory(memoryQuery);
    setMemories(hits);
  };

  const handleIndexRag = async () => {
    if (!ragText.trim()) return;
    await api.indexRagText(ragSource, ragText);
    setRagText("");
  };

  const handleQueryRag = async () => {
    const hits = await api.queryRag(ragQuery);
    setRagHits(hits);
  };

  const handleCreateTask = async () => {
    if (!taskName.trim() || !taskPrompt.trim()) return;
    const secs = Math.max(10, Number.parseInt(taskInterval, 10) || 60);
    const created = await api.createScheduledTask(taskName.trim(), secs, taskPrompt.trim());
    setTasks((prev) => [...prev, created]);
    setTaskName("");
    setTaskPrompt("");
  };

  const handleFetchResearch = async () => {
    if (!researchUrl.trim()) return;
    setResearchError(null);
    try {
      const fenced = await api.fetchResearch(researchUrl.trim());
      setResearchResult(fenced);
    } catch (e) {
      setResearchError(String(e));
    }
  };

  const handleCaptureVision = async () => {
    setVisionError(null);
    try {
      setVisionFrame(await api.captureScreen());
      setVisionUi(await api.inspectUi());
    } catch (e) {
      setVisionError(String(e));
    }
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto" }}>
      <h2 style={{ margin: 0 }}>Memory, RAG, Skills & Scheduler</h2>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Memory (SQLite FTS5 + Secret Scrubbing)</strong>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <input
            className="input"
            placeholder="Store a memory..."
            value={memoryInput}
            onChange={(e) => setMemoryInput(e.target.value)}
          />
          <button className="btn" onClick={() => void handleAddMemory()}>
            Save
          </button>
        </div>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <input
            className="input"
            placeholder="Search memories..."
            value={memoryQuery}
            onChange={(e) => setMemoryQuery(e.target.value)}
          />
          <button className="btn secondary" onClick={() => void handleSearchMemory()}>
            Search
          </button>
        </div>
        {memories.map((m) => (
          <div key={m.id} style={{ fontSize: "0.88rem", color: "var(--muted)" }}>
            • {m.content}
          </div>
        ))}
      </section>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>RAG Document Indexer</strong>
        <input
          className="input"
          value={ragSource}
          onChange={(e) => setRagSource(e.target.value)}
          placeholder="Source path"
        />
        <textarea
          className="textarea"
          rows={3}
          placeholder="Paste document text to chunk & index..."
          value={ragText}
          onChange={(e) => setRagText(e.target.value)}
        />
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <button className="btn" onClick={() => void handleIndexRag()}>
            Index Text
          </button>
          <input
            className="input"
            placeholder="Query indexed chunks..."
            value={ragQuery}
            onChange={(e) => setRagQuery(e.target.value)}
          />
          <button className="btn secondary" onClick={() => void handleQueryRag()}>
            Query
          </button>
        </div>
        {ragHits.map((c) => (
          <div key={c.id} style={{ fontSize: "0.85rem", color: "var(--muted)" }}>
            [{c.source_path} #{c.chunk_index}] {c.content}
          </div>
        ))}
      </section>

      <section className="card">
        <strong>Installed Skills ({skills.length})</strong>
        <div style={{ marginTop: "0.5rem", color: "var(--muted)", fontSize: "0.88rem" }}>
          {skills.length === 0 ? "No skills in data_dir/skills." : skills.map((s) => s.name).join(", ")}
        </div>
      </section>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Web Research (XML Prompt-Injection Fenced)</strong>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <input
            className="input"
            placeholder="https://example.com"
            value={researchUrl}
            onChange={(e) => setResearchUrl(e.target.value)}
          />
          <button className="btn secondary" onClick={() => void handleFetchResearch()}>
            Fetch
          </button>
        </div>
        {researchError && <div style={{ color: "var(--danger)", fontSize: "0.85rem" }}>{researchError}</div>}
        {researchResult && (
          <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.8rem", maxHeight: "180px", overflowY: "auto", margin: 0 }}>
            {researchResult}
          </pre>
        )}
      </section>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <strong>Desktop Vision & UI Inspection</strong>
          <button className="btn secondary" onClick={() => void handleCaptureVision()}>
            Capture & Inspect
          </button>
        </div>
        {visionError && <div style={{ color: "var(--danger)", fontSize: "0.85rem" }}>{visionError}</div>}
        {visionUi && (
          <div style={{ fontSize: "0.85rem", color: "var(--muted)" }}>
            Focused Window: <strong>{visionUi.name}</strong> ({visionUi.role})
          </div>
        )}
        {visionFrame && (
          <img
            src={`data:image/png;base64,${visionFrame.png_base64}`}
            alt="Captured primary screen"
            style={{ maxWidth: "420px", borderRadius: "8px", border: "1px solid var(--border)" }}
          />
        )}
      </section>

      <section className="card" style={{ display: "grid", gap: "0.6rem" }}>
        <strong>Scheduled Tasks ({tasks.length})</strong>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 100px 2fr auto", gap: "0.5rem" }}>
          <input
            className="input"
            placeholder="Task name"
            value={taskName}
            onChange={(e) => setTaskName(e.target.value)}
          />
          <input
            className="input"
            type="number"
            min={10}
            value={taskInterval}
            onChange={(e) => setTaskInterval(e.target.value)}
          />
          <input
            className="input"
            placeholder="Prompt to run"
            value={taskPrompt}
            onChange={(e) => setTaskPrompt(e.target.value)}
          />
          <button className="btn" onClick={() => void handleCreateTask()}>
            Schedule
          </button>
        </div>
        <div style={{ color: "var(--muted)", fontSize: "0.88rem" }}>
          {tasks.length === 0
            ? "No scheduled tasks configured."
            : tasks.map((t) => `${t.name} (every ${t.interval_secs}s)`).join(" • ")}
        </div>
      </section>
    </div>
  );
}
