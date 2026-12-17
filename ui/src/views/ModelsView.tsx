import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type { LocalModelInfo, SidecarInfo } from "../types";

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function ModelsView() {
  const [models, setModels] = useState<LocalModelInfo[]>([]);
  const [sidecar, setSidecar] = useState<SidecarInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api.listModels().then(setModels).catch((e) => setError(String(e)));
    api.getSidecarInfo().then(setSidecar).catch(() => {});
  };

  useEffect(() => {
    load();
  }, []);

  const handleLoadModel = async (path: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.startModel(path);
      load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    try {
      await api.stopSidecar();
      load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>Local GGUF Models & Sidecar</h2>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <button className="btn secondary" disabled={busy} onClick={() => void handleStop()}>
            Stop Sidecar
          </button>
          <button className="btn secondary" onClick={load}>
            Rescan
          </button>
        </div>
      </div>

      {sidecar && (
        <div className="card" style={{ display: "grid", gap: "0.5rem", fontSize: "0.88rem" }}>
          <div><strong>Sidecar Binary:</strong> <code>{sidecar.binary_path}</code></div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
            <strong>Active Variant:</strong>
            {sidecar.available_variants.map((v) => (
              <button
                key={v}
                className={`btn ${sidecar.active_variant === v ? "" : "secondary"}`}
                onClick={() => {
                  void api.setActiveSidecarVariant(v).then(load);
                }}
              >
                {v}
              </button>
            ))}
          </div>
        </div>
      )}

      {error && (
        <div className="card" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
          {error}
        </div>
      )}

      {models.length === 0 ? (
        <div className="card" style={{ color: "var(--muted)" }}>
          No `.gguf` files found in your models directory yet.
        </div>
      ) : (
        models.map((m) => (
          <div
            key={m.path}
            className="card"
            style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem" }}
          >
            <div>
              <strong>{m.name}</strong>
              <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>{m.path}</div>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: "0.6rem" }}>
              <span className="status-pill">{formatBytes(m.size_bytes)}</span>
              <button className="btn" disabled={busy} onClick={() => void handleLoadModel(m.path)}>
                Load
              </button>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
