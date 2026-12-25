use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use nexora_core::{AppConfig, AppPaths, Database, NexoraError, Result, scrub_secrets};
use nexora_llm::{resolve_sidecar_binary, scan_gguf_models, sha256_file, verify_sha256_file};

#[derive(Debug, Serialize, Deserialize)]
struct BackupManifest {
    files: BTreeMap<String, String>,
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Err(err) = run(&args) {
        eprintln!("Error: {}", scrub_secrets(&err.to_string()));
        std::process::exit(1);
    }
}

fn run(args: &[String]) -> Result<()> {
    match args.first().map(String::as_str) {
        Some("doctor") => cmd_doctor(),
        Some("backup") => {
            let dest = args
                .get(1)
                .ok_or_else(|| NexoraError::Config("Usage: nexora-cli backup <dest_dir>".into()))?;
            cmd_backup(Path::new(dest))
        }
        Some("restore") => {
            let src = args
                .get(1)
                .ok_or_else(|| NexoraError::Config("Usage: nexora-cli restore <src_dir>".into()))?;
            cmd_restore(Path::new(src))
        }
        Some("export-diagnostics") => cmd_export_diagnostics(),
        _ => {
            println!("Usage: nexora-cli <doctor | backup <dir> | restore <dir> | export-diagnostics>");
            Ok(())
        }
    }
}

fn cmd_doctor() -> Result<()> {
    let paths = AppPaths::resolve()?;
    let config = AppConfig::load_or_init(&paths)?;
    let db = Database::open(&paths.db_path)?;
    let models = scan_gguf_models(&paths.models_dir)?;
    let sidecar = resolve_sidecar_binary(&paths, config.active_sidecar_variant.as_deref());

    println!("NEXORA Doctor");
    println!("  OS/Arch:  {}/{}", std::env::consts::OS, std::env::consts::ARCH);
    println!("  Data Dir: {}", paths.data_dir.display());
    println!("  DB Schema: v{}", db.schema_version()?);
    println!("  GGUF Models: {}", models.len());
    println!("  Sidecar:  {}", sidecar.display());
    Ok(())
}

fn cmd_backup(dest: &Path) -> Result<()> {
    let paths = AppPaths::resolve()?;
    let db = Database::open(&paths.db_path)?;
    db.with_conn(|conn| {
        conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE);")?;
        Ok(())
    })?;
    drop(db);

    std::fs::create_dir_all(dest)?;
    let mut files = BTreeMap::new();

    for (name, src) in [("nexora.db", &paths.db_path), ("config.json", &paths.config_file)] {
        if src.exists() {
            let dst = dest.join(name);
            std::fs::copy(src, &dst)?;
            files.insert(name.to_string(), sha256_file(&dst)?);
        }
    }

    let manifest = BackupManifest { files };
    std::fs::write(dest.join("manifest.json"), serde_json::to_string_pretty(&manifest)?)?;
    println!("Backup written to {}", dest.display());
    Ok(())
}

fn cmd_restore(src: &Path) -> Result<()> {
    let paths = AppPaths::resolve()?;
    paths.ensure_dirs()?;

    let manifest_raw = std::fs::read_to_string(src.join("manifest.json"))?;
    let manifest: BackupManifest = serde_json::from_str(&manifest_raw)?;

    for (name, expected_sha) in &manifest.files {
        let src_file = src.join(name);
        verify_sha256_file(&src_file, expected_sha)?;
    }

    let targets: [(&str, PathBuf); 2] = [
        ("nexora.db", paths.db_path.clone()),
        ("config.json", paths.config_file.clone()),
    ];
    for (name, dst) in targets {
        if manifest.files.contains_key(name) {
            std::fs::copy(src.join(name), &dst)?;
        }
    }
    println!("Restored backup from {}", src.display());
    Ok(())
}

fn cmd_export_diagnostics() -> Result<()> {
    let paths = AppPaths::resolve()?;
    let config = AppConfig::load_or_init(&paths)?;
    let db = Database::open(&paths.db_path)?;
    let report = serde_json::json!({
        "os": std::env::consts::OS,
        "arch": std::env::consts::ARCH,
        "version": config.version,
        "schema_version": db.schema_version()?,
        "data_dir": paths.data_dir,
        "active_sidecar_variant": config.active_sidecar_variant,
    });
    println!("{}", scrub_secrets(&serde_json::to_string_pretty(&report)?));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backup_manifest_verifies_sha256() {
        let dir = std::env::temp_dir().join(format!("nexora_cli_bk_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("nexora.db");
        std::fs::write(&file, b"sqlite-bytes").unwrap();
        let digest = sha256_file(&file).unwrap();
        assert!(verify_sha256_file(&file, &digest).is_ok());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
