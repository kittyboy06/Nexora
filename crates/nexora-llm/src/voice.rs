use std::path::PathBuf;
use std::process::{Command, Stdio};

use serde::{Deserialize, Serialize};
use uuid::Uuid;

use nexora_core::{AppPaths, NexoraError, Result};

/// Status of local offline voice binaries and models under `<data_dir>/voice/`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VoiceStatus {
    pub voice_dir: String,
    pub stt_ready: bool,
    pub tts_ready: bool,
    pub stt_binary: Option<String>,
    pub stt_model: Option<String>,
    pub tts_binary: Option<String>,
    pub tts_model: Option<String>,
}

/// Resolve `<data_dir>/voice/` paths for `whisper-cli` (STT) and `piper` (TTS).
pub fn resolve_voice_status(paths: &AppPaths) -> VoiceStatus {
    let voice_dir = paths.data_dir.join("voice");
    let stt_exe = if cfg!(windows) { "whisper-cli.exe" } else { "whisper-cli" };
    let tts_exe = if cfg!(windows) { "piper.exe" } else { "piper" };

    let stt_bin = [voice_dir.join(stt_exe), PathBuf::from(stt_exe)]
        .into_iter()
        .find(|p| p.exists() || p.is_relative() && which_exists(p));
    let tts_bin = [voice_dir.join(tts_exe), PathBuf::from(tts_exe)]
        .into_iter()
        .find(|p| p.exists() || p.is_relative() && which_exists(p));

    let stt_model = find_first_with_ext(&voice_dir, "bin");
    let tts_model = find_first_with_ext(&voice_dir, "onnx");

    VoiceStatus {
        voice_dir: voice_dir.display().to_string(),
        stt_ready: stt_bin.is_some() && stt_model.is_some(),
        tts_ready: tts_bin.is_some() && tts_model.is_some(),
        stt_binary: stt_bin.map(|p| p.display().to_string()),
        stt_model: stt_model.map(|p| p.display().to_string()),
        tts_binary: tts_bin.map(|p| p.display().to_string()),
        tts_model: tts_model.map(|p| p.display().to_string()),
    }
}

fn which_exists(bin: &PathBuf) -> bool {
    let Some(name) = bin.to_str() else {
        return false;
    };
    std::env::var_os("PATH")
        .map(|paths| std::env::split_paths(&paths).any(|dir| dir.join(name).is_file()))
        .unwrap_or(false)
}

fn find_first_with_ext(dir: &std::path::Path, ext: &str) -> Option<PathBuf> {
    let entries = std::fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let p = entry.path();
        if p.is_file() && p.extension().and_then(|e| e.to_str()) == Some(ext) {
            return Some(p);
        }
    }
    None
}

/// Validate a minimal RIFF/WAVE header before invoking offline STT.
pub fn validate_wav_header(bytes: &[u8]) -> Result<()> {
    if bytes.len() < 44 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err(NexoraError::Config(
            "Invalid WAV audio payload (expected RIFF/WAVE header)".into(),
        ));
    }
    Ok(())
}

/// Transcribe WAV audio bytes offline using `whisper-cli` + local `.bin` GGML model.
pub fn transcribe_wav_offline(paths: &AppPaths, wav_bytes: &[u8]) -> Result<String> {
    validate_wav_header(wav_bytes)?;
    let status = resolve_voice_status(paths);
    let bin = status.stt_binary.ok_or_else(|| {
        NexoraError::Config(format!(
            "Offline STT binary (whisper-cli) not found. Place it in {}",
            status.voice_dir
        ))
    })?;
    let model = status.stt_model.ok_or_else(|| {
        NexoraError::Config(format!(
            "Offline STT model (.bin) not found. Place a GGML whisper model in {}",
            status.voice_dir
        ))
    })?;

    let tmp_wav = std::env::temp_dir().join(format!("nexora_stt_{}.wav", Uuid::new_v4()));
    std::fs::write(&tmp_wav, wav_bytes)?;

    let out = Command::new(bin)
        .args(["-m", &model, "-f"])
        .arg(&tmp_wav)
        .arg("--no-timestamps")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output();

    let _ = std::fs::remove_file(&tmp_wav);
    let output = out?;
    if !output.status.success() {
        return Err(NexoraError::Llm(format!(
            "whisper-cli failed: {}",
            String::from_utf8_lossy(&output.stderr)
        )));
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
}

/// Synthesize speech offline to WAV bytes using `piper` + local `.onnx` voice model.
pub fn synthesize_wav_offline(paths: &AppPaths, text: &str) -> Result<Vec<u8>> {
    use std::io::Write;
    let status = resolve_voice_status(paths);
    let bin = status.tts_binary.ok_or_else(|| {
        NexoraError::Config(format!(
            "Offline TTS binary (piper) not found. Place it in {}",
            status.voice_dir
        ))
    })?;
    let model = status.tts_model.ok_or_else(|| {
        NexoraError::Config(format!(
            "Offline TTS voice model (.onnx) not found. Place a Piper voice model in {}",
            status.voice_dir
        ))
    })?;

    let tmp_wav = std::env::temp_dir().join(format!("nexora_tts_{}.wav", Uuid::new_v4()));
    let mut child = Command::new(bin)
        .args(["--model", &model, "--output_file"])
        .arg(&tmp_wav)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()?;

    if let Some(mut stdin) = child.stdin.take() {
        stdin.write_all(text.as_bytes())?;
    }
    let output = child.wait_with_output()?;
    if !output.status.success() {
        let _ = std::fs::remove_file(&tmp_wav);
        return Err(NexoraError::Llm(format!(
            "piper failed: {}",
            String::from_utf8_lossy(&output.stderr)
        )));
    }
    let wav = std::fs::read(&tmp_wav)?;
    let _ = std::fs::remove_file(&tmp_wav);
    Ok(wav)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_riff_wave_header() {
        let mut valid = vec![0u8; 44];
        valid[0..4].copy_from_slice(b"RIFF");
        valid[8..12].copy_from_slice(b"WAVE");
        assert!(validate_wav_header(&valid).is_ok());
        assert!(validate_wav_header(b"not-a-wav").is_err());
    }
}
