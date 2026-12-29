"""Per-application Windows 10/11 audio endpoint router via IAudioPolicyConfigFactory.

Uses the undocumented Windows Runtime activation factory ``Windows.Media.Internal.AudioPolicyConfig``
(same mechanism used by EarTrumpet, OpenChatMix, and Windows Settings -> Volume Mixer) in pure
``ctypes`` with zero external dependencies.
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_int, c_uint32, c_ulong, c_void_p, c_wchar_p
import subprocess
import sys
import threading
from typing import Any

if sys.platform == "win32":
    import winreg
else:
    winreg = None  # type: ignore[assignment]

HRESULT = ctypes.c_long

# EDataFlow
E_RENDER = 0
E_CAPTURE = 1

# ERole
E_CONSOLE = 0
E_MULTIMEDIA = 1
E_COMMUNICATIONS = 2

MODERN_BUILD_THRESHOLD = 21390
DEVICE_PREFIX = "\\\\?\\SWD#MMDEVAPI#"
RENDER_SUFFIX = "#{e6327cad-dcec-4949-ae8a-991e976a79d2}"
CAPTURE_SUFFIX = "#{2eef81be-33fa-4800-9670-1cd474972c3f}"


class GUID(Structure):
    _fields_ = [
        ("Data1", c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# Windows 10 >= 21390 & Windows 11 IID: {ab3d4648-e242-459f-b02f-541c70306324}
IID_AUDIO_POLICY_MODERN = GUID(
    0xAB3D4648,
    0xE242,
    0x459F,
    (ctypes.c_ubyte * 8)(0xB0, 0x2F, 0x54, 0x1C, 0x70, 0x30, 0x63, 0x24),
)

# Older Windows 10 IID: {2a59116d-6c4f-45e0-a74f-707e3fef9258}
IID_AUDIO_POLICY_LEGACY = GUID(
    0x2A59116D,
    0x6C4F,
    0x45E0,
    (ctypes.c_ubyte * 8)(0xA7, 0x4F, 0x70, 0x7E, 0x3F, 0xEF, 0x92, 0x58),
)


class OSVERSIONINFOW(Structure):
    _fields_ = [
        ("dwOSVersionInfoSize", c_uint32),
        ("dwMajorVersion", c_uint32),
        ("dwMinorVersion", c_uint32),
        ("dwBuildNumber", c_uint32),
        ("dwPlatformId", c_uint32),
        ("szCSDVersion", ctypes.c_wchar * 128),
    ]


def get_windows_build() -> int:
    ntdll = ctypes.WinDLL("ntdll", use_last_error=False)
    ver = OSVERSIONINFOW()
    ver.dwOSVersionInfoSize = ctypes.sizeof(OSVERSIONINFOW)
    if ntdll.RtlGetVersion(byref(ver)) == 0:
        return int(ver.dwBuildNumber)
    return 22621


# Vtable indices on IAudioPolicyConfigFactory (inherits IInspectable: 6 methods 0..5,
# followed by 19 methods 6..24, then Set/Get/Clear at 25, 26, 27)
VTBL_RELEASE = 2
VTBL_SET_PERSISTED_ENDPOINT = 25
VTBL_GET_PERSISTED_ENDPOINT = 26
VTBL_CLEAR_ALL_ENDPOINTS = 27


class WindowsAppRouter:
    """Routes running Windows processes (by PID) to specific audio endpoints."""

    def __init__(self) -> None:
        self._combase = ctypes.WinDLL("combase", use_last_error=False)
        self._setup_prototypes()
        self._thread_local = threading.local()
        self._factory = c_void_p(None)
        self._init_factory()

    def _ensure_thread_init(self) -> None:
        if not getattr(self._thread_local, "ro_init", False):
            # RO_INIT_MULTITHREADED = 1 (ignore RPC_E_CHANGED_MODE = 0x80010106)
            self._combase.RoInitialize(1)
            self._thread_local.ro_init = True

    def _setup_prototypes(self) -> None:
        self._combase.RoInitialize.argtypes = [c_uint32]
        self._combase.RoInitialize.restype = HRESULT

        self._combase.WindowsCreateString.argtypes = [c_wchar_p, c_uint32, POINTER(c_void_p)]
        self._combase.WindowsCreateString.restype = HRESULT

        self._combase.WindowsDeleteString.argtypes = [c_void_p]
        self._combase.WindowsDeleteString.restype = HRESULT

        self._combase.WindowsGetStringRawBuffer.argtypes = [c_void_p, POINTER(c_uint32)]
        self._combase.WindowsGetStringRawBuffer.restype = c_wchar_p

        self._combase.RoGetActivationFactory.argtypes = [c_void_p, POINTER(GUID), POINTER(c_void_p)]
        self._combase.RoGetActivationFactory.restype = HRESULT

    def _create_hstring(self, text: str) -> c_void_p:
        hs = c_void_p(None)
        hr = self._combase.WindowsCreateString(text, len(text), byref(hs))
        if hr < 0:
            raise OSError(f"WindowsCreateString failed: 0x{hr & 0xFFFFFFFF:08X}")
        return hs

    def _delete_hstring(self, hs: c_void_p) -> None:
        if hs and hs.value:
            self._combase.WindowsDeleteString(hs)

    def _init_factory(self) -> None:
        self._ensure_thread_init()
        self._set_fn: Any = None
        self._get_fn: Any = None
        self._rel_fn: Any = None
        cls_name = "Windows.Media.Internal.AudioPolicyConfig"
        hs_cls = self._create_hstring(cls_name)
        try:
            iid = (
                IID_AUDIO_POLICY_MODERN
                if get_windows_build() >= MODERN_BUILD_THRESHOLD
                else IID_AUDIO_POLICY_LEGACY
            )
            factory = c_void_p(None)
            hr = self._combase.RoGetActivationFactory(hs_cls, byref(iid), byref(factory))
            if hr >= 0 and factory.value:
                self._factory = factory
                self._set_fn = self._vtable_func(
                    VTBL_SET_PERSISTED_ENDPOINT,
                    HRESULT,
                    c_uint32,
                    c_int,
                    c_int,
                    c_void_p,
                )
                self._get_fn = self._vtable_func(
                    VTBL_GET_PERSISTED_ENDPOINT,
                    HRESULT,
                    c_uint32,
                    c_int,
                    c_int,
                    POINTER(c_void_p),
                )
                self._rel_fn = self._vtable_func(VTBL_RELEASE, c_ulong)
        finally:
            self._delete_hstring(hs_cls)

    @property
    def available(self) -> bool:
        return bool(self._factory and self._factory.value)

    def _vtable_func(self, slot: int, restype: Any, *argtypes: Any) -> Any:
        if not self.available:
            raise RuntimeError("IAudioPolicyConfigFactory is not available on this system")
        vtbl_ptr = ctypes.cast(self._factory, POINTER(POINTER(c_void_p))).contents
        fn_addr = vtbl_ptr[slot]
        proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
        return proto(fn_addr)

    def set_process_render_endpoint(self, pid: int, endpoint_id: str | None) -> bool:
        """Route ``pid`` audio playback to ``endpoint_id`` (or reset to Windows default if None/empty)."""
        if not self.available or not self._set_fn or pid <= 0:
            return False

        self._ensure_thread_init()
        hs_dev = c_void_p(None)
        if endpoint_id:
            full_path = f"{DEVICE_PREFIX}{endpoint_id}{RENDER_SUFFIX}"
            hs_dev = self._create_hstring(full_path)

        try:
            hr_console = self._set_fn(self._factory, pid, E_RENDER, E_CONSOLE, hs_dev)
            hr_multi = self._set_fn(self._factory, pid, E_RENDER, E_MULTIMEDIA, hs_dev)
            if not endpoint_id:
                try:
                    self._set_fn(self._factory, pid, E_RENDER, E_COMMUNICATIONS, hs_dev)
                except Exception:
                    pass
            return hr_console >= 0 and hr_multi >= 0
        finally:
            self._delete_hstring(hs_dev)

    def get_process_render_endpoint(self, pid: int) -> str | None:
        """Return currently persisted render MMDevice ID for ``pid`` (or None if using default)."""
        if not self.available or not self._get_fn or pid <= 0:
            return None

        self._ensure_thread_init()
        hs_out = c_void_p(None)
        hr = self._get_fn(self._factory, pid, E_RENDER, E_MULTIMEDIA, byref(hs_out))
        if hr < 0 or not hs_out.value:
            return None
        try:
            length = c_uint32(0)
            raw = self._combase.WindowsGetStringRawBuffer(hs_out, byref(length))
            if not raw:
                return None
            val = str(raw)
            if val.startswith(DEVICE_PREFIX) and val.endswith(RENDER_SUFFIX):
                return val[len(DEVICE_PREFIX) : -len(RENDER_SUFFIX)]
            return val
        finally:
            self._delete_hstring(hs_out)

    def close(self) -> None:
        if self.available:
            if self._rel_fn:
                self._rel_fn(self._factory)
            self._factory = c_void_p(None)
            self._set_fn = None
            self._get_fn = None
            self._rel_fn = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def clear_persisted_endpoints_for_devices(
    endpoint_ids: set[str],
    reg_subkey: str = r"Software\Microsoft\Multimedia\Audio\DefaultEndpoint",
) -> int:
    """Remove persisted per-app render endpoint overrides pointing at any of ``endpoint_ids``."""
    if sys.platform != "win32" or winreg is None:
        return 0
    targets = {e.strip().lower() for e in endpoint_ids if e and e.strip()}
    if not targets:
        return 0

    render_suffix_low = RENDER_SUFFIX.lower()
    cleared = 0
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_subkey, 0, winreg.KEY_READ) as root:
            subkey_names: list[str] = []
            idx = 0
            while True:
                try:
                    subkey_names.append(winreg.EnumKey(root, idx))
                    idx += 1
                except OSError:
                    break
    except OSError:
        return 0

    for sub_name in subkey_names:
        sub_path = f"{reg_subkey}\\{sub_name}"
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, sub_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
            ) as sub:
                values: list[tuple[str, Any, int]] = []
                vidx = 0
                while True:
                    try:
                        values.append(winreg.EnumValue(sub, vidx))
                        vidx += 1
                    except OSError:
                        break
                for name, val, _vtype in values:
                    if name not in ("000_000", "001_000", "002_000") or not isinstance(val, str):
                        continue
                    vlow = val.lower()
                    if render_suffix_low in vlow and any(t in vlow for t in targets):
                        try:
                            winreg.DeleteValue(sub, name)
                            cleared += 1
                        except OSError:
                            continue
                        try:
                            winreg.DeleteValue(sub, f"{name}_p")
                        except (FileNotFoundError, OSError):
                            pass
        except OSError:
            continue
    return cleared


def list_running_processes_by_name(name_substrings: list[str]) -> list[tuple[int, str]]:
    """Find running (PID, exe_name) pairs matching any case-insensitive substring."""
    out = subprocess.check_output(
        ["tasklist", "/FO", "CSV", "/NH"],
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    matches: list[tuple[int, str]] = []
    targets = [s.lower() for s in name_substrings]
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2:
            exe = parts[0]
            try:
                pid = int(parts[1])
            except ValueError:
                continue
            exe_low = exe.lower()
            if any(t in exe_low for t in targets):
                matches.append((pid, exe))
    return matches
