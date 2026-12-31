"""Persistent configuration, device bindings, app routing rules, and preset library for LSDMix."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

from lsdmix import __version__
from lsdmix.paths import get_app_root, get_data_dir, get_state_file

PROJECT_ROOT = get_app_root()
PRESETS_DIR = PROJECT_ROOT / "presets"
DATA_DIR = get_data_dir()
STATE_FILE = get_state_file()
USER_PROFILE_FILE = PRESETS_DIR / "user_profile.json"
CURATED_CATALOG_FILE = PRESETS_DIR / "catalog_curated.json"
CATALOG_FILE = PRESETS_DIR / "sonar_catalog_full.json"

CHANNELS = ("game", "chat", "media", "aux", "mic")
OUTPUT_CHANNELS = ("game", "chat", "media", "aux")

DEFAULT_APP_RULES: dict[str, str] = {
    "spotifast.exe": "aux",
    "soloist.exe": "aux",
    "spotify.exe": "aux",
    "discord.exe": "chat",
    "league of legends.exe": "game",
    "valorant-win64-shipping.exe": "game",
    "cs2.exe": "game",
}


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _flat_preset(channel: str) -> dict[str, Any]:
    return {
        "id": f"builtin-flat-{channel}",
        "name": "Flat",
        "channel": channel,
        "is_custom": False,
        "is_favorite": True,
        "global_enabled": True,
        "eq_enabled": True,
        "preamp_db": 0.0,
        "bands": [
            {
                "band": idx + 1,
                "enabled": True,
                "type": "peaking",
                "frequency_hz": float(freq),
                "gain_db": 0.0,
                "q": 0.7071,
            }
            for idx, freq in enumerate([31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000])
        ],
        "audio_enhancements": {
            "bass_boost_db": 0.0,
            "treble_boost_db": 0.0,
            "voice_clarity": 0.0,
        },
    }


GAME_GENERAL_PRESET_NAMES = frozenset(
    {
        "predeterminado",
        "default",
        "custom",
        "flat",
        "fps footsteps",
        "compe",
        "immersion",
        "podcast",
    }
)


def _normalize_preset(preset: dict[str, Any]) -> dict[str, Any]:
    """Normalize legacy Sonar preset names (e.g. 'Custom' -> 'Predeterminado')."""
    p = copy.deepcopy(preset)
    name = (p.get("name") or "").strip()
    if name.lower() == "custom":
        p["name"] = "Predeterminado"
        p["is_custom"] = False
        p["is_favorite"] = False
    return p


def _is_curated_catalog_preset(preset: dict[str, Any]) -> bool:
    """Keep general, Music:, Movie:, Chat, Media, Aux and Mic presets; drop specific game titles."""
    ch = (preset.get("channel") or "").lower()
    if ch != "game":
        return True
    name = (preset.get("name") or "").strip()
    nl = name.lower()
    if nl.startswith("music:") or nl.startswith("movie:"):
        return True
    if nl in GAME_GENERAL_PRESET_NAMES:
        return True
    return False


def load_sonar_catalog() -> list[dict[str, Any]]:
    """Load curated general/music/movie/chat/mic presets (fast path via catalog_curated.json)."""
    if CURATED_CATALOG_FILE.exists():
        try:
            raw = json.loads(CURATED_CATALOG_FILE.read_text(encoding="utf-8"))
            return [_normalize_preset(p) for p in raw.get("presets", [])]
        except Exception:
            pass
    if not CATALOG_FILE.exists():
        return []
    try:
        raw = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
        curated: list[dict[str, Any]] = []
        for p in raw.get("presets", []):
            if _is_curated_catalog_preset(p):
                curated.append(_normalize_preset(p))
        return curated
    except Exception:
        return []


def load_rescued_user_profile() -> dict[str, Any]:
    """Load Phase 1 rescued user_profile.json if available."""
    if not USER_PROFILE_FILE.exists():
        return {}
    try:
        return json.loads(USER_PROFILE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def auto_pick_devices(devices: list[dict[str, Any]]) -> dict[str, Any]:
    """Heuristically pick physical headset, physical mic, and non-Sonar virtual cables."""
    renders = [
        d for d in devices
        if d.get("direction") == "render" and "steelseries sonar" not in d.get("name", "").lower()
    ]
    captures = [
        d for d in devices
        if d.get("direction") == "capture" and "steelseries sonar" not in d.get("name", "").lower()
    ]

    def find_match(pool: list[dict[str, Any]], keywords: list[str], exclude_ids: set[str]) -> str | None:
        for kw in keywords:
            kl = kw.lower()
            for d in pool:
                if d["id"] in exclude_ids:
                    continue
                if kl in d["name"].lower():
                    return d["id"]
        return None

    used: set[str] = set()
    master = (
        find_match(renders, ["H510-PRO", "Auriculares", "Headphones", "Headset"], used)
        or next((d["id"] for d in renders if d.get("is_default")), None)
        or (renders[0]["id"] if renders else "")
    )
    if master:
        used.add(master)

    phys_mic = (
        find_match(captures, ["H510-PRO", "Micrófono", "Microphone", "Headset"], set())
        or next((d["id"] for d in captures if d.get("is_default")), None)
        or (captures[0]["id"] if captures else "")
    )

    # Virtual mic cable render side: prefer VB-CABLE (exact 2ch 48kHz on both Render & Capture!)
    # over Steam Streaming Microphone (whose capture side defaults to 1ch 44.1kHz).
    vmic_render = find_match(
        renders,
        ["CABLE Input (VB-Audio", "CABLE-B Input", "Steam Streaming Microphone"],
        used,
    )
    if vmic_render:
        used.add(vmic_render)

    # Virtual output buses (Render loopback only -> any 2ch 48kHz virtual render endpoint works cleanly)
    game_vdev = find_match(renders, ["Steam Streaming Speakers", "CABLE-A Input"], used)
    if game_vdev:
        used.add(game_vdev)

    aux_vdev = find_match(
        renders,
        ["Steam Streaming Microphone", "CABLE Input (VB-Audio", "VB-Audio Virtual Cable"],
        used,
    )
    if aux_vdev:
        used.add(aux_vdev)

    media_vdev = find_match(renders, ["Hi-Fi Cable Input", "CABLE-B Input", "Virtual Cable"], used)
    if media_vdev:
        used.add(media_vdev)

    chat_vdev = find_match(renders, ["CABLE-C Input", "VoiceMeeter Input", "VoiceMeeter Aux Input"], used)
    if chat_vdev:
        used.add(chat_vdev)

    # Fallback priority list (physical speakers/monitors excluding virtual cables)
    virtual_kw = ("steam streaming", "vb-audio", "cable input", "cable output", "hi-fi cable", "voicemeeter", "sonar")
    fallbacks = [
        d["id"]
        for d in renders
        if not any(vk in d["name"].lower() for vk in virtual_kw)
    ]
    if master and master in fallbacks:
        fallbacks.remove(master)
        fallbacks.insert(0, master)

    mic_fallbacks = [
        d["id"]
        for d in captures
        if not any(vk in d["name"].lower() for vk in virtual_kw)
    ]
    if phys_mic and phys_mic in mic_fallbacks:
        mic_fallbacks.remove(phys_mic)
        mic_fallbacks.insert(0, phys_mic)

    return {
        "master_output_device": master,
        "fallback_output_devices": fallbacks,
        "mic_source_device": phys_mic,
        "fallback_mic_devices": mic_fallbacks,
        "mic_virtual_render_device": vmic_render or "",
        "bus_devices": {
            "game": game_vdev or "",
            "chat": chat_vdev or "",
            "media": media_vdev or "",
            "aux": aux_vdev or "",
        },
    }


class ConfigStore:
    """Thread-safe persistent configuration and preset store for LSDMix."""

    def __init__(self, state_path: Path = STATE_FILE) -> None:
        self.state_path = state_path
        self._save_lock = threading.Lock()
        self._save_timer: threading.Timer | None = None
        self._dirty = False
        self.catalog_presets: list[dict[str, Any]] = load_sonar_catalog()
        self.state: dict[str, Any] = self._load_or_initialize()

    def _build_default_state(self) -> dict[str, Any]:
        rescued = load_rescued_user_profile()
        mixer_src = rescued.get("mixer", {}).get("channels", {})
        rescued_presets = rescued.get("presets", {})

        # Collect user favorites & custom presets from rescued profile
        custom_presets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for ch in CHANNELS:
            for p in rescued_presets.get(ch, []):
                pid = p.get("id")
                if not pid or pid in seen_ids:
                    continue
                norm = _normalize_preset(p)
                if not norm.get("is_custom") and not _is_curated_catalog_preset(norm):
                    continue
                seen_ids.add(pid)
                custom_presets.append(norm)

        def pick_active_id(ch: str) -> str:
            cid = mixer_src.get(ch, {}).get("active_preset_id")
            if cid and any(p.get("id") == cid for p in custom_presets):
                return cid
            for p in custom_presets:
                if p.get("channel") == ch and p.get("is_active"):
                    return p["id"]
            for p in custom_presets:
                if p.get("channel") == ch:
                    return p["id"]
            flat = _flat_preset(ch)
            custom_presets.append(flat)
            return flat["id"]

        # Read rescued mic voice_dsp settings if present
        mic_active_id = pick_active_id("mic")
        mic_active = next((p for p in custom_presets if p.get("id") == mic_active_id), {})
        vdsp = mic_active.get("voice_dsp", {})
        ai_nc = vdsp.get("ai_noise_canceling", {})
        ng = vdsp.get("noise_gate", {})

        return {
            "schema_version": 1,
            "devices": {
                "master_output_device": "",
                "fallback_output_devices": [],
                "mic_source_device": "",
                "fallback_mic_devices": [],
                "mic_virtual_render_device": "",
                "bus_devices": {
                    "game": "",
                    "chat": "",
                    "media": "",
                    "aux": "",
                },
            },
            "mixer": {
                "master_volume": 1.0,
                "master_muted": False,
                "chatmix_balance": 0.0,
                "channels": {
                    "game": {
                        "volume": float(mixer_src.get("game", {}).get("volume", 0.70)),
                        "muted": bool(mixer_src.get("game", {}).get("muted", False)),
                        "active_preset_id": pick_active_id("game"),
                    },
                    "chat": {
                        "volume": float(mixer_src.get("chat", {}).get("volume", 1.0)),
                        "muted": bool(mixer_src.get("chat", {}).get("muted", False)),
                        "active_preset_id": pick_active_id("chat"),
                    },
                    "media": {
                        "volume": float(mixer_src.get("media", {}).get("volume", 1.0)),
                        "muted": bool(mixer_src.get("media", {}).get("muted", False)),
                        "active_preset_id": pick_active_id("media"),
                    },
                    "aux": {
                        "volume": float(mixer_src.get("aux", {}).get("volume", 0.15)),
                        "muted": bool(mixer_src.get("aux", {}).get("muted", False)),
                        "active_preset_id": pick_active_id("aux"),
                    },
                    "mic": {
                        "volume": float(mixer_src.get("mic", {}).get("volume", 1.0)),
                        "muted": bool(mixer_src.get("mic", {}).get("muted", False)),
                        "active_preset_id": mic_active_id,
                    },
                },
            },
            "mic_dsp": {
                "enabled": True,
                "bypass_all": False,
                "engine": "deepfilternet3" if bool(ai_nc.get("enabled", True)) else "none",
                "nvidia_mode": "denoiser",
                "ai_denoise_enabled": bool(ai_nc.get("enabled", True)),
                "ai_strength": float(ai_nc.get("strength", 0.95)),
                "post_filter_beta": 0.015,
                "gate_enabled": bool(ng.get("enabled", True)),
                "silero_vad_enabled": True,
                "vad_sensitivity": 0.45,
                "gate_threshold_db": float(ng.get("threshold_db", -47.0)),
                "compressor_enabled": False,
                "gain_db": 2.0,  # Slight clean boost so voice stays clear & present
                "sidetone_enabled": False,
                "sidetone_volume": 0.85,
            },
            "app_rules": dict(DEFAULT_APP_RULES),
            "custom_presets": custom_presets,
            "preset_favorites": {},
            "mic_profiles": [],
            "active_mic_profile_id": None,
            "settings": {
                "theme": "obsidian",
                "onboarding_completed": False,
                "start_with_windows": False,
                "start_minimized": False,
                "auto_route_apps": True,
                "restore_routes_on_exit": True,
                "auto_fallback": True,
                "simple_mode": False,
                "auto_check_updates": False,
                "last_seen_version": __version__,
            },
            "hotkeys": {
                "enabled": False,
                "volume_step": 5,
                "mic_mute_beep": True,
                "bindings": {},
            },
        }

    def _load_or_initialize(self) -> dict[str, Any]:
        default_state = self._build_default_state()
        if not self.state_path.exists():
            _atomic_write_json(self.state_path, default_state)
            return default_state
        try:
            loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
            # Shallow-merge missing top-level keys for forward compatibility
            for k, v in default_state.items():
                if k not in loaded:
                    loaded[k] = v
            # Forward-compatible defaults for new mic_dsp multi-engine fields
            md = loaded.setdefault("mic_dsp", {})
            if "engine" not in md:
                md["engine"] = "deepfilternet3" if md.get("ai_denoise_enabled", True) else "none"
            md.setdefault("nvidia_mode", "denoiser")
            md.setdefault("silero_vad_enabled", True)
            md.setdefault("vad_sensitivity", 0.45)
            # Forward-compatible defaults for settings
            st_cfg = loaded.setdefault("settings", {})
            st_cfg.setdefault("theme", "obsidian")
            # Existing users who already configured devices skip auto-popup; fresh installs get the wizard
            already_configured = bool(loaded.get("devices", {}).get("master_output_device"))
            st_cfg.setdefault("onboarding_completed", already_configured)
            st_cfg.setdefault("start_with_windows", False)
            st_cfg.setdefault("start_minimized", False)
            st_cfg.setdefault("auto_route_apps", True)
            st_cfg.setdefault("restore_routes_on_exit", True)
            st_cfg.setdefault("auto_fallback", True)
            st_cfg.setdefault("simple_mode", False)
            st_cfg.setdefault("auto_check_updates", False)
            st_cfg.setdefault("last_seen_version", "")

            # Forward-compatible defaults for hotkeys (all disabled by default)
            hk_cfg = loaded.setdefault("hotkeys", {})
            hk_cfg.setdefault("enabled", False)
            hk_cfg.setdefault("volume_step", 5)
            hk_cfg.setdefault("mic_mute_beep", True)
            if not isinstance(hk_cfg.get("bindings"), dict):
                hk_cfg["bindings"] = {}

            if not isinstance(loaded.get("preset_favorites"), dict):
                loaded["preset_favorites"] = {}

            if not isinstance(loaded.get("mic_profiles"), list):
                loaded["mic_profiles"] = []
            loaded.setdefault("active_mic_profile_id", None)

            # Clamp any legacy > 1.0 mixer volumes back to unity (0..1.0)
            mx = loaded.get("mixer", {})
            if isinstance(mx.get("master_volume"), (int, float)):
                mx["master_volume"] = min(1.0, max(0.0, float(mx["master_volume"])))
            active_ids: set[str] = set()
            for ch_cfg in (mx.get("channels") or {}).values():
                if isinstance(ch_cfg, dict) and isinstance(ch_cfg.get("volume"), (int, float)):
                    ch_cfg["volume"] = min(1.0, max(0.0, float(ch_cfg["volume"])))
                if isinstance(ch_cfg, dict) and ch_cfg.get("active_preset_id"):
                    active_ids.add(str(ch_cfg["active_preset_id"]))

            # Migrate legacy 'Custom' preset names -> 'Predeterminado' and drop inactive game-specific presets
            migrated = False
            cleaned_customs: list[dict[str, Any]] = []
            for p in loaded.get("custom_presets", []):
                orig_name = p.get("name")
                orig_custom = p.get("is_custom")
                norm = _normalize_preset(p)
                if norm.get("name") != orig_name or norm.get("is_custom") != orig_custom:
                    migrated = True
                if (
                    not norm.get("is_custom")
                    and not _is_curated_catalog_preset(norm)
                    and norm.get("id") not in active_ids
                ):
                    migrated = True
                    continue
                cleaned_customs.append(norm)
            if migrated:
                loaded["custom_presets"] = cleaned_customs
                _atomic_write_json(self.state_path, loaded)
            return loaded
        except Exception:
            corrupt_backup = self.state_path.with_suffix(".corrupt.json")
            try:
                self.state_path.rename(corrupt_backup)
            except Exception:
                pass
            _atomic_write_json(self.state_path, default_state)
            return default_state

    def save(self) -> None:
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            self._dirty = False
            snapshot = copy.deepcopy(self.state)
        _atomic_write_json(self.state_path, snapshot)

    def save_debounced(self, delay: float = 0.45) -> None:
        """Coalesce rapid continuous writes (volume sliders / hotkeys) into one disk flush."""
        with self._save_lock:
            self._dirty = True
            if self._save_timer is not None:
                self._save_timer.cancel()
            t = threading.Timer(delay, self.flush)
            t.daemon = True
            self._save_timer = t
            t.start()

    def flush(self) -> None:
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            if not self._dirty:
                return
            self._dirty = False
            snapshot = copy.deepcopy(self.state)
        _atomic_write_json(self.state_path, snapshot)

    def ensure_device_defaults(self, available_devices: list[dict[str, Any]]) -> bool:
        """Auto-fill empty or missing device bindings from available hardware."""
        dev_cfg = self.state["devices"]
        valid_ids = {d["id"] for d in available_devices}
        auto = auto_pick_devices(available_devices)
        changed = False

        if not dev_cfg.get("master_output_device") or dev_cfg["master_output_device"] not in valid_ids:
            dev_cfg["master_output_device"] = auto["master_output_device"]
            changed = True

        if not dev_cfg.get("fallback_output_devices"):
            dev_cfg["fallback_output_devices"] = auto["fallback_output_devices"]
            changed = True

        if not dev_cfg.get("mic_source_device") or dev_cfg["mic_source_device"] not in valid_ids:
            dev_cfg["mic_source_device"] = auto["mic_source_device"]
            changed = True

        if not dev_cfg.get("fallback_mic_devices"):
            dev_cfg["fallback_mic_devices"] = auto["fallback_mic_devices"]
            changed = True

        if (
            not dev_cfg.get("mic_virtual_render_device")
            or dev_cfg["mic_virtual_render_device"] not in valid_ids
        ):
            dev_cfg["mic_virtual_render_device"] = auto["mic_virtual_render_device"]
            changed = True

        bus_devs = dev_cfg.setdefault("bus_devices", {})
        already_assigned = {v for v in bus_devs.values() if v and v in valid_ids}
        if dev_cfg.get("mic_virtual_render_device"):
            already_assigned.add(dev_cfg["mic_virtual_render_device"])

        st_cfg = self.state.get("settings", {})
        allow_auto_buses = (
            not bool(st_cfg.get("simple_mode", False))
            and not bool(st_cfg.get("onboarding_completed", False))
        )

        for ch in OUTPUT_CHANNELS:
            cur = bus_devs.get(ch, "")
            if cur and cur not in valid_ids:
                bus_devs[ch] = ""
                changed = True
            elif not cur and allow_auto_buses:
                cand = auto["bus_devices"].get(ch, "")
                if cand and cand not in already_assigned:
                    bus_devs[ch] = cand
                    already_assigned.add(cand)
                    changed = True

        if changed:
            self.save()
        return changed

    def is_catalog_preset(self, preset_id: str) -> bool:
        """Return True if `preset_id` belongs to the built-in factory catalog."""
        return any(p.get("id") == preset_id for p in self.catalog_presets)

    def _project_preset(self, preset: dict[str, Any], is_custom: bool) -> dict[str, Any]:
        p = copy.deepcopy(preset)
        pid = str(p.get("id") or "")
        fav_map = self.state.get("preset_favorites") or {}
        if pid in fav_map:
            p["is_favorite"] = bool(fav_map[pid])
        else:
            p["is_favorite"] = bool(p.get("is_favorite", False))
        p["is_custom"] = bool(is_custom)
        p["is_factory"] = not bool(is_custom)
        return p

    def get_all_presets(self) -> list[dict[str, Any]]:
        """Return catalog and custom presets with favorite overrides applied without mutating catalog."""
        by_id: dict[str, dict[str, Any]] = {}
        for p in self.catalog_presets:
            pid = p.get("id")
            if pid:
                by_id[pid] = self._project_preset(p, is_custom=False)
        for p in self.state.get("custom_presets", []):
            pid = p.get("id")
            if pid:
                by_id[pid] = self._project_preset(p, is_custom=True)
        return list(by_id.values())

    def get_preset_by_id(self, preset_id: str, channel: str = "game") -> dict[str, Any]:
        for p in self.state.get("custom_presets", []):
            if p.get("id") == preset_id:
                return self._project_preset(p, is_custom=True)
        for p in self.catalog_presets:
            if p.get("id") == preset_id:
                return self._project_preset(p, is_custom=False)
        return self._project_preset(_flat_preset(channel), is_custom=False)

    def _normalize_editable_preset(self, preset: dict[str, Any]) -> dict[str, Any]:
        p = copy.deepcopy(preset)
        p["name"] = str(p.get("name") or "Sin nombre").strip() or "Sin nombre"
        eq_on = bool(p.get("eq_enabled", True))
        if "global_enabled" in p:
            p["global_enabled"] = bool(p["global_enabled"])
        else:
            p["global_enabled"] = eq_on
        p["eq_enabled"] = eq_on
        p["preamp_db"] = round(max(-12.0, min(12.0, float(p.get("preamp_db", 0.0)))), 1)
        enh = p.get("audio_enhancements") or {}
        p["audio_enhancements"] = {
            "bass_boost_db": round(max(-6.0, min(12.0, float(enh.get("bass_boost_db", 0.0)))), 1),
            "treble_boost_db": round(max(-6.0, min(12.0, float(enh.get("treble_boost_db", 0.0)))), 1),
            "voice_clarity": round(max(-6.0, min(12.0, float(enh.get("voice_clarity", 0.0)))), 1),
        }
        default_freqs = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
        raw_bands = list(p.get("bands") or [])[:10]
        norm_bands: list[dict[str, Any]] = []
        valid_types = {"peaking", "low_shelf", "high_shelf", "low_pass", "high_pass", "notch"}
        for idx in range(10):
            src = raw_bands[idx] if idx < len(raw_bands) else {}
            btype = str(src.get("type", "peaking"))
            if btype not in valid_types:
                btype = "peaking"
            norm_bands.append(
                {
                    "band": idx + 1,
                    "enabled": bool(src.get("enabled", True)),
                    "type": btype,
                    "frequency_hz": round(max(20.0, min(20000.0, float(src.get("frequency_hz", default_freqs[idx])))), 1),
                    "gain_db": round(max(-15.0, min(15.0, float(src.get("gain_db", 0.0)))), 2),
                    "q": round(max(0.1, min(12.0, float(src.get("q", 0.7071)))), 3),
                }
            )
        p["bands"] = norm_bands
        return p

    def upsert_preset(self, preset: dict[str, Any]) -> dict[str, Any]:
        """Save or update a custom preset in custom_presets without overwriting factory catalog items."""
        p = self._normalize_editable_preset(preset)
        customs = self.state.setdefault("custom_presets", [])
        custom_ids = {c.get("id") for c in customs}
        raw_id = str(p.get("id") or "").strip()

        # Protect factory catalog presets: if ID belongs to catalog and isn't already a legacy custom entry, fork new ID
        if not raw_id or (self.is_catalog_preset(raw_id) and raw_id not in custom_ids):
            p["id"] = f"custom-{uuid.uuid4().hex[:10]}"
            p["is_favorite"] = bool(preset.get("is_favorite", True))
        else:
            p["id"] = raw_id
            if "is_favorite" in preset:
                p["is_favorite"] = bool(preset["is_favorite"])
            else:
                p.setdefault("is_favorite", True)

        p["is_custom"] = True
        p["is_factory"] = False

        for idx, existing in enumerate(customs):
            if existing.get("id") == p["id"]:
                customs[idx] = p
                self.save()
                return self._project_preset(p, is_custom=True)
        customs.insert(0, p)
        self.save()
        return self._project_preset(p, is_custom=True)

    def toggle_preset_favorite(self, preset_id: str, is_favorite: bool | None = None) -> bool:
        fav_map = self.state.setdefault("preset_favorites", {})
        cur = self.get_preset_by_id(preset_id)
        if not cur or cur.get("id") != preset_id:
            raise ValueError(f"Preset no encontrado: {preset_id}")
        new_val = (not bool(cur.get("is_favorite", False))) if is_favorite is None else bool(is_favorite)
        fav_map[preset_id] = new_val
        self.save()
        return new_val

    def rename_preset(self, preset_id: str, new_name: str) -> dict[str, Any]:
        clean = str(new_name or "").strip()
        if not clean:
            raise ValueError("El nombre del perfil no puede estar vacío.")
        customs = self.state.setdefault("custom_presets", [])
        for existing in customs:
            if existing.get("id") == preset_id:
                existing["name"] = clean
                self.save()
                return self._project_preset(existing, is_custom=True)
        raise ValueError("Solo se pueden renombrar perfiles personalizados.")

    def clone_preset(
        self,
        preset_id: str,
        target_channel: str,
        new_name: str | None = None,
    ) -> dict[str, Any]:
        if target_channel not in CHANNELS:
            raise ValueError(f"Canal no válido: {target_channel}")
        src = self.get_preset_by_id(preset_id, target_channel)
        if src.get("id") != preset_id:
            raise ValueError(f"Preset no encontrado: {preset_id}")
        copy_p = copy.deepcopy(src)
        copy_p["id"] = ""
        copy_p["channel"] = target_channel
        copy_p["name"] = (new_name or f"{src.get('name', 'Perfil')} (Copia)").strip() or "Perfil (Copia)"
        copy_p["is_favorite"] = True
        return self.upsert_preset(copy_p)

    def delete_preset(self, preset_id: str) -> bool:
        customs = self.state.setdefault("custom_presets", [])
        before = len(customs)
        self.state["custom_presets"] = [p for p in customs if p.get("id") != preset_id]
        if len(self.state["custom_presets"]) != before:
            self.state.setdefault("preset_favorites", {}).pop(preset_id, None)
            self.save()
            return True
        return False

    def export_backup(self) -> dict[str, Any]:
        """Return a portable configuration snapshot excluding machine-specific hardware bindings."""
        st = self.state.get("settings", {})
        portable_settings_keys = (
            "theme",
            "simple_mode",
            "auto_route_apps",
            "restore_routes_on_exit",
            "auto_fallback",
            "auto_check_updates",
            "start_minimized",
        )
        mx = self.state.get("mixer", {})
        channels_out: dict[str, dict[str, Any]] = {}
        for ch in CHANNELS:
            ch_cfg = (mx.get("channels") or {}).get(ch) or {}
            channels_out[ch] = {
                "volume": float(ch_cfg.get("volume", 1.0)),
                "muted": bool(ch_cfg.get("muted", False)),
                "active_preset_id": ch_cfg.get("active_preset_id"),
            }
        return {
            "lsdmix_backup_version": 1,
            "app_version": __version__,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "custom_presets": copy.deepcopy(self.state.get("custom_presets", [])),
            "preset_favorites": copy.deepcopy(self.state.get("preset_favorites", {})),
            "mic_profiles": copy.deepcopy(self.state.get("mic_profiles", [])),
            "active_mic_profile_id": self.state.get("active_mic_profile_id"),
            "mic_dsp": copy.deepcopy(self.state.get("mic_dsp", {})),
            "app_rules": copy.deepcopy(self.state.get("app_rules", {})),
            "hotkeys": copy.deepcopy(self.state.get("hotkeys", {})),
            "settings": {k: st[k] for k in portable_settings_keys if k in st},
            "mixer": {
                "master_volume": float(mx.get("master_volume", 1.0)),
                "chatmix_balance": float(mx.get("chatmix_balance", 0.0)),
                "channels": channels_out,
            },
        }

    def import_backup(self, payload: dict[str, Any]) -> dict[str, int]:
        """Restore portable configuration from a backup JSON without overwriting device bindings."""
        if not isinstance(payload, dict):
            raise ValueError("El archivo no es un backup válido de LSDMix.")
        known_keys = {
            "lsdmix_backup_version",
            "schema_version",
            "custom_presets",
            "preset_favorites",
            "mic_profiles",
            "mic_dsp",
            "app_rules",
            "hotkeys",
            "settings",
            "mixer",
        }
        if not any(k in payload for k in known_keys):
            raise ValueError("El archivo no contiene datos reconocibles de LSDMix.")

        if isinstance(payload.get("custom_presets"), list):
            restored_presets: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for raw_p in payload["custom_presets"]:
                if not isinstance(raw_p, dict):
                    continue
                ch = str(raw_p.get("channel") or "game")
                if ch not in CHANNELS:
                    continue
                norm = self._normalize_editable_preset(raw_p)
                pid = str(raw_p.get("id") or "").strip() or f"custom-{uuid.uuid4().hex[:10]}"
                if pid in seen_ids:
                    continue
                seen_ids.add(pid)
                norm["id"] = pid
                norm["channel"] = ch
                norm["is_custom"] = True
                norm["is_factory"] = False
                norm["is_favorite"] = bool(raw_p.get("is_favorite", False))
                restored_presets.append(norm)
            self.state["custom_presets"] = restored_presets

        if isinstance(payload.get("preset_favorites"), dict):
            self.state["preset_favorites"] = {
                str(k): bool(v) for k, v in payload["preset_favorites"].items() if k
            }

        if isinstance(payload.get("mic_profiles"), list):
            restored_mics: list[dict[str, Any]] = []
            seen_mic_ids: set[str] = set()
            for mp in payload["mic_profiles"]:
                if not isinstance(mp, dict):
                    continue
                mid = str(mp.get("id") or "").strip() or f"micp-{uuid.uuid4().hex[:8]}"
                name = str(mp.get("name") or "").strip()[:48]
                settings_obj = mp.get("settings")
                if not name or not isinstance(settings_obj, dict) or mid in seen_mic_ids:
                    continue
                seen_mic_ids.add(mid)
                restored_mics.append({
                    "id": mid,
                    "name": name,
                    "settings": copy.deepcopy(settings_obj),
                })
            self.state["mic_profiles"] = restored_mics
            act_mp = payload.get("active_mic_profile_id")
            self.state["active_mic_profile_id"] = act_mp if act_mp in seen_mic_ids else None

        if isinstance(payload.get("mic_dsp"), dict):
            src_md = payload["mic_dsp"]
            dst_md = self.state.setdefault("mic_dsp", {})
            valid_engines = {"rnnoise", "deepfilternet3", "dpdfnet", "nvidia_maxine", "none", "raw"}
            if "engine" in src_md and str(src_md["engine"]) in valid_engines:
                dst_md["engine"] = str(src_md["engine"])
                dst_md["ai_denoise_enabled"] = dst_md["engine"] not in ("none", "raw")
            for k in ("nvidia_mode", "enabled", "bypass_all", "gate_enabled", "silero_vad_enabled", "compressor_enabled", "sidetone_enabled"):
                if k in src_md:
                    dst_md[k] = bool(src_md[k]) if k != "nvidia_mode" else str(src_md[k])
            if "ai_strength" in src_md:
                dst_md["ai_strength"] = max(0.0, min(1.0, float(src_md["ai_strength"])))
            if "post_filter_beta" in src_md:
                dst_md["post_filter_beta"] = max(0.0, min(0.05, float(src_md["post_filter_beta"])))
            if "vad_sensitivity" in src_md:
                dst_md["vad_sensitivity"] = max(0.05, min(0.95, float(src_md["vad_sensitivity"])))
            if "gate_threshold_db" in src_md:
                dst_md["gate_threshold_db"] = max(-80.0, min(-10.0, float(src_md["gate_threshold_db"])))
            if "gain_db" in src_md:
                dst_md["gain_db"] = max(-12.0, min(18.0, float(src_md["gain_db"])))
            if "sidetone_volume" in src_md:
                dst_md["sidetone_volume"] = max(0.0, min(1.0, float(src_md["sidetone_volume"])))

        if isinstance(payload.get("app_rules"), dict):
            self.state["app_rules"] = {
                str(exe).strip().lower(): str(ch)
                for exe, ch in payload["app_rules"].items()
                if str(exe).strip() and str(ch) in OUTPUT_CHANNELS
            }

        if isinstance(payload.get("hotkeys"), dict):
            src_hk = payload["hotkeys"]
            dst_hk = self.state.setdefault(
                "hotkeys", {"enabled": False, "volume_step": 5, "mic_mute_beep": True, "bindings": {}}
            )
            if "enabled" in src_hk:
                dst_hk["enabled"] = bool(src_hk["enabled"])
            if "volume_step" in src_hk:
                dst_hk["volume_step"] = max(1, min(25, int(src_hk["volume_step"])))
            if "mic_mute_beep" in src_hk:
                dst_hk["mic_mute_beep"] = bool(src_hk["mic_mute_beep"])
            if isinstance(src_hk.get("bindings"), dict):
                dst_hk["bindings"] = {
                    str(k): str(v) for k, v in src_hk["bindings"].items() if str(k).strip() and str(v).strip()
                }

        if isinstance(payload.get("settings"), dict):
            portable_settings_keys = {
                "theme",
                "simple_mode",
                "auto_route_apps",
                "restore_routes_on_exit",
                "auto_fallback",
                "auto_check_updates",
                "start_minimized",
            }
            dst_st = self.state.setdefault("settings", {})
            for k, v in payload["settings"].items():
                if k in portable_settings_keys:
                    dst_st[k] = str(v) if k == "theme" else bool(v)

        if isinstance(payload.get("mixer"), dict):
            src_mx = payload["mixer"]
            dst_mx = self.state.setdefault("mixer", {})
            if isinstance(src_mx.get("master_volume"), (int, float)):
                dst_mx["master_volume"] = max(0.0, min(1.0, float(src_mx["master_volume"])))
            if isinstance(src_mx.get("chatmix_balance"), (int, float)):
                dst_mx["chatmix_balance"] = max(-1.0, min(1.0, float(src_mx["chatmix_balance"])))
            valid_preset_ids = {p.get("id") for p in self.get_all_presets() if p.get("id")}
            dst_chs = dst_mx.setdefault("channels", {})
            for ch in CHANNELS:
                src_ch = (src_mx.get("channels") or {}).get(ch)
                if not isinstance(src_ch, dict):
                    continue
                dst_ch = dst_chs.setdefault(ch, {"volume": 1.0, "muted": False, "active_preset_id": f"builtin-flat-{ch}"})
                if isinstance(src_ch.get("volume"), (int, float)):
                    dst_ch["volume"] = max(0.0, min(1.0, float(src_ch["volume"])))
                if "muted" in src_ch:
                    dst_ch["muted"] = bool(src_ch["muted"])
                pid = src_ch.get("active_preset_id")
                if pid and pid in valid_preset_ids:
                    dst_ch["active_preset_id"] = str(pid)

        self.save()
        return {
            "custom_presets": len(self.state.get("custom_presets", [])),
            "mic_profiles": len(self.state.get("mic_profiles", [])),
            "app_rules": len(self.state.get("app_rules", {})),
        }
