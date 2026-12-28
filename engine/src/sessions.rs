//! Thread-safe native Windows WASAPI Audio Session enumerator & fallback volume controller.
//!
//! Replaces Python `pycaw`/`comtypes` completely to eliminate cross-apartment STA COM GC crashes.
//! Runs cleanly in MTA (`COINIT_MULTITHREADED`) with deterministic RAII COM pointer release.

use serde::Serialize;
use std::cell::Cell;
use std::collections::HashMap;
use std::path::Path;
use windows::Win32::Foundation::CloseHandle;
use windows::Win32::Media::Audio::{
    eRender, AudioSessionStateActive, AudioSessionStateExpired, IAudioSessionControl2,
    IAudioSessionManager2, IMMDeviceEnumerator, ISimpleAudioVolume, MMDeviceEnumerator,
    DEVICE_STATE_ACTIVE,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows_core::{Interface, PWSTR};

const EXCLUDED_EXES: &[&str] = &[
    "lsdmix-engine.exe",
    "audiodg.exe",
    "steelseriessonar.exe",
    "steelseriesggclient.exe",
    "steelseriescapturesvc.exe",
    "system",
    "idle",
    "svchost.exe",
    "runtimebroker.exe",
    "searchapp.exe",
    "shellexperiencehost.exe",
];

#[derive(Debug, Clone, Serialize)]
pub struct AudioSessionItem {
    pub exe: String,
    pub exe_key: String,
    pub display_name: String,
    pub pids: Vec<u32>,
    pub active: bool,
    pub endpoint_ids: Vec<String>,
}

fn clean_display_name(exe: &str) -> String {
    let stem = exe
        .strip_suffix(".exe")
        .or_else(|| exe.strip_suffix(".EXE"))
        .unwrap_or(exe);
    if stem.len() <= 14 {
        stem.to_uppercase()
    } else {
        stem.to_string()
    }
}

fn process_exe_name(pid: u32) -> Option<String> {
    if pid <= 4 {
        return None;
    }
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut buf = vec![0u16; 512];
        let mut len = buf.len() as u32;
        let res = QueryFullProcessImageNameW(
            handle,
            PROCESS_NAME_WIN32,
            PWSTR(buf.as_mut_ptr()),
            &mut len,
        );
        let _ = CloseHandle(handle);
        if res.is_err() || len == 0 {
            return None;
        }
        let full = String::from_utf16_lossy(&buf[..len as usize]);
        Path::new(&full)
            .file_name()
            .and_then(|s| s.to_str())
            .map(|s| s.to_string())
    }
}

thread_local! {
    static COM_MTA_INITIALIZED: Cell<bool> = const { Cell::new(false) };
}

fn ensure_com_mta_once() {
    COM_MTA_INITIALIZED.with(|flag| {
        if !flag.get() {
            unsafe {
                let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
            }
            flag.set(true);
        }
    });
}

pub fn list_audio_sessions() -> Result<Vec<AudioSessionItem>, String> {
    ensure_com_mta_once();
    unsafe {

        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)
                .map_err(|e| format!("MMDeviceEnumerator failed: {e}"))?;

        let collection = enumerator
            .EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)
            .map_err(|e| format!("EnumAudioEndpoints failed: {e}"))?;

        let dev_count = collection.GetCount().unwrap_or(0);
        let mut grouped: HashMap<String, AudioSessionItem> = HashMap::new();

        for d_idx in 0..dev_count {
            let Ok(device) = collection.Item(d_idx) else {
                continue;
            };
            let endpoint_id = device
                .GetId()
                .ok()
                .and_then(|pw| {
                    let s = pw.to_string().ok();
                    windows::Win32::System::Com::CoTaskMemFree(Some(pw.0 as *const _));
                    s
                })
                .unwrap_or_default();

            let Ok(mgr) = device.Activate::<IAudioSessionManager2>(CLSCTX_ALL, None) else {
                continue;
            };
            let Ok(sess_enum) = mgr.GetSessionEnumerator() else {
                continue;
            };
            let sess_count = sess_enum.GetCount().unwrap_or(0);

            for s_idx in 0..sess_count {
                let Ok(ctl) = sess_enum.GetSession(s_idx) else {
                    continue;
                };
                let state = ctl.GetState().unwrap_or(AudioSessionStateExpired);
                if state == AudioSessionStateExpired {
                    continue;
                }
                let Ok(ctl2) = ctl.cast::<IAudioSessionControl2>() else {
                    continue;
                };
                let pid = ctl2.GetProcessId().unwrap_or(0);
                let Some(exe) = process_exe_name(pid) else {
                    continue;
                };
                let exe_key = exe.to_lowercase();
                if EXCLUDED_EXES.contains(&exe_key.as_str()) {
                    continue;
                }

                let is_active = state == AudioSessionStateActive;
                let entry = grouped
                    .entry(exe_key.clone())
                    .or_insert_with(|| AudioSessionItem {
                        display_name: clean_display_name(&exe),
                        exe,
                        exe_key,
                        pids: Vec::new(),
                        active: false,
                        endpoint_ids: Vec::new(),
                    });

                if !entry.pids.contains(&pid) {
                    entry.pids.push(pid);
                }
                if is_active {
                    entry.active = true;
                }
                if !endpoint_id.is_empty() && !entry.endpoint_ids.contains(&endpoint_id) {
                    entry.endpoint_ids.push(endpoint_id.clone());
                }
            }
        }

        let mut items: Vec<AudioSessionItem> = grouped.into_values().collect();
        items.sort_by(|a, b| {
            b.active
                .cmp(&a.active)
                .then_with(|| a.display_name.to_lowercase().cmp(&b.display_name.to_lowercase()))
        });
        Ok(items)
    }
}

pub fn apply_session_volumes(volumes: &HashMap<String, (f32, bool)>) -> Result<(), String> {
    if volumes.is_empty() {
        return Ok(());
    }
    ensure_com_mta_once();
    unsafe {
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)
                .map_err(|e| format!("MMDeviceEnumerator failed: {e}"))?;

        let collection = enumerator
            .EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)
            .map_err(|e| format!("EnumAudioEndpoints failed: {e}"))?;

        let dev_count = collection.GetCount().unwrap_or(0);
        for d_idx in 0..dev_count {
            let Ok(device) = collection.Item(d_idx) else {
                continue;
            };
            let Ok(mgr) = device.Activate::<IAudioSessionManager2>(CLSCTX_ALL, None) else {
                continue;
            };
            let Ok(sess_enum) = mgr.GetSessionEnumerator() else {
                continue;
            };
            let sess_count = sess_enum.GetCount().unwrap_or(0);

            for s_idx in 0..sess_count {
                let Ok(ctl) = sess_enum.GetSession(s_idx) else {
                    continue;
                };
                let Ok(ctl2) = ctl.cast::<IAudioSessionControl2>() else {
                    continue;
                };
                let pid = ctl2.GetProcessId().unwrap_or(0);
                let Some(exe) = process_exe_name(pid) else {
                    continue;
                };
                let exe_key = exe.to_lowercase();
                let Some(&(target_vol, target_mute)) = volumes.get(&exe_key) else {
                    continue;
                };
                let Ok(vol_ctl) = ctl.cast::<ISimpleAudioVolume>() else {
                    continue;
                };
                let clamped = target_vol.clamp(0.0, 1.0);
                if let Ok(cur_vol) = vol_ctl.GetMasterVolume() {
                    if (cur_vol - clamped).abs() > 0.005 {
                        let _ = vol_ctl.SetMasterVolume(clamped, std::ptr::null());
                    }
                }
                if let Ok(cur_mute) = vol_ctl.GetMute() {
                    if cur_mute.as_bool() != target_mute {
                        let _ = vol_ctl.SetMute(target_mute, std::ptr::null());
                    }
                }
            }
        }
        Ok(())
    }
}
