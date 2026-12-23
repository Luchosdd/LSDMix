"""Extractor and normalizer for SteelSeries Sonar SQLite preset databases.

Reads Sonar's local SQLite database safely (via a temporary read-only copy so
it never locks or modifies SteelSeries GG) and exports:
  1. ``presets/user_profile.json``: The user's current mixer state (channel
     volumes, mutes, target hardware names) plus all active, custom, favorite,
     and pinned presets normalized for LSDMix's DSP engine.
  2. ``presets/sonar_catalog_full.json``: Full backup of every preset in Sonar
     (400+ official game/chat/mic/media/aux presets) so nothing is lost once
     SteelSeries GG is uninstalled.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SONAR_DB = Path(r"C:\ProgramData\SteelSeries\GG\apps\sonar\db\database.db")

VAD_TO_CHANNEL: dict[int, str] = {
    1: "game",
    2: "chat",
    3: "mic",
    4: "media",
    5: "aux",
}

FILTER_TYPE_MAP: dict[str, str] = {
    "peakingEQ": "peaking",
    "lowShelving": "low_shelf",
    "highShelving": "high_shelf",
    "highPass": "high_pass",
    "lowPass": "low_pass",
    "notchFilter": "notch",
}

PINNED_PRESET_NAMES: set[str] = {
    "League of Legends",
}


def normalize_filter_band(index: int, raw_band: dict[str, Any]) -> dict[str, Any]:
    """Convert a Sonar filter1..filter10 object into LSDMix biquad format."""
    raw_type = str(raw_band.get("type", "peakingEQ"))
    if raw_type not in FILTER_TYPE_MAP:
        raise ValueError(f"Unsupported Sonar filter type: {raw_type!r}")

    return {
        "band": index,
        "enabled": bool(raw_band.get("enabled", False)),
        "type": FILTER_TYPE_MAP[raw_type],
        "sonar_type": raw_type,
        "frequency_hz": round(float(raw_band.get("frequency", 1000.0)), 4),
        "gain_db": round(float(raw_band.get("gain", 0.0)), 4),
        "q": round(float(raw_band.get("qFactor", 0.7071)), 4),
    }


def normalize_preset(
    row: dict[str, Any],
    selected_by_channel: dict[str, str],
) -> dict[str, Any]:
    """Normalize a raw ``configs`` table row into LSDMix preset schema."""
    vad = int(row["vad"])
    channel = VAD_TO_CHANNEL.get(vad, f"unknown_{vad}")
    raw_data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
    default_data = (
        json.loads(row["default_data"])
        if isinstance(row.get("default_data"), str) and row.get("default_data")
        else None
    )

    peq = raw_data.get("parametricEQ", {})
    bands: list[dict[str, Any]] = []
    for idx in range(1, 11):
        key = f"filter{idx}"
        if key in peq and isinstance(peq[key], dict):
            bands.append(normalize_filter_band(idx, peq[key]))

    is_voice_bus = channel in ("chat", "mic")

    preset: dict[str, Any] = {
        "id": row["id"],
        "name": row["name"],
        "channel": channel,
        "sonar_vad": vad,
        "is_active": selected_by_channel.get(channel) == row["id"],
        "is_custom": not bool(row["is_preset"]),
        "is_favorite": bool(row["is_favorite"]),
        "is_modified_from_factory": (
            raw_data != default_data if default_data is not None else not bool(row["is_preset"])
        ),
        "global_enabled": bool(raw_data.get("globalEnableState", True)),
        "eq_enabled": bool(peq.get("enabled", True)),
        "preamp_db": round(float(raw_data.get("generalGain", 0.0)), 4),
        "bands": bands,
    }

    if is_voice_bus:
        nc = raw_data.get("noiseCancelingState", {})
        ng = raw_data.get("noiseGateState", {})
        auto_ng = raw_data.get("automaticNoiseGateState", {})
        nr = raw_data.get("noiseReductionState", {})
        impact = raw_data.get("impactNoiseReductionState", {})
        stabilizer = raw_data.get("volumeStabilizerState", {})

        preset["voice_dsp"] = {
            "ai_noise_canceling": {
                "enabled": bool(nc.get("enabled", False)),
                "strength": round(float(nc.get("value", 0.0)), 4),
            },
            "noise_gate": {
                "enabled": bool(ng.get("enabled", False)),
                "threshold_db": round(float(ng.get("value", -60.0)), 2),
                "auto_enabled": bool(auto_ng.get("enabled", False)),
            },
            "compressor_stabilizer": {
                "enabled": bool(stabilizer.get("enabled", False)),
                "amount": round(float(stabilizer.get("value", 0.0)), 4),
            },
            "legacy_noise_reduction": {
                "background_enabled": bool(nr.get("enabled", False)),
                "background_amount": round(float(nr.get("value", 0.0)), 4),
                "impact_enabled": bool(impact.get("enabled", False)),
                "impact_amount": round(float(impact.get("value", 0.0)), 4),
            },
            "echo_canceling": bool(raw_data.get("acousticEchoCancelingState", False)),
        }
    else:
        bass = raw_data.get("bassBoostState", {})
        treble = raw_data.get("trebleBoostState", {})
        clarity = raw_data.get("voiceClarityState", {})
        smart_vol = raw_data.get("smartVolume", {})

        preset["audio_enhancements"] = {
            "bass_boost_db": (
                round(float(bass.get("value", 0.0)), 3) if bass.get("enabled") else 0.0
            ),
            "treble_boost_db": (
                round(float(treble.get("value", 0.0)), 3) if treble.get("enabled") else 0.0
            ),
            "voice_clarity": (
                round(float(clarity.get("value", 0.0)), 3) if clarity.get("enabled") else 0.0
            ),
            "smart_volume": {
                "enabled": bool(smart_vol.get("enabled", False)),
                "level": round(float(smart_vol.get("volumeLevel", 0.0)), 3),
                "loudness": str(smart_vol.get("loudness", "balanced")),
            },
            "virtual_surround": {
                "enabled": bool(raw_data.get("virtualSurroundState", False)),
                "reverb_gain_db": round(float(raw_data.get("reverbGainDB", 0.0)), 3),
                "form_factor": str(raw_data.get("formFactor", "headphones")),
            },
        }

    return preset


def _parse_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "yes")


def _parse_float(val: str | None, default: float = 1.0) -> float:
    if val is None:
        return default
    try:
        return round(float(val), 4)
    except ValueError:
        return default


def extract_mixer_state(kv: dict[str, str], selected_by_channel: dict[str, str]) -> dict[str, Any]:
    """Extract classic mixer volumes, mutes, and hardware bindings from Sonar key_value."""
    return {
        "mode": kv.get("MODE", "Classic"),
        "channels": {
            "game": {
                "volume": _parse_float(kv.get("CLASSIC_GAME_VOLUME"), 1.0),
                "muted": _parse_bool(kv.get("CLASSIC_GAME_MUTE"), False),
                "target_device_name": kv.get("LAST_SELECTED_GAME_NAME", ""),
                "target_device_id": kv.get("LAST_SELECTED_GAME", ""),
                "active_preset_id": selected_by_channel.get("game"),
            },
            "chat": {
                "volume": _parse_float(kv.get("CLASSIC_CHAT_RENDER_VOLUME"), 1.0),
                "muted": _parse_bool(kv.get("CLASSIC_CHAT_RENDER_MUTE"), False),
                "target_device_name": kv.get("LAST_SELECTED_CHAT_RENDER_NAME", ""),
                "target_device_id": kv.get("LAST_SELECTED_CHAT_RENDER", ""),
                "active_preset_id": selected_by_channel.get("chat"),
            },
            "media": {
                "volume": _parse_float(kv.get("CLASSIC_MEDIA_VOLUME"), 1.0),
                "muted": _parse_bool(kv.get("CLASSIC_MEDIA_MUTE"), False),
                "target_device_name": kv.get("LAST_SELECTED_MEDIA_NAME", ""),
                "target_device_id": kv.get("LAST_SELECTED_MEDIA", ""),
                "active_preset_id": selected_by_channel.get("media"),
            },
            "aux": {
                "volume": _parse_float(kv.get("CLASSIC_AUX_VOLUME"), 1.0),
                "muted": _parse_bool(kv.get("CLASSIC_AUX_MUTE"), False),
                "target_device_name": kv.get("LAST_SELECTED_AUX_NAME", ""),
                "target_device_id": kv.get("LAST_SELECTED_AUX", ""),
                "active_preset_id": selected_by_channel.get("aux"),
            },
            "mic": {
                "volume": _parse_float(kv.get("CLASSIC_CHAT_CAPTURE_VOLUME"), 1.0),
                "muted": _parse_bool(kv.get("CLASSIC_CHAT_CAPTURE_MUTE"), False),
                "source_device_name": kv.get("LAST_SELECTED_CHAT_CAPTURE_NAME", ""),
                "source_device_id": kv.get("LAST_SELECTED_CHAT_CAPTURE", ""),
                "active_preset_id": selected_by_channel.get("mic"),
            },
        },
    }


def export_sonar_database(
    db_path: Path = DEFAULT_SONAR_DB,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Read Sonar DB via a temporary snapshot and write LSDMix JSON exports."""
    if not db_path.exists():
        raise FileNotFoundError(f"Sonar database not found at: {db_path}")

    if output_dir is None:
        output_dir = Path(__file__).resolve().parent.parent / "presets"
    output_dir.mkdir(parents=True, exist_ok=True)

    fd, tmp_str = tempfile.mkstemp(prefix="lsdmix_sonar_", suffix=".db")
    os.close(fd)
    tmp_path = Path(tmp_str)

    try:
        shutil.copy2(db_path, tmp_path)
        conn = sqlite3.connect(str(tmp_path))
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()

            kv_rows = cur.execute("SELECT key, value FROM key_value").fetchall()
            kv = {str(r["key"]): str(r["value"]) for r in kv_rows}

            sel_rows = cur.execute("SELECT vad, config_id FROM selected_config").fetchall()
            selected_by_channel = {
                VAD_TO_CHANNEL.get(int(r["vad"]), f"unknown_{r['vad']}"): str(r["config_id"])
                for r in sel_rows
            }

            config_rows = cur.execute(
                """
                SELECT id, name, vad, data, default_data, is_preset, is_favorite
                FROM configs
                ORDER BY vad, is_preset ASC, is_favorite DESC, name ASC
                """
            ).fetchall()
        finally:
            conn.close()
    finally:
        tmp_path.unlink(missing_ok=True)

    all_presets: list[dict[str, Any]] = []
    user_presets_by_channel: dict[str, list[dict[str, Any]]] = {
        ch: [] for ch in VAD_TO_CHANNEL.values()
    }

    for r in config_rows:
        row_dict = dict(r)
        norm = normalize_preset(row_dict, selected_by_channel)
        all_presets.append(norm)

        if (
            norm["is_active"]
            or norm["is_custom"]
            or norm["is_favorite"]
            or norm["name"] in PINNED_PRESET_NAMES
        ):
            user_presets_by_channel.setdefault(norm["channel"], []).append(norm)

    exported_at = datetime.now(timezone.utc).isoformat()
    mixer_state = extract_mixer_state(kv, selected_by_channel)

    user_profile = {
        "schema_version": 1,
        "exported_at": exported_at,
        "source_db": str(db_path),
        "mixer": mixer_state,
        "presets": user_presets_by_channel,
    }

    full_catalog = {
        "schema_version": 1,
        "exported_at": exported_at,
        "source_db": str(db_path),
        "total_presets": len(all_presets),
        "presets": all_presets,
    }

    user_profile_path = output_dir / "user_profile.json"
    catalog_path = output_dir / "sonar_catalog_full.json"

    user_profile_path.write_text(
        json.dumps(user_profile, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    catalog_path.write_text(
        json.dumps(full_catalog, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    return {
        "user_profile_path": user_profile_path,
        "catalog_path": catalog_path,
        "total_catalog_presets": len(all_presets),
        "user_presets_count": sum(len(v) for v in user_presets_by_channel.values()),
        "user_profile": user_profile,
    }


def format_active_band_summary(preset: dict[str, Any]) -> str:
    """Return a concise human-readable summary of non-zero or non-peaking bands."""
    active_parts: list[str] = []
    for b in preset.get("bands", []):
        if not b["enabled"]:
            continue
        is_flat_peaking = b["type"] == "peaking" and abs(b["gain_db"]) < 1e-3
        if not is_flat_peaking:
            sign = "+" if b["gain_db"] > 0 else ""
            if b["type"] in ("high_pass", "low_pass", "notch"):
                active_parts.append(f"{b['type']}@{b['frequency_hz']:g}Hz(Q={b['q']:g})")
            else:
                active_parts.append(
                    f"{b['type']}@{b['frequency_hz']:g}Hz({sign}{b['gain_db']:g}dB, Q={b['q']:g})"
                )
    return ", ".join(active_parts) if active_parts else "Flat (0 dB)"


def main() -> None:
    parser = argparse.ArgumentParser(description="Export SteelSeries Sonar presets for LSDMix.")
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_SONAR_DB,
        help="Path to SteelSeries Sonar database.db",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory for exported JSON files (defaults to LSDMix/presets)",
    )
    args = parser.parse_args()

    result = export_sonar_database(db_path=args.db, output_dir=args.out)
    profile = result["user_profile"]

    print(f"Exported {result['user_presets_count']} personal/pinned presets -> {result['user_profile_path']}")
    print(f"Exported {result['total_catalog_presets']} full catalog presets -> {result['catalog_path']}\n")

    print("=== ACTIVE MIXER SNAPSHOT ===")
    for ch, state in profile["mixer"]["channels"].items():
        dev = state.get("target_device_name") or state.get("source_device_name")
        vol_pct = round(state["volume"] * 100)
        print(f"  [{ch.upper():5s}] vol={vol_pct:3d}% | muted={state['muted']} | device={dev}")

    print("\n=== RESCUED USER & PINNED PRESETS ===")
    for ch, plist in profile["presets"].items():
        for p in plist:
            tag = "[ACTIVE] " if p["is_active"] else (" [CUSTOM] " if p["is_custom"] else "         ")
            summary = format_active_band_summary(p)
            extra = ""
            if "audio_enhancements" in p:
                enh = p["audio_enhancements"]
                boosts = []
                if enh["bass_boost_db"]:
                    boosts.append(f"Bass+{enh['bass_boost_db']:g}")
                if enh["treble_boost_db"]:
                    boosts.append(f"Treble+{enh['treble_boost_db']:g}")
                if enh["voice_clarity"]:
                    boosts.append(f"Clarity+{enh['voice_clarity']:g}")
                if enh["virtual_surround"]["enabled"]:
                    boosts.append("Surround:ON")
                if boosts:
                    extra = f" | [{', '.join(boosts)}]"
            elif "voice_dsp" in p:
                vdsp = p["voice_dsp"]
                vparts = []
                if vdsp["ai_noise_canceling"]["enabled"]:
                    vparts.append(f"ClearCastAI={round(vdsp['ai_noise_canceling']['strength']*100)}%")
                if vdsp["noise_gate"]["enabled"]:
                    vparts.append(f"Gate={vdsp['noise_gate']['threshold_db']:g}dB")
                if vparts:
                    extra = f" | [{', '.join(vparts)}]"
            print(f"  [{ch.upper():5s}] {tag}{p['name']}: {summary}{extra}")


if __name__ == "__main__":
    main()
