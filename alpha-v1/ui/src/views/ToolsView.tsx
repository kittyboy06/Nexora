import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type {
  MemoryEntry,
  RagChunk,
  ScreenFrame,
  ToolDescriptor,
  ToolLedgerEntry,
  UiElement,
} from "../types";

type ToolsSubTab = "marketplace" | "ledger" | "memory" | "vision";

export function ToolsView() {
  const [subTab, setSubTab] = useState<ToolsSubTab>("marketplace");
  const [tools, setTools] = useState<ToolDescriptor[]>([]);
  const [toolFilter, setToolFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("All");
  const [ledger, setLedger] = useState<ToolLedgerEntry[]>([]);

  const [memoryInput, setMemoryInput] = useState("");
  const [memoryQuery, setMemoryQuery] = useState("");
  const [memories, setMemories] = useState<MemoryEntry[]>([]);

  const [ragSource, setRagSource] = useState("notes/readme.md");
  const [ragText, setRagText] = useState("");
  const [ragQuery, setRagQuery] = useState("");
  const [ragHits, setRagHits] = useState<RagChunk[]>([]);

  const [researchUrl, setResearchUrl] = useState("");
  const [researchResult, setResearchResult] = useState("");
  const [researchError, setResearchError] = useState<string | null>(null);

  const [visionFrame, setVisionFrame] = useState<ScreenFrame | null>(null);
  const [visionUi, setVisionUi] = useState<UiElement | null>(null);
  const [visionError, setVisionError] = useState<string | null>(null);

  const refresh = () => {
    api.listTools().then(setTools).catch(() => {});
    api.getToolLedger().then(setLedger).catch(() => {});
  };

  useEffect(() => {
    refresh();
  }, []);

  const categories = ["All", ...Array.from(new Set(tools.map((t) => t.category)))];
  const filteredTools = tools.filter((t) => {
    if (categoryFilter !== "All" && t.category !== categoryFilter) return false;
    const q = toolFilter.trim().toLowerCase();
    if (!q) return true;
    return (
      t.name.toLowerCase().includes(q) ||
      t.description.toLowerCase().includes(q) ||
      t.category.toLowerCase().includes(q)
    );
  });

  const handleAddMemory = async () => {
    if (!memoryInput.trim()) return;
    const entry = await api.addMemory("default", memoryInput);
    setMemories((prev) => [entry, ...prev]);
    setMemoryInput("");
  };

  const handleSearchMemory = async () => {
    setMemories(await api.searchMemory(memoryQuery));
  };

  const handleIndexRag = async () => {
    if (!ragText.trim()) return;
    await api.indexRagText(ragSource, ragText);
    setRagText("");
  };

  const handleQueryRag = async () => {
    setRagHits(await api.queryRag(ragQuery));
  };

  const handleFetchResearch = async () => {
    if (!researchUrl.trim()) return;
    setResearchError(null);
    try {
      setResearchResult(await api.fetchResearch(researchUrl.trim()));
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
    <div style={{ padding: "1.25rem", display: "grid", gap: "12px", overflowY: "auto", alignContent: "start" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <h2 style={{ margin: 0 }}>Tools Marketplace</h2>
          <span className="status-pill" style={{ background: "var(--highlight)", color: "var(--highlight-fg)" }}>
            {tools.length} tools · {tools.length} enabled
          </span>
        </div>

        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
          <button className="btn secondary" onClick={refresh}>
            Refresh
          </button>
          <button
            className={`btn ${subTab === "marketplace" ? "highlight" : "secondary"}`}
            onClick={() => setSubTab("marketplace")}
          >
            Installed
          </button>
          <button
            className={`btn ${subTab === "memory" ? "highlight" : "secondary"}`}
            onClick={() => setSubTab("memory")}
          >
            Memory & RAG
          </button>
          <button
            className={`btn ${subTab === "vision" ? "highlight" : "secondary"}`}
            onClick={() => setSubTab("vision")}
          >
            Vision & Web
          </button>
          <button
            className={`btn ${subTab === "ledger" ? "highlight" : "secondary"}`}
            onClick={() => setSubTab("ledger")}
          >
            History ({ledger.length})
          </button>
        </div>
      </div>

      {subTab === "marketplace" && (
        <>
          <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
            <input
              className="input"
              style={{ maxWidth: "280px" }}
              placeholder="Search tools, descriptions, categories..."
              value={toolFilter}
              onChange={(e) => setToolFilter(e.target.value)}
            />
            <select
              className="input"
              style={{ maxWidth: "160px" }}
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
            >
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))",
              gap: "12px",
            }}
          >
            {filteredTools.map((t) => (
              <div key={t.name} className="neo-card" style={{ display: "grid", gap: "8px", alignContent: "space-between" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="suggestion-tag" style={{ background: "var(--scrap-vintage)" }}>
                    {t.category}
                  </span>
                  <span className="suggestion-tag" style={{ background: "var(--surface-2)" }}>
                    {t.tier === "Tier0ReadOnly" ? "Tier 0" : t.tier === "Tier1WorkspaceWrite" ? "Tier 1" : "Tier 2"}
                  </span>
                </div>
                <strong style={{ fontFamily: "monospace", fontSize: "13px" }}>{t.name}</strong>
                <div style={{ fontSize: "12px", color: "var(--muted)" }}>{t.description}</div>
              </div>
            ))}
          </div>
        </>
      )}

      {subTab === "ledger" && (
        <div className="neo-card" style={{ display: "grid", gap: "8px" }}>
          <strong>Tool Execution Ledger</strong>
          {ledger.length === 0 ? (
            <div style={{ color: "var(--muted)", fontSize: "13px" }}>No tool executions recorded yet.</div>
          ) : (
            ledger.map((e) => (
              <div
                key={e.id}
                style={{
                  background: "var(--surface-2)",
                  border: "1.5px solid var(--border)",
                  borderRadius: "8px",
                  padding: "8px 10px",
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: "12px",
                }}
              >
                <div>
                  <strong>{e.tool_name}</strong> ({e.category}) — {e.summary}
                </div>
                <span style={{ fontFamily: "monospace" }}>
                  {e.success ? "OK" : "FAIL"} · {e.duration_ms}ms
                </span>
              </div>
            ))
          )}
        </div>
      )}

      {subTab === "memory" && (
        <>
          <section className="neo-card" style={{ display: "grid", gap: "8px" }}>
            <strong>Memory (SQLite FTS5 + Secret Scrubbing)</strong>
            <div style={{ display: "flex", gap: "8px" }}>
              <input className="input" placeholder="Store a memory..." value={memoryInput} onChange={(e) => setMemoryInput(e.target.value)} />
              <button className="btn" onClick={() => void handleAddMemory()}>Save</button>
            </div>
            <div style={{ display: "flex", gap: "8px" }}>
              <input className="input" placeholder="Search memories..." value={memoryQuery} onChange={(e) => setMemoryQuery(e.target.value)} />
              <button className="btn secondary" onClick={() => void handleSearchMemory()}>Search</button>
            </div>
            {memories.map((m) => (
              <div key={m.id} style={{ fontSize: "13px", color: "var(--muted)" }}>• {m.content}</div>
            ))}
          </section>

          <section className="neo-card" style={{ display: "grid", gap: "8px" }}>
            <strong>RAG Document Indexer</strong>
            <input className="input" value={ragSource} onChange={(e) => setRagSource(e.target.value)} placeholder="Source path" />
            <textarea className="textarea" rows={3} placeholder="Paste document text..." value={ragText} onChange={(e) => setRagText(e.target.value)} />
            <div style={{ display: "flex", gap: "8px" }}>
              <button className="btn" onClick={() => void handleIndexRag()}>Index Text</button>
              <input className="input" placeholder="Query indexed chunks..." value={ragQuery} onChange={(e) => setRagQuery(e.target.value)} />
              <button className="btn secondary" onClick={() => void handleQueryRag()}>Query</button>
            </div>
            {ragHits.map((c) => (
              <div key={c.id} style={{ fontSize: "12px", color: "var(--muted)" }}>[{c.source_path} #{c.chunk_index}] {c.content}</div>
            ))}
          </section>
        </>
      )}

      {subTab === "vision" && (
        <>
          <section className="neo-card" style={{ display: "grid", gap: "8px" }}>
            <strong>Web Research (XML Prompt-Injection Fenced)</strong>
            <div style={{ display: "flex", gap: "8px" }}>
              <input className="input" placeholder="https://example.com" value={researchUrl} onChange={(e) => setResearchUrl(e.target.value)} />
              <button className="btn secondary" onClick={() => void handleFetchResearch()}>Fetch</button>
            </div>
            {researchError && <div style={{ color: "var(--danger)", fontSize: "13px" }}>{researchError}</div>}
            {researchResult && <pre style={{ whiteSpace: "pre-wrap", fontSize: "12px", maxHeight: "180px", overflowY: "auto", margin: 0 }}>{researchResult}</pre>}
          </section>

          <section className="neo-card" style={{ display: "grid", gap: "8px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong>Desktop Vision & UI Inspection</strong>
              <button className="btn secondary" onClick={() => void handleCaptureVision()}>Capture & Inspect</button>
            </div>
            {visionError && <div style={{ color: "var(--danger)", fontSize: "13px" }}>{visionError}</div>}
            {visionUi && <div style={{ fontSize: "13px", color: "var(--muted)" }}>Focused Window: <strong>{visionUi.name}</strong> ({visionUi.role})</div>}
            {visionFrame && <img src={`data:image/png;base64,${visionFrame.png_base64}`} alt="Captured screen" style={{ maxWidth: "420px", borderRadius: "8px", border: "2px solid var(--border)" }} />}
          </section>
        </>
      )}
    </div>
  );
}
