"""Python controller for LSDMix's native Rust DSP daemon (`lsdmix-engine.exe`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

from lsdmix.paths import get_app_root, get_data_dir, get_engine_bin

PROJECT_ROOT = get_app_root()
DEFAULT_ENGINE_BIN = get_engine_bin()
DEFAULT_USER_PROFILE = PROJECT_ROOT / "presets" / "user_profile.json"


def preset_to_engine_eq(preset: dict[str, Any]) -> dict[str, Any]:
    """Convert a LSDMix user_profile preset dict into Engine `EqPresetConfig`."""
    enh = preset.get("audio_enhancements", {})
    return {
        "name": preset.get("name", "Flat"),
        "global_enabled": bool(preset.get("global_enabled", True)),
        "eq_enabled": bool(preset.get("eq_enabled", True)),
        "preamp_db": float(preset.get("preamp_db", 0.0)),
        "bands": [
            {
                "enabled": bool(b.get("enabled", True)),
                "type": b.get("type", "peaking"),
                "frequency_hz": float(b.get("frequency_hz", 1000.0)),
                "gain_db": float(b.get("gain_db", 0.0)),
                "q": float(b.get("q", 0.7071)),
            }
            for b in preset.get("bands", [])
        ],
        "audio_enhancements": {
            "bass_boost_db": float(enh.get("bass_boost_db", 0.0)),
            "treble_boost_db": float(enh.get("treble_boost_db", 0.0)),
            "voice_clarity": float(enh.get("voice_clarity", 0.0)),
        },
    }


def list_audio_devices(engine_bin: Path = DEFAULT_ENGINE_BIN) -> list[dict[str, Any]]:
    """Return all active Windows render and capture endpoints via lsdmix-engine."""
    out = subprocess.check_output(
        [str(engine_bin), "--list-devices"],
        text=True,
        encoding="utf-8",
        creationflags=_NO_WINDOW,
    )
    return json.loads(out)


def get_endpoint_master_volume(
    device_id: str,
    engine_bin: Path = DEFAULT_ENGINE_BIN,
) -> tuple[float, bool] | None:
    """Read Windows master endpoint volume (scalar 0..1, muted) via standalone CLI fallback."""
    if not engine_bin.exists():
        return None
    try:
        out = subprocess.check_output(
            [str(engine_bin), "--get-master-volume", device_id or "default"],
            text=True,
            encoding="utf-8",
            creationflags=_NO_WINDOW,
            timeout=2.0,
        )
        data = json.loads(out)
        return (
            max(0.0, min(1.0, float(data.get("volume", 1.0)))),
            bool(data.get("muted", False)),
        )
    except Exception:
        return None


def set_endpoint_master_volume(
    device_id: str,
    volume: float,
    muted: bool | None = None,
    engine_bin: Path = DEFAULT_ENGINE_BIN,
) -> tuple[float, bool] | None:
    """Write Windows master endpoint volume via standalone CLI fallback when daemon is stopped."""
    if not engine_bin.exists():
        return None
    cmd = [
        str(engine_bin),
        "--set-master-volume",
        device_id or "default",
        f"{max(0.0, min(1.0, float(volume))):.4f}",
    ]
    if muted is not None:
        cmd.append("true" if muted else "false")
    try:
        out = subprocess.check_output(
            cmd,
            text=True,
            encoding="utf-8",
            creationflags=_NO_WINDOW,
            timeout=2.0,
        )
        data = json.loads(out)
        return (
            max(0.0, min(1.0, float(data.get("volume", volume)))),
            bool(data.get("muted", bool(muted))),
        )
    except Exception:
        return None


def _resolve_model_file(filename: str) -> Path | None:
    """Locate a bundled ONNX model file in <app_root>/models (or LSDMIX_MODELS_DIR)."""
    candidates: list[Path] = []
    env_dir = os.environ.get("LSDMIX_MODELS_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir) / filename)
    candidates.append(PROJECT_ROOT / "models" / filename)
    for p in candidates:
        if p.is_file():
            return p
    return None


def _probe_nvidia_sdk_local(custom_dll_path: str | None = None) -> dict[str, Any]:
    """Probe NVIDIA Maxine AFX SDK DLL & TensorRT model packages directly in Python (<1 ms)."""
    dll_path: Path | None = None
    if custom_dll_path and custom_dll_path.strip():
        pb = Path(custom_dll_path.strip())
        if pb.is_file():
            dll_path = pb
        elif (pb / "NVAudioEffects.dll").is_file():
            dll_path = pb / "NVAudioEffects.dll"

    if dll_path is None:
        dirs: list[Path] = []
        env_dir = os.environ.get("NVAFX_SDK_DIR", "").strip()
        if env_dir:
            dirs.append(Path(env_dir))
        dirs.extend(
            [
                Path(r"C:\Program Files\NVIDIA Corporation\NVIDIA Audio Effects SDK"),
                Path(r"C:\Program Files\NVIDIA Corporation\NVIDIA Broadcast"),
                PROJECT_ROOT / "nvafx",
            ]
        )
        for d in dirs:
            cand = d / "NVAudioEffects.dll"
            if cand.is_file():
                dll_path = cand
                break

    if dll_path is None:
        return {"available": False, "dll_path": None, "available_effects": []}

    models_dir = dll_path.parent / "models"
    effects = [
        eff
        for eff in ("denoiser", "dereverb_denoiser", "studio_voice")
        if (models_dir / f"{eff}_48k.trtpkg").is_file()
    ]
    return {
        "available": bool(effects),
        "dll_path": str(dll_path),
        "available_effects": effects,
    }


def probe_engine_capabilities(
    engine_bin: Path = DEFAULT_ENGINE_BIN,
    nvidia_dll_path: str | None = None,
) -> dict[str, Any]:
    """Probe available denoiser engines and local ONNX / NVIDIA SDK files in-process (0 subprocesses)."""
    if not engine_bin.exists():
        return {
            "rnnoise": True,
            "deepfilternet3": True,
            "dpdfnet": False,
            "silero_vad": False,
            "nvidia_maxine": {"available": False, "dll_path": None, "available_effects": []},
        }
    return {
        "rnnoise": True,
        "deepfilternet3": True,
        "dpdfnet": _resolve_model_file("dpdfnet2_48khz_hr.onnx") is not None,
        "silero_vad": _resolve_model_file("silero_vad.onnx") is not None,
        "nvidia_maxine": _probe_nvidia_sdk_local(nvidia_dll_path),
    }


class LSDMixEngineClient:
    """Manages a live `lsdmix-engine.exe` process via local JSON-lines stdio."""

    def __init__(
        self,
        config: dict[str, Any],
        engine_bin: Path = DEFAULT_ENGINE_BIN,
        on_telemetry: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.engine_bin = engine_bin
        self.config = config
        self.on_telemetry = on_telemetry
        self._proc: subprocess.Popen[str] | None = None
        self._cfg_file: Path | None = None
        self._stderr_file: Any = None
        self._reader_thread: threading.Thread | None = None
        self._ready_event = threading.Event()
        self._sessions_event = threading.Event()
        self._sessions_result: list[dict[str, Any]] = []
        self._devices_event = threading.Event()
        self._devices_result: list[dict[str, Any]] = []
        self._master_vol_event = threading.Event()
        self._master_vol_result: tuple[float, bool] | None = None
        self._cmd_lock = threading.Lock()
        self.last_error: str | None = None
        self.latest_telemetry: dict[str, Any] = {}

    def start(self, timeout: float = 10.0) -> None:
        if not self.engine_bin.exists():
            raise FileNotFoundError(f"Engine binary not found: {self.engine_bin}")

        tmp = tempfile.NamedTemporaryFile(
            mode="w",
            prefix="lsdmix_run_",
            suffix=".json",
            encoding="utf-8",
            delete=False,
        )
        json.dump(self.config, tmp, indent=2, ensure_ascii=False)
        tmp.close()
        self._cfg_file = Path(tmp.name)

        # Redirect stderr to a capped log file (never leave stderr=PIPE undrained -> prevents 4KB pipe deadlock)
        stderr_target: Any = subprocess.DEVNULL
        try:
            log_dir = get_data_dir()
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "lsdmix-engine.log"
            mode = "w" if (log_path.exists() and log_path.stat().st_size > 1_000_000) else "a"
            self._stderr_file = open(log_path, mode, encoding="utf-8", buffering=1)
            stderr_target = self._stderr_file
        except Exception:
            self._stderr_file = None

        self._proc = subprocess.Popen(
            [str(self.engine_bin), "--run", str(self._cfg_file)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_target,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=_NO_WINDOW,
        )

        self._reader_thread = threading.Thread(target=self._stdout_loop, daemon=True)
        self._reader_thread.start()

        if not self._ready_event.wait(timeout=timeout):
            self.stop()
            raise RuntimeError(self.last_error or "Timed out waiting for lsdmix-engine ready event")
        if self.last_error:
            err = self.last_error
            self.stop()
            raise RuntimeError(err)

    def _stdout_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev = msg.get("event")
            if ev == "ready":
                self._ready_event.set()
            elif ev == "error":
                self.last_error = msg.get("message", "Unknown engine error")
                self._ready_event.set()
            elif ev == "telemetry":
                self.latest_telemetry = msg.get("data", {})
                if self.on_telemetry:
                    self.on_telemetry(self.latest_telemetry)
            elif ev == "sessions":
                data = msg.get("data", [])
                self._sessions_result = data if isinstance(data, list) else []
                self._sessions_event.set()
            elif ev == "devices":
                data = msg.get("data", [])
                self._devices_result = data if isinstance(data, list) else []
                self._devices_event.set()
            elif ev == "master_volume":
                self._master_vol_result = (
                    max(0.0, min(1.0, float(msg.get("volume", 1.0)))),
                    bool(msg.get("muted", False)),
                )
                self._master_vol_event.set()

    def send_command(self, payload: dict[str, Any]) -> None:
        with self._cmd_lock:
            if self._proc and self._proc.stdin and self._proc.poll() is None:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()

    def request_sessions(self, timeout: float = 1.5) -> list[dict[str, Any]]:
        if not self._proc or self._proc.poll() is not None:
            return []
        self._sessions_event.clear()
        self.send_command({"cmd": "list_sessions"})
        if self._sessions_event.wait(timeout=timeout):
            return list(self._sessions_result)
        return list(self._sessions_result)

    def request_devices(self, timeout: float = 1.5) -> list[dict[str, Any]] | None:
        if not self._proc or self._proc.poll() is not None:
            return None
        self._devices_event.clear()
        self.send_command({"cmd": "list_devices"})
        if self._devices_event.wait(timeout=timeout):
            return list(self._devices_result)
        return None

    def request_master_volume(self, timeout: float = 0.8) -> tuple[float, bool] | None:
        if not self._proc or self._proc.poll() is not None:
            return None
        self._master_vol_event.clear()
        self.send_command({"cmd": "get_master_volume"})
        if self._master_vol_event.wait(timeout=timeout):
            return self._master_vol_result
        return None

    def set_master_volume(self, volume: float, muted: bool | None = None) -> None:
        payload: dict[str, Any] = {
            "cmd": "set_master_volume",
            "volume": max(0.0, min(1.0, float(volume))),
        }
        if muted is not None:
            payload["muted"] = bool(muted)
        self.send_command(payload)

    def set_session_volumes(self, exe_volumes: dict[str, tuple[float, bool]]) -> None:
        if not exe_volumes:
            return
        payload = {
            "cmd": "set_session_volumes",
            "volumes": {k: [float(v[0]), bool(v[1])] for k, v in exe_volumes.items()},
        }
        self.send_command(payload)

    def set_bus_preset(self, bus: str, preset: dict[str, Any]) -> None:
        self.send_command(
            {"cmd": "set_bus_preset", "bus": bus, "preset": preset_to_engine_eq(preset)}
        )

    def set_bus_volume(self, bus: str, volume: float, muted: bool | None = None) -> None:
        payload: dict[str, Any] = {"cmd": "set_bus_volume", "bus": bus, "volume": volume}
        if muted is not None:
            payload["muted"] = muted
        self.send_command(payload)

    def set_chatmix(self, balance: float) -> None:
        self.send_command({"cmd": "set_chatmix", "balance": balance})

    def set_mic_config(self, mic_dsp: dict[str, Any]) -> None:
        self.send_command({"cmd": "set_mic_config", "config": mic_dsp})

    def set_sidetone(self, enabled: bool, volume: float | None = None) -> None:
        payload: dict[str, Any] = {"cmd": "set_sidetone", "enabled": enabled}
        if volume is not None:
            payload["volume"] = volume
        self.send_command(payload)

    def set_telemetry_rate(self, interval_ms: int) -> None:
        self.send_command({"cmd": "set_telemetry_rate", "interval_ms": max(0, int(interval_ms))})

    def stop(self) -> None:
        if self._proc:
            try:
                if self._proc.poll() is None:
                    self.send_command({"cmd": "quit"})
                    self._proc.wait(timeout=3.0)
            except Exception:
                self._proc.kill()
            finally:
                self._proc = None
        if self._stderr_file is not None:
            try:
                self._stderr_file.close()
            except Exception:
                pass
            self._stderr_file = None
        if self._cfg_file:
            self._cfg_file.unlink(missing_ok=True)
            self._cfg_file = None
