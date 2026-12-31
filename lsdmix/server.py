"""Local FastAPI + WebSocket API server for LSDMix (127.0.0.1:18820 only)."""

from __future__ import annotations

import asyncio
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from lsdmix import __version__
from lsdmix.paths import get_app_root
from lsdmix.service import LSDMixService
from lsdmix.updates import is_allowed_download_url, is_allowed_release_url

UI_DIR = get_app_root() / "ui"


class VolumeRequest(BaseModel):
    channel: str
    volume: float = Field(..., ge=0.0, le=1.0)
    muted: bool | None = None


class ChatMixRequest(BaseModel):
    balance: float = Field(..., ge=-1.0, le=1.0)


class PresetSelectRequest(BaseModel):
    channel: str
    preset_id: str


class EqPreviewRequest(BaseModel):
    channel: str
    preset: dict[str, Any]


class AppRouteRequest(BaseModel):
    exe: str
    channel: str | None = None


class SavePresetRequest(BaseModel):
    preset: dict[str, Any]
    activate: bool = True


class FavoritePresetRequest(BaseModel):
    is_favorite: bool | None = None


class RenamePresetRequest(BaseModel):
    name: str


class ClonePresetRequest(BaseModel):
    target_channel: str
    name: str | None = None
    activate: bool = False


class ImportAutoEqRequest(BaseModel):
    text: str
    channel: str = "media"
    channels: list[str] | None = None
    name: str | None = None
    save: bool = False
    activate: bool = True


class ImportBackupRequest(BaseModel):
    backup: dict[str, Any]


class MicTestRequest(BaseModel):
    action: str
    duration_sec: float = Field(10.0, ge=1.0, le=15.0)


class SaveMicProfileRequest(BaseModel):
    name: str
    profile_id: str | None = None


class RenameMicProfileRequest(BaseModel):
    name: str


class OpenUrlRequest(BaseModel):
    url: str


ALLOWED_EXTERNAL_URLS = {
    "https://vb-audio.com/Cable/",
    "https://vb-audio.com/Cable/index.htm",
    "https://www.nvidia.com/en-us/geforce/broadcasting/broadcast-sdk/resources/",
    "https://autoeq.app/",
    "https://autoeq.app",
}


def create_app(
    service: LSDMixService,
    on_open_main: Callable[[], None] | None = None,
    on_request_quit: Callable[[], None] | None = None,
) -> FastAPI:
    clients: set[WebSocket] = set()
    loop_holder: dict[str, asyncio.AbstractEventLoop | None] = {"loop": None}

    async def broadcast_json(payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            clients.discard(ws)

    def on_telemetry(payload: dict[str, Any]) -> None:
        loop = loop_holder.get("loop")
        if loop and clients and not loop.is_closed():
            asyncio.run_coroutine_threadsafe(broadcast_json(payload), loop)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        loop_holder["loop"] = asyncio.get_running_loop()
        service.add_telemetry_listener(on_telemetry)
        try:
            yield
        finally:
            service.remove_telemetry_listener(on_telemetry)

    app = FastAPI(title="LSDMix Local API", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def no_cache_ui_assets(request: Request, call_next: Callable[[Request], Any]):
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "engine_running": service.get_snapshot()["engine_running"]}

    @app.get("/api/state")
    def get_state() -> dict[str, Any]:
        return service.get_snapshot()

    @app.get("/api/sessions")
    def get_sessions() -> dict[str, Any]:
        snap = service.get_snapshot()
        return {"sessions": snap["sessions"], "app_rules": snap["app_rules"]}

    @app.get("/api/presets")
    def list_presets(channel: str | None = None, q: str | None = None) -> dict[str, Any]:
        return service.get_presets_cached(channel=channel, q=q)

    @app.post("/api/mixer/volume")
    async def set_volume(req: VolumeRequest) -> dict[str, Any]:
        try:
            snap = service.set_channel_volume(req.channel, req.volume, req.muted)
            await broadcast_json({"type": "state", "data": snap})
            return snap
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/mixer/chatmix")
    async def set_chatmix(req: ChatMixRequest) -> dict[str, Any]:
        snap = service.set_chatmix(req.balance)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/mixer/preset")
    async def select_preset(req: PresetSelectRequest) -> dict[str, Any]:
        try:
            snap = service.set_channel_preset(req.channel, req.preset_id)
            await broadcast_json({"type": "state", "data": snap})
            return snap
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/eq/preview")
    def preview_eq(req: EqPreviewRequest) -> dict[str, bool]:
        try:
            service.preview_channel_eq(req.channel, req.preset)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/mic/dsp")
    async def update_mic_dsp(updates: dict[str, Any]) -> dict[str, Any]:
        snap = service.update_mic_dsp(updates)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/mic/test")
    async def mic_test(req: MicTestRequest) -> dict[str, Any]:
        try:
            return service.mic_test(req.action, req.duration_sec)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/mic/profiles")
    async def save_mic_profile(req: SaveMicProfileRequest) -> dict[str, Any]:
        try:
            res = service.save_mic_profile(req.name, req.profile_id)
            await broadcast_json({"type": "state", "data": res["state"]})
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/mic/profiles/{profile_id}/apply")
    async def apply_mic_profile(profile_id: str) -> dict[str, Any]:
        try:
            return service.apply_mic_profile(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.patch("/api/mic/profiles/{profile_id}")
    async def rename_mic_profile(profile_id: str, req: RenameMicProfileRequest) -> dict[str, Any]:
        try:
            snap = service.rename_mic_profile(profile_id, req.name)
            await broadcast_json({"type": "state", "data": snap})
            return snap
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.delete("/api/mic/profiles/{profile_id}")
    async def delete_mic_profile(profile_id: str) -> dict[str, Any]:
        snap = service.delete_mic_profile(profile_id)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/apps/route")
    async def route_app(req: AppRouteRequest) -> dict[str, Any]:
        try:
            snap = service.assign_app_to_channel(req.exe, req.channel)
            await broadcast_json({"type": "state", "data": snap})
            return snap
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/presets/save")
    async def save_preset(req: SavePresetRequest) -> dict[str, Any]:
        res = service.save_preset(req.preset, activate=req.activate)
        await broadcast_json({"type": "state", "data": res["state"]})
        return res

    @app.post("/api/presets/import-autoeq")
    async def import_autoeq(req: ImportAutoEqRequest) -> dict[str, Any]:
        try:
            res = service.import_autoeq_preset(
                req.text,
                channel=req.channel,
                name=req.name,
                save=req.save,
                activate=req.activate,
                channels=req.channels,
            )
            if req.save and "state" in res:
                await broadcast_json({"type": "state", "data": res["state"]})
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/backup/export")
    def export_backup() -> dict[str, Any]:
        return service.export_backup()

    @app.post("/api/backup/import")
    async def import_backup(req: ImportBackupRequest) -> dict[str, Any]:
        try:
            res = service.import_backup(req.backup)
            await broadcast_json({"type": "state", "data": res["state"]})
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/presets/{preset_id}/favorite")
    async def toggle_preset_favorite(preset_id: str, req: FavoritePresetRequest) -> dict[str, Any]:
        try:
            res = service.toggle_preset_favorite(preset_id, is_favorite=req.is_favorite)
            await broadcast_json({"type": "state", "data": res["state"]})
            return res
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.patch("/api/presets/{preset_id}")
    async def rename_preset(preset_id: str, req: RenamePresetRequest) -> dict[str, Any]:
        try:
            res = service.rename_preset(preset_id, req.name)
            await broadcast_json({"type": "state", "data": res["state"]})
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/presets/{preset_id}/clone")
    async def clone_preset(preset_id: str, req: ClonePresetRequest) -> dict[str, Any]:
        try:
            res = service.clone_preset(
                preset_id,
                req.target_channel,
                name=req.name,
                activate=req.activate,
            )
            await broadcast_json({"type": "state", "data": res["state"]})
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/presets/{preset_id}/export-apo")
    def export_preset_apo(preset_id: str, channel: str = "game") -> dict[str, str]:
        return service.export_preset_apo(preset_id, channel=channel)

    @app.delete("/api/presets/{preset_id}")
    async def delete_preset(preset_id: str) -> dict[str, Any]:
        snap = service.delete_preset(preset_id)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/devices")
    async def update_devices(updates: dict[str, Any]) -> dict[str, Any]:
        snap = service.update_devices(updates)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/settings")
    async def update_settings(updates: dict[str, Any]) -> dict[str, Any]:
        snap = service.update_settings(updates)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/hotkeys")
    async def update_hotkeys(updates: dict[str, Any]) -> dict[str, Any]:
        snap = service.update_hotkeys(updates)
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/devices/refresh")
    async def refresh_devices() -> dict[str, Any]:
        service.refresh_devices()
        snap = service.get_snapshot()
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/engine/restart")
    async def restart_engine() -> dict[str, Any]:
        service.restart_engine()
        snap = service.get_snapshot()
        await broadcast_json({"type": "state", "data": snap})
        return snap

    @app.post("/api/updates/check")
    async def check_updates() -> dict[str, Any]:
        return await asyncio.to_thread(service.check_for_updates, True)

    @app.post("/api/updates/install")
    async def install_update() -> dict[str, Any]:
        try:
            return service.start_one_click_update(on_request_quit=on_request_quit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/diagnostics")
    def get_diagnostics() -> dict[str, Any]:
        return {"report": service.get_diagnostic_report(), "version": __version__}

    @app.post("/api/ui/open")
    def open_main_ui() -> dict[str, bool]:
        if on_open_main is not None:
            on_open_main()
        return {"ok": True}

    @app.post("/api/open-url")
    def open_external_url(req: OpenUrlRequest) -> dict[str, bool]:
        if (
            req.url not in ALLOWED_EXTERNAL_URLS
            and not is_allowed_release_url(req.url)
            and not is_allowed_download_url(req.url)
        ):
            raise HTTPException(status_code=400, detail="URL no permitida")
        webbrowser.open(req.url)
        return {"ok": True}

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        was_empty = len(clients) == 0
        clients.add(ws)
        if was_empty:
            service.set_telemetry_consumer("ws", True)
        try:
            await ws.send_json({"type": "state", "data": service.get_snapshot()})
            while True:
                msg = await ws.receive_json()
                action = msg.get("action")
                if action == "ping":
                    await ws.send_json({"type": "pong"})
                elif action == "refresh_sessions":
                    snap = service.get_snapshot()
                    await ws.send_json(
                        {
                            "type": "sessions",
                            "data": {
                                "sessions": snap["sessions"],
                                "app_rules": snap["app_rules"],
                            },
                        }
                    )
                elif action == "refresh_state":
                    await ws.send_json({"type": "state", "data": service.get_snapshot()})
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            clients.discard(ws)
            if not clients:
                service.set_telemetry_consumer("ws", False)

    if UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(str(UI_DIR / "index.html"))

    return app
