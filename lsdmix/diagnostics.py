"""Sanitized one-click diagnostic report generator for LSDMix bug reports."""

from __future__ import annotations

import os
import platform
import re
import sys
from typing import Any

from lsdmix import __version__
from lsdmix.paths import get_runtime_mode

VIRTUAL_KEYWORDS = (
    "vb-audio",
    "cable input",
    "cable output",
    "hi-fi cable",
    "steam streaming",
    "voicemeeter",
    "sonar",
)

_WIN_USER_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\/\s\"']+")
_WIN_USER_PATH_FWD_RE = re.compile(r"[A-Za-z]:/Users/[^\\/\s\"']+")


def _sanitize_text(text: str, *, scrub_identities: bool = True) -> str:
    """Remove local user directory paths (and optionally username/PC name) from free-form text."""
    out = str(text or "")
    out = _WIN_USER_PATH_RE.sub("<USER_DIR>", out)
    out = _WIN_USER_PATH_FWD_RE.sub("<USER_DIR>", out)
    if scrub_identities:
        for env_key, placeholder in (("USERNAME", "<USER>"), ("COMPUTERNAME", "<PC>")):
            val = os.environ.get(env_key, "").strip()
            if len(val) >= 3:
                out = re.sub(rf"(?<!\w){re.escape(val)}(?!\w)", placeholder, out, flags=re.IGNORECASE)
    return out


def _get_windows_version_label() -> str:
    arch = platform.machine() or "unknown"
    if sys.platform == "win32":
        try:
            ver = sys.getwindowsversion()
            os_name = "Windows 11" if (ver.major == 10 and ver.build >= 22000) else f"Windows {ver.major}"
            return f"{os_name} (Build {ver.build}, {arch})"
        except Exception:
            pass
    return f"{platform.system()} {platform.release()} ({arch})"


def detect_virtual_cables(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return virtual audio endpoints matching known virtual cable drivers."""
    found: list[dict[str, Any]] = []
    for d in devices:
        name = str(d.get("name") or "")
        nl = name.lower()
        if any(kw in nl for kw in VIRTUAL_KEYWORDS):
            found.append(d)
    return found


def _format_device_brief(dev: dict[str, Any] | None, fallback_name: str = "") -> str:
    if not dev:
        return fallback_name or "(Not assigned / Direct)"
    name = _sanitize_text(str(dev.get("name") or "Unknown"), scrub_identities=False)
    rate = dev.get("native_sample_rate") or "?"
    ch = dev.get("channels")
    if ch:
        return f"{name} ({rate} Hz, {ch} ch)"
    return f"{name} ({rate} Hz)"


def build_diagnostic_report(snapshot: dict[str, Any]) -> str:
    """Build a compact, Markdown-friendly diagnostic report with no personal data or raw GUIDs."""
    version = str(snapshot.get("app_version") or __version__)
    mode = get_runtime_mode()
    os_label = _get_windows_version_label()
    engine_running = bool(snapshot.get("engine_running"))
    last_error_raw = snapshot.get("last_error")
    last_error = _sanitize_text(last_error_raw) if last_error_raw else "None"

    devices: list[dict[str, Any]] = list(snapshot.get("devices") or [])
    by_id = {str(d.get("id")): d for d in devices if d.get("id")}
    device_names: dict[str, str] = dict(snapshot.get("device_names") or {})
    bindings: dict[str, Any] = dict(snapshot.get("device_bindings") or {})
    bus_devs: dict[str, Any] = dict(bindings.get("bus_devices") or {})
    mic_dsp: dict[str, Any] = dict(snapshot.get("mic_dsp") or {})
    caps: dict[str, Any] = dict(snapshot.get("engine_capabilities") or {})
    tel_mic: dict[str, Any] = dict((snapshot.get("telemetry") or {}).get("mic") or {})
    settings: dict[str, Any] = dict(snapshot.get("settings") or {})

    lines: list[str] = [
        "### LSDMix Diagnostic Report",
        "",
        "#### System",
        f"- LSDMix: v{version} ({mode})",
        f"- UI Mode: {'Simple' if settings.get('simple_mode', False) else 'Complete'}",
        f"- OS: {os_label}",
        f"- Engine: {'Running' if engine_running else 'Stopped'}",
        f"- Last Error: {last_error}",
        "",
        "#### Microphone AI & DSP",
        f"- Enabled: {'ON' if mic_dsp.get('enabled', True) else 'OFF'}",
        f"- Bypass: {'ON' if mic_dsp.get('bypass_all', False) else 'OFF'}",
        f"- Selected Engine: {mic_dsp.get('engine') or 'none'}",
        f"- Active Engine (Live): {tel_mic.get('active_engine') or 'n/a'}",
    ]
    if tel_mic.get("fallback_note"):
        lines.append(f"- Fallback Note: {_sanitize_text(str(tel_mic['fallback_note']))}")
    ai_strength = round(float(mic_dsp.get("ai_strength", 0.95)) * 100)
    vad_on = "ON" if mic_dsp.get("silero_vad_enabled", True) else "OFF"
    vad_sens = round(float(mic_dsp.get("vad_sensitivity", 0.45)) * 100)
    gate_on = "ON" if mic_dsp.get("gate_enabled", True) else "OFF"
    gate_db = mic_dsp.get("gate_threshold_db", -47.0)
    comp_on = "ON" if mic_dsp.get("compressor_enabled", False) else "OFF"
    gain_db = mic_dsp.get("gain_db", 0.0)
    lines.extend(
        [
            f"- AI Strength: {ai_strength}%",
            f"- Silero VAD: {vad_on} (sensitivity {vad_sens}%)",
            f"- Noise Gate: {gate_on} ({gate_db} dB)",
            f"- Compressor: {comp_on}",
            f"- Gain: {gain_db:+} dB",
            "",
            "#### Engine Capabilities",
            f"- RNNoise: {'Available' if caps.get('rnnoise') else 'Unavailable'}",
            f"- DeepFilterNet 3: {'Available' if caps.get('deepfilternet3') else 'Unavailable'}",
            f"- DPDFNet 48k ONNX: {'Available' if caps.get('dpdfnet') else 'Missing'}",
            f"- Silero VAD ONNX: {'Available' if caps.get('silero_vad') else 'Missing'}",
        ]
    )
    nv = caps.get("nvidia_maxine") or {}
    if nv.get("available"):
        effects = ", ".join(str(e) for e in (nv.get("available_effects") or [])) or "detected"
        lines.append(f"- NVIDIA Maxine RTX: Available ({effects})")
    else:
        lines.append("- NVIDIA Maxine RTX: Not detected")

    # Virtual cables
    virtuals = detect_virtual_cables(devices)
    lines.extend(["", "#### Virtual Cables Detected"])
    if virtuals:
        for d in virtuals:
            name = _sanitize_text(str(d.get("name") or "Unknown"), scrub_identities=False)
            direction = d.get("direction") or "?"
            rate = d.get("native_sample_rate") or "?"
            ch = d.get("channels")
            ch_part = f" | {ch} ch" if ch else ""
            lines.append(f"- {name} | {direction} | {rate} Hz{ch_part}")
    else:
        lines.append("- None detected")

    # Active device bindings
    def _resolve(dev_id: Any) -> str:
        sid = str(dev_id or "").strip()
        if not sid:
            return "(Not assigned / Direct)"
        if sid in by_id:
            return _format_device_brief(by_id[sid])
        rem = device_names.get(sid)
        if rem:
            return f"{_sanitize_text(rem, scrub_identities=False)} (disconnected)"
        return "(disconnected)"

    lines.extend(
        [
            "",
            "#### Active Device Bindings",
            f"- Master Output: {_resolve(bindings.get('master_output_device'))}",
            f"- Mic Source: {_resolve(bindings.get('mic_source_device'))}",
            f"- Mic Virtual Render: {_resolve(bindings.get('mic_virtual_render_device'))}",
            f"- Bus Game: {_resolve(bus_devs.get('game'))}",
            f"- Bus Chat: {_resolve(bus_devs.get('chat'))}",
            f"- Bus Media: {_resolve(bus_devs.get('media'))}",
            f"- Bus Aux: {_resolve(bus_devs.get('aux'))}",
            f"- Auto-Fallback: {'ON' if settings.get('auto_fallback', True) else 'OFF'}",
            f"- Auto-Route Apps: {'ON' if settings.get('auto_route_apps', True) else 'OFF'}",
        ]
    )

    # All WASAPI devices (no GUIDs)
    renders = [d for d in devices if d.get("direction") == "render"]
    captures = [d for d in devices if d.get("direction") == "capture"]
    lines.extend(["", "#### Detected WASAPI Devices", "Render (Outputs):"])
    if renders:
        for d in renders:
            tag = "[DEFAULT] " if d.get("is_default") else ""
            name = _sanitize_text(str(d.get("name") or "Unknown"), scrub_identities=False)
            rate = d.get("native_sample_rate") or "?"
            ch = d.get("channels")
            ch_part = f" | {ch} ch" if ch else ""
            lines.append(f"- {tag}{name} | {rate} Hz{ch_part}")
    else:
        lines.append("- None")

    lines.append("Capture (Inputs):")
    if captures:
        for d in captures:
            tag = "[DEFAULT] " if d.get("is_default") else ""
            name = _sanitize_text(str(d.get("name") or "Unknown"), scrub_identities=False)
            rate = d.get("native_sample_rate") or "?"
            ch = d.get("channels")
            ch_part = f" | {ch} ch" if ch else ""
            lines.append(f"- {tag}{name} | {rate} Hz{ch_part}")
    else:
        lines.append("- None")

    return "\n".join(lines)
