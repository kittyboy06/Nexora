import type { RiskTier } from "../types";

interface ApprovalModalProps {
  requestId: string;
  toolName: string;
  tier: RiskTier;
  reason: string;
  onResolve: (requestId: string, approved: boolean) => void;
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
      <div className="modal-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0 }}>Tool Approval Required</h3>
          <span className="status-pill">{tier}</span>
        </div>
        <p style={{ color: "var(--muted)", marginTop: "0.75rem" }}>
          <strong>Tool:</strong> <code>{toolName}</code>
        </p>
        <p style={{ background: "var(--surface-2)", padding: "0.75rem", borderRadius: "8px" }}>
          {reason}
        </p>
        <div style={{ display: "flex", gap: "0.75rem", justifyContent: "flex-end", marginTop: "1rem" }}>
          <button className="btn secondary" onClick={() => onResolve(requestId, false)}>
            Deny
          </button>
          <button className="btn" onClick={() => onResolve(requestId, true)}>
            Allow Once
          </button>
        </div>
      </div>
    </div>
  );
}
