import { useState } from "react";
import { api } from "../api/tauri";
import type { ScreenFrame, UiElement } from "../types";

export function CompanionView() {
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [frame, setFrame] = useState<ScreenFrame | null>(null);
  const [uiInfo, setUiInfo] = useState<UiElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleQuickAsk = async () => {
    const text = prompt.trim();
    if (!text || busy) return;
    setBusy(true);
    setError(null);
    setReply("");
    try {
      const conv = await api.createConversation(`Companion: ${text.slice(0, 24)}`);
      await api.sendMessage(conv.id, text, (ev) => {
        if (ev.type === "ContentDelta") {
          setReply((prev) => prev + ev.payload.text);
        } else if (ev.type === "Error") {
          setError(`${ev.payload.code}: ${ev.payload.message}`);
        }
      });
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleCapture = async () => {
    setError(null);
    try {
      setFrame(await api.captureScreen());
      setUiInfo(await api.inspectUi());
    } catch (e) {
      setError(String(e));
    }
  };

  return (
    <div style={{ padding: "0.9rem", display: "grid", gap: "0.75rem", height: "100vh", alignContent: "start" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <strong>NEXORA Companion</strong>
        <button className="btn secondary" onClick={() => void handleCapture()}>
          Capture Screen
        </button>
      </div>

      {error && (
        <div className="card" style={{ borderColor: "var(--danger)", color: "var(--danger)", fontSize: "0.85rem" }}>
          {error}
        </div>
      )}

      <div style={{ display: "flex", gap: "0.5rem" }}>
        <input
          className="input"
          placeholder="Quick prompt..."
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void handleQuickAsk();
          }}
        />
        <button className="btn" disabled={busy} onClick={() => void handleQuickAsk()}>
          {busy ? "..." : "Ask"}
        </button>
      </div>

      {reply && (
        <div className="card" style={{ whiteSpace: "pre-wrap", fontSize: "0.88rem", maxHeight: "200px", overflowY: "auto" }}>
          {reply}
        </div>
      )}

      {uiInfo && (
        <div className="card" style={{ fontSize: "0.82rem", color: "var(--muted)" }}>
          Focused: <strong>{uiInfo.name}</strong> ({uiInfo.role})
        </div>
      )}

      {frame && (
        <img
          src={`data:image/png;base64,${frame.png_base64}`}
          alt="Screen capture"
          style={{ width: "100%", borderRadius: "8px", border: "1px solid var(--border)" }}
        />
      )}
    </div>
  );
}
