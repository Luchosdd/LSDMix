//! Multi-Engine Real-Time Microphone DSP Chain:
//!   Stage 0: Optional Silero VAD v5 neural human voice detector (~0.2% CPU, 0 VRAM)
//!   Stage 1: Hot-swappable AI Noise Suppression Engine (lazy-loaded on demand!):
//!            - `none`:           Disabled (0% CPU, 0 VRAM)
//!            - `rnnoise`:        RNNoise (`nnnoiseless`, <0.5% CPU, 0 VRAM, ~10 ms)
//!            - `deepfilternet3`: DeepFilterNet 3 (`tract`, ~1.5% CPU, 0 VRAM, ~25 ms)
//!            - `dpdfnet`:        DPDFNet 48 kHz HD (`tract`, ~6% CPU, 0 VRAM, ~45 ms)
//!            - `nvidia_maxine`:  NVIDIA Maxine AFX SDK (`NVAudioEffects.dll`, Tensor Cores, ~20 ms,
//!                                auto-falls back to DeepFilterNet 3 if SDK/RTX is absent!)
//!   Stage 2: Smart Near-Field Noise Gate (uses Silero VAD + RMS hysteresis + 350 ms hold)
//!   Stage 3: 10-Band Parametric Voice EQ with automatic boost-headroom protection
//!   Stage 4: Optional Broadcast Soft-Knee Voice Compressor
//!   Stage 5: Distortion-free 1.5 ms Lookahead Envelope Peak Limiter

use crate::dsp::biquad::{EqPresetConfig, EqProcessor, LookaheadLimiter};
use crate::dsp::dpdfnet::DpdfNetEngine;
use crate::dsp::nvidia_afx::{probe_nvidia_sdk, NvidiaEffectMode, NvidiaMaxineEngine, NvidiaSdkProbe};
use crate::dsp::resolve_model_file;
use crate::dsp::rnnoise::RnNoiseEngine;
use crate::dsp::silero_vad::SileroVad;
use df::tract::{DfParams, DfTract, RuntimeParams};
use ndarray::{ArrayView2, ArrayViewMut2};
use serde::{Deserialize, Serialize};

pub const DF_SAMPLE_RATE: usize = 48000;
pub const DF_FRAME_LEN: usize = 480; // 10 ms @ 48 kHz

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DenoiserEngineKind {
    None,
    Rnnoise,
    Deepfilternet3,
    Dpdfnet,
    NvidiaMaxine,
}

impl DenoiserEngineKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::None => "none",
            Self::Rnnoise => "rnnoise",
            Self::Deepfilternet3 => "deepfilternet3",
            Self::Dpdfnet => "dpdfnet",
            Self::NvidiaMaxine => "nvidia_maxine",
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct EngineCapabilitiesReport {
    pub rnnoise: bool,
    pub deepfilternet3: bool,
    pub dpdfnet: bool,
    pub silero_vad: bool,
    pub nvidia_maxine: NvidiaSdkProbe,
}

pub fn probe_all_engines(custom_nv_dll: Option<&str>) -> EngineCapabilitiesReport {
    EngineCapabilitiesReport {
        rnnoise: true,
        deepfilternet3: true,
        dpdfnet: resolve_model_file("dpdfnet2_48khz_hr.onnx").is_some(),
        silero_vad: resolve_model_file("silero_vad.onnx").is_some(),
        nvidia_maxine: probe_nvidia_sdk(custom_nv_dll),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MicDspConfig {
    /// Master bypass for instantaneous A/B comparison (true = raw unfiltered mic).
    #[serde(default)]
    pub bypass_all: bool,
    /// Selected AI denoiser engine (None -> resolved from legacy `ai_denoise_enabled`).
    #[serde(default)]
    pub engine: Option<DenoiserEngineKind>,
    /// NVIDIA Maxine sub-mode: "denoiser", "dereverb_denoiser", or "studio_voice".
    #[serde(default)]
    pub nvidia_mode: NvidiaEffectMode,
    /// Optional custom path to NVAudioEffects.dll.
    #[serde(default)]
    pub nvidia_dll_path: Option<String>,
    /// Legacy boolean toggle (kept for backward compatibility).
    #[serde(default = "default_true")]
    pub ai_denoise_enabled: bool,
    /// AI suppression strength 0.0..1.0.
    #[serde(default = "default_ai_strength")]
    pub ai_strength: f32,
    /// DeepFilterNet 3 post-filter beta (0.0..0.05).
    #[serde(default = "default_pf_beta")]
    pub post_filter_beta: f32,
    /// Enable Smart Near-Field Noise Gate.
    #[serde(default = "default_true")]
    pub gate_enabled: bool,
    /// Use Silero VAD neural human speech verification for the Noise Gate.
    #[serde(default = "default_true")]
    pub silero_vad_enabled: bool,
    /// Silero VAD voice confidence threshold (0.15 .. 0.85, default 0.45).
    #[serde(default = "default_vad_sens")]
    pub vad_sensitivity: f32,
    /// Gate open threshold in dBFS (e.g. -47.0 dB).
    #[serde(default = "default_gate_db")]
    pub gate_threshold_db: f32,
    /// Enable broadcast soft-knee voice compressor.
    #[serde(default)]
    pub compressor_enabled: bool,
    /// Microphone output gain multiplier (1.0 = 100%).
    #[serde(default = "default_one")]
    pub volume: f32,
    /// Mute microphone output.
    #[serde(default)]
    pub muted: bool,
    /// 10-band parametric EQ preset.
    #[serde(default)]
    pub eq_preset: EqPresetConfig,
}

fn default_true() -> bool {
    true
}
fn default_ai_strength() -> f32 {
    0.95
}
fn default_pf_beta() -> f32 {
    0.015
}
fn default_vad_sens() -> f32 {
    0.45
}
fn default_gate_db() -> f32 {
    -47.0
}
fn default_one() -> f32 {
    1.0
}

impl MicDspConfig {
    pub fn effective_engine(&self) -> DenoiserEngineKind {
        if !self.ai_denoise_enabled {
            return DenoiserEngineKind::None;
        }
        self.engine.unwrap_or(DenoiserEngineKind::Deepfilternet3)
    }
}

impl Default for MicDspConfig {
    fn default() -> Self {
        Self {
            bypass_all: false,
            engine: Some(DenoiserEngineKind::Deepfilternet3),
            nvidia_mode: NvidiaEffectMode::Denoiser,
            nvidia_dll_path: None,
            ai_denoise_enabled: true,
            ai_strength: 0.95,
            post_filter_beta: 0.015,
            gate_enabled: true,
            silero_vad_enabled: true,
            vad_sensitivity: 0.45,
            gate_threshold_db: -47.0,
            compressor_enabled: false,
            volume: 1.0,
            muted: false,
            eq_preset: EqPresetConfig::default(),
        }
    }
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct MicTelemetry {
    pub input_rms_db: f32,
    pub output_rms_db: f32,
    pub lsnr_db: f32,
    pub voice_prob: f32,
    pub gate_open: bool,
    pub active_engine: String,
    pub fallback_note: Option<String>,
}

enum ActiveDenoiser {
    None,
    Rnnoise(RnNoiseEngine),
    DeepFilterNet3(DfTract),
    DpdfNet(Box<DpdfNetEngine>),
    NvidiaMaxine(NvidiaMaxineEngine),
}

impl ActiveDenoiser {
    fn kind(&self) -> DenoiserEngineKind {
        match self {
            Self::None => DenoiserEngineKind::None,
            Self::Rnnoise(_) => DenoiserEngineKind::Rnnoise,
            Self::DeepFilterNet3(_) => DenoiserEngineKind::Deepfilternet3,
            Self::DpdfNet(_) => DenoiserEngineKind::Dpdfnet,
            Self::NvidiaMaxine(_) => DenoiserEngineKind::NvidiaMaxine,
        }
    }
}

fn build_df3(cfg: &MicDspConfig) -> Option<DfTract> {
    let atten_db = strength_to_atten_db(cfg.ai_strength);
    let params = RuntimeParams::default_with_ch(1)
        .with_atten_lim(atten_db)
        .with_post_filter(cfg.post_filter_beta.clamp(0.0, 0.05))
        .with_thresholds(-10.0, 30.0, 20.0);

    DfTract::new(DfParams::default(), &params)
        .ok()
        .filter(|m| m.sr == DF_SAMPLE_RATE && m.hop_size == DF_FRAME_LEN && m.ch == 1)
}

fn instantiate_denoiser(cfg: &MicDspConfig) -> (ActiveDenoiser, Option<String>) {
    match cfg.effective_engine() {
        DenoiserEngineKind::None => (ActiveDenoiser::None, None),
        DenoiserEngineKind::Rnnoise => (ActiveDenoiser::Rnnoise(RnNoiseEngine::new()), None),
        DenoiserEngineKind::Deepfilternet3 => match build_df3(cfg) {
            Some(df) => (ActiveDenoiser::DeepFilterNet3(df), None),
            None => (
                ActiveDenoiser::None,
                Some("Error cargando DeepFilterNet 3".to_string()),
            ),
        },
        DenoiserEngineKind::Dpdfnet => match DpdfNetEngine::try_new() {
            Ok(dpdf) => (ActiveDenoiser::DpdfNet(Box::new(dpdf)), None),
            Err(err) => {
                // Graceful fallback to DeepFilterNet 3 so the user never loses noise suppression
                match build_df3(cfg) {
                    Some(df) => (
                        ActiveDenoiser::DeepFilterNet3(df),
                        Some(format!("{err} — usando DeepFilterNet 3 como respaldo")),
                    ),
                    None => (ActiveDenoiser::None, Some(err)),
                }
            }
        },
        DenoiserEngineKind::NvidiaMaxine => {
            match NvidiaMaxineEngine::try_new(
                cfg.nvidia_mode,
                cfg.ai_strength,
                cfg.nvidia_dll_path.as_deref(),
            ) {
                Ok(nv) => (ActiveDenoiser::NvidiaMaxine(nv), None),
                Err(err) => match build_df3(cfg) {
                    Some(df) => (
                        ActiveDenoiser::DeepFilterNet3(df),
                        Some(format!("{err} — usando DeepFilterNet 3 automáticamente")),
                    ),
                    None => (ActiveDenoiser::None, Some(err)),
                },
            }
        }
    }
}

pub struct MicChain {
    denoiser: ActiveDenoiser,
    fallback_note: Option<String>,
    silero: Option<SileroVad>,
    eq: EqProcessor,
    limiter: LookaheadLimiter,
    config: MicDspConfig,
    in_fifo: Vec<f32>,
    out_fifo: Vec<f32>,
    df_in: Vec<f32>,
    df_out: Vec<f32>,
    gate_gain: f32,
    gate_hold_frames: usize,
    gate_is_open: bool,
    comp_env_db: f32,
    last_telemetry: MicTelemetry,
}

impl MicChain {
    pub fn new(initial_config: MicDspConfig) -> Self {
        let (denoiser, fallback_note) = instantiate_denoiser(&initial_config);
        let silero = if initial_config.gate_enabled && initial_config.silero_vad_enabled {
            SileroVad::try_new().ok()
        } else {
            None
        };

        let mut eq = EqProcessor::new(DF_SAMPLE_RATE as f64);
        eq.apply_preset(&initial_config.eq_preset, true);
        let limiter = LookaheadLimiter::new(DF_SAMPLE_RATE, 1, -0.6);

        let active_name = denoiser.kind().as_str().to_string();

        Self {
            denoiser,
            fallback_note: fallback_note.clone(),
            silero,
            eq,
            limiter,
            config: initial_config,
            in_fifo: Vec::with_capacity(DF_FRAME_LEN * 4),
            out_fifo: Vec::with_capacity(DF_FRAME_LEN * 4),
            df_in: vec![0.0; DF_FRAME_LEN],
            df_out: vec![0.0; DF_FRAME_LEN],
            gate_gain: 1.0,
            gate_hold_frames: 0,
            gate_is_open: false,
            comp_env_db: -60.0,
            last_telemetry: MicTelemetry {
                input_rms_db: -96.0,
                output_rms_db: -96.0,
                lsnr_db: -15.0,
                voice_prob: 0.0,
                gate_open: false,
                active_engine: active_name,
                fallback_note,
            },
        }
    }

    pub fn has_ai_model(&self) -> bool {
        !matches!(self.denoiser, ActiveDenoiser::None)
    }

    pub fn telemetry(&self) -> MicTelemetry {
        self.last_telemetry.clone()
    }

    pub fn update_config(&mut self, cfg: MicDspConfig) {
        let wanted = cfg.effective_engine();
        let need_engine_swap = wanted != self.config.effective_engine()
            || (wanted == DenoiserEngineKind::NvidiaMaxine
                && (cfg.nvidia_mode != self.config.nvidia_mode
                    || cfg.nvidia_dll_path != self.config.nvidia_dll_path));

        if need_engine_swap {
            // Drop old engine FIRST so GPU VRAM / RAM is freed before loading the new one
            self.denoiser = ActiveDenoiser::None;
            let (new_den, note) = instantiate_denoiser(&cfg);
            self.denoiser = new_den;
            self.fallback_note = note;
        } else {
            // Update parameters in-place without reloading weights
            match &mut self.denoiser {
                ActiveDenoiser::DeepFilterNet3(df) => {
                    df.set_atten_lim(strength_to_atten_db(cfg.ai_strength));
                    df.set_pf_beta(cfg.post_filter_beta.clamp(0.0, 0.05));
                }
                ActiveDenoiser::NvidiaMaxine(nv) => {
                    nv.set_strength(cfg.ai_strength);
                }
                _ => {}
            }
        }

        let want_silero = cfg.gate_enabled && cfg.silero_vad_enabled;
        if want_silero && self.silero.is_none() {
            self.silero = SileroVad::try_new().ok();
        } else if !want_silero {
            self.silero = None;
        }

        self.eq.apply_preset(&cfg.eq_preset, true);
        self.config = cfg;
    }

    /// Push 48 kHz mono samples and pop processed 48 kHz mono samples ready for output.
    pub fn process_mono_48k(&mut self, input: &[f32], output: &mut Vec<f32>) {
        self.in_fifo
            .extend(input.iter().map(|&s| if s.is_finite() { s } else { 0.0 }));

        while self.in_fifo.len() >= DF_FRAME_LEN {
            self.df_in.copy_from_slice(&self.in_fifo[..DF_FRAME_LEN]);
            self.in_fifo.drain(..DF_FRAME_LEN);
            self.process_one_frame();
            self.out_fifo.extend_from_slice(&self.df_out);
        }

        output.clear();
        output.append(&mut self.out_fifo);
    }

    fn process_one_frame(&mut self) {
        let in_rms_db = rms_dbfs(&self.df_in);
        let active_name = self.denoiser.kind().as_str().to_string();

        if self.config.muted {
            self.df_out.fill(0.0);
            self.last_telemetry = MicTelemetry {
                input_rms_db: in_rms_db,
                output_rms_db: -96.0,
                lsnr_db: -20.0,
                voice_prob: 0.0,
                gate_open: false,
                active_engine: active_name,
                fallback_note: self.fallback_note.clone(),
            };
            return;
        }

        if self.config.bypass_all {
            let vol = self.config.volume;
            for (o, &i) in self.df_out.iter_mut().zip(self.df_in.iter()) {
                *o = i * vol;
            }
            self.limiter.process_interleaved(&mut self.df_out);
            let out_rms_db = rms_dbfs(&self.df_out);
            self.last_telemetry = MicTelemetry {
                input_rms_db: in_rms_db,
                output_rms_db: out_rms_db,
                lsnr_db: 0.0,
                voice_prob: 1.0,
                gate_open: true,
                active_engine: "bypass".to_string(),
                fallback_note: self.fallback_note.clone(),
            };
            return;
        }

        for s in self.df_in.iter_mut() {
            *s = s.clamp(-0.999, 0.999);
        }

        // Stage 0: Optional Silero VAD v5 neural speech detector (only needed when Noise Gate is ON)
        let mut silero_prob = None;
        if self.config.gate_enabled && self.config.silero_vad_enabled {
            if let Some(vad) = self.silero.as_mut() {
                silero_prob = Some(vad.update_48k(&self.df_in));
            }
        }

        // Stage 1: Selected AI Denoiser Engine (480 samples = 10 ms @ 48 kHz)
        let mut lsnr = 12.0_f32;
        let mut rnnoise_prob = None;
        let strength = self.config.ai_strength.clamp(0.0, 1.0);

        match &mut self.denoiser {
            ActiveDenoiser::None => {
                self.df_out.copy_from_slice(&self.df_in);
            }
            ActiveDenoiser::Rnnoise(rnn) => {
                let p = rnn.process_frame(&self.df_in, &mut self.df_out, strength);
                rnnoise_prob = Some(p);
                lsnr = (p * 30.0) - 10.0;
            }
            ActiveDenoiser::DeepFilterNet3(df) => {
                let noisy = ArrayView2::from_shape((1, DF_FRAME_LEN), &self.df_in[..]);
                let enhanced = ArrayViewMut2::from_shape((1, DF_FRAME_LEN), &mut self.df_out[..]);
                if let (Ok(noisy), Ok(enhanced)) = (noisy, enhanced) {
                    match df.process(noisy, enhanced) {
                        Ok(snr) if self.df_out.iter().all(|s| s.is_finite()) => {
                            lsnr = snr;
                        }
                        _ => {
                            self.df_out.copy_from_slice(&self.df_in);
                        }
                    }
                } else {
                    self.df_out.copy_from_slice(&self.df_in);
                }
            }
            ActiveDenoiser::DpdfNet(dpdf) => {
                if !dpdf.process_frame(&self.df_in, &mut self.df_out, strength) {
                    self.df_out.copy_from_slice(&self.df_in);
                }
            }
            ActiveDenoiser::NvidiaMaxine(nv) => {
                if !nv.process_frame(&self.df_in, &mut self.df_out) {
                    self.df_out.copy_from_slice(&self.df_in);
                }
            }
        }

        // Unified voice confidence (`0.0 .. 1.0`) for UI & Gate
        let voice_prob = silero_prob
            .or(rnnoise_prob)
            .unwrap_or_else(|| ((lsnr + 10.0) / 30.0).clamp(0.0, 1.0));

        // Stage 2: Smart Near-Field Noise Gate (combines Silero VAD neural check + dB threshold)
        let denoised_rms_db = rms_dbfs(&self.df_out);
        if self.config.gate_enabled {
            let open_thresh = self.config.gate_threshold_db;
            let close_thresh = open_thresh - 6.0;

            let voice_verified = if silero_prob.is_some() {
                voice_prob >= self.config.vad_sensitivity.clamp(0.10, 0.90)
            } else {
                lsnr > -5.0
            };

            let triggers_open = denoised_rms_db >= open_thresh && voice_verified;
            let keeps_open = self.gate_is_open && denoised_rms_db >= close_thresh;

            if triggers_open || keeps_open {
                self.gate_is_open = true;
                self.gate_hold_frames = 35; // 350 ms hold
            } else if self.gate_hold_frames > 0 {
                self.gate_hold_frames -= 1;
                if self.gate_hold_frames == 0 {
                    self.gate_is_open = false;
                }
            } else {
                self.gate_is_open = false;
            }

            let target_gain = if self.gate_is_open { 1.0_f32 } else { 0.004_f32 };
            let start_gain = self.gate_gain;
            self.gate_gain = if target_gain > start_gain {
                start_gain + (target_gain - start_gain) * 0.85
            } else {
                start_gain + (target_gain - start_gain) * 0.16
            };

            let inv_len = 1.0 / (DF_FRAME_LEN as f32);
            for (idx, s) in self.df_out.iter_mut().enumerate() {
                let g = start_gain + (self.gate_gain - start_gain) * ((idx + 1) as f32) * inv_len;
                *s *= g;
            }
        } else {
            self.gate_is_open = true;
            self.gate_gain = 1.0;
        }

        // Stage 3: 10-Band Parametric Voice EQ
        self.eq.process_interleaved(&mut self.df_out, 1);

        // Stage 4: Optional Broadcast Voice Compressor
        if self.config.compressor_enabled {
            self.apply_compressor();
        }

        // Stage 5: Volume & Distortion-Free 1.5 ms Lookahead Peak Limiter
        let vol = self.config.volume;
        if (vol - 1.0).abs() > 1e-4 {
            for s in self.df_out.iter_mut() {
                *s *= vol;
            }
        }
        self.limiter.process_interleaved(&mut self.df_out);

        let out_rms_db = rms_dbfs(&self.df_out);
        self.last_telemetry = MicTelemetry {
            input_rms_db: in_rms_db,
            output_rms_db: out_rms_db,
            lsnr_db: lsnr,
            voice_prob,
            gate_open: self.gate_is_open,
            active_engine: active_name,
            fallback_note: self.fallback_note.clone(),
        };
    }

    fn apply_compressor(&mut self) {
        let attack = 1.0 - (-1.0_f32 / (0.008 * (DF_SAMPLE_RATE as f32))).exp();
        let release = 1.0 - (-1.0_f32 / (0.160 * (DF_SAMPLE_RATE as f32))).exp();
        let thresh_db = -20.0_f32;
        let ratio = 2.5_f32;
        let makeup_db = 2.0_f32;

        for s in self.df_out.iter_mut() {
            let level_db = 20.0 * s.abs().max(1e-5).log10();
            let coeff = if level_db > self.comp_env_db {
                attack
            } else {
                release
            };
            self.comp_env_db += coeff * (level_db - self.comp_env_db);

            let gain_db = if self.comp_env_db > thresh_db {
                let over = self.comp_env_db - thresh_db;
                makeup_db - over * (1.0 - 1.0 / ratio)
            } else if self.comp_env_db < -50.0 {
                0.0
            } else {
                makeup_db * ((self.comp_env_db + 50.0) / (-20.0 + 50.0)).clamp(0.0, 1.0)
            };

            *s *= 10.0_f32.powf(gain_db / 20.0);
        }
    }
}

fn strength_to_atten_db(strength: f32) -> f32 {
    let s = strength.clamp(0.0, 1.0);
    if s >= 0.99 {
        100.0
    } else if s <= 0.01 {
        0.0
    } else {
        10.0 + 62.0 * s.powf(1.5)
    }
}

fn rms_dbfs(buf: &[f32]) -> f32 {
    if buf.is_empty() {
        return -96.0;
    }
    let sum_sq: f32 = buf.iter().map(|&x| x * x).sum();
    let rms = (sum_sq / (buf.len() as f32)).sqrt();
    if rms < 1e-5 {
        -96.0
    } else {
        20.0 * rms.log10()
    }
}
