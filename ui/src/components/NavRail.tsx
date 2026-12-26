import {
  IconChat,
  IconMcp,
  IconModels,
  IconSettings,
  IconSkills,
  IconTasks,
  IconTools,
} from "./Icons";

export type NavTab =
  | "chat"
  | "tasks"
  | "mcp"
  | "skills"
  | "models"
  | "tools"
  | "settings";

interface NavRailProps {
  tab: NavTab;
  onSelectTab: (tab: NavTab) => void;
}

export function NavRail({ tab, onSelectTab }: NavRailProps) {
  return (
    <nav className="icon-rail" aria-label="Primary navigation">
      <div className="rail-group">
        <button
          className={`rail-btn ${tab === "chat" ? "active" : ""}`}
          title="Chat / Command Center"
          onClick={() => onSelectTab("chat")}
        >
          <IconChat />
        </button>
        <button
          className={`rail-btn ${tab === "tasks" ? "active" : ""}`}
          title="Tasks"
          onClick={() => onSelectTab("tasks")}
        >
          <IconTasks />
        </button>
        <button
          className={`rail-btn ${tab === "mcp" ? "active" : ""}`}
          title="MCP & Vault"
          onClick={() => onSelectTab("mcp")}
        >
          <IconMcp />
        </button>
        <button
          className={`rail-btn ${tab === "skills" ? "active" : ""}`}
          title="Skills"
          onClick={() => onSelectTab("skills")}
        >
          <IconSkills />
        </button>
        <button
          className={`rail-btn ${tab === "models" ? "active" : ""}`}
          title="Models (llama.cpp)"
          onClick={() => onSelectTab("models")}
        >
          <IconModels />
        </button>
        <button
          className={`rail-btn ${tab === "tools" ? "active" : ""}`}
          title="Tools"
          onClick={() => onSelectTab("tools")}
        >
          <IconTools />
        </button>
      </div>

      <div className="rail-group">
        <button
          className={`rail-btn ${tab === "settings" ? "active" : ""}`}
          title="Settings & Diagnostics"
          onClick={() => onSelectTab("settings")}
        >
          <IconSettings />
        </button>
      </div>
    </nav>
  );
}
