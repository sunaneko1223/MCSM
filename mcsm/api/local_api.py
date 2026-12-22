"""ローカルAPI(127.0.0.1限定)。GUIとの通信用。将来のWeb/Androidも同じ /api/v1 を使う。"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..core.ai import AiStore
from ..core.command import LaunchConfig
from ..core.events import (
    AiActivity,
    AiConfirm,
    BdsUpdate,
    Event,
    JobProgress,
    LogLine,
    PlayersChanged,
    PortsChanged,
    SchedulesChanged,
    ServersChanged,
    StateChanged,
    Warn,
    WebPending,
)
from ..core.manager import StartRefused
from ..core.state import ActionNotAllowed
from ..services.server_service import ServerService, ServiceError


class FirewallBody(BaseModel):
    disable: list[str] = []


class PortsBody(BaseModel):
    upnp: bool | None = None
    add: dict | None = None
    remove: int | None = None
    families: list[str] | None = None


class JavaCfgBody(BaseModel):
    auto_download: bool


class JavaDlBody(BaseModel):
    major: int


class FixJavaBody(BaseModel):
    start: bool = False


def actor(request: Request) -> str:
    """操作した人の名前。local API はトークン必須なので、このヘッダーを付けられるのは MCSM 自身(Web の入口・AI 連携)だけ。"""
    who = "".join(c for c in request.headers.get("x-mcsm-actor", "") if c.isprintable())
    return who[:32] or "PC"


class AddServer(BaseModel):
    name: str
    dir: str
    java_path: str = "java"
    jar_name: str = "server.jar"
    xms_mb: int = 1024
    xmx_mb: int = 2048
    jvm_args: list[str] = []


class CommandBody(BaseModel):
    text: str


class KillBody(BaseModel):
    confirm: bool = False


def event_to_dict(e: Event) -> dict:
    if isinstance(e, StateChanged):
        return {"type": "state", "server": e.server, "old": e.old.value, "new": e.new.value, "info": e.info}
    if isinstance(e, LogLine):
        return {"type": "log", "server": e.server, "text": e.text, "level": e.level.value}
    if isinstance(e, Warn):
        return {"type": "warn", "server": e.server, "code": e.code, "message": e.message}
    if isinstance(e, PlayersChanged):
        return {"type": "players", "server": e.server, "online": e.online}
    if isinstance(e, JobProgress):
        return {"type": "job", "job": e.job}
    if isinstance(e, ServersChanged):
        return {"type": "servers"}
    if isinstance(e, AiConfirm):
        return {"type": "ai_confirm", "id": e.id, "client": e.client, "title": e.title, "text": e.text}
    if isinstance(e, AiActivity):
        return {"type": "ai_activity", "entry": e.entry}
    if isinstance(e, SchedulesChanged):
        return {"type": "schedules", "server": e.server}
    if isinstance(e, PortsChanged):
        return {"type": "ports", "server": e.server}
    if isinstance(e, BdsUpdate):
        return {"type": "update", "server": e.server, "current": e.current, "latest": e.latest, "state": e.state, "message": e.message}
    if isinstance(e, WebPending):
        return {"type": "web_pending", "pending": e.pending}
    return {"type": "unknown"}


class PlanBody(BaseModel):
    play_style: str
    players: str


class CreateBody(BaseModel):
    name: str
    server_type: str
    version: str
    dir: str | None = None
    port: int = 25565
    xms_mb: int = 1024
    xmx_mb: int = 2048
    max_players: int = 20
    view_distance: int = 10
    java_path: str | None = None
    java_major: int | None = None
    eula: bool = False
    motd: str = ""
    whitelist: bool = False
    jvm_args: list[str] = []
    prepare: str = ""  # Spigot・CraftBukkit: build / mirror
    port_v6: int | None = None  # 統合版公式・PocketMine の IPv6 のポート


class PropsBody(BaseModel):
    changes: dict[str, str]
    fingerprint: str | None = None
    base: dict | None = None  # 読んだときの値。あれば項目ごとに競合を見る(設計 5.4)
    force: bool = False


class LaunchBody(BaseModel):
    java_path: str | None = None
    xms_mb: int | None = None
    xmx_mb: int | None = None
    jvm_args: list[str] | str | None = None
    priority: str | None = None
    auto_restart: bool | None = None
    base: dict | None = None
    force: bool = False


class InfoBody(BaseModel):
    name: str | None = None
    description: str | None = None


class IconBody(BaseModel):
    png_base64: str | None = None  # None で削除


class DeleteBody(BaseModel):
    confirm_name: str
    permanent: bool = False


class PlayerBody(BaseModel):
    action: str
    target: str
    reason: str = ""


class WorldImportBody(BaseModel):
    source: str
    name: str
    activate: bool = False


class WorldExportBody(BaseModel):
    world: str
    out_path: str


class WorldResetBody(BaseModel):
    world: str
    confirm_name: str
    seed: str | None = None


class WorldActiveBody(BaseModel):
    world: str


class WorldNewBody(BaseModel):
    world: str
    seed: str | None = None


class WorldDeleteBody(BaseModel):
    world: str
    permanent: bool = False


class BackupBody(BaseModel):
    note: str = ""


class RestoreBody(BaseModel):
    backup_id: str
    confirm_name: str


class BackupDeleteBody(BaseModel):
    permanent: bool = False


class NoteBody(BaseModel):
    note: str


class PluginToggleBody(BaseModel):
    file: str
    enabled: bool
    which: str | None = None


class PluginDeleteBody(BaseModel):
    file: str
    permanent: bool = False
    which: str | None = None


class PluginAddBody(BaseModel):
    path: str
    which: str | None = None


class TailscaleBody(BaseModel):
    funnel: bool


class TailscaleFwBody(BaseModel):
    allow: bool


class BdsUpdateBody(BaseModel):
    force: bool = False


class BdsAutoBody(BaseModel):
    auto: bool


class DiscordBody(BaseModel):
    enabled: bool | None = None
    mode: str | None = None
    token: str | None = None
    servers: dict | None = None
    roles: list | None = None
    members: list | None = None


class DiscordTokenBody(BaseModel):
    token: str


class DiscordLinkBody(BaseModel):
    code: str
    account: str


class DiscordTestBody(BaseModel):
    server: str


class WebConfigBody(BaseModel):
    enabled: bool | None = None
    port: int | None = None


class _NoExternal:
    """「インターネットから使う」に必要な部品がないとき(MCSM.bat で起動し直すと入る)。"""

    def __init__(self, why: str) -> None:
        self.msg = f"必要な部品が入っていません({why})。MCSM.bat から起動し直すと入ります"
        self.running = False

    def config(self) -> dict:
        from .web_external_cfg import default_cfg

        return default_cfg()

    def info(self) -> dict:
        return {**self.config(), "running": False, "busy": "", "error": self.msg, "unavailable": True, "ips": {}, "router": {},
                "cert": None, "cert_ok": False, "urls": [], "reached": {}, "failures": {}, "terms_url": ""}  # fmt: skip

    def set_config(self, **_kw) -> dict:
        raise ValueError(self.msg)

    def urls(self) -> list:
        return []

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def renew_now(self) -> dict:
        raise ServiceError("invalid", self.msg)

    async def check_domain(self, _d: str) -> dict:
        raise ServiceError("invalid", self.msg)

    async def set_manual(self, *_a) -> dict:
        raise ServiceError("invalid", self.msg)

    async def remove_manual(self) -> dict:
        return self.info()


class WebExternalBody(BaseModel):
    enabled: bool | None = None
    port: int | None = None
    v4: bool | None = None
    v6: bool | None = None
    domain: str | None = None
    mode: str | None = None
    agreed: bool | None = None


class WebDomainBody(BaseModel):
    domain: str


class WebCertBody(BaseModel):
    data_b64: str
    password: str = ""
    key_b64: str | None = None


class WebInviteBody(BaseModel):
    role: str = "viewer"
    servers: list[str] | str = []
    hours: int = 24


class WebDecideBody(BaseModel):
    approve: bool
    role: str | None = None
    servers: list[str] | str | None = None


class WebAccountBody(BaseModel):
    role: str
    servers: list[str] | str


class WebOwnerBody(BaseModel):
    name: str
    password: str


class WebPasswordBody(BaseModel):
    password: str


class WebBanBody(BaseModel):
    ip: bool = False


class PackToggleBody(BaseModel):
    kind: str
    folder: str
    enabled: bool


class PackDeleteBody(BaseModel):
    kind: str
    folder: str
    permanent: bool = False


class PackRequiredBody(BaseModel):
    required: bool


class InstallBody(BaseModel):
    targets: list[dict]
    which: str | None = None


class ShutdownBody(BaseModel):
    stop_servers: bool = False


class AiConfigBody(BaseModel):
    enabled: bool | None = None
    perms: dict[str, bool] = {}


class AiConfirmBody(BaseModel):
    client: str = ""
    title: str
    text: str
    timeout: float = 120.0


class AiAnswerBody(BaseModel):
    approved: bool


def create_app(
    service: ServerService,
    token: str,
    on_shutdown=None,
    stop_wait: float = 120.0,
    on_startup=None,
    ai: AiStore | None = None,
    web_host_enabled: bool = True,
) -> FastAPI:
    ai = ai or AiStore(service.registry_path.parent / "ai")
    from ..core.events import WebPending as _WP
    from ..core.webauth import AuthError, WebAuth

    webauth = WebAuth(service.registry_path.parent / "web")
    webauth.on_pending = lambda p: service.bus.publish(_WP(p))
    web_box: dict = {}  # WebHost(app ができてから作る)
    ai_waiting: dict[str, asyncio.Future] = {}  # AIの確認待ち(id → 答え)
    from ..core import scheduler as sched

    scheduler = sched.Scheduler(service, service.schedules)
    from ..core.metrics import Metrics

    metrics = Metrics(service)

    async def _bds_watch() -> None:
        """統合版公式の新しいバージョン: 起動して1分後と、そのあと30分ごと(確かめに行くのは6時間ごと)。"""
        await asyncio.sleep(60)
        while True:
            try:
                await service.bds_watch_once()
            except Exception:
                logging.getLogger("mcsm.bds").exception("アップデートの確認に失敗しました")
            await asyncio.sleep(1800)

    async def _renew_ports() -> None:
        while True:
            await asyncio.sleep(300)
            try:
                await service.renew_ports()
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # イベントループが動き出してから、前回のサーバーが残っていないか確認する(管理外の検出)
        service.detect_orphans()
        service.report_unsafe_os_shutdown()
        if on_startup:
            on_startup(asyncio.get_running_loop())
        scheduler.start()
        metrics.start()
        port_task = asyncio.get_running_loop().create_task(_renew_ports())
        bds_task = asyncio.get_running_loop().create_task(_bds_watch())
        if discord_bridge.cfg["enabled"]:
            asyncio.get_running_loop().create_task(discord_bridge.start())
        if web_host_enabled and webauth.config()["enabled"]:
            await web_box["host"].start()
            if web_box["ext"].config()["enabled"]:
                asyncio.get_running_loop().create_task(web_box["ext"].start())  # 証明書を待つと起動が遅くなるので後ろで
            if web_box["ts"].config()["funnel"]:
                asyncio.get_running_loop().create_task(web_box["ts"].start())
        yield
        await discord_bridge.stop()
        await web_box["ts"].stop()
        await web_box["ext"].stop()
        await web_box["host"].stop()
        await scheduler.stop()
        await metrics.stop()
        port_task.cancel()
        bds_task.cancel()
        await service.close_all_ports()  # 開けたままにしない

    ws_queues: set[asyncio.Queue] = set()  # 接続中のイベントの送り先(終了時に閉じるため)
    app = FastAPI(title="MCSM Core", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.metrics = metrics
    from .web_host import WebHost

    web_box["host"] = WebHost(app, token, webauth, service, service.registry_path.parent / "web" / "uploads")
    try:
        from .web_external import ExternalWeb

        web_box["ext"] = ExternalWeb(
            app, token, webauth, service, service.registry_path.parent / "web" / "uploads", service.registry_path.parent / "web"
        )
    except ImportError as e:  # 部品(cryptography)が入っていない: ほかの機能は動かす
        logging.getLogger("mcsm.web").warning("インターネットから使う機能を読み込めませんでした: %s", e)
        web_box["ext"] = _NoExternal(str(e))
    app.state.web_ext = web_box["ext"]
    from .web_tailscale import TailscaleWeb

    web_box["ts"] = TailscaleWeb(
        app, token, webauth, service, service.registry_path.parent / "web" / "uploads", service.registry_path.parent / "web"
    )
    app.state.web_ts = web_box["ts"]
    app.state.web = web_box["host"]
    app.state.webauth = webauth
    from .discord_bridge import DiscordBridge, DiscordError, check_token

    discord_bridge = DiscordBridge(service, webauth, service.registry_path.parent / "discord")
    app.state.discord = discord_bridge

    @app.exception_handler(DiscordError)
    async def _dc_err(_: Request, exc: DiscordError):
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=404 if exc.code == "not_found" else 400)

    @app.exception_handler(AuthError)
    async def _auth_err(_: Request, exc: AuthError):
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=404 if exc.code == "not_found" else 400)

    def auth(authorization: str | None = Header(default=None)) -> None:
        expected = f"Bearer {token}"
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="認証に失敗しました")

    @app.exception_handler(ServiceError)
    async def _svc(_: Request, exc: ServiceError):
        status = 404 if exc.code == "not_found" else 409 if exc.code == "conflict" else 400
        return JSONResponse({"error": exc.code, "message": exc.message, "detail": exc.detail}, status_code=status)

    @app.exception_handler(ActionNotAllowed)
    async def _na(_: Request, exc: ActionNotAllowed):
        return JSONResponse({"error": "not_allowed", "message": str(exc)}, status_code=409)

    @app.exception_handler(StartRefused)
    async def _sr(_: Request, exc: StartRefused):
        return JSONResponse(
            {"error": "start_refused", "message": str(exc), "problems": [asdict(p) for p in exc.problems]},
            status_code=422,
        )

    r = Depends(auth)

    @app.get("/api/v1/health")
    async def health():
        return {"ok": True}

    @app.get("/api/v1/servers", dependencies=[r])
    async def list_servers():
        # サーバーごとに設定ファイルを読むので、ほかの通信を止めないよう別のスレッドで
        return await asyncio.to_thread(service.list_servers)

    @app.post("/api/v1/servers", dependencies=[r])
    async def add_server(body: AddServer):
        warns = service.add_server(
            body.name,
            Path(body.dir),
            LaunchConfig(body.java_path, body.jar_name, body.xms_mb, body.xmx_mb, body.jvm_args),
        )
        return {"server": service.describe(body.name.strip()), "warnings": [asdict(w) for w in warns]}

    @app.delete("/api/v1/servers/{name}", dependencies=[r])
    async def remove_server(name: str):
        await service.remove_server(name)
        return {"ok": True}

    @app.get("/api/v1/servers/{name}", dependencies=[r])
    async def get_server(name: str):
        return await asyncio.to_thread(service.describe, name)

    @app.get("/api/v1/servers/{name}/console", dependencies=[r])
    async def console(name: str, lines: int = 500):
        return service.console_tail(name, lines)

    @app.get("/api/v1/system", dependencies=[r])
    async def system():
        return await asyncio.to_thread(service.system_usage)

    @app.post("/api/v1/servers/{name}/start", dependencies=[r])
    async def start(name: str, request: Request):
        warns = await service.start(name)
        service.note(name, f"{actor(request)} が起動しました")
        return {"warnings": [asdict(w) for w in warns]}

    @app.post("/api/v1/servers/{name}/stop", dependencies=[r])
    async def stop(name: str, request: Request):
        await service.stop(name)
        service.note(name, f"{actor(request)} が停止しました")
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/restart", dependencies=[r])
    async def restart(name: str, request: Request):
        await service.restart(name)
        service.note(name, f"{actor(request)} が再起動しました")
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/kill", dependencies=[r])
    async def kill(name: str, body: KillBody, request: Request):
        ok = await service.kill(name, body.confirm)
        if ok:
            service.note(name, f"{actor(request)} が強制終了しました")
        return {"ok": ok}

    @app.post("/api/v1/servers/{name}/command", dependencies=[r])
    async def command(name: str, body: CommandBody, request: Request):
        await service.send_command(name, body.text)
        service.note(name, f"{actor(request)} がコマンドを実行: /{' '.join(body.text.split()).lstrip('/')[:200]}")
        return {"ok": True}

    # ---- 設定・プレイヤー・削除(ステップ③) ----
    @app.get("/api/v1/servers/{name}/settings", dependencies=[r])
    async def get_settings(name: str):
        return service.get_settings(name)

    @app.post("/api/v1/servers/{name}/properties", dependencies=[r])
    async def save_props(name: str, body: PropsBody, request: Request):
        return service.save_properties(name, body.changes, body.fingerprint, body.base, body.force, actor(request))

    @app.post("/api/v1/servers/{name}/launch", dependencies=[r])
    async def save_launch(name: str, body: LaunchBody, request: Request):
        launch = body.model_dump(exclude_none=True, exclude={"base", "force"})
        service.save_launch(name, launch, body.base, body.force, actor(request))
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/info", dependencies=[r])
    async def save_info(name: str, body: InfoBody):
        new = name
        if body.description is not None:
            service.set_description(name, body.description)
        if body.name is not None and body.name.strip() != name:
            new = service.rename_server(name, body.name)
            discord_bridge.rename_server(name, new)
        return {"name": new}

    @app.post("/api/v1/servers/{name}/icon", dependencies=[r])
    async def save_icon(name: str, body: IconBody):
        import base64
        import binascii

        if body.png_base64 is None:
            service.set_icon(name, None)
        else:
            try:
                data = base64.b64decode(body.png_base64, validate=True)
            except (binascii.Error, ValueError) as e:
                raise ServiceError("invalid", "画像のデータが正しくありません") from e
            if len(data) > 1_000_000:
                raise ServiceError("invalid", "画像が大きすぎます")
            service.set_icon(name, data)
        return {"ok": True}

    @app.get("/api/v1/servers/{name}/icon", dependencies=[r])
    async def get_icon(name: str):
        import base64

        d = service.describe(name)
        p = Path(d["dir"]) / "server-icon.png"
        if not p.is_file():
            return {"png_base64": None}
        return {"png_base64": base64.b64encode(p.read_bytes()[:1_000_000]).decode()}

    @app.post("/api/v1/servers/{name}/delete", dependencies=[r])
    async def delete_server(name: str, body: DeleteBody):
        if body.confirm_name != name:
            raise ServiceError("confirm_required", "確認のため、サーバー名を正しく入力してください")
        return await service.delete_server(name, body.permanent)

    @app.get("/api/v1/servers/{name}/players", dependencies=[r])
    async def get_players(name: str):
        return service.get_players(name)

    @app.post("/api/v1/servers/{name}/players", dependencies=[r])
    async def player_action(name: str, body: PlayerBody):
        return await service.player_action(name, body.action, body.target, body.reason)

    # ---- ワールド(ステップ④) ----
    @app.get("/api/v1/servers/{name}/worlds", dependencies=[r])
    async def worlds_list(name: str):
        return await service.list_worlds(name)

    @app.post("/api/v1/servers/{name}/worlds/active", dependencies=[r])
    async def worlds_active(name: str, body: WorldActiveBody, request: Request):
        service.set_active_world(name, body.world)
        service.note(name, f"{actor(request)} がワールドを「{body.world}」に切り替えました")
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/worlds/new", dependencies=[r])
    async def worlds_new(name: str, body: WorldNewBody, request: Request):
        service.new_world(name, body.world, body.seed)
        service.note(name, f"{actor(request)} がワールドを「{body.world.strip()}」に切り替えました")
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/worlds/delete", dependencies=[r])
    async def worlds_delete(name: str, body: WorldDeleteBody):
        return await service.delete_world(name, body.world, body.permanent)

    @app.post("/api/v1/servers/{name}/worlds/import", dependencies=[r])
    async def worlds_import(name: str, body: WorldImportBody, request: Request):
        return {"job": service.import_world(name, body.source, body.name.strip(), body.activate, actor(request))}

    @app.post("/api/v1/servers/{name}/worlds/export", dependencies=[r])
    async def worlds_export(name: str, body: WorldExportBody):
        return {"job": service.export_world(name, body.world, body.out_path)}

    @app.post("/api/v1/servers/{name}/worlds/reset", dependencies=[r])
    async def worlds_reset(name: str, body: WorldResetBody):
        if body.confirm_name != name:
            raise ServiceError("confirm_required", "確認のため、サーバー名を正しく入力してください")
        return {"job": service.reset_world(name, body.world, body.seed)}

    # ---- バックアップ(ステップ④) ----
    @app.get("/api/v1/servers/{name}/backups", dependencies=[r])
    async def backups_list(name: str):
        return service.list_backups(name)

    @app.post("/api/v1/servers/{name}/backups", dependencies=[r])
    async def backups_create(name: str, body: BackupBody, request: Request):
        return {"job": service.create_backup(name, body.note, actor(request))}

    @app.post("/api/v1/servers/{name}/backups/restore", dependencies=[r])
    async def backups_restore(name: str, body: RestoreBody, request: Request):
        if body.confirm_name != name:
            raise ServiceError("confirm_required", "確認のため、サーバー名を正しく入力してください")
        return {"job": service.restore_backup(name, body.backup_id, actor(request))}

    @app.post("/api/v1/servers/{name}/backups/{backup_id}/delete", dependencies=[r])
    async def backups_delete(name: str, backup_id: str, body: BackupDeleteBody):
        return await service.delete_backup(name, backup_id, body.permanent)

    @app.post("/api/v1/servers/{name}/backups/{backup_id}/note", dependencies=[r])
    async def backups_note(name: str, backup_id: str, body: NoteBody):
        service.set_backup_note(name, backup_id, body.note)
        return {"ok": True}

    # ---- プラグイン(ステップ④) ----
    @app.get("/api/v1/servers/{name}/plugins", dependencies=[r])
    async def plugins_list(name: str, which: str = ""):
        return await service.list_plugins(name, which or None)

    @app.post("/api/v1/servers/{name}/plugins/toggle", dependencies=[r])
    async def plugins_toggle(name: str, body: PluginToggleBody):
        return {"file": service.toggle_plugin(name, body.file, body.enabled, body.which)}

    @app.post("/api/v1/servers/{name}/plugins/delete", dependencies=[r])
    async def plugins_delete(name: str, body: PluginDeleteBody):
        return await service.delete_plugin(name, body.file, body.permanent, body.which)

    @app.post("/api/v1/servers/{name}/plugins/add", dependencies=[r])
    async def plugins_add(name: str, body: PluginAddBody):
        return service.add_plugin_file(name, body.path, body.which)

    @app.get("/api/v1/servers/{name}/packs", dependencies=[r])
    async def packs_list(name: str):
        return await service.list_packs(name)

    @app.post("/api/v1/servers/{name}/packs/toggle", dependencies=[r])
    async def packs_toggle(name: str, body: PackToggleBody):
        service.toggle_pack(name, body.kind, body.folder, body.enabled)
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/packs/delete", dependencies=[r])
    async def packs_delete(name: str, body: PackDeleteBody):
        return await service.delete_pack(name, body.kind, body.folder, body.permanent)

    @app.post("/api/v1/servers/{name}/packs/add", dependencies=[r])
    async def packs_add(name: str, body: PluginAddBody):
        return await service.add_pack_file(name, body.path)

    @app.put("/api/v1/servers/{name}/packs/required", dependencies=[r])
    async def packs_required(name: str, body: PackRequiredBody):
        service.set_pack_required(name, body.required)
        return {"ok": True}

    @app.get("/api/v1/servers/{name}/market/search", dependencies=[r])
    async def market_search(name: str, source: str = "modrinth", q: str = "", sort: str = "downloads", offset: int = 0, which: str = ""):
        return await service.market_search(name, source, q, sort, offset, which or None)

    @app.get("/api/v1/servers/{name}/market/releases", dependencies=[r])
    async def market_releases(name: str, source: str, project_id: str, which: str = ""):
        return await service.market_releases(name, source, project_id, which or None)

    @app.post("/api/v1/servers/{name}/market/install", dependencies=[r])
    async def market_install(name: str, body: InstallBody):
        return {"job": service.install_plugins(name, body.targets, body.which)}

    # ---- 作成(ステップ②) ----
    @app.get("/api/v1/create/defaults", dependencies=[r])
    async def create_defaults():
        return service.defaults()

    @app.get("/api/v1/catalog/{server_type}", dependencies=[r])
    async def catalog(server_type: str, snapshots: bool = False):
        return {"versions": await service.catalog(server_type, snapshots)}

    @app.get("/api/v1/arclight/{version}/loaders", dependencies=[r])
    async def arclight_loaders(version: str):
        return {"loaders": await service.arclight_loaders(version)}

    @app.get("/api/v1/pocketmine/{version}/php", dependencies=[r])
    async def pocketmine_php(version: str):
        return {"php": await service.pocketmine_php(version)}

    @app.get("/api/v1/java", dependencies=[r])
    async def java(version: str | None = None, type: str = ""):
        return await service.java_status(version, type)

    @app.get("/api/v1/servers/{name}/ports", dependencies=[r])
    async def ports_get(name: str, fresh: bool = False):
        return await service.ports_info(name, fresh)

    @app.post("/api/v1/servers/{name}/ports", dependencies=[r])
    async def ports_set(name: str, body: PortsBody):
        return await service.set_ports_config(name, body.upnp, body.add, body.remove, body.families)

    @app.post("/api/v1/servers/{name}/ports/router", dependencies=[r])
    async def ports_router(name: str):
        return await service.check_router(name)

    @app.post("/api/v1/servers/{name}/ports/check", dependencies=[r])
    async def ports_check(name: str):
        return await service.check_external(name)

    @app.post("/api/v1/servers/{name}/ports/firewall", dependencies=[r])
    async def ports_firewall(name: str, body: FirewallBody | None = None):
        return await service.allow_firewall(name, body.disable if body else None)

    @app.post("/api/v1/servers/{name}/ports/firewall/auto", dependencies=[r])
    async def ports_firewall_auto(name: str, body: FirewallBody | None = None):
        return await service.enable_fw_auto(name, body.disable if body else None)

    @app.get("/api/v1/firewall/helper", dependencies=[r])
    async def fw_helper():
        return await asyncio.to_thread(service.helper_info)

    @app.delete("/api/v1/firewall/helper", dependencies=[r])
    async def fw_helper_remove():
        return await service.uninstall_helper()

    @app.delete("/api/v1/servers/{name}/ports/firewall", dependencies=[r])
    async def ports_firewall_remove(name: str):
        return await service.remove_firewall(name)

    @app.get("/api/v1/servers/{name}/metrics", dependencies=[r])
    async def server_metrics(name: str, range: str = "3600"):
        service._get(name)
        return metrics.query(name, range)

    @app.get("/api/v1/java/installs", dependencies=[r])
    async def java_installs():
        return await service.java_list()

    @app.get("/api/v1/java/config", dependencies=[r])
    async def java_config_get():
        return service.java_config()

    @app.put("/api/v1/java/config", dependencies=[r])
    async def java_config(body: JavaCfgBody):
        return service.set_java_config(body.auto_download)

    @app.post("/api/v1/java/download", dependencies=[r])
    async def java_download(body: JavaDlBody):
        return {"job": service.download_java(body.major)}

    @app.post("/api/v1/java/update", dependencies=[r])
    async def java_update():
        return {"job": service.update_java()}

    @app.delete("/api/v1/java/{major}", dependencies=[r])
    async def java_delete(major: int):
        service.delete_java(major)
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/fix-java", dependencies=[r])
    async def fix_java(name: str, body: FixJavaBody):
        return {"job": await service.fix_java(name, body.start)}

    @app.post("/api/v1/plan", dependencies=[r])
    async def plan(body: PlanBody):
        return service.plan(body.play_style, body.players)

    @app.post("/api/v1/servers/create", dependencies=[r])
    async def create(body: CreateBody):
        return {"job": await service.start_create(body.model_dump())}

    @app.get("/api/v1/jobs", dependencies=[r])
    async def jobs():
        return {"jobs": service.jobs()}

    @app.post("/api/v1/jobs/{job_id}/cancel", dependencies=[r])
    async def cancel_job(job_id: str):
        service.cancel_job(job_id)
        return {"ok": True}

    @app.post("/api/v1/core/shutdown", dependencies=[r])
    async def shutdown(body: ShutdownBody):
        """コアを終了する。稼働中のサーバーがあるときは、停止して終了するか明示が必要(黙って止めない)。"""
        if service.is_running_any():
            if not body.stop_servers:
                raise HTTPException(status_code=409, detail="稼働中のサーバーがあります。停止して終了するか選んでください。")
            if not await service.stop_all_and_wait(stop_wait):
                raise HTTPException(status_code=409, detail="停止に時間がかかっているため、終了を中止しました。")
        # イベントの接続を先に閉じる(閉じないと、終了時に待たされてエラーが記録される)
        for q in list(ws_queues):
            q.put_nowait(None)
        if on_shutdown:
            asyncio.get_running_loop().call_later(0.2, on_shutdown)
        return {"ok": True}

    # ================= スケジュール・自動バックアップ =================
    def _sched_view(name: str) -> dict:
        service._get(name)  # 無ければ not_found
        e = service.schedules.get(name)
        now = datetime.now()
        tasks = []
        for t in e["tasks"]:
            nxt = sched.next_run(t["time"], t["days"], now) if t["enabled"] else None
            tasks.append(
                t
                | {
                    "kind_label": sched.KINDS[t["kind"]],
                    "summary": sched.describe(t),
                    "when": f"{sched.days_text(t['days'])} {t['time']}",
                    "next_run": nxt.timestamp() if nxt else None,
                }
            )
        b = e["backup"]
        nb = sched.next_backup(b, now)
        return {"tasks": tasks, "backup": b | {"next_run": nb.timestamp() if nb else None}}

    def _sched_err(fn):
        try:
            return fn()
        except sched.ScheduleError as e:
            raise ServiceError("invalid", str(e)) from e

    def _base_force(body: dict) -> tuple[dict | None, bool]:
        """本文から base・force を取り出す(残りが保存する値)。"""
        base = body.pop("base", None)
        if base is not None and not isinstance(base, dict):
            raise ServiceError("invalid", "base が正しくありません")
        return base, body.pop("force", False) is True

    @app.get("/api/v1/servers/{name}/schedules", dependencies=[r])
    async def schedules(name: str):
        return _sched_view(name)

    @app.post("/api/v1/servers/{name}/schedules", dependencies=[r])
    async def schedule_add(name: str, body: dict):
        service._get(name)
        t = _sched_err(lambda: service.schedules.add_task(name, body))
        service.schedules_changed(name)
        return t

    @app.put("/api/v1/servers/{name}/schedules/{tid}", dependencies=[r])
    async def schedule_update(name: str, tid: str, body: dict, request: Request):
        base, force = _base_force(body)
        return _sched_err(lambda: service.update_schedule(name, tid, body, base, force, actor(request)))

    @app.delete("/api/v1/servers/{name}/schedules/{tid}", dependencies=[r])
    async def schedule_delete(name: str, tid: str):
        service._get(name)
        _sched_err(lambda: service.schedules.delete_task(name, tid))
        service.schedules_changed(name)
        return {"ok": True}

    @app.post("/api/v1/servers/{name}/schedules/{tid}/run", dependencies=[r])
    async def schedule_run(name: str, tid: str):
        """今すぐ実行(チャット通知は待たない)。"""
        service._get(name)
        t = next((x for x in service.schedules.get(name)["tasks"] if x["id"] == tid), None)
        if t is None:
            raise ServiceError("not_found", "その予定は見つかりません")
        ok, text = await scheduler.run_task(name, t, manual=True)
        return {"ok": ok, "message": text}

    @app.get("/api/v1/servers/{name}/backup-settings", dependencies=[r])
    async def backup_settings(name: str):
        return _sched_view(name)["backup"]

    @app.post("/api/v1/servers/{name}/backup-settings", dependencies=[r])
    async def backup_settings_set(name: str, body: dict, request: Request):
        base, force = _base_force(body)
        _sched_err(lambda: service.save_backup_settings(name, body, base, force, actor(request)))
        return _sched_view(name)["backup"]

    # ================= AI連携(ローカルMCP) =================
    @app.get("/api/v1/ai/config", dependencies=[r])
    async def ai_config():
        return ai.get_config()

    @app.post("/api/v1/ai/config", dependencies=[r])
    async def ai_set_config(body: AiConfigBody):
        return ai.set_config(body.enabled, body.perms)

    @app.get("/api/v1/ai/activity", dependencies=[r])
    async def ai_activity(limit: int = 500):
        return {"items": ai.activity(max(1, min(limit, 5000)))}

    @app.post("/api/v1/ai/activity", dependencies=[r])
    async def ai_add_activity(entry: dict):
        e = ai.add_activity(entry)
        service.bus.publish(AiActivity(e))
        return e

    @app.post("/api/v1/ai/confirm", dependencies=[r])
    async def ai_confirm(body: AiConfirmBody):
        """AIの消す操作の前に、MCSMの画面で「はい/いいえ」を聞く。画面が開いていなければ実行しない。"""
        if not ws_queues:
            return {"approved": False, "reason": "no_gui"}
        import secrets

        cid = secrets.token_hex(8)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        ai_waiting[cid] = fut
        service.bus.publish(AiConfirm(cid, body.client, body.title, body.text))
        try:
            ok = await asyncio.wait_for(fut, max(5.0, min(body.timeout, 600.0)))
            return {"approved": bool(ok), "reason": "answered"}
        except TimeoutError:
            return {"approved": False, "reason": "timeout"}
        finally:
            ai_waiting.pop(cid, None)

    @app.post("/api/v1/ai/confirm/{cid}", dependencies=[r])
    async def ai_answer(cid: str, body: AiAnswerBody):
        fut = ai_waiting.get(cid)
        if fut is None or fut.done():
            raise HTTPException(status_code=404, detail="この確認はもう終わっています")
        fut.set_result(body.approved)
        return {"ok": True}

    # ---- Web版(PCの画面から)----
    @app.get("/api/v1/web/config", dependencies=[r])
    async def web_config():
        return web_box["host"].info()

    @app.put("/api/v1/web/config", dependencies=[r])
    async def web_config_set(body: WebConfigBody):
        before = webauth.config()
        cfg = webauth.set_config(body.enabled, body.port)
        host = web_box["host"]
        if cfg["enabled"] and (not host.running or before["port"] != cfg["port"]):
            await host.start()
            if web_box["ext"].config()["enabled"] and not web_box["ext"].running:
                asyncio.get_running_loop().create_task(web_box["ext"].start())
            if web_box["ts"].config()["funnel"] and not web_box["ts"].running:
                asyncio.get_running_loop().create_task(web_box["ts"].start())
        elif not cfg["enabled"]:
            await web_box["ts"].stop()
            await web_box["ext"].stop()
            await host.stop()
        return host.info()

    # ---- MCSM そのもののアップデート ----
    @app.get("/api/v1/app/update", dependencies=[r])
    async def app_update(force: bool = False):
        from ..core import selfupdate

        try:
            return await asyncio.to_thread(selfupdate.info, force)
        except selfupdate.UpdateError as e:
            raise ServiceError("update", str(e)) from e

    @app.post("/api/v1/app/update/download", dependencies=[r])
    async def app_update_download():
        """インストーラーをダウンロードして確かめる。終わったら画面がコアごと終了して、インストーラーを動かす。"""
        from ..core import selfupdate
        from ..core.download import download as _dl
        from ..core.paths import app_data_dir

        lt = await asyncio.to_thread(selfupdate.latest)
        if not lt["url"]:
            raise ServiceError("update", "インストーラーが見つかりませんでした")
        if not lt["sha256"]:
            # 中身を確かめられないインストーラーは動かさない(すべてのユーザー向けに入れたときは管理者の権限で動くため)
            raise ServiceError("update", "インストーラーを確かめる情報がありません。Releases のページから入れてください")
        dest = app_data_dir() / "update" / f"MCSM-Setup-{lt['version']}.exe"
        dest.parent.mkdir(parents=True, exist_ok=True)
        job = service._new_job("", f"MCSM {lt['version']} をダウンロードします")

        async def work():
            await asyncio.to_thread(
                _dl,
                lt["url"],
                dest,
                sha256=lt["sha256"],
                progress=service._progress_cb(job, "ダウンロード", 0, 95),
                cancel=job.cancel,
                retries=2,
            )
            await asyncio.to_thread(selfupdate.check_file, dest, lt["size"], lt["sha256"])
            service._report(job, "ダウンロードしました", 100)
            log = app_data_dir() / "logs" / "update-install.log"
            job.result = {"path": str(dest), "command": selfupdate.installer_command(dest, log), "sha256": lt["sha256"], "size": lt["size"]}

        return {"job": service._start_job(job, work())}

    # ---- 統合版公式のアップデート ----
    @app.get("/api/v1/servers/{name}/bds-update", dependencies=[r])
    async def bds_update_info(name: str, force: bool = False):
        return await service.bds_update_info(name, force)

    @app.post("/api/v1/servers/{name}/bds-update", dependencies=[r])
    async def bds_update(name: str, body: BdsUpdateBody):
        return {"job": await service.bds_update(name, body.force)}

    @app.put("/api/v1/servers/{name}/bds-update/auto", dependencies=[r])
    async def bds_update_auto(name: str, body: BdsAutoBody):
        service.set_bds_auto_update(name, body.auto)
        return await service.bds_update_info(name)

    # ---- Tailscale ----
    @app.get("/api/v1/web/tailscale", dependencies=[r])
    async def web_tailscale():
        from ..core import firewall as fw
        from ..core import tailscale as ts

        d = await web_box["ts"].info()
        name, exe, ports = _web_fw_args()
        st = await asyncio.to_thread(fw.status, "Web版 Tailscale", exe, ports)
        return {**d, "fw_supported": st.get("supported"), "allowed": st.get("state") == "mine", "remote": ts.REMOTE}

    @app.put("/api/v1/web/tailscale", dependencies=[r])
    async def web_tailscale_set(body: TailscaleBody):
        await web_box["ts"].set_funnel(body.funnel)
        return await web_tailscale()

    @app.post("/api/v1/web/tailscale/firewall", dependencies=[r])
    async def web_tailscale_fw(body: TailscaleFwBody):
        from ..core import firewall as fw
        from ..core import tailscale as ts

        _n, exe, ports = _web_fw_args()
        try:
            if body.allow:
                await asyncio.to_thread(fw.allow, "Web版 Tailscale", exe, ports, [], ts.REMOTE)
            else:
                await asyncio.to_thread(fw.remove, "Web版 Tailscale")
        except fw.FirewallError as e:
            raise ServiceError("firewall", str(e)) from e
        return await web_tailscale()

    @app.get("/api/v1/servers/{name}/tailscale", dependencies=[r])
    async def server_tailscale(name: str):
        return await service.tailscale_info(name)

    @app.post("/api/v1/servers/{name}/tailscale", dependencies=[r])
    async def server_tailscale_set(name: str, body: TailscaleFwBody):
        return await service.tailscale_allow(name, body.allow)

    # ---- Discord 連携 ----
    @app.get("/api/v1/discord", dependencies=[r])
    async def discord_info():
        return discord_bridge.info()

    @app.put("/api/v1/discord", dependencies=[r])
    async def discord_set(body: DiscordBody):
        before = (discord_bridge.cfg["enabled"], discord_bridge.cfg["mode"], discord_bridge.cfg["token"])
        if body.token:  # 新しいトークン: 先に確かめて、招待リンクのための ID を覚える
            me = await check_token(body.token)
            discord_bridge.set_config(token=body.token, app_id=me["id"])
        elif body.token == "":
            discord_bridge.set_config(token="")
        discord_bridge.set_config(enabled=body.enabled, mode=body.mode, servers=body.servers, roles=body.roles, members=body.members)
        after = (discord_bridge.cfg["enabled"], discord_bridge.cfg["mode"], discord_bridge.cfg["token"])
        if after != before:
            if after[0]:
                await discord_bridge.start()
            else:
                await discord_bridge.stop()
        return discord_bridge.info()

    @app.post("/api/v1/discord/check", dependencies=[r])
    async def discord_check(body: DiscordTokenBody):
        return await check_token(body.token)

    @app.get("/api/v1/discord/guild-members", dependencies=[r])
    async def discord_guild_members():
        return await discord_bridge.guild_members()

    @app.get("/api/v1/discord/catalog", dependencies=[r])
    async def discord_catalog():
        return discord_bridge.catalog()

    @app.post("/api/v1/discord/links", dependencies=[r])
    async def discord_link(body: DiscordLinkBody):
        return discord_bridge.link(body.code, body.account, confirm=True)  # PC の画面で選んだものなので確認は済んでいる

    @app.delete("/api/v1/discord/links/{discord_id}", dependencies=[r])
    async def discord_unlink(discord_id: str):
        discord_bridge.unlink(discord_id)
        return discord_bridge.info()

    @app.post("/api/v1/discord/test", dependencies=[r])
    async def discord_test(body: DiscordTestBody):
        if not discord_bridge.running:
            raise DiscordError("off", "Discord 連携が動いていません")
        discord_bridge.notify(body.server, "test", "MCSM からのテスト通知です", f"{body.server} の通知はこのチャンネルに届きます")
        return {"ok": True}

    # ---- Web版をインターネットから(HTTPS)----
    @app.get("/api/v1/web/external", dependencies=[r])
    async def web_external():
        return web_box["ext"].info()

    @app.put("/api/v1/web/external", dependencies=[r])
    async def web_external_set(body: WebExternalBody):
        ext = web_box["ext"]
        before = ext.config()
        try:
            cfg = ext.set_config(**body.model_dump())
        except ValueError as e:
            raise ServiceError("invalid", str(e)) from e
        if cfg["enabled"] and not cfg["agreed"] and cfg["mode"] == "auto":
            ext.set_config(enabled=False)
            raise ServiceError("invalid", "Let's Encrypt の利用規約に同意すると使えます")
        changed = {k for k in cfg if cfg[k] != before[k]} - {"agreed"}
        if changed and (cfg["enabled"] or before["enabled"]):
            if not webauth.config()["enabled"] and cfg["enabled"]:
                ext.set_config(enabled=False)
                raise ServiceError("invalid", "先に「Web版を使う」をオンにしてください")
            asyncio.get_running_loop().create_task(ext.start())  # 時間がかかる(証明書)ので後ろで。画面は busy を見る
            await asyncio.sleep(0.05)
        return ext.info()

    @app.post("/api/v1/web/external/renew", dependencies=[r])
    async def web_external_renew():
        ext = web_box["ext"]
        if not ext.config()["enabled"]:
            raise ServiceError("invalid", "インターネットから使うがオフです")
        asyncio.get_running_loop().create_task(ext.renew_now())
        await asyncio.sleep(0.05)
        return ext.info()

    @app.post("/api/v1/web/external/domain", dependencies=[r])
    async def web_external_domain(body: WebDomainBody):
        return await web_box["ext"].check_domain(body.domain)

    @app.post("/api/v1/web/external/cert", dependencies=[r])
    async def web_external_cert(body: WebCertBody):
        import base64 as _b64

        from ..core import acme as _acme

        try:
            data = _b64.b64decode(body.data_b64)
            key = _b64.b64decode(body.key_b64) if body.key_b64 else None
            cert, keypem = _acme.load_upload(data, body.password, key)
        except (ValueError, _acme.AcmeError) as e:
            raise ServiceError("invalid", str(e)) from e
        return await web_box["ext"].set_manual(cert, keypem)

    @app.delete("/api/v1/web/external/cert", dependencies=[r])
    async def web_external_cert_remove():
        return await web_box["ext"].remove_manual()

    # Web版の入口を Windows ファイアウォールで通す(同じ LAN の中からだけ)。動かしているのはコアの Python
    def _web_fw_args(internet: bool = False) -> tuple:
        import sys as _sys

        try:  # Windows の venv の python.exe は本物の Python を別に起動する → 実際に待ち受けているプロセスの exe を使う
            import psutil

            exe = psutil.Process().exe()
        except Exception:
            exe = _sys.executable
        if internet:  # インターネット用: 外向けのポート(+証明書を取るときの 80)。相手は限らない
            c = web_box["ext"].config()
            return ("Web版(インターネット)", exe, [{"port": c["port"], "proto": "TCP"}])  # 80 番は別のルール(下の httpsys)
        return ("Web版", exe, [{"port": webauth.config()["port"], "proto": "TCP"}])

    @app.get("/api/v1/web/firewall", dependencies=[r])
    async def web_firewall(internet: bool = False):
        from ..core import firewall as fw

        st = await asyncio.to_thread(fw.status, *_web_fw_args(internet))
        return await _with_httpsys(st, internet)

    async def _with_httpsys(st: dict, internet: bool) -> dict:
        """インターネット用(自動の証明書): 80 番を HTTP.sys と共有する準備(予約・80 番のルール)もできているか。"""
        if not internet or not st.get("supported") or web_box["ext"].config()["mode"] != "auto":
            return st
        from ..core import httpsys
        from .web_external_cfg import challenge_port

        hs = await asyncio.to_thread(httpsys.status, challenge_port())
        st = {**st, **hs, "ports": f"{st.get('ports', '')}、{challenge_port()}/TCP(証明書)"}
        if st.get("state") == "mine" and not (hs["urlacl"] and hs["rule80"]):
            st["state"] = "stale"
            st["need_setup"] = True
        return st

    @app.post("/api/v1/web/firewall", dependencies=[r])
    async def web_firewall_allow(internet: bool = False):
        from ..core import firewall as fw

        args = _web_fw_args(internet)
        st = await asyncio.to_thread(fw.status, *args)
        ids = [b["id"] for b in st.get("block", [])]  # 「アクセスを許可しますか?」で断ったときのブロック(許可より強い)は無効に
        extra = None
        if internet and web_box["ext"].config()["mode"] == "auto":
            from ..core import httpsys
            from .web_external_cfg import challenge_port

            extra = httpsys.setup_lines(challenge_port())  # 80 番(証明書)を IIS などと共有する準備も同じ確認で
        try:
            await asyncio.to_thread(fw.allow, *args, ids, "" if internet else "LocalSubnet", extra)
        except fw.FirewallError as e:
            raise ServiceError("firewall", str(e)) from e
        return await _with_httpsys(await asyncio.to_thread(fw.status, *args), internet)

    @app.get("/api/v1/web/overview", dependencies=[r])
    async def web_overview():
        return webauth.overview()

    @app.post("/api/v1/web/invites", dependencies=[r])
    async def web_invite(body: WebInviteBody | None = None):
        b = body or WebInviteBody()
        tok = webauth.create_invite(b.role, b.servers, b.hours)
        ext = web_box["ext"].urls()  # インターネットから使えるなら、そのアドレスを先に(QR はいちばん上)
        tsu = web_box["ts"].urls()
        ext = [*ext, *([tsu["funnel"]] if tsu["funnel"] else [])]
        lan = web_box["host"].info()["addresses"]
        return {"token": tok, "urls": [f"{a}/invite/{tok}" for a in [*ext, *lan]], "internet": len(ext)}

    @app.post("/api/v1/web/pending/{pid}", dependencies=[r])
    async def web_decide(pid: str, body: WebDecideBody):
        webauth.decide(pid, body.approve, body.role, body.servers)
        return {"ok": True}

    @app.put("/api/v1/web/accounts/{aid}", dependencies=[r])
    async def web_account(aid: str, body: WebAccountBody):
        webauth.update_account(aid, body.role, body.servers)
        return {"ok": True}

    @app.delete("/api/v1/web/accounts/{aid}", dependencies=[r])
    async def web_account_delete(aid: str):
        webauth.delete_account(aid)
        return {"ok": True}

    # オーナーの操作は PC からだけ(web_api の RULES には入れない)
    @app.post("/api/v1/web/owner", dependencies=[r])
    async def web_owner_create(body: WebOwnerBody):
        return {"ok": True, "account": webauth.create_owner(body.name, body.password)}

    @app.post("/api/v1/web/owner/{aid}", dependencies=[r])
    async def web_owner_make(aid: str):
        webauth.make_owner(aid)
        return {"ok": True}

    @app.put("/api/v1/web/accounts/{aid}/password", dependencies=[r])
    async def web_account_password(aid: str, body: WebPasswordBody):
        webauth.set_password(aid, body.password)
        return {"ok": True}

    @app.post("/api/v1/web/accounts/{aid}/ban", dependencies=[r])
    async def web_ban(aid: str, body: WebBanBody):
        ids = discord_bridge.discord_ids_of(aid)
        home = [v for k, v in getattr(web_box["ext"], "ips", {}).items() if k in ("v4", "v6") and v]
        ban = webauth.ban_account(aid, body.ip, ids, keep_ips=home)
        discord_bridge.forget_users(ids)
        return {"ok": True, "ban": ban}

    @app.delete("/api/v1/web/bans/{bid}", dependencies=[r])
    async def web_unban(bid: str):
        webauth.unban(bid)
        return {"ok": True}

    @app.delete("/api/v1/web/devices/{did}", dependencies=[r])
    async def web_device_delete(did: str):
        webauth.delete_device(did)
        return {"ok": True}

    @app.websocket("/api/v1/events")
    async def events(ws: WebSocket):
        # WebSocketはヘッダを付けにくいクライアントもあるため、最初のメッセージでトークンを受け取る
        await ws.accept()
        try:
            first = json.loads(await asyncio.wait_for(ws.receive_text(), 5))
        except Exception:
            await ws.close(code=4401)
            return
        if not hmac.compare_digest(str(first.get("token", "")), token):
            await ws.close(code=4401)
            return
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict | None] = asyncio.Queue(maxsize=10000)  # None = コアの終了

        def on_event(e: Event) -> None:
            try:
                loop.call_soon_threadsafe(_put, event_to_dict(e))
            except RuntimeError:
                pass

        def _put(d: dict) -> None:
            if q.full():
                try:
                    q.get_nowait()  # 遅いクライアントのために古いものを捨てる
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(d)

        unsub = service.bus.subscribe(on_event)
        ws_queues.add(q)
        try:
            await ws.send_json({"type": "hello", "servers": service.list_servers()})
            while True:
                d = await q.get()
                if d is None:
                    await ws.close(code=1001)  # コアの終了
                    break
                await ws.send_json(d)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            ws_queues.discard(q)
            unsub()

    return app
