"""Native Win32 RegisterHotKey manager for LSDMix (0% idle CPU, zero keyboard hooks).

Uses only user32.RegisterHotKey + GetMessageW on a dedicated daemon thread:
  - 100% anti-cheat / Riot Vanguard safe (no WH_KEYBOARD_LL hooks).
  - Supports hot-reload of bindings at runtime via PostThreadMessageW.
  - Reports any OS registration conflicts (e.g. combo already owned by another app).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import queue
import sys
import threading
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP_RELOAD = 0x8001

# Virtual-key table for friendly combo strings (e.g. "Ctrl+Alt+Up", "Ctrl+Shift+M", "F9")
VK_MAP: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord("0") + d for d in range(10)},
    **{f"F{n}": 0x6F + n for n in range(1, 25)},
    **{f"NUMPAD{d}": 0x60 + d for d in range(10)},
    "NUMPADADD": 0x6B,
    "NUMPAD+": 0x6B,
    "NUMPADSUB": 0x6D,
    "NUMPAD-": 0x6D,
    "NUMPADMUL": 0x6A,
    "NUMPAD*": 0x6A,
    "NUMPADDIV": 0x6F,
    "NUMPAD/": 0x6F,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "SPACE": 0x20,
    "ENTER": 0x0D,
    "TAB": 0x09,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "PLUS": 0xBB,
    "MINUS": 0xBD,
    ",": 0xBC,
    ".": 0xBE,
    "MEDIA_PLAY": 0xB3,
    "MEDIA_NEXT": 0xB0,
    "MEDIA_PREV": 0xB1,
    "VOLUME_UP": 0xAF,
    "VOLUME_DOWN": 0xAE,
    "VOLUME_MUTE": 0xAD,
}

MOD_NAME_MAP: dict[str, int] = {
    "CTRL": MOD_CONTROL,
    "CONTROL": MOD_CONTROL,
    "ALT": MOD_ALT,
    "SHIFT": MOD_SHIFT,
    "WIN": MOD_WIN,
    "META": MOD_WIN,
}


def parse_hotkey_combo(combo: str) -> tuple[int, int] | None:
    """Parse a combo string like 'Ctrl+Alt+Up' into (modifiers, vk). Returns None if invalid."""
    if not combo or not isinstance(combo, str):
        return None
    norm = combo.strip().replace("Numpad+", "NumpadAdd").replace("NUMPAD+", "NumpadAdd")
    parts = [p.strip().upper() for p in norm.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    vk: int | None = None
    for part in parts:
        if part in MOD_NAME_MAP:
            mods |= MOD_NAME_MAP[part]
        elif part in VK_MAP:
            vk = VK_MAP[part]
        else:
            return None

    if vk is None:
        return None
    return (mods, vk)


_BEEP_QUEUE: queue.Queue[bool] = queue.Queue(maxsize=4)
_BEEP_THREAD_LOCK = threading.Lock()
_BEEP_THREAD_STARTED = False


def _beep_worker() -> None:
    while True:
        muted = _BEEP_QUEUE.get()
        try:
            import winsound

            if muted:
                winsound.Beep(440, 75)
            else:
                winsound.Beep(780, 65)
        except Exception:
            pass


def play_mic_beep(muted: bool) -> None:
    """Play a subtle non-blocking confirmation tone on a single reusable worker thread."""
    if sys.platform != "win32":
        return
    global _BEEP_THREAD_STARTED
    if not _BEEP_THREAD_STARTED:
        with _BEEP_THREAD_LOCK:
            if not _BEEP_THREAD_STARTED:
                threading.Thread(target=_beep_worker, name="LSDMixBeepWorker", daemon=True).start()
                _BEEP_THREAD_STARTED = True
    try:
        _BEEP_QUEUE.put_nowait(bool(muted))
    except queue.Full:
        pass


class GlobalHotkeyManager:
    """Manages Win32 RegisterHotKey bindings on a dedicated zero-CPU message-loop thread."""

    def __init__(self, on_action: Callable[[str], None]) -> None:
        self._on_action = on_action
        self._lock = threading.Lock()
        self._enabled = False
        self._bindings: dict[str, str] = {}
        self._conflicts: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._worker_thread: threading.Thread | None = None
        self._action_q: queue.Queue[str | None] = queue.Queue(maxsize=32)
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._running = False

    def _action_worker(self) -> None:
        while True:
            action = self._action_q.get()
            if action is None:
                break
            try:
                self._on_action(action)
            except Exception:
                pass

    def start(self, enabled: bool, bindings: dict[str, str]) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            self._enabled = bool(enabled)
            self._bindings = dict(bindings or {})
            if self._running:
                self._signal_reload_locked()
                return
            self._running = True
            self._ready.clear()
            self._action_q = queue.Queue(maxsize=32)
            self._worker_thread = threading.Thread(
                target=self._action_worker, name="LSDMixHotkeyWorker", daemon=True
            )
            self._worker_thread.start()
            self._thread = threading.Thread(target=self._loop, name="LSDMixHotkeys", daemon=True)
            self._thread.start()
        self._ready.wait(timeout=2.0)

    def update(self, enabled: bool, bindings: dict[str, str]) -> dict[str, str]:
        with self._lock:
            self._enabled = bool(enabled)
            self._bindings = dict(bindings or {})
            if self._running:
                self._signal_reload_locked()
        # Give message loop a tiny moment to re-register and update conflicts
        if sys.platform == "win32" and self._running:
            import time

            time.sleep(0.04)
        with self._lock:
            return dict(self._conflicts)

    def get_conflicts(self) -> dict[str, str]:
        with self._lock:
            return dict(self._conflicts)

    def stop(self) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            if not self._running:
                return
            self._running = False
            tid = self._thread_id
        if tid:
            try:
                ctypes.WinDLL("user32", use_last_error=True).PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self._worker_thread is not None:
            try:
                self._action_q.put_nowait(None)
            except queue.Full:
                try:
                    self._action_q.get_nowait()
                    self._action_q.put_nowait(None)
                except Exception:
                    pass
            self._worker_thread.join(timeout=1.5)
            self._worker_thread = None

    def _signal_reload_locked(self) -> None:
        if self._thread_id:
            try:
                ctypes.WinDLL("user32", use_last_error=True).PostThreadMessageW(
                    self._thread_id, WM_APP_RELOAD, 0, 0
                )
            except Exception:
                pass

    def _loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = int(kernel32.GetCurrentThreadId())

        # Ensure thread message queue exists before signaling ready
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        id_to_action: dict[int, str] = {}

        def _unregister_all() -> None:
            for hk_id in list(id_to_action.keys()):
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
            id_to_action.clear()

        def _apply_bindings() -> None:
            _unregister_all()
            with self._lock:
                enabled = self._enabled
                bindings = dict(self._bindings)

            conflicts: dict[str, str] = {}
            if enabled:
                next_id = 1
                for action, combo in bindings.items():
                    if not combo or not str(combo).strip():
                        continue
                    parsed = parse_hotkey_combo(combo)
                    if parsed is None:
                        conflicts[action] = f"Combinación inválida: {combo}"
                        continue
                    mods, vk = parsed
                    # Allow key repeat for volume/chatmix adjustments; no-repeat for mute/toggle
                    is_toggle = (
                        action.endswith("_mute")
                        or action.endswith("_raw")
                        or action.startswith("preset_")
                        or action == "chatmix_center"
                    )
                    reg_mods = mods | (MOD_NOREPEAT if is_toggle else 0)
                    ok = user32.RegisterHotKey(None, next_id, reg_mods, vk)
                    if ok:
                        id_to_action[next_id] = action
                        next_id += 1
                    else:
                        conflicts[action] = f"{combo} ya está en uso por otra app"

            with self._lock:
                self._conflicts = conflicts

        _apply_bindings()
        self._ready.set()

        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            if msg.message == WM_APP_RELOAD:
                _apply_bindings()
            elif msg.message == WM_HOTKEY:
                action = id_to_action.get(int(msg.wParam))
                if action:
                    try:
                        self._action_q.put_nowait(action)
                    except queue.Full:
                        pass

        _unregister_all()
