import { describe, expect, it } from "vitest";
import { parseMarkdownBlocks } from "./MessageContent";

describe("parseMarkdownBlocks", () => {
  it("parses headings, tables, lists, and fenced code blocks", () => {
    const input = [
      "## Available Models",
      "",
      "| Model | Size |",
      "| :--- | :--- |",
      "| Qwen3.5-4B | 2.8 GB |",
      "",
      "- Fast inference",
      "- Local-first",
      "",
      "```rust",
      "fn main() {}",
      "```",
    ].join("\n");

    const blocks = parseMarkdownBlocks(input);
    expect(blocks).toEqual([
      { kind: "heading", level: 2, text: "Available Models" },
      { kind: "table", headers: ["Model", "Size"], rows: [["Qwen3.5-4B", "2.8 GB"]] },
      { kind: "list", ordered: false, items: ["Fast inference", "Local-first"] },
      { kind: "code", lang: "rust", value: "fn main() {}" },
    ]);
  });

  it("handles unclosed code blocks gracefully", () => {
    const blocks = parseMarkdownBlocks("```ts\nconst x = 1;");
    expect(blocks).toEqual([{ kind: "code", lang: "ts", value: "const x = 1;" }]);
  });
});
