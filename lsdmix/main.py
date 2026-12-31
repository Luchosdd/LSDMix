"""LSDMix application entrypoint: FastAPI server + Rust DSP daemon + Tray + Ephemeral UI."""

from __future__ import annotations

import argparse
import atexit
import ctypes
from ctypes import wintypes
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import uvicorn

from lsdmix.flyout_window import QuickVolumeFlyout
from lsdmix.server import create_app
from lsdmix.service import LSDMixService
from lsdmix.tray import LSDMixTray, export_app_ico
from lsdmix.paths import get_app_root, get_data_dir, get_ui_launch_cmd
from lsdmix.ui_window import WINDOW_TITLE

HOST = "127.0.0.1"
PORT = 18820


def _ensure_stdio_for_pythonw() -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_dir = get_data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "lsdmix.log"
        mode = "w" if (log_path.exists() and log_path.stat().st_size > 1_000_000) else "a"
        log_file = open(log_path, mode, encoding="utf-8", buffering=1)
    except Exception:
        log_file = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log_file  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = log_file  # type: ignore[assignment]


_ensure_stdio_for_pythonw()


def _focus_existing_ui_window() -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
        user32.FindWindowW.restype = wintypes.HWND
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _wait_for_server(url: str, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=0.6) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def _acquire_single_instance_mutex() -> Any:
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, "Local\\LSDMix_SingleInstance_Mutex_v1")
    if not handle:
        return None
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle


def restore_audio_emergency(
    show_dialog: bool = True,
    state_path: Path | None = None,
) -> dict[str, int]:
    """Restore any live or persisted apps still routed to LSDMix virtual buses back to default."""
    import json
    from lsdmix.app_router import WindowsAppRouter, clear_persisted_endpoints_for_devices
    from lsdmix.config import STATE_FILE
    from lsdmix.engine_client import DEFAULT_ENGINE_BIN
    from lsdmix.sessions import list_audio_sessions

    target_state = state_path if state_path is not None else STATE_FILE
    dev_cfg: dict[str, Any] = {}
    if target_state.is_file():
        try:
            raw_state = json.loads(target_state.read_text(encoding="utf-8"))
            if isinstance(raw_state, dict):
                dev_cfg = raw_state.get("devices") or {}
        except Exception:
            dev_cfg = {}

    master_low = str(dev_cfg.get("master_output_device", "") or "").strip().lower()
    vbus_ids = {
        str(v).strip().lower()
        for v in (dev_cfg.get("bus_devices") or {}).values()
        if v and str(v).strip()
    }
    if master_low:
        vbus_ids.discard(master_low)

    live_restored = 0
    reg_cleared = 0

    if vbus_ids:
        router = WindowsAppRouter()
        try:
            if router.available:
                try:
                    sessions = list_audio_sessions(DEFAULT_ENGINE_BIN)
                except Exception:
                    sessions = []
                seen_pids: set[int] = set()
                for sess in sessions:
                    for pid in sess.get("pids", []):
                        if pid in seen_pids:
                            continue
                        seen_pids.add(pid)
                        try:
                            cur_ep = router.get_process_render_endpoint(pid)
                            if cur_ep and cur_ep.lower() in vbus_ids:
                                if router.set_process_render_endpoint(pid, None):
                                    live_restored += 1
                        except Exception:
                            pass
        finally:
            try:
                router.close()
            except Exception:
                pass

        try:
            reg_cleared = clear_persisted_endpoints_for_devices(vbus_ids)
        except Exception:
            reg_cleared = 0

    if show_dialog and sys.platform == "win32":
        if not vbus_ids:
            msg = (
                f"No se encontraron cables virtuales de LSDMix en:\n{target_state}\n\n"
                "Si alguna app quedó sin sonido, podés ir a Windows → Configuración → "
                "Sistema → Sonido → Mezclador de volumen y pulsar «Restablecer»."
            )
        else:
            msg = (
                "Audio restaurado a tus dispositivos predeterminados de Windows.\n\n"
                f"• Apps activas restauradas: {live_restored}\n"
                f"• Entradas persistentes limpiadas del Registro: {reg_cleared}\n\n"
                "Si tenías una pestaña o juego en pausa, al darle play o reabrirlo ya "
                "debería sonar por tus auriculares normales."
            )
        try:
            ctypes.WinDLL("user32", use_last_error=False).MessageBoxW(
                0, msg, "LSDMix — Restauración de Audio", 0x40
            )
        except Exception:
            pass

    return {
        "virtual_buses": len(vbus_ids),
        "live_restored": live_restored,
        "registry_cleared": reg_cleared,
    }


class _WindowsShutdownWatcher:
    """Zero-CPU hidden top-level window listening for WM_QUERYENDSESSION / WM_ENDSESSION."""

    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010
    WM_QUERYENDSESSION = 0x0011
    WM_ENDSESSION = 0x0016
    WM_QUIT = 0x0012

    def __init__(self, on_shutdown: Any) -> None:
        self._on_shutdown = on_shutdown
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._hwnd: int = 0
        self._ready = threading.Event()
        self._triggered = False
        self._trigger_lock = threading.Lock()
        self._wndproc_ref: Any = None
        self._wc_ref: Any = None

    def _trigger_once(self) -> None:
        with self._trigger_lock:
            if self._triggered:
                return
            self._triggered = True
        try:
            self._on_shutdown()
        except Exception:
            pass

    def start(self) -> None:
        if sys.platform != "win32" or self._thread is not None:
            return
        self._triggered = False
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._loop, name="LSDMixShutdownHook", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout=1.5)

    def stop(self) -> None:
        if sys.platform != "win32" or self._thread is None:
            return
        hwnd = self._hwnd
        tid = self._thread_id
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if hwnd:
            try:
                user32.PostMessageW.argtypes = (
                    wintypes.HWND,
                    wintypes.UINT,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                )
                user32.PostMessageW.restype = wintypes.BOOL
                user32.PostMessageW(hwnd, self.WM_CLOSE, 0, 0)
            except Exception:
                pass
        elif tid:
            try:
                user32.PostThreadMessageW(tid, self.WM_QUIT, 0, 0)
            except Exception:
                pass
        self._thread.join(timeout=1.0)
        self._thread = None
        self._hwnd = 0
        self._thread_id = 0

    def _loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        lresult_t = ctypes.c_ssize_t
        wparam_t = ctypes.c_size_t
        lparam_t = ctypes.c_ssize_t
        wndproc_t = ctypes.WINFUNCTYPE(lresult_t, wintypes.HWND, wintypes.UINT, wparam_t, lparam_t)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_t),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wparam_t, lparam_t)
        user32.DefWindowProcW.restype = lresult_t
        user32.RegisterClassW.argtypes = (ctypes.POINTER(WNDCLASSW),)
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = (
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        )
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = (wintypes.HWND,)
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = (
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        )
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.DispatchMessageW.restype = lresult_t
        user32.PostQuitMessage.argtypes = (ctypes.c_int,)
        user32.PostQuitMessage.restype = None
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def _wndproc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
            if msg == self.WM_QUERYENDSESSION:
                self._trigger_once()
                return 1
            if msg == self.WM_ENDSESSION:
                if wparam:
                    self._trigger_once()
                return 0
            if msg == self.WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == self.WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = wndproc_t(_wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "LSDMixShutdownWatcherClass"

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        self._wc_ref = wc

        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            self._ready.set()
            return

        # Must be a top-level hidden window (hwndParent=None) to receive WM_QUERYENDSESSION
        hwnd = user32.CreateWindowExW(
            0, cls_name, "LSDMixShutdownWatcher", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        self._hwnd = int(hwnd) if hwnd else 0
        self._thread_id = int(kernel32.GetCurrentThreadId())
        self._ready.set()
        if not self._hwnd:
            return

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


class LSDMixApplication:
    def __init__(self, host: str = HOST, port: int = PORT, open_ui: bool = True) -> None:
        self.host = host
        self.port = port
        self.url = f"http://{host}:{port}"
        self.open_ui_on_start = open_ui
        self.service = LSDMixService()
        self.app = create_app(
            self.service,
            on_open_main=self.open_window,
            on_request_quit=self.quit,
        )
        self._ui_proc: subprocess.Popen[Any] | None = None
        self._flyout = QuickVolumeFlyout(service=self.service, on_open_main=self.open_window)
        self._ui_lock = threading.Lock()
        self._uvicorn_server: uvicorn.Server | None = None
        self._tray: LSDMixTray | None = None
        self._shutdown_watcher = _WindowsShutdownWatcher(self.service.restore_routes_on_shutdown)

    def open_window(self) -> None:
        with self._ui_lock:
            if _focus_existing_ui_window():
                return
            if self._ui_proc is not None and self._ui_proc.poll() is None:
                return
            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            self._ui_proc = subprocess.Popen(
                get_ui_launch_cmd(self.url),
                cwd=str(get_app_root()),
                creationflags=creationflags,
            )

    def toggle_flyout(self) -> None:
        self._flyout.toggle()

    def quit(self) -> None:
        self._shutdown_watcher.stop()
        self._flyout.stop()
        with self._ui_lock:
            if self._ui_proc is not None and self._ui_proc.poll() is None:
                try:
                    self._ui_proc.terminate()
                except Exception:
                    pass
            self._ui_proc = None
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True
        self.service.stop()
        if self._tray is not None:
            self._tray.stop()

    def run(self) -> int:
        # Single-instance guard via Win32 Named Mutex + port check
        mutex = _acquire_single_instance_mutex()
        if mutex is None or _is_port_in_use(self.host, self.port):
            if self.open_ui_on_start and not _focus_existing_ui_window():
                creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                subprocess.Popen(
                    get_ui_launch_cmd(self.url),
                    cwd=str(get_app_root()),
                    creationflags=creationflags,
                )
            return 0
        self._mutex_handle = mutex
        self._shutdown_watcher.start()
        atexit.register(self.service.restore_routes_on_shutdown)
        try:
            signal.signal(signal.SIGTERM, lambda _sig, _frm: self.quit())
        except Exception:
            pass

        ico_path = get_app_root() / "app.ico"
        if not ico_path.exists():
            try:
                export_app_ico(ico_path)
            except Exception:
                pass

        uv_cfg = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            log_config=None,
            access_log=False,
        )
        self._uvicorn_server = uvicorn.Server(uv_cfg)
        srv_thread = threading.Thread(target=self._uvicorn_server.run, daemon=True)
        srv_thread.start()

        self._flyout.start()
        self.service.start()
        try:
            from lsdmix.autostart import sync_autostart_path_if_enabled

            sync_autostart_path_if_enabled(
                minimized=bool(
                    self.service.store.state.get("settings", {}).get("start_minimized", True)
                )
            )
        except Exception:
            pass

        should_open_ui = self.open_ui_on_start and not bool(
            self.service.store.state.get("settings", {}).get("start_minimized", False)
        )
        if should_open_ui:
            threading.Thread(
                target=lambda: (_wait_for_server(self.url) and self.open_window()),
                daemon=True,
            ).start()

        self._tray = LSDMixTray(
            service=self.service,
            on_open=self.open_window,
            on_quit=self.quit,
            on_toggle_flyout=self.toggle_flyout,
        )
        try:
            self._tray.run()
        except KeyboardInterrupt:
            self.quit()
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LSDMix — Clean Multi-Bus Audio Mixer & DSP")
    parser.add_argument("--minimized", action="store_true", help="Start directly in system tray")
    parser.add_argument("--port", type=int, default=PORT, help="Local API port (default 18820)")
    parser.add_argument("--ui", type=str, default="", help="Internal: launch ephemeral UI window for URL")
    parser.add_argument(
        "--restore-audio",
        action="store_true",
        help="Restore apps still routed to LSDMix virtual buses back to Windows default and exit",
    )
    parser.add_argument(
        "--silent",
        action="store_true",
        help="Suppress confirmation dialog when running --restore-audio",
    )
    args = parser.parse_args(argv)

    if args.restore_audio:
        restore_audio_emergency(show_dialog=not args.silent)
        return 0

    if args.ui:
        from lsdmix.ui_window import main as ui_main

        return ui_main([args.ui])

    app = LSDMixApplication(host=HOST, port=args.port, open_ui=not args.minimized)
    return app.run()


if __name__ == "__main__":
    sys.exit(main())
