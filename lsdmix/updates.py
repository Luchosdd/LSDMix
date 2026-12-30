"""Manual & opt-in GitHub release checker and offline changelog for LSDMix."""

from __future__ import annotations

import datetime
import json
import re
import urllib.error
import urllib.request
from typing import Any

from lsdmix import __version__

GITHUB_REPO = "Luchosdd/LSDMix"
GITHUB_LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
GITHUB_ISSUES_URL = f"https://github.com/{GITHUB_REPO}/issues"

CHANGELOG: list[dict[str, Any]] = [
    {
        "version": "1.1.2",
        "title": "Maestro sincronizado con Windows",
        "date": "2026-12",
        "items": [
            {
                "type": "fix",
                "text": "El fader Maestro ahora controla directamente el volumen real de tu salida física en Windows (IAudioEndpointVolume): baja al instante todas las apps — incluidas las sin asignar como navegadores o juegos que dejaste en Maestro — sin doble atenuación en los buses.",
            },
            {
                "type": "improvement",
                "text": "Sincronización bidireccional con Windows: si movés el volumen desde la ruedita del teclado/auricular o la barra de tareas, el slider Maestro de LSDMix y el flyout se actualizan en vivo.",
            },
            {
                "type": "fix",
                "text": "Vúmetro de Maestro post-fader: la barra vertical ahora refleja el volumen real de salida y se apaga al mutear o bajar Maestro a 0%.",
            },
        ],
    },
    {
        "version": "1.1.1",
        "title": "Optimización y estabilidad portable",
        "date": "2026-12",
        "items": [
            {
                "type": "fix",
                "text": "Restauración completa del audio al salir o apagar/reiniciar Windows: todas las apps y juegos (activos o ya cerrados) que apuntaban a cables virtuales vuelven a tus auriculares predeterminados. Ante corte de luz o cierre forzado, incluye Restaurar_Audio_Emergencia.bat (LSDMix.exe --restore-audio).",
            },
            {
                "type": "fix",
                "text": "Corrección del error de .NET/pythonnet al descomprimir el ZIP desde el Explorador de Windows (incluye LSDMix.exe.config, auto-desbloqueo de Zone.Identifier y apertura segura en navegador como respaldo si WebView2 falla).",
            },
            {
                "type": "improvement",
                "text": "Reposo ultra liviano en bandeja: la telemetría de vúmetros se pausa automáticamente (0/s) cuando no hay ventana ni flyout abiertos, y el motor Rust reduce un 98% sus llamadas kernel/COM y un 91% el tráfico de pipe.",
            },
            {
                "type": "improvement",
                "text": "Pipeline de audio en tiempo real sin asignaciones de memoria en hilos críticos (zero-copy en WASAPI, pool reciclado en micrófono y reutilización de tensores en DPDFNet y Silero VAD).",
            },
            {
                "type": "improvement",
                "text": "Silero VAD solo se carga cuando Noise Gate está activo, el flyout rápido despierta por eventos en ~5 ms sin polling oculto y los atajos/sliders usan colas de trabajo dedicadas.",
            },
            {
                "type": "improvement",
                "text": "Paquete portable un 14% más liviano (~48 MB ZIP) gracias a optimizaciones LTO del motor Rust y limpieza de dependencias internas sin uso.",
            },
        ],
    },
    {
        "version": "1.1.0",
        "title": "Modo Simple, actualizaciones y diagnóstico",
        "date": "2026-12",
        "items": [
            {
                "type": "feature",
                "text": "Nuevo Modo Simple (solo Mezcla, Micrófono y Dispositivos), elegible en el Asistente inicial o Configuración para usar volumen por app, ChatMix e IA de micrófono con un solo cable (VB-CABLE).",
            },
            {
                "type": "feature",
                "text": "Selector de canales con EQ en el Asistente (Paso 2): elegí qué canales llevan ecualizador según los cables virtuales disponibles y cuál queda en modo Directo.",
            },
            {
                "type": "feature",
                "text": "Buscador de actualizaciones manual (acceso rápido en la barra superior y en Configuración) con búsqueda automática opcional al iniciar (apagada por defecto · 100% Zero Telemetry) y modal What's New.",
            },
            {
                "type": "feature",
                "text": "Botón «Copiar diagnóstico» en 1 clic (Configuración y banner de error) con resumen técnico limpio sin datos personales listo para GitHub o Reddit.",
            },
            {
                "type": "improvement",
                "text": "Filtro anti-errores y Asistente de asignación en Dispositivos: evita elegir auriculares físicos, Sonar o cables duplicados/en uso, y abre el asistente automáticamente al pasar de Modo Simple a Completo sin buses asignados.",
            },
            {
                "type": "improvement",
                "text": "Vúmetros inteligentes en Mezcla: se ocultan automáticamente las barras verticales inactivas en canales en modo Directo (y en Maestro cuando no hay buses virtuales).",
            },
            {
                "type": "improvement",
                "text": "El canal «En Juego» pasa a llamarse «Juego» en toda la aplicación, el tray y el mezclador rápido.",
            },
            {
                "type": "fix",
                "text": "Actualización en vivo de la pill del motor de micrófono en la barra superior (incluyendo modo Bypass) sin necesidad de re-escanear dispositivos.",
            },
            {
                "type": "fix",
                "text": "Corrección del desbordamiento horizontal en la pestaña Dispositivos con nombres largos y prevención de caché viejo en WebView2 tras actualizar.",
            },
        ],
    },
    {
        "version": "1.0.0",
        "title": "Lanzamiento inicial",
        "date": "2026-12",
        "items": [
            {
                "type": "feature",
                "text": "Mezclador multi-bus WASAPI nativo con EQ paramétrico de 10 bandas, ChatMix y enrutamiento por aplicación.",
            },
            {
                "type": "feature",
                "text": "Cancelación de ruido IA intercambiable (RNNoise, DeepFilterNet 3, DPDFNet 48k, NVIDIA RTX) + Silero VAD y Noise Gate inteligente.",
            },
            {
                "type": "feature",
                "text": "Cambio automático de dispositivos (Auto-Fallback), atajos globales de teclado, tray flyout y 5 temas visuales.",
            },
        ],
    },
]

_SEMVER_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)")


def parse_semver(version_str: str) -> tuple[int, ...]:
    """Extract numeric version components (e.g. 'v1.2.3-beta' -> (1, 2, 3))."""
    s = (version_str or "").strip()
    m = _SEMVER_RE.match(s)
    if not m:
        return (0,)
    return tuple(int(part) for part in m.group(1).split("."))


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` is strictly greater than `current`."""
    lv = parse_semver(latest)
    cv = parse_semver(current)
    width = max(len(lv), len(cv))
    lv_pad = lv + (0,) * (width - len(lv))
    cv_pad = cv + (0,) * (width - len(cv))
    return lv_pad > cv_pad


def is_allowed_release_url(url: str) -> bool:
    """Allow opening only official LSDMix GitHub Releases or Issues URLs."""
    u = (url or "").strip()
    return u.startswith(GITHUB_RELEASES_URL) or u == GITHUB_ISSUES_URL


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def check_for_updates(
    current_version: str = __version__,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Query GitHub's latest release endpoint anonymously with zero telemetry headers."""
    checked_at = _utc_now_iso()
    base = {
        "checked_at": checked_at,
        "current_version": current_version,
        "latest_version": "",
        "tag_name": "",
        "release_name": "",
        "published_at": "",
        "release_notes": "",
        "release_url": GITHUB_RELEASES_URL,
        "update_available": False,
    }
    req = urllib.request.Request(
        GITHUB_LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "LSDMix",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {**base, "ok": False, "error": "Respuesta inesperada de GitHub."}

        tag_name = str(data.get("tag_name") or "").strip()
        latest_version = tag_name.lstrip("vV").strip()
        release_name = str(data.get("name") or tag_name or latest_version).strip()
        published_at = str(data.get("published_at") or "").strip()
        body = str(data.get("body") or "").strip()
        if len(body) > 4000:
            body = body[:4000].rstrip() + "\n..."
        html_url = str(data.get("html_url") or "").strip()
        release_url = html_url if is_allowed_release_url(html_url) else GITHUB_RELEASES_URL

        return {
            **base,
            "ok": True,
            "latest_version": latest_version,
            "tag_name": tag_name,
            "release_name": release_name,
            "published_at": published_at,
            "release_notes": body,
            "release_url": release_url,
            "update_available": bool(latest_version and is_newer_version(latest_version, current_version)),
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            msg = "Aún no hay releases publicados en GitHub."
        elif exc.code == 403:
            msg = "Límite temporal de consultas de GitHub alcanzado; intentá en unos minutos."
        else:
            msg = f"GitHub devolvió HTTP {exc.code}."
        return {**base, "ok": False, "error": msg}
    except urllib.error.URLError:
        return {**base, "ok": False, "error": "No se pudo conectar con GitHub (verificá tu conexión)."}
    except TimeoutError:
        return {**base, "ok": False, "error": "Tiempo de espera agotado al consultar GitHub."}
    except Exception:
        return {**base, "ok": False, "error": "Error al consultar actualizaciones en GitHub."}
