fn main() {
    // Copy companion sidecar DLLs next to the compiled executable in target/{debug,release}
    // so `cargo tauri dev` and local test runs find them alongside `externalBin` llama-server.
    println!("cargo:rerun-if-changed=binaries");
    if let (Ok(out_dir), Ok(manifest_dir)) = (std::env::var("OUT_DIR"), std::env::var("CARGO_MANIFEST_DIR")) {
        let binaries_dir = std::path::PathBuf::from(manifest_dir).join("binaries");
        if let Some(target_profile_dir) = std::path::PathBuf::from(out_dir)
            .ancestors()
            .nth(3)
            .map(ToOwned::to_owned)
            && let Ok(entries) = std::fs::read_dir(&binaries_dir)
        {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.extension().and_then(|e| e.to_str()) == Some("dll")
                    && let Some(name) = path.file_name()
                {
                    let _ = std::fs::copy(&path, target_profile_dir.join(name));
                }
            }
        }
    }

    tauri_build::build()
}
