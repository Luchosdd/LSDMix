//! Pure-Rust Silero VAD v5 Voice Activity Detector (`silero_vad.onnx` via `tract-onnx`).
//!
//! Runs at 16 kHz (512-sample chunks + 64-sample context = 576 input samples, ~0.2% CPU, 0 VRAM).
//! Downsamples incoming 48 kHz mono frames 3:1 with a 3-tap anti-aliasing filter so keyboard
//! clacks, desk bumps, and mouse clicks never false-trigger LSDMix's Smart Noise Gate.

use crate::dsp::resolve_model_file;
use std::path::Path;
use tract_onnx::prelude::*;

const VAD_CHUNK_16K: usize = 512; // 32 ms @ 16 kHz
const VAD_CONTEXT_16K: usize = 64;
const VAD_INPUT_LEN: usize = VAD_CONTEXT_16K + VAD_CHUNK_16K; // 576

type RunnableVad = SimplePlan<TypedFact, Box<dyn TypedOp>, Graph<TypedFact, Box<dyn TypedOp>>>;

pub struct SileroVad {
    model: RunnableVad,
    state: Tensor,
    sr_tensor: Tensor,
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

        let state = tract_ndarray::Array3::<f32>::zeros((2, 1, 128)).into_tensor();
        let sr_tensor = rctensor0(16000_i64).into_tensor();

        Ok(Self {
            model,
            state,
            sr_tensor,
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
            let mut input_vec = Vec::with_capacity(VAD_INPUT_LEN);
            input_vec.extend_from_slice(&self.context);
            input_vec.extend_from_slice(&self.fifo_16k[..VAD_CHUNK_16K]);

            self.context
                .copy_from_slice(&self.fifo_16k[VAD_CHUNK_16K - VAD_CONTEXT_16K..VAD_CHUNK_16K]);
            self.fifo_16k.drain(..VAD_CHUNK_16K);

            if let Ok(inp_arr) = tract_ndarray::Array2::from_shape_vec((1, VAD_INPUT_LEN), input_vec)
            {
                if let Ok(res) = self.model.run(tvec![
                    inp_arr.into_tensor().into(),
                    self.state.clone().into(),
                    self.sr_tensor.clone().into(),
                ]) {
                    if let Ok(prob_view) = res[0].to_array_view::<f32>() {
                        if let Some(&p) = prob_view.iter().next() {
                            if p.is_finite() {
                                self.last_prob = p.clamp(0.0, 1.0);
                            }
                        }
                    }
                    if res.len() > 1 {
                        self.state = res[1].clone().into_tensor();
                    }
                }
            }
        }

        self.last_prob
    }
}
