import { describe, expect, it } from "vitest";
import { splitCodeBlocks } from "./MessageContent";

describe("splitCodeBlocks", () => {
  it("separates plain text and fenced code blocks", () => {
    const input = "Here is Rust:\n```rust\nfn main() {}\n```\nDone.";
    const segments = splitCodeBlocks(input);
    expect(segments).toEqual([
      { kind: "text", value: "Here is Rust:" },
      { kind: "code", lang: "rust", value: "fn main() {}" },
      { kind: "text", value: "Done." },
    ]);
  });

  it("handles unclosed code blocks gracefully", () => {
    const segments = splitCodeBlocks("```ts\nconst x = 1;");
    expect(segments).toEqual([{ kind: "code", lang: "ts", value: "const x = 1;" }]);
  });
});
