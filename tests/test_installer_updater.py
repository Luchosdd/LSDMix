"""Tests for dual Portable/Installed runtime mode, Inno Setup updater, SHA-256 verification, and migration."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from lsdmix import autostart, paths, updates
from lsdmix.config import ConfigStore
from lsdmix.server import create_app
from lsdmix.service import LSDMixService


class _FakeHttpResponse:
    def __init__(self, payload: bytes) -> None:
        self._buf = io.BytesIO(payload)
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestDualModeAndPaths(unittest.TestCase):
    def test_runtime_mode_detection_and_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            root.mkdir()
            # Dev mode ignores flags
            self.assertEqual(paths.get_runtime_mode(app_root=root, frozen=False), "dev")
            self.assertEqual(paths.get_data_dir(mode="dev", app_root=root), root / "data")

            # portable.flag wins
            (root / "portable.flag").write_text("portable\n", encoding="utf-8")
            self.assertEqual(paths.get_runtime_mode(app_root=root, frozen=True), "portable")
            self.assertEqual(paths.get_data_dir(mode="portable", app_root=root), root / "data")

            # installed.flag -> %APPDATA%\LSDMix
            (root / "portable.flag").unlink()
            (root / "installed.flag").write_text("installed\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"APPDATA": str(Path(tmp) / "Roaming")}):
                self.assertEqual(paths.get_runtime_mode(app_root=root, frozen=True), "installed")
                self.assertEqual(
                    paths.get_data_dir(mode="installed", app_root=root),
                    Path(tmp) / "Roaming" / "LSDMix",
                )

            # Legacy portable fallback: no flags, existing data/lsdmix_state.json
            (root / "installed.flag").unlink()
            (root / "data").mkdir()
            (root / "data" / "lsdmix_state.json").write_text("{}", encoding="utf-8")
            self.assertEqual(paths.get_runtime_mode(app_root=root, frozen=True), "portable")

            # %LOCALAPPDATA%\Programs\LSDMix fallback when no flags and no legacy data
            (root / "data" / "lsdmix_state.json").unlink()
            install_dir = Path(tmp) / "Local" / "Programs" / "LSDMix"
            install_dir.mkdir(parents=True)
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(Path(tmp) / "Local")}):
                self.assertEqual(paths.get_runtime_mode(app_root=install_dir, frozen=True), "installed")

    def test_autostart_sync_updates_stale_path(self) -> None:
        with mock.patch.object(paths, "is_frozen", return_value=True), \
             mock.patch.object(autostart, "get_registered_autostart_command", return_value='"C:\\Old\\LSDMix.exe" --minimized'), \
             mock.patch.object(autostart, "get_autostart_command", return_value='"C:\\New\\LSDMix.exe" --minimized'), \
             mock.patch.object(autostart, "set_autostart", return_value=True) as mock_set:
            changed = autostart.sync_autostart_path_if_enabled(minimized=True)
            self.assertTrue(changed)
            mock_set.assert_called_once_with(True, minimized=True)

        with mock.patch.object(paths, "is_frozen", return_value=True), \
             mock.patch.object(autostart, "get_registered_autostart_command", return_value='"C:\\Same\\LSDMix.exe" --minimized'), \
             mock.patch.object(autostart, "get_autostart_command", return_value='"C:\\Same\\LSDMix.exe" --minimized'), \
             mock.patch.object(autostart, "set_autostart") as mock_set:
            changed = autostart.sync_autostart_path_if_enabled(minimized=True)
            self.assertFalse(changed)
            mock_set.assert_not_called()


class TestUpdaterSha256AndMigration(unittest.TestCase):
    def test_parse_sha256sums_and_download_allowlist(self) -> None:
        sample = (
            "a" * 64 + "  LSDMix_v1.2.0_Portable.zip\n"
            + "B" * 64 + " *dist\\LSDMix_v1.2.0_Setup.exe\n"
            + "invalid line\n"
        )
        parsed = updates.parse_sha256sums(sample)
        self.assertEqual(parsed["LSDMix_v1.2.0_Portable.zip"], "a" * 64)
        self.assertEqual(parsed["LSDMix_v1.2.0_Setup.exe"], "b" * 64)
        self.assertTrue(
            updates.is_allowed_download_url(
                f"https://github.com/{updates.GITHUB_REPO}/releases/download/v1.2.0/LSDMix_v1.2.0_Setup.exe"
            )
        )
        self.assertFalse(updates.is_allowed_download_url("https://evil.example.com/Setup.exe"))

    def test_check_for_updates_extracts_assets(self) -> None:
        prefix = f"https://github.com/{updates.GITHUB_REPO}/releases/download/v9.9.9"
        body = json.dumps(
            {
                "tag_name": "v9.9.9",
                "name": "LSDMix v9.9.9",
                "html_url": f"https://github.com/{updates.GITHUB_REPO}/releases/tag/v9.9.9",
                "body": "Notes",
                "assets": [
                    {"name": "LSDMix_v9.9.9_Setup.exe", "browser_download_url": f"{prefix}/LSDMix_v9.9.9_Setup.exe", "size": 100},
                    {"name": "LSDMix_v9.9.9_Portable.zip", "browser_download_url": f"{prefix}/LSDMix_v9.9.9_Portable.zip", "size": 200},
                    {"name": "SHA256SUMS.txt", "browser_download_url": f"{prefix}/SHA256SUMS.txt", "size": 50},
                ],
            }
        ).encode("utf-8")
        with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(body)):
            res = updates.check_for_updates(current_version="1.1.2")
        self.assertTrue(res["ok"])
        self.assertTrue(res["update_available"])
        self.assertEqual(res["installer_asset"]["name"], "LSDMix_v9.9.9_Setup.exe")
        self.assertEqual(res["portable_asset"]["name"], "LSDMix_v9.9.9_Portable.zip")
        self.assertEqual(res["checksums_asset"]["name"], "SHA256SUMS.txt")

    def test_download_and_verify_installer_valid_bad_hash_and_network_error(self) -> None:
        prefix = f"https://github.com/{updates.GITHUB_REPO}/releases/download/v1.2.0"
        fake_exe = b"MZ-FAKE-INSTALLER-PAYLOAD" * 10
        good_hash = hashlib.sha256(fake_exe).hexdigest()
        bad_hash = "0" * 64
        upd_info = {
            "installer_asset": {"name": "LSDMix_v1.2.0_Setup.exe", "url": f"{prefix}/LSDMix_v1.2.0_Setup.exe", "size": len(fake_exe)},
            "checksums_asset": {"name": "SHA256SUMS.txt", "url": f"{prefix}/SHA256SUMS.txt", "size": 80},
        }

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)

            # Valid hash succeeds
            def fake_ok(req, timeout=30.0):
                if req.full_url.endswith("SHA256SUMS.txt"):
                    return _FakeHttpResponse(f"{good_hash}  LSDMix_v1.2.0_Setup.exe\n".encode("utf-8"))
                return _FakeHttpResponse(fake_exe)

            with mock.patch("urllib.request.urlopen", side_effect=fake_ok):
                inst_path, work_dir = updates.download_and_verify_installer(upd_info, temp_root=troot)
                self.assertTrue(inst_path.is_file())
                self.assertEqual(updates.compute_file_sha256(inst_path), good_hash)

            # Mismatched hash aborts and cleans temp directory
            def fake_bad(req, timeout=30.0):
                if req.full_url.endswith("SHA256SUMS.txt"):
                    return _FakeHttpResponse(f"{bad_hash}  LSDMix_v1.2.0_Setup.exe\n".encode("utf-8"))
                return _FakeHttpResponse(fake_exe)

            troot_bad = Path(tmp) / "bad"
            with mock.patch("urllib.request.urlopen", side_effect=fake_bad):
                with self.assertRaises(ValueError):
                    updates.download_and_verify_installer(upd_info, temp_root=troot_bad)
            self.assertEqual(list(troot_bad.iterdir()), [])

            # Network error aborts and cleans temp directory
            troot_net = Path(tmp) / "net"
            with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
                with self.assertRaises(RuntimeError):
                    updates.download_and_verify_installer(upd_info, temp_root=troot_net)
            self.assertEqual(list(troot_net.iterdir()), [])

    def test_api_install_rejects_portable_and_accepts_installed_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(state_path=Path(tmp) / "lsdmix_state.json")
            store.state["settings"]["onboarding_completed"] = True
            store.save()
            svc = LSDMixService(store=store)
            quit_called = {"flag": False}
            app = create_app(svc, on_request_quit=lambda: quit_called.__setitem__("flag", True))
            client = TestClient(app)

            # Portable/dev must return 400
            with mock.patch("lsdmix.service.get_runtime_mode", return_value="portable"):
                r = client.post("/api/updates/install")
                self.assertEqual(r.status_code, 400)

            # Installed mode with mocked download + helper succeeds and calls quit
            prefix = f"https://github.com/{updates.GITHUB_REPO}/releases/download/v9.9.9"
            svc._update_status = {
                "ok": True,
                "update_available": True,
                "latest_version": "9.9.9",
                "installer_asset": {"name": "LSDMix_v9.9.9_Setup.exe", "url": f"{prefix}/LSDMix_v9.9.9_Setup.exe", "size": 10},
                "checksums_asset": {"name": "SHA256SUMS.txt", "url": f"{prefix}/SHA256SUMS.txt", "size": 80},
            }
            fake_path = Path(tmp) / "fake_setup.exe"
            fake_path.write_bytes(b"ok")
            done_evt = mock.MagicMock()
            with mock.patch("lsdmix.service.get_runtime_mode", return_value="installed"), \
                 mock.patch("lsdmix.service.download_and_verify_installer", return_value=(fake_path, Path(tmp))), \
                 mock.patch("lsdmix.service.spawn_detached_updater_helper") as mock_helper:
                r = client.post("/api/updates/install")
                self.assertEqual(r.status_code, 200)
                import time
                deadline = time.time() + 3.0
                while not quit_called["flag"] and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(quit_called["flag"])
                mock_helper.assert_called_once()

    def test_import_backup_accepts_raw_portable_lsdmix_state_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(state_path=Path(tmp) / "lsdmix_state.json")
            store.state["devices"]["master_output_device"] = "CURRENT_LOCAL_DEVICE"
            store.save()
            portable_state = {
                "schema_version": 1,
                "devices": {"master_output_device": "OLD_PORTABLE_DEVICE"},
                "app_rules": {"cs2.exe": "game", "discord.exe": "chat"},
                "mic_profiles": [{"id": "mp1", "name": "Portable Mic", "settings": {"engine": "rnnoise"}}],
                "active_mic_profile_id": "mp1",
                "custom_presets": [],
                "preset_favorites": {"builtin-flat-game": True},
            }
            summary = store.import_backup(portable_state)
            self.assertEqual(summary["mic_profiles"], 1)
            self.assertEqual(summary["app_rules"], 2)
            # Local hardware binding must stay intact
            self.assertEqual(store.state["devices"]["master_output_device"], "CURRENT_LOCAL_DEVICE")
            self.assertTrue(store.state["preset_favorites"]["builtin-flat-game"])


if __name__ == "__main__":
    unittest.main()
