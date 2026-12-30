//! Glitch-free Multi-bus WASAPI Event-Driven Audio Pipeline:
//!   - Native sample-rate matching on Master Output & Loopback Buses (avoids Windows draft SRC)
//!   - Pre-rolled `DriftQueue` (~22–25 ms internal cushion + PI clock-drift steering)
//!   - Decoupled Microphone Capture (`TIME_CRITICAL`) -> DeepFilterNet 3 DSP (`HIGHEST`) threads
//!   - Distortion-free 1.5 ms `LookaheadLimiter` on both Microphone and Master Output

use crate::dsp::biquad::{EqPresetConfig, EqProcessor, LookaheadLimiter};
use crate::dsp::drift_queue::DriftQueue;
use crate::dsp::mic_chain::{MicChain, MicDspConfig, MicTelemetry, DF_SAMPLE_RATE};
use crate::sessions::{get_endpoint_volume, set_endpoint_volume};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};
use wasapi::{
    initialize_mta, Direction, Device, DeviceEnumerator, SampleType, StreamMode, WaveFormat,
};
use windows::Win32::System::Threading::{
    GetCurrentThread, SetThreadPriority, THREAD_PRIORITY_HIGHEST, THREAD_PRIORITY_TIME_CRITICAL,
};

pub const DEFAULT_RATE: usize = 48000;
pub const STEREO_CHANNELS: usize = 2;

/// Internal pre-roll & steady-state cushion inside DriftQueue (independent of WASAPI buffer):
///   - Buses: 1080 frames (~22.5 ms @ 48 kHz) -> zero micro-underruns on music/games
///   - Mic/Sidetone: 1200 frames (~25.0 ms @ 48 kHz) -> absorbs 10 ms DeepFilterNet frame bursts
const BUS_PREFILL_FRAMES: f64 = 1080.0;
const MIC_PREFILL_FRAMES: f64 = 1200.0;
const MAX_QUEUE_FRAMES: f64 = 3600.0; // 75 ms cap before excess drop
const QUEUE_CAPACITY_FRAMES: usize = 14400; // 300 ms ring capacity

fn elevate_realtime_thread(time_critical: bool) {
    unsafe {
        let prio = if time_critical {
            THREAD_PRIORITY_TIME_CRITICAL
        } else {
            THREAD_PRIORITY_HIGHEST
        };
        let _ = SetThreadPriority(GetCurrentThread(), prio);
    }
}

fn query_native_rate(device: &Device) -> usize {
    if let Ok(client) = device.get_iaudioclient() {
        if let Ok(mix) = client.get_mixformat() {
            let sr = mix.get_samplespersec() as usize;
            if (16000..=192000).contains(&sr) {
                return sr;
            }
        }
    }
    if let Ok(fmt) = device.get_device_format() {
        let sr = fmt.get_samplespersec() as usize;
        if (16000..=192000).contains(&sr) {
            return sr;
        }
    }
    DEFAULT_RATE
}

#[derive(Debug, Clone, Serialize)]
pub struct AudioEndpointInfo {
    pub id: String,
    pub name: String,
    pub direction: String,
    pub is_default: bool,
    pub native_sample_rate: usize,
}

pub fn list_audio_endpoints() -> Result<Vec<AudioEndpointInfo>, String> {
    let _ = initialize_mta();
    let enumerator = DeviceEnumerator::new().map_err(|e| e.to_string())?;
    let mut out = Vec::new();

    for (dir, dir_label) in [
        (Direction::Render, "render"),
        (Direction::Capture, "capture"),
    ] {
        let default_id = enumerator
            .get_default_device(dir)
            .ok()
            .and_then(|d| d.get_id().ok())
            .unwrap_or_default();

        let coll = enumerator
            .get_device_collection(dir)
            .map_err(|e| e.to_string())?;
        let count = coll.get_nbr_devices().map_err(|e| e.to_string())?;
        for idx in 0..count {
            if let Ok(dev) = coll.get_device_at_index(idx) {
                let id = dev.get_id().unwrap_or_default();
                let name = dev.get_friendlyname().unwrap_or_else(|_| "Unknown".into());
                let is_default = !id.is_empty() && id == default_id;
                let native_sample_rate = query_native_rate(&dev);
                out.push(AudioEndpointInfo {
                    id,
                    name,
                    direction: dir_label.to_string(),
                    is_default,
                    native_sample_rate,
                });
            }
        }
    }
    Ok(out)
}

pub fn find_device(direction: Direction, query: &str) -> Result<Device, String> {
    let enumerator = DeviceEnumerator::new().map_err(|e| e.to_string())?;
    if query.is_empty() || query.eq_ignore_ascii_case("default") {
        return enumerator
            .get_default_device(direction)
            .map_err(|e| format!("Default {:?} device error: {}", direction, e));
    }

    let coll = enumerator
        .get_device_collection(direction)
        .map_err(|e| e.to_string())?;
    let count = coll.get_nbr_devices().map_err(|e| e.to_string())?;
    let q_lower = query.to_lowercase();

    for idx in 0..count {
        if let Ok(dev) = coll.get_device_at_index(idx) {
            let id = dev.get_id().unwrap_or_default();
            let name = dev.get_friendlyname().unwrap_or_default();
            if id.eq_ignore_ascii_case(query) || name.eq_ignore_ascii_case(query) {
                return Ok(dev);
            }
        }
    }
    for idx in 0..count {
        if let Ok(dev) = coll.get_device_at_index(idx) {
            let name = dev.get_friendlyname().unwrap_or_default();
            if name.to_lowercase().contains(&q_lower) {
                return Ok(dev);
            }
        }
    }

    Err(format!(
        "No {:?} audio device matching '{}'",
        direction, query
    ))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BusInitConfig {
    pub id: String,
    pub virtual_device: String,
    #[serde(default = "default_one")]
    pub volume: f32,
    #[serde(default)]
    pub muted: bool,
    #[serde(default)]
    pub preset: EqPresetConfig,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MicPipelineInitConfig {
    pub enabled: bool,
    pub source_device: String,
    #[serde(default)]
    pub virtual_mic_render_device: Option<String>,
    #[serde(default)]
    pub sidetone_enabled: bool,
    #[serde(default = "default_sidetone_vol")]
    pub sidetone_volume: f32,
    #[serde(default)]
    pub dsp: MicDspConfig,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EngineConfig {
    pub master_output_device: String,
    #[serde(default = "default_one")]
    pub master_volume: f32,
    #[serde(default)]
    pub master_muted: bool,
    #[serde(default)]
    pub chatmix_balance: f32,
    #[serde(default)]
    pub buses: Vec<BusInitConfig>,
    #[serde(default)]
    pub mic: Option<MicPipelineInitConfig>,
}

fn default_one() -> f32 {
    1.0
}
fn default_sidetone_vol() -> f32 {
    0.9
}

struct SharedBusBridge {
    queue: Mutex<DriftQueue>,
    eq_pending: Mutex<Option<EqPresetConfig>>,
    target_volume_bits: AtomicU32,
    muted: AtomicBool,
    rms_db_bits: AtomicU32,
    latency_ms_bits: AtomicU32,
    last_packet_ms: AtomicU32,
    source_rate: AtomicU32,
}

impl SharedBusBridge {
    fn new(volume: f32, muted: bool, source_rate: usize, target_rate: usize) -> Self {
        let prefill = BUS_PREFILL_FRAMES * ((source_rate as f64) / 48000.0);
        Self {
            queue: Mutex::new(DriftQueue::new(
                QUEUE_CAPACITY_FRAMES,
                STEREO_CHANNELS,
                source_rate as f64,
                target_rate as f64,
                prefill,
            )),
            eq_pending: Mutex::new(None),
            target_volume_bits: AtomicU32::new(volume.to_bits()),
            muted: AtomicBool::new(muted),
            rms_db_bits: AtomicU32::new((-96.0_f32).to_bits()),
            latency_ms_bits: AtomicU32::new(0.0_f32.to_bits()),
            last_packet_ms: AtomicU32::new(0),
            source_rate: AtomicU32::new(source_rate as u32),
        }
    }

    fn volume(&self) -> f32 {
        f32::from_bits(self.target_volume_bits.load(Ordering::Relaxed))
    }

    fn set_volume(&self, v: f32) {
        self.target_volume_bits
            .store(v.clamp(0.0, 2.0).to_bits(), Ordering::Relaxed);
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum MicTestPhase {
    Idle,
    Recording,
    Playing,
}

#[derive(Debug, Clone, Serialize)]
pub struct MicTestTelemetry {
    pub phase: MicTestPhase,
    pub progress: f32,
    pub elapsed_sec: f32,
    pub duration_sec: f32,
    pub has_recording: bool,
}

impl Default for MicTestTelemetry {
    fn default() -> Self {
        Self {
            phase: MicTestPhase::Idle,
            progress: 0.0,
            elapsed_sec: 0.0,
            duration_sec: 10.0,
            has_recording: false,
        }
    }
}

pub struct MicRecorderState {
    pub phase: MicTestPhase,
    pub samples: Vec<f32>,
    pub max_samples: usize,
    pub play_pos: f64,
}

impl Default for MicRecorderState {
    fn default() -> Self {
        Self {
            phase: MicTestPhase::Idle,
            samples: Vec::new(),
            max_samples: DF_SAMPLE_RATE * 10,
            play_pos: 0.0,
        }
    }
}

impl MicRecorderState {
    pub fn telemetry(&self) -> MicTestTelemetry {
        let sr = DF_SAMPLE_RATE as f32;
        match self.phase {
            MicTestPhase::Recording => {
                let dur = (self.max_samples as f32 / sr).max(0.1);
                let el = (self.samples.len() as f32 / sr).min(dur);
                MicTestTelemetry {
                    phase: MicTestPhase::Recording,
                    progress: (el / dur).clamp(0.0, 1.0),
                    elapsed_sec: el,
                    duration_sec: dur,
                    has_recording: !self.samples.is_empty(),
                }
            }
            MicTestPhase::Playing => {
                let dur = (self.samples.len() as f32 / sr).max(0.1);
                let el = (self.play_pos as f32 / sr).min(dur);
                MicTestTelemetry {
                    phase: MicTestPhase::Playing,
                    progress: (el / dur).clamp(0.0, 1.0),
                    elapsed_sec: el,
                    duration_sec: dur,
                    has_recording: !self.samples.is_empty(),
                }
            }
            MicTestPhase::Idle => {
                let dur = if self.samples.is_empty() {
                    10.0
                } else {
                    self.samples.len() as f32 / sr
                };
                MicTestTelemetry {
                    phase: MicTestPhase::Idle,
                    progress: 0.0,
                    elapsed_sec: 0.0,
                    duration_sec: dur,
                    has_recording: !self.samples.is_empty(),
                }
            }
        }
    }
}

pub struct SharedMicControl {
    pub pending_config: Mutex<Option<MicDspConfig>>,
    pub sidetone_enabled: AtomicBool,
    pub sidetone_vol_bits: AtomicU32,
    pub sidetone_queue: Mutex<DriftQueue>,
    pub telemetry: Mutex<MicTelemetry>,
    pub ai_loaded: AtomicBool,
    pub recorder: Mutex<MicRecorderState>,
}

#[derive(Debug, Clone, Serialize)]
pub struct BusTelemetrySnapshot {
    pub rms_db: f32,
    pub latency_ms: f32,
}

#[derive(Debug, Clone, Serialize)]
pub struct EngineTelemetry {
    pub master_rms_db: f32,
    pub master_volume: f32,
    pub master_muted: bool,
    pub mic: Option<MicTelemetry>,
    pub mic_ai_loaded: bool,
    pub mic_test: MicTestTelemetry,
    pub buses: HashMap<String, BusTelemetrySnapshot>,
}

pub struct RunningEngine {
    stop: Arc<AtomicBool>,
    master_device_query: String,
    master_vol_bits: Arc<AtomicU32>,
    master_muted: Arc<AtomicBool>,
    master_rms_db_bits: Arc<AtomicU32>,
    chatmix_bits: Arc<AtomicU32>,
    buses: HashMap<String, Arc<SharedBusBridge>>,
    mic_ctrl: Option<Arc<SharedMicControl>>,
    threads: Vec<JoinHandle<()>>,
}

impl RunningEngine {
    pub fn start(cfg: EngineConfig) -> Result<Self, String> {
        let _ = initialize_mta();
        let stop = Arc::new(AtomicBool::new(false));
        let (init_mvol, init_mmute) = get_endpoint_volume(&cfg.master_output_device)
            .unwrap_or((cfg.master_volume.clamp(0.0, 1.0), cfg.master_muted));
        let master_vol_bits = Arc::new(AtomicU32::new(init_mvol.to_bits()));
        let master_muted = Arc::new(AtomicBool::new(init_mmute));
        let master_rms_db_bits = Arc::new(AtomicU32::new((-96.0_f32).to_bits()));
        let chatmix_bits = Arc::new(AtomicU32::new(
            cfg.chatmix_balance.clamp(-1.0, 1.0).to_bits(),
        ));

        let master_dev = find_device(Direction::Render, &cfg.master_output_device)?;
        let master_rate = query_native_rate(&master_dev);

        let start_epoch = Instant::now();
        let mut buses_map = HashMap::new();
        let mut threads = Vec::new();

        // 1. Spawn WASAPI Loopback capture + independent EQ thread per virtual bus
        for bus_cfg in &cfg.buses {
            let bdev = find_device(Direction::Render, &bus_cfg.virtual_device)?;
            let bus_rate = query_native_rate(&bdev);
            let bridge = Arc::new(SharedBusBridge::new(
                bus_cfg.volume,
                bus_cfg.muted,
                bus_rate,
                master_rate,
            ));
            buses_map.insert(bus_cfg.id.clone(), Arc::clone(&bridge));

            let stop_c = Arc::clone(&stop);
            let dev_query = bus_cfg.virtual_device.clone();
            let init_preset = bus_cfg.preset.clone();
            let bus_id = bus_cfg.id.clone();

            threads.push(thread::spawn(move || {
                run_bus_loopback_worker(
                    bus_id,
                    dev_query,
                    init_preset,
                    bridge,
                    master_rate,
                    stop_c,
                    start_epoch,
                );
            }));
        }

        // 2. Spawn decoupled Microphone Capture + Neural DSP pipeline threads if enabled
        let mic_ctrl = if let Some(mic_cfg) = cfg.mic.clone().filter(|m| m.enabled) {
            let _ = find_device(Direction::Capture, &mic_cfg.source_device)?;
            if let Some(ref vmic) = mic_cfg.virtual_mic_render_device {
                if !vmic.is_empty() {
                    let _ = find_device(Direction::Render, vmic)?;
                }
            }

            let ctrl = Arc::new(SharedMicControl {
                pending_config: Mutex::new(None),
                sidetone_enabled: AtomicBool::new(mic_cfg.sidetone_enabled),
                sidetone_vol_bits: AtomicU32::new(mic_cfg.sidetone_volume.to_bits()),
                sidetone_queue: Mutex::new(DriftQueue::new(
                    QUEUE_CAPACITY_FRAMES,
                    STEREO_CHANNELS,
                    DF_SAMPLE_RATE as f64,
                    master_rate as f64,
                    MIC_PREFILL_FRAMES,
                )),
                telemetry: Mutex::new(MicTelemetry::default()),
                ai_loaded: AtomicBool::new(false),
                recorder: Mutex::new(MicRecorderState::default()),
            });

            let ctrl_c = Arc::clone(&ctrl);
            let stop_c = Arc::clone(&stop);
            threads.push(thread::spawn(move || {
                run_mic_pipeline(mic_cfg, ctrl_c, stop_c);
            }));
            Some(ctrl)
        } else {
            None
        };

        // 3. Spawn Master Headphone Mixer & Render thread at native device rate
        if !buses_map.is_empty() || mic_ctrl.is_some() {
            let stop_c = Arc::clone(&stop);
            let out_dev = cfg.master_output_device.clone();
            let buses_c = buses_map.clone();
            let mic_c = mic_ctrl.clone();
            let mvol_c = Arc::clone(&master_vol_bits);
            let mmute_c = Arc::clone(&master_muted);
            let mrms_c = Arc::clone(&master_rms_db_bits);
            let cmix_c = Arc::clone(&chatmix_bits);

            threads.push(thread::spawn(move || {
                run_master_render_worker(
                    out_dev,
                    buses_c,
                    mic_c,
                    mvol_c,
                    mmute_c,
                    mrms_c,
                    cmix_c,
                    stop_c,
                    start_epoch,
                );
            }));
        }

        Ok(Self {
            stop,
            master_device_query: cfg.master_output_device,
            master_vol_bits,
            master_muted,
            master_rms_db_bits,
            chatmix_bits,
            buses: buses_map,
            mic_ctrl,
            threads,
        })
    }

    pub fn set_bus_preset(&self, bus_id: &str, preset: EqPresetConfig) -> Result<(), String> {
        let bus = self
            .buses
            .get(bus_id)
            .ok_or_else(|| format!("Unknown bus '{}'", bus_id))?;
        if let Ok(mut slot) = bus.eq_pending.lock() {
            *slot = Some(preset);
        }
        Ok(())
    }

    pub fn set_bus_volume(
        &self,
        bus_id: &str,
        volume: f32,
        muted: Option<bool>,
    ) -> Result<(), String> {
        let bus = self
            .buses
            .get(bus_id)
            .ok_or_else(|| format!("Unknown bus '{}'", bus_id))?;
        bus.set_volume(volume);
        if let Some(m) = muted {
            bus.muted.store(m, Ordering::Relaxed);
        }
        Ok(())
    }

    pub fn set_master_volume(&self, volume: f32, muted: Option<bool>) -> (f32, bool) {
        let clamped = volume.clamp(0.0, 1.0);
        if let Ok((actual_v, actual_m)) =
            set_endpoint_volume(&self.master_device_query, clamped, muted)
        {
            self.master_vol_bits
                .store(actual_v.to_bits(), Ordering::Relaxed);
            self.master_muted.store(actual_m, Ordering::Relaxed);
            return (actual_v, actual_m);
        }
        self.master_vol_bits
            .store(clamped.to_bits(), Ordering::Relaxed);
        if let Some(m) = muted {
            self.master_muted.store(m, Ordering::Relaxed);
        }
        (clamped, self.master_muted.load(Ordering::Relaxed))
    }

    pub fn get_master_volume(&self) -> (f32, bool) {
        if let Ok((actual_v, actual_m)) = get_endpoint_volume(&self.master_device_query) {
            self.master_vol_bits
                .store(actual_v.to_bits(), Ordering::Relaxed);
            self.master_muted.store(actual_m, Ordering::Relaxed);
            return (actual_v, actual_m);
        }
        (
            f32::from_bits(self.master_vol_bits.load(Ordering::Relaxed)),
            self.master_muted.load(Ordering::Relaxed),
        )
    }

    pub fn set_chatmix(&self, balance: f32) {
        self.chatmix_bits
            .store(balance.clamp(-1.0, 1.0).to_bits(), Ordering::Relaxed);
    }

    pub fn set_mic_config(&self, cfg: MicDspConfig) -> Result<(), String> {
        let ctrl = self
            .mic_ctrl
            .as_ref()
            .ok_or_else(|| "Microphone pipeline is not enabled".to_string())?;
        if let Ok(mut slot) = ctrl.pending_config.lock() {
            *slot = Some(cfg);
        }
        Ok(())
    }

    pub fn set_sidetone(&self, enabled: bool, volume: Option<f32>) -> Result<(), String> {
        let ctrl = self
            .mic_ctrl
            .as_ref()
            .ok_or_else(|| "Microphone pipeline is not enabled".to_string())?;
        ctrl.sidetone_enabled.store(enabled, Ordering::Relaxed);
        if let Some(v) = volume {
            ctrl.sidetone_vol_bits
                .store(v.clamp(0.0, 2.0).to_bits(), Ordering::Relaxed);
        }
        if !enabled {
            if let Ok(mut q) = ctrl.sidetone_queue.lock() {
                q.hold();
            }
        }
        Ok(())
    }

    pub fn mic_test_action(&self, action: &str, duration_sec: Option<f32>) -> Result<(), String> {
        let ctrl = self
            .mic_ctrl
            .as_ref()
            .ok_or_else(|| "Microphone pipeline not active".to_string())?;
        let mut rec = ctrl
            .recorder
            .lock()
            .map_err(|_| "Recorder lock poisoned".to_string())?;
        match action {
            "record" => {
                let dur = duration_sec.unwrap_or(10.0).clamp(1.0, 15.0);
                let max_samples = (dur * (DF_SAMPLE_RATE as f32)).round() as usize;
                rec.samples.clear();
                rec.samples.reserve(max_samples);
                rec.max_samples = max_samples;
                rec.play_pos = 0.0;
                rec.phase = MicTestPhase::Recording;
            }
            "play" => {
                if rec.samples.is_empty() {
                    return Err("No recording available".to_string());
                }
                rec.play_pos = 0.0;
                rec.phase = MicTestPhase::Playing;
            }
            "stop" => match rec.phase {
                MicTestPhase::Recording => {
                    if rec.samples.len() >= (DF_SAMPLE_RATE / 10) {
                        rec.play_pos = 0.0;
                        rec.phase = MicTestPhase::Playing;
                    } else {
                        rec.phase = MicTestPhase::Idle;
                    }
                }
                MicTestPhase::Playing | MicTestPhase::Idle => {
                    rec.play_pos = 0.0;
                    rec.phase = MicTestPhase::Idle;
                }
            },
            "cancel" => {
                rec.samples.clear();
                rec.samples.shrink_to_fit();
                rec.play_pos = 0.0;
                rec.phase = MicTestPhase::Idle;
            }
            "release_idle" => {
                if rec.phase == MicTestPhase::Idle && !rec.samples.is_empty() {
                    rec.samples.clear();
                    rec.samples.shrink_to_fit();
                    rec.play_pos = 0.0;
                }
            }
            other => return Err(format!("Unknown mic_test action: {other}")),
        }
        Ok(())
    }

    pub fn snapshot_telemetry(&self) -> EngineTelemetry {
        let mut buses = HashMap::new();
        for (id, b) in &self.buses {
            buses.insert(
                id.clone(),
                BusTelemetrySnapshot {
                    rms_db: f32::from_bits(b.rms_db_bits.load(Ordering::Relaxed)),
                    latency_ms: f32::from_bits(b.latency_ms_bits.load(Ordering::Relaxed)),
                },
            );
        }
        let (mic, mic_ai_loaded, mic_test) = if let Some(ref ctrl) = self.mic_ctrl {
            let t = ctrl.telemetry.lock().ok().map(|g| g.clone());
            let mt = ctrl
                .recorder
                .lock()
                .ok()
                .map(|r| r.telemetry())
                .unwrap_or_default();
            (t, ctrl.ai_loaded.load(Ordering::Relaxed), mt)
        } else {
            (None, false, MicTestTelemetry::default())
        };
        let (master_volume, master_muted) = self.get_master_volume();
        let master_rms_db = if master_muted || master_volume <= 1e-4 {
            -96.0
        } else {
            f32::from_bits(self.master_rms_db_bits.load(Ordering::Relaxed))
        };
        EngineTelemetry {
            master_rms_db,
            master_volume,
            master_muted,
            mic,
            mic_ai_loaded,
            mic_test,
            buses,
        }
    }

    pub fn shutdown(mut self) {
        self.stop.store(true, Ordering::Relaxed);
        for h in self.threads.drain(..) {
            let _ = h.join();
        }
    }
}

impl Drop for RunningEngine {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

#[inline]
fn chatmix_gains(balance: f32) -> (f32, f32) {
    let b = balance.clamp(-1.0, 1.0);
    if b < 0.0 {
        (1.0, (1.0 + b).clamp(0.0, 1.0))
    } else if b > 0.0 {
        ((1.0 - b).clamp(0.0, 1.0), 1.0)
    } else {
        (1.0, 1.0)
    }
}

fn bytes_to_f32_vec(bytes: &[u8], out: &mut Vec<f32>) {
    out.clear();
    out.reserve(bytes.len() / 4);
    for chunk in bytes.chunks_exact(4) {
        let s = f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
        out.push(if s.is_finite() { s } else { 0.0 });
    }
}

#[inline]
fn f32_slice_as_le_bytes(samples: &[f32]) -> &[u8] {
    const _: () = assert!(cfg!(target_endian = "little"));
    // Safety: x86_64 Windows is strictly little-endian, f32 has no padding bits,
    // and the returned byte slice borrows `samples` with identical lifetime.
    unsafe {
        std::slice::from_raw_parts(
            samples.as_ptr() as *const u8,
            std::mem::size_of_val(samples),
        )
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ChatMixRole {
    None,
    Game,
    Chat,
}

struct MasterBusSlot {
    role: ChatMixRole,
    bridge: Arc<SharedBusBridge>,
    prev_gain: f32,
}

fn rms_dbfs_stereo(samples: &[f32]) -> f32 {
    if samples.is_empty() {
        return -96.0;
    }
    let sum_sq: f32 = samples.iter().map(|&x| x * x).sum();
    let rms = (sum_sq / (samples.len() as f32)).sqrt();
    if rms < 1e-5 {
        -96.0
    } else {
        20.0 * rms.log10()
    }
}

fn run_bus_loopback_worker(
    bus_id: String,
    device_query: String,
    initial_preset: EqPresetConfig,
    bridge: Arc<SharedBusBridge>,
    master_rate: usize,
    stop: Arc<AtomicBool>,
    epoch: Instant,
) {
    let _ = initialize_mta();
    elevate_realtime_thread(true);

    let mut current_preset = initial_preset;

    while !stop.load(Ordering::Relaxed) {
        let Ok(device) = find_device(Direction::Render, &device_query) else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let bus_rate = query_native_rate(&device);
        bridge.source_rate.store(bus_rate as u32, Ordering::Relaxed);
        if let Ok(mut q) = bridge.queue.lock() {
            q.set_rates(bus_rate as f64, master_rate as f64);
        }

        let mut eq = EqProcessor::new(bus_rate as f64);
        // Output buses keep exact Sonar EQ response without mic close-talk trim
        eq.apply_preset(&current_preset, false);

        let Ok(mut client) = device.get_iaudioclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };

        // Open at the virtual bus's native sample rate so Windows skips draft SRC!
        let fmt = WaveFormat::new(
            32,
            32,
            SampleType::Float,
            bus_rate,
            STEREO_CHANNELS,
            None,
        );

        // 40 ms capture ring capacity (adds 0 ms latency; prevents OS packet drops)
        let mut event_handle = None;
        let ev_mode = StreamMode::EventsShared {
            autoconvert: true,
            buffer_duration_hns: 400_000,
        };
        let initialized = if client
            .initialize_client(&fmt, Direction::Capture, ev_mode, None)
            .is_ok()
        {
            event_handle = client.set_get_eventhandle().ok();
            event_handle.is_some()
        } else {
            false
        };

        if !initialized {
            let Ok(mut fallback_client) = device.get_iaudioclient() else {
                thread::sleep(Duration::from_millis(500));
                continue;
            };
            let poll_mode = StreamMode::PollingShared {
                autoconvert: true,
                buffer_duration_hns: 400_000,
            };
            if let Err(e) =
                fallback_client.initialize_client(&fmt, Direction::Capture, poll_mode, None)
            {
                eprintln!("[bus:{bus_id}] loopback init error: {e}");
                thread::sleep(Duration::from_millis(500));
                continue;
            }
            client = fallback_client;
        }

        let buf_frames = client.get_buffer_size().unwrap_or(4800) as usize;
        let blockalign = fmt.get_blockalign() as usize;
        let Ok(capture) = client.get_audiocaptureclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        if client.start_stream().is_err() {
            thread::sleep(Duration::from_millis(500));
            continue;
        }

        let mut raw_bytes = vec![0u8; (buf_frames.max(4800)) * blockalign];
        let mut samples = Vec::with_capacity(buf_frames * STEREO_CHANNELS);

        while !stop.load(Ordering::Relaxed) {
            if let Ok(mut pending) = bridge.eq_pending.try_lock() {
                if let Some(new_preset) = pending.take() {
                    current_preset = new_preset;
                    eq.apply_preset(&current_preset, false);
                }
            }

            if let Some(ref ev) = event_handle {
                let _ = ev.wait_for_event(120);
            } else {
                thread::sleep(Duration::from_millis(8));
            }

            let mut stream_err = false;
            let is_muted = bridge.muted.load(Ordering::Relaxed);
            if is_muted {
                bridge.rms_db_bits.store((-96.0_f32).to_bits(), Ordering::Relaxed);
                if let Ok(mut q) = bridge.queue.try_lock() {
                    if !q.is_buffering() {
                        q.hold();
                    }
                }
            }
            loop {
                match capture.get_next_packet_size() {
                    Ok(Some(0)) | Ok(None) => break,
                    Ok(Some(pkt_frames)) => {
                        let needed_bytes = (pkt_frames as usize) * blockalign;
                        if raw_bytes.len() < needed_bytes {
                            raw_bytes.resize(needed_bytes, 0);
                        }
                        match capture.read_from_device(&mut raw_bytes[..needed_bytes]) {
                            Ok((read_frames, _info)) if read_frames > 0 => {
                                if is_muted {
                                    continue;
                                }
                                let actual_bytes = (read_frames as usize) * blockalign;
                                bytes_to_f32_vec(&raw_bytes[..actual_bytes], &mut samples);

                                eq.process_interleaved(&mut samples, STEREO_CHANNELS);

                                let rms = rms_dbfs_stereo(&samples);
                                bridge.rms_db_bits.store(rms.to_bits(), Ordering::Relaxed);
                                let now_ms = epoch.elapsed().as_millis() as u32;
                                bridge.last_packet_ms.store(now_ms, Ordering::Relaxed);

                                if let Ok(mut q) = bridge.queue.lock() {
                                    q.push(&samples, read_frames as usize, STEREO_CHANNELS);
                                }
                            }
                            Ok(_) => break,
                            Err(_) => {
                                stream_err = true;
                                break;
                            }
                        }
                    }
                    Err(_) => {
                        stream_err = true;
                        break;
                    }
                }
            }

            if stream_err {
                break;
            }
        }

        let _ = client.stop_stream();
    }
}

fn run_master_render_worker(
    master_device_query: String,
    buses: HashMap<String, Arc<SharedBusBridge>>,
    mic_ctrl: Option<Arc<SharedMicControl>>,
    master_vol_bits: Arc<AtomicU32>,
    master_muted: Arc<AtomicBool>,
    master_rms_db_bits: Arc<AtomicU32>,
    chatmix_bits: Arc<AtomicU32>,
    stop: Arc<AtomicBool>,
    epoch: Instant,
) {
    let _ = initialize_mta();
    elevate_realtime_thread(true);

    // Pre-build flat Vec<MasterBusSlot> once: zero HashMap lookups or String clones in TIME_CRITICAL loop
    let mut bus_slots: Vec<MasterBusSlot> = buses
        .into_iter()
        .map(|(bus_id, bridge)| {
            let role = match bus_id.as_str() {
                "game" => ChatMixRole::Game,
                "chat" => ChatMixRole::Chat,
                _ => ChatMixRole::None,
            };
            let init_gain = if bridge.muted.load(Ordering::Relaxed) {
                0.0
            } else {
                bridge.volume()
            };
            MasterBusSlot {
                role,
                bridge,
                prev_gain: init_gain,
            }
        })
        .collect();
    let mut prev_sidetone_gain: f32 = 0.0;

    while !stop.load(Ordering::Relaxed) {
        let Ok(device) = find_device(Direction::Render, &master_device_query) else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let master_rate = query_native_rate(&device);
        for slot in &bus_slots {
            let srate = slot.bridge.source_rate.load(Ordering::Relaxed) as usize;
            if let Ok(mut q) = slot.bridge.queue.lock() {
                q.set_rates(srate.max(8000) as f64, master_rate as f64);
            }
        }
        if let Some(ref mctrl) = mic_ctrl {
            if let Ok(mut sq) = mctrl.sidetone_queue.lock() {
                sq.set_rates(DF_SAMPLE_RATE as f64, master_rate as f64);
            }
        }

        let Ok(mut client) = device.get_iaudioclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };

        let fmt = WaveFormat::new(
            32,
            32,
            SampleType::Float,
            master_rate,
            STEREO_CHANNELS,
            None,
        );
        // 25 ms double-buffered Shared Event mode: prevents endpoint underruns under OS load
        let mode = StreamMode::EventsShared {
            autoconvert: true,
            buffer_duration_hns: 250_000,
        };

        if let Err(e) = client.initialize_client(&fmt, Direction::Render, mode, None) {
            eprintln!("[master] init error: {e}");
            thread::sleep(Duration::from_millis(500));
            continue;
        }
        let Ok(ev) = client.set_get_eventhandle() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let buf_frames = client.get_buffer_size().unwrap_or(1200) as usize;
        let Ok(render) = client.get_audiorenderclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };

        let blockalign = fmt.get_blockalign() as usize;
        let prime_bytes = vec![0u8; buf_frames * blockalign];
        let _ = render.write_to_device(&prime_bytes, None);

        if client.start_stream().is_err() {
            thread::sleep(Duration::from_millis(500));
            continue;
        }

        let mut master_limiter = LookaheadLimiter::new(master_rate, STEREO_CHANNELS, -0.3);
        let mut mix_buf = vec![0.0_f32; buf_frames * STEREO_CHANNELS];
        let mut bus_scratch = vec![0.0_f32; buf_frames * STEREO_CHANNELS];
        let mut last_tick = Instant::now();

        while !stop.load(Ordering::Relaxed) {
            let _ = ev.wait_for_event(15);

            let avail_frames = match client.get_available_space_in_frames() {
                Ok(f) => f as usize,
                Err(_) => break,
            };
            if avail_frames == 0 {
                continue;
            }

            let dt = last_tick.elapsed().as_secs_f64().clamp(0.0005, 0.1);
            last_tick = Instant::now();
            let now_ms = epoch.elapsed().as_millis() as u32;
            let device_queued_ms =
                (buf_frames.saturating_sub(avail_frames) as f64) / (master_rate as f64) * 1000.0;

            let need_samples = avail_frames * STEREO_CHANNELS;
            if mix_buf.len() < need_samples {
                mix_buf.resize(need_samples, 0.0);
                bus_scratch.resize(need_samples, 0.0);
            }
            mix_buf[..need_samples].fill(0.0);

            let balance = f32::from_bits(chatmix_bits.load(Ordering::Relaxed));
            let (game_cmix, chat_cmix) = chatmix_gains(balance);

            for slot in &mut bus_slots {
                let cmix_mul = match slot.role {
                    ChatMixRole::Game => game_cmix,
                    ChatMixRole::Chat => chat_cmix,
                    ChatMixRole::None => 1.0,
                };
                let bridge = &slot.bridge;
                // Windows IAudioEndpointVolume handles Master attenuation natively (no double scaling)
                let target_gain = if bridge.muted.load(Ordering::Relaxed) {
                    0.0
                } else {
                    bridge.volume() * cmix_mul
                };
                let from_gain = slot.prev_gain;
                slot.prev_gain = target_gain;

                let last_pkt = bridge.last_packet_ms.load(Ordering::Relaxed);
                let idle_ms = now_ms.wrapping_sub(last_pkt);
                let srate = bridge.source_rate.load(Ordering::Relaxed).max(8000) as f64;

                bus_scratch[..need_samples].fill(0.0);
                let mut written = 0;
                if let Ok(mut q) = bridge.queue.lock() {
                    if idle_ms > 200 && q.available_source_frames() < 8.0 {
                        if !q.is_buffering() {
                            q.hold();
                        }
                        bridge
                            .rms_db_bits
                            .store((-96.0_f32).to_bits(), Ordering::Relaxed);
                        bridge
                            .latency_ms_bits
                            .store(0.0_f32.to_bits(), Ordering::Relaxed);
                    } else {
                        q.drop_excess(MAX_QUEUE_FRAMES);
                        q.steer_internal(dt);
                        let queue_ms = (q.available_source_frames() / srate) * 1000.0;
                        let total_ms = (queue_ms + device_queued_ms) as f32;
                        bridge
                            .latency_ms_bits
                            .store(total_ms.to_bits(), Ordering::Relaxed);

                        written = q.pop_into(
                            &mut bus_scratch[..need_samples],
                            avail_frames,
                            from_gain,
                            target_gain,
                        );
                    }
                }

                if written > 0 {
                    let valid = written * STEREO_CHANNELS;
                    for (dst, &src) in mix_buf[..valid].iter_mut().zip(bus_scratch[..valid].iter())
                    {
                        *dst += src;
                    }
                }
            }

            // Optional Sidetone (live A/B microphone monitoring directly in headphones)
            if let Some(ref mctrl) = mic_ctrl {
                let st_on = mctrl.sidetone_enabled.load(Ordering::Relaxed);
                let st_target = if st_on {
                    f32::from_bits(mctrl.sidetone_vol_bits.load(Ordering::Relaxed))
                } else {
                    0.0
                };
                if st_on || prev_sidetone_gain > 1e-4 {
                    bus_scratch[..need_samples].fill(0.0);
                    let mut written = 0;
                    if let Ok(mut sq) = mctrl.sidetone_queue.lock() {
                        sq.drop_excess(MAX_QUEUE_FRAMES);
                        sq.steer_internal(dt);
                        written = sq.pop_into(
                            &mut bus_scratch[..need_samples],
                            avail_frames,
                            prev_sidetone_gain,
                            st_target,
                        );
                    }
                    if written > 0 {
                        let valid = written * STEREO_CHANNELS;
                        for (dst, &src) in
                            mix_buf[..valid].iter_mut().zip(bus_scratch[..valid].iter())
                        {
                            *dst += src;
                        }
                    }
                }
                prev_sidetone_gain = st_target;

                // Post-DSP 10s Mic Test Playback directly into Master headphones
                if let Ok(mut rec) = mctrl.recorder.try_lock() {
                    if rec.phase == MicTestPhase::Playing {
                        let step = (DF_SAMPLE_RATE as f64) / (master_rate as f64);
                        let play_gain = 1.0_f32;
                        let len = rec.samples.len();
                        for f in 0..avail_frames {
                            let idx = rec.play_pos as usize;
                            if idx >= len {
                                rec.phase = MicTestPhase::Idle;
                                rec.play_pos = 0.0;
                                break;
                            }
                            let frac = (rec.play_pos - (idx as f64)) as f32;
                            let s0 = rec.samples[idx];
                            let s1 = rec.samples[(idx + 1).min(len - 1)];
                            let sample = (s0 + (s1 - s0) * frac) * play_gain;
                            let base = f * STEREO_CHANNELS;
                            mix_buf[base] += sample;
                            mix_buf[base + 1] += sample;
                            rec.play_pos += step;
                        }
                    }
                }
            }

            master_limiter.process_interleaved(&mut mix_buf[..need_samples]);

            let ep_vol = if master_muted.load(Ordering::Relaxed) {
                0.0
            } else {
                f32::from_bits(master_vol_bits.load(Ordering::Relaxed)).clamp(0.0, 1.0)
            };
            let master_db = if ep_vol <= 1e-4 {
                -96.0
            } else {
                let raw_db = rms_dbfs_stereo(&mix_buf[..need_samples]);
                if raw_db <= -95.5 {
                    -96.0
                } else {
                    (raw_db + 20.0 * ep_vol.log10()).max(-96.0)
                }
            };
            master_rms_db_bits.store(master_db.to_bits(), Ordering::Relaxed);

            if render
                .write_to_device(f32_slice_as_le_bytes(&mix_buf[..need_samples]), None)
                .is_err()
            {
                break;
            }
        }

        let _ = client.stop_stream();
    }
}

/// Decouples time-critical WASAPI Mic Capture from DeepFilterNet 3 neural inference.
fn run_mic_pipeline(
    cfg: MicPipelineInitConfig,
    ctrl: Arc<SharedMicControl>,
    stop: Arc<AtomicBool>,
) {
    let vmic_queue = Arc::new(Mutex::new(DriftQueue::new(
        QUEUE_CAPACITY_FRAMES,
        STEREO_CHANNELS,
        DF_SAMPLE_RATE as f64,
        DEFAULT_RATE as f64,
        MIC_PREFILL_FRAMES,
    )));

    let mut vmic_handle = None;
    if let Some(vmic_dev) = cfg
        .virtual_mic_render_device
        .clone()
        .filter(|s| !s.is_empty())
    {
        let q_clone = Arc::clone(&vmic_queue);
        let stop_c = Arc::clone(&stop);
        vmic_handle = Some(thread::spawn(move || {
            run_virtual_mic_render_worker(vmic_dev, q_clone, stop_c);
        }));
    }

    // Recycled buffer pool between TIME_CRITICAL capture thread and DSP thread (0 steady-state allocs)
    const MIC_POOL_SLOTS: usize = 16;
    let (pcm_tx, pcm_rx) = mpsc::sync_channel::<Vec<f32>>(32);
    let (recycle_tx, recycle_rx) = mpsc::sync_channel::<Vec<f32>>(32);
    for _ in 0..MIC_POOL_SLOTS {
        let _ = recycle_tx.try_send(Vec::with_capacity(2400));
    }

    let dsp_ctrl = Arc::clone(&ctrl);
    let dsp_vmic_q = Arc::clone(&vmic_queue);
    let has_vmic = vmic_handle.is_some();
    let dsp_init_cfg = cfg.dsp.clone();
    let dsp_stop = Arc::clone(&stop);
    let dsp_recycle_tx = recycle_tx.clone();

    let dsp_handle = thread::spawn(move || {
        elevate_realtime_thread(false); // THREAD_PRIORITY_HIGHEST for neural inference
        let mut chain = MicChain::new(dsp_init_cfg);
        dsp_ctrl
            .ai_loaded
            .store(chain.has_ai_model(), Ordering::Relaxed);
        let mut out_mono = Vec::with_capacity(1920);

        while !dsp_stop.load(Ordering::Relaxed) {
            if let Ok(mut pending) = dsp_ctrl.pending_config.try_lock() {
                if let Some(new_cfg) = pending.take() {
                    chain.update_config(new_cfg);
                    dsp_ctrl
                        .ai_loaded
                        .store(chain.has_ai_model(), Ordering::Relaxed);
                }
            }

            match pcm_rx.recv_timeout(Duration::from_millis(100)) {
                Ok(chunk) => {
                    chain.process_mono_48k(&chunk, &mut out_mono);
                    let _ = dsp_recycle_tx.try_send(chunk);
                    if !out_mono.is_empty() {
                        if let Ok(mut t) = dsp_ctrl.telemetry.try_lock() {
                            *t = chain.telemetry();
                        }
                        if has_vmic {
                            if let Ok(mut vq) = dsp_vmic_q.lock() {
                                vq.push(&out_mono, out_mono.len(), 1);
                            }
                        }
                        if dsp_ctrl.sidetone_enabled.load(Ordering::Relaxed) {
                            if let Ok(mut sq) = dsp_ctrl.sidetone_queue.lock() {
                                sq.push(&out_mono, out_mono.len(), 1);
                            }
                        }
                        if let Ok(mut rec) = dsp_ctrl.recorder.try_lock() {
                            if rec.phase == MicTestPhase::Recording {
                                let rem = rec.max_samples.saturating_sub(rec.samples.len());
                                let take = rem.min(out_mono.len());
                                if take > 0 {
                                    rec.samples.extend_from_slice(&out_mono[..take]);
                                }
                                if rec.samples.len() >= rec.max_samples {
                                    rec.play_pos = 0.0;
                                    rec.phase = MicTestPhase::Playing;
                                }
                            }
                        }
                    }
                }
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        }
    });

    // Time-critical WASAPI capture loop (zero neural math on capture thread!)
    let _ = initialize_mta();
    elevate_realtime_thread(true);

    while !stop.load(Ordering::Relaxed) {
        let Ok(mic_dev) = find_device(Direction::Capture, &cfg.source_device) else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let Ok(mut client) = mic_dev.get_iaudioclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };

        let fmt = WaveFormat::new(32, 32, SampleType::Float, DF_SAMPLE_RATE, 1, None);
        // 40 ms capture ring capacity prevents any OS scheduling hiccup from dropping mic packets
        let mode = StreamMode::EventsShared {
            autoconvert: true,
            buffer_duration_hns: 400_000,
        };

        if let Err(e) = client.initialize_client(&fmt, Direction::Capture, mode, None) {
            eprintln!("[mic] capture init error: {e}");
            thread::sleep(Duration::from_millis(500));
            continue;
        }
        let Ok(ev) = client.set_get_eventhandle() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let buf_frames = client.get_buffer_size().unwrap_or(2400) as usize;
        let blockalign = fmt.get_blockalign() as usize;
        let Ok(capture) = client.get_audiocaptureclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        if client.start_stream().is_err() {
            thread::sleep(Duration::from_millis(500));
            continue;
        }

        let mut raw_bytes = vec![0u8; (buf_frames.max(2400)) * blockalign];

        while !stop.load(Ordering::Relaxed) {
            let _ = ev.wait_for_event(15);

            let mut stream_err = false;
            loop {
                match capture.get_next_packet_size() {
                    Ok(Some(0)) | Ok(None) => break,
                    Ok(Some(pkt_frames)) => {
                        let needed_bytes = (pkt_frames as usize) * blockalign;
                        if raw_bytes.len() < needed_bytes {
                            raw_bytes.resize(needed_bytes, 0);
                        }
                        match capture.read_from_device(&mut raw_bytes[..needed_bytes]) {
                            Ok((read_frames, _)) if read_frames > 0 => {
                                let actual_bytes = (read_frames as usize) * blockalign;
                                let mut in_mono = recycle_rx
                                    .try_recv()
                                    .unwrap_or_else(|_| Vec::with_capacity((read_frames as usize).max(2400)));
                                bytes_to_f32_vec(&raw_bytes[..actual_bytes], &mut in_mono);
                                if let Err(mpsc::TrySendError::Full(returned)) = pcm_tx.try_send(in_mono) {
                                    let _ = recycle_tx.try_send(returned);
                                }
                            }
                            Ok(_) => break,
                            Err(_) => {
                                stream_err = true;
                                break;
                            }
                        }
                    }
                    Err(_) => {
                        stream_err = true;
                        break;
                    }
                }
            }

            if stream_err {
                break;
            }
        }

        let _ = client.stop_stream();
    }

    drop(pcm_tx);
    let _ = dsp_handle.join();
    if let Some(h) = vmic_handle {
        let _ = h.join();
    }
}

fn run_virtual_mic_render_worker(
    vmic_device_query: String,
    queue: Arc<Mutex<DriftQueue>>,
    stop: Arc<AtomicBool>,
) {
    let _ = initialize_mta();
    elevate_realtime_thread(true);

    while !stop.load(Ordering::Relaxed) {
        let Ok(device) = find_device(Direction::Render, &vmic_device_query) else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let vmic_rate = query_native_rate(&device);
        if let Ok(mut q) = queue.lock() {
            q.set_rates(DF_SAMPLE_RATE as f64, vmic_rate as f64);
        }

        let Ok(mut client) = device.get_iaudioclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };

        let fmt = WaveFormat::new(
            32,
            32,
            SampleType::Float,
            vmic_rate,
            STEREO_CHANNELS,
            None,
        );
        let mode = StreamMode::EventsShared {
            autoconvert: true,
            buffer_duration_hns: 250_000,
        };
        if client
            .initialize_client(&fmt, Direction::Render, mode, None)
            .is_err()
        {
            thread::sleep(Duration::from_millis(500));
            continue;
        }
        let Ok(ev) = client.set_get_eventhandle() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };
        let buf_frames = client.get_buffer_size().unwrap_or(1200) as usize;
        let blockalign = fmt.get_blockalign() as usize;
        let Ok(render) = client.get_audiorenderclient() else {
            thread::sleep(Duration::from_millis(500));
            continue;
        };

        let prime = vec![0u8; buf_frames * blockalign];
        let _ = render.write_to_device(&prime, None);
        if client.start_stream().is_err() {
            thread::sleep(Duration::from_millis(500));
            continue;
        }

        let mut scratch = vec![0.0_f32; buf_frames * STEREO_CHANNELS];
        let mut last_tick = Instant::now();

        while !stop.load(Ordering::Relaxed) {
            let _ = ev.wait_for_event(15);
            let avail_frames = match client.get_available_space_in_frames() {
                Ok(f) => f as usize,
                Err(_) => break,
            };
            if avail_frames == 0 {
                continue;
            }

            let dt = last_tick.elapsed().as_secs_f64().clamp(0.0005, 0.1);
            last_tick = Instant::now();
            let need_samples = avail_frames * STEREO_CHANNELS;
            if scratch.len() < need_samples {
                scratch.resize(need_samples, 0.0);
            }
            scratch[..need_samples].fill(0.0);

            if let Ok(mut q) = queue.lock() {
                q.drop_excess(MAX_QUEUE_FRAMES);
                q.steer_internal(dt);
                q.pop_into(&mut scratch[..need_samples], avail_frames, 1.0, 1.0);
            }

            if render
                .write_to_device(f32_slice_as_le_bytes(&scratch[..need_samples]), None)
                .is_err()
            {
                break;
            }
        }

        let _ = client.stop_stream();
    }
}

#[cfg(test)]
mod tests {
    use super::f32_slice_as_le_bytes;

    #[test]
    fn zero_copy_f32_bytes_matches_le_encoding() {
        let samples = [-1.0_f32, -0.25, 0.0, 0.5, 0.999];
        let zero_copy = f32_slice_as_le_bytes(&samples);
        let mut expected = Vec::with_capacity(samples.len() * 4);
        for &s in &samples {
            expected.extend_from_slice(&s.to_le_bytes());
        }
        assert_eq!(zero_copy, expected.as_slice());
    }
}
