//! Ultra-lightweight RNNoise 48 kHz denoiser (`nnnoiseless`, <0.5% CPU, 10 ms frame).

use nnnoiseless::DenoiseState;

pub const RNNOISE_FRAME_LEN: usize = 480; // 10 ms @ 48 kHz
const PCM16_SCALE: f32 = 32767.0;
const INV_PCM16_SCALE: f32 = 1.0 / 32767.0;

pub struct RnNoiseEngine {
    state: Box<DenoiseState<'static>>,
    scaled_in: [f32; RNNOISE_FRAME_LEN],
    scaled_out: [f32; RNNOISE_FRAME_LEN],
}

impl RnNoiseEngine {
    pub fn new() -> Self {
        Self {
            state: DenoiseState::new(),
            scaled_in: [0.0; RNNOISE_FRAME_LEN],
            scaled_out: [0.0; RNNOISE_FRAME_LEN],
        }
    }

    /// Processes one 480-sample 48 kHz mono frame in `-1.0..1.0`.
    /// Blends dry/wet by `strength` (`0.0..1.0`) and returns RNNoise's VAD voice probability (`0.0..1.0`).
    pub fn process_frame(&mut self, input: &[f32], output: &mut [f32], strength: f32) -> f32 {
        if input.len() < RNNOISE_FRAME_LEN || output.len() < RNNOISE_FRAME_LEN {
            return 0.0;
        }
        let wet = strength.clamp(0.0, 1.0);
        let dry = 1.0 - wet;

        for i in 0..RNNOISE_FRAME_LEN {
            let s = if input[i].is_finite() {
                input[i].clamp(-1.0, 1.0)
            } else {
                0.0
            };
            self.scaled_in[i] = s * PCM16_SCALE;
        }

        let vad_prob = self
            .state
            .process_frame(&mut self.scaled_out, &self.scaled_in);

        for i in 0..RNNOISE_FRAME_LEN {
            let clean = (self.scaled_out[i] * INV_PCM16_SCALE).clamp(-1.0, 1.0);
            output[i] = clean * wet + input[i] * dry;
        }
        vad_prob
    }
}
