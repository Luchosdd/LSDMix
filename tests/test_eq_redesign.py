"""Unit tests for v1.2.0 EQ redesign: AutoEq parser/exporter, factory protection, favorites & cloning."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from lsdmix.autoeq import export_preset_to_apo, parse_autoeq_text
from lsdmix.config import ConfigStore
from lsdmix.server import create_app
from lsdmix.service import LSDMixService


class TestAutoEqParserAndExporter(unittest.TestCase):
    def test_parse_parametric_apo_all_filter_types_and_comma_decimal(self) -> None:
        text = """
        # Sample AutoEq ParametricEQ
        Preamp: -6,5 dB
        Filter 1: ON LSC Fc 105 Hz Gain 5,5 dB Q 0,70
        Filter 2: ON PK Fc 250 Hz Gain -2.3 dB Q 1.41
        Filter 3: ON HSC Fc 6000 Hz Gain 3.0 dB Q 0.71
        Filter 4: ON HPQ Fc 28 Hz Q 0.71
        Filter 5: ON LPQ Fc 18000 Hz Q 0.71
        Filter 6: ON NO Fc 4000 Hz Q 4.50
        Filter 7: OFF PK Fc 1000 Hz Gain 8.0 dB Q 2.00
        """
        res = parse_autoeq_text(text, channel="media", default_name="HD 560S")
        preset = res["preset"]
        self.assertEqual(preset["name"], "HD 560S")
        self.assertEqual(preset["channel"], "media")
        self.assertEqual(preset["preamp_db"], -6.5)
        self.assertEqual(len(preset["bands"]), 10)
        self.assertEqual(res["stats"]["format"], "parametric")
        self.assertEqual(res["stats"]["parsed_filters"], 7)
        self.assertEqual(res["stats"]["imported_filters"], 6)

        types_enabled = {b["type"] for b in preset["bands"] if b["enabled"]}
        self.assertEqual(
            types_enabled,
            {"low_shelf", "peaking", "high_shelf", "high_pass", "low_pass", "notch"},
        )
        # Ensure sorted ascending by frequency
        freqs = [b["frequency_hz"] for b in preset["bands"]]
        self.assertEqual(freqs, sorted(freqs))

    def test_parse_parametric_truncates_over_10_active_filters_with_warning(self) -> None:
        lines = ["Preamp: -4.0 dB"]
        for i in range(1, 14):
            lines.append(f"Filter {i}: ON PK Fc {50 * i} Hz Gain {i * 0.5:.1f} dB Q 1.5")
        res = parse_autoeq_text("\n".join(lines), channel="game", default_name="ManyBands")
        self.assertEqual(len(res["preset"]["bands"]), 10)
        self.assertEqual(res["stats"]["imported_filters"], 10)
        self.assertTrue(any("10" in w for w in res["warnings"]))
        # Strongest gains should be kept (i=4..13 -> gains 2.0..6.5)
        gains = [b["gain_db"] for b in res["preset"]["bands"]]
        self.assertAlmostEqual(max(gains), 6.5)
        self.assertGreaterEqual(min(gains), 2.0)

    def test_parse_graphic_eq_fallback_warns_and_sets_negative_preamp(self) -> None:
        gfx = "GraphicEQ: 20 0.0; 31 3.0; 62 4.5; 125 2.0; 500 -1.5; 2000 1.0; 8000 2.5; 16000 0.5"
        res = parse_autoeq_text(gfx, channel="media", default_name="GfxTest")
        self.assertEqual(res["stats"]["format"], "graphic")
        self.assertEqual(len(res["preset"]["bands"]), 10)
        self.assertLessEqual(res["preset"]["preamp_db"], -4.0)
        self.assertTrue(any("GraphicEQ" in w for w in res["warnings"]))

    def test_parse_invalid_text_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_autoeq_text("   ")
        with self.assertRaises(ValueError):
            parse_autoeq_text("hello world no filters here")

    def test_export_apo_round_trip(self) -> None:
        original = {
            "name": "Mi Curva Test",
            "preamp_db": -3.5,
            "bands": [
                {"band": 1, "enabled": True, "type": "low_shelf", "frequency_hz": 100.0, "gain_db": 3.5, "q": 0.71},
                {"band": 2, "enabled": True, "type": "peaking", "frequency_hz": 1000.0, "gain_db": -2.0, "q": 1.4},
                {"band": 3, "enabled": True, "type": "high_pass", "frequency_hz": 30.0, "gain_db": 0.0, "q": 0.71},
            ],
            "audio_enhancements": {"bass_boost_db": 1.5, "voice_clarity": 0.0, "treble_boost_db": 0.0},
        }
        apo_txt = export_preset_to_apo(original)
        self.assertIn("Preamp: -3.5 dB", apo_txt)
        self.assertIn("LSC", apo_txt)
        self.assertIn("HPQ", apo_txt)
        self.assertIn("Ajuste Rapido", apo_txt)

        reparsed = parse_autoeq_text(apo_txt, channel="media", default_name="RoundTrip")
        self.assertEqual(reparsed["preset"]["preamp_db"], -3.5)
        self.assertEqual(reparsed["stats"]["imported_filters"], 3)


class TestConfigStoreAndApiEqRedesign(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmp.name) / "lsdmix_state.json"
        self.store = ConfigStore(state_path=self.state_path)
        self.store.state["settings"]["onboarding_completed"] = True
        self.store.save()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_factory_preset_is_protected_on_upsert(self) -> None:
        catalog = self.store.catalog_presets
        self.assertGreater(len(catalog), 0)
        factory = next(
            p for p in catalog
            if p.get("id") not in {c.get("id") for c in self.store.state.get("custom_presets", [])}
        )
        edited = dict(factory)
        edited["preamp_db"] = -4.0
        saved = self.store.upsert_preset(edited)
        self.assertNotEqual(saved["id"], factory["id"])
        self.assertTrue(saved["is_custom"])
        self.assertFalse(saved["is_factory"])

        # Original catalog preset still untouched
        orig_after = self.store.get_preset_by_id(factory["id"])
        self.assertFalse(orig_after["is_custom"])
        self.assertEqual(orig_after.get("preamp_db", 0.0), factory.get("preamp_db", 0.0))

    def test_favorite_rename_clone_and_delete_fallback(self) -> None:
        service = LSDMixService(store=self.store)
        app = create_app(service)
        client = TestClient(app)

        # Toggle favorite on a factory preset
        factory = next(p for p in self.store.catalog_presets if p.get("channel") == "media")
        r_fav = client.post(f"/api/presets/{factory['id']}/favorite", json={"is_favorite": True})
        self.assertEqual(r_fav.status_code, 200)
        self.assertTrue(r_fav.json()["is_favorite"])
        self.assertTrue(self.store.get_preset_by_id(factory["id"])["is_favorite"])

        # Import AutoEq preview (save=False) then save (save=True)
        apo = "Preamp: -4.0 dB\nFilter 1: ON PK Fc 120 Hz Gain 4.0 dB Q 0.8\n"
        r_prev = client.post(
            "/api/presets/import-autoeq",
            json={"text": apo, "channel": "media", "name": "TestIEM", "save": False},
        )
        self.assertEqual(r_prev.status_code, 200)
        self.assertEqual(r_prev.json()["preset"]["name"], "TestIEM")

        r_imp = client.post(
            "/api/presets/import-autoeq",
            json={"text": apo, "channel": "media", "name": "TestIEM", "save": True, "activate": True},
        )
        self.assertEqual(r_imp.status_code, 200)
        pid = r_imp.json()["preset"]["id"]
        self.assertEqual(self.store.state["mixer"]["channels"]["media"]["active_preset_id"], pid)

        # Rename custom preset
        r_ren = client.patch(f"/api/presets/{pid}", json={"name": "TestIEM Renamed"})
        self.assertEqual(r_ren.status_code, 200)
        self.assertEqual(r_ren.json()["preset"]["name"], "TestIEM Renamed")

        # Clone custom preset to aux
        r_cl = client.post(f"/api/presets/{pid}/clone", json={"target_channel": "aux", "name": "TestIEM Aux"})
        self.assertEqual(r_cl.status_code, 200)
        self.assertEqual(r_cl.json()["preset"]["channel"], "aux")

        # Export APO
        r_exp = client.get(f"/api/presets/{pid}/export-apo?channel=media")
        self.assertEqual(r_exp.status_code, 200)
        self.assertIn("Preamp: -4.0 dB", r_exp.json()["text"])

        # Delete active preset falls back safely to a valid preset ID
        r_del = client.delete(f"/api/presets/{pid}")
        self.assertEqual(r_del.status_code, 200)
        new_active = self.store.state["mixer"]["channels"]["media"]["active_preset_id"]
        self.assertNotEqual(new_active, pid)
        self.assertTrue(bool(new_active))

    def test_open_url_allows_autoeq_and_blocks_arbitrary(self) -> None:
        service = LSDMixService(store=self.store)
        app = create_app(service)
        client = TestClient(app)

        # Arbitrary URL must stay blocked
        r_bad = client.post("/api/open-url", json={"url": "https://evil.example.com/"})
        self.assertEqual(r_bad.status_code, 400)

        # Check allowlist directly without opening a browser tab during tests
        from lsdmix.server import ALLOWED_EXTERNAL_URLS
        self.assertIn("https://autoeq.app/", ALLOWED_EXTERNAL_URLS)

    def test_autoeq_multichannel_import(self) -> None:
        service = LSDMixService(store=self.store)
        app = create_app(service)
        client = TestClient(app)

        apo = "Preamp: -4.5 dB\nFilter 1: ON PK Fc 90 Hz Gain 4.5 dB Q 0.71\n"
        r = client.post(
            "/api/presets/import-autoeq",
            json={
                "text": apo,
                "channel": "media",
                "channels": ["game", "media", "aux"],
                "name": "H510 Zeus Pro",
                "save": True,
                "activate": True,
            },
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["channels"], ["game", "media", "aux"])
        self.assertEqual(len(body["presets"]), 3)

        ids_by_ch = {p["channel"]: p["id"] for p in body["presets"]}
        for ch in ("game", "media", "aux"):
            self.assertEqual(
                self.store.state["mixer"]["channels"][ch]["active_preset_id"],
                ids_by_ch[ch],
            )

    def test_backup_export_import_round_trip_and_invalid(self) -> None:
        service = LSDMixService(store=self.store)
        app = create_app(service)
        client = TestClient(app)

        # Populate portable config
        self.store.state["devices"]["master_output_device"] = "LOCAL_DEV_ORIGINAL"
        self.store.state["app_rules"]["mygame.exe"] = "game"
        self.store.state["hotkeys"]["enabled"] = True
        self.store.state["hotkeys"]["bindings"] = {"mic_toggle_raw": "Ctrl+Alt+R"}
        service.save_mic_profile("Stream RTX")
        factory = next(p for p in self.store.catalog_presets if p.get("channel") == "media")
        service.toggle_preset_favorite(factory["id"], is_favorite=True)
        service.import_autoeq_preset(
            "Preamp: -2.0 dB\nFilter 1: ON PK Fc 200 Hz Gain 2.0 dB Q 1.0\n",
            channel="media",
            name="Backup EQ",
            save=True,
            activate=True,
        )

        r_exp = client.get("/api/backup/export")
        self.assertEqual(r_exp.status_code, 200)
        backup_data = r_exp.json()["backup"]
        self.assertNotIn("devices", backup_data)

        # Invalid backup rejected with 400
        r_bad = client.post("/api/backup/import", json={"backup": {"unrelated": 123}})
        self.assertEqual(r_bad.status_code, 400)

        # Restore into a fresh store with different local devices
        with tempfile.TemporaryDirectory() as tmp2:
            fresh_store = ConfigStore(state_path=Path(tmp2) / "lsdmix_state.json")
            fresh_store.state["devices"]["master_output_device"] = "OTHER_PC_HEADSET"
            fresh_store.state["settings"]["onboarding_completed"] = True
            fresh_store.save()
            fresh_svc = LSDMixService(store=fresh_store)
            fresh_client = TestClient(create_app(fresh_svc))

            r_imp = fresh_client.post("/api/backup/import", json={"backup": backup_data})
            self.assertEqual(r_imp.status_code, 200)
            summary = r_imp.json()["summary"]
            self.assertGreaterEqual(summary["custom_presets"], 1)
            self.assertEqual(summary["mic_profiles"], 1)
            self.assertEqual(fresh_store.state["devices"]["master_output_device"], "OTHER_PC_HEADSET")
            self.assertEqual(fresh_store.state["app_rules"].get("mygame.exe"), "game")
            self.assertEqual(fresh_store.state["hotkeys"]["bindings"].get("mic_toggle_raw"), "Ctrl+Alt+R")
            self.assertTrue(fresh_store.get_preset_by_id(factory["id"])["is_favorite"])

    def test_profile_hotkey_actions(self) -> None:
        service = LSDMixService(store=self.store)
        self.store.state["hotkeys"]["mic_mute_beep"] = False
        self.store.state["mic_dsp"]["engine"] = "rnnoise"
        self.store._last_non_raw_engine = "rnnoise" if hasattr(self.store, "_last_non_raw_engine") else None
        service._last_non_raw_engine = "rnnoise"

        # Toggle raw ON then back to previous AI engine
        service._handle_hotkey_action("mic_toggle_raw")
        self.assertEqual(self.store.state["mic_dsp"]["engine"], "raw")
        service._handle_hotkey_action("mic_toggle_raw")
        self.assertEqual(self.store.state["mic_dsp"]["engine"], "rnnoise")

        # Cycle mic profiles
        p1 = service.save_mic_profile("Perfil A")["profile"]["id"]
        self.store.state["mic_dsp"]["engine"] = "deepfilternet3"
        p2 = service.save_mic_profile("Perfil B")["profile"]["id"]
        self.assertEqual(self.store.state["active_mic_profile_id"], p2)
        service._handle_hotkey_action("preset_mic_profile_cycle")
        self.assertEqual(self.store.state["active_mic_profile_id"], p1)
        service._handle_hotkey_action("preset_mic_profile_cycle")
        self.assertEqual(self.store.state["active_mic_profile_id"], p2)

        # Cycle favorite game EQ presets
        game_ps = service.get_presets_cached(channel="game")["presets"]
        service.toggle_preset_favorite(game_ps[0]["id"], is_favorite=True)
        service.toggle_preset_favorite(game_ps[1]["id"], is_favorite=True)
        service.set_channel_preset("game", game_ps[0]["id"])
        first_active = self.store.state["mixer"]["channels"]["game"]["active_preset_id"]
        service._handle_hotkey_action("preset_game_cycle")
        second_active = self.store.state["mixer"]["channels"]["game"]["active_preset_id"]
        self.assertNotEqual(first_active, second_active)


if __name__ == "__main__":
    unittest.main()
