import { NexoraLogo } from "./Icons";

export interface LoadingStep {
  label: string;
  status: "pending" | "active" | "done";
}

interface LoadingScreenProps {
  title: string;
  detail: string;
  progress: number;
  steps?: LoadingStep[];
  onDismiss?: () => void;
}

export function LoadingScreen({
  title,
  detail,
  progress,
  steps,
  onDismiss,
}: LoadingScreenProps) {
  const clamped = Math.max(0, Math.min(100, Math.round(progress)));

  return (
    <div className="loading-overlay" role="status" aria-live="polite">
      <div className="loading-card">
        <div className="row" style={{ justifyContent: "space-between", flexWrap: "nowrap" }}>
          <div className="row" style={{ gap: 12, flexWrap: "nowrap" }}>
            <NexoraLogo size={32} />
            <div>
              <div style={{ fontWeight: 500, fontSize: 15 }}>{title}</div>
              <div className="muted">{detail}</div>
            </div>
          </div>
          <span className="tag tag-yellow mono">{clamped}%</span>
        </div>

        <div
          className="loading-bar-track"
          role="progressbar"
          aria-valuenow={clamped}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className="loading-bar-fill"
            style={{ transform: `scaleX(${clamped / 100})` }}
          />
        </div>

        {steps && steps.length > 0 && (
          <div className="loading-steps">
            {steps.map((s) => (
              <div key={s.label} className={`loading-step ${s.status}`}>
                <span>{s.label}</span>
                <span className="mono">
                  {s.status === "done"
                    ? "Loaded"
                    : s.status === "active"
                      ? "Loading"
                      : "Pending"}
                </span>
              </div>
            ))}
          </div>
        )}

        {onDismiss && (
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={onDismiss}>
              Run in Background
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
