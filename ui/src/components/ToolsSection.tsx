import { useEffect, useState } from "react";
import type { NexoraClient } from "../api";
import type { RagHit, RagStatusResponse } from "../types";

interface ToolsSectionProps {
  mode: "tools" | "skills" | "mcp";
  client: NexoraClient;
  token: string;
  ragStatus: RagStatusResponse | null;
  onSetRagStatus: (status: RagStatusResponse) => void;
  onOpenModels: () => void;
}

export function ToolsSection({
  mode,
  client,
  token,
  ragStatus,
  onSetRagStatus,
  onOpenModels,
}: ToolsSectionProps) {
  const [ragQuery, setRagQuery] = useState("");
  const [ragHits, setRagHits] = useState<RagHit[]>([]);
  const [busy, setBusy] = useState(false);
  const [ragError, setRagError] = useState<string | null>(null);

  useEffect(() => {
    if (mode !== "tools" || !token) return;
    void client
      .ragStatus()
      .then(onSetRagStatus)
      .catch(() => undefined);
  }, [client, mode, onSetRagStatus, token]);

  const hasEmbeddingModel = Boolean(ragStatus?.sidecar.model_path);
  const embeddingHealthy = Boolean(ragStatus?.sidecar.healthy);

  if (mode === "tools") {
    return (
      <div className="page-pad">
        <div className="page-header">
          <div className="row">
            <h2 style={{ margin: 0 }}>Tools &amp; Hybrid RAG</h2>
            <span className="tag tag-yellow">3 M2 read-only tools</span>
            {ragStatus && (
              <span className="tag tag-auto">
                {embeddingHealthy
                  ? `Embeddings: ${ragStatus.sidecar.model_id} · ${ragStatus.sidecar.active_backend || "CPU"}`
                  : hasEmbeddingModel
                    ? ragStatus.sidecar.running
                      ? `Embeddings Starting (${ragStatus.sidecar.active_backend || "CPU"})`
                      : "Embeddings Required (Stopped)"
                    : "Embedding Model Missing"}
              </span>
            )}
          </div>
          <div className="row">
            {ragStatus && !embeddingHealthy && hasEmbeddingModel && (
              <button
                className="btn"
                disabled={busy || !token}
                onClick={() => {
                  setBusy(true);
                  setRagError(null);
                  void client
                    .ragStart()
                    .then(() => client.ragStatus().then(onSetRagStatus))
                    .catch((e) => setRagError(e instanceof Error ? e.message : String(e)))
                    .finally(() => setBusy(false));
                }}
              >
                Start Embeddings
              </button>
            )}
            {ragStatus && !hasEmbeddingModel && (
              <button className="btn" type="button" onClick={onOpenModels}>
                Open Models
              </button>
            )}
            <button
              className="btn btn-blue"
              disabled={busy || !token || !embeddingHealthy}
              onClick={() => {
                setBusy(true);
                setRagError(null);
                void client
                  .ragIndexDocs()
                  .then(() => client.ragStatus().then(onSetRagStatus))
                  .catch((e) => setRagError(e instanceof Error ? e.message : String(e)))
                  .finally(() => setBusy(false));
              }}
            >
              {busy ? "Indexing..." : "Index Workspace Docs"}
            </button>
          </div>
        </div>

        {ragStatus && !hasEmbeddingModel && (
          <div className="error-banner">
            Embedding RAG is required: place an embedding GGUF model (e.g.{" "}
            <code>Qwen3-Embedding-0.6B-Q8_0.gguf</code>) in your models folder to enable indexing and search.
          </div>
        )}
        {ragError && <div className="error-banner">{ragError}</div>}

        <div className="neo-card">
          <strong>Registered M2 Read-Only Tools</strong>
          <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
            <div>
              <span className="tag tag-auto">fs.list</span> — List directory entries inside approved workspace
            </div>
            <div>
              <span className="tag tag-auto">fs.read</span> — Read bounded UTF-8 file contents (symlink-escape protected)
            </div>
            <div>
              <span className="tag tag-auto">fs.search</span> — Search text across workspace files
            </div>
          </div>
        </div>

        <div className="neo-card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div>
              <strong>Hybrid RAG Search (SQLite FTS5 + Vector RRF)</strong>
              <div className="muted" style={{ fontSize: 12 }}>
                Indexed chunks: {ragStatus?.stats.total_chunks ?? 0}
                {ragStatus &&
                  ragStatus.stats.by_kind.length > 0 &&
                  ` (${ragStatus.stats.by_kind.map((k) => `${k.source_kind}: ${k.count}`).join(" · ")})`}
              </div>
            </div>
          </div>

          <form
            className="row"
            style={{ marginTop: 12 }}
            onSubmit={(e) => {
              e.preventDefault();
              if (!ragQuery.trim() || !token) return;
              setBusy(true);
              setRagError(null);
              void client
                .ragSearch(ragQuery.trim(), 10)
                .then(setRagHits)
                .catch((err) => setRagError(err instanceof Error ? err.message : String(err)))
                .finally(() => setBusy(false));
            }}
          >
            <input
              className="neo-input"
              style={{ flex: 1, minWidth: 220 }}
              placeholder="Search chats, memories, workspace docs, and tools..."
              value={ragQuery}
              onChange={(e) => setRagQuery(e.target.value)}
            />
            <button className="btn btn-yellow" type="submit" disabled={busy || !token}>
              Search
            </button>
          </form>

          {ragHits.length > 0 && (
            <div style={{ marginTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
              {ragHits.map((h) => (
                <div
                  key={h.chunk_id}
                  style={{
                    padding: "10px 12px",
                    border: "1.5px solid var(--border)",
                    borderRadius: 8,
                    background: "var(--surface-alt)",
                  }}
                >
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <div className="row">
                      <span className="tag tag-memory">{h.source_kind}</span>
                      <strong style={{ fontSize: 13 }}>{h.title}</strong>
                    </div>
                    <span className="muted">
                      RRF {h.rrf_score.toFixed(4)}
                      {h.fts_rank ? ` · FTS #${h.fts_rank}` : ""}
                      {h.vec_score !== null ? ` · Vec ${h.vec_score.toFixed(2)}` : ""}
                    </span>
                  </div>
                  <div className="muted" style={{ marginTop: 6, fontSize: 12.5 }}>
                    {h.snippet}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="page-pad">
      <div className="page-header">
        <h2 style={{ margin: 0 }}>
          {mode === "skills" ? "Skills Registry" : "MCP & Secret Vault"}
        </h2>
        <span className="tag tag-memory">Planned in M6</span>
      </div>
      <div className="neo-card">
        <div className="muted">
          {mode === "skills"
            ? "Skill discovery, dependency resolution, and policy-subordinate instruction injection will be wired in Milestone M6."
            : "MCP server lifecycle, schema validation, and OS-protected secret vault integration will be wired in Milestone M6."}
        </div>
      </div>
    </div>
  );
}
