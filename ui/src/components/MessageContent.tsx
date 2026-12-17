interface MessageContentProps {
  text: string;
}

type Segment =
  | { kind: "text"; value: string }
  | { kind: "code"; lang: string; value: string };

export function splitCodeBlocks(input: string): Segment[] {
  const segments: Segment[] = [];
  const lines = input.split("\n");
  let inCode = false;
  let lang = "";
  let buf: string[] = [];

  for (const line of lines) {
    if (!inCode && line.startsWith("```")) {
      if (buf.length > 0) {
        segments.push({ kind: "text", value: buf.join("\n") });
        buf = [];
      }
      inCode = true;
      lang = line.slice(3).trim();
    } else if (inCode && line.startsWith("```")) {
      segments.push({ kind: "code", lang, value: buf.join("\n") });
      buf = [];
      inCode = false;
      lang = "";
    } else {
      buf.push(line);
    }
  }

  if (buf.length > 0) {
    segments.push(inCode ? { kind: "code", lang, value: buf.join("\n") } : { kind: "text", value: buf.join("\n") });
  }
  return segments;
}

export function MessageContent({ text }: MessageContentProps) {
  const segments = splitCodeBlocks(text);

  return (
    <div style={{ display: "grid", gap: "0.5rem" }}>
      {segments.map((seg, idx) =>
        seg.kind === "code" ? (
          <pre
            key={idx}
            style={{
              background: "var(--surface-2)",
              border: "1px solid var(--border)",
              borderRadius: "8px",
              padding: "0.75rem",
              overflowX: "auto",
              margin: 0,
              fontSize: "0.85rem",
            }}
          >
            {seg.lang && (
              <div style={{ fontSize: "0.72rem", color: "var(--muted)", marginBottom: "0.35rem" }}>
                {seg.lang}
              </div>
            )}
            <code>{seg.value}</code>
          </pre>
        ) : (
          <div key={idx} style={{ whiteSpace: "pre-wrap" }}>
            {seg.value}
          </div>
        ),
      )}
    </div>
  );
}
