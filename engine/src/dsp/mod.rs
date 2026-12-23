pub mod biquad;
pub mod dpdfnet;
pub mod drift_queue;
pub mod mic_chain;
pub mod nvidia_afx;
pub mod rnnoise;
pub mod silero_vad;

use std::path::PathBuf;

/// Locate a bundled `.onnx` model file across dev workspace and packaged release layouts.
pub fn resolve_model_file(filename: &str) -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(dir) = std::env::var("LSDMIX_MODELS_DIR") {
        candidates.push(PathBuf::from(dir).join(filename));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(exe_dir) = exe.parent() {
            // Packaged layout: <root>/lsdmix-engine.exe + <root>/models/<file>
            candidates.push(exe_dir.join("models").join(filename));
            // Dev layout: <root>/engine/target/release/lsdmix-engine.exe -> <root>/models/<file>
            candidates.push(exe_dir.join("..").join("..").join("..").join("models").join(filename));
        }
    }
    candidates.push(PathBuf::from("models").join(filename));
    candidates.push(PathBuf::from("..").join("models").join(filename));

    candidates.into_iter().find(|p| p.is_file())
}
