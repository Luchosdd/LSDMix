//! Pre-rolled adaptive clock-drift ring buffer with Hermite cubic interpolation.
//!
//! Eliminates micro-underrun clicks/interference via:
//!   1. Pre-roll buffering (`buffering` state): waits until `prefill_frames` (~22 ms) accumulate
//!      before starting playback, then fades in smoothly over 128 frames (~2.6 ms).
//!   2. Self-contained queue target steering: PI controller keeps `available_source_frames()`
//!      centered on `prefill_frames`, independent of downstream WASAPI endpoint buffer size.
//!   3. Zero-discontinuity underrun fallback: if an extreme OS stall ever starves the queue,
//!      smoothly decays the last output frame to zero instead of inserting abrupt zero steps.

const MAX_DRIFT_RATIO: f64 = 0.005; // +-0.5% clock drift ceiling
const STEER_PER_SECOND: f64 = 0.04;
const SETTLE_PER_SECOND: f64 = 0.0015;
const SMOOTHING_SECONDS: f64 = 0.6;
const FADE_IN_FRAMES: usize = 128;

pub struct DriftQueue {
    samples: Vec<f32>,
    capacity_frames: usize,
    channels: usize,
    source_rate: f64,
    base_ratio: f64,
    prefill_frames: f64,
    head: usize,
    size: usize,
    position: f64,
    speed_offset: f64,
    smoothed_frames: f64,
    integral: f64,
    steered: bool,
    buffering: bool,
    fade_in_pos: usize,
    last_out: [f32; 2],
}

impl DriftQueue {
    pub fn new(
        capacity_frames: usize,
        channels: usize,
        source_rate: f64,
        target_rate: f64,
        prefill_frames: f64,
    ) -> Self {
        let base_ratio = if source_rate > 0.0 && target_rate > 0.0 {
            source_rate / target_rate
        } else {
            1.0
        };
        Self {
            samples: vec![0.0; capacity_frames * channels],
            capacity_frames,
            channels,
            source_rate: source_rate.max(8000.0),
            base_ratio,
            prefill_frames: prefill_frames.max(480.0),
            head: 0,
            size: 0,
            position: 0.0,
            speed_offset: 0.0,
            smoothed_frames: prefill_frames,
            integral: 0.0,
            steered: false,
            buffering: true,
            fade_in_pos: 0,
            last_out: [0.0; 2],
        }
    }

    #[allow(dead_code)]
    pub fn set_rates(&mut self, source_rate: f64, target_rate: f64) {
        if source_rate > 0.0 && target_rate > 0.0 {
            self.source_rate = source_rate;
            self.base_ratio = source_rate / target_rate;
        }
    }

    #[inline]
    pub fn available_source_frames(&self) -> f64 {
        ((self.size as f64) - self.position).max(0.0)
    }

    #[inline]
    pub fn effective_speed(&self) -> f64 {
        self.base_ratio * (1.0 + self.speed_offset)
    }

    pub fn is_buffering(&self) -> bool {
        self.buffering
    }

    /// Push interleaved frames into the ring buffer, adapting mono/stereo automatically.
    pub fn push(&mut self, data: &[f32], frames: usize, source_channels: usize) {
        if source_channels == 0 || frames == 0 {
            return;
        }
        for frame in 0..frames {
            if self.size == self.capacity_frames {
                self.discard(1);
            }
            let write_idx = ((self.head + self.size) % self.capacity_frames) * self.channels;
            let src_base = frame * source_channels;
            for ch in 0..self.channels {
                let sample = if ch < source_channels {
                    data.get(src_base + ch).copied().unwrap_or(0.0)
                } else if source_channels == 1 {
                    data.get(src_base).copied().unwrap_or(0.0)
                } else {
                    0.0
                };
                self.samples[write_idx + ch] = if sample.is_finite() { sample } else { 0.0 };
            }
            self.size += 1;
        }

        if self.buffering && self.available_source_frames() >= self.prefill_frames {
            self.buffering = false;
            self.fade_in_pos = 0;
            self.steered = false;
        }
    }

    /// Steer playback rate so `available_source_frames()` stays centered on `prefill_frames`.
    pub fn steer_internal(&mut self, elapsed_secs: f64) {
        if self.buffering {
            return;
        }
        let avail = self.available_source_frames();
        if !self.steered {
            self.smoothed_frames = avail;
            self.steered = true;
        }
        let alpha = (elapsed_secs / SMOOTHING_SECONDS).clamp(0.0, 1.0);
        self.smoothed_frames += (avail - self.smoothed_frames) * alpha;

        let error_secs = (self.smoothed_frames - self.prefill_frames) / self.source_rate;
        self.integral = (self.integral + error_secs * SETTLE_PER_SECOND * elapsed_secs)
            .clamp(-MAX_DRIFT_RATIO, MAX_DRIFT_RATIO);
        self.speed_offset = (error_secs * STEER_PER_SECOND + self.integral)
            .clamp(-MAX_DRIFT_RATIO, MAX_DRIFT_RATIO);
    }

    /// Drop excess queued audio if latency grew way beyond target, resetting steering.
    pub fn drop_excess(&mut self, max_allowed_frames: f64) {
        let avail = self.available_source_frames();
        if avail > max_allowed_frames {
            let to_drop = (avail - self.prefill_frames).max(0.0);
            self.position += to_drop;
            self.release_consumed();
            self.steered = false;
        }
    }

    /// Called when source stream becomes idle (no loopback packets).
    pub fn hold(&mut self) {
        let avail = self.available_source_frames();
        self.position += avail;
        self.release_consumed();
        self.speed_offset = self.integral;
        self.buffering = true;
        self.steered = false;
        self.last_out = [0.0; 2];
    }

    /// Fill `out_frames` into `out` cleanly with zero clicks/dropouts.
    /// Always writes `out_frames` frames (either interpolated audio or smooth fade-to-silence).
    pub fn pop_into(
        &mut self,
        out: &mut [f32],
        out_frames: usize,
        from_gain: f32,
        to_gain: f32,
    ) -> usize {
        if out_frames == 0 {
            return 0;
        }

        if self.buffering {
            if self.available_source_frames() < self.prefill_frames {
                // Decay any residual DC/tail smoothly while waiting for pre-roll cushion
                if self.last_out[0].abs() > 1e-6 || self.last_out[1].abs() > 1e-6 {
                    for f in 0..out_frames {
                        let base = f * self.channels;
                        for ch in 0..self.channels.min(2) {
                            self.last_out[ch] *= 0.92;
                            out[base + ch] = self.last_out[ch];
                        }
                    }
                    return out_frames;
                }
                out[..out_frames * self.channels].fill(0.0);
                return 0;
            }
            self.buffering = false;
            self.fade_in_pos = 0;
            self.steered = false;
        }

        let step = self.effective_speed();
        if from_gain <= 1e-6 && to_gain <= 1e-6 {
            // Fast-path for steady-state muted bus: advance position without Hermite cubic math
            let advance = step * (out_frames as f64);
            let avail = self.available_source_frames();
            if advance + 3.0 >= avail {
                self.hold();
            } else {
                self.position += advance;
                self.release_consumed();
                self.last_out = [0.0; 2];
            }
            return 0;
        }
        let inv_frames = 1.0 / (out_frames as f32);
        let mut written = 0;

        while written < out_frames {
            let idx = self.position as usize;
            if idx + 3 >= self.size {
                // Starved mid-block: re-enter pre-roll buffering and decay tail smoothly (no click!)
                self.buffering = true;
                self.steered = false;
                for f in written..out_frames {
                    let base = f * self.channels;
                    for ch in 0..self.channels.min(2) {
                        self.last_out[ch] *= 0.92;
                        out[base + ch] = self.last_out[ch];
                    }
                }
                self.release_consumed();
                return out_frames;
            }

            let t = (self.position - (idx as f64)) as f32;
            let mut gain = from_gain + (to_gain - from_gain) * ((written + 1) as f32) * inv_frames;
            if self.fade_in_pos < FADE_IN_FRAMES {
                gain *= (self.fade_in_pos as f32) / (FADE_IN_FRAMES as f32);
                self.fade_in_pos += 1;
            }

            let out_base = written * self.channels;
            let i0 = idx.saturating_sub(1);

            for ch in 0..self.channels {
                let y0 = self.at(i0, ch);
                let y1 = self.at(idx, ch);
                let y2 = self.at(idx + 1, ch);
                let y3 = self.at(idx + 2, ch);
                let sample = hermite4(y0, y1, y2, y3, t) * gain;
                out[out_base + ch] = sample;
                if ch < 2 {
                    self.last_out[ch] = sample;
                }
            }
            self.position += step;
            written += 1;
        }

        self.release_consumed();
        written
    }

    #[inline]
    fn at(&self, index: usize, ch: usize) -> f32 {
        let phys = ((self.head + index) % self.capacity_frames) * self.channels + ch;
        self.samples[phys]
    }

    fn release_consumed(&mut self) {
        let used = self.position as usize;
        if used > 1 {
            let to_discard = (used - 1).min(self.size);
            self.discard(to_discard);
        }
    }

    fn discard(&mut self, frames: usize) {
        self.head = (self.head + frames) % self.capacity_frames;
        self.size = self.size.saturating_sub(frames);
        self.position = (self.position - (frames as f64)).max(0.0);
    }
}

#[inline]
fn hermite4(y0: f32, y1: f32, y2: f32, y3: f32, t: f32) -> f32 {
    let c1 = 0.5 * (y2 - y0);
    let c2 = y0 - 2.5 * y1 + 2.0 * y2 - 0.5 * y3;
    let c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
    ((c3 * t + c2) * t + c1) * t + y1
}
