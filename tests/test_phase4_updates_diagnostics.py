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

    def test_restore_routes_on_exit_tracks_prepersisted_and_clears_registry(self) -> None:
        import os
        import sys
        from lsdmix.app_router import RENDER_SUFFIX, clear_persisted_endpoints_for_devices

        vbus_game = "{0.0.0.00000000}.{aaaaaaaa-1111-2222-3333-444444444444}"
        vbus_media = "{0.0.0.00000000}.{bbbbbbbb-1111-2222-3333-444444444444}"
        master_dev = "{0.0.0.00000000}.{cccccccc-1111-2222-3333-444444444444}"

        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            svc = LSDMixService(store=store)
            svc.store.state["settings"]["auto_route_apps"] = True
            svc.store.state["settings"]["restore_routes_on_exit"] = True
            svc.store.state["devices"]["master_output_device"] = master_dev
            svc.store.state["devices"]["bus_devices"]["game"] = vbus_game
            svc.store.state["devices"]["bus_devices"]["media"] = vbus_media
            svc.store.state["app_rules"]["zen.exe"] = "media"

            endpoints: dict[int, str | None] = {
                101: vbus_media,  # already persisted on virtual bus before LSDMix started
                102: vbus_game,   # live PID on virtual bus NOT in _routed_originals
                103: vbus_game,   # stale _routed_originals pointing to a virtual bus
                104: master_dev,  # unrelated physical endpoint
            }
            set_calls: list[tuple[int, str | None]] = []

            class _FakeRouter:
                available = True

                def get_process_render_endpoint(self, pid: int) -> str | None:
                    return endpoints.get(pid)

                def set_process_render_endpoint(self, pid: int, ep: str | None) -> bool:
                    set_calls.append((pid, ep))
                    endpoints[pid] = ep
                    return True

                def close(self) -> None:
                    pass

            class _FakeEngine:
                latest_telemetry: dict = {}

                def request_sessions(self, timeout: float = 0.6) -> list[dict]:
                    return [
                        {"exe": "zen.exe", "exe_key": "zen.exe", "pids": [101], "active": True},
                        {"exe": "game.exe", "exe_key": "game.exe", "pids": [102], "active": True},
                        {"exe": "other.exe", "exe_key": "other.exe", "pids": [104], "active": True},
                    ]

                def set_session_volumes(self, *_args) -> None:
                    pass

                def stop(self) -> None:
                    pass

            svc._router = _FakeRouter()  # type: ignore[assignment]
            svc._engine = _FakeEngine()  # type: ignore[assignment]
            svc._engine_running = True

            # Pre-persisted PID must be tracked with original=None
            sessions_init = [{"exe": "zen.exe", "exe_key": "zen.exe", "pids": [101], "active": True}]
            with svc._lock:
                svc._sync_app_routing_locked(sessions_init)
            self.assertIn(101, svc._routed_originals)
            self.assertIsNone(svc._routed_originals[101])

            # Inject a stale virtual-bus original for PID 103
            svc._routed_originals[103] = vbus_game

            with (
                mock.patch("lsdmix.service._is_pid_alive", return_value=True),
                mock.patch("lsdmix.service.clear_persisted_endpoints_for_devices") as mocked_clear,
            ):
                svc.stop()

            self.assertEqual(endpoints[101], None)
            self.assertEqual(endpoints[102], None)
            self.assertEqual(endpoints[103], None)
            self.assertEqual(endpoints[104], master_dev)
            mocked_clear.assert_called_once()
            cleared_ids = mocked_clear.call_args.args[0]
            self.assertEqual(cleared_ids, {vbus_game.lower(), vbus_media.lower()})
            self.assertNotIn(master_dev.lower(), cleared_ids)

        if sys.platform == "win32":
            import winreg

            test_root = rf"Software\LSDMix_UnitTest_DefaultEndpoint_{os.getpid()}"
            app_vbus = rf"{test_root}\app_vbus"
            app_phys = rf"{test_root}\app_phys"
            try:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_vbus) as k:
                    winreg.SetValueEx(k, "", 0, winreg.REG_SZ, r"\Device\HarddiskVolume3\Test\zen.exe")
                    val = rf"\\?\SWD#MMDEVAPI#{vbus_media}{RENDER_SUFFIX}"
                    winreg.SetValueEx(k, "000_000", 0, winreg.REG_SZ, val)
                    winreg.SetValueEx(k, "000_000_p", 0, winreg.REG_SZ, "{GUID}")
                    winreg.SetValueEx(k, "001_000", 0, winreg.REG_SZ, val)
                    winreg.SetValueEx(k, "001_000_p", 0, winreg.REG_SZ, "{GUID}")
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_phys) as k:
                    winreg.SetValueEx(k, "", 0, winreg.REG_SZ, r"\Device\HarddiskVolume3\Test\other.exe")
                    val = rf"\\?\SWD#MMDEVAPI#{master_dev}{RENDER_SUFFIX}"
                    winreg.SetValueEx(k, "000_000", 0, winreg.REG_SZ, val)
                    winreg.SetValueEx(k, "000_000_p", 0, winreg.REG_SZ, "{GUID}")

                removed = clear_persisted_endpoints_for_devices({vbus_media}, reg_subkey=test_root)
                self.assertEqual(removed, 2)

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, app_vbus, 0, winreg.KEY_READ) as k:
                    default_val, _ = winreg.QueryValueEx(k, "")
                    self.assertIn("zen.exe", default_val)
                    for name in ("000_000", "000_000_p", "001_000", "001_000_p"):
                        with self.assertRaises(FileNotFoundError):
                            winreg.QueryValueEx(k, name)

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, app_phys, 0, winreg.KEY_READ) as k:
                    kept_val, _ = winreg.QueryValueEx(k, "000_000")
                    self.assertIn(master_dev, kept_val)
                    kept_p, _ = winreg.QueryValueEx(k, "000_000_p")
                    self.assertEqual(kept_p, "{GUID}")
            finally:
                for sub in (app_vbus, app_phys, test_root):
                    try:
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                    except OSError:
                        pass

    def test_emergency_restore_cli_and_shutdown_watcher(self) -> None:
        import ctypes
        from ctypes import wintypes
        import sys
        from lsdmix.main import _WindowsShutdownWatcher, restore_audio_emergency

        vbus_game = "{0.0.0.00000000}.{aaaaaaaa-1111-2222-3333-444444444444}"
        vbus_aux = "{0.0.0.00000000}.{dddddddd-1111-2222-3333-444444444444}"
        master_dev = "{0.0.0.00000000}.{cccccccc-1111-2222-3333-444444444444}"

        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            state_data = {
                "schema_version": 1,
                "devices": {
                    "master_output_device": master_dev,
                    "bus_devices": {"game": vbus_game, "chat": "", "media": "", "aux": vbus_aux},
                },
                "settings": {"restore_routes_on_exit": True},
            }
            state_file.write_text(json.dumps(state_data), encoding="utf-8")

            endpoints: dict[int, str | None] = {201: vbus_game, 202: master_dev, 203: vbus_aux}

            class _FakeRouter:
                available = True

                def get_process_render_endpoint(self, pid: int) -> str | None:
                    return endpoints.get(pid)

                def set_process_render_endpoint(self, pid: int, ep: str | None) -> bool:
                    endpoints[pid] = ep
                    return True

                def close(self) -> None:
                    pass

            fake_sessions = [
                {"exe": "game.exe", "pids": [201]},
                {"exe": "other.exe", "pids": [202]},
                {"exe": "music.exe", "pids": [203]},
            ]
            with (
                mock.patch("lsdmix.app_router.WindowsAppRouter", return_value=_FakeRouter()),
                mock.patch("lsdmix.sessions.list_audio_sessions", return_value=fake_sessions),
                mock.patch(
                    "lsdmix.app_router.clear_persisted_endpoints_for_devices", return_value=3
                ) as mocked_clear,
            ):
                stats = restore_audio_emergency(show_dialog=False, state_path=state_file)

            self.assertEqual(stats["virtual_buses"], 2)
            self.assertEqual(stats["live_restored"], 2)
            self.assertEqual(stats["registry_cleared"], 3)
            self.assertIsNone(endpoints[201])
            self.assertEqual(endpoints[202], master_dev)
            self.assertIsNone(endpoints[203])
            mocked_clear.assert_called_once_with({vbus_game.lower(), vbus_aux.lower()})

            # Idempotency of restore_routes_on_shutdown() + repeated stop()
            store = ConfigStore(state_path=state_file)
            svc = LSDMixService(store=store)
            with mock.patch("lsdmix.service.clear_persisted_endpoints_for_devices"):
                svc.restore_routes_on_shutdown()
                svc.stop()
                svc.stop()

        if sys.platform == "win32":
            fired = []
            watcher = _WindowsShutdownWatcher(lambda: fired.append(True))
            watcher.start()
            try:
                self.assertTrue(watcher._hwnd != 0)
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.SendMessageW.argtypes = (
                    wintypes.HWND,
                    wintypes.UINT,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                )
                user32.SendMessageW.restype = ctypes.c_ssize_t
                res = user32.SendMessageW(watcher._hwnd, watcher.WM_QUERYENDSESSION, 0, 0)
                self.assertEqual(res, 1)
                self.assertEqual(fired, [True])
            finally:
                watcher.stop()
            self.assertIsNone(watcher._thread)

    def test_v112_master_windows_sync_and_no_double_attenuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            svc = LSDMixService(store=store)
            svc.store.state["settings"]["auto_route_apps"] = True
            svc.store.state["devices"]["master_output_device"] = "master-dev-id"
            svc.store.state["devices"]["bus_devices"]["chat"] = ""
            svc.store.state["app_rules"]["discord.exe"] = "chat"
            svc.store.state["mixer"]["channels"]["chat"]["volume"] = 0.8
            svc.store.state["mixer"]["channels"]["chat"]["muted"] = False
            svc.store.state["mixer"]["master_volume"] = 0.3
            svc.store.state["mixer"]["master_muted"] = False

            session_vol_calls: list[dict] = []
            master_calls: list[tuple[float, bool | None]] = []

            class _FakeEngine:
                latest_telemetry: dict = {}

                def set_session_volumes(self, vols: dict) -> None:
                    session_vol_calls.append(dict(vols))

                def set_master_volume(self, vol: float, muted: bool | None = None) -> None:
                    master_calls.append((vol, muted))

                def request_master_volume(self, timeout: float = 0.5) -> tuple[float, bool]:
                    return (0.62, False)

                def stop(self) -> None:
                    pass

            svc._engine = _FakeEngine()  # type: ignore[assignment]
            svc._engine_running = True
            sessions = [{"exe": "Discord.exe", "exe_key": "discord.exe", "pids": [777], "active": True}]
            svc._sessions_cache = sessions

            # 1. Direct bus volume must NOT multiply by master_volume (Windows handles Master natively)
            with svc._lock:
                svc._apply_direct_bus_volumes_locked(sessions)
            self.assertEqual(len(session_vol_calls), 1)
            self.assertEqual(session_vol_calls[-1]["discord.exe"], (0.8, False))

            # 2. Setting Master volume calls engine.set_master_volume and does NOT touch session volumes
            session_vol_calls.clear()
            svc.set_channel_volume("master", 0.45, True)
            self.assertEqual(master_calls[-1], (0.45, True))
            self.assertEqual(session_vol_calls, [])

            # 3. Telemetry from Windows volume wheel syncs Master state in RAM
            svc._on_engine_telemetry({"master_volume": 0.62, "master_muted": False, "master_rms_db": -22.5})
            self.assertEqual(svc.store.state["mixer"]["master_volume"], 0.62)
            self.assertFalse(svc.store.state["mixer"]["master_muted"])

            # 4. Offline fallback when engine is not running calls set_endpoint_master_volume
            svc._engine_running = False
            svc._engine = None
            with mock.patch("lsdmix.service.set_endpoint_master_volume") as mocked_cli_set:
                svc.set_channel_volume("master", 0.25, False)
                mocked_cli_set.assert_called_once()
                self.assertEqual(mocked_cli_set.call_args.args[:3], ("master-dev-id", 0.25, False))

            svc.stop()

    def test_mic_raw_mode_and_mic_profiles_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = ConfigStore(state_path=Path(tmpdir) / "state.json")
            svc = LSDMixService(store=store)
            mic_cfg_pushes: list[dict] = []

            class _FakeEngine:
                latest_telemetry: dict = {}

                def set_mic_config(self, cfg: dict) -> None:
                    mic_cfg_pushes.append(dict(cfg))

                def set_sidetone(self, *_args) -> None:
                    pass

                def stop(self) -> None:
                    pass

            svc._engine = _FakeEngine()  # type: ignore[assignment]
            svc._engine_running = True

            # Save baseline user mic DSP values
            svc.update_mic_dsp(
                {
                    "engine": "deepfilternet3",
                    "ai_strength": 0.9,
                    "gate_enabled": True,
                    "silero_vad_enabled": True,
                    "gate_threshold_db": -44.0,
                    "compressor_enabled": True,
                    "gain_db": 6.0,
                }
            )
            svc.store.state["mixer"]["channels"]["mic"]["volume"] = 0.8

            # 1. Switching to 'raw' sends pure bypass payload WITHOUT destroying saved slider values
            svc.update_mic_dsp({"engine": "raw"})
            raw_payload = mic_cfg_pushes[-1]
            self.assertTrue(raw_payload["bypass_all"])
            self.assertEqual(raw_payload["engine"], "none")
            self.assertFalse(raw_payload["ai_denoise_enabled"])
            self.assertFalse(raw_payload["gate_enabled"])
            self.assertFalse(raw_payload["silero_vad_enabled"])
            self.assertFalse(raw_payload["compressor_enabled"])
            self.assertAlmostEqual(raw_payload["volume"], 0.8, places=4)  # no +6 dB boost!
            # Saved sliders remain intact when switching back
            self.assertTrue(svc.store.state["mic_dsp"]["gate_enabled"])
            self.assertTrue(svc.store.state["mic_dsp"]["compressor_enabled"])
            self.assertEqual(svc.store.state["mic_dsp"]["gain_db"], 6.0)

            # 2. Full Mic Profile lifecycle via FastAPI TestClient
            mic_presets = [p for p in store.get_all_presets() if p.get("channel") == "mic"]
            self.assertTrue(len(mic_presets) >= 1)
            eq_a = mic_presets[0]["id"]
            eq_b = mic_presets[min(1, len(mic_presets) - 1)]["id"]

            app = create_app(svc)
            client = TestClient(app)

            # Profile A: RTX Studio
            svc.update_mic_dsp(
                {
                    "engine": "nvidia_maxine",
                    "nvidia_mode": "studio_voice",
                    "ai_strength": 1.0,
                    "gate_enabled": True,
                    "gate_threshold_db": -38.0,
                    "compressor_enabled": True,
                    "gain_db": 4.0,
                    "sidetone_enabled": False,
                    "sidetone_volume": 0.65,
                }
            )
            svc.store.state["mixer"]["channels"]["mic"]["active_preset_id"] = eq_a
            svc.store.state["mixer"]["channels"]["mic"]["muted"] = True
            r_save_a = client.post("/api/mic/profiles", json={"name": "RTX Studio"})
            self.assertEqual(r_save_a.status_code, 200)
            prof_a_id = r_save_a.json()["profile"]["id"]

            # Profile B: Juegos Pesados
            svc.update_mic_dsp(
                {
                    "engine": "deepfilternet3",
                    "ai_strength": 0.75,
                    "gate_enabled": False,
                    "compressor_enabled": False,
                    "gain_db": 1.0,
                }
            )
            svc.store.state["mixer"]["channels"]["mic"]["active_preset_id"] = eq_b
            r_save_b = client.post("/api/mic/profiles", json={"name": "Juegos Pesados"})
            self.assertEqual(r_save_b.status_code, 200)
            self.assertEqual(len(r_save_b.json()["state"]["mic_profiles"]), 2)

            # Apply Profile A: restores all DSP + EQ atomically, does NOT alter sidetone or mute
            svc.store.state["mic_dsp"]["sidetone_enabled"] = True
            svc.store.state["mic_dsp"]["sidetone_volume"] = 0.9
            svc.store.state["mixer"]["channels"]["mic"]["muted"] = False
            mic_cfg_pushes.clear()
            r_apply = client.post(f"/api/mic/profiles/{prof_a_id}/apply")
            self.assertEqual(r_apply.status_code, 200)
            st = r_apply.json()
            self.assertEqual(st["active_mic_profile_id"], prof_a_id)
            self.assertEqual(st["mic_dsp"]["engine"], "nvidia_maxine")
            self.assertEqual(st["mic_dsp"]["nvidia_mode"], "studio_voice")
            self.assertEqual(st["mic_dsp"]["ai_strength"], 1.0)
            self.assertEqual(st["mic_dsp"]["gain_db"], 4.0)
            self.assertTrue(st["mic_dsp"]["gate_enabled"])
            self.assertTrue(st["mic_dsp"]["compressor_enabled"])
            self.assertEqual(st["mixer"]["channels"]["mic"]["active_preset_id"], eq_a)
            # Sidetone & mute preserved!
            self.assertTrue(st["mic_dsp"]["sidetone_enabled"])
            self.assertEqual(st["mic_dsp"]["sidetone_volume"], 0.9)
            self.assertFalse(st["mixer"]["channels"]["mic"]["muted"])
            self.assertEqual(len(mic_cfg_pushes), 1)

            # Rename Profile A
            r_ren = client.patch(f"/api/mic/profiles/{prof_a_id}", json={"name": "Stream RTX"})
            self.assertEqual(r_ren.status_code, 200)
            renamed = next(p for p in r_ren.json()["mic_profiles"] if p["id"] == prof_a_id)
            self.assertEqual(renamed["name"], "Stream RTX")

            # Delete Profile A clears active_mic_profile_id
            r_del = client.delete(f"/api/mic/profiles/{prof_a_id}")
            self.assertEqual(r_del.status_code, 200)
            self.assertIsNone(r_del.json()["active_mic_profile_id"])
            self.assertEqual(len(r_del.json()["mic_profiles"]), 1)

            svc.stop()


if __name__ == "__main__":
    unittest.main()
