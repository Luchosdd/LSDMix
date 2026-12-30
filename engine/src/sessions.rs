//! Thread-safe native Windows WASAPI Audio Session enumerator & fallback volume controller.
//!
//! Replaces Python `pycaw`/`comtypes` completely to eliminate cross-apartment STA COM GC crashes.
//! Runs cleanly in MTA (`COINIT_MULTITHREADED`) with deterministic RAII COM pointer release.

use serde::Serialize;
use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::time::{Duration, Instant};
use windows::Win32::Foundation::CloseHandle;
use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
use windows::Win32::Media::Audio::{
    eConsole, eRender, AudioSessionStateActive, AudioSessionStateExpired, IAudioSessionControl2,
    IAudioSessionManager2, IMMDevice, IMMDeviceEnumerator, ISimpleAudioVolume, MMDeviceEnumerator,
    DEVICE_STATE_ACTIVE,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows_core::{Interface, HSTRING, PWSTR};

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

const PID_CACHE_TTL: Duration = Duration::from_secs(60);

struct CachedExeEntry {
    exe: Option<(String, String)>, // (original_name, lowercase_key)
    cached_at: Instant,
}

fn query_process_exe_name(pid: u32) -> Option<(String, String)> {
    if pid <= 4 {
        return None;
    }
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut buf = [0u16; 512];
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
        let exe = Path::new(&full)
            .file_name()
            .and_then(|s| s.to_str())?
            .to_string();
        let exe_key = exe.to_lowercase();
        Some((exe, exe_key))
    }
}

thread_local! {
    static COM_MTA_INITIALIZED: Cell<bool> = const { Cell::new(false) };
    static PID_EXE_CACHE: RefCell<HashMap<u32, CachedExeEntry>> = RefCell::new(HashMap::new());
}

fn cached_process_exe(pid: u32, now: Instant) -> Option<(String, String)> {
    if pid <= 4 {
        return None;
    }
    PID_EXE_CACHE.with(|cell| {
        let mut cache = cell.borrow_mut();
        if let Some(entry) = cache.get(&pid) {
            if now.duration_since(entry.cached_at) < PID_CACHE_TTL {
                return entry.exe.clone();
            }
        }
        let resolved = query_process_exe_name(pid);
        cache.insert(
            pid,
            CachedExeEntry {
                exe: resolved.clone(),
                cached_at: now,
            },
        );
        resolved
    })
}

fn prune_pid_cache(seen_pids: &HashSet<u32>, now: Instant) {
    PID_EXE_CACHE.with(|cell| {
        let mut cache = cell.borrow_mut();
        cache.retain(|pid, entry| {
            seen_pids.contains(pid) && now.duration_since(entry.cached_at) < PID_CACHE_TTL
        });
    });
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
        let mut seen_pids: HashSet<u32> = HashSet::new();
        let now = Instant::now();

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
                if pid > 4 {
                    seen_pids.insert(pid);
                }
                let Some((exe, exe_key)) = cached_process_exe(pid, now) else {
                    continue;
                };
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

        prune_pid_cache(&seen_pids, now);

        let mut items: Vec<AudioSessionItem> = grouped.into_values().collect();
        items.sort_by(|a, b| {
            b.active
                .cmp(&a.active)
                .then_with(|| a.display_name.to_lowercase().cmp(&b.display_name.to_lowercase()))
        });
        Ok(items)
    }
}

fn resolve_render_mmdevice(
    enumerator: &IMMDeviceEnumerator,
    query: &str,
) -> Result<IMMDevice, String> {
    let q = query.trim();
    unsafe {
        if q.is_empty() || q.eq_ignore_ascii_case("default") {
            return enumerator
                .GetDefaultAudioEndpoint(eRender, eConsole)
                .map_err(|e| format!("GetDefaultAudioEndpoint failed: {e}"));
        }
        let hs = HSTRING::from(q);
        if let Ok(dev) = enumerator.GetDevice(&hs) {
            return Ok(dev);
        }
        let coll = enumerator
            .EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)
            .map_err(|e| format!("EnumAudioEndpoints failed: {e}"))?;
        let count = coll.GetCount().unwrap_or(0);
        for idx in 0..count {
            let Ok(dev) = coll.Item(idx) else {
                continue;
            };
            let id = dev
                .GetId()
                .ok()
                .and_then(|pw| {
                    let s = pw.to_string().ok();
                    windows::Win32::System::Com::CoTaskMemFree(Some(pw.0 as *const _));
                    s
                })
                .unwrap_or_default();
            if id.eq_ignore_ascii_case(q) {
                return Ok(dev);
            }
        }
    }
    Err(format!("Render device not found for endpoint volume: {q}"))
}

pub fn get_endpoint_volume(device_query: &str) -> Result<(f32, bool), String> {
    ensure_com_mta_once();
    unsafe {
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)
                .map_err(|e| format!("MMDeviceEnumerator failed: {e}"))?;
        let dev = resolve_render_mmdevice(&enumerator, device_query)?;
        let ep_vol: IAudioEndpointVolume = dev
            .Activate(CLSCTX_ALL, None)
            .map_err(|e| format!("Activate IAudioEndpointVolume failed: {e}"))?;
        let scalar = ep_vol
            .GetMasterVolumeLevelScalar()
            .map_err(|e| format!("GetMasterVolumeLevelScalar failed: {e}"))?
            .clamp(0.0, 1.0);
        let muted = ep_vol
            .GetMute()
            .map_err(|e| format!("GetMute failed: {e}"))?
            .as_bool();
        Ok((scalar, muted))
    }
}

pub fn set_endpoint_volume(
    device_query: &str,
    volume: f32,
    muted: Option<bool>,
) -> Result<(f32, bool), String> {
    ensure_com_mta_once();
    unsafe {
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)
                .map_err(|e| format!("MMDeviceEnumerator failed: {e}"))?;
        let dev = resolve_render_mmdevice(&enumerator, device_query)?;
        let ep_vol: IAudioEndpointVolume = dev
            .Activate(CLSCTX_ALL, None)
            .map_err(|e| format!("Activate IAudioEndpointVolume failed: {e}"))?;
        ep_vol
            .SetMasterVolumeLevelScalar(volume.clamp(0.0, 1.0), std::ptr::null())
            .map_err(|e| format!("SetMasterVolumeLevelScalar failed: {e}"))?;
        if let Some(m) = muted {
            ep_vol
                .SetMute(m, std::ptr::null())
                .map_err(|e| format!("SetMute failed: {e}"))?;
        }
        let actual_v = ep_vol
            .GetMasterVolumeLevelScalar()
            .unwrap_or(volume)
            .clamp(0.0, 1.0);
        let actual_m = ep_vol
            .GetMute()
            .map(|b| b.as_bool())
            .unwrap_or(muted.unwrap_or(false));
        Ok((actual_v, actual_m))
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
        let now = Instant::now();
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
                let Some((_exe, exe_key)) = cached_process_exe(pid, now) else {
                    continue;
                };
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

#[cfg(test)]
mod tests {
    use super::get_endpoint_volume;

    #[test]
    fn endpoint_volume_read_default_succeeds() {
        let (vol, _muted) = get_endpoint_volume("default").expect("read default endpoint volume");
        assert!((0.0..=1.0).contains(&vol), "unexpected scalar volume: {vol}");
    }
}
