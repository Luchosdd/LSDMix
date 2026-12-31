"""Unified runtime path resolution for dev, portable, and installed LSDMix modes."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """True when running inside a PyInstaller-packaged executable."""
    return bool(getattr(sys, "frozen", False))


def get_app_root() -> Path:
    """Return the root directory containing ui/, presets/, models/, and app.ico."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_runtime_mode(
    app_root: Path | None = None,
    frozen: bool | None = None,
) -> str:
    """Detect runtime mode: 'dev', 'portable', or 'installed'."""
    is_pkg = is_frozen() if frozen is None else bool(frozen)
    if not is_pkg:
        return "dev"

    root = Path(app_root) if app_root is not None else get_app_root()
    if (root / "portable.flag").is_file():
        return "portable"
    if (root / "installed.flag").is_file():
        return "installed"

    # Legacy safety: keep existing portable users' data right next to LSDMix.exe
    if (root / "data" / "lsdmix_state.json").is_file():
        return "portable"

    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if local_appdata:
        try:
            install_base = (Path(local_appdata) / "Programs" / "LSDMix").resolve()
            root_resolved = root.resolve()
            if root_resolved == install_base or install_base in root_resolved.parents:
                return "installed"
        except Exception:
            pass

    return "portable"


def is_installed_mode() -> bool:
    return get_runtime_mode() == "installed"


def is_portable_mode() -> bool:
    return get_runtime_mode() == "portable"


def get_data_dir(
    mode: str | None = None,
    app_root: Path | None = None,
) -> Path:
    """Return persistent directory for state JSON and logs."""
    resolved_mode = mode if mode is not None else get_runtime_mode(app_root=app_root)
    if resolved_mode == "installed":
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        return base / "LSDMix"
    root = Path(app_root) if app_root is not None else get_app_root()
    return root / "data"


def get_state_file(
    mode: str | None = None,
    app_root: Path | None = None,
) -> Path:
    """Return path to persistent `lsdmix_state.json`."""
    return get_data_dir(mode=mode, app_root=app_root) / "lsdmix_state.json"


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
