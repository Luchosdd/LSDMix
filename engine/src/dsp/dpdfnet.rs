//! Pure-Rust DPDFNet 48 kHz High-Resolution Causal Streaming Speech Enhancer (`dpdfnet2_48khz_hr.onnx`).
//!
//! Architecture (`Ceva-IP/DPDFNet`, Apache-2.0):
//!   - Sample rate: 48,000 Hz
//!   - Causal STFT / ISTFT: 960-sample Vorbis window (20 ms), 480-sample hop (10 ms), 481 complex bins
//!   - Recurrent state (`state_in` -> `state_out`): initialized from embedded ONNX metadata
//!   - Strength blending: aligns noisy reference by DPDFNet's 4-hop lookahead offset to avoid comb filtering

use crate::dsp::resolve_model_file;
use realfft::{ComplexToReal, RealFftPlanner, RealToComplex};
use std::collections::HashMap;
use std::f64::consts::PI;
use std::path::Path;
use std::sync::Arc;
use tract_onnx::pb::ModelProto;
use tract_onnx::prelude::*;

const WIN_LEN: usize = 960;
const HOP_LEN: usize = 480;
const FREQ_BINS: usize = WIN_LEN / 2 + 1; // 481
const NOISY_DELAY_HOPS: usize = 4;

type RunnableModel = SimplePlan<TypedFact, Box<dyn TypedOp>, Graph<TypedFact, Box<dyn TypedOp>>>;

pub struct DpdfNetEngine {
    model: RunnableModel,
    initial_state: TValue,
    state: Option<TValue>,
    spec_arc: Arc<Tensor>,
    window: Vec<f32>,
    r2c: Arc<dyn RealToComplex<f32>>,
    c2r: Arc<dyn ComplexToReal<f32>>,
    r2c_scratch: Vec<realfft::num_complex::Complex<f32>>,
    c2r_scratch: Vec<realfft::num_complex::Complex<f32>>,
    analysis_buf: Vec<f32>,
    fft_time: Vec<f32>,
    ifft_time: Vec<f32>,
    spec_in: Vec<realfft::num_complex::Complex<f32>>,
    spec_out: Vec<realfft::num_complex::Complex<f32>>,
    ola_buf: Vec<f32>,
    delayed_noisy_hops: [[f32; HOP_LEN]; NOISY_DELAY_HOPS],
    delay_idx: usize,
}

impl DpdfNetEngine {
    pub fn try_new() -> Result<Self, String> {
        let path = resolve_model_file("dpdfnet2_48khz_hr.onnx").ok_or_else(|| {
            "No se encontró models/dpdfnet2_48khz_hr.onnx".to_string()
        })?;
        Self::from_path(&path)
    }

    pub fn from_path(onnx_path: &Path) -> Result<Self, String> {
        let proto: ModelProto = tract_onnx::onnx()
            .proto_model_for_path(onnx_path)
            .map_err(|e| format!("Error leyendo DPDFNet ONNX: {e}"))?;

        let meta: HashMap<String, String> = proto
            .metadata_props
            .iter()
            .map(|kv| (kv.key.clone(), kv.value.clone()))
            .collect();

        let state_vec = parse_initial_state(&meta)?;
        let state_len = state_vec.len();
        let initial_state: TValue = tract_ndarray::Array1::from_vec(state_vec).into_tensor().into();
        let spec_arc = Arc::new(
            Tensor::zero::<f32>(&[1, 1, FREQ_BINS, 2])
                .map_err(|e| format!("Error reservando tensor DPDFNet: {e}"))?,
        );

        let model = tract_onnx::onnx()
            .model_for_proto_model(&proto)
            .and_then(|mut m| {
                m.set_input_fact(
                    0,
                    InferenceFact::dt_shape(f32::datum_type(), tvec![1, 1, FREQ_BINS, 2]),
                )?;
                m.set_input_fact(1, InferenceFact::dt_shape(f32::datum_type(), tvec![state_len]))?;
                m.into_optimized()?.into_runnable()
            })
            .map_err(|e| format!("Error optimizando DPDFNet en tract: {e}"))?;

        let window = build_vorbis_window(WIN_LEN);
        let mut planner = RealFftPlanner::<f32>::new();
        let r2c = planner.plan_fft_forward(WIN_LEN);
        let c2r = planner.plan_fft_inverse(WIN_LEN);
        let r2c_scratch = r2c.make_scratch_vec();
        let c2r_scratch = c2r.make_scratch_vec();

        Ok(Self {
            model,
            initial_state: initial_state.clone(),
            state: Some(initial_state),
            spec_arc,
            window,
            r2c,
            c2r,
            r2c_scratch,
            c2r_scratch,
            analysis_buf: vec![0.0; WIN_LEN],
            fft_time: vec![0.0; WIN_LEN],
            ifft_time: vec![0.0; WIN_LEN],
            spec_in: vec![realfft::num_complex::Complex::new(0.0, 0.0); FREQ_BINS],
            spec_out: vec![realfft::num_complex::Complex::new(0.0, 0.0); FREQ_BINS],
            ola_buf: vec![0.0; WIN_LEN],
            delayed_noisy_hops: [[0.0; HOP_LEN]; NOISY_DELAY_HOPS],
            delay_idx: 0,
        })
    }

    /// Process one 480-sample 48 kHz mono frame.
    pub fn process_frame(&mut self, input: &[f32], output: &mut [f32], strength: f32) -> bool {
        if input.len() < HOP_LEN || output.len() < HOP_LEN {
            return false;
        }

        // Keep 4-hop delayed noisy audio aligned with DPDFNet's causal output latency for clean dry/wet mix
        let aligned_noisy = self.delayed_noisy_hops[self.delay_idx];
        for i in 0..HOP_LEN {
            let s = if input[i].is_finite() {
                input[i].clamp(-0.999, 0.999)
            } else {
                0.0
            };
            self.delayed_noisy_hops[self.delay_idx][i] = s;
        }
        self.delay_idx = (self.delay_idx + 1) % NOISY_DELAY_HOPS;

        // Shift causal 960-sample analysis buffer by 480 samples
        self.analysis_buf.copy_within(HOP_LEN..WIN_LEN, 0);
        for i in 0..HOP_LEN {
            let s = if input[i].is_finite() {
                input[i].clamp(-0.999, 0.999)
            } else {
                0.0
            };
            self.analysis_buf[HOP_LEN + i] = s;
        }

        for i in 0..WIN_LEN {
            self.fft_time[i] = self.analysis_buf[i] * self.window[i];
        }

        if self
            .r2c
            .process_with_scratch(&mut self.fft_time, &mut self.spec_in, &mut self.r2c_scratch)
            .is_err()
        {
            output[..HOP_LEN].copy_from_slice(&aligned_noisy);
            return false;
        }

        // Reuse pre-allocated input tensor in place (0 heap allocations per 10 ms frame)
        if Arc::get_mut(&mut self.spec_arc).is_none() {
            if let Ok(fresh) = Tensor::zero::<f32>(&[1, 1, FREQ_BINS, 2]) {
                self.spec_arc = Arc::new(fresh);
            }
        }
        let Some(spec_tensor) = Arc::get_mut(&mut self.spec_arc) else {
            output[..HOP_LEN].copy_from_slice(&aligned_noisy);
            return false;
        };
        let Ok(spec_slice) = spec_tensor.as_slice_mut::<f32>() else {
            output[..HOP_LEN].copy_from_slice(&aligned_noisy);
            return false;
        };
        for (bin, c) in self.spec_in.iter().enumerate() {
            spec_slice[bin * 2] = c.re;
            spec_slice[bin * 2 + 1] = c.im;
        }

        let state_in = self
            .state
            .take()
            .unwrap_or_else(|| self.initial_state.clone());

        let mut res = match self
            .model
            .run(tvec![TValue::Const(Arc::clone(&self.spec_arc)), state_in])
        {
            Ok(r) => r,
            Err(_) => {
                self.state = Some(self.initial_state.clone());
                output[..HOP_LEN].copy_from_slice(&aligned_noisy);
                return false;
            }
        };

        if res.len() < 2 {
            self.state = Some(self.initial_state.clone());
            output[..HOP_LEN].copy_from_slice(&aligned_noisy);
            return false;
        }
        let next_state = res.swap_remove(1);
        self.state = Some(next_state);

        let Ok(enh_view) = res[0].to_array_view::<f32>() else {
            output[..HOP_LEN].copy_from_slice(&aligned_noisy);
            return false;
        };
        let enh_slice = match enh_view.as_slice() {
            Some(s) if s.len() >= FREQ_BINS * 2 => s,
            _ => {
                output[..HOP_LEN].copy_from_slice(&aligned_noisy);
                return false;
            }
        };

        for bin in 0..FREQ_BINS {
            let re = enh_slice[bin * 2];
            let im = enh_slice[bin * 2 + 1];
            self.spec_out[bin] = realfft::num_complex::Complex::new(
                if re.is_finite() { re } else { 0.0 },
                if im.is_finite() { im } else { 0.0 },
            );
        }
        // RealFFT C2R requires exact zero imaginary parts at DC and Nyquist
        self.spec_out[0].im = 0.0;
        self.spec_out[FREQ_BINS - 1].im = 0.0;

        if self
            .c2r
            .process_with_scratch(&mut self.spec_out, &mut self.ifft_time, &mut self.c2r_scratch)
            .is_err()
        {
            output[..HOP_LEN].copy_from_slice(&aligned_noisy);
            return false;
        }

        let inv_n = 1.0 / (WIN_LEN as f32);
        for i in 0..WIN_LEN {
            self.ola_buf[i] += self.ifft_time[i] * inv_n * self.window[i];
        }

        let wet = strength.clamp(0.0, 1.0);
        let dry = 1.0 - wet;
        for i in 0..HOP_LEN {
            let clean = if self.ola_buf[i].is_finite() {
                self.ola_buf[i]
            } else {
                0.0
            };
            output[i] = clean * wet + aligned_noisy[i] * dry;
        }

        self.ola_buf.copy_within(HOP_LEN..WIN_LEN, 0);
        self.ola_buf[HOP_LEN..WIN_LEN].fill(0.0);
        true
    }
}

fn build_vorbis_window(win_len: usize) -> Vec<f32> {
    let half = (win_len as f64) * 0.5;
    (0..win_len)
        .map(|i| {
            let s = (0.5 * PI * ((i as f64) + 0.5) / half).sin();
            (0.5 * PI * s * s).sin() as f32
        })
        .collect()
}

fn parse_initial_state(meta: &HashMap<String, String>) -> Result<Vec<f32>, String> {
    let state_size: usize = meta
        .get("state_size")
        .ok_or("Falta state_size en metadata DPDFNet")?
        .parse()
        .map_err(|_| "state_size inválido")?;
    let erb_size: usize = meta
        .get("erb_norm_state_size")
        .ok_or("Falta erb_norm_state_size")?
        .parse()
        .map_err(|_| "erb_norm_state_size inválido")?;
    let spec_size: usize = meta
        .get("spec_norm_state_size")
        .ok_or("Falta spec_norm_state_size")?
        .parse()
        .map_err(|_| "spec_norm_state_size inválido")?;

    let erb_init: Vec<f32> = meta
        .get("erb_norm_init")
        .ok_or("Falta erb_norm_init")?
        .split(',')
        .filter_map(|x| x.trim().parse::<f32>().ok())
        .collect();
    let spec_init: Vec<f32> = meta
        .get("spec_norm_init")
        .ok_or("Falta spec_norm_init")?
        .split(',')
        .filter_map(|x| x.trim().parse::<f32>().ok())
        .collect();

    if erb_init.len() != erb_size || spec_init.len() != spec_size || erb_size + spec_size > state_size
    {
        return Err("Dimensiones de estado inicial DPDFNet inconsistentes".to_string());
    }

    let mut init = vec![0.0_f32; state_size];
    init[..erb_size].copy_from_slice(&erb_init);
    init[erb_size..erb_size + spec_size].copy_from_slice(&spec_init);
    Ok(init)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;
    use std::time::Instant;

    #[test]
    fn bench_dpdfnet_tensor_reuse() {
        let model_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("models")
            .join("dpdfnet2_48khz_hr.onnx");
        if !model_path.exists() {
            println!("[BENCH DPDFNet] skipped (model not found at {:?})", model_path);
            return;
        }
        let mut engine = DpdfNetEngine::from_path(&model_path).expect("load dpdfnet");
        let frame: Vec<f32> = (0..HOP_LEN)
            .map(|i| ((i as f32) * 0.07).sin() * 0.1)
            .collect();
        let mut out = vec![0.0_f32; HOP_LEN];
        // Warmup
        for _ in 0..5 {
            assert!(engine.process_frame(&frame, &mut out, 0.9));
        }
        const FRAMES: usize = 50; // 0.5 seconds of 48 kHz audio
        let t0 = Instant::now();
        for _ in 0..FRAMES {
            assert!(engine.process_frame(&frame, &mut out, 0.9));
        }
        let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
        println!(
            "[BENCH DPDFNet] {} frames (0.5s audio) in {:.2} ms ({:.3} ms/10ms_frame)",
            FRAMES,
            elapsed_ms,
            elapsed_ms / (FRAMES as f64)
        );
        assert!(out.iter().all(|s| s.is_finite()));
    }
}
