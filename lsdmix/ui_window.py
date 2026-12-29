"""On-demand ephemeral PyWebView2 desktop window for LSDMix.

Running Edge WebView2 in a short-lived child process guarantees 0 MB of browser
RAM while LSDMix stays active in the Windows system tray.
"""

from __future__ import annotations

import os
import sys
import traceback
import webbrowser
from pathlib import Path

WINDOW_TITLE = "LSDMix — Audio Mixer & DSP"


def _unblock_motw_dlls(base_dir: Path | None = None) -> int:
    """Strip Windows Mark-of-the-Web (Zone.Identifier ADS) from bundled .NET/WebView2 DLLs.

    Prevents .NET Framework 4.x CAS from blocking `Python.Runtime.dll` when users extract
    a GitHub release ZIP via Windows Explorer without clicking 'Unblock'.
    """
    if sys.platform != "win32":
        return 0

    roots: list[Path] = []
    if base_dir is not None:
        roots.append(Path(base_dir))
    else:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        try:
            from lsdmix.paths import get_app_root

            internal = get_app_root() / "_internal"
            if internal.is_dir() and internal not in roots:
                roots.append(internal)
        except Exception:
            pass

    removed = 0
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fname in filenames:
                if not fname.lower().endswith((".dll", ".pyd", ".exe")):
                    continue
                fpath = os.path.join(dirpath, fname)
                if fpath in seen:
                    continue
                seen.add(fpath)
                ads_path = f"{fpath}:Zone.Identifier"
                try:
                    os.remove(ads_path)
                    removed += 1
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
    return removed


def _ensure_stdio() -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        from lsdmix.paths import get_app_root

        log_dir = get_app_root() / "data"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "lsdmix-ui.log"
        mode = "w" if (log_path.exists() and log_path.stat().st_size > 1_000_000) else "a"
        log_file = open(log_path, mode, encoding="utf-8", buffering=1)
    except Exception:
        log_file = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log_file  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = log_file  # type: ignore[assignment]


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio()
    _unblock_motw_dlls()
    args = argv if argv is not None else sys.argv[1:]
    url = args[0] if args else "http://127.0.0.1:18820"

    try:
        import webview

        webview.create_window(
            title=WINDOW_TITLE,
            url=url,
            width=1360,
            height=840,
            min_size=(1040, 660),
            background_color="#11151d",
        )
        from lsdmix.paths import get_app_root

        ico_path = get_app_root() / "app.ico"
        start_kwargs: dict[str, object] = {"gui": "edgechromium", "debug": False}
        if ico_path.is_file():
            start_kwargs["icon"] = str(ico_path)
        webview.start(**start_kwargs)  # type: ignore[arg-type]
        return 0
    except Exception as exc:
        print(
            f"[LSDMix UI] No se pudo iniciar WebView2/.NET ({exc}). "
            f"Abriendo la interfaz en el navegador predeterminado: {url}",
            file=sys.stderr,
        )
        traceback.print_exc(file=sys.stderr)
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
