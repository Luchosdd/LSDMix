"""Manual & opt-in GitHub release checker and offline changelog for LSDMix."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from lsdmix import __version__

GITHUB_REPO = "Luchosdd/LSDMix"
GITHUB_LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
GITHUB_DOWNLOAD_PREFIX = f"https://github.com/{GITHUB_REPO}/releases/download/"
GITHUB_ISSUES_URL = f"https://github.com/{GITHUB_REPO}/issues"

CHANGELOG: list[dict[str, Any]] = [
    {
        "version": "1.2.0",
        "title": "Instalador, Actualizador 1-Clic, AutoEq y Perfiles",
        "date": "2026-12",
        "items": [
            {
                "type": "feature",
                "text": "Doble modo de distribución (Instalador Setup.exe + Portable .zip): el instalador por usuario (Inno Setup, sin permisos de administrador) instala en %LOCALAPPDATA%\\Programs\\LSDMix, guarda tus datos seguros en %APPDATA%\\LSDMix e incluye desinstalador limpio con restauración automática de audio.",
            },
            {
                "type": "feature",
                "text": "Actualizador en 1 clic opt-in (modo instalado): cuando hay una nueva versión el botón superior brilla y al hacer clic descarga el instalador oficial, verifica su hash SHA-256 contra SHA256SUMS.txt, cierra el motor limpiamente e instala manteniendo toda tu configuración (100% Zero Telemetry).",
            },
            {
                "type": "feature",
                "text": "Rediseño completo del Ecualizador + importador guiado de AutoEq.app (multi-canal): pegá o cargá cualquier perfil EqualizerAPO ParametricEQ (o GraphicEQ) para tus auriculares y aplicalo en 1 clic a Juego, Medios y Aux a la vez. Incluye exportación APO (.txt).",
            },
            {
                "type": "feature",
                "text": "Controles de estudio en el gráfico EQ: curva individual sombreada por banda, tooltip flotante en vivo, regiones de frecuencia (Sub a Brillo), Auto-Preamp + indicador de pico, comparador A/B, Bypass real, Deshacer/Rehacer (Ctrl+Z/Ctrl+Y), doble clic para resetear a 0 dB, filtros Todos/Míos/★ Favs y tags rápidos (Gaming, Películas, Música, Voz).",
            },
            {
                "type": "feature",
                "text": "Micrófono rediseñado con modo «Crudo» (bypass total sin IA, EQ ni Gate), Perfiles de Micrófono personalizados (también accesibles desde la bandeja del sistema) y tooltips explicativos (i) en cada control.",
            },
            {
                "type": "feature",
                "text": "Respaldo y migración en 1 clic (.json): exportá o restaurá todos tus perfiles EQ, perfiles de micrófono, favoritos, reglas de apps y atajos (o importá directamente tu lsdmix_state.json desde la versión portable en el Asistente o Configuración).",
            },
            {
                "type": "improvement",
                "text": "Nuevos atajos globales de perfiles sin Alt+Tab: «Alternar Mic Crudo / IA», «Siguiente perfil de Micrófono» y «Siguiente EQ favorito (Juego)».",
            },
            {
                "type": "fix",
                "text": "Limpieza del reporte de diagnóstico técnico (sin valores «? ch» vacíos y reportando el modo real installed/portable/dev).",
            },
        ],
    },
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


def is_allowed_download_url(url: str) -> bool:
    """Allow downloading assets strictly from official LSDMix GitHub Releases."""
    u = (url or "").strip()
    return u.startswith(GITHUB_DOWNLOAD_PREFIX)


_SHA256_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse standard SHA256SUMS.txt content into {basename: sha256_lower}."""
    result: dict[str, str] = {}
    for line in (text or "").splitlines():
        m = _SHA256_LINE_RE.match(line)
        if not m:
            continue
        digest = m.group(1).lower()
        raw_name = m.group(2).strip().strip('"').strip("'")
        name = Path(raw_name.replace("\\", "/")).name
        if name:
            result[name] = digest
    return result


def compute_file_sha256(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file in streaming 64 KB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _extract_release_assets(assets: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    installer_asset: dict[str, Any] | None = None
    portable_asset: dict[str, Any] | None = None
    checksums_asset: dict[str, Any] | None = None
    if not isinstance(assets, list):
        return None, None, None

    for raw in assets:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        url = str(raw.get("browser_download_url") or "").strip()
        size = int(raw.get("size") or 0)
        if not name or not is_allowed_download_url(url):
            continue
        nl = name.lower()
        entry = {"name": name, "url": url, "size": size}
        if nl.endswith(".exe") and "setup" in nl:
            installer_asset = entry
        elif nl.endswith(".zip") and ("portable" in nl or portable_asset is None):
            portable_asset = entry
        elif nl == "sha256sums.txt" or nl.endswith(".sha256"):
            checksums_asset = entry

    return installer_asset, portable_asset, checksums_asset


def download_and_verify_installer(
    update_info: dict[str, Any],
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    temp_root: Path | None = None,
    timeout: float = 30.0,
) -> tuple[Path, Path]:
    """Download SHA256SUMS.txt + Setup.exe from official release, verify SHA-256, or clean up and raise."""
    installer_asset = update_info.get("installer_asset") or {}
    checksums_asset = update_info.get("checksums_asset") or {}
    inst_name = str(installer_asset.get("name") or "").strip()
    inst_url = str(installer_asset.get("url") or "").strip()
    inst_size = int(installer_asset.get("size") or 0)
    sum_url = str(checksums_asset.get("url") or "").strip()

    if not inst_name or not is_allowed_download_url(inst_url):
        raise ValueError("El último release no incluye un instalador Setup.exe oficial.")
    if not is_allowed_download_url(sum_url):
        raise ValueError("El último release no incluye SHA256SUMS.txt para verificar el instalador.")

    def _emit(stage: str, percent: int, message: str, **extra: Any) -> None:
        if on_progress is not None:
            on_progress({"stage": stage, "percent": percent, "message": message, "error": None, **extra})

    base_tmp = Path(temp_root) if temp_root is not None else (Path(tempfile.gettempdir()) / "LSDMix_Update")
    base_tmp.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="upd_", dir=str(base_tmp)))
    installer_path = work_dir / Path(inst_name).name

    try:
        _emit("downloading_checksum", 5, "Descargando hashes SHA-256 de verificación...")
        sum_req = urllib.request.Request(sum_url, headers={"User-Agent": "LSDMix"}, method="GET")
        with urllib.request.urlopen(sum_req, timeout=timeout) as resp:
            sum_text = resp.read().decode("utf-8", errors="replace")

        checksums = parse_sha256sums(sum_text)
        expected_hash = checksums.get(inst_name)
        if not expected_hash:
            lower_map = {k.lower(): v for k, v in checksums.items()}
            expected_hash = lower_map.get(inst_name.lower())
        if not expected_hash:
            raise ValueError(f"No se encontró hash SHA-256 para {inst_name} en SHA256SUMS.txt.")

        _emit("downloading", 10, f"Descargando {inst_name}...")
        inst_req = urllib.request.Request(inst_url, headers={"User-Agent": "LSDMix"}, method="GET")
        downloaded = 0
        with urllib.request.urlopen(inst_req, timeout=timeout) as resp:
            header_len = int(resp.headers.get("Content-Length") or 0)
            total = header_len if header_len > 0 else inst_size
            with open(installer_path, "wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = 10 + int(min(1.0, downloaded / total) * 78)
                    else:
                        pct = 45
                    _emit(
                        "downloading",
                        pct,
                        f"Descargando {inst_name}...",
                        downloaded_bytes=downloaded,
                        total_bytes=total,
                    )

        _emit("verifying", 92, "Verificando integridad SHA-256...")
        actual_hash = compute_file_sha256(installer_path)
        if not hmac.compare_digest(actual_hash, expected_hash):
            raise ValueError(
                "Error de integridad: el hash SHA-256 del instalador no coincide. Actualización cancelada."
            )

        _emit("verified", 98, "Integridad verificada. Preparando instalación...")
        return installer_path, work_dir
    except ValueError:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise
    except urllib.error.HTTPError as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError(f"Error HTTP {exc.code} al descargar la actualización desde GitHub.") from exc
    except urllib.error.URLError as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError("Sin conexión con GitHub al descargar la actualización.") from exc
    except PermissionError as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError("Sin permisos para escribir el archivo temporal de actualización.") from exc
    except TimeoutError as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError("Tiempo de espera agotado al descargar la actualización.") from exc
    except Exception as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise RuntimeError(f"No se pudo descargar la actualización: {exc}") from exc


def spawn_detached_updater_helper(
    installer_path: Path,
    parent_pid: int,
    relaunch_exe: Path,
    work_dir: Path,
) -> Path:
    """Write and spawn a detached helper script that waits for exit, runs Inno Setup silently, and relaunches."""
    helper_path = work_dir / "apply_update.cmd"
    inst_str = str(Path(installer_path).resolve())
    relaunch_str = str(Path(relaunch_exe).resolve())
    work_str = str(Path(work_dir).resolve())

    script = "\r\n".join(
        [
            "@echo off",
            "setlocal EnableExtensions",
            f'set "PARENT_PID={int(parent_pid)}"',
            f'set "INSTALLER={inst_str}"',
            f'set "RELAUNCH={relaunch_str}"',
            f'set "WORKDIR={work_str}"',
            "set /a TRIES=0",
            ":WAIT_LOOP",
            'tasklist /FI "PID eq %PARENT_PID%" /NH 2>nul | find "%PARENT_PID%" >nul',
            "if errorlevel 1 goto AFTER_EXIT",
            "set /a TRIES+=1",
            "if %TRIES% GEQ 20 goto AFTER_EXIT",
            "ping -n 2 127.0.0.1 >nul",
            "goto WAIT_LOOP",
            ":AFTER_EXIT",
            'tasklist /FI "IMAGENAME eq lsdmix-engine.exe" /NH 2>nul | find /I "lsdmix-engine.exe" >nul',
            'if not errorlevel 1 taskkill /F /IM lsdmix-engine.exe >nul 2>&1',
            "ping -n 2 127.0.0.1 >nul",
            '"%INSTALLER%" /SILENT /CLOSEAPPLICATIONS /NORESTART /SUPPRESSMSGBOXES',
            "set \"RC=%ERRORLEVEL%\"",
            'if "%RC%"=="0" if exist "%RELAUNCH%" start "" "%RELAUNCH%"',
            'del /f /q "%INSTALLER%" >nul 2>&1',
            'cd /d "%TEMP%"',
            '(goto) 2>nul & rmdir /s /q "%WORKDIR%"',
            "",
        ]
    )
    helper_path.write_text(script, encoding="utf-8", newline="")

    if sys.platform == "win32":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(helper_path)],
            cwd=str(Path(tempfile.gettempdir())),
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return helper_path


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
        "installer_asset": None,
        "portable_asset": None,
        "checksums_asset": None,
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
        installer_asset, portable_asset, checksums_asset = _extract_release_assets(data.get("assets"))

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
            "installer_asset": installer_asset,
            "portable_asset": portable_asset,
            "checksums_asset": checksums_asset,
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
