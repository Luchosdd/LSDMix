"""Unified runtime path resolution for both source dev mode and packaged LSDMix.exe."""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """True when running inside a PyInstaller-packaged executable."""
    return bool(getattr(sys, "frozen", False))


def get_app_root() -> Path:
    """Return the root directory containing ui/, presets/, models/, data/, and app.ico."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_engine_bin() -> Path:
    """Return path to `lsdmix-engine.exe` (packaged side-by-side first, then Rust dev target)."""
    root = get_app_root()
    packaged = root / "lsdmix-engine.exe"
    if packaged.is_file():
        return packaged
    return root / "engine" / "target" / "release" / "lsdmix-engine.exe"


def get_ui_launch_cmd(url: str) -> list[str]:
    """Build the subprocess command to launch the ephemeral Edge WebView2 UI window."""
    if is_frozen():
        return [sys.executable, "--ui", url]
    return [sys.executable, "-m", "lsdmix.ui_window", url]
