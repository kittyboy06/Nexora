# Bundled `llama-server` Sidecar Binaries

Place the baseline `llama-server` binary for your target triple here before running `cargo tauri build`:

- Windows: `llama-server-x86_64-pc-windows-msvc.exe`
- macOS (Apple Silicon): `llama-server-aarch64-apple-darwin`
- macOS (Intel): `llama-server-x86_64-apple-darwin`
- Linux: `llama-server-x86_64-unknown-linux-gnu`

At runtime, `nexora-llm::resolve_sidecar_binary` checks:
1. On-demand GPU variants downloaded to `<data_dir>/binaries/<variant>/llama-server[.exe]`
2. Bundled `llama-server[.exe]` next to the NEXORA executable
3. `llama-server` on `PATH`
