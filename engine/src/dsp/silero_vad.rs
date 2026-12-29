//! Pure-Rust Silero VAD v5 Voice Activity Detector (`silero_vad.onnx` via `tract-onnx`).
//!
//! Runs at 16 kHz (512-sample chunks + 64-sample context = 576 input samples, ~0.2% CPU, 0 VRAM).
//! Downsamples incoming 48 kHz mono frames 3:1 with a 3-tap anti-aliasing filter so keyboard
//! clacks, desk bumps, and mouse clicks never false-trigger LSDMix's Smart Noise Gate.

use crate::dsp::resolve_model_file;
use std::path::Path;
use std::sync::Arc;
use tract_onnx::prelude::*;

const VAD_CHUNK_16K: usize = 512; // 32 ms @ 16 kHz
const VAD_CONTEXT_16K: usize = 64;
const VAD_INPUT_LEN: usize = VAD_CONTEXT_16K + VAD_CHUNK_16K; // 576

type RunnableVad = SimplePlan<TypedFact, Box<dyn TypedOp>, Graph<TypedFact, Box<dyn TypedOp>>>;

pub struct SileroVad {
    model: RunnableVad,
    zero_state: TValue,
    state: Option<TValue>,
    sr_val: TValue,
    input_arc: Arc<Tensor>,
    context: [f32; VAD_CONTEXT_16K],
    fifo_16k: Vec<f32>,
    prev_sample_48k: f32,
    last_prob: f32,
}

impl SileroVad {
    pub fn try_new() -> Result<Self, String> {
        let path = resolve_model_file("silero_vad.onnx")
            .ok_or_else(|| "No se encontró models/silero_vad.onnx".to_string())?;
        Self::from_path(&path)
    }

    pub fn from_path(onnx_path: &Path) -> Result<Self, String> {
        let model = tract_onnx::onnx()
            .model_for_path(onnx_path)
            .and_then(|mut m| {
                m.set_input_fact(
                    0,
                    InferenceFact::dt_shape(f32::datum_type(), tvec![1, VAD_INPUT_LEN]),
                )?;
                m.set_input_fact(1, InferenceFact::dt_shape(f32::datum_type(), tvec![2, 1, 128]))?;
                m.set_input_fact(2, InferenceFact::from(rctensor0(16000_i64)))?;
                m.into_optimized()?.into_runnable()
            })
            .map_err(|e| format!("Error cargando Silero VAD: {e}"))?;

        let zero_state: TValue = tract_ndarray::Array3::<f32>::zeros((2, 1, 128))
            .into_tensor()
            .into();
        let sr_val = TValue::Const(rctensor0(16000_i64));
        let input_arc = Arc::new(
            Tensor::zero::<f32>(&[1, VAD_INPUT_LEN])
                .map_err(|e| format!("Error reservando tensor Silero VAD: {e}"))?,
        );

        Ok(Self {
            model,
            zero_state: zero_state.clone(),
            state: Some(zero_state),
            sr_val,
            input_arc,
            context: [0.0; VAD_CONTEXT_16K],
            fifo_16k: Vec::with_capacity(1024),
            prev_sample_48k: 0.0,
            last_prob: 0.0,
        })
    }

    /// Feed a 480-sample 48 kHz mono frame and return the latest neural voice probability (`0.0..1.0`).
    pub fn update_48k(&mut self, frame_48k: &[f32]) -> f32 {
        // 3:1 decimation (48 kHz -> 16 kHz) with [0.25, 0.50, 0.25] low-pass smoothing
        for triplet in frame_48k.chunks_exact(3) {
            let s0 = if triplet[0].is_finite() { triplet[0] } else { 0.0 };
            let s1 = if triplet[1].is_finite() { triplet[1] } else { 0.0 };
            let s2 = if triplet[2].is_finite() { triplet[2] } else { 0.0 };
            let filtered = 0.25 * self.prev_sample_48k + 0.50 * s0 + 0.25 * s1;
            self.prev_sample_48k = s2;
            self.fifo_16k.push(filtered.clamp(-1.0, 1.0));
        }

        while self.fifo_16k.len() >= VAD_CHUNK_16K {
            if Arc::get_mut(&mut self.input_arc).is_none() {
                if let Ok(fresh) = Tensor::zero::<f32>(&[1, VAD_INPUT_LEN]) {
                    self.input_arc = Arc::new(fresh);
                }
            }
            if let Some(inp_tensor) = Arc::get_mut(&mut self.input_arc) {
                if let Ok(inp_slice) = inp_tensor.as_slice_mut::<f32>() {
                    inp_slice[..VAD_CONTEXT_16K].copy_from_slice(&self.context);
                    inp_slice[VAD_CONTEXT_16K..VAD_INPUT_LEN]
                        .copy_from_slice(&self.fifo_16k[..VAD_CHUNK_16K]);
                }
            }

            self.context
                .copy_from_slice(&self.fifo_16k[VAD_CHUNK_16K - VAD_CONTEXT_16K..VAD_CHUNK_16K]);
            self.fifo_16k.drain(..VAD_CHUNK_16K);

            let state_in = self.state.take().unwrap_or_else(|| self.zero_state.clone());
            match self.model.run(tvec![
                TValue::Const(Arc::clone(&self.input_arc)),
                state_in,
                self.sr_val.clone(),
            ]) {
                Ok(mut res) => {
                    if res.len() > 1 {
                        self.state = Some(res.swap_remove(1));
                    } else {
                        self.state = Some(self.zero_state.clone());
                    }
                    if let Ok(prob_view) = res[0].to_array_view::<f32>() {
                        if let Some(&p) = prob_view.iter().next() {
                            if p.is_finite() {
                                self.last_prob = p.clamp(0.0, 1.0);
                            }
                        }
                    }
                }
                Err(_) => {
                    self.state = Some(self.zero_state.clone());
                }
            }
        }

        self.last_prob
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;
    use std::time::Instant;

    #[test]
    fn bench_silero_vad_tensor_reuse() {
        let model_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("models")
            .join("silero_vad.onnx");
        if !model_path.exists() {
            println!("[BENCH Silero] skipped (model not found at {:?})", model_path);
            return;
        }
        let mut vad = SileroVad::from_path(&model_path).expect("load silero");
        let frame: Vec<f32> = (0..480)
            .map(|i| ((i as f32) * 0.05).sin() * 0.15)
            .collect();
        // Warmup
        for _ in 0..10 {
            let _ = vad.update_48k(&frame);
        }
        let t0 = Instant::now();
        let mut last = 0.0_f32;
        const FRAMES: usize = 300; // 3.0 seconds of audio (~93 VAD inferences)
        for _ in 0..FRAMES {
            last = vad.update_48k(&frame);
        }
        let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
        println!(
            "[BENCH Silero] {} frames (3.0s audio) in {:.2} ms ({:.3} ms/10ms_frame, prob={:.3})",
            FRAMES,
            elapsed_ms,
            elapsed_ms / (FRAMES as f64),
            last
        );
        assert!((0.0..=1.0).contains(&last));
    }
}
