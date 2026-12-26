import { useState } from "react";

function CopyButton({ code }: { code: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn"
      style={{ padding: "2px 8px", fontSize: 11 }}
      onClick={() => {
        void navigator.clipboard.writeText(code);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\))/g);
  return parts.map((part, idx) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code key={idx} className="md-inline-code">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length >= 2) {
      return <em key={idx}>{part.slice(1, -1)}</em>;
    }
    const linkMatch = part.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/);
    if (linkMatch) {
      return (
        <a
          key={idx}
          href={linkMatch[2]}
          target="_blank"
          rel="noreferrer"
          style={{ color: "var(--blue)", textDecoration: "underline" }}
        >
          {linkMatch[1]}
        </a>
      );
    }
    return part;
  });
}

function parseTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((c) => c.trim());
}

function isTableSeparator(line: string): boolean {
  const cells = parseTableRow(line);
  return (
    cells.length > 0 &&
    cells.every((c) => /^:?-{2,}:?$/.test(c))
  );
}

function parseAlignments(line: string): Array<"left" | "center" | "right"> {
  return parseTableRow(line).map((c) => {
    if (c.startsWith(":") && c.endsWith(":")) return "center";
    if (c.endsWith(":")) return "right";
    return "left";
  });
}

function ProseBlock({ text }: { text: string }) {
  const lines = text.split("\n");
  const nodes: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    // Markdown table: header row + separator row
    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = parseTableRow(trimmed);
      const alignments = parseAlignments(lines[i + 1]);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().includes("|")) {
        rows.push(parseTableRow(lines[i]));
        i += 1;
      }
      nodes.push(
        <div key={`tbl-${i}`} className="md-table-wrap">
          <table className="md-table">
            <thead>
              <tr>
                {headers.map((h, ci) => (
                  <th key={ci} style={{ textAlign: alignments[ci] ?? "left" }}>
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, ri) => (
                <tr key={ri}>
                  {headers.map((_, ci) => (
                    <td key={ci} style={{ textAlign: alignments[ci] ?? "left" }}>
                      {renderInline(row[ci] ?? "")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    if (!trimmed) {
      nodes.push(<div key={`sp-${i}`} style={{ height: 6 }} />);
    } else if (/^([-*_])\1{2,}$/.test(trimmed)) {
      nodes.push(<hr key={`hr-${i}`} className="md-hr" />);
    } else if (trimmed.startsWith("#### ")) {
      nodes.push(
        <h5 key={`h4-${i}`} style={{ margin: "7px 0 3px", fontSize: 13.5 }}>
          {renderInline(trimmed.slice(5))}
        </h5>,
      );
    } else if (trimmed.startsWith("### ")) {
      nodes.push(
        <h4 key={`h3-${i}`} style={{ margin: "8px 0 4px", fontSize: 14 }}>
          {renderInline(trimmed.slice(4))}
        </h4>,
      );
    } else if (trimmed.startsWith("## ")) {
      nodes.push(
        <h3 key={`h2-${i}`} style={{ margin: "10px 0 4px", fontSize: 15 }}>
          {renderInline(trimmed.slice(3))}
        </h3>,
      );
    } else if (trimmed.startsWith("# ")) {
      nodes.push(
        <h2 key={`h1-${i}`} style={{ margin: "10px 0 5px", fontSize: 16 }}>
          {renderInline(trimmed.slice(2))}
        </h2>,
      );
    } else if (trimmed.startsWith("> ")) {
      nodes.push(
        <blockquote key={`bq-${i}`} className="md-blockquote">
          {renderInline(trimmed.slice(2))}
        </blockquote>,
      );
    } else if (trimmed.startsWith("- ") || trimmed.startsWith("* ") || trimmed.startsWith("• ")) {
      nodes.push(
        <div key={`ul-${i}`} style={{ paddingLeft: 14, position: "relative" }}>
          <span style={{ position: "absolute", left: 2 }}>•</span>
          {renderInline(trimmed.slice(2))}
        </div>,
      );
    } else if (/^\d+\.\s+/.test(trimmed)) {
      const m = trimmed.match(/^(\d+\.)\s+(.*)$/);
      nodes.push(
        <div key={`ol-${i}`} style={{ paddingLeft: 20, position: "relative" }}>
          <span style={{ position: "absolute", left: 0, fontWeight: 700 }}>
            {m?.[1]}
          </span>
          {renderInline(m?.[2] ?? trimmed)}
        </div>,
      );
    } else {
      nodes.push(<div key={`p-${i}`}>{renderInline(line)}</div>);
    }

    i += 1;
  }

  return <div className="md-prose">{nodes}</div>;
}

function splitThinking(raw: string): { thinking: string | null; answer: string } {
  const lower = raw.toLowerCase();
  const openIdx = lower.indexOf("<think>");
  if (openIdx !== -1) {
    const closeIdx = lower.lastIndexOf("</think>");
    if (closeIdx > openIdx) {
      const thinking = raw.slice(openIdx + 7, closeIdx).trim();
      const answer = (raw.slice(0, openIdx) + raw.slice(closeIdx + 8)).trim();
      return { thinking: thinking || null, answer };
    }
    const thinking = raw.slice(openIdx + 7).trimStart();
    const answer = raw.slice(0, openIdx).trim();
    return { thinking: thinking || "Thinking...", answer };
  }
  const bareCloseIdx = lower.lastIndexOf("</think>");
  if (bareCloseIdx !== -1) {
    const thinking = raw.slice(0, bareCloseIdx).trim();
    const answer = raw.slice(bareCloseIdx + 8).trim();
    return { thinking: thinking || null, answer };
  }
  return { thinking: null, answer: raw };
}

export function MarkdownText({ text }: { text: string }) {
  const { thinking, answer } = splitThinking(text);

  const blocks: Array<{ kind: "code" | "prose"; lang?: string; content: string }> = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fenceRegex.exec(answer)) !== null) {
    if (match.index > lastIndex) {
      blocks.push({ kind: "prose", content: answer.slice(lastIndex, match.index) });
    }
    blocks.push({
      kind: "code",
      lang: match[1] || "code",
      content: match[2].replace(/\n$/, ""),
    });
    lastIndex = fenceRegex.lastIndex;
  }

  if (lastIndex < answer.length) {
    blocks.push({ kind: "prose", content: answer.slice(lastIndex) });
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {thinking && (
        <details className="think-box" open>
          <summary className="think-summary">
            <span>Thinking Process</span>
          </summary>
          <div className="think-body">{thinking}</div>
        </details>
      )}
      {blocks.map((b, idx) =>
        b.kind === "code" ? (
          <div key={idx} className="md-code-wrap">
            <div className="md-code-head">
              <span>{b.lang}</span>
              <CopyButton code={b.content} />
            </div>
            <pre className="md-pre">
              <code>{b.content}</code>
            </pre>
          </div>
        ) : (
          <ProseBlock key={idx} text={b.content} />
        ),
      )}
    </div>
  );
}
