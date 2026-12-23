//! Dynamic runtime loader for NVIDIA Maxine Audio Effects SDK (`NVAudioEffects.dll`).
//!
//! Uses Win32 `LoadLibraryExW` + `GetProcAddress` with zero compile-time CUDA/SDK dependencies:
//!   - Consumes 0 MB of VRAM unless explicitly selected by the user!
//!   - When the user switches away to a CPU engine (e.g. DeepFilterNet 3 before launching a heavy AAA game),
//!     `Drop` calls `NvAFX_DestroyEffect` so GPU VRAM is freed immediately!
//!   - Supports `"denoiser"`, `"dereverb_denoiser"`, and `"studio_voice"` (when present in SDK models).

use serde::{Deserialize, Serialize};
use std::ffi::{c_char, c_int, c_uint, c_void, CString};
use std::path::PathBuf;
use windows::Win32::Foundation::{FreeLibrary, HMODULE};
use windows::Win32::System::LibraryLoader::{
    GetProcAddress, LoadLibraryExW, LOAD_WITH_ALTERED_SEARCH_PATH,
};
use windows_core::{PCSTR, PCWSTR};

const NVAFX_STATUS_OK: c_int = 0;
const FRAME_LEN: usize = 480; // 10 ms @ 48 kHz

type NvAFXHandle = *mut c_void;
type CreateEffectFn = unsafe extern "C" fn(*const c_char, *mut NvAFXHandle) -> c_int;
type DestroyEffectFn = unsafe extern "C" fn(NvAFXHandle) -> c_int;
type SetStringFn = unsafe extern "C" fn(NvAFXHandle, *const c_char, *const c_char) -> c_int;
type SetFloatFn = unsafe extern "C" fn(NvAFXHandle, *const c_char, f32) -> c_int;
type SetU32Fn = unsafe extern "C" fn(NvAFXHandle, *const c_char, c_uint) -> c_int;
type LoadFn = unsafe extern "C" fn(NvAFXHandle) -> c_int;
type RunFn =
    unsafe extern "C" fn(NvAFXHandle, *mut *const f32, *mut *mut f32, c_uint, c_uint) -> c_int;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum NvidiaEffectMode {
    Denoiser,
    DereverbDenoiser,
    StudioVoice,
}

impl Default for NvidiaEffectMode {
    fn default() -> Self {
        Self::Denoiser
    }
}

impl NvidiaEffectMode {
    pub fn sdk_name(self) -> &'static str {
        match self {
            Self::Denoiser => "denoiser",
            Self::DereverbDenoiser => "dereverb_denoiser",
            Self::StudioVoice => "studio_voice",
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct NvidiaSdkProbe {
    pub available: bool,
    pub dll_path: Option<String>,
    pub available_effects: Vec<String>,
}

fn candidate_sdk_dirs() -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if let Ok(env_dir) = std::env::var("NVAFX_SDK_DIR") {
        dirs.push(PathBuf::from(env_dir));
    }
    dirs.push(PathBuf::from(
        r"C:\Program Files\NVIDIA Corporation\NVIDIA Audio Effects SDK",
    ));
    dirs.push(PathBuf::from(
        r"C:\Program Files\NVIDIA Corporation\NVIDIA Broadcast",
    ));
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            dirs.push(parent.join("nvafx"));
        }
    }
    dirs
}

pub fn probe_nvidia_sdk(custom_dll_path: Option<&str>) -> NvidiaSdkProbe {
    let dll_path = resolve_dll_path(custom_dll_path);
    let Some(dll) = dll_path else {
        return NvidiaSdkProbe {
            available: false,
            dll_path: None,
            available_effects: Vec::new(),
        };
    };

    let mut effects = Vec::new();
    if let Some(parent) = dll.parent() {
        let models_dir = parent.join("models");
        for eff in ["denoiser", "dereverb_denoiser", "studio_voice"] {
            let trt = models_dir.join(format!("{eff}_48k.trtpkg"));
            if trt.is_file() {
                effects.push(eff.to_string());
            }
        }
    }

    NvidiaSdkProbe {
        available: !effects.is_empty(),
        dll_path: Some(dll.to_string_lossy().to_string()),
        available_effects: effects,
    }
}

fn resolve_dll_path(custom_dll_path: Option<&str>) -> Option<PathBuf> {
    if let Some(p) = custom_dll_path.filter(|s| !s.trim().is_empty()) {
        let pb = PathBuf::from(p);
        if pb.is_file() {
            return Some(pb);
        }
        let candidate = pb.join("NVAudioEffects.dll");
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    for dir in candidate_sdk_dirs() {
        let candidate = dir.join("NVAudioEffects.dll");
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

pub struct NvidiaMaxineEngine {
    module: HMODULE,
    handle: NvAFXHandle,
    destroy_fn: DestroyEffectFn,
    set_float_fn: SetFloatFn,
    run_fn: RunFn,
    #[allow(dead_code)]
    mode: NvidiaEffectMode,
    applied_intensity: i32,
}

unsafe impl Send for NvidiaMaxineEngine {}

impl NvidiaMaxineEngine {
    pub fn try_new(
        #[allow(dead_code)]
    mode: NvidiaEffectMode,
        strength: f32,
        custom_dll_path: Option<&str>,
    ) -> Result<Self, String> {
        let dll_path = resolve_dll_path(custom_dll_path).ok_or_else(|| {
            "No se encontró NVAudioEffects.dll (NVIDIA Audio Effects SDK no instalado)".to_string()
        })?;

        let parent = dll_path
            .parent()
            .ok_or_else(|| "Ruta de DLL inválida".to_string())?;
        let eff_name = mode.sdk_name();
        let model_file = parent.join("models").join(format!("{eff_name}_48k.trtpkg"));

        // Fall back to standard denoiser_48k.trtpkg if studio_voice/dereverb model isn't installed
        let (final_mode, final_model) = if model_file.is_file() {
            (mode, model_file)
        } else {
            let fallback = parent.join("models").join("denoiser_48k.trtpkg");
            if fallback.is_file() {
                (NvidiaEffectMode::Denoiser, fallback)
            } else {
                return Err(format!(
                    "No se encontró el modelo TensorRT en {}",
                    model_file.display()
                ));
            }
        };

        unsafe {
            let wide: Vec<u16> = dll_path
                .to_string_lossy()
                .encode_utf16()
                .chain(std::iter::once(0))
                .collect();
            let module = LoadLibraryExW(
                PCWSTR(wide.as_ptr()),
                None,
                LOAD_WITH_ALTERED_SEARCH_PATH,
            )
            .map_err(|e| format!("LoadLibraryExW NVAudioEffects.dll falló: {e}"))?;

            let get_proc = |symbol: &[u8]| -> Result<*const c_void, String> {
                GetProcAddress(module, PCSTR(symbol.as_ptr()))
                    .map(|f| f as *const c_void)
                    .ok_or_else(|| {
                        format!(
                            "Símbolo faltante en NVAudioEffects.dll: {}",
                            String::from_utf8_lossy(symbol)
                        )
                    })
            };

            let create_fn: CreateEffectFn =
                std::mem::transmute(get_proc(b"NvAFX_CreateEffect\0")?);
            let destroy_fn: DestroyEffectFn =
                std::mem::transmute(get_proc(b"NvAFX_DestroyEffect\0")?);
            let set_string_fn: SetStringFn =
                std::mem::transmute(get_proc(b"NvAFX_SetString\0")?);
            let set_float_fn: SetFloatFn = std::mem::transmute(get_proc(b"NvAFX_SetFloat\0")?);
            let set_u32_fn: Option<SetU32Fn> = GetProcAddress(module, PCSTR(b"NvAFX_SetU32\0".as_ptr()))
                .map(|f| std::mem::transmute(f as *const c_void));
            let load_fn: LoadFn = std::mem::transmute(get_proc(b"NvAFX_Load\0")?);
            let run_fn: RunFn = std::mem::transmute(get_proc(b"NvAFX_Run\0")?);

            let c_eff = CString::new(final_mode.sdk_name()).unwrap();
            let mut handle: NvAFXHandle = std::ptr::null_mut();
            let st = create_fn(c_eff.as_ptr(), &mut handle);
            if st != NVAFX_STATUS_OK || handle.is_null() {
                let _ = FreeLibrary(module);
                return Err(format!("NvAFX_CreateEffect falló (status {st})"));
            }

            let c_model_key = CString::new("model_path").unwrap();
            let c_model_val =
                CString::new(final_model.to_string_lossy().as_bytes()).map_err(|e| e.to_string())?;
            if set_string_fn(handle, c_model_key.as_ptr(), c_model_val.as_ptr()) != NVAFX_STATUS_OK
            {
                let _ = destroy_fn(handle);
                let _ = FreeLibrary(module);
                return Err("NvAFX_SetString(model_path) falló".to_string());
            }

            if let Some(set_u32) = set_u32_fn {
                let k_sr = CString::new("input_sample_rate").unwrap();
                let _ = set_u32(handle, k_sr.as_ptr(), 48000);
            }

            let k_int = CString::new("intensity_ratio").unwrap();
            let _ = set_float_fn(handle, k_int.as_ptr(), strength.clamp(0.0, 1.0));

            let load_st = load_fn(handle);
            if load_st != NVAFX_STATUS_OK {
                let _ = destroy_fn(handle);
                let _ = FreeLibrary(module);
                return Err(format!(
                    "NvAFX_Load falló (status {load_st} — verificá que el SDK corresponda a tu arquitectura RTX)"
                ));
            }

            Ok(Self {
                module,
                handle,
                destroy_fn,
                set_float_fn,
                run_fn,
                mode: final_mode,
                applied_intensity: (strength.clamp(0.0, 1.0) * 100.0).round() as i32,
            })
        }
    }

    #[allow(dead_code)]
    pub fn mode(&self) -> NvidiaEffectMode {
        self.mode
    }

    pub fn set_strength(&mut self, strength: f32) {
        let pct = (strength.clamp(0.0, 1.0) * 100.0).round() as i32;
        if pct != self.applied_intensity {
            unsafe {
                if let Ok(k_int) = CString::new("intensity_ratio") {
                    let _ = (self.set_float_fn)(
                        self.handle,
                        k_int.as_ptr(),
                        strength.clamp(0.0, 1.0),
                    );
                }
            }
            self.applied_intensity = pct;
        }
    }

    pub fn process_frame(&mut self, input: &[f32], output: &mut [f32]) -> bool {
        if input.len() < FRAME_LEN || output.len() < FRAME_LEN {
            return false;
        }
        unsafe {
            let mut in_ptrs: [*const f32; 1] = [input.as_ptr()];
            let mut out_ptrs: [*mut f32; 1] = [output.as_mut_ptr()];
            let st = (self.run_fn)(
                self.handle,
                in_ptrs.as_mut_ptr(),
                out_ptrs.as_mut_ptr(),
                FRAME_LEN as c_uint,
                1,
            );
            if st != NVAFX_STATUS_OK || !output[..FRAME_LEN].iter().all(|s| s.is_finite()) {
                output[..FRAME_LEN].copy_from_slice(&input[..FRAME_LEN]);
                return false;
            }
            true
        }
    }
}

impl Drop for NvidiaMaxineEngine {
    fn drop(&mut self) {
        unsafe {
            if !self.handle.is_null() {
                let _ = (self.destroy_fn)(self.handle);
                self.handle = std::ptr::null_mut();
            }
            if !self.module.is_invalid() {
                let _ = FreeLibrary(self.module);
            }
        }
    }
}
