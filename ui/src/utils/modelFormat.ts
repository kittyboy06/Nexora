export interface ParsedModelInfo {
  shortName: string;
  fullName: string;
  quantization: string;
  role: string;
  sizeLabel: string;
}

export function formatModelInfo(filename: string, sizeBytes?: number): ParsedModelInfo {
  const fullName = filename;
  const base = filename.replace(/\.gguf$/i, "");

  // Extract quantization tag like Q4_K_M, Q8_0, IQ4_XS, UD-IQ3_XXS, F16, BF16
  const quantMatch = base.match(/[-_]((?:UD-)?(?:I?Q\d+(?:_[A-Z0-9_]+)?|B?F16|F32))$/i);
  const quantization = quantMatch ? quantMatch[1].toUpperCase() : "GGUF";
  const withoutQuant = quantMatch ? base.slice(0, quantMatch.index) : base;

  // Strip common verbose suffixes like -Instruct, -Chat, -GGUF
  const cleaned = withoutQuant
    .replace(/[-_](Instruct|Chat|Base|GGUF)$/i, "")
    .replace(/[-_]+/g, " ")
    .trim();

  const shortName = cleaned || base;

  const lower = base.toLowerCase();
  const role = lower.includes("embed")
    ? "Embedding"
    : lower.includes("coder") || lower.includes("code")
      ? "Coding & Reasoning"
      : "General & Reasoning";

  const sizeLabel =
    sizeBytes !== undefined
      ? sizeBytes >= 1024 * 1024 * 1024
        ? `${(sizeBytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
        : `${Math.max(1, Math.round(sizeBytes / (1024 * 1024)))} MB`
      : "";

  return {
    shortName,
    fullName,
    quantization,
    role,
    sizeLabel,
  };
}

export function formatTokens(tokens: number): string {
  if (tokens >= 1_000_000) {
    return `${(tokens / 1_000_000).toFixed(1)}M tokens`;
  }
  if (tokens >= 1_000) {
    return `${(tokens / 1_000).toFixed(1)}k tokens`;
  }
  return `${tokens} tokens`;
}

export function formatCompactCount(n: number): string {
  if (n >= 1_000_000) {
    return `${(n / 1_000_000).toFixed(1)}M`;
  }
  if (n >= 1_000) {
    return `${(n / 1_000).toFixed(1)}k`;
  }
  return String(n);
}
