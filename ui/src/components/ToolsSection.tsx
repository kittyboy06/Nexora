interface ToolsSectionProps {
  mode: "tools" | "skills" | "mcp";
}

export function ToolsSection({ mode }: ToolsSectionProps) {
  if (mode === "tools") {
    return (
      <div className="page-pad">
        <div className="page-header">
          <div className="row">
            <h2 style={{ margin: 0 }}>Tools</h2>
            <span className="tag tag-yellow">3 M2 read-only tools</span>
          </div>
        </div>
        <div className="neo-card">
          <strong>Registered M2 Read-Only Tools</strong>
          <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
            <div>
              <span className="tag tag-auto">fs.list</span> — List directory entries inside approved workspace
            </div>
            <div>
              <span className="tag tag-auto">fs.read</span> — Read bounded UTF-8 file contents (symlink-escape protected)
            </div>
            <div>
              <span className="tag tag-auto">fs.search</span> — Search text across workspace files
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="page-pad">
      <div className="page-header">
        <h2 style={{ margin: 0 }}>
          {mode === "skills" ? "Skills Registry" : "MCP & Secret Vault"}
        </h2>
        <span className="tag tag-memory">Planned in M4</span>
      </div>
      <div className="neo-card">
        <div className="muted">
          {mode === "skills"
            ? "Skill discovery, dependency resolution, and policy-subordinate instruction injection will be wired in Milestone M4."
            : "MCP server lifecycle, schema validation, and OS-protected secret vault integration will be wired in Milestone M4."}
        </div>
      </div>
    </div>
  );
}
