"""Windows System Tray icon & quick audio controls for LSDMix."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import pystray
from PIL import Image, ImageDraw

from lsdmix.service import LSDMixService


from lsdmix.paths import get_app_root

ASSETS_DIR = get_app_root() / "ui" / "assets"
LOGO_PNG_PATH = ASSETS_DIR / "lsdmix_icon.png"


def build_lsdmix_icon(size: int = 128, active: bool = True) -> Image.Image:
    """Load the official LSDMix PNG icon for the system tray (with fallback)."""
    if LOGO_PNG_PATH.is_file():
        try:
            with Image.open(LOGO_PNG_PATH) as src:
                img = src.convert("RGBA")
                return img.resize((64, 64), Image.Resampling.LANCZOS)
        except Exception:
            pass

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = round(size * 0.06)
    rad = round(size * 0.24)
    draw.rounded_rectangle(
        (pad, pad, size - pad, size - pad),
        radius=rad,
        fill="#161d2b",
        outline="#38bdf8" if active else "#475569",
        width=max(2, round(size * 0.045)),
    )

    xs = [round(size * 0.28), round(size * 0.50), round(size * 0.72)]
    knob_ys = [round(size * 0.36), round(size * 0.62), round(size * 0.44)]
    colors = ["#38bdf8", "#34d399", "#a78bfa"]
    top_y = round(size * 0.22)
    bot_y = round(size * 0.78)
    track_w = max(2, round(size * 0.055))
    knob_r = max(4, round(size * 0.085))

    for x, ky, col in zip(xs, knob_ys, colors):
        draw.line((x, top_y, x, bot_y), fill="#334155", width=track_w)
        draw.line((x, ky, x, bot_y), fill=col, width=track_w)
        draw.ellipse(
            (x - knob_r, ky - knob_r, x + knob_r, ky + knob_r),
            fill="#f8fafc",
            outline=col,
            width=max(1, round(size * 0.025)),
        )

    if size != 64:
        return img.resize((64, 64), Image.Resampling.LANCZOS)
    return img


def export_app_ico(dest: Path) -> None:
    if LOGO_PNG_PATH.is_file():
        try:
            with Image.open(LOGO_PNG_PATH) as src:
                ico = src.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
                dest.parent.mkdir(parents=True, exist_ok=True)
                ico.save(
                    dest,
                    format="ICO",
                    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
                )
                return
        except Exception:
            pass

    full = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(full)
    draw.rounded_rectangle((14, 14, 242, 242), radius=58, fill="#161d2b", outline="#38bdf8", width=11)
    xs = [72, 128, 184]
    kys = [92, 158, 114]
    cols = ["#38bdf8", "#34d399", "#a78bfa"]
    for x, ky, col in zip(xs, kys, cols):
        draw.line((x, 56, x, 200), fill="#334155", width=14)
        draw.line((x, ky, x, 200), fill=col, width=14)
        draw.ellipse((x - 22, ky - 22, x + 22, ky + 22), fill="#f8fafc", outline=col, width=7)
    dest.parent.mkdir(parents=True, exist_ok=True)
    full.save(dest, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def build_volume_tray_icon(size: int = 128) -> Image.Image:
    """Draw a crisp EarTrumpet-style speaker icon for the quick-volume tray button."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Speaker body (crisp white/light-slate polygon matching Windows 11 tray icons)
    speaker = [
        (round(size * 0.14), round(size * 0.38)),
        (round(size * 0.34), round(size * 0.38)),
        (round(size * 0.56), round(size * 0.20)),
        (round(size * 0.56), round(size * 0.80)),
        (round(size * 0.34), round(size * 0.62)),
        (round(size * 0.14), round(size * 0.62)),
    ]
    draw.polygon(speaker, fill="#f1f5f9")

    # Two clean cyan sound waves
    stroke = max(3, round(size * 0.065))
    draw.arc(
        (round(size * 0.44), round(size * 0.31), round(size * 0.74), round(size * 0.69)),
        start=-50,
        end=50,
        fill="#38bdf8",
        width=stroke,
    )
    draw.arc(
        (round(size * 0.50), round(size * 0.19), round(size * 0.90), round(size * 0.81)),
        start=-52,
        end=52,
        fill="#38bdf8",
        width=stroke,
    )

    if size != 64:
        return img.resize((64, 64), Image.Resampling.LANCZOS)
    return img


class LSDMixTray:
    def __init__(
        self,
        service: LSDMixService,
        on_open: Callable[[], None],
        on_quit: Callable[[], None],
        on_toggle_flyout: Callable[[], None] | None = None,
    ) -> None:
        self.service = service
        self.on_open = on_open
        self.on_quit = on_quit
        self.on_toggle_flyout = on_toggle_flyout
        self._icon: pystray.Icon | None = None
        self._vol_icon: pystray.Icon | None = None

    def _bg(self, fn: Callable[[], None]) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _make_preset_action(self, pid: str) -> Callable[[pystray.Icon, pystray.MenuItem], None]:
        def _action(_icon: pystray.Icon, _item: pystray.MenuItem) -> None:
            self._bg(lambda: self.service.set_channel_preset("game", pid))

        return _action

    def _make_preset_checked(self, pid: str) -> Callable[[pystray.MenuItem], bool]:
        def _checked(_item: pystray.MenuItem) -> bool:
            return self.service.store.state["mixer"]["channels"]["game"]["active_preset_id"] == pid

        return _checked

    def _game_preset_items(self) -> list[pystray.MenuItem]:
        presets = [
            p for p in self.service.store.state.get("custom_presets", [])
            if p.get("channel") == "game"
        ]
        items: list[pystray.MenuItem] = []
        for p in presets[:8]:
            pid = p["id"]
            name = p["name"]
            items.append(
                pystray.MenuItem(
                    name,
                    self._make_preset_action(pid),
                    checked=self._make_preset_checked(pid),
                    radio=True,
                )
            )
        if not items:
            items.append(pystray.MenuItem("Sin perfiles", lambda _i, _m: None, enabled=False))
        return items

    def _make_mic_profile_action(self, pid: str) -> Callable[[pystray.Icon, pystray.MenuItem], None]:
        def _action(_icon: pystray.Icon, _item: pystray.MenuItem) -> None:
            self._bg(lambda: self.service.apply_mic_profile(pid))

        return _action

    def _make_mic_profile_checked(self, pid: str) -> Callable[[pystray.MenuItem], bool]:
        def _checked(_item: pystray.MenuItem) -> bool:
            return self.service.store.state.get("active_mic_profile_id") == pid

        return _checked

    def _mic_profile_items(self) -> list[pystray.MenuItem]:
        profiles = self.service.store.state.get("mic_profiles", [])
        items: list[pystray.MenuItem] = []
        for p in profiles[:10]:
            pid = p.get("id")
            name = p.get("name")
            if not pid or not name:
                continue
            items.append(
                pystray.MenuItem(
                    name,
                    self._make_mic_profile_action(pid),
                    checked=self._make_mic_profile_checked(pid),
                    radio=True,
                )
            )
        if not items:
            items.append(pystray.MenuItem("Sin perfiles guardados", lambda _i, _m: None, enabled=False))
        return items

    def _build_menu(self) -> pystray.Menu:
        items: list[pystray.MenuItem] = [
            pystray.MenuItem("Abrir LSDMix", lambda _i, _m: self._bg(self.on_open), default=True),
        ]
        if self.on_toggle_flyout is not None:
            items.append(
                pystray.MenuItem(
                    "Mezclador rápido de volumen",
                    lambda _i, _m: self._bg(self.on_toggle_flyout),
                )
            )
        items.extend(
            [
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Perfil Juego",
                    pystray.Menu(lambda: self._game_preset_items()),
                ),
                pystray.MenuItem(
                    "Perfil Micrófono",
                    pystray.Menu(lambda: self._mic_profile_items()),
                ),
                pystray.MenuItem(
                    "Silenciar Micrófono",
                    lambda _i, _m: self._bg(self._toggle_mic_mute),
                    checked=lambda _i: bool(self.service.store.state["mixer"]["channels"]["mic"]["muted"]),
                ),
                pystray.MenuItem(
                    "Monitor de Voz (Sidetone)",
                    lambda _i, _m: self._bg(self._toggle_sidetone),
                    checked=lambda _i: bool(self.service.store.state["mic_dsp"].get("sidetone_enabled", False)),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Reiniciar Motor DSP",
                    lambda _i, _m: self._bg(self.service.restart_engine),
                ),
                pystray.MenuItem("Salir", lambda _i, _m: self._bg(self.on_quit)),
            ]
        )
        return pystray.Menu(*items)

    def _build_volume_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(
                "Mezclador rápido",
                lambda _i, _m: self._bg(self.on_toggle_flyout or self.on_open),
                default=True,
            ),
            pystray.MenuItem("Abrir LSDMix completo", lambda _i, _m: self._bg(self.on_open)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Silenciar Micrófono",
                lambda _i, _m: self._bg(self._toggle_mic_mute),
                checked=lambda _i: bool(self.service.store.state["mixer"]["channels"]["mic"]["muted"]),
            ),
            pystray.MenuItem("Salir", lambda _i, _m: self._bg(self.on_quit)),
        )

    def _toggle_mic_mute(self) -> None:
        ch = self.service.store.state["mixer"]["channels"]["mic"]
        self.service.set_channel_volume("mic", ch["volume"], not ch["muted"])

    def _toggle_sidetone(self) -> None:
        cur = bool(self.service.store.state["mic_dsp"].get("sidetone_enabled", False))
        self.service.update_mic_dsp({"sidetone_enabled": not cur})

    def run(self) -> None:
        if self.on_toggle_flyout is not None:
            self._vol_icon = pystray.Icon(
                "LSDMixVolume",
                icon=build_volume_tray_icon(128),
                title="LSDMix — Volumen rápido",
                menu=self._build_volume_menu(),
            )
            self._vol_icon.run_detached()

        self._icon = pystray.Icon(
            "LSDMix",
            icon=build_lsdmix_icon(128, active=True),
            title="LSDMix — Audio Mixer & DSP",
            menu=self._build_menu(),
        )
        self._icon.run()

    def stop(self) -> None:
        if self._vol_icon is not None:
            try:
                self._vol_icon.stop()
            except Exception:
                pass
            self._vol_icon = None
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
