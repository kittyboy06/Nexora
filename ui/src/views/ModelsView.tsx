import { useEffect, useState } from "react";
import { api } from "../api/tauri";
import type {
  BackendStatus,
  GgufMetadata,
  HfModelSummary,
  LocalModelInfo,
  SidecarInfo,
  VoiceStatus,
} from "../types";

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function isSidecarBusy(status: BackendStatus): boolean {
  if (status === "DownloadingSidecar" || status === "Starting") return true;
  return typeof status === "object" && ("LoadingModel" in status || "Online" in status);
}

function formatSidecarStatus(status: BackendStatus): { label: string; bg: string } {
  if (status === "Stopped") return { label: "Offline", bg: "var(--surface-2)" };
  if (status === "DownloadingSidecar") return { label: "Downloading Llama...", bg: "var(--highlight)" };
  if (status === "Starting") return { label: "Starting Llama...", bg: "var(--highlight)" };
  if (typeof status === "object" && "LoadingModel" in status) {
    return { label: `Loading ${status.LoadingModel.model_name}...`, bg: "var(--highlight)" };
  }
  if (typeof status === "object" && "Online" in status) {
    return { label: `Llama Online :${status.Online.port} (loading...)`, bg: "var(--highlight)" };
  }
  if (typeof status === "object" && "Ready" in status) {
    return { label: `Ready :${status.Ready.port}`, bg: "var(--ok)" };
  }
  return {
    label: typeof status === "object" && "Degraded" in status ? `Error: ${status.Degraded.reason}` : "Degraded",
    bg: "var(--danger)",
  };
}

export function ModelsView() {
  const [models, setModels] = useState<LocalModelInfo[]>([]);
  const [modelsDir, setModelsDir] = useState("");
  const [sidecar, setSidecar] = useState<SidecarInfo | null>(null);
  const [voice, setVoice] = useState<VoiceStatus | null>(null);
  const [ggufMeta, setGgufMeta] = useState<Record<string, GgufMetadata>>({});
  const [showHf, setShowHf] = useState(false);
  const [hfQuery, setHfQuery] = useState("Qwen2.5 GGUF");
  const [hfResults, setHfResults] = useState<HfModelSummary[]>([]);
  const [hfRepo, setHfRepo] = useState("");
  const [hfFile, setHfFile] = useState("");
  const [dlProgress, setDlProgress] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setError(null);
    api
      .listModels()
      .then((list) => {
        setModels(list);
        for (const m of list) {
          api
            .getGgufMetadata(m.path)
            .then((meta) => setGgufMeta((prev) => ({ ...prev, [m.path]: meta })))
            .catch(() => {});
        }
      })
      .catch((e) => setError(String(e)));
    api.getModelsDir().then(setModelsDir).catch(() => {});
    api.getSidecarInfo().then(setSidecar).catch(() => {});
    api.getVoiceStatus().then(setVoice).catch(() => {});
  };

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    if (!sidecar || !isSidecarBusy(sidecar.status)) return;
    const timer = window.setInterval(() => {
      api.getSidecarInfo().then(setSidecar).catch(() => {});
    }, 800);
    return () => window.clearInterval(timer);
  }, [sidecar?.status]);

  const handleApplyFolder = async (dirOverride?: string) => {
    const target = (dirOverride ?? modelsDir).trim();
    if (!target) return;
    setError(null);
    try {
      const updated = await api.setModelsDir(target);
      setModels(updated);
      setModelsDir(target);
    } catch (e) {
      setError(String(e));
    }
  };

  const handleBrowseFolder = async () => {
    setError(null);
    try {
      const picked = await api.pickModelsFolder();
      if (picked) {
        setModelsDir(picked);
        await handleApplyFolder(picked);
      }
    } catch (e) {
      setError(String(e));
    }
  };

  const handleLoadModel = async (path: string) => {
    setBusy(true);
    setError(null);
    try {
      await api.startModel(path);
      api.getSidecarInfo().then(setSidecar).catch(() => {});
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
      api.getSidecarInfo().then(setSidecar).catch(() => {});
    } finally {
      setBusy(false);
    }
  };

  const handleSearchHf = async () => {
    setError(null);
    try {
      setHfResults(await api.searchHfModels(hfQuery));
    } catch (e) {
      setError(String(e));
    }
  };

  const handleDownloadHf = async () => {
    if (!hfRepo.trim() || !hfFile.trim()) return;
    setError(null);
    setDlProgress("Starting download...");
    try {
      await api.downloadHfModel(hfRepo.trim(), hfFile.trim(), (p) => {
        const pct = p.total_bytes ? `${Math.round((p.bytes_downloaded / p.total_bytes) * 100)}%` : formatBytes(p.bytes_downloaded);
        setDlProgress(`Downloading: ${pct}`);
      });
      setDlProgress(null);
      setShowHf(false);
      load();
    } catch (e) {
      setDlProgress(null);
      setError(String(e));
    }
  };

  const totalBytes = models.reduce((acc, m) => acc + m.size_bytes, 0);
  const statusBadge = sidecar ? formatSidecarStatus(sidecar.status) : null;
  const isReady = Boolean(sidecar && typeof sidecar.status === "object" && "Ready" in sidecar.status);
  const activeMeta = sidecar?.active_model_path ? ggufMeta[sidecar.active_model_path] : undefined;

  return (
    <div style={{ padding: "1.25rem", display: "grid", gap: "1rem", overflowY: "auto", alignContent: "start" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <h2 style={{ margin: 0 }}>Models</h2>
          <span className="status-pill" style={{ background: "var(--ink)", color: "#fff" }}>
            {models.length} models · {formatBytes(totalBytes)}
          </span>
        </div>

        <div style={{ display: "flex", gap: "8px" }}>
          <span className="btn highlight" style={{ cursor: "default" }}>
            Installed
          </span>
          <button className="btn secondary" onClick={() => setShowHf((v) => !v)}>
            + Download GGUF
          </button>
          <button className="btn danger" disabled={busy} onClick={() => void handleStop()}>
            Stop Sidecar
          </button>
          <button className="btn secondary" onClick={load}>
            Scan
          </button>
        </div>
      </div>

      {showHf && (
        <div className="neo-card" style={{ display: "grid", gap: "10px" }}>
          <strong>Download GGUF from Hugging Face</strong>
          <div style={{ display: "flex", gap: "8px" }}>
            <input className="input" value={hfQuery} onChange={(e) => setHfQuery(e.target.value)} placeholder="Search HF GGUF models..." />
            <button className="btn secondary" onClick={() => void handleSearchHf()}>Search</button>
          </div>
          {hfResults.length > 0 && (
            <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
              {hfResults.slice(0, 6).map((r) => (
                <button key={r.id} className="btn secondary" style={{ fontSize: "11px" }} onClick={() => setHfRepo(r.id)}>
                  {r.id}
                </button>
              ))}
            </div>
          )}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: "8px" }}>
            <input className="input" value={hfRepo} onChange={(e) => setHfRepo(e.target.value)} placeholder="Repo ID (e.g. Qwen/Qwen2.5-3B-Instruct-GGUF)" />
            <input className="input" value={hfFile} onChange={(e) => setHfFile(e.target.value)} placeholder="Filename (e.g. qwen2.5-3b-instruct-q4_k_m.gguf)" />
            <button className="btn" onClick={() => void handleDownloadHf()}>Download</button>
          </div>
          {dlProgress && <div style={{ fontSize: "12px", color: "var(--accent)", fontWeight: 700 }}>{dlProgress}</div>}
        </div>
      )}

      {sidecar && (
        <div className="neo-card" style={{ display: "grid", gap: "12px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
              <span className="suggestion-tag" style={{ background: "var(--ink)", color: "#fff" }}>
                Sidecar
              </span>
              <span className="suggestion-tag" style={{ background: "var(--surface-2)" }}>
                GGUF
              </span>
              {statusBadge && (
                <span className="suggestion-tag" style={{ background: statusBadge.bg, color: "var(--ink)" }}>
                  {statusBadge.label}
                </span>
              )}
            </div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" }}>
            <div style={{ background: "var(--surface-2)", border: "1.5px solid var(--border)", borderRadius: "8px", padding: "8px 10px" }}>
              <div style={{ fontSize: "11px", color: "var(--muted)" }}>Active Model</div>
              <strong style={{ fontSize: "12px", color: "var(--accent)" }}>
                {sidecar.active_model_path ?? "None"}
              </strong>
            </div>
            <div style={{ background: "var(--surface-2)", border: "1.5px solid var(--border)", borderRadius: "8px", padding: "8px 10px" }}>
              <div style={{ fontSize: "11px", color: "var(--muted)" }}>Architecture / Quant</div>
              <strong style={{ fontSize: "12px", color: "var(--accent)" }}>
                {activeMeta
                  ? `${activeMeta.architecture ?? "gguf"} · ${activeMeta.quantization ?? "auto"} · ctx ${activeMeta.context_length ?? "?"}`
                  : "GGUF"}
              </strong>
            </div>
          </div>
        </div>
      )}

      {voice && (
        <section className="neo-card" style={{ display: "grid", gap: "8px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong>Offline Voice Models (Whisper STT & Piper TTS)</strong>
            <div style={{ display: "flex", gap: "6px" }}>
              <span className="status-pill" style={{ background: voice.stt_ready ? "var(--ok)" : "var(--surface-2)" }}>
                STT: {voice.stt_ready ? "Ready" : "Missing"}
              </span>
              <span className="status-pill" style={{ background: voice.tts_ready ? "var(--ok)" : "var(--surface-2)" }}>
                TTS: {voice.tts_ready ? "Ready" : "Missing"}
              </span>
            </div>
          </div>
          <div style={{ fontSize: "12px", color: "var(--muted)", fontFamily: "monospace" }}>
            Voice Dir: {voice.voice_dir}
          </div>
        </section>
      )}

      <div
        className="neo-card"
        style={{ display: "flex", alignItems: "center", gap: "10px", padding: "10px 14px" }}
      >
        <strong style={{ fontSize: "13px", whiteSpace: "nowrap" }}>Models folder</strong>
        <input
          className="input"
          style={{ flex: 1, fontFamily: "monospace", fontSize: "13px" }}
          placeholder="Select or enter models folder path (e.g. E:\Models)"
          value={modelsDir}
          onChange={(e) => setModelsDir(e.target.value)}
        />
        <button className="btn secondary" onClick={() => void handleBrowseFolder()}>
          Browse
        </button>
        <button className="btn" onClick={() => void handleApplyFolder()}>
          Apply
        </button>
      </div>

      {error && (
        <div className="neo-card" style={{ borderColor: "var(--danger)", color: "var(--danger)" }}>
          {error}
        </div>
      )}

      <strong style={{ fontSize: "14px" }}>Installed models</strong>

      {models.length === 0 ? (
        <div className="neo-card" style={{ color: "var(--muted)" }}>
          No `.gguf` files found in <code>{modelsDir || "your models directory"}</code>.
        </div>
      ) : (
        models.map((m) => {
          const isThisActive = sidecar?.active_model_path === m.path;
          const meta = ggufMeta[m.path];
          return (
            <div
              key={m.path}
              className="neo-card"
              style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px" }}
            >
              <div style={{ display: "grid", gap: "4px" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                  <span className="suggestion-tag" style={{ background: "var(--ok)", color: "var(--ink)" }}>
                    GGUF
                  </span>
                  {meta?.quantization && (
                    <span className="suggestion-tag" style={{ background: "var(--surface-2)" }}>
                      {meta.quantization}
                    </span>
                  )}
                  {isThisActive && isReady && (
                    <span className="suggestion-tag" style={{ background: "var(--ok)", color: "var(--ink)" }}>
                      LOADED
                    </span>
                  )}
                  {isThisActive && sidecar && isSidecarBusy(sidecar.status) && (
                    <span className="suggestion-tag" style={{ background: "var(--highlight)", color: "var(--ink)" }}>
                      LOADING...
                    </span>
                  )}
                  <strong>{m.name}</strong>
                </div>
                <div style={{ fontSize: "12px", color: "var(--muted)", fontFamily: "monospace" }}>
                  {m.path} {meta?.context_length ? `· ctx ${meta.context_length}` : ""}
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                <span className="status-pill">{formatBytes(m.size_bytes)}</span>
                <button className="btn highlight" disabled={busy} onClick={() => void handleLoadModel(m.path)}>
                  {isThisActive && isReady ? "Reload" : "Load"}
                </button>
              </div>
            </div>
          );
        })
      )}
    </div>
  );
}
