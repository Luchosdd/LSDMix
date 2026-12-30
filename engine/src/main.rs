//! LSDMix DSP Engine CLI & Air-Gapped JSON-Lines Daemon (`stdin` commands / `stdout` telemetry).
//!
//! Zero networking crates: communicates exclusively via local JSON-lines over stdio.
//!
//! Usage:
//!   lsdmix-engine --list-devices
//!   lsdmix-engine --run <path/to/engine_config.json>

mod audio;
mod dsp;
mod sessions;

use crate::audio::{list_audio_endpoints, EngineConfig, RunningEngine};
use crate::dsp::biquad::EqPresetConfig;
use crate::dsp::mic_chain::{probe_all_engines, MicDspConfig};
use crate::sessions::{
    apply_session_volumes, get_endpoint_volume, list_audio_sessions, set_endpoint_volume,
};
use serde::Deserialize;
use serde_json::json;
use std::collections::HashMap;
use std::env;
use std::fs;
use std::io::{self, BufRead, Write};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

#[derive(Debug, Deserialize)]
#[serde(tag = "cmd", rename_all = "snake_case")]
enum ControlCommand {
    SetBusPreset {
        bus: String,
        preset: EqPresetConfig,
    },
    SetBusVolume {
        bus: String,
        volume: f32,
        #[serde(default)]
        muted: Option<bool>,
    },
    SetMasterVolume {
        volume: f32,
        #[serde(default)]
        muted: Option<bool>,
    },
    GetMasterVolume,
    SetChatmix {
        balance: f32,
    },
    SetMicConfig {
        config: MicDspConfig,
    },
    SetSidetone {
        enabled: bool,
        #[serde(default)]
        volume: Option<f32>,
    },
    MicTest {
        action: String,
        #[serde(default)]
        duration_sec: Option<f32>,
    },
    ListSessions,
    ListDevices,
    SetSessionVolumes {
        volumes: HashMap<String, (f32, bool)>,
    },
    SetTelemetryRate {
        interval_ms: u64,
    },
    Ping,
    Quit,
}

fn emit_json(val: serde_json::Value) {
    let mut out = io::stdout().lock();
    let _ = writeln!(out, "{}", val);
    let _ = out.flush();
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() >= 2 && args[1] == "--list-devices" {
        match list_audio_endpoints() {
            Ok(list) => {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&list).unwrap_or_else(|_| "[]".into())
                );
            }
            Err(e) => {
                eprintln!("Error listing devices: {e}");
                std::process::exit(1);
            }
        }
        return;
    }

    if args.len() >= 2 && args[1] == "--probe-engines" {
        let custom_nv = args.get(2).map(|s| s.as_str());
        let report = probe_all_engines(custom_nv);
        println!(
            "{}",
            serde_json::to_string_pretty(&report).unwrap_or_else(|_| "{}".into())
        );
        return;
    }

    if args.len() >= 2 && args[1] == "--list-sessions" {
        match list_audio_sessions() {
            Ok(list) => {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&list).unwrap_or_else(|_| "[]".into())
                );
            }
            Err(e) => {
                eprintln!("Error listing sessions: {e}");
                std::process::exit(1);
            }
        }
        return;
    }

    if args.len() >= 3 && args[1] == "--get-master-volume" {
        match get_endpoint_volume(&args[2]) {
            Ok((volume, muted)) => {
                println!("{}", json!({"volume": volume, "muted": muted}));
            }
            Err(e) => {
                eprintln!("Error reading endpoint volume: {e}");
                std::process::exit(1);
            }
        }
        return;
    }

    if args.len() >= 4 && args[1] == "--set-master-volume" {
        let vol: f32 = args[3].parse().unwrap_or(1.0);
        let muted: Option<bool> = args.get(4).and_then(|s| match s.to_lowercase().as_str() {
            "true" | "1" => Some(true),
            "false" | "0" => Some(false),
            _ => None,
        });
        match set_endpoint_volume(&args[2], vol, muted) {
            Ok((v, m)) => {
                println!("{}", json!({"volume": v, "muted": m}));
            }
            Err(e) => {
                eprintln!("Error setting endpoint volume: {e}");
                std::process::exit(1);
            }
        }
        return;
    }

    if args.len() >= 3 && args[1] == "--run" {
        let cfg_path = &args[2];
        let raw = match fs::read_to_string(cfg_path) {
            Ok(s) => s,
            Err(e) => {
                emit_json(json!({"event": "error", "message": format!("Failed to read config {}: {}", cfg_path, e)}));
                std::process::exit(1);
            }
        };
        let cfg: EngineConfig = match serde_json::from_str(&raw) {
            Ok(c) => c,
            Err(e) => {
                emit_json(json!({"event": "error", "message": format!("Invalid config JSON: {}", e)}));
                std::process::exit(1);
            }
        };

        let engine = match RunningEngine::start(cfg) {
            Ok(eng) => eng,
            Err(e) => {
                emit_json(json!({"event": "error", "message": e}));
                std::process::exit(1);
            }
        };

        emit_json(json!({"event": "ready"}));

        let (tx, rx) = mpsc::channel::<String>();
        thread::spawn(move || {
            let stdin = io::stdin();
            for line in stdin.lock().lines() {
                match line {
                    Ok(l) => {
                        if tx.send(l).is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
            let _ = tx.send(r#"{"cmd":"quit"}"#.to_string());
        });

        let mut telemetry_interval_ms: u64 = 0;

        loop {
            let next_msg = if telemetry_interval_ms == 0 {
                match rx.recv() {
                    Ok(line) => Some(line),
                    Err(_) => break,
                }
            } else {
                match rx.recv_timeout(Duration::from_millis(telemetry_interval_ms)) {
                    Ok(line) => Some(line),
                    Err(mpsc::RecvTimeoutError::Timeout) => {
                        let snap = engine.snapshot_telemetry();
                        emit_json(json!({
                            "event": "telemetry",
                            "data": snap
                        }));
                        None
                    }
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            };

            let Some(line) = next_msg else {
                continue;
            };
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            match serde_json::from_str::<ControlCommand>(trimmed) {
                Ok(cmd) => match cmd {
                    ControlCommand::SetBusPreset { bus, preset } => {
                        let name = preset.name.clone();
                        match engine.set_bus_preset(&bus, preset) {
                            Ok(()) => emit_json(json!({"event": "ack", "cmd": "set_bus_preset", "bus": bus, "preset": name})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::SetBusVolume { bus, volume, muted } => {
                        match engine.set_bus_volume(&bus, volume, muted) {
                            Ok(()) => emit_json(json!({"event": "ack", "cmd": "set_bus_volume", "bus": bus, "volume": volume})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::SetMasterVolume { volume, muted } => {
                        let (v, m) = engine.set_master_volume(volume, muted);
                        emit_json(json!({"event": "ack", "cmd": "set_master_volume", "volume": v, "muted": m}));
                    }
                    ControlCommand::GetMasterVolume => {
                        let (v, m) = engine.get_master_volume();
                        emit_json(json!({"event": "master_volume", "volume": v, "muted": m}));
                    }
                    ControlCommand::SetChatmix { balance } => {
                        engine.set_chatmix(balance);
                        emit_json(json!({"event": "ack", "cmd": "set_chatmix", "balance": balance}));
                    }
                    ControlCommand::SetMicConfig { config } => {
                        match engine.set_mic_config(config) {
                            Ok(()) => emit_json(json!({"event": "ack", "cmd": "set_mic_config"})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::SetSidetone { enabled, volume } => {
                        match engine.set_sidetone(enabled, volume) {
                            Ok(()) => emit_json(json!({"event": "ack", "cmd": "set_sidetone", "enabled": enabled})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::MicTest { action, duration_sec } => {
                        match engine.mic_test_action(&action, duration_sec) {
                            Ok(()) => emit_json(json!({"event": "ack", "cmd": "mic_test", "action": action})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::ListSessions => {
                        match list_audio_sessions() {
                            Ok(list) => emit_json(json!({"event": "sessions", "data": list})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::ListDevices => {
                        match list_audio_endpoints() {
                            Ok(list) => emit_json(json!({"event": "devices", "data": list})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::SetSessionVolumes { volumes } => {
                        match apply_session_volumes(&volumes) {
                            Ok(()) => emit_json(json!({"event": "ack", "cmd": "set_session_volumes"})),
                            Err(e) => emit_json(json!({"event": "error", "message": e})),
                        }
                    }
                    ControlCommand::SetTelemetryRate { interval_ms } => {
                        telemetry_interval_ms = if interval_ms == 0 {
                            0
                        } else {
                            interval_ms.clamp(30, 1000)
                        };
                        if telemetry_interval_ms > 0 {
                            let snap = engine.snapshot_telemetry();
                            emit_json(json!({
                                "event": "telemetry",
                                "data": snap
                            }));
                        }
                    }
                    ControlCommand::Ping => {
                        emit_json(json!({"event": "pong"}));
                    }
                    ControlCommand::Quit => {
                        break;
                    }
                },
                Err(e) => {
                    emit_json(json!({"event": "error", "message": format!("Bad command JSON: {e}")}));
                }
            }
        }

        engine.shutdown();
        emit_json(json!({"event": "stopped"}));
        return;
    }

    eprintln!("Usage:\n  lsdmix-engine --list-devices\n  lsdmix-engine --run <config.json>");
    std::process::exit(2);
}
