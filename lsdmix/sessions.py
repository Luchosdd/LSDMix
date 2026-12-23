"""Windows WASAPI Audio Session enumerator backed by native Rust `lsdmix-engine.exe`.

Eliminates Python `pycaw`/`comtypes` completely so cross-thread STA COM GC access
violations can never occur under `pythonw.exe`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from lsdmix.engine_client import DEFAULT_ENGINE_BIN

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def list_audio_sessions(engine_bin: Path = DEFAULT_ENGINE_BIN) -> list[dict[str, Any]]:
    """Enumerate active audio sessions via `lsdmix-engine.exe --list-sessions`."""
    if not engine_bin.exists():
        return []
    try:
        out = subprocess.check_output(
            [str(engine_bin), "--list-sessions"],
            text=True,
            encoding="utf-8",
            timeout=3.0,
            creationflags=_NO_WINDOW,
        )
        data = json.loads(out)
        return data if isinstance(data, list) else []
    except Exception:
        return []
