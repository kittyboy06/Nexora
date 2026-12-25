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
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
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
    return part;
  });
}

function ProseBlock({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <div className="md-prose">
      {lines.map((line, i) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={i} style={{ height: 6 }} />;
        if (trimmed.startsWith("### ")) {
          return (
            <h4 key={i} style={{ margin: "8px 0 4px", fontSize: 14 }}>
              {renderInline(trimmed.slice(4))}
            </h4>
          );
        }
        if (trimmed.startsWith("## ")) {
          return (
            <h3 key={i} style={{ margin: "10px 0 4px", fontSize: 15 }}>
              {renderInline(trimmed.slice(3))}
            </h3>
          );
        }
        if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
          return (
            <div key={i} style={{ paddingLeft: 14, position: "relative" }}>
              <span style={{ position: "absolute", left: 2 }}>•</span>
              {renderInline(trimmed.slice(2))}
            </div>
          );
        }
        return <div key={i}>{renderInline(line)}</div>;
      })}
    </div>
  );
}

function splitThinking(raw: string): { thinking: string | null; answer: string } {
  const closed = raw.match(/<think>([\s\S]*?)<\/think>/i);
  if (closed) {
    const thinking = closed[1].trim();
    const answer = (
      raw.slice(0, closed.index ?? 0) +
      raw.slice((closed.index ?? 0) + closed[0].length)
    ).trim();
    return { thinking: thinking || null, answer };
  }
  const openIdx = raw.search(/<think>/i);
  if (openIdx !== -1) {
    const thinking = raw.slice(openIdx + 7).trimStart();
    const answer = raw.slice(0, openIdx).trim();
    return { thinking: thinking || "Thinking...", answer };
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
