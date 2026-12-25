import { useState, type ReactNode } from "react";

interface MessageContentProps {
  text: string;
}

export type MarkdownBlock =
  | { kind: "heading"; level: number; text: string }
  | { kind: "code"; lang: string; value: string }
  | { kind: "table"; headers: string[]; rows: string[][] }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "paragraph"; text: string };

export function parseMarkdownBlocks(input: string): MarkdownBlock[] {
  const lines = input.split("\n");
  const blocks: MarkdownBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      const buf: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        buf.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      blocks.push({ kind: "code", lang, value: buf.join("\n") });
      continue;
    }

    // Markdown table (header |---| separator + rows)
    if (
      line.trim().startsWith("|") &&
      i + 1 < lines.length &&
      /^\s*\|[\s:-]+\|/.test(lines[i + 1])
    ) {
      const headers = parseTableRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(parseTableRow(lines[i]));
        i++;
      }
      blocks.push({ kind: "table", headers, rows });
      continue;
    }

    // Headings
    const headingMatch = line.match(/^(#{1,3})\s+(.+)$/);
    if (headingMatch) {
      blocks.push({
        kind: "heading",
        level: headingMatch[1].length,
        text: headingMatch[2],
      });
      i++;
      continue;
    }

    // Unordered or ordered list
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
        i++;
      }
      blocks.push({ kind: "list", ordered: false, items });
      continue;
    }

    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
        i++;
      }
      blocks.push({ kind: "list", ordered: true, items });
      continue;
    }

    if (!line.trim()) {
      i++;
      continue;
    }

    // Paragraph (collect consecutive plain lines)
    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].startsWith("```") &&
      !/^#{1,3}\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !(lines[i].trim().startsWith("|") && i + 1 < lines.length && /^\s*\|[\s:-]+\|/.test(lines[i + 1]))
    ) {
      para.push(lines[i]);
      i++;
    }
    blocks.push({ kind: "paragraph", text: para.join("\n") });
  }

  return blocks;
}

function parseTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
}

function renderInline(text: string): ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code
          key={idx}
          style={{
            background: "var(--surface-2)",
            border: "1px solid var(--border)",
            borderRadius: "4px",
            padding: "1px 5px",
            fontSize: "0.9em",
          }}
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    return part;
  });
}

function CodeBlock({ lang, value }: { lang: string; value: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    void navigator.clipboard?.writeText(value);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1200);
  };

  return (
    <div
      style={{
        background: "#141414",
        color: "#F5EEDC",
        border: "2px solid var(--border)",
        borderRadius: "8px",
        overflow: "hidden",
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "4px 10px",
          borderBottom: "1px solid #383838",
          fontSize: "11px",
          color: "#B8B2A7",
        }}
      >
        <span>{lang || "code"}</span>
        <button
          onClick={handleCopy}
          style={{
            background: "transparent",
            border: "1px solid #525252",
            color: "#F5EEDC",
            borderRadius: "4px",
            padding: "1px 7px",
            cursor: "pointer",
            fontSize: "11px",
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre style={{ margin: 0, padding: "10px 12px", overflowX: "auto", fontSize: "12.5px" }}>
        <code>{value}</code>
      </pre>
    </div>
  );
}

export function extractToolCalls(input: string): { cleanText: string; calls: { tool: string; raw: string }[] } {
  const calls: { tool: string; raw: string }[] = [];
  const cleanText = input.replace(/<tool_call>([\s\S]*?)<\/tool_call>/g, (_match, inner: string) => {
    const trimmed = inner.trim().replace(/^```json\s*/i, "").replace(/^```\s*/, "").replace(/```$/, "").trim();
    let tool = "tool";
    try {
      const parsed = JSON.parse(trimmed) as { tool?: string };
      if (parsed.tool) tool = parsed.tool;
    } catch {
      // keep fallback label while streaming partial JSON
    }
    calls.push({ tool, raw: trimmed });
    return "";
  }).trim();
  return { cleanText, calls };
}

export function MessageContent({ text }: MessageContentProps) {
  const { cleanText, calls } = extractToolCalls(text);
  const blocks = parseMarkdownBlocks(cleanText);

  return (
    <div style={{ display: "grid", gap: "8px", fontSize: "13.5px", lineHeight: 1.5 }}>
      {calls.map((c, idx) => (
        <details
          key={`tc-${idx}`}
          style={{
            background: "var(--surface-2)",
            border: "1.5px solid var(--border)",
            borderRadius: "8px",
            padding: "6px 10px",
          }}
        >
          <summary style={{ cursor: "pointer", fontSize: "12px", fontWeight: 700 }}>
            Action: {c.tool}
          </summary>
          <pre style={{ margin: "6px 0 0", fontSize: "11px", whiteSpace: "pre-wrap", fontFamily: "monospace" }}>
            {c.raw}
          </pre>
        </details>
      ))}
      {blocks.map((b, idx) => {
        if (b.kind === "heading") {
          const size = b.level === 1 ? "18px" : b.level === 2 ? "16px" : "14px";
          return (
            <strong key={idx} style={{ fontSize: size, marginTop: "4px" }}>
              {renderInline(b.text)}
            </strong>
          );
        }
        if (b.kind === "code") {
          return <CodeBlock key={idx} lang={b.lang} value={b.value} />;
        }
        if (b.kind === "table") {
          return (
            <div key={idx} style={{ overflowX: "auto", border: "1.5px solid var(--border)", borderRadius: "8px" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12.5px" }}>
                <thead>
                  <tr style={{ background: "var(--surface-2)" }}>
                    {b.headers.map((h, hi) => (
                      <th
                        key={hi}
                        style={{
                          textAlign: "left",
                          padding: "7px 10px",
                          borderBottom: "1.5px solid var(--border)",
                          borderRight: hi < b.headers.length - 1 ? "1px solid var(--border)" : "none",
                        }}
                      >
                        {renderInline(h)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {b.rows.map((row, ri) => (
                    <tr key={ri}>
                      {row.map((cell, ci) => (
                        <td
                          key={ci}
                          style={{
                            padding: "6px 10px",
                            borderTop: "1px solid var(--border)",
                            borderRight: ci < row.length - 1 ? "1px solid var(--border)" : "none",
                          }}
                        >
                          {renderInline(cell)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (b.kind === "list") {
          const Tag = b.ordered ? "ol" : "ul";
          return (
            <Tag key={idx} style={{ margin: 0, paddingLeft: "20px", display: "grid", gap: "4px" }}>
              {b.items.map((item, ii) => (
                <li key={ii}>{renderInline(item)}</li>
              ))}
            </Tag>
          );
        }
        return (
          <div key={idx} style={{ whiteSpace: "pre-wrap" }}>
            {renderInline(b.text)}
          </div>
        );
      })}
    </div>
  );
}
