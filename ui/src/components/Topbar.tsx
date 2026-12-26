import { NexoraLogo } from "./Icons";

export type ThemeMode = "light" | "dark" | "high-contrast";

interface TopbarProps {
  isOnline: boolean;
  theme: ThemeMode;
  onNewAction: () => void;
  onRefresh: () => void;
  onToggleTheme: () => void;
}

export function Topbar({
  isOnline,
  theme,
  onNewAction,
  onRefresh,
  onToggleTheme,
}: TopbarProps) {
  return (
    <header className="topbar">
      <div className="topbar-left">
        <div className="logo-mark">
          <NexoraLogo size={26} />
          <span>NEXORA</span>
        </div>
        <div className="divider-v" />
        <button className="btn btn-yellow" onClick={onNewAction}>
          + New
        </button>
      </div>

      <div className="topbar-right">
        <button className="btn" onClick={onRefresh}>
          <span className={`status-dot ${isOnline ? "online" : ""}`} />
          {isOnline ? "Online" : "Offline"}
        </button>
        <button className="btn" onClick={onToggleTheme}>
          {theme === "dark" ? "Light" : "Dark"}
        </button>
      </div>
    </header>
  );
}
