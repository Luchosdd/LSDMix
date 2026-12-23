"""Integration tests for LSDMix Phase 3 ConfigStore, Sessions, and FastAPI endpoints."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from lsdmix.autostart import get_autostart_command
from lsdmix.config import ConfigStore
from lsdmix.hotkeys import parse_hotkey_combo
from lsdmix.server import create_app
from lsdmix.service import LSDMixService
from lsdmix.sessions import list_audio_sessions


class Phase3BackendTests(unittest.TestCase):
    def test_config_store_loads_rescued_presets_and_persists_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            store = ConfigStore(state_path=state_file)
            self.assertTrue(state_file.exists())
            self.assertGreater(len(store.get_all_presets()), 10)

            saved = store.upsert_preset(
                {
                    "name": "Test Custom LoL",
                    "channel": "game",
                    "bands": [
                        {
                            "band": 1,
                            "enabled": True,
                            "type": "peaking",
                            "frequency_hz": 125.0,
                            "gain_db": 4.0,
                            "q": 1.2,
                        }
                    ],
                }
            )
            self.assertTrue(saved["id"].startswith("custom-"))

            reloaded = ConfigStore(state_path=state_file)
            fetched = reloaded.get_preset_by_id(saved["id"], "game")
            self.assertEqual(fetched["name"], "Test Custom LoL")
            self.assertTrue(reloaded.delete_preset(saved["id"]))

    def test_audio_sessions_enumerator_runs_cleanly(self) -> None:
        sessions = list_audio_sessions()
        self.assertIsInstance(sessions, list)
        for s in sessions:
            self.assertIn("exe", s)
            self.assertIn("exe_key", s)
            self.assertIn("pids", s)

    def test_fastapi_endpoints_without_starting_hardware_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            service = LSDMixService(store=store)
            service.refresh_devices()
            app = create_app(service)
            client = TestClient(app)

            r_health = client.get("/api/health")
            self.assertEqual(r_health.status_code, 200)
            self.assertTrue(r_health.json()["ok"])

            r_index = client.get("/")
            self.assertEqual(r_index.status_code, 200)
            self.assertIn("LSDMix", r_index.text)

            r_open = client.post("/api/ui/open")
            self.assertEqual(r_open.status_code, 200)
            self.assertTrue(r_open.json()["ok"])

            r_presets = client.get("/api/presets?channel=game")
            self.assertEqual(r_presets.status_code, 200)
            names = [p["name"] for p in r_presets.json()["presets"]]
            self.assertEqual(names[0], "Predeterminado")
            self.assertIn("Music: Punchy", names)
            self.assertNotIn("Custom", names)
            self.assertNotIn("Among Us", names)

            r_vol = client.post("/api/mixer/volume", json={"channel": "aux", "volume": 0.25, "muted": False})
            self.assertEqual(r_vol.status_code, 200)
            self.assertAlmostEqual(r_vol.json()["mixer"]["channels"]["aux"]["volume"], 0.25, places=2)

            r_cmix = client.post("/api/mixer/chatmix", json={"balance": -0.3})
            self.assertEqual(r_cmix.status_code, 200)
            self.assertAlmostEqual(r_cmix.json()["mixer"]["chatmix_balance"], -0.3, places=2)

            r_mic = client.post(
                "/api/mic/dsp",
                json={
                    "engine": "dpdfnet",
                    "silero_vad_enabled": True,
                    "vad_sensitivity": 0.5,
                    "gain_db": 4.5,
                    "gate_threshold_db": -42.0,
                },
            )
            self.assertEqual(r_mic.status_code, 200)
            self.assertEqual(r_mic.json()["mic_dsp"]["engine"], "dpdfnet")
            self.assertTrue(r_mic.json()["mic_dsp"]["ai_denoise_enabled"])
            self.assertEqual(r_mic.json()["mic_dsp"]["gain_db"], 4.5)
            self.assertEqual(r_mic.json()["mic_dsp"]["gate_threshold_db"], -42.0)

            r_off = client.post("/api/mic/dsp", json={"engine": "none"})
            self.assertEqual(r_off.status_code, 200)
            self.assertFalse(r_off.json()["mic_dsp"]["ai_denoise_enabled"])

            r_route = client.post("/api/apps/route", json={"exe": "spotifast.exe", "channel": "aux"})
            self.assertEqual(r_route.status_code, 200)
            self.assertEqual(r_route.json()["app_rules"]["spotifast.exe"], "aux")

            r_set = client.post("/api/settings", json={"start_minimized": True, "auto_route_apps": True})
            self.assertEqual(r_set.status_code, 200)
            self.assertTrue(r_set.json()["settings"]["start_minimized"])

            r_hk = client.post(
                "/api/hotkeys",
                json={"enabled": False, "volume_step": 5, "bindings": {"aux_vol_up": "Ctrl+Alt+Up"}},
            )
            self.assertEqual(r_hk.status_code, 200)
            self.assertFalse(r_hk.json()["hotkeys"]["enabled"])
            self.assertEqual(r_hk.json()["hotkeys"]["bindings"]["aux_vol_up"], "Ctrl+Alt+Up")

            service.stop()

    def test_debounced_save_and_flush(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            store = ConfigStore(state_path=state_file)
            store.state["mixer"]["master_volume"] = 0.42
            store.save_debounced(delay=5.0)
            store.flush()
            reloaded = ConfigStore(state_path=state_file)
            self.assertAlmostEqual(reloaded.state["mixer"]["master_volume"], 0.42, places=2)

    def test_hotkeys_parser_and_actions(self) -> None:
        self.assertIsNotNone(parse_hotkey_combo("Ctrl+Alt+Up"))
        self.assertIsNotNone(parse_hotkey_combo("Shift+F15"))
        self.assertIsNotNone(parse_hotkey_combo("Ctrl+Shift+Numpad+"))
        self.assertIsNone(parse_hotkey_combo(""))
        self.assertIsNone(parse_hotkey_combo("Ctrl+"))

        events: list[dict] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            store.state["mixer"]["channels"]["aux"]["volume"] = 0.50
            svc = LSDMixService(store=store)
            svc.add_telemetry_listener(events.append)
            svc._handle_hotkey_action("aux_vol_up")
            self.assertAlmostEqual(store.state["mixer"]["channels"]["aux"]["volume"], 0.55, places=2)
            svc._handle_hotkey_action("aux_vol_down")
            self.assertAlmostEqual(store.state["mixer"]["channels"]["aux"]["volume"], 0.50, places=2)
            svc._handle_hotkey_action("chatmix_game")
            self.assertAlmostEqual(store.state["mixer"]["chatmix_balance"], -0.10, places=2)
            svc._handle_hotkey_action("chatmix_center")
            self.assertAlmostEqual(store.state["mixer"]["chatmix_balance"], 0.0, places=2)
            self.assertTrue(any(e.get("type") == "state" for e in events))
            svc.stop()

    def test_auto_fallback_usb_reconnect_and_disconnect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            store.state["devices"]["master_output_device"] = "dev-wireless"
            store.state["devices"]["fallback_output_devices"] = ["dev-usb", "dev-wireless"]
            store.state["devices"]["mic_source_device"] = "mic-wireless"
            store.state["devices"]["fallback_mic_devices"] = ["mic-usb", "mic-wireless"]
            store.state["settings"]["auto_fallback"] = True

            svc = LSDMixService(store=store)
            svc._last_seen_render_ids = {"dev-wireless"}
            svc._last_seen_capture_ids = {"mic-wireless"}
            restarts: list[bool] = []
            svc.restart_engine = lambda: restarts.append(True)  # type: ignore[method-assign]

            # 1. USB headset plugged in -> both output and mic switch to #1 USB in a single restart
            svc._fetch_devices = lambda: [  # type: ignore[method-assign]
                {"id": "dev-wireless", "name": "H510 Wireless", "direction": "render"},
                {"id": "dev-usb", "name": "H510 USB", "direction": "render"},
                {"id": "mic-wireless", "name": "Mic Wireless", "direction": "capture"},
                {"id": "mic-usb", "name": "Mic USB", "direction": "capture"},
            ]
            svc._check_hardware_fallback()
            self.assertEqual(store.state["devices"]["master_output_device"], "dev-usb")
            self.assertEqual(store.state["devices"]["mic_source_device"], "mic-usb")
            self.assertEqual(store.state["device_names"]["dev-usb"], "H510 USB")
            self.assertEqual(len(restarts), 1)

            # 2. USB headset unplugged -> both output and mic switch back to #2 Wireless
            svc._fetch_devices = lambda: [  # type: ignore[method-assign]
                {"id": "dev-wireless", "name": "H510 Wireless", "direction": "render"},
                {"id": "mic-wireless", "name": "Mic Wireless", "direction": "capture"},
            ]
            svc._check_hardware_fallback()
            self.assertEqual(store.state["devices"]["master_output_device"], "dev-wireless")
            self.assertEqual(store.state["devices"]["mic_source_device"], "mic-wireless")
            self.assertEqual(len(restarts), 2)
            svc.stop()

    def test_autostart_command_builder(self) -> None:
        cmd_min = get_autostart_command(minimized=True)
        cmd_vis = get_autostart_command(minimized=False)
        self.assertIn("run.py", cmd_min)
        self.assertTrue(cmd_min.endswith("--minimized"))
        self.assertFalse(cmd_vis.endswith("--minimized"))


if __name__ == "__main__":
    unittest.main()
