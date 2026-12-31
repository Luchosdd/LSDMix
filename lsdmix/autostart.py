"""Windows per-user startup registration via HKCU Run key (no admin rights required)."""

from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_VALUE_NAME = "LSDMix"


def get_autostart_command(minimized: bool = True) -> str:
    """Build the command line that launches LSDMix silently (portable .exe or dev pythonw.exe)."""
    from lsdmix.paths import get_app_root, is_frozen

    if is_frozen():
        cmd = f'"{Path(sys.executable).resolve()}"'
        if minimized:
            cmd += " --minimized"
        return cmd

    project_root = get_app_root()
    run_py = project_root / "run.py"

    venv_pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.is_file():
        exe = venv_pythonw
    else:
        cur = Path(sys.executable)
        cand = cur.with_name("pythonw.exe")
        exe = cand if cand.is_file() else cur

    cmd = f'"{exe}" "{run_py}"'
    if minimized:
        cmd += " --minimized"
    return cmd


def get_registered_autostart_command() -> str:
    """Return the raw command registered under HKCU Run for LSDMix, or '' if missing."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_VALUE_NAME)
            return str(val or "").strip()
    except FileNotFoundError:
        return ""
    except Exception:
        return ""


def is_autostart_enabled() -> bool:
    return bool(get_registered_autostart_command())


def sync_autostart_path_if_enabled(minimized: bool = True) -> bool:
    """If autostart is already enabled for frozen LSDMix, update stale paths (e.g. portable -> installed)."""
    from lsdmix.paths import is_frozen

    if sys.platform != "win32" or not is_frozen():
        return False
    current = get_registered_autostart_command()
    if not current:
        return False
    expected = get_autostart_command(minimized=minimized)
    if current.lower() == expected.lower():
        return False
    return set_autostart(True, minimized=minimized)


def set_autostart(enabled: bool, minimized: bool = True) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(
                    key,
                    APP_VALUE_NAME,
                    0,
                    winreg.REG_SZ,
                    get_autostart_command(minimized=minimized),
                )
            else:
                try:
                    winreg.DeleteValue(key, APP_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False
