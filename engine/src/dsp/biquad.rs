//! 10-band RBJ Audio EQ Cookbook parametric equalizer, Sonar enhancement filters,
//! and distortion-free Lookahead Peak Limiter.
//!
//! Filter formulas match SteelSeries Sonar and Robert Bristow-Johnson's Audio EQ Cookbook:
//!   - 10 parametric bands: peaking, low_shelf, high_shelf, low_pass, high_pass, notch
//!   - Bass Boost:    LowShelf  @ 120 Hz,  Q = 0.7071
//!   - Voice Clarity: Peaking   @ 2500 Hz, Q = 0.9000
//!   - Treble Boost:  HighShelf @ 6000 Hz, Q = 0.7071

use serde::{Deserialize, Serialize};
use std::f64::consts::PI;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum FilterType {
    Peaking,
    LowShelf,
    HighShelf,
    LowPass,
    HighPass,
    Notch,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BandConfig {
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(rename = "type")]
    pub filter_type: FilterType,
    pub frequency_hz: f32,
    #[serde(default)]
    pub gain_db: f32,
    #[serde(default = "default_q")]
    pub q: f32,
}

fn default_true() -> bool {
    true
}

fn default_q() -> f32 {
    0.7071
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct AudioEnhancements {
    #[serde(default)]
    pub bass_boost_db: f32,
    #[serde(default)]
    pub treble_boost_db: f32,
    #[serde(default)]
    pub voice_clarity: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EqPresetConfig {
    #[serde(default)]
    pub name: String,
    #[serde(default = "default_true")]
    pub global_enabled: bool,
    #[serde(default = "default_true")]
    pub eq_enabled: bool,
    #[serde(default)]
    pub preamp_db: f32,
    #[serde(default)]
    pub bands: Vec<BandConfig>,
    #[serde(default)]
    pub audio_enhancements: AudioEnhancements,
}

impl Default for EqPresetConfig {
    fn default() -> Self {
        Self {
            name: "Flat".to_string(),
            global_enabled: true,
            eq_enabled: true,
            preamp_db: 0.0,
            bands: Vec::new(),
            audio_enhancements: AudioEnhancements::default(),
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct BiquadCoeffs {
    pub b0: f64,
    pub b1: f64,
    pub b2: f64,
    pub a1: f64,
    pub a2: f64,
}

impl Default for BiquadCoeffs {
    fn default() -> Self {
        Self {
            b0: 1.0,
            b1: 0.0,
            b2: 0.0,
            a1: 0.0,
            a2: 0.0,
        }
    }
}

impl BiquadCoeffs {
    pub fn from_band(band: &BandConfig, sample_rate: f64) -> Self {
        if !band.enabled || sample_rate <= 0.0 {
            return Self::default();
        }
        let is_unity_gain = matches!(
            band.filter_type,
            FilterType::Peaking | FilterType::LowShelf | FilterType::HighShelf
        ) && (band.gain_db as f64).abs() < 1e-4;
        if is_unity_gain {
            return Self::default();
        }

        let freq = (band.frequency_hz as f64).clamp(15.0, sample_rate * 0.45);
        let gain_db = (band.gain_db as f64).clamp(-24.0, 24.0);
        let q = (band.q as f64).clamp(0.1, 18.0);

        let a = 10.0_f64.powf(gain_db / 40.0);
        let w0 = 2.0 * PI * freq / sample_rate;
        let cos_w = w0.cos();
        let sin_w = w0.sin();
        let alpha = sin_w / (2.0 * q);
        let root_a = a.sqrt();

        let (b0, b1, b2, a0, a1, a2) = match band.filter_type {
            FilterType::Peaking => (
                1.0 + alpha * a,
                -2.0 * cos_w,
                1.0 - alpha * a,
                1.0 + alpha / a,
                -2.0 * cos_w,
                1.0 - alpha / a,
            ),
            FilterType::LowShelf => (
                a * ((a + 1.0) - (a - 1.0) * cos_w + 2.0 * root_a * alpha),
                2.0 * a * ((a - 1.0) - (a + 1.0) * cos_w),
                a * ((a + 1.0) - (a - 1.0) * cos_w - 2.0 * root_a * alpha),
                (a + 1.0) + (a - 1.0) * cos_w + 2.0 * root_a * alpha,
                -2.0 * ((a - 1.0) + (a + 1.0) * cos_w),
                (a + 1.0) + (a - 1.0) * cos_w - 2.0 * root_a * alpha,
            ),
            FilterType::HighShelf => (
                a * ((a + 1.0) + (a - 1.0) * cos_w + 2.0 * root_a * alpha),
                -2.0 * a * ((a - 1.0) + (a + 1.0) * cos_w),
                a * ((a + 1.0) + (a - 1.0) * cos_w - 2.0 * root_a * alpha),
                (a + 1.0) - (a - 1.0) * cos_w + 2.0 * root_a * alpha,
                2.0 * ((a - 1.0) - (a + 1.0) * cos_w),
                (a + 1.0) - (a - 1.0) * cos_w - 2.0 * root_a * alpha,
            ),
            FilterType::LowPass => (
                (1.0 - cos_w) * 0.5,
                1.0 - cos_w,
                (1.0 - cos_w) * 0.5,
                1.0 + alpha,
                -2.0 * cos_w,
                1.0 - alpha,
            ),
            FilterType::HighPass => (
                (1.0 + cos_w) * 0.5,
                -(1.0 + cos_w),
                (1.0 + cos_w) * 0.5,
                1.0 + alpha,
                -2.0 * cos_w,
                1.0 - alpha,
            ),
            FilterType::Notch => (
                1.0,
                -2.0 * cos_w,
                1.0,
                1.0 + alpha,
                -2.0 * cos_w,
                1.0 - alpha,
            ),
        };

        Self {
            b0: b0 / a0,
            b1: b1 / a0,
            b2: b2 / a0,
            a1: a1 / a0,
            a2: a2 / a0,
        }
    }

    /// Magnitude response in dB at `freq_hz`.
    pub fn magnitude_db(&self, freq_hz: f64, sample_rate: f64) -> f64 {
        let w = 2.0 * PI * freq_hz / sample_rate;
        let cos1 = w.cos();
        let sin1 = w.sin();
        let cos2 = (2.0 * w).cos();
        let sin2 = (2.0 * w).sin();

        let num_re = self.b0 + self.b1 * cos1 + self.b2 * cos2;
        let num_im = -self.b1 * sin1 - self.b2 * sin2;
        let den_re = 1.0 + self.a1 * cos1 + self.a2 * cos2;
        let den_im = -self.a1 * sin1 - self.a2 * sin2;

        let num = (num_re * num_re + num_im * num_im).sqrt().max(1e-12);
        let den = (den_re * den_re + den_im * den_im).sqrt().max(1e-12);
        20.0 * (num / den).log10()
    }
}

#[derive(Debug, Clone, Copy, Default)]
struct BiquadState {
    z1: f64,
    z2: f64,
}

impl BiquadState {
    #[inline]
    fn process(&mut self, x: f64, c: &BiquadCoeffs) -> f64 {
        let y = c.b0 * x + self.z1;
        self.z1 = c.b1 * x - c.a1 * y + self.z2;
        self.z2 = c.b2 * x - c.a2 * y;
        y
    }
}

const MAX_STAGES: usize = 13;
const MAX_CHANNELS: usize = 2;

/// Multi-stage float64 parametric EQ processor (leaves headroom intact without waveshaping).
pub struct EqProcessor {
    sample_rate: f64,
    enabled: bool,
    preamp_linear: f64,
    peak_response_db: f64,
    active_stages: usize,
    coeffs: [BiquadCoeffs; MAX_STAGES],
    states: [[BiquadState; MAX_STAGES]; MAX_CHANNELS],
}

impl EqProcessor {
    pub fn new(sample_rate: f64) -> Self {
        Self {
            sample_rate,
            enabled: false,
            preamp_linear: 1.0,
            peak_response_db: 0.0,
            active_stages: 0,
            coeffs: [BiquadCoeffs::default(); MAX_STAGES],
            states: [[BiquadState::default(); MAX_STAGES]; MAX_CHANNELS],
        }
    }

    #[allow(dead_code)]
    pub fn peak_response_db(&self) -> f64 {
        self.peak_response_db
    }

    pub fn apply_preset(&mut self, preset: &EqPresetConfig, auto_headroom_protection: bool) {
        if !preset.global_enabled {
            self.enabled = false;
            self.peak_response_db = 0.0;
            return;
        }

        let mut stages = Vec::with_capacity(MAX_STAGES);
        if preset.eq_enabled {
            for band in preset.bands.iter().take(10) {
                if band.enabled {
                    let c = BiquadCoeffs::from_band(band, self.sample_rate);
                    if (c.b0 - 1.0).abs() > 1e-7
                        || c.b1.abs() > 1e-7
                        || c.b2.abs() > 1e-7
                        || c.a1.abs() > 1e-7
                        || c.a2.abs() > 1e-7
                    {
                        stages.push(c);
                    }
                }
            }
        }

        let enh = &preset.audio_enhancements;
        if enh.bass_boost_db.abs() > 1e-3 {
            stages.push(BiquadCoeffs::from_band(
                &BandConfig {
                    enabled: true,
                    filter_type: FilterType::LowShelf,
                    frequency_hz: 120.0,
                    gain_db: enh.bass_boost_db,
                    q: 0.7071,
                },
                self.sample_rate,
            ));
        }
        if enh.voice_clarity.abs() > 1e-3 {
            stages.push(BiquadCoeffs::from_band(
                &BandConfig {
                    enabled: true,
                    filter_type: FilterType::Peaking,
                    frequency_hz: 2500.0,
                    gain_db: enh.voice_clarity,
                    q: 0.9,
                },
                self.sample_rate,
            ));
        }
        if enh.treble_boost_db.abs() > 1e-3 {
            stages.push(BiquadCoeffs::from_band(
                &BandConfig {
                    enabled: true,
                    filter_type: FilterType::HighShelf,
                    frequency_hz: 6000.0,
                    gain_db: enh.treble_boost_db,
                    q: 0.7071,
                },
                self.sample_rate,
            ));
        }

        self.active_stages = stages.len();
        for (i, c) in stages.into_iter().enumerate() {
            self.coeffs[i] = c;
        }

        // Measure peak frequency response across 64 log-spaced frequencies (25 Hz .. 18 kHz)
        let mut max_db = 0.0_f64;
        for step in 0..64 {
            let ratio = (step as f64) / 63.0;
            let f = 25.0 * (18000.0_f64 / 25.0).powf(ratio);
            let mut resp = preset.preamp_db as f64;
            for s in 0..self.active_stages {
                resp += self.coeffs[s].magnitude_db(f, self.sample_rate);
            }
            if resp > max_db {
                max_db = resp;
            }
        }
        self.peak_response_db = max_db;

        // When auto_headroom_protection is enabled (e.g. close-talk microphone with +7 dB bass boost),
        // attenuate excessive stacking above +3.5 dB so loud speech never clips or pumps.
        let headroom_trim_db = if auto_headroom_protection && max_db > 3.5 {
            -(max_db - 3.5) * 0.65
        } else {
            0.0
        };

        let total_preamp_db = (preset.preamp_db as f64) + headroom_trim_db;
        self.preamp_linear = 10.0_f64.powf(total_preamp_db / 20.0);
        self.enabled = self.active_stages > 0 || (self.preamp_linear - 1.0).abs() > 1e-5;
    }

    /// Process interleaved audio frames in-place without per-sample waveshaping distortion.
    pub fn process_interleaved(&mut self, samples: &mut [f32], channels: usize) {
        if !self.enabled || channels == 0 {
            return;
        }
        let ch_limit = channels.min(MAX_CHANNELS);
        for frame in samples.chunks_exact_mut(channels) {
            for ch in 0..ch_limit {
                let mut v = (frame[ch] as f64) * self.preamp_linear;
                if !v.is_finite() {
                    v = 0.0;
                }
                for s in 0..self.active_stages {
                    v = self.states[ch][s].process(v, &self.coeffs[s]);
                }
                frame[ch] = if v.is_finite() { v as f32 } else { 0.0 };
            }
        }
    }
}

/// Distortion-free 1.5 ms Lookahead Envelope Peak Limiter.
///
/// Unlike per-sample waveshapers (`tanh`), which distort bass & voice fundamentals ("petardeo"),
/// this limiter delays audio by 72 samples (1.5 ms @ 48 kHz) and smoothly ramps a linear gain
/// envelope down before a peak arrives, then releases smoothly over 90 ms.
pub struct LookaheadLimiter {
    channels: usize,
    lookahead_frames: usize,
    delay_buf: Vec<f32>,
    write_pos: usize,
    ceiling: f32,
    current_gain: f32,
    attack_step: f32,
    release_coeff: f32,
}

impl LookaheadLimiter {
    pub fn new(sample_rate: usize, channels: usize, ceiling_dbfs: f32) -> Self {
        let ch = channels.clamp(1, 2);
        let lookahead_frames = ((sample_rate as f32) * 0.0015).round() as usize; // 1.5 ms = 72 frames
        let lf = lookahead_frames.max(16);
        let ceiling = 10.0_f32.powf(ceiling_dbfs / 20.0).clamp(0.5, 0.99);
        let release_coeff = 1.0 - (-1.0_f32 / (0.090 * (sample_rate as f32))).exp();
        Self {
            channels: ch,
            lookahead_frames: lf,
            delay_buf: vec![0.0; lf * ch],
            write_pos: 0,
            ceiling,
            current_gain: 1.0,
            attack_step: 1.0 / (lf as f32),
            release_coeff,
        }
    }

    pub fn process_interleaved(&mut self, samples: &mut [f32]) {
        let ch = self.channels;
        for frame in samples.chunks_exact_mut(ch) {
            let mut peak = 0.0_f32;
            for s in frame.iter_mut() {
                if !s.is_finite() {
                    *s = 0.0;
                }
                peak = peak.max(s.abs());
            }

            let needed_gain = if peak > self.ceiling {
                self.ceiling / peak
            } else {
                1.0
            };

            if needed_gain < self.current_gain {
                // Ramp down fast enough to reach needed_gain within the lookahead window
                let delta = (self.current_gain - needed_gain) * (self.attack_step * 2.5).min(1.0);
                self.current_gain = (self.current_gain - delta).max(needed_gain);
            } else {
                self.current_gain += self.release_coeff * (1.0 - self.current_gain);
            }

            let base = self.write_pos * ch;
            for c in 0..ch {
                let delayed = self.delay_buf[base + c];
                self.delay_buf[base + c] = frame[c];
                // Hard safety clamp at +-0.995 only as an absolute numerical backstop
                frame[c] = (delayed * self.current_gain).clamp(-0.995, 0.995);
            }
            self.write_pos = (self.write_pos + 1) % self.lookahead_frames;
        }
    }
}
