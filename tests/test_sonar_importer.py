"""Unit tests for LSDMix's SteelSeries Sonar database importer."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from lsdmix.sonar_importer import (
    export_sonar_database,
    format_active_band_summary,
    normalize_filter_band,
)


class SonarImporterTests(unittest.TestCase):
    def test_normalize_filter_band_types(self) -> None:
        band = normalize_filter_band(
            1,
            {
                "enabled": True,
                "qFactor": 0.7071,
                "frequency": 31.0,
                "gain": -12.0,
                "type": "lowShelving",
            },
        )
        self.assertEqual(band["band"], 1)
        self.assertEqual(band["type"], "low_shelf")
        self.assertEqual(band["frequency_hz"], 31.0)
        self.assertEqual(band["gain_db"], -12.0)
        self.assertEqual(band["q"], 0.7071)

    def test_export_synthetic_sonar_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "database.db"
            out_dir = tmp / "presets"

            conn = sqlite3.connect(str(db_path))
            cur = conn.cursor()
            cur.execute("CREATE TABLE key_value (key TEXT, value TEXT)")
            cur.execute("CREATE TABLE selected_config (vad INTEGER, config_id TEXT)")
            cur.execute(
                """
                CREATE TABLE configs (
                    id TEXT, name TEXT, vad INTEGER, data TEXT,
                    default_data TEXT, is_preset INTEGER, is_favorite INTEGER
                )
                """
            )

            cur.executemany(
                "INSERT INTO key_value (key, value) VALUES (?, ?)",
                [
                    ("MODE", "Classic"),
                    ("CLASSIC_GAME_VOLUME", "0.7"),
                    ("CLASSIC_GAME_MUTE", "False"),
                    ("CLASSIC_AUX_VOLUME", "0.05"),
                    ("LAST_SELECTED_GAME_NAME", "Auriculares (H510-PRO)"),
                ],
            )

            game_data = {
                "globalEnableState": True,
                "generalGain": 0,
                "bassBoostState": {"enabled": True, "value": 1.5},
                "trebleBoostState": {"enabled": False, "value": 5.0},
                "parametricEQ": {
                    "enabled": True,
                    "filter1": {
                        "enabled": True,
                        "qFactor": 1.5,
                        "frequency": 125,
                        "gain": 5.0,
                        "type": "peakingEQ",
                    },
                },
            }
            mic_data = {
                "globalEnableState": True,
                "noiseCancelingState": {"enabled": True, "value": 0.95},
                "noiseGateState": {"enabled": True, "value": -47.0},
                "parametricEQ": {
                    "enabled": True,
                    "filter1": {
                        "enabled": True,
                        "qFactor": 0.7071,
                        "frequency": 31,
                        "gain": -12.0,
                        "type": "lowShelving",
                    },
                },
            }

            cur.execute(
                "INSERT INTO configs VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("cfg-compe", "Compe", 1, json.dumps(game_data), None, 0, 1),
            )
            cur.execute(
                "INSERT INTO configs VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("cfg-mic", "Broadcast Low Pitch", 3, json.dumps(mic_data), json.dumps(mic_data), 1, 1),
            )
            cur.execute("INSERT INTO selected_config VALUES (1, 'cfg-compe')")
            cur.execute("INSERT INTO selected_config VALUES (3, 'cfg-mic')")
            conn.commit()
            conn.close()

            res = export_sonar_database(db_path=db_path, output_dir=out_dir)
            self.assertEqual(res["total_catalog_presets"], 2)
            self.assertEqual(res["user_presets_count"], 2)
            self.assertTrue((out_dir / "user_profile.json").exists())
            self.assertTrue((out_dir / "sonar_catalog_full.json").exists())

            profile = json.loads((out_dir / "user_profile.json").read_text(encoding="utf-8"))
            self.assertEqual(profile["mixer"]["channels"]["game"]["volume"], 0.7)
            self.assertEqual(profile["mixer"]["channels"]["aux"]["volume"], 0.05)

            compe = profile["presets"]["game"][0]
            self.assertTrue(compe["is_active"])
            self.assertTrue(compe["is_custom"])
            self.assertEqual(compe["audio_enhancements"]["bass_boost_db"], 1.5)
            self.assertEqual(compe["audio_enhancements"]["treble_boost_db"], 0.0)
            self.assertIn("peaking@125Hz(+5dB, Q=1.5)", format_active_band_summary(compe))

            mic = profile["presets"]["mic"][0]
            self.assertEqual(mic["voice_dsp"]["ai_noise_canceling"]["strength"], 0.95)
            self.assertEqual(mic["voice_dsp"]["noise_gate"]["threshold_db"], -47.0)


if __name__ == "__main__":
    unittest.main()
