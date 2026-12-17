import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

interface SystemStatus {
  app_name: string;
  version: string;
  os: string;
  arch: string;
  data_dir: string;
}

export default function App() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    invoke<SystemStatus>("get_system_status")
      .then(setStatus)
      .catch((err) => setError(String(err)));
  }, []);

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", padding: "2rem", color: "#e5e7eb", background: "#111827", minHeight: "100vh" }}>
      <h1 style={{ margin: 0, fontSize: "1.75rem" }}>NEXORA</h1>
      <p style={{ color: "#9ca3af" }}>Cross-Platform Rust + Tauri v2 Foundation</p>

      {error && (
        <pre style={{ color: "#f87171", background: "#1f2937", padding: "1rem", borderRadius: "8px" }}>
          {error}
        </pre>
      )}

      {status && (
        <section style={{ marginTop: "1.5rem", background: "#1f2937", padding: "1.25rem", borderRadius: "8px", maxWidth: "600px" }}>
          <div><strong>App:</strong> {status.app_name} v{status.version}</div>
          <div><strong>Platform:</strong> {status.os} ({status.arch})</div>
          <div><strong>Data Dir:</strong> <code>{status.data_dir}</code></div>
        </section>
      )}
    </main>
  );
}
