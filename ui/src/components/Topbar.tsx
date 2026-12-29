import type { UserAccount } from "../types";
import { formatTokens } from "../utils/modelFormat";
import { IconPlus, NexoraLogo } from "./Icons";

export type ThemeMode = "light" | "dark" | "high-contrast";

interface TopbarProps {
  isOnline: boolean;
  theme: ThemeMode;
  user: UserAccount | null;
  onNewAction: () => void;
  onRefresh: () => void;
  onToggleTheme: () => void;
  onOpenAccount: () => void;
}

export function Topbar({
  isOnline,
  theme,
  user,
  onNewAction,
  onRefresh,
  onToggleTheme,
  onOpenAccount,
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
          <IconPlus />
          <span>New</span>
        </button>
      </div>

      <div className="topbar-right">
        {user && user.id !== "default" && (
          <button
            className="btn"
            title={`${user.username} (${user.role}) · Today: ${user.today_tokens_used.toLocaleString()} tokens · All-time: ${user.tokens_used.toLocaleString()} tokens`}
            onClick={onOpenAccount}
          >
            <span style={{ fontWeight: 500 }}>{user.username}</span>
            <span className="muted mono">· {formatTokens(user.today_tokens_used)} today</span>
          </button>
        )}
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
