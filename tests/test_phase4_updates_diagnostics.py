"""Tests for LSDMix v1.1.0 updates checker, Zero Telemetry invariant, and diagnostics report."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from io import BytesIO
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from lsdmix import __version__
from lsdmix.config import ConfigStore, auto_pick_devices
from lsdmix.diagnostics import build_diagnostic_report
from lsdmix.server import create_app
from lsdmix.service import LSDMixService
from lsdmix.updates import (
    GITHUB_ISSUES_URL,
    GITHUB_RELEASES_URL,
    check_for_updates,
    is_allowed_release_url,
    is_newer_version,
    parse_semver,
)


class _FakeHttpResponse:
    def __init__(self, payload: dict) -> None:
        self._buf = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._buf

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class Phase4UpdatesAndDiagnosticsTests(unittest.TestCase):
    def test_semver_parsing_and_comparison(self) -> None:
        self.assertEqual(parse_semver("1.1.0"), (1, 1, 0))
        self.assertEqual(parse_semver("v1.2.3-beta"), (1, 2, 3))
        self.assertEqual(parse_semver("V2.0"), (2, 0))
        self.assertEqual(parse_semver(""), (0,))

        self.assertTrue(is_newer_version("1.1.0", "1.0.0"))
        self.assertTrue(is_newer_version("v1.2.0", "1.1.9"))
        self.assertTrue(is_newer_version("2.0.0", "1.9.9"))
        self.assertTrue(is_newer_version("1.1.1", "1.1"))
        self.assertFalse(is_newer_version("1.1.0", "v1.1.0"))
        self.assertFalse(is_newer_version("1.0.9", "1.1.0"))
        self.assertFalse(is_newer_version("1.1.0-rc1", "1.1.0"))

    def test_allowed_release_urls(self) -> None:
        self.assertTrue(is_allowed_release_url(GITHUB_RELEASES_URL))
        self.assertTrue(is_allowed_release_url(f"{GITHUB_RELEASES_URL}/tag/v1.2.0"))
        self.assertTrue(is_allowed_release_url(GITHUB_ISSUES_URL))
        self.assertFalse(is_allowed_release_url("https://github.com/other/repo/releases"))
        self.assertFalse(is_allowed_release_url("https://evil.example.com/payload.exe"))
        self.assertFalse(is_allowed_release_url("javascript:alert(1)"))

    def test_check_for_updates_mocked_responses(self) -> None:
        # (a) Newer release available
        newer_payload = {
            "tag_name": "v9.9.0",
            "name": "LSDMix v9.9.0",
            "published_at": "2027-01-01T00:00:00Z",
            "body": "- Mejora de latencia",
            "html_url": f"{GITHUB_RELEASES_URL}/tag/v9.9.0",
        }
        with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(newer_payload)):
            res = check_for_updates(current_version="1.1.0")
        self.assertTrue(res["ok"])
        self.assertTrue(res["update_available"])
        self.assertEqual(res["latest_version"], "9.9.0")
        self.assertEqual(res["release_url"], f"{GITHUB_RELEASES_URL}/tag/v9.9.0")

        # (b) Already up to date (and untrusted html_url falls back safely)
        same_payload = {
            "tag_name": "v1.1.0",
            "name": "LSDMix v1.1.0",
            "body": "",
            "html_url": "https://phishing.invalid/LSDMix",
        }
        with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(same_payload)):
            res_same = check_for_updates(current_version="1.1.0")
        self.assertTrue(res_same["ok"])
        self.assertFalse(res_same["update_available"])
        self.assertEqual(res_same["release_url"], GITHUB_RELEASES_URL)

        # (c) HTTP 404
        http_404 = urllib.error.HTTPError(
            url="https://api.github.com/...",
            code=404,
            msg="Not Found",
            hdrs=None,  # type: ignore[arg-type]
            fp=BytesIO(b""),
        )
        try:
            with mock.patch("urllib.request.urlopen", side_effect=http_404):
                res_404 = check_for_updates(current_version="1.1.0")
        finally:
            http_404.close()
        self.assertFalse(res_404["ok"])
        self.assertFalse(res_404["update_available"])
        self.assertIn("releases", res_404["error"].lower())

        # (d) Network failure
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            res_net = check_for_updates(current_version="1.1.0")
        self.assertFalse(res_net["ok"])
        self.assertFalse(res_net["update_available"])
        self.assertIn("conectar", res_net["error"].lower())

    def test_zero_telemetry_default_and_no_auto_network_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            self.assertFalse(store.state["settings"]["auto_check_updates"])
            self.assertEqual(store.state["settings"]["last_seen_version"], __version__)

            svc = LSDMixService(store=store)
            svc.refresh_devices = lambda: []  # type: ignore[method-assign]
            svc.restart_engine = lambda: None  # type: ignore[method-assign]
            with mock.patch("lsdmix.service.check_for_updates") as mocked_check:
                svc.start()
                svc.stop()
                mocked_check.assert_not_called()

    def test_legacy_state_migration_triggers_whats_new_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            legacy = {
                "schema_version": 1,
                "devices": {"master_output_device": "dev-1", "bus_devices": {}},
                "settings": {"theme": "obsidian", "onboarding_completed": True},
            }
            state_file.write_text(json.dumps(legacy), encoding="utf-8")

            store = ConfigStore(state_path=state_file)
            self.assertFalse(store.state["settings"]["auto_check_updates"])
            self.assertEqual(store.state["settings"]["last_seen_version"], "")

    def test_diagnostic_report_content_and_sanitization(self) -> None:
        snapshot = {
            "app_version": "1.1.0",
            "engine_running": True,
            "last_error": r"Failed loading C:\Users\SecretUser\AppData\Local\model.onnx",
            "devices": [
                {
                    "id": "{0.0.0.00000000}.{11111111-2222-3333-4444-555555555555}",
                    "name": "Headset H510-PRO Wireless",
                    "direction": "render",
                    "native_sample_rate": 48000,
                    "channels": 2,
                    "is_default": True,
                },
                {
                    "id": "{0.0.0.00000000}.{aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee}",
                    "name": "CABLE Input (VB-Audio Virtual Cable)",
                    "direction": "render",
                    "native_sample_rate": 48000,
                    "channels": 2,
                    "is_default": False,
                },
                {
                    "id": "{0.0.1.00000000}.{99999999-8888-7777-6666-555555555555}",
                    "name": "Mic H510-PRO Wireless",
                    "direction": "capture",
                    "native_sample_rate": 48000,
                    "channels": 1,
                    "is_default": True,
                },
            ],
            "device_bindings": {
                "master_output_device": "{0.0.0.00000000}.{11111111-2222-3333-4444-555555555555}",
                "mic_source_device": "{0.0.1.00000000}.{99999999-8888-7777-6666-555555555555}",
                "mic_virtual_render_device": "{0.0.0.00000000}.{aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee}",
                "bus_devices": {"game": "", "chat": "", "media": "", "aux": ""},
            },
            "mic_dsp": {
                "enabled": True,
                "bypass_all": False,
                "engine": "deepfilternet3",
                "ai_strength": 0.95,
                "silero_vad_enabled": True,
                "vad_sensitivity": 0.45,
                "gate_enabled": True,
                "gate_threshold_db": -47.0,
                "compressor_enabled": False,
                "gain_db": 2.0,
            },
            "engine_capabilities": {
                "rnnoise": True,
                "deepfilternet3": True,
                "dpdfnet": True,
                "silero_vad": True,
                "nvidia_maxine": {
                    "available": False,
                    "dll_path": r"C:\Users\SecretUser\NVIDIA\NVAudioEffects.dll",
                    "available_effects": [],
                },
            },
            "telemetry": {"mic": {"active_engine": "deepfilternet3"}},
            "settings": {"auto_fallback": True, "auto_route_apps": True},
        }
        report = build_diagnostic_report(snapshot)
        self.assertIn("LSDMix: v1.1.0", report)
        self.assertIn("Headset H510-PRO Wireless", report)
        self.assertIn("CABLE Input (VB-Audio Virtual Cable)", report)
        self.assertIn("48000 Hz", report)
        self.assertIn("deepfilternet3", report)
        self.assertIn("Windows", report)
        # Ensure sensitive paths and raw GUIDs never appear
        self.assertNotIn("SecretUser", report)
        self.assertNotIn("NVAudioEffects.dll", report)
        self.assertNotIn("11111111-2222-3333-4444-555555555555", report)

    def test_fastapi_updates_diagnostics_and_open_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            svc = LSDMixService(store=store)
            app = create_app(svc)
            client = TestClient(app)

            r_index = client.get("/")
            self.assertEqual(r_index.status_code, 200)
            self.assertEqual(r_index.headers.get("cache-control"), "no-store")
            r_css = client.get("/static/styles.css")
            self.assertEqual(r_css.status_code, 200)
            self.assertEqual(r_css.headers.get("cache-control"), "no-store")

            r_diag = client.get("/api/diagnostics")
            self.assertEqual(r_diag.status_code, 200)
            self.assertIn("LSDMix Diagnostic Report", r_diag.json()["report"])

            fake_upd = {
                "ok": True,
                "checked_at": "2026-12-26T20:00:00+00:00",
                "current_version": __version__,
                "latest_version": "1.2.0",
                "tag_name": "v1.2.0",
                "release_name": "LSDMix v1.2.0",
                "published_at": "2026-12-26T19:00:00Z",
                "release_notes": "Notes",
                "release_url": f"{GITHUB_RELEASES_URL}/tag/v1.2.0",
                "update_available": True,
                "error": None,
            }
            with mock.patch("lsdmix.service.check_for_updates", return_value=fake_upd):
                r_upd = client.post("/api/updates/check")
            self.assertEqual(r_upd.status_code, 200)
            self.assertTrue(r_upd.json()["update_available"])

            r_set = client.post(
                "/api/settings",
                json={"auto_check_updates": True, "last_seen_version": "1.1.0"},
            )
            self.assertEqual(r_set.status_code, 200)
            self.assertTrue(r_set.json()["settings"]["auto_check_updates"])
            self.assertEqual(r_set.json()["settings"]["last_seen_version"], "1.1.0")

            with mock.patch("webbrowser.open") as mocked_open:
                r_ok = client.post(
                    "/api/open-url",
                    json={"url": f"{GITHUB_RELEASES_URL}/tag/v1.2.0"},
                )
                self.assertEqual(r_ok.status_code, 200)
                mocked_open.assert_called_once()

                r_bad = client.post(
                    "/api/open-url",
                    json={"url": "https://evil.example.com/"},
                )
                self.assertEqual(r_bad.status_code, 400)

            svc.stop()

    def test_auto_pick_devices_prefers_media_over_chat_with_three_cables(self) -> None:
        base_devs = [
            {"id": "out-phys", "name": "Headset H510-PRO Wireless", "direction": "render", "is_default": True},
            {"id": "mic-phys", "name": "Micrófono H510-PRO Wireless", "direction": "capture", "is_default": True},
            {"id": "vb-cable", "name": "CABLE Input (VB-Audio Virtual Cable)", "direction": "render"},
            {"id": "steam-spk", "name": "Steam Streaming Speakers", "direction": "render"},
            {"id": "steam-mic", "name": "Steam Streaming Microphone", "direction": "render"},
            {"id": "hifi", "name": "Hi-Fi Cable Input (VB-Audio Hi-Fi Cable)", "direction": "render"},
        ]
        picked_3 = auto_pick_devices(base_devs)
        self.assertEqual(picked_3["mic_virtual_render_device"], "vb-cable")
        self.assertEqual(picked_3["bus_devices"]["game"], "steam-spk")
        self.assertEqual(picked_3["bus_devices"]["aux"], "steam-mic")
        self.assertEqual(picked_3["bus_devices"]["media"], "hifi")
        self.assertEqual(picked_3["bus_devices"]["chat"], "")

        picked_4 = auto_pick_devices(
            base_devs + [{"id": "cable-c", "name": "CABLE-C Input (VB-Audio)", "direction": "render"}]
        )
        self.assertEqual(picked_4["bus_devices"]["media"], "hifi")
        self.assertEqual(picked_4["bus_devices"]["chat"], "cable-c")

    def test_simple_mode_defaults_persistence_diagnostics_and_bus_guard(self) -> None:
        devs = [
            {"id": "out-phys", "name": "Headset H510-PRO Wireless", "direction": "render", "is_default": True},
            {"id": "mic-phys", "name": "Micrófono H510-PRO Wireless", "direction": "capture", "is_default": True},
            {"id": "vb-cable", "name": "CABLE Input (VB-Audio Virtual Cable)", "direction": "render"},
            {"id": "hifi", "name": "Hi-Fi Cable Input (VB-Audio Hi-Fi Cable)", "direction": "render"},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            self.assertFalse(store.state["settings"]["simple_mode"])

            svc = LSDMixService(store=store)
            app = create_app(svc)
            client = TestClient(app)

            r_set = client.post("/api/settings", json={"simple_mode": True, "onboarding_completed": True})
            self.assertEqual(r_set.status_code, 200)
            self.assertTrue(r_set.json()["settings"]["simple_mode"])

            # Simple Mode must NOT auto-assign output EQ virtual buses
            store.ensure_device_defaults(devs)
            self.assertEqual(store.state["devices"]["bus_devices"]["game"], "")
            self.assertEqual(store.state["devices"]["bus_devices"]["chat"], "")
            self.assertEqual(store.state["devices"]["bus_devices"]["media"], "")
            self.assertEqual(store.state["devices"]["bus_devices"]["aux"], "")

            report_simple = build_diagnostic_report(svc.get_snapshot())
            self.assertIn("UI Mode: Simple", report_simple)

            # Even in Complete Mode, once onboarding is completed, empty buses must stay Direct
            client.post("/api/settings", json={"simple_mode": False, "onboarding_completed": True})
            store.ensure_device_defaults(devs)
            self.assertEqual(store.state["devices"]["bus_devices"]["game"], "")
            self.assertEqual(store.state["devices"]["bus_devices"]["media"], "")

            report_complete = build_diagnostic_report(svc.get_snapshot())
            self.assertIn("UI Mode: Complete", report_complete)

            svc.stop()

    def test_phase1_telemetry_consumer_gating_and_local_probe(self) -> None:
        from lsdmix.engine_client import probe_engine_capabilities

        # Pure-Python probe should succeed cleanly in <50 ms without spawning any subprocess
        with mock.patch("subprocess.check_output") as mocked_subproc:
            caps = probe_engine_capabilities()
            mocked_subproc.assert_not_called()
        self.assertIn("rnnoise", caps)
        self.assertIn("deepfilternet3", caps)
        self.assertIn("dpdfnet", caps)
        self.assertIn("silero_vad", caps)
        self.assertIn("nvidia_maxine", caps)

        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            svc = LSDMixService(store=store)
            cmds: list[dict] = []

            class _FakeEngine:
                latest_telemetry: dict = {}

                def set_telemetry_rate(self, interval_ms: int) -> None:
                    cmds.append({"cmd": "set_telemetry_rate", "interval_ms": interval_ms})

                def send_command(self, payload: dict) -> None:
                    cmds.append(payload)

                def stop(self) -> None:
                    pass

            svc._engine = _FakeEngine()  # type: ignore[assignment]
            svc._engine_running = True

            # Consumer 1 ("ws") activates telemetry (80 ms)
            svc.set_telemetry_consumer("ws", True)
            self.assertEqual(cmds[-1], {"cmd": "set_telemetry_rate", "interval_ms": 80})

            # Consumer 2 ("flyout") keeps telemetry active
            svc.set_telemetry_consumer("flyout", True)
            svc.set_telemetry_consumer("flyout", False)
            # Still active because "ws" is connected -> must NOT pause yet
            self.assertNotEqual(cmds[-1], {"cmd": "set_telemetry_rate", "interval_ms": 0})

            # Last consumer ("ws") disconnects -> pauses telemetry (0 ms) and releases idle mic test buffer
            svc.set_telemetry_consumer("ws", False)
            self.assertIn({"cmd": "set_telemetry_rate", "interval_ms": 0}, cmds)
            self.assertEqual(cmds[-1], {"cmd": "mic_test", "action": "release_idle"})

            # Dead PID pruning
            svc._routed_originals[9999999] = "old-ep"
            svc._prune_dead_routed_pids()
            self.assertNotIn(9999999, svc._routed_originals)

            svc.stop()

    def test_phase2_dirty_tracking_presets_cache_and_worker_queues(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            svc = LSDMixService(store=store)
            vol_calls: list[dict] = []

            class _FakeEngine:
                latest_telemetry: dict = {}

                def set_session_volumes(self, vols: dict) -> None:
                    vol_calls.append(dict(vols))

                def set_bus_volume(self, *_args) -> None:
                    pass

                def set_chatmix(self, *_args) -> None:
                    pass

                def send_command(self, *_args) -> None:
                    pass

                def stop(self) -> None:
                    pass

            svc._engine = _FakeEngine()  # type: ignore[assignment]
            svc._engine_running = True
            svc.store.state["devices"]["bus_devices"]["chat"] = ""
            svc.store.state["app_rules"]["discord.exe"] = "chat"
            sessions = [{"exe": "Discord.exe", "exe_key": "discord.exe", "pids": [4242], "active": True}]
            svc._sessions_cache = sessions

            # 1. Dirty-tracking: first apply sends; identical second apply skips; changed vol or PID re-sends
            with svc._lock:
                svc._apply_direct_bus_volumes_locked(sessions)
                svc._apply_direct_bus_volumes_locked(sessions)
            self.assertEqual(len(vol_calls), 1)

            svc.store.state["mixer"]["channels"]["chat"]["volume"] = 0.5
            with svc._lock:
                svc._apply_direct_bus_volumes_locked(sessions)
            self.assertEqual(len(vol_calls), 2)
            self.assertEqual(vol_calls[-1]["discord.exe"], (0.5, False))

            # New PID spawned by same exe triggers re-apply
            sessions_new_pid = [{"exe": "Discord.exe", "exe_key": "discord.exe", "pids": [4242, 4243], "active": True}]
            with svc._lock:
                svc._apply_direct_bus_volumes_locked(sessions_new_pid)
            self.assertEqual(len(vol_calls), 3)

            # 2. Presets in-memory cache returns same list object until invalidated by save/delete
            p1 = svc.get_presets_cached(channel="game")
            p2 = svc.get_presets_cached(channel="game")
            self.assertIs(p1["presets"], p2["presets"])
            saved = svc.save_preset(
                {
                    "id": "custom_phase2_test",
                    "name": "Phase2 Custom EQ",
                    "channel": "game",
                    "is_custom": True,
                    "bands": [],
                },
                activate=False,
            )
            p3 = svc.get_presets_cached(channel="game")
            self.assertIsNot(p1["presets"], p3["presets"])
            self.assertTrue(any(p["id"] == saved["preset"]["id"] for p in p3["presets"]))
            svc.delete_preset(saved["preset"]["id"])
            p4 = svc.get_presets_cached(channel="game")
            self.assertFalse(any(p["id"] == saved["preset"]["id"] for p in p4["presets"]))

            svc.stop()

    def test_ui_window_unblock_motw_and_browser_fallback(self) -> None:
        import sys
        from lsdmix import ui_window

        # 1. Real NTFS Zone.Identifier ADS removal on Windows
        if sys.platform == "win32":
            with tempfile.TemporaryDirectory() as tmpdir:
                dll = Path(tmpdir) / "pythonnet" / "runtime" / "Python.Runtime.dll"
                dll.parent.mkdir(parents=True, exist_ok=True)
                dll.write_bytes(b"MZ_FAKE_DLL")
                ads = f"{dll}:Zone.Identifier"
                with open(ads, "w", encoding="utf-8") as fh:
                    fh.write("[ZoneTransfer]\r\nZoneId=3\r\n")
                # Confirm MOTW ADS exists before unblocking
                with open(ads, "r", encoding="utf-8") as fh:
                    self.assertIn("ZoneId=3", fh.read())

                removed = ui_window._unblock_motw_dlls(Path(tmpdir))
                self.assertEqual(removed, 1)
                with self.assertRaises(FileNotFoundError):
                    open(ads, "r", encoding="utf-8")

        # 2. Safe browser fallback if WebView2/.NET fails to initialize
        fake_webview = mock.MagicMock()
        fake_webview.create_window.side_effect = RuntimeError(
            "Failed to resolve Python.Runtime.Loader.Initialize"
        )
        with (
            mock.patch.dict(sys.modules, {"webview": fake_webview}),
            mock.patch.object(ui_window, "_unblock_motw_dlls", return_value=0),
            mock.patch("lsdmix.ui_window.webbrowser.open") as mocked_open,
        ):
            rc = ui_window.main(["http://127.0.0.1:18820"])
        self.assertEqual(rc, 0)
        mocked_open.assert_called_once_with("http://127.0.0.1:18820")


if __name__ == "__main__":
    unittest.main()
