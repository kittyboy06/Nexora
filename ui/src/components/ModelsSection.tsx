import { useEffect, useState } from "react";
import type { NexoraClient } from "../api";
import type { BrowseResponse, RagStatusResponse, RuntimeStatus, SidecarStatus } from "../types";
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
  const [ragDir, setRagDir] = useState(ragStatus?.sidecar.models_dir ?? "");
  const [browseTarget, setBrowseTarget] = useState<"chat" | "rag" | null>(null);
  const [browseData, setBrowseData] = useState<BrowseResponse | null>(null);
  const [browseLoading, setBrowseLoading] = useState(false);
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null);
  const [runtimeDownloading, setRuntimeDownloading] = useState<"cpu" | "cuda" | null>(null);

  useEffect(() => {
    if (!token) return;
    void client
      .runtimeStatus()
      .then(setRuntime)
      .catch(() => undefined);
  }, [client, token]);

  const handleDownloadRuntime = async (variant: "cpu" | "cuda") => {
    setRuntimeDownloading(variant);
    onError(null);
    try {
      const updated = await client.downloadRuntime(variant);
      setRuntime(updated);
      const sc = await client.modelsStatus();
      onSetSidecar(sc);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setRuntimeDownloading(null);
    }
  };

  useEffect(() => {
    if (ragStatus?.sidecar.models_dir) {
      setRagDir(ragStatus.sidecar.models_dir);
    }
  }, [ragStatus?.sidecar.models_dir]);

  const openBrowser = async (target: "chat" | "rag", initialPath: string) => {
    setBrowseTarget(target);
    setBrowseLoading(true);
    onError(null);
    try {
      const res = await client.browseModelsDir(initialPath.trim());
      setBrowseData(res);
    } catch {
      try {
        const rootRes = await client.browseModelsDir("");
        setBrowseData(rootRes);
      } catch (err) {
        onError(err instanceof Error ? err.message : String(err));
        setBrowseTarget(null);
      }
    } finally {
      setBrowseLoading(false);
    }
  };

  const navigateBrowser = async (nextPath: string) => {
    setBrowseLoading(true);
    onError(null);
    try {
      const res = await client.browseModelsDir(nextPath);
      setBrowseData(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setBrowseLoading(false);
    }
  };

  const activeRagPath = ragStatus?.sidecar.model_path ?? "";
  const combinedDiscovered = (() => {
    const map = new Map<string, { path: string; name: string; size_bytes: number }>();
    for (const m of sidecar?.discovered_models ?? []) {
      map.set(m.path, m);
    }
    for (const m of ragStatus?.sidecar.discovered_models ?? []) {
      if (!map.has(m.path)) map.set(m.path, m);
    }
    return Array.from(map.values());
  })();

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
              Chat: {sidecar.active_backend || (sidecar.nvidia_gpu_detected ? "GPU" : "CPU")}
            </span>
          )}
          {ragStatus && (
            <span className="tag tag-auto">
              {ragStatus.sidecar.healthy
                ? `RAG: ${ragStatus.sidecar.model_id} · ${ragStatus.sidecar.active_backend || "CPU"}`
                : ragStatus.sidecar.model_path
                  ? ragStatus.sidecar.running
                    ? `RAG: Starting (${ragStatus.sidecar.active_backend || "CPU"})`
                    : "RAG: Embedding Stopped"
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
            {ragStatus.sidecar.running
              ? `Starting embedding model (${ragStatus.sidecar.model_id})…`
              : `Embedding RAG model (${ragStatus.sidecar.model_id}) is detected but not running.`}
          </span>
          {!ragStatus.sidecar.running && (
            <button type="button" className="btn btn-blue" onClick={() => void onStartEmbeddings()}>
              Start Embeddings
            </button>
          )}
        </div>
      )}

      {error && <div className="error-banner">{error}</div>}

      {runtime && (
        <div className="neo-card" style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 240 }}>
            <strong>Embedded llama-server Runtime</strong>
            <span className="muted" style={{ fontSize: 12, wordBreak: "break-all" }}>
              {runtime.active_binary}
            </span>
            <div className="row" style={{ gap: 6, flexWrap: "wrap", marginTop: 2 }}>
              <span className="tag tag-yellow">
                Running on {runtime.active_backend || (sidecar?.active_backend ?? "CPU")}
              </span>
              {runtime.embedded_bundled && (
                <span className="tag tag-auto">Bundled in build</span>
              )}
              {runtime.embedded_installed && (
                <span className="tag tag-auto">Embedded extracted</span>
              )}
              {runtime.cpu_installed && (
                <span className="tag tag-auto">
                  CPU {runtime.installed_cpu_tag ? `(${runtime.installed_cpu_tag})` : "installed"}
                </span>
              )}
              {runtime.cuda_installed && (
                <span className="tag tag-auto">
                  CUDA {runtime.installed_cuda_tag ? `(${runtime.installed_cuda_tag})` : "installed"}
                </span>
              )}
            </div>
          </div>
          <div className="row" style={{ gap: 8 }}>
            <button
              type="button"
              className="btn"
              disabled={!token || runtimeDownloading !== null}
              onClick={() => void handleDownloadRuntime("cpu")}
            >
              {runtimeDownloading === "cpu" ? "Downloading CPU..." : runtime.cpu_installed ? "Update CPU Runtime" : "Download CPU Runtime"}
            </button>
            {runtime.nvidia_gpu_detected && (
              <button
                type="button"
                className="btn btn-blue"
                disabled={!token || runtimeDownloading !== null}
                onClick={() => void handleDownloadRuntime("cuda")}
              >
                {runtimeDownloading === "cuda" ? "Downloading CUDA..." : runtime.cuda_installed ? "Update CUDA Runtime" : "Download CUDA Runtime"}
              </button>
            )}
          </div>
        </div>
      )}

      <div className="neo-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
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
          <strong style={{ whiteSpace: "nowrap", minWidth: 130 }}>Models folder</strong>
          <input
            id="models-dir-top"
            name="modelsDirTop"
            className="neo-input"
            style={{ flex: 1, minWidth: 220 }}
            placeholder="Backend folder path (e.g. /mnt/models or D:\Models)"
            value={modelsDir}
            onChange={(e) => onSetModelsDir(e.target.value)}
          />
          <button
            type="button"
            className="btn"
            disabled={!token}
            onClick={() => void openBrowser("chat", modelsDir)}
          >
            Browse Server
          </button>
          <button className="btn btn-blue" type="submit" disabled={!token}>
            Apply &amp; Scan
          </button>
        </form>

        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (!token) return;
            const trimmed = ragDir.trim() || modelsDir.trim();
            void client
              .updateRagConfig({ models_dir: trimmed, restart: false })
              .then(() => onRefreshRag())
              .catch((err) => onError(err instanceof Error ? err.message : String(err)));
          }}
        >
          <strong style={{ whiteSpace: "nowrap", minWidth: 130 }}>RAG folder</strong>
          <input
            id="rag-models-dir"
            name="ragModelsDir"
            className="neo-input"
            style={{ flex: 1, minWidth: 220 }}
            placeholder="Optional separate RAG folder (defaults to Models folder)"
            value={ragDir}
            onChange={(e) => setRagDir(e.target.value)}
          />
          <button
            type="button"
            className="btn"
            disabled={!token}
            onClick={() => void openBrowser("rag", ragDir || modelsDir)}
          >
            Browse Server
          </button>
          <button className="btn btn-blue" type="submit" disabled={!token}>
            Apply RAG Folder
          </button>
        </form>
      </div>

      {browseTarget && (
        <div className="neo-card" style={{ borderColor: "var(--accent-blue)" }}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
            <div>
              <strong>
                Browse Backend Folder ({browseTarget === "chat" ? "Chat Models" : "RAG Embeddings"})
              </strong>
              <div className="muted" style={{ fontSize: 12 }}>
                <code>{browseData?.current_path || "Server Roots / Drives"}</code>
              </div>
            </div>
            <div className="row">
              {browseData?.parent_path !== null && browseData?.parent_path !== undefined && (
                <button
                  type="button"
                  className="btn"
                  disabled={browseLoading}
                  onClick={() => void navigateBrowser(browseData.parent_path ?? "")}
                >
                  Up
                </button>
              )}
              {browseData?.current_path && (
                <button
                  type="button"
                  className="btn btn-yellow"
                  disabled={browseLoading}
                  onClick={() => {
                    const selected = browseData.current_path;
                    if (browseTarget === "chat") {
                      onSetModelsDir(selected);
                      localStorage.setItem("nexora_models_dir", selected);
                      void client
                        .updateModelsConfig({ models_dir: selected, restart: false })
                        .then((sc) => {
                          onSetSidecar(sc);
                          onSetModelsDir(sc.models_dir);
                          void onRefreshRag();
                        })
                        .catch((err) => onError(err instanceof Error ? err.message : String(err)));
                    } else {
                      setRagDir(selected);
                      void client
                        .updateRagConfig({ models_dir: selected, restart: false })
                        .then(() => onRefreshRag())
                        .catch((err) => onError(err instanceof Error ? err.message : String(err)));
                    }
                    setBrowseTarget(null);
                  }}
                >
                  Select This Folder
                </button>
              )}
              <button
                type="button"
                className="btn"
                onClick={() => setBrowseTarget(null)}
              >
                Close
              </button>
            </div>
          </div>

          {browseLoading ? (
            <div className="muted">Loading server directory...</div>
          ) : (
            <div style={{ maxHeight: 240, overflowY: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
              {(browseData?.directories ?? []).map((d) => (
                <button
                  key={d.path}
                  type="button"
                  className="task-row"
                  style={{ textAlign: "left" }}
                  onClick={() => void navigateBrowser(d.path)}
                >
                  📁 {d.name}
                </button>
              ))}
              {(browseData?.gguf_files ?? []).length > 0 && (
                <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                  GGUF models in this folder ({browseData!.gguf_files.length}):{" "}
                  {browseData!.gguf_files.map((f) => f.name).join(", ")}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <div className="neo-card">
        <strong>Installed Models ({combinedDiscovered.length})</strong>
        <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
          {combinedDiscovered.length === 0 ? (
            <div className="muted">
              No <code>.gguf</code> files found in <code>{modelsDir}</code>. Use{" "}
              <strong>Browse Server</strong> or enter a backend folder path above and click{" "}
              <strong>Apply &amp; Scan</strong>.
            </div>
          ) : (
            combinedDiscovered.map((m) => {
              const isActive = m.path === modelPath;
              const isRagActive = m.path === activeRagPath;
              const info = formatModelInfo(m.name, m.size_bytes);
              const showInfo = expandedInfoPath === m.path;
              return (
                <div
                  key={m.path}
                  style={{
                    padding: "8px 10px",
                    border: "1.5px solid var(--border)",
                    borderRadius: 8,
                    background: isActive || isRagActive ? "var(--surface-alt)" : "transparent",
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
                    <div className="row" style={{ gap: 6 }}>
                      <button
                        className={`btn ${isRagActive ? "btn-yellow" : ""}`}
                        disabled={!token}
                        onClick={() => {
                          onError(null);
                          void client
                            .updateRagConfig({
                              models_dir: ragDir.trim() || undefined,
                              model_path: m.path,
                              restart: true,
                            })
                            .then(() => onRefreshRag())
                            .catch((err) => onError(err instanceof Error ? err.message : String(err)));
                        }}
                      >
                        {isRagActive ? "RAG Active ✓" : "Use for RAG"}
                      </button>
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
