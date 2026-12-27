import { useState } from "react";
import type { NexoraClient } from "../api";
import type { RagStatusResponse, SidecarStatus } from "../types";
import { formatModelInfo } from "../utils/modelFormat";
import { IconInfo } from "./Icons";

interface ModelsSectionProps {
  client: NexoraClient;
  token: string;
  sidecar: SidecarStatus | null;
  ragStatus: RagStatusResponse | null;
  modelsDir: string;
  modelPath: string;
  error: string | null;
  onSetSidecar: (sc: SidecarStatus) => void;
  onSetModelsDir: (v: string) => void;
  onSetModelPath: (v: string) => void;
  onSetModelId: (v: string) => void;
  onRefreshRag: () => Promise<void>;
  onStartEmbeddings: () => Promise<void>;
  onError: (msg: string | null) => void;
  onTrackSidecarLoad: (
    label: string,
    action: () => Promise<SidecarStatus>,
  ) => Promise<void>;
}

export function ModelsSection({
  client,
  token,
  sidecar,
  ragStatus,
  modelsDir,
  modelPath,
  error,
  onSetSidecar,
  onSetModelsDir,
  onSetModelPath,
  onSetModelId,
  onRefreshRag,
  onStartEmbeddings,
  onError,
  onTrackSidecarLoad,
}: ModelsSectionProps) {
  const [expandedInfoPath, setExpandedInfoPath] = useState<string | null>(null);

  return (
    <div className="page-pad">
      <div className="page-header">
        <div className="row">
          <h2 style={{ margin: 0 }}>Models</h2>
          <span className="tag tag-yellow">
            {sidecar
              ? `${sidecar.available_models.length} models · ${sidecar.healthy ? "Sidecar Healthy" : sidecar.running ? "Starting..." : "Stopped"}`
              : "llama.cpp · GGUF"}
          </span>
          {sidecar && (
            <span className="tag tag-auto">
              {sidecar.nvidia_gpu_detected ? "NVIDIA CUDA Ready" : "CPU Mode"}
            </span>
          )}
          {ragStatus && (
            <span className="tag tag-auto">
              {ragStatus.sidecar.healthy
                ? `RAG: ${ragStatus.sidecar.model_id}`
                : ragStatus.sidecar.model_path
                  ? "RAG: Embedding Stopped"
                  : "RAG: Embedding Model Missing"}
            </span>
          )}
        </div>
      </div>

      {ragStatus && !ragStatus.sidecar.model_path && (
        <div className="error-banner">
          Embedding RAG is required: include an embedding GGUF model (e.g.{" "}
          <code>Qwen3-Embedding-0.6B-Q8_0.gguf</code>) in your models folder to proceed.
        </div>
      )}
      {ragStatus && ragStatus.sidecar.model_path && !ragStatus.sidecar.healthy && (
        <div className="error-banner" style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
          <span>
            Embedding RAG model (<code>{ragStatus.sidecar.model_id}</code>) is detected but not running.
          </span>
          <button type="button" className="btn btn-blue" onClick={() => void onStartEmbeddings()}>
            Start Embeddings
          </button>
        </div>
      )}

      {error && <div className="error-banner">{error}</div>}

      <div className="neo-card">
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (!token) return;
            const trimmed = modelsDir.trim();
            localStorage.setItem("nexora_models_dir", trimmed);
            void client
              .updateModelsConfig({ models_dir: trimmed, restart: false })
              .then((sc) => {
                onSetSidecar(sc);
                onSetModelsDir(sc.models_dir);
                void onRefreshRag();
              })
              .catch((err) => onError(err instanceof Error ? err.message : String(err)));
          }}
        >
          <strong style={{ whiteSpace: "nowrap" }}>Models folder</strong>
          <input
            id="models-dir-top"
            name="modelsDirTop"
            className="neo-input"
            style={{ flex: 1, minWidth: 220 }}
            placeholder="Select or enter models folder path (e.g. D:\Models)"
            value={modelsDir}
            onChange={(e) => onSetModelsDir(e.target.value)}
          />
          <button className="btn btn-blue" type="submit" disabled={!token}>
            Apply &amp; Scan
          </button>
        </form>
      </div>

      <div className="neo-card">
        <strong>Installed Models ({sidecar?.discovered_models.length ?? 0})</strong>
        <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
          {!sidecar || sidecar.discovered_models.length === 0 ? (
            <div className="muted">
              No <code>.gguf</code> files found in <code>{modelsDir}</code>. Enter a folder
              containing <code>.gguf</code> files above and click <strong>Apply &amp; Scan</strong>.
            </div>
          ) : (
            sidecar.discovered_models.map((m) => {
              const isActive = m.path === modelPath;
              const info = formatModelInfo(m.name, m.size_bytes);
              const showInfo = expandedInfoPath === m.path;
              return (
                <div
                  key={m.path}
                  style={{
                    padding: "8px 10px",
                    border: "1.5px solid var(--border)",
                    borderRadius: 8,
                    background: isActive ? "var(--surface-alt)" : "transparent",
                  }}
                >
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <div className="row" style={{ gap: 8 }}>
                      <strong style={{ fontSize: 13.5 }}>{info.shortName}</strong>
                      <button
                        type="button"
                        className={`info-icon-btn ${showInfo ? "active" : ""}`}
                        title={`${info.fullName} · ${info.quantization} · ${info.sizeLabel}`}
                        aria-label={`Model info for ${info.shortName}`}
                        onClick={() =>
                          setExpandedInfoPath(showInfo ? null : m.path)
                        }
                      >
                        <IconInfo />
                      </button>
                    </div>
                    <button
                      className={`btn ${isActive ? "btn-yellow" : "btn-blue"}`}
                      disabled={!token}
                      onClick={() => {
                        const derivedId = m.name.replace(/\.gguf$/i, "");
                        onSetModelPath(m.path);
                        onSetModelId(derivedId);
                        void onTrackSidecarLoad(`Loading ${info.shortName}`, () =>
                          client
                            .updateModelsConfig({
                              compute_backend: "auto",
                              models_dir: modelsDir,
                              model_path: m.path,
                              model_id: derivedId,
                              restart: true,
                            })
                            .then((sc) => {
                              onSetSidecar(sc);
                              return sc;
                            }),
                        );
                      }}
                    >
                      {isActive ? "Active ✓" : "Use Model"}
                    </button>
                  </div>
                  {showInfo && (
                    <div className="model-info-box">
                      <div>
                        <span className="muted">File:</span> <code>{info.fullName}</code>
                      </div>
                      <div>
                        <span className="muted">Quantization:</span>{" "}
                        <strong>{info.quantization}</strong>
                      </div>
                      <div>
                        <span className="muted">Size:</span> <strong>{info.sizeLabel}</strong>
                      </div>
                      <div>
                        <span className="muted">Role:</span> <strong>{info.role}</strong>
                      </div>
                      <div style={{ gridColumn: "1 / -1" }}>
                        <span className="muted">Path:</span> <code>{m.path}</code>
                      </div>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
