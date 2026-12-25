import type { RiskTier } from "../types";

interface ApprovalModalProps {
  requestId: string;
  toolName: string;
  tier: RiskTier;
  reason: string;
  onResolve: (requestId: string, approved: boolean, allowSession?: boolean) => void;
}

export function ApprovalModal({
  requestId,
  toolName,
  tier,
  reason,
  onResolve,
}: ApprovalModalProps) {
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-card" style={{ display: "grid", gap: "14px" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <div
            style={{
              width: "40px",
              height: "40px",
              borderRadius: "8px",
              background: "var(--highlight)",
              border: "2px solid var(--border)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontWeight: 800,
              color: "var(--ink)",
              flexShrink: 0,
            }}
          >
            !
          </div>
          <div>
            <h3 style={{ margin: 0, fontSize: "17px" }}>Action approval required</h3>
            <div style={{ fontSize: "12px", color: "var(--muted)" }}>
              Confirmation required before executing tool ({tier})
            </div>
          </div>
        </div>

        <div
          style={{
            background: "var(--surface-2)",
            border: "2px solid var(--border)",
            borderRadius: "8px",
            padding: "10px 12px",
            display: "flex",
            gap: "10px",
            alignItems: "center",
            fontSize: "13px",
          }}
        >
          <span style={{ color: "var(--muted)" }}>Tool</span>
          <strong style={{ fontFamily: "monospace" }}>{toolName}</strong>
        </div>

        <div style={{ fontSize: "12px", color: "var(--muted)" }}>{reason}</div>

        <div style={{ display: "grid", gridTemplateColumns: toolName === "email_send" ? "1fr 1fr" : "1fr 1fr 1fr", gap: "10px" }}>
          <button className="btn danger" onClick={() => onResolve(requestId, false, false)}>
            Reject
          </button>
          {toolName !== "email_send" && (
            <button className="btn secondary" onClick={() => onResolve(requestId, true, true)}>
              Allow for Session
            </button>
          )}
          <button className="btn" onClick={() => onResolve(requestId, true, false)}>
            Approve & execute
          </button>
        </div>
      </div>
    </div>
  );
}
