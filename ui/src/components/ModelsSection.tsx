import type { NexoraClient } from "../api";
import type { SidecarStatus } from "../types";

interface ModelsSectionProps {
  client: NexoraClient;
  token: string;
  sidecar: SidecarStatus | null;
  computeBackend: "auto" | "cuda" | "cpu";
  llamaBin: string;
  modelsDir: string;
  modelPath: string;
  modelId: string;
  quantization: "Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS";
  contextSize: number;
  gpuLayers: number;
  llamaPort: number;
  error: string | null;
  onSetSidecar: (sc: SidecarStatus) => void;
  onSetComputeBackend: (v: "auto" | "cuda" | "cpu") => void;
  onSetLlamaBin: (v: string) => void;
  onSetModelsDir: (v: string) => void;
  onSetModelPath: (v: string) => void;
  onSetModelId: (v: string) => void;
  onSetQuantization: (v: "Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS") => void;
  onSetContextSize: (v: number) => void;
  onSetGpuLayers: (v: number) => void;
  onSetLlamaPort: (v: number) => void;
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
  computeBackend,
  llamaBin,
  modelsDir,
  modelPath,
  modelId,
  quantization,
  contextSize,
  gpuLayers,
  llamaPort,
  error,
  onSetSidecar,
  onSetComputeBackend,
  onSetLlamaBin,
  onSetModelsDir,
  onSetModelPath,
  onSetModelId,
  onSetQuantization,
  onSetContextSize,
  onSetGpuLayers,
  onSetLlamaPort,
  onError,
  onTrackSidecarLoad,
}: ModelsSectionProps) {
  const applyConfig = (restart: boolean, override?: { model_path?: string; model_id?: string }) => {
    const targetName = override?.model_id ?? (modelId || "model");
    const run = () =>
      client
        .updateModelsConfig({
          compute_backend: computeBackend,
          models_dir: modelsDir,
          model_path: override?.model_path ?? modelPath,
          model_id: override?.model_id ?? modelId,
          quantization,
          context_size: contextSize,
          gpu_layers: gpuLayers,
          port: llamaPort,
          restart,
        })
        .then((sc) => {
          onSetSidecar(sc);
          onSetLlamaBin(sc.binary_path);
          return sc;
        });

    if (restart) {
      void onTrackSidecarLoad(`Loading ${targetName}`, run);
    } else {
      void run().catch((e) => onError(e instanceof Error ? e.message : String(e)));
    }
  };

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
        </div>
        <div className="row">
          <button
            className="btn btn-blue"
            disabled={!token}
            onClick={() =>
              void onTrackSidecarLoad(
                `Starting ${modelId || "llama-server"}`,
                () => client.startSidecar(),
              )
            }
          >
            Start Sidecar
          </button>
          <button
            className="btn btn-red"
            disabled={!token}
            onClick={() => void client.stopSidecar().then(onSetSidecar)}
          >
            Stop Sidecar
          </button>
          <button
            className="btn"
            onClick={() =>
              void client
                .updateModelsConfig({ models_dir: modelsDir, restart: false })
                .then((sc) => {
                  onSetSidecar(sc);
                  onSetModelsDir(sc.models_dir);
                })
                .catch((e) => onError(e instanceof Error ? e.message : String(e)))
            }
          >
            Scan
          </button>
        </div>
      </div>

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
              const sizeLabel =
                m.size_bytes >= 1024 * 1024 * 1024
                  ? `${(m.size_bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
                  : `${Math.max(1, Math.round(m.size_bytes / (1024 * 1024)))} MB`;
              return (
                <div
                  key={m.path}
                  className="row"
                  style={{
                    justifyContent: "space-between",
                    padding: "8px 10px",
                    border: "1.5px solid var(--border)",
                    borderRadius: 8,
                    background: isActive ? "var(--surface-alt)" : "transparent",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 13 }}>{m.name}</div>
                    <div className="muted">
                      <code>{m.path}</code> · {sizeLabel}
                    </div>
                  </div>
                  <button
                    className={`btn ${isActive ? "btn-yellow" : "btn-blue"}`}
                    disabled={!token}
                    onClick={() => {
                      const derivedId = m.name.replace(/\.gguf$/i, "");
                      onSetModelPath(m.path);
                      onSetModelId(derivedId);
                      applyConfig(true, { model_path: m.path, model_id: derivedId });
                    }}
                  >
                    {isActive ? "Active ✓" : "Use Model"}
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>

      <div className="neo-card">
        <strong>llama.cpp Sidecar Configuration</strong>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
            gap: 10,
            marginTop: 10,
          }}
        >
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Compute Backend</div>
            <select
              id="compute-backend"
              name="computeBackend"
              className="neo-select"
              value={computeBackend}
              onChange={(e) => onSetComputeBackend(e.target.value as "auto" | "cuda" | "cpu")}
            >
              <option value="auto">Auto (CUDA if NVIDIA GPU, else CPU)</option>
              <option value="cuda">CUDA (bin/cuda/llama-server)</option>
              <option value="cpu">CPU (bin/cpu/llama-server)</option>
            </select>
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Models Folder</div>
            <input
              id="models-dir"
              name="modelsDir"
              className="neo-input"
              value={modelsDir}
              onChange={(e) => onSetModelsDir(e.target.value)}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Select Discovered GGUF</div>
            <select
              id="model-select"
              name="modelSelect"
              className="neo-select"
              value={modelPath}
              onChange={(e) => onSetModelPath(e.target.value)}
            >
              <option value={modelPath}>{modelPath || "— select or enter path —"}</option>
              {(sidecar?.available_models ?? [])
                .filter((m) => m !== modelPath)
                .map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
            </select>
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Model Path (.gguf)</div>
            <input
              id="model-path"
              name="modelPath"
              className="neo-input"
              value={modelPath}
              onChange={(e) => onSetModelPath(e.target.value)}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Model ID</div>
            <input
              id="model-id"
              name="modelId"
              className="neo-input"
              value={modelId}
              onChange={(e) => onSetModelId(e.target.value)}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Quantization Tier</div>
            <select
              id="model-quant"
              name="quantization"
              className="neo-select"
              value={quantization}
              onChange={(e) =>
                onSetQuantization(e.target.value as "Q4_K_M" | "IQ4_XS" | "UD-IQ3_XXS")
              }
            >
              <option value="Q4_K_M">Q4_K_M (4-bit primary)</option>
              <option value="IQ4_XS">IQ4_XS (4-bit compact)</option>
              <option value="UD-IQ3_XXS">UD-IQ3_XXS (3-bit dynamic)</option>
            </select>
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Context Window (--ctx-size)</div>
            <input
              id="ctx-size"
              name="contextSize"
              type="number"
              className="neo-input"
              value={contextSize}
              onChange={(e) => onSetContextSize(Number(e.target.value))}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>CUDA GPU Layers (-ngl, -1 = all)</div>
            <input
              id="gpu-layers"
              name="gpuLayers"
              type="number"
              className="neo-input"
              value={gpuLayers}
              onChange={(e) => onSetGpuLayers(Number(e.target.value))}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>Sidecar Port (127.0.0.1)</div>
            <input
              id="llama-port"
              name="llamaPort"
              type="number"
              className="neo-input"
              value={llamaPort}
              onChange={(e) => onSetLlamaPort(Number(e.target.value))}
            />
          </div>
          <div>
            <div className="muted" style={{ marginBottom: 4 }}>llama-server Binary Path</div>
            <input
              id="llama-bin"
              name="llamaBin"
              className="neo-input"
              value={llamaBin}
              onChange={(e) => onSetLlamaBin(e.target.value)}
            />
          </div>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn" disabled={!token} onClick={() => applyConfig(false)}>
            Apply Settings
          </button>
          <button
            className="btn btn-yellow"
            disabled={!token}
            onClick={() => applyConfig(true)}
          >
            Apply &amp; Restart Sidecar
          </button>
        </div>
      </div>
    </div>
  );
}
