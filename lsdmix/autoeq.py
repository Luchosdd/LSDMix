"""EqualizerAPO / AutoEq.app parser and exporter for LSDMix 10-band parametric EQ."""

from __future__ import annotations

import math
import re
from typing import Any

STANDARD_FREQS = (31.0, 62.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)

_APO_TYPE_MAP = {
    "PK": "peaking",
    "PEQ": "peaking",
    "PEAKING": "peaking",
    "LS": "low_shelf",
    "LSC": "low_shelf",
    "LSQ": "low_shelf",
    "HS": "high_shelf",
    "HSC": "high_shelf",
    "HSQ": "high_shelf",
    "LP": "low_pass",
    "LPQ": "low_pass",
    "HP": "high_pass",
    "HPQ": "high_pass",
    "NO": "notch",
}

_EXPORT_TYPE_MAP = {
    "peaking": "PK",
    "low_shelf": "LSC",
    "high_shelf": "HSC",
    "low_pass": "LPQ",
    "high_pass": "HPQ",
    "notch": "NO",
}

_NO_GAIN_TYPES = frozenset({"low_pass", "high_pass", "notch"})

_PREAMP_RE = re.compile(r"^\s*Preamp\s*:\s*([+-]?\d+(?:[.,]\d+)?)\s*dB?", re.IGNORECASE)
_FILTER_RE = re.compile(
    r"^\s*Filter(?:\s+\d+)?\s*:\s*(ON|OFF)\s+([A-Za-z]+)(.*)$",
    re.IGNORECASE,
)
_FC_RE = re.compile(r"\bFc\s+(\d+(?:[.,]\d+)?)\s*(?:Hz)?", re.IGNORECASE)
_GAIN_RE = re.compile(r"\bGain\s+([+-]?\d+(?:[.,]\d+)?)\s*(?:dB)?", re.IGNORECASE)
_Q_RE = re.compile(r"\bQ\s+(\d+(?:[.,]\d+)?)", re.IGNORECASE)
_GRAPHIC_EQ_RE = re.compile(r"^\s*GraphicEQ\s*:\s*(.+)$", re.IGNORECASE)


def _to_float(token: str) -> float:
    return float(token.replace(",", "."))


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _pad_to_10_bands(bands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort bands by frequency and pad unused slots up to 10 with disabled peaking bands."""
    result = [dict(b) for b in bands[:10]]
    used_freqs = [b["frequency_hz"] for b in result]

    for std_f in STANDARD_FREQS:
        if len(result) >= 10:
            break
        # Pick standard frequencies that aren't very close (within ~18% in log space) to an existing band
        if all(abs(math.log10(std_f / max(uf, 1.0))) > 0.09 for uf in used_freqs):
            result.append(
                {
                    "band": len(result) + 1,
                    "enabled": False,
                    "type": "peaking",
                    "frequency_hz": float(std_f),
                    "gain_db": 0.0,
                    "q": 0.7071,
                }
            )
            used_freqs.append(std_f)

    # Fallback pad if somehow still < 10
    while len(result) < 10:
        fallback_f = STANDARD_FREQS[len(result) % len(STANDARD_FREQS)]
        result.append(
            {
                "band": len(result) + 1,
                "enabled": False,
                "type": "peaking",
                "frequency_hz": float(fallback_f),
                "gain_db": 0.0,
                "q": 0.7071,
            }
        )

    result.sort(key=lambda b: float(b["frequency_hz"]))
    for idx, b in enumerate(result, start=1):
        b["band"] = idx
    return result


def _parse_graphic_eq(payload: str) -> tuple[float, list[dict[str, Any]], int]:
    """Interpolate an EqualizerAPO GraphicEQ curve onto LSDMix's 10 logarithmic bands."""
    points: list[tuple[float, float]] = []
    for chunk in payload.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split()
        if len(parts) < 2:
            continue
        try:
            f = _to_float(parts[0])
            g = _to_float(parts[1])
        except ValueError:
            continue
        if f > 0:
            points.append((f, g))

    if len(points) < 2:
        raise ValueError("La línea GraphicEQ no contiene suficientes puntos válidos.")

    points.sort(key=lambda p: p[0])
    log_pts = [(math.log10(f), g) for f, g in points]

    def interp_db(target_hz: float) -> float:
        tx = math.log10(target_hz)
        if tx <= log_pts[0][0]:
            return log_pts[0][1]
        if tx >= log_pts[-1][0]:
            return log_pts[-1][1]
        for i in range(len(log_pts) - 1):
            x0, y0 = log_pts[i]
            x1, y1 = log_pts[i + 1]
            if x0 <= tx <= x1:
                if abs(x1 - x0) < 1e-9:
                    return y0
                t = (tx - x0) / (x1 - x0)
                return y0 + t * (y1 - y0)
        return 0.0

    bands: list[dict[str, Any]] = []
    max_gain = 0.0
    for idx, freq in enumerate(STANDARD_FREQS, start=1):
        g = _clamp(round(interp_db(freq) * 2.0) / 2.0, -15.0, 15.0)
        if g > max_gain:
            max_gain = g
        bands.append(
            {
                "band": idx,
                "enabled": abs(g) > 1e-3,
                "type": "peaking",
                "frequency_hz": float(freq),
                "gain_db": g,
                "q": 1.41,
            }
        )

    preamp = _clamp(round((-max_gain) * 2.0) / 2.0, -12.0, 0.0) if max_gain > 0 else 0.0
    return preamp, bands, len(points)


def parse_autoeq_text(
    text: str,
    channel: str = "media",
    default_name: str = "AutoEq Import",
) -> dict[str, Any]:
    """Parse EqualizerAPO ParametricEQ (or GraphicEQ fallback) text into an LSDMix preset."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Pegá un texto de AutoEq / EqualizerAPO o cargá un archivo .txt.")

    warnings: list[str] = []
    preamp_db: float | None = None
    parsed_filters: list[dict[str, Any]] = []
    graphic_payload: str | None = None
    unsupported_types: set[str] = set()

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        m_pre = _PREAMP_RE.match(stripped)
        if m_pre:
            preamp_db = _clamp(round(_to_float(m_pre.group(1)) * 2.0) / 2.0, -12.0, 12.0)
            continue

        m_gfx = _GRAPHIC_EQ_RE.match(stripped)
        if m_gfx:
            graphic_payload = m_gfx.group(1)
            continue

        m_flt = _FILTER_RE.match(stripped)
        if m_flt:
            enabled = m_flt.group(1).upper() == "ON"
            raw_type = m_flt.group(2).upper()
            rest = m_flt.group(3)

            ftype = _APO_TYPE_MAP.get(raw_type)
            if not ftype:
                unsupported_types.add(raw_type)
                continue

            m_fc = _FC_RE.search(rest)
            if not m_fc:
                continue
            freq = _clamp(_to_float(m_fc.group(1)), 20.0, 20000.0)

            gain = 0.0
            if ftype not in _NO_GAIN_TYPES:
                m_gain = _GAIN_RE.search(rest)
                if m_gain:
                    gain = _clamp(_to_float(m_gain.group(1)), -15.0, 15.0)
                    raw_gain = _to_float(m_gain.group(1))
                    if abs(raw_gain) > 15.0:
                        warnings.append(
                            f"Una banda ({round(freq)} Hz) tenía {raw_gain:+.1f} dB y se limitó al rango de ±15 dB."
                        )

            m_q = _Q_RE.search(rest)
            q_val = _clamp(_to_float(m_q.group(1)), 0.1, 12.0) if m_q else 0.7071

            parsed_filters.append(
                {
                    "enabled": enabled,
                    "type": ftype,
                    "frequency_hz": round(freq, 1),
                    "gain_db": round(gain, 2),
                    "q": round(q_val, 3),
                }
            )

    if unsupported_types:
        warnings.append(
            f"Se ignoraron tipos de filtro no soportados: {', '.join(sorted(unsupported_types))}."
        )

    if parsed_filters:
        total_parsed = len(parsed_filters)
        # Drop disabled or unity-gain peaking/shelf filters when reducing
        active = [
            f for f in parsed_filters
            if f["enabled"] and (f["type"] in _NO_GAIN_TYPES or abs(f["gain_db"]) > 1e-3)
        ]
        if len(active) > 10:
            # Keep HP/LP/Notch first, then strongest |gain_db|
            active.sort(
                key=lambda f: (
                    0 if f["type"] in _NO_GAIN_TYPES else 1,
                    -abs(f["gain_db"]),
                )
            )
            kept = active[:10]
            warnings.append(
                f"El perfil tenía {len(active)} filtros activos; se conservaron los 10 de mayor impacto."
            )
        else:
            kept = active

        imported_count = len(kept)
        if imported_count == 0:
            raise ValueError("Todos los filtros detectados están apagados o en 0 dB.")

        bands = _pad_to_10_bands(kept)
        final_preamp = preamp_db if preamp_db is not None else 0.0
        preset_format = "parametric"
    elif graphic_payload is not None:
        gfx_preamp, bands, num_pts = _parse_graphic_eq(graphic_payload)
        total_parsed = num_pts
        imported_count = sum(1 for b in bands if b["enabled"])
        final_preamp = preamp_db if preamp_db is not None else gfx_preamp
        preset_format = "graphic"
        warnings.append(
            "Se detectó formato GraphicEQ y se interpoló a 10 bandas. Para máxima precisión, en AutoEq.app elegí \"EqualizerAPO ParametricEQ\"."
        )
    else:
        raise ValueError(
            "No se encontraron filtros válidos. Asegurate de pegar el resultado en formato \"EqualizerAPO ParametricEQ\" desde AutoEq.app."
        )

    clean_name = (default_name or "AutoEq Import").strip() or "AutoEq Import"
    preset = {
        "name": clean_name,
        "channel": channel,
        "is_custom": True,
        "is_favorite": True,
        "global_enabled": True,
        "eq_enabled": True,
        "preamp_db": round(float(final_preamp), 1),
        "bands": bands,
        "audio_enhancements": {
            "bass_boost_db": 0.0,
            "treble_boost_db": 0.0,
            "voice_clarity": 0.0,
        },
    }

    return {
        "preset": preset,
        "warnings": warnings,
        "stats": {
            "format": preset_format,
            "parsed_filters": total_parsed,
            "imported_filters": imported_count,
            "preamp_db": round(float(final_preamp), 1),
        },
    }


def export_preset_to_apo(preset: dict[str, Any]) -> str:
    """Serialize an LSDMix preset into standard EqualizerAPO ParametricEQ text."""
    name = (preset.get("name") or "LSDMix Preset").strip()
    preamp = float(preset.get("preamp_db", 0.0))
    lines = [
        f"# LSDMix Preset: {name}",
        f"Preamp: {preamp:+.1f} dB",
    ]

    bands = list(preset.get("bands") or [])
    for idx, b in enumerate(bands[:10], start=1):
        enabled = "ON" if b.get("enabled", True) else "OFF"
        btype = str(b.get("type", "peaking"))
        apo_code = _EXPORT_TYPE_MAP.get(btype, "PK")
        freq = float(b.get("frequency_hz", 1000.0))
        freq_str = f"{freq:.0f}" if abs(freq - round(freq)) < 0.05 else f"{freq:.1f}"
        gain = float(b.get("gain_db", 0.0))
        q_val = float(b.get("q", 0.7071))

        if btype in _NO_GAIN_TYPES:
            lines.append(f"Filter {idx}: {enabled} {apo_code} Fc {freq_str} Hz Q {q_val:.2f}")
        else:
            lines.append(
                f"Filter {idx}: {enabled} {apo_code} Fc {freq_str} Hz Gain {gain:+.1f} dB Q {q_val:.2f}"
            )

    enh = preset.get("audio_enhancements") or {}
    bass = float(enh.get("bass_boost_db", 0.0))
    clarity = float(enh.get("voice_clarity", 0.0))
    treble = float(enh.get("treble_boost_db", 0.0))
    if any(abs(v) > 1e-3 for v in (bass, clarity, treble)):
        lines.append(
            f"# LSDMix Ajuste Rapido: Bass {bass:+.1f} dB | Clarity {clarity:+.1f} dB | Treble {treble:+.1f} dB"
        )

    return "\n".join(lines) + "\n"
