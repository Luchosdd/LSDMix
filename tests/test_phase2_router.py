"""Unit tests for Phase 2 WindowsAppRouter and Engine EQ preset conversion."""

from __future__ import annotations

import unittest

from lsdmix.app_router import WindowsAppRouter, get_windows_build
from lsdmix.engine_client import preset_to_engine_eq


class Phase2RouterAndClientTests(unittest.TestCase):
    def test_windows_app_router_factory_initializes(self) -> None:
        build = get_windows_build()
        self.assertGreaterEqual(build, 19041)
        router = WindowsAppRouter()
        try:
            self.assertTrue(
                router.available,
                f"Expected IAudioPolicyConfigFactory to initialize on Windows build {build}",
            )
            # Querying an non-routed process (our own PID or PID 4) should not crash
            ep = router.get_process_render_endpoint(4)
            self.assertTrue(ep is None or isinstance(ep, str))
        finally:
            router.close()

    def test_preset_to_engine_eq_conversion(self) -> None:
        raw = {
            "name": "Music: Punchy",
            "global_enabled": True,
            "eq_enabled": True,
            "preamp_db": 0.0,
            "bands": [
                {
                    "band": 2,
                    "enabled": True,
                    "type": "peaking",
                    "frequency_hz": 60.0,
                    "gain_db": 5.0,
                    "q": 0.707,
                }
            ],
            "audio_enhancements": {
                "bass_boost_db": 2.0,
                "treble_boost_db": 1.5,
                "voice_clarity": 1.0,
            },
        }
        eq = preset_to_engine_eq(raw)
        self.assertEqual(eq["name"], "Music: Punchy")
        self.assertEqual(len(eq["bands"]), 1)
        self.assertEqual(eq["bands"][0]["type"], "peaking")
        self.assertEqual(eq["audio_enhancements"]["bass_boost_db"], 2.0)
        self.assertEqual(eq["audio_enhancements"]["treble_boost_db"], 1.5)
        self.assertEqual(eq["audio_enhancements"]["voice_clarity"], 1.0)


if __name__ == "__main__":
    unittest.main()
