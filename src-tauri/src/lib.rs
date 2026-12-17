use nexora_core::AppConfig;
use serde::Serialize;

#[derive(Serialize)]
struct SystemStatus {
    app_name: String,
    version: String,
    os: &'static str,
    arch: &'static str,
    data_dir: String,
}

#[tauri::command]
fn get_system_status() -> Result<SystemStatus, String> {
    let cfg = AppConfig::load_default().map_err(|e| e.to_string())?;
    Ok(SystemStatus {
        app_name: cfg.app_name,
        version: cfg.version,
        os: std::env::consts::OS,
        arch: std::env::consts::ARCH,
        data_dir: cfg.data_dir.display().to_string(),
    })
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![get_system_status])
        .run(tauri::generate_context!())
        .expect("error while running NEXORA Tauri application");
}
