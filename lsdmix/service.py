"""LSDMix core background service: supervises lsdmix-engine, app routing, and hotplug fallback."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
import math
import os
import sys
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable

from lsdmix import __version__
from lsdmix.app_router import WindowsAppRouter, clear_persisted_endpoints_for_devices
from lsdmix.autoeq import export_preset_to_apo, parse_autoeq_text
from lsdmix.autostart import is_autostart_enabled, set_autostart
from lsdmix.config import CHANNELS, OUTPUT_CHANNELS, ConfigStore
from lsdmix.diagnostics import build_diagnostic_report
from lsdmix.hotkeys import GlobalHotkeyManager, play_mic_beep
from lsdmix.engine_client import (
    DEFAULT_ENGINE_BIN,
    LSDMixEngineClient,
    get_endpoint_master_volume,
    list_audio_devices,
    preset_to_engine_eq,
    probe_engine_capabilities,
    set_endpoint_master_volume,
)
from lsdmix.paths import get_runtime_mode
from lsdmix.sessions import list_audio_sessions
from lsdmix.updates import (
    CHANGELOG,
    check_for_updates,
    download_and_verify_installer,
    spawn_detached_updater_helper,
)


def _is_pid_alive(pid: int) -> bool:
    """Return True if a Windows process with `pid` is still running (STILL_ACTIVE)."""
    if pid <= 0:
        return False
    if sys.platform != "win32":
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=False)
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = wintypes.DWORD(0)
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return True


def db_to_linear(db: float) -> float:
    return float(math.pow(10.0, max(-24.0, min(14.0, db)) / 20.0))


def _chatmix_multipliers(balance: float) -> tuple[float, float]:
    b = max(-1.0, min(1.0, float(balance)))
    if b < 0.0:
        return 1.0, max(0.0, 1.0 + b)
    if b > 0.0:
        return max(0.0, 1.0 - b), 1.0
    return 1.0, 1.0


class LSDMixService:
    """Thread-safe controller coordinating the Rust DSP engine, presets, and per-app routing."""

    def __init__(self, store: ConfigStore | None = None) -> None:
        self.store = store or ConfigStore()
        self._lock = threading.RLock()
        self._engine: LSDMixEngineClient | None = None
        self._router = WindowsAppRouter()
        self._stop_event = threading.Event()
        self._monitor_wakeup = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._direct_vol_event = threading.Event()
        self._direct_vol_thread: threading.Thread | None = None
        self._devices_cache: list[dict[str, Any]] = []
        self._last_seen_render_ids: set[str] = set()
        self._last_seen_capture_ids: set[str] = set()
        self._sessions_cache: list[dict[str, Any]] = []
        self._engine_capabilities: dict[str, Any] = {}
        self._routed_originals: dict[int, str | None] = {}
        self._last_fallback_vol_map: dict[str, tuple[float, bool]] = {}
        self._last_fallback_pids: dict[str, tuple[int, ...]] = {}
        self._presets_cache: dict[str | None, list[dict[str, Any]]] = {}
        self._engine_running: bool = False
        self._stopped: bool = False
        self._last_error: str | None = None
        self._update_status: dict[str, Any] | None = None
        self._update_install_lock = threading.Lock()
        self._update_install_state: dict[str, Any] = {
            "stage": "idle",
            "percent": 0,
            "message": "",
            "error": None,
        }
        self._telemetry_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._telemetry_consumers: set[str] = set()
        cur_eng = str(self.store.state.get("mic_dsp", {}).get("engine", "deepfilternet3") or "deepfilternet3")
        self._last_non_raw_engine: str = cur_eng if cur_eng != "raw" else "deepfilternet3"
        self._hotkeys = GlobalHotkeyManager(on_action=self._handle_hotkey_action)

    def add_telemetry_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._telemetry_listeners.append(cb)

    def remove_telemetry_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._telemetry_listeners = [c for c in self._telemetry_listeners if c is not cb]

    def set_telemetry_consumer(self, consumer: str, active: bool) -> None:
        """Enable engine telemetry (80 ms) only while a visual UI or Flyout is open; pause (0 ms) in idle."""
        with self._lock:
            was_active = bool(self._telemetry_consumers)
            if active:
                self._telemetry_consumers.add(consumer)
            else:
                self._telemetry_consumers.discard(consumer)
            now_active = bool(self._telemetry_consumers)
            eng = self._engine if self._engine_running else None
            if eng is not None and (now_active != was_active or active):
                eng.set_telemetry_rate(80 if now_active else 0)
                if not now_active and consumer == "ws":
                    eng.send_command({"cmd": "mic_test", "action": "release_idle"})
        if consumer == "ws" and active:
            self._monitor_wakeup.set()

    def refresh_devices(self) -> list[dict[str, Any]]:
        try:
            devs = self._fetch_devices()
        except Exception as exc:
            self._last_error = f"Error enumerando dispositivos: {exc}"
            return self._devices_cache
        caps = probe_engine_capabilities(
            DEFAULT_ENGINE_BIN,
            self.store.state.get("mic_dsp", {}).get("nvidia_dll_path"),
        )
        with self._lock:
            self._devices_cache = devs
            self._last_seen_render_ids = {d["id"] for d in devs if d.get("direction") == "render"}
            self._last_seen_capture_ids = {d["id"] for d in devs if d.get("direction") == "capture"}
            self._remember_device_names_locked(devs)
            self._engine_capabilities = caps
            self.store.ensure_device_defaults(devs)
        return devs

    def _build_mic_dsp_payload(self) -> dict[str, Any]:
        st = self.store.state
        mic_ch = st["mixer"]["channels"]["mic"]
        mic_dsp = st["mic_dsp"]
        preset = self.store.get_preset_by_id(mic_ch["active_preset_id"], "mic")
        engine_name = str(mic_dsp.get("engine") or ("deepfilternet3" if mic_dsp.get("ai_denoise_enabled", True) else "none"))
        if engine_name == "raw":
            # Full raw mic: unload AI/Silero, disable Gate/Compressor/Boost/EQ without losing saved sliders
            return {
                "bypass_all": True,
                "engine": "none",
                "nvidia_mode": str(mic_dsp.get("nvidia_mode", "denoiser")),
                "nvidia_dll_path": mic_dsp.get("nvidia_dll_path") or None,
                "ai_denoise_enabled": False,
                "ai_strength": 0.0,
                "post_filter_beta": 0.0,
                "gate_enabled": False,
                "silero_vad_enabled": False,
                "vad_sensitivity": float(mic_dsp.get("vad_sensitivity", 0.45)),
                "gate_threshold_db": float(mic_dsp.get("gate_threshold_db", -47.0)),
                "compressor_enabled": False,
                "volume": min(4.0, max(0.0, float(mic_ch["volume"]))),
                "muted": bool(mic_ch.get("muted", False)),
                "eq_preset": preset_to_engine_eq(preset),
            }
        linear_gain = float(mic_ch["volume"]) * db_to_linear(float(mic_dsp.get("gain_db", 0.0)))
        ai_enabled = engine_name != "none"
        return {
            "bypass_all": bool(mic_dsp.get("bypass_all", False)),
            "engine": engine_name,
            "nvidia_mode": str(mic_dsp.get("nvidia_mode", "denoiser")),
            "nvidia_dll_path": mic_dsp.get("nvidia_dll_path") or None,
            "ai_denoise_enabled": ai_enabled,
            "ai_strength": float(mic_dsp.get("ai_strength", 0.95)),
            "post_filter_beta": float(mic_dsp.get("post_filter_beta", 0.015)),
            "gate_enabled": bool(mic_dsp.get("gate_enabled", True)),
            "silero_vad_enabled": bool(mic_dsp.get("silero_vad_enabled", True)),
            "vad_sensitivity": float(mic_dsp.get("vad_sensitivity", 0.45)),
            "gate_threshold_db": float(mic_dsp.get("gate_threshold_db", -47.0)),
            "compressor_enabled": bool(mic_dsp.get("compressor_enabled", False)),
            "volume": min(4.0, max(0.0, linear_gain)),
            "muted": bool(mic_ch.get("muted", False)),
            "eq_preset": preset_to_engine_eq(preset),
        }

    def _build_engine_config(self) -> dict[str, Any]:
        st = self.store.state
        dev_cfg = st["devices"]
        mixer = st["mixer"]
        bus_devs = dev_cfg.get("bus_devices", {})
        master_dev = dev_cfg.get("master_output_device", "")

        buses: list[dict[str, Any]] = []
        seen_vdevs: set[str] = set()
        for ch in OUTPUT_CHANNELS:
            vdev = bus_devs.get(ch, "")
            if not vdev or vdev == master_dev or vdev in seen_vdevs:
                continue
            seen_vdevs.add(vdev)
            ch_cfg = mixer["channels"][ch]
            preset = self.store.get_preset_by_id(ch_cfg["active_preset_id"], ch)
            buses.append(
                {
                    "id": ch,
                    "virtual_device": vdev,
                    "volume": float(ch_cfg["volume"]),
                    "muted": bool(ch_cfg["muted"]),
                    "preset": preset_to_engine_eq(preset),
                }
            )

        mic_dsp = st["mic_dsp"]
        mic_source = dev_cfg.get("mic_source_device", "")
        vmic_render = dev_cfg.get("mic_virtual_render_device", "")

        mic_cfg = None
        if mic_dsp.get("enabled", True) and mic_source:
            mic_cfg = {
                "enabled": True,
                "source_device": mic_source,
                "virtual_mic_render_device": vmic_render if vmic_render and vmic_render != master_dev else None,
                "sidetone_enabled": bool(mic_dsp.get("sidetone_enabled", False)),
                "sidetone_volume": float(mic_dsp.get("sidetone_volume", 0.85)),
                "dsp": self._build_mic_dsp_payload(),
            }

        return {
            "master_output_device": master_dev,
            "master_volume": float(mixer.get("master_volume", 1.0)),
            "master_muted": bool(mixer.get("master_muted", False)),
            "chatmix_balance": float(mixer.get("chatmix_balance", 0.0)),
            "buses": buses,
            "mic": mic_cfg,
        }

    def start(self) -> None:
        self._stopped = False
        # Warm start fast-path: if saved bindings exist, spawn lsdmix-engine ONCE and fetch
        # devices over its live stdio pipe instead of spawning --list-devices + --probe-engines first.
        has_saved_master = bool(self.store.state.get("devices", {}).get("master_output_device"))
        if has_saved_master:
            with self._lock:
                self._engine_capabilities = probe_engine_capabilities(
                    DEFAULT_ENGINE_BIN,
                    self.store.state.get("mic_dsp", {}).get("nvidia_dll_path"),
                )
            self.restart_engine()
            if self._engine_running:
                self.refresh_devices()
            else:
                self.refresh_devices()
                self.restart_engine()
        else:
            self.refresh_devices()
            self.restart_engine()
        hk = self.store.state.get("hotkeys", {})
        self._hotkeys.start(bool(hk.get("enabled", False)), dict(hk.get("bindings", {})))
        self._stop_event.clear()
        self._monitor_wakeup.clear()
        self._direct_vol_event.clear()
        self._direct_vol_thread = threading.Thread(
            target=self._direct_volume_worker_loop, name="LSDMixDirectVol", daemon=True
        )
        self._direct_vol_thread.start()
        self._monitor_thread = threading.Thread(
            target=self._background_monitor_loop, name="LSDMixMonitor", daemon=True
        )
        self._monitor_thread.start()
        if bool(self.store.state.get("settings", {}).get("auto_check_updates", False)):
            threading.Thread(
                target=self._auto_check_updates_once,
                name="LSDMixUpdateCheck",
                daemon=True,
            ).start()
        self._emit_event({"type": "state", "data": self.get_snapshot()})

    def _auto_check_updates_once(self) -> None:
        if self._stop_event.wait(4.0):
            return
        try:
            self.check_for_updates(broadcast=True)
        except Exception:
            pass

    def check_for_updates(self, broadcast: bool = True) -> dict[str, Any]:
        res = check_for_updates(__version__)
        with self._lock:
            self._update_status = res
        if broadcast:
            self._emit_event({"type": "state", "data": self.get_snapshot()})
        return res

    def start_one_click_update(
        self,
        on_request_quit: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Download, SHA-256 verify, and apply the latest Setup.exe silently (installed mode only)."""
        if get_runtime_mode() != "installed":
            raise ValueError(
                "La actualización en 1 clic solo está disponible en el modo instalado. "
                "En modo portable descargá el archivo .zip desde GitHub."
            )
        with self._lock:
            upd = dict(self._update_status or {})
        if not upd.get("ok") or not upd.get("update_available"):
            raise ValueError("Primero buscá actualizaciones para confirmar que hay una nueva versión.")
        if not upd.get("installer_asset") or not upd.get("checksums_asset"):
            raise ValueError(
                "El release no contiene LSDMix_Setup.exe o SHA256SUMS.txt. Podés descargarlo manualmente desde GitHub."
            )

        with self._update_install_lock:
            cur_stage = self._update_install_state.get("stage", "idle")
            if cur_stage in ("downloading_checksum", "downloading", "verifying", "verified", "launching"):
                raise ValueError("Ya hay una descarga de actualización en curso.")
            self._update_install_state = {
                "stage": "downloading_checksum",
                "percent": 2,
                "message": "Preparando descarga segura...",
                "error": None,
            }
            initial_state = dict(self._update_install_state)

        self._emit_event({"type": "update_progress", "data": initial_state})

        def _on_progress(prog: dict[str, Any]) -> None:
            with self._update_install_lock:
                self._update_install_state = dict(prog)
                payload = dict(self._update_install_state)
            self._emit_event({"type": "update_progress", "data": payload})

        def _worker() -> None:
            try:
                installer_path, work_dir = download_and_verify_installer(upd, on_progress=_on_progress)
                _on_progress(
                    {
                        "stage": "launching",
                        "percent": 100,
                        "message": "Cerrando LSDMix e instalando actualización...",
                        "error": None,
                    }
                )
                spawn_detached_updater_helper(
                    installer_path=installer_path,
                    parent_pid=os.getpid(),
                    relaunch_exe=Path(sys.executable).resolve(),
                    work_dir=work_dir,
                )
                time.sleep(0.25)
                if on_request_quit is not None:
                    on_request_quit()
            except Exception as exc:
                err_state = {
                    "stage": "error",
                    "percent": 0,
                    "message": "",
                    "error": str(exc),
                }
                with self._update_install_lock:
                    self._update_install_state = dict(err_state)
                self._emit_event({"type": "update_progress", "data": err_state})

        threading.Thread(target=_worker, name="LSDMixUpdater", daemon=True).start()
        return {"ok": True, "state": initial_state}

    def get_diagnostic_report(self) -> str:
        return build_diagnostic_report(self.get_snapshot())

    def restart_engine(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.stop()
                self._engine = None
            self._engine_running = False
            self._last_error = None
            self._last_fallback_vol_map.clear()
            self._last_fallback_pids.clear()

            cfg = self._build_engine_config()
            if not cfg["master_output_device"] or (not cfg["buses"] and not cfg["mic"]):
                self._sync_master_from_windows_locked()
                return

            client = LSDMixEngineClient(
                config=cfg,
                engine_bin=DEFAULT_ENGINE_BIN,
                on_telemetry=self._on_engine_telemetry,
            )
            try:
                client.start(timeout=12.0)
                self._engine = client
                self._engine_running = True
                if self._telemetry_consumers:
                    client.set_telemetry_rate(80)
                self._sync_master_from_windows_locked()
            except Exception as exc:
                self._last_error = str(exc)
                self._engine_running = False
                self._sync_master_from_windows_locked()

    def _sync_master_from_windows_locked(self) -> None:
        res: tuple[float, bool] | None = None
        if self._engine is not None and self._engine_running:
            try:
                res = self._engine.request_master_volume(timeout=0.5)
            except Exception:
                res = None
        if res is None:
            master_dev = str(self.store.state.get("devices", {}).get("master_output_device", "") or "")
            if master_dev:
                res = get_endpoint_master_volume(master_dev, DEFAULT_ENGINE_BIN)
        if res is not None:
            vol, muted = res
            self.store.state["mixer"]["master_volume"] = round(max(0.0, min(1.0, float(vol))), 3)
            self.store.state["mixer"]["master_muted"] = bool(muted)

    def sync_master_volume(self) -> None:
        """Public helper to pull the live Windows master volume into RAM."""
        with self._lock:
            self._sync_master_from_windows_locked()

    def _emit_event(self, payload: dict[str, Any]) -> None:
        listeners = list(self._telemetry_listeners)
        for cb in listeners:
            try:
                cb(payload)
            except Exception:
                pass

    def _on_engine_telemetry(self, tel: dict[str, Any]) -> None:
        if "master_volume" in tel:
            try:
                mx = self.store.state.get("mixer")
                if isinstance(mx, dict):
                    mx["master_volume"] = round(max(0.0, min(1.0, float(tel["master_volume"]))), 3)
                    mx["master_muted"] = bool(tel.get("master_muted", mx.get("master_muted", False)))
            except Exception:
                pass
        if not self._telemetry_listeners:
            return
        self._emit_event({"type": "telemetry", "data": tel})

    def _fetch_sessions(self) -> list[dict[str, Any]]:
        eng = self._engine
        if eng is not None and self._engine_running:
            return eng.request_sessions(timeout=1.5)
        return list_audio_sessions(DEFAULT_ENGINE_BIN)

    def _background_monitor_loop(self) -> None:
        last_sessions = 0.0
        last_devices = 0.0
        last_prune = time.monotonic()

        while not self._stop_event.is_set():
            now = time.monotonic()
            ui_open = "ws" in self._telemetry_consumers
            sess_interval = 1.5 if ui_open else 6.0
            auto_fb = bool(self.store.state.get("settings", {}).get("auto_fallback", True))
            dev_interval = 3.0 if ui_open else (4.5 if auto_fb else 15.0)
            prune_interval = 30.0

            try:
                if now - last_sessions >= sess_interval:
                    sessions = self._fetch_sessions()
                    with self._lock:
                        self._sessions_cache = sessions
                        self._sync_app_routing_locked(sessions)
                    last_sessions = time.monotonic()

                if now - last_devices >= dev_interval:
                    self._check_hardware_fallback()
                    last_devices = time.monotonic()

                if now - last_prune >= prune_interval:
                    self._prune_dead_routed_pids()
                    last_prune = time.monotonic()
            except Exception:
                pass

            after = time.monotonic()
            ui_open_now = "ws" in self._telemetry_consumers
            sess_int_now = 1.5 if ui_open_now else 6.0
            auto_fb_now = bool(self.store.state.get("settings", {}).get("auto_fallback", True))
            dev_int_now = 3.0 if ui_open_now else (4.5 if auto_fb_now else 15.0)
            wait_sec = min(
                max(0.2, sess_int_now - (after - last_sessions)),
                max(0.2, dev_int_now - (after - last_devices)),
                max(0.2, prune_interval - (after - last_prune)),
            )
            self._monitor_wakeup.wait(timeout=wait_sec)
            self._monitor_wakeup.clear()

    def _direct_volume_worker_loop(self) -> None:
        while not self._stop_event.is_set():
            self._direct_vol_event.wait()
            if self._stop_event.is_set():
                break
            # Coalesce rapid slider drags into a single smooth COM update (~30 Hz ceiling)
            if self._stop_event.wait(0.03):
                break
            self._direct_vol_event.clear()
            try:
                with self._lock:
                    self._apply_direct_bus_volumes_locked(self._sessions_cache)
            except Exception:
                pass

    def _schedule_direct_bus_volumes(self, channel: str | None = None) -> None:
        if channel in ("mic", "master"):
            return
        if channel in OUTPUT_CHANNELS:
            if self.store.state["devices"].get("bus_devices", {}).get(channel):
                return
        if not self.store.state.get("app_rules"):
            return
        if self._direct_vol_thread is not None and self._direct_vol_thread.is_alive():
            self._direct_vol_event.set()
        elif self._engine is not None:
            self._apply_direct_bus_volumes_locked(self._sessions_cache)

    def _prune_dead_routed_pids(self) -> None:
        with self._lock:
            pids = list(self._routed_originals.keys())
        dead = [pid for pid in pids if not _is_pid_alive(pid)]
        if dead:
            with self._lock:
                for pid in dead:
                    self._routed_originals.pop(pid, None)

    def _remember_device_names_locked(self, devs: list[dict[str, Any]]) -> bool:
        name_map: dict[str, str] = self.store.state.setdefault("device_names", {})
        updated = False
        for d in devs:
            did = d.get("id")
            dname = d.get("name")
            if did and dname and name_map.get(did) != dname:
                name_map[did] = dname
                updated = True
        return updated

    def _fetch_devices(self) -> list[dict[str, Any]]:
        eng = self._engine
        if eng is not None and self._engine_running:
            res = eng.request_devices(timeout=1.5)
            if res is not None:
                return res
        return list_audio_devices(DEFAULT_ENGINE_BIN)

    def _check_hardware_fallback(self) -> None:
        try:
            devs = self._fetch_devices()
        except Exception:
            return
        render_ids = {d["id"] for d in devs if d.get("direction") == "render"}
        capture_ids = {d["id"] for d in devs if d.get("direction") == "capture"}
        notify_snap: dict[str, Any] | None = None
        with self._lock:
            prev_r = self._last_seen_render_ids
            prev_c = self._last_seen_capture_ids
            topology_changed = bool(prev_r or prev_c) and (render_ids != prev_r or capture_ids != prev_c)
            new_renders = render_ids - prev_r if prev_r else set()
            new_captures = capture_ids - prev_c if prev_c else set()
            self._devices_cache = devs
            self._last_seen_render_ids = render_ids
            self._last_seen_capture_ids = capture_ids
            names_updated = self._remember_device_names_locked(devs)

            changed = False
            if self.store.state["settings"].get("auto_fallback", True):
                def _pick_switch(
                    cur_id: str, fallbacks: list[str], live_ids: set[str], newly_added: set[str]
                ) -> str | None:
                    if not fallbacks:
                        return None
                    preferred = next((fid for fid in fallbacks if fid in live_ids), None)
                    if not preferred or preferred == cur_id:
                        return None
                    cur_missing = cur_id not in live_ids
                    cur_rank = fallbacks.index(cur_id) if cur_id in fallbacks else len(fallbacks)
                    pref_rank = fallbacks.index(preferred)
                    higher_reconnected = (preferred in newly_added) and (pref_rank < cur_rank)
                    return preferred if (cur_missing or higher_reconnected) else None

                dev_cfg = self.store.state["devices"]
                next_master = _pick_switch(
                    dev_cfg.get("master_output_device", ""),
                    list(dev_cfg.get("fallback_output_devices", [])),
                    render_ids,
                    new_renders,
                )
                if next_master:
                    dev_cfg["master_output_device"] = next_master
                    changed = True

                next_mic = _pick_switch(
                    dev_cfg.get("mic_source_device", ""),
                    list(dev_cfg.get("fallback_mic_devices", [])),
                    capture_ids,
                    new_captures,
                )
                if next_mic:
                    dev_cfg["mic_source_device"] = next_mic
                    changed = True

            if changed:
                self.store.save()
                self.restart_engine()
                notify_snap = self.get_snapshot()
            elif topology_changed or names_updated:
                if names_updated:
                    self.store.save()
                notify_snap = self.get_snapshot()

        if notify_snap is not None:
            self._emit_event({"type": "state", "data": notify_snap})

    def _apply_direct_bus_volumes_locked(
        self, sessions: list[dict[str, Any]] | None = None, force: bool = False
    ) -> None:
        if not self.store.state["settings"].get("auto_route_apps", True):
            return
        rules: dict[str, str] = self.store.state.get("app_rules", {})
        if not rules:
            self._last_fallback_vol_map.clear()
            self._last_fallback_pids.clear()
            return
        bus_devs: dict[str, str] = self.store.state["devices"].get("bus_devices", {})
        mixer = self.store.state["mixer"]
        game_cmix, chat_cmix = _chatmix_multipliers(mixer.get("chatmix_balance", 0.0))

        fallback_vol_map: dict[str, tuple[float, bool]] = {}
        fallback_pids: dict[str, tuple[int, ...]] = {}
        target_sessions = self._sessions_cache if sessions is None else sessions

        for sess in target_sessions:
            exe_key = sess["exe_key"]
            bus_id = rules.get(exe_key)
            if not bus_id or bus_id not in OUTPUT_CHANNELS:
                continue
            if bus_devs.get(bus_id, ""):
                continue
            ch_cfg = mixer["channels"][bus_id]
            cmix = game_cmix if bus_id == "game" else (chat_cmix if bus_id == "chat" else 1.0)
            # Windows IAudioEndpointVolume handles Master attenuation natively (no double scaling)
            eff_vol = round(min(1.0, max(0.0, float(ch_cfg["volume"]) * cmix)), 3)
            fallback_vol_map[exe_key] = (eff_vol, bool(ch_cfg["muted"]))
            fallback_pids[exe_key] = tuple(sorted(int(p) for p in sess.get("pids", [])))

        if not fallback_vol_map:
            self._last_fallback_vol_map.clear()
            self._last_fallback_pids.clear()
            return

        if (
            self._engine is not None
            and (
                force
                or fallback_vol_map != self._last_fallback_vol_map
                or fallback_pids != self._last_fallback_pids
            )
        ):
            self._engine.set_session_volumes(fallback_vol_map)
            self._last_fallback_vol_map = dict(fallback_vol_map)
            self._last_fallback_pids = dict(fallback_pids)

    def _virtual_bus_ids_locked(self) -> set[str]:
        master_low = str(self.store.state["devices"].get("master_output_device", "") or "").strip().lower()
        ids = {
            str(v).strip().lower()
            for v in self.store.state["devices"].get("bus_devices", {}).values()
            if v and str(v).strip()
        }
        if master_low:
            ids.discard(master_low)
        return ids

    def _restore_all_routed_apps_locked(self) -> None:
        vbus_ids = self._virtual_bus_ids_locked()
        if self._engine is not None and self._engine_running:
            try:
                live_sessions = self._engine.request_sessions(timeout=0.6)
            except Exception:
                live_sessions = list(self._sessions_cache)
        else:
            live_sessions = list(self._sessions_cache)

        restored_pids: set[int] = set()
        for pid, prev_ep in list(self._routed_originals.items()):
            if not _is_pid_alive(pid):
                continue
            target = None if (prev_ep and prev_ep.lower() in vbus_ids) else prev_ep
            try:
                self._router.set_process_render_endpoint(pid, target)
            except Exception:
                pass
            restored_pids.add(pid)
        self._routed_originals.clear()

        if vbus_ids and self._router.available:
            for sess in live_sessions:
                for pid in sess.get("pids", []):
                    if pid in restored_pids or not _is_pid_alive(pid):
                        continue
                    try:
                        cur_ep = self._router.get_process_render_endpoint(pid)
                    except Exception:
                        continue
                    if cur_ep and cur_ep.lower() in vbus_ids:
                        try:
                            self._router.set_process_render_endpoint(pid, None)
                        except Exception:
                            pass
                        restored_pids.add(pid)

        if vbus_ids:
            try:
                clear_persisted_endpoints_for_devices(vbus_ids)
            except Exception:
                pass

    def _sync_app_routing_locked(self, sessions: list[dict[str, Any]]) -> None:
        if not self.store.state["settings"].get("auto_route_apps", True):
            return
        rules: dict[str, str] = self.store.state.get("app_rules", {})
        bus_devs: dict[str, str] = self.store.state["devices"].get("bus_devices", {})
        master_dev: str = self.store.state["devices"].get("master_output_device", "")
        vbus_ids = self._virtual_bus_ids_locked()

        for sess in sessions:
            exe_key = sess["exe_key"]
            bus_id = rules.get(exe_key)
            if not bus_id or bus_id not in OUTPUT_CHANNELS:
                continue

            target_vdev = bus_devs.get(bus_id, "")
            # If bus has a dedicated virtual cable, route there (DSP engine handles EQ + volume).
            # If bus is direct/Flat (no virtual cable), route directly to master physical output
            # so moving an app from Game -> Media immediately moves it off Game's EQ!
            desired_endpoint = target_vdev or master_dev
            if desired_endpoint and self._router.available:
                for pid in sess["pids"]:
                    cur_ep = self._router.get_process_render_endpoint(pid)
                    if cur_ep != desired_endpoint:
                        if pid not in self._routed_originals:
                            orig = None if (cur_ep and cur_ep.lower() in vbus_ids) else cur_ep
                            self._routed_originals[pid] = orig
                        self._router.set_process_render_endpoint(pid, desired_endpoint)
                    elif desired_endpoint.lower() in vbus_ids and pid not in self._routed_originals:
                        # App arrived already persisted on an LSDMix virtual cable; ensure exit resets it
                        self._routed_originals[pid] = None

        self._apply_direct_bus_volumes_locked(sessions)

    # --- Live Control Actions (called by FastAPI / WebSocket / KeyDeck / Tray) ---

    def set_channel_volume(self, channel: str, volume: float, muted: bool | None = None) -> dict[str, Any]:
        with self._lock:
            v = max(0.0, min(1.0, float(volume)))
            if channel == "master":
                self.store.state["mixer"]["master_volume"] = v
                if muted is not None:
                    self.store.state["mixer"]["master_muted"] = bool(muted)
                want_mute = bool(self.store.state["mixer"]["master_muted"]) if muted is not None else None
                if self._engine and self._engine_running:
                    self._engine.set_master_volume(v, want_mute)
                else:
                    master_dev = str(self.store.state.get("devices", {}).get("master_output_device", "") or "")
                    if master_dev:
                        set_endpoint_master_volume(master_dev, v, want_mute, DEFAULT_ENGINE_BIN)
            elif channel in CHANNELS:
                ch_cfg = self.store.state["mixer"]["channels"][channel]
                ch_cfg["volume"] = v
                if muted is not None:
                    ch_cfg["muted"] = bool(muted)
                if self._engine:
                    if channel == "mic":
                        self._engine.set_mic_config(self._build_mic_dsp_payload())
                    elif self.store.state["devices"]["bus_devices"].get(channel):
                        self._engine.set_bus_volume(channel, v, bool(ch_cfg["muted"]))
            else:
                raise ValueError(f"Unknown channel: {channel}")
            self.store.save_debounced()
            self._schedule_direct_bus_volumes(channel)
            return self.get_snapshot()

    def preview_channel_eq(self, channel: str, preset: dict[str, Any]) -> None:
        """Push live EQ edits directly to the DSP engine in RAM without overwriting presets on disk."""
        if channel not in CHANNELS:
            raise ValueError(f"Unknown channel: {channel}")
        with self._lock:
            if not self._engine:
                return
            if channel == "mic":
                payload = self._build_mic_dsp_payload()
                payload["eq_preset"] = preset_to_engine_eq(preset)
                self._engine.set_mic_config(payload)
            elif self.store.state["devices"]["bus_devices"].get(channel):
                self._engine.set_bus_preset(channel, preset)

    def set_chatmix(self, balance: float) -> dict[str, Any]:
        with self._lock:
            b = max(-1.0, min(1.0, float(balance)))
            self.store.state["mixer"]["chatmix_balance"] = round(b, 3)
            if self._engine:
                self._engine.set_chatmix(b)
            self.store.save_debounced()
            self._schedule_direct_bus_volumes(None)
            return self.get_snapshot()

    def set_channel_preset(self, channel: str, preset_id: str) -> dict[str, Any]:
        if channel not in CHANNELS:
            raise ValueError(f"Unknown channel: {channel}")
        with self._lock:
            preset = self.store.get_preset_by_id(preset_id, channel)
            self.store.state["mixer"]["channels"][channel]["active_preset_id"] = preset["id"]
            if self._engine:
                if channel == "mic":
                    self._engine.set_mic_config(self._build_mic_dsp_payload())
                elif self.store.state["devices"]["bus_devices"].get(channel):
                    self._engine.set_bus_preset(channel, preset)
            self.store.save()
            return self.get_snapshot()

    def update_mic_dsp(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            mic_dsp = self.store.state["mic_dsp"]
            restart_needed = False
            if "enabled" in updates and bool(updates["enabled"]) != bool(mic_dsp.get("enabled", True)):
                restart_needed = True

            for key in (
                "enabled",
                "bypass_all",
                "engine",
                "nvidia_mode",
                "nvidia_dll_path",
                "ai_denoise_enabled",
                "ai_strength",
                "post_filter_beta",
                "gate_enabled",
                "silero_vad_enabled",
                "vad_sensitivity",
                "gate_threshold_db",
                "compressor_enabled",
                "gain_db",
                "sidetone_enabled",
                "sidetone_volume",
            ):
                if key in updates:
                    mic_dsp[key] = updates[key]

            if "engine" in updates:
                eng_val = str(updates["engine"] or "none")
                mic_dsp["ai_denoise_enabled"] = eng_val not in ("none", "raw")
                if eng_val != "raw":
                    self._last_non_raw_engine = eng_val
                if eng_val == "raw":
                    mic_dsp["bypass_all"] = False
            elif "ai_denoise_enabled" in updates:
                if not updates["ai_denoise_enabled"]:
                    mic_dsp["engine"] = "none"
                elif mic_dsp.get("engine") in ("none", "raw"):
                    mic_dsp["engine"] = "deepfilternet3"

            self.store.save()
            if restart_needed:
                self.restart_engine()
            elif self._engine:
                self._engine.set_mic_config(self._build_mic_dsp_payload())
                if "sidetone_enabled" in updates or "sidetone_volume" in updates:
                    self._engine.set_sidetone(
                        bool(mic_dsp.get("sidetone_enabled", False)),
                        float(mic_dsp.get("sidetone_volume", 0.85)),
                    )
            return self.get_snapshot()

    # --- Custom Microphone Profiles ---

    def _capture_current_mic_profile_settings_locked(self) -> dict[str, Any]:
        mic_dsp = self.store.state["mic_dsp"]
        mic_ch = self.store.state["mixer"]["channels"]["mic"]
        engine_name = str(
            mic_dsp.get("engine")
            or ("deepfilternet3" if mic_dsp.get("ai_denoise_enabled", True) else "none")
        )
        return {
            "engine": engine_name,
            "nvidia_mode": str(mic_dsp.get("nvidia_mode", "denoiser")),
            "ai_strength": round(float(mic_dsp.get("ai_strength", 0.95)), 2),
            "post_filter_beta": round(float(mic_dsp.get("post_filter_beta", 0.015)), 3),
            "gate_enabled": bool(mic_dsp.get("gate_enabled", True)),
            "gate_threshold_db": float(mic_dsp.get("gate_threshold_db", -47.0)),
            "silero_vad_enabled": bool(mic_dsp.get("silero_vad_enabled", True)),
            "vad_sensitivity": round(float(mic_dsp.get("vad_sensitivity", 0.45)), 2),
            "compressor_enabled": bool(mic_dsp.get("compressor_enabled", False)),
            "gain_db": round(float(mic_dsp.get("gain_db", 2.0)), 1),
            "eq_preset_id": str(mic_ch.get("active_preset_id") or ""),
        }

    def save_mic_profile(
        self,
        name: str,
        profile_id: str | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()[:48]
        if not clean_name:
            raise ValueError("El nombre del perfil no puede estar vacío")
        with self._lock:
            profiles: list[dict[str, Any]] = self.store.state.setdefault("mic_profiles", [])
            if settings is not None:
                base = self._capture_current_mic_profile_settings_locked()
                for k in base:
                    if k in settings:
                        base[k] = settings[k]
                captured = base
            else:
                captured = self._capture_current_mic_profile_settings_locked()

            entry: dict[str, Any] | None = None
            if profile_id:
                for p in profiles:
                    if p.get("id") == profile_id:
                        p["name"] = clean_name
                        p["settings"] = captured
                        entry = p
                        break
            if entry is None:
                new_id = f"micprof_{uuid.uuid4().hex[:10]}"
                entry = {"id": new_id, "name": clean_name, "settings": captured}
                profiles.append(entry)

            self.store.state["active_mic_profile_id"] = entry["id"]
            self.store.save()
            return {"profile": entry, "state": self.get_snapshot()}

    def apply_mic_profile(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            profiles: list[dict[str, Any]] = self.store.state.get("mic_profiles", [])
            target = next((p for p in profiles if p.get("id") == profile_id), None)
            if target is None:
                raise ValueError(f"Perfil de micrófono no encontrado: {profile_id}")
            s = target.get("settings") or {}
            mic_dsp = self.store.state["mic_dsp"]
            engine_name = str(s.get("engine", "deepfilternet3"))
            if engine_name not in ("rnnoise", "deepfilternet3", "dpdfnet", "nvidia_maxine", "none", "raw"):
                engine_name = "deepfilternet3"
            mic_dsp["bypass_all"] = False
            mic_dsp["engine"] = engine_name
            mic_dsp["ai_denoise_enabled"] = engine_name not in ("none", "raw")
            for key in (
                "nvidia_mode",
                "ai_strength",
                "post_filter_beta",
                "gate_enabled",
                "gate_threshold_db",
                "silero_vad_enabled",
                "vad_sensitivity",
                "compressor_enabled",
                "gain_db",
            ):
                if key in s:
                    mic_dsp[key] = s[key]

            eq_id = s.get("eq_preset_id")
            if eq_id:
                resolved_preset = self.store.get_preset_by_id(str(eq_id), "mic")
                self.store.state["mixer"]["channels"]["mic"]["active_preset_id"] = resolved_preset["id"]

            self.store.state["active_mic_profile_id"] = profile_id
            self.store.save()
            if self._engine:
                self._engine.set_mic_config(self._build_mic_dsp_payload())
            snap = self.get_snapshot()
        self._emit_event({"type": "state", "data": snap})
        return snap

    def rename_mic_profile(self, profile_id: str, new_name: str) -> dict[str, Any]:
        clean_name = str(new_name or "").strip()[:48]
        if not clean_name:
            raise ValueError("El nombre del perfil no puede estar vacío")
        with self._lock:
            profiles: list[dict[str, Any]] = self.store.state.get("mic_profiles", [])
            target = next((p for p in profiles if p.get("id") == profile_id), None)
            if target is None:
                raise ValueError(f"Perfil de micrófono no encontrado: {profile_id}")
            target["name"] = clean_name
            self.store.save()
            return self.get_snapshot()

    def delete_mic_profile(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            profiles: list[dict[str, Any]] = self.store.state.get("mic_profiles", [])
            self.store.state["mic_profiles"] = [p for p in profiles if p.get("id") != profile_id]
            if self.store.state.get("active_mic_profile_id") == profile_id:
                self.store.state["active_mic_profile_id"] = None
            self.store.save()
            return self.get_snapshot()

    def assign_app_to_channel(self, exe_name: str, channel: str | None) -> dict[str, Any]:
        exe_key = exe_name.strip().lower()
        if not exe_key:
            raise ValueError("Empty executable name")
        if channel is not None and channel not in OUTPUT_CHANNELS:
            raise ValueError(f"Invalid output channel: {channel}")

        with self._lock:
            rules = self.store.state.setdefault("app_rules", {})
            if channel is None:
                rules.pop(exe_key, None)
                # Restore running PIDs of this app back to Windows default (never back to a virtual bus)
                vbus_ids = self._virtual_bus_ids_locked()
                for sess in self._sessions_cache:
                    if sess["exe_key"] == exe_key:
                        for pid in sess["pids"]:
                            prev = self._routed_originals.pop(pid, None)
                            if prev and prev.lower() in vbus_ids:
                                prev = None
                            self._router.set_process_render_endpoint(pid, prev)
            else:
                rules[exe_key] = channel
                self._sync_app_routing_locked(self._sessions_cache)
            self.store.save()
            return self.get_snapshot()

    def get_presets_cached(self, channel: str | None = None, q: str | None = None) -> dict[str, Any]:
        with self._lock:
            cached = self._presets_cache.get(channel)
            if cached is None:
                all_p = list(self.store.get_all_presets())
                if channel:
                    allowed = {channel, "game"} if channel in ("media", "aux") else {channel}
                    all_p = [p for p in all_p if p.get("channel") in allowed]
                all_p.sort(
                    key=lambda p: (
                        0 if (channel and p.get("channel") == channel) else 1,
                        0 if (p.get("name", "").strip().lower() == "predeterminado") else 1,
                        0 if p.get("is_custom") else 1,
                        0 if p.get("is_favorite") else 1,
                        p.get("name", "").lower(),
                    )
                )
                if channel:
                    deduped: list[dict[str, Any]] = []
                    seen_names: set[str] = set()
                    for p in all_p:
                        key = p.get("name", "").strip().lower()
                        if key in seen_names:
                            continue
                        seen_names.add(key)
                        deduped.append(p)
                    deduped.sort(
                        key=lambda p: (
                            0 if (p.get("name", "").strip().lower() == "predeterminado") else 1,
                            0 if p.get("is_favorite") else 1,
                            0 if p.get("is_custom") else 1,
                            0 if (p.get("channel") == channel) else 1,
                            p.get("name", "").lower(),
                        )
                    )
                    all_p = deduped
                else:
                    all_p.sort(
                        key=lambda p: (
                            0 if p.get("is_favorite") else 1,
                            0 if p.get("is_custom") else 1,
                            p.get("name", "").lower(),
                        )
                    )
                self._presets_cache[channel] = all_p
                cached = all_p

        if q:
            ql = q.strip().lower()
            filtered = [p for p in cached if ql in p.get("name", "").lower()]
            return {"count": len(filtered), "presets": filtered}
        return {"count": len(cached), "presets": cached}

    def save_preset(self, preset: dict[str, Any], activate: bool = True) -> dict[str, Any]:
        with self._lock:
            saved = self.store.upsert_preset(preset)
            self._presets_cache.clear()
            ch = saved.get("channel", "game")
            if activate and ch in CHANNELS:
                self.store.state["mixer"]["channels"][ch]["active_preset_id"] = saved["id"]
                if self._engine:
                    if ch == "mic":
                        self._engine.set_mic_config(self._build_mic_dsp_payload())
                    elif self.store.state["devices"]["bus_devices"].get(ch):
                        self._engine.set_bus_preset(ch, saved)
                self.store.save()
            return {"preset": saved, "state": self.get_snapshot()}

    def delete_preset(self, preset_id: str) -> dict[str, Any]:
        with self._lock:
            self.store.delete_preset(preset_id)
            self._presets_cache.clear()
            # Reassign any channel whose active preset was deleted to a valid fallback
            fallback_changed = False
            for ch in CHANNELS:
                ch_cfg = self.store.state["mixer"]["channels"].get(ch)
                if ch_cfg and ch_cfg.get("active_preset_id") == preset_id:
                    candidates = self.get_presets_cached(channel=ch)["presets"]
                    fallback = next(
                        (p for p in candidates if p.get("name", "").strip().lower() in ("predeterminado", "flat")),
                        candidates[0] if candidates else self.store.get_preset_by_id(f"builtin-flat-{ch}", ch),
                    )
                    ch_cfg["active_preset_id"] = fallback["id"]
                    fallback_changed = True
                    if self._engine:
                        if ch == "mic":
                            self._engine.set_mic_config(self._build_mic_dsp_payload())
                        elif self.store.state["devices"]["bus_devices"].get(ch):
                            self._engine.set_bus_preset(ch, fallback)
            if fallback_changed:
                self.store.save()
            return self.get_snapshot()

    def toggle_preset_favorite(self, preset_id: str, is_favorite: bool | None = None) -> dict[str, Any]:
        with self._lock:
            new_val = self.store.toggle_preset_favorite(preset_id, is_favorite=is_favorite)
            self._presets_cache.clear()
            return {"preset_id": preset_id, "is_favorite": new_val, "state": self.get_snapshot()}

    def rename_preset(self, preset_id: str, name: str) -> dict[str, Any]:
        with self._lock:
            updated = self.store.rename_preset(preset_id, name)
            self._presets_cache.clear()
            return {"preset": updated, "state": self.get_snapshot()}

    def clone_preset(
        self,
        preset_id: str,
        target_channel: str,
        name: str | None = None,
        activate: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            cloned = self.store.clone_preset(preset_id, target_channel, new_name=name)
            self._presets_cache.clear()
            if activate and target_channel in CHANNELS:
                self.store.state["mixer"]["channels"][target_channel]["active_preset_id"] = cloned["id"]
                if self._engine:
                    if target_channel == "mic":
                        self._engine.set_mic_config(self._build_mic_dsp_payload())
                    elif self.store.state["devices"]["bus_devices"].get(target_channel):
                        self._engine.set_bus_preset(target_channel, cloned)
                self.store.save()
            return {"preset": cloned, "state": self.get_snapshot()}

    def import_autoeq_preset(
        self,
        text: str,
        channel: str = "media",
        name: str | None = None,
        save: bool = False,
        activate: bool = True,
        channels: list[str] | None = None,
    ) -> dict[str, Any]:
        if channel not in CHANNELS:
            raise ValueError(f"Canal no válido: {channel}")
        parsed = parse_autoeq_text(text, channel=channel, default_name=name or "AutoEq Import")
        if not save:
            return parsed

        target_channels: list[str] = []
        if channels:
            for ch in channels:
                if ch not in CHANNELS:
                    raise ValueError(f"Canal no válido: {ch}")
                if ch not in target_channels:
                    target_channels.append(ch)
        if not target_channels:
            target_channels = [channel]

        saved_presets: list[dict[str, Any]] = []
        final_state: dict[str, Any] = {}
        for ch in target_channels:
            ch_preset = {**parsed["preset"], "channel": ch}
            ch_preset.pop("id", None)
            res = self.save_preset(ch_preset, activate=activate)
            saved_presets.append(res["preset"])
            final_state = res["state"]

        return {
            "preset": saved_presets[0],
            "presets": saved_presets,
            "channels": target_channels,
            "warnings": parsed["warnings"],
            "stats": parsed["stats"],
            "state": final_state,
        }

    def export_backup(self) -> dict[str, Any]:
        with self._lock:
            stamp = datetime.now().strftime("%Y%m%d")
            return {
                "filename": f"LSDMix_Backup_{stamp}.json",
                "backup": self.store.export_backup(),
            }

    def import_backup(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            summary = self.store.import_backup(payload)
            self._presets_cache.clear()
            cur_eng = str(self.store.state.get("mic_dsp", {}).get("engine", "deepfilternet3") or "deepfilternet3")
            if cur_eng != "raw":
                self._last_non_raw_engine = cur_eng

            if self._engine:
                mx = self.store.state["mixer"]
                self._engine.set_chatmix(float(mx.get("chatmix_balance", 0.0)))
                for ch in OUTPUT_CHANNELS:
                    ch_cfg = mx["channels"][ch]
                    self._engine.set_bus_volume(ch, float(ch_cfg["volume"]), bool(ch_cfg["muted"]))
                    if self.store.state["devices"]["bus_devices"].get(ch):
                        preset = self.store.get_preset_by_id(ch_cfg["active_preset_id"], ch)
                        self._engine.set_bus_preset(ch, preset)
                self._engine.set_mic_config(self._build_mic_dsp_payload())

            if self._sessions_cache:
                self._sync_app_routing_locked(self._sessions_cache)
                self._schedule_direct_bus_volumes(None)

            hk = self.store.state.get("hotkeys", {})
            hk_enabled = bool(hk.get("enabled", False))
            hk_bindings = dict(hk.get("bindings", {}))

        self._hotkeys.update(hk_enabled, hk_bindings)
        return {"summary": summary, "state": self.get_snapshot()}

    def export_preset_apo(self, preset_id: str, channel: str = "game") -> dict[str, str]:
        with self._lock:
            preset = self.store.get_preset_by_id(preset_id, channel)
            apo_text = export_preset_to_apo(preset)
            safe_name = "".join(
                ch if (ch.isalnum() or ch in ("-", "_")) else "_"
                for ch in (preset.get("name") or "LSDMix_Preset").strip()
            ).strip("_") or "LSDMix_Preset"
            return {"filename": f"{safe_name}.txt", "text": apo_text}

    def update_devices(self, device_updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            dev_cfg = self.store.state["devices"]
            needs_restart = False
            for key in ("master_output_device", "mic_source_device", "mic_virtual_render_device"):
                if key in device_updates:
                    dev_cfg[key] = str(device_updates[key] or "")
                    needs_restart = True
            if "fallback_output_devices" in device_updates and isinstance(
                device_updates["fallback_output_devices"], list
            ):
                dev_cfg["fallback_output_devices"] = device_updates["fallback_output_devices"]
            if "fallback_mic_devices" in device_updates and isinstance(
                device_updates["fallback_mic_devices"], list
            ):
                dev_cfg["fallback_mic_devices"] = device_updates["fallback_mic_devices"]
            if "bus_devices" in device_updates and isinstance(device_updates["bus_devices"], dict):
                for ch in OUTPUT_CHANNELS:
                    if ch in device_updates["bus_devices"]:
                        dev_cfg["bus_devices"][ch] = str(device_updates["bus_devices"][ch] or "")
                        needs_restart = True
            self.store.save()
            if needs_restart:
                self.restart_engine()
            return self.get_snapshot()

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        valid_themes = {"obsidian", "amoled", "nord", "espresso", "light"}
        with self._lock:
            st = self.store.state.setdefault("settings", {})
            bool_keys = (
                "onboarding_completed",
                "start_with_windows",
                "start_minimized",
                "auto_route_apps",
                "restore_routes_on_exit",
                "auto_fallback",
                "simple_mode",
                "auto_check_updates",
            )
            for key in bool_keys:
                if key in updates:
                    st[key] = bool(updates[key])

            if "last_seen_version" in updates:
                st["last_seen_version"] = str(updates["last_seen_version"] or "").strip()[:32]

            if "theme" in updates:
                t = str(updates["theme"] or "").strip().lower()
                if t in valid_themes:
                    st["theme"] = t

            if "start_with_windows" in updates or "start_minimized" in updates:
                want_start = bool(st.get("start_with_windows", False))
                want_min = bool(st.get("start_minimized", True))
                set_autostart(want_start, minimized=want_min)
                st["start_with_windows"] = is_autostart_enabled() if want_start else False

            self.store.save()
            snap = self.get_snapshot()

        self._emit_event({"type": "state", "data": snap})
        return snap

    def update_hotkeys(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            hk = self.store.state.setdefault(
                "hotkeys",
                {"enabled": False, "volume_step": 5, "mic_mute_beep": True, "bindings": {}},
            )
            if "enabled" in updates:
                hk["enabled"] = bool(updates["enabled"])
            if "mic_mute_beep" in updates:
                hk["mic_mute_beep"] = bool(updates["mic_mute_beep"])
            if "volume_step" in updates:
                try:
                    hk["volume_step"] = max(1, min(25, int(updates["volume_step"])))
                except Exception:
                    pass
            if "bindings" in updates and isinstance(updates["bindings"], dict):
                cleaned: dict[str, str] = {}
                for k, v in updates["bindings"].items():
                    s = str(v or "").strip()
                    if s:
                        cleaned[str(k)] = s
                hk["bindings"] = cleaned
            self.store.save()
            enabled = bool(hk.get("enabled", False))
            bindings = dict(hk.get("bindings", {}))

        self._hotkeys.update(enabled, bindings)
        return self.get_snapshot()

    def mic_test(self, action: str, duration_sec: float = 10.0) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        if act not in ("record", "play", "stop", "cancel"):
            raise ValueError(f"Acción inválida de prueba de mic: {act}")
        with self._lock:
            if not self._engine or not self._engine_running:
                raise RuntimeError("El motor de audio no está activo")
            self._engine.send_command(
                {
                    "cmd": "mic_test",
                    "action": act,
                    "duration_sec": max(1.0, min(15.0, float(duration_sec))),
                }
            )
            return {"ok": True, "action": act}

    def _handle_hotkey_action(self, action: str) -> None:
        """Execute a global hotkey action and broadcast updated state to UI/Flyout."""
        try:
            hk = self.store.state.get("hotkeys", {})
            step = max(1, min(25, int(hk.get("volume_step", 5)))) / 100.0
            snap: dict[str, Any] | None = None

            if action == "chatmix_game":
                cur = float(self.store.state["mixer"].get("chatmix_balance", 0.0))
                snap = self.set_chatmix(max(-1.0, round(cur - 0.10, 2)))
            elif action == "chatmix_chat":
                cur = float(self.store.state["mixer"].get("chatmix_balance", 0.0))
                snap = self.set_chatmix(min(1.0, round(cur + 0.10, 2)))
            elif action == "chatmix_center":
                snap = self.set_chatmix(0.0)
            elif action == "preset_game_cycle":
                game_all = self.get_presets_cached(channel="game")["presets"]
                pool = [p for p in game_all if p.get("is_favorite")]
                if len(pool) < 2:
                    pool = [p for p in game_all if p.get("is_custom")]
                if len(pool) >= 2:
                    cur_id = self.store.state["mixer"]["channels"]["game"]["active_preset_id"]
                    ids = [p["id"] for p in pool]
                    next_idx = (ids.index(cur_id) + 1) % len(ids) if cur_id in ids else 0
                    snap = self.set_channel_preset("game", ids[next_idx])
                    if hk.get("mic_mute_beep", True):
                        play_mic_beep(False)
            elif action == "mic_toggle_raw":
                cur_eng = str(self.store.state.get("mic_dsp", {}).get("engine", "deepfilternet3"))
                if cur_eng == "raw":
                    target_eng = self._last_non_raw_engine if self._last_non_raw_engine != "raw" else "deepfilternet3"
                else:
                    self._last_non_raw_engine = cur_eng
                    target_eng = "raw"
                snap = self.update_mic_dsp({"engine": target_eng})
                if hk.get("mic_mute_beep", True):
                    play_mic_beep(target_eng == "raw")
            elif action == "preset_mic_profile_cycle":
                profiles = self.store.state.get("mic_profiles", [])
                if profiles:
                    cur_pid = self.store.state.get("active_mic_profile_id")
                    ids = [p.get("id") for p in profiles if p.get("id")]
                    if ids:
                        next_idx = (ids.index(cur_pid) + 1) % len(ids) if cur_pid in ids else 0
                        self.apply_mic_profile(str(ids[next_idx]))
                        if hk.get("mic_mute_beep", True):
                            play_mic_beep(False)
            else:
                # Per-channel actions: <channel>_vol_up, <channel>_vol_down, <channel>_mute
                for ch in ("master", "game", "chat", "media", "aux", "mic"):
                    if not action.startswith(f"{ch}_"):
                        continue
                    if ch == "master":
                        with self._lock:
                            self._sync_master_from_windows_locked()
                    mx = self.store.state["mixer"]
                    cur_v = float(mx["master_volume"] if ch == "master" else mx["channels"][ch]["volume"])
                    cur_m = bool(mx["master_muted"] if ch == "master" else mx["channels"][ch]["muted"])
                    if action == f"{ch}_vol_up":
                        snap = self.set_channel_volume(ch, min(1.0, round(cur_v + step, 2)), None)
                    elif action == f"{ch}_vol_down":
                        snap = self.set_channel_volume(ch, max(0.0, round(cur_v - step, 2)), None)
                    elif action == f"{ch}_mute":
                        new_m = not cur_m
                        snap = self.set_channel_volume(ch, cur_v, new_m)
                        if ch == "mic" and hk.get("mic_mute_beep", True):
                            play_mic_beep(new_m)
                    break

            if snap is not None:
                self._emit_event({"type": "state", "data": snap})
        except Exception:
            pass

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            rules = self.store.state.get("app_rules", {})
            settings = dict(self.store.state.get("settings", {}))
            settings["start_with_windows"] = is_autostart_enabled()
            sessions_enriched = []
            for s in self._sessions_cache:
                sessions_enriched.append(
                    {
                        **s,
                        "assigned_channel": rules.get(s["exe_key"]),
                    }
                )
            return {
                "app_version": __version__,
                "runtime_mode": get_runtime_mode(),
                "changelog": CHANGELOG,
                "update_status": self._update_status,
                "update_install_state": dict(self._update_install_state),
                "engine_running": self._engine_running,
                "last_error": self._last_error,
                "engine_capabilities": self._engine_capabilities,
                "devices": self._devices_cache,
                "device_names": self.store.state.get("device_names", {}),
                "device_bindings": self.store.state["devices"],
                "mixer": self.store.state["mixer"],
                "mic_dsp": self.store.state["mic_dsp"],
                "mic_profiles": self.store.state.get("mic_profiles", []),
                "active_mic_profile_id": self.store.state.get("active_mic_profile_id"),
                "app_rules": rules,
                "sessions": sessions_enriched,
                "settings": settings,
                "hotkeys": self.store.state.get(
                    "hotkeys", {"enabled": False, "volume_step": 5, "mic_mute_beep": True, "bindings": {}}
                ),
                "hotkey_conflicts": self._hotkeys.get_conflicts(),
                "telemetry": self._engine.latest_telemetry if self._engine else {},
            }

    def restore_routes_on_shutdown(self) -> None:
        """Fast, idempotent restore path for Windows shutdown, SIGTERM, or atexit."""
        with self._lock:
            if self.store.state["settings"].get("restore_routes_on_exit", True):
                try:
                    self._restore_all_routed_apps_locked()
                except Exception:
                    pass
        try:
            self.store.flush()
        except Exception:
            pass

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
        self._hotkeys.stop()
        self._stop_event.set()
        self._monitor_wakeup.set()
        self._direct_vol_event.set()
        if self._direct_vol_thread:
            self._direct_vol_thread.join(timeout=1.5)
        if self._monitor_thread:
            self._monitor_thread.join(timeout=2.0)
        self.store.flush()
        with self._lock:
            if self.store.state["settings"].get("restore_routes_on_exit", True):
                self._restore_all_routed_apps_locked()
            if self._engine is not None:
                self._engine.stop()
                self._engine = None
            self._engine_running = False
            self._router.close()
