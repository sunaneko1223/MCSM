"""Web版の入口。PC の中だけで使う API(local_api)の前に立って、ログインと権限を確かめてから中に流す。

- 画面(HTML・JS)は mcsm/web/ から出す
- /web/api/auth/... ログイン・アカウント作成・許可待ち
- /web/api/v1/...  中の API と同じ道。役割(管理者・オペレーター・見るだけ)とサーバーごとの許可で絞る
  決まりにない道は通さない(PC の中でしかできないこと: AI連携・ファイルの場所を指定する操作・管理者権限の要る操作など)
- /web/api/events  変化のお知らせ(WebSocket)。見られるサーバーの分だけ
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import re
import secrets
import shutil
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response

from ..core.webauth import AuthError, WebAuth, can_see

COOKIE = "mcsm_dev"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_UPLOAD = 200 * 1024 * 1024

# 役割ごとにできること
VIEW, OPERATE, ADMIN, DENY = "view", "operate", "admin", "deny"
LEVEL = {"viewer": 0, "operator": 1, "admin": 2}
NEED = {VIEW: 0, OPERATE: 1, ADMIN: 2}
S = r"/servers/(?P<server>[^/]+)"
RULES: list[tuple[str, str, str]] = [
    # ---- 見る ----
    ("GET", r"/servers", VIEW),
    ("GET", S, VIEW),
    ("GET", S + r"/(console|players|metrics|worlds|backups|backup-settings|schedules|plugins|packs|ports|settings|icon)", VIEW),
    ("GET", S + r"/market/(search|releases)", VIEW),
    ("GET", r"/jobs", VIEW),
    ("GET", S + r"/bds-update", VIEW),
    # ---- 動かす(オペレーター)----
    ("POST", S + r"/(start|stop|restart|command)", OPERATE),
    ("POST", S + r"/players", OPERATE),
    ("POST", S + r"/backups", OPERATE),
    ("POST", S + r"/schedules/[^/]+/run", OPERATE),
    # ---- 変える・消す・作る(管理者)----
    ("POST", S + r"/(kill|properties|launch|info|delete|fix-java)", ADMIN),
    ("POST", S + r"/backups/restore", ADMIN),
    ("POST", S + r"/backups/[^/]+/(delete|note)", ADMIN),
    ("POST", S + r"/backup-settings", ADMIN),
    ("POST", S + r"/bds-update", ADMIN),
    ("PUT", S + r"/bds-update/auto", ADMIN),
    ("POST", S + r"/schedules", ADMIN),
    ("PUT", S + r"/schedules/[^/]+", ADMIN),
    ("DELETE", S + r"/schedules/[^/]+", ADMIN),
    ("POST", S + r"/worlds/(active|new|reset|delete)", ADMIN),
    ("POST", S + r"/plugins/(toggle|delete)", ADMIN),
    ("POST", S + r"/packs/(toggle|delete)", ADMIN),
    ("PUT", S + r"/packs/required", ADMIN),
    ("POST", S + r"/market/install", ADMIN),
    ("POST", S + r"/ports", ADMIN),
    ("POST", S + r"/ports/(check|router)", ADMIN),
    ("GET", r"/catalog/[^/]+", ADMIN),
    ("GET", r"/create/defaults", ADMIN),
    ("GET", r"/java", ADMIN),
    ("GET", r"/java/installs", ADMIN),
    ("GET", r"/java/config", ADMIN),
    ("POST", r"/java/download", ADMIN),
    ("GET", r"/arclight/[^/]+/loaders", ADMIN),
    ("GET", r"/pocketmine/[^/]+/php", ADMIN),
    ("POST", r"/servers/create", ADMIN),
    ("POST", r"/jobs/[^/]+/cancel", ADMIN),
    # Web版のアカウント・端末の管理(スマホのアプリの「API & Remote」から。管理者だけ)
    ("GET", r"/web/overview", ADMIN),
    ("POST", r"/web/invites", ADMIN),
    ("POST", r"/web/pending/[^/]+", ADMIN),
    ("PUT", r"/web/accounts/[^/]+", ADMIN),
    ("DELETE", r"/web/accounts/[^/]+", ADMIN),
    ("DELETE", r"/web/devices/[^/]+", ADMIN),
    # ここにないもの(AI連携・コアの終了・ファイアウォール(PCで管理者の確認が出る)・
    # PCのファイルの場所を指定する操作(取り込み・書き出し・ファイルから追加)など)は通さない
]
_RULES = [(m, re.compile(f"^{p}$"), need) for m, p, need in RULES]


def rule_for(method: str, path: str) -> tuple[str, str | None]:
    """(必要な役割, サーバー名)。決まりにない道は DENY。"""
    for m, rx, need in _RULES:
        if m == method:
            mt = rx.match(path)
            if mt:
                return need, (mt.groupdict().get("server") if "server" in mt.groupdict() else None)
    return DENY, None


from ..core.tailscale import in_tailnet  # noqa: E402


def client_ip(req_or_ws) -> str:
    host = req_or_ws.client.host if req_or_ws.client else ""
    # 次の段階(Cloudflare Tunnel)用: PC の中から来たときだけ、本当の相手のアドレスを信じる
    cf = req_or_ws.headers.get("cf-connecting-ip")
    if cf and host in ("127.0.0.1", "::1"):
        return cf
    xff = req_or_ws.headers.get("x-forwarded-for")  # Tailscale Funnel(127.0.0.1 の専用の入口に渡される)
    if xff and host in ("127.0.0.1", "::1"):
        return xff.split(",")[0].strip()
    return host


def is_lan(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback or a.is_link_local or in_tailnet(ip)  # Tailscale の中も家の中と同じ
    except ValueError:
        return False


def create_web_app(local_app, token: str, auth: WebAuth, service, upload_dir: Path, remote: bool = False) -> FastAPI:
    """remote=True: インターネット用の入口(HTTPS)。招待・アカウント作成を家の外からも受け付ける。"""
    app = FastAPI(title="MCSM Web", docs_url=None, redoc_url=None, openapi_url=None)
    inner = httpx.AsyncClient(transport=httpx.ASGITransport(app=local_app), base_url="http://core", timeout=120)
    H = {"Authorization": f"Bearer {token}"}

    def err(code: str, message: str, status: int = 400) -> JSONResponse:
        return JSONResponse({"error": code, "message": message}, status_code=status)

    def set_cookie(resp: Response, req: Request, value: str) -> None:
        secure = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"
        resp.set_cookie(COOKIE, value, max_age=400 * 24 * 3600, httponly=True, samesite="strict", secure=secure, path="/")

    def user(req) -> dict | None:
        return auth.session(req.cookies.get(COOKIE), client_ip(req))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # 別のサイトからの書き込み(CSRF)を防ぐ: 書き込みには MCSM の画面だけが付ける印が要る
        if request.url.path.startswith("/web/api/") and request.method not in ("GET", "HEAD") and request.headers.get("x-mcsm") != "1":
            return err("csrf", "この操作は MCSM の画面からだけできます", 403)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if remote:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' ws: wss:; frame-ancestors 'none'"
        )
        return resp

    # ---------- 画面 ----------
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/")
    async def root():
        return index()

    @app.get("/invite/{tok}")
    async def invite_page(tok: str):
        return index()

    @app.get("/static/{name}")
    async def static(name: str):
        if not re.fullmatch(r"[a-z0-9_\-]+\.(js|css|svg|png)", name):
            return err("not_found", "見つかりません", 404)
        p = WEB_DIR / name
        if not p.is_file():
            return err("not_found", "見つかりません", 404)
        return FileResponse(p, headers={"Cache-Control": "no-cache"})

    # ---------- ログイン ----------
    @app.get("/web/api/auth/invite/{tok}")
    async def invite_check(tok: str, request: Request):
        if not remote and not is_lan(client_ip(request)):
            return err("lan_only", "招待リンクは、PC と同じ Wi-Fi の中からだけ開けます", 403)
        return {"ok": auth.invite_ok(tok), "pc": service.pc_name() if hasattr(service, "pc_name") else ""}

    async def body(request: Request) -> dict:
        try:
            d = await request.json()
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    @app.post("/web/api/auth/signup")
    async def signup(request: Request):
        ip = client_ip(request)
        if not remote and not is_lan(ip):
            return err("lan_only", "アカウントは、PC と同じ Wi-Fi の中からだけ作れます", 403)
        d = await body(request)
        try:
            tok, p = auth.signup(
                str(d.get("invite", "")), str(d.get("name", "")), str(d.get("password", "")), request.headers.get("user-agent", ""), ip
            )
        except AuthError as e:
            return err(e.code, e.message)
        resp = JSONResponse({"state": "pending", "code": p["code"], "kind": p["kind"], "expires": p["expires"]})
        set_cookie(resp, request, tok)
        return resp

    @app.post("/web/api/auth/login")
    async def login(request: Request):
        d = await body(request)
        try:
            tok, p = auth.login(
                str(d.get("name", "")),
                str(d.get("password", "")),
                request.cookies.get(COOKIE),
                request.headers.get("user-agent", ""),
                client_ip(request),
            )
        except AuthError as e:
            return err(e.code, e.message, 429 if e.code == "locked" else 400)
        resp = JSONResponse(auth.status(tok))
        set_cookie(resp, request, tok)
        return resp

    @app.get("/web/api/auth/status")
    async def status(request: Request):
        st = auth.status(request.cookies.get(COOKIE))
        if st["state"] == "ok":
            st["pc"] = service.pc_name() if hasattr(service, "pc_name") else ""
            st["api"] = 1  # スマホのアプリが、PC の MCSM の新しさを見るため
            # PC につなげるアドレス(インターネット用を先に)。アプリが覚えて、つながる方を使う
            addrs: list[str] = []
            with contextlib.suppress(Exception):
                addrs += list(local_app.state.web_ext.urls())
            with contextlib.suppress(Exception):
                u = local_app.state.web_ts.urls()
                addrs += [x for x in (u["funnel"],) if x]
            with contextlib.suppress(Exception):
                addrs += list(local_app.state.web.info()["addresses"])
            with contextlib.suppress(Exception):
                u = local_app.state.web_ts.urls()
                addrs += [x for x in (u["tailnet"],) if x]
            st["addresses"] = addrs
        return st

    @app.post("/web/api/auth/logout")
    async def logout(request: Request):
        auth.logout(request.cookies.get(COOKIE))
        return {"ok": True}

    # ---------- 中の API へ ----------
    async def forward(method: str, path: str, request: Request, content: bytes | None = None, account: dict | None = None) -> Response:
        r = await inner.request(
            method,
            "/api/v1" + path,
            params=list(request.query_params.multi_items()),
            content=content,
            headers=H | {"Content-Type": "application/json"},
        )
        data = r.content
        if account is not None and r.status_code == 200 and method == "GET":
            # 一覧は見られるサーバーだけに絞る
            hide = ("dir", "java_path", "pid") if account["role"] != "admin" else ()  # PC の中の場所は管理者だけ

            def clean(s: dict) -> dict:
                return {k: v for k, v in s.items() if k not in hide}

            if path == "/servers":
                items = [clean(s) for s in r.json() if can_see(account, s["name"])]
                data = json.dumps(items, ensure_ascii=False).encode()
            elif re.fullmatch(r"/servers/[^/]+", path):
                data = json.dumps(clean(r.json()), ensure_ascii=False).encode()
            elif path == "/jobs":
                d = r.json()
                d["jobs"] = [j for j in d.get("jobs", []) if can_see(account, str(j.get("name", "")))]
                data = json.dumps(d, ensure_ascii=False).encode()
        return Response(data, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    def check(account: dict, method: str, path: str) -> JSONResponse | None:
        need, server = rule_for(method, path)
        if need == DENY:
            return err("pc_only", "この操作は PC の MCSM からだけできます", 403)
        if LEVEL[account["role"]] < NEED[need]:
            return err("forbidden", "この操作をする権限がありません", 403)
        if server is not None:
            from urllib.parse import unquote

            if not can_see(account, unquote(server)):
                return err("not_found", "サーバーが見つかりません", 404)
        return None

    async def _installs() -> set[str]:
        r = await inner.get("/api/v1/java/installs", headers=H)
        try:
            return {str(j.get("path")) for j in r.json().get("installs", [])}
        except ValueError:
            return set()

    @app.api_route("/web/api/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def api(path: str, request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        acc = u["account"]
        path = "/" + path
        bad = check(acc, request.method, path)
        if bad is not None:
            return bad
        content = await request.body() if request.method != "GET" else None
        # PC の中の好きなプログラムを動かせないように、Java の場所は MCSM が見つけたものだけ
        if content and (path.endswith("/launch") or path == "/servers/create"):
            try:
                d = json.loads(content)
            except ValueError:
                return err("invalid", "内容が正しくありません")
            jp = d.get("java_path") or (d.get("launch") or {}).get("java_path")
            if jp and jp not in await _installs():
                return err("invalid", "Java は、見つかった一覧から選んでください")
            if path == "/servers/create":
                d.pop("dir", None)  # 置き場所は決まった場所だけ
                d.pop("servers_root", None)
                content = json.dumps(d).encode()
        return await forward(request.method, path, request, content, acc)

    # ---------- ファイルを送る(プラグイン・アドオン)----------
    @app.post("/web/api/upload/{server}/{kind}")
    async def upload(server: str, kind: str, request: Request, filename: str = "", which: str = ""):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        acc = u["account"]
        if kind not in ("plugin", "pack"):
            return err("invalid", "送れないものです")
        target = f"/servers/{server}/{'plugins' if kind == 'plugin' else 'packs'}/toggle"
        bad = check(acc, "POST", target)  # 有効/無効と同じ権限(管理者)
        if bad is not None:
            return bad
        name = Path(filename).name
        if not re.fullmatch(r"[^\\/:*?\"<>|\x00-\x1f]{1,150}\.(jar|phar|mcpack|mcaddon|zip)", name):
            return err("invalid", "ファイル名が正しくありません")
        folder = upload_dir / secrets.token_hex(8)
        folder.mkdir(parents=True)
        dest = folder / name
        size = 0
        try:
            with open(dest, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        return err("too_big", "ファイルが大きすぎます(200MBまで)")
                    f.write(chunk)
            r = await inner.post(
                f"/api/v1/servers/{server}/{'plugins' if kind == 'plugin' else 'packs'}/add",
                json={"path": str(dest), **({"which": "mods"} if which == "mods" and kind == "plugin" else {})},
                headers=H,
            )
            return Response(r.content, status_code=r.status_code, media_type="application/json")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # ---------- お知らせ ----------
    @app.websocket("/web/api/events")
    async def events(ws: WebSocket):
        u = auth.session(ws.cookies.get(COOKIE), client_ip(ws))
        if u is None:
            await ws.close(code=4401)
            return
        acc_id = u["account"]["id"]
        await ws.accept()
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=5000)
        from .local_api import event_to_dict

        def on_event(e) -> None:
            try:
                d = event_to_dict(e)
            except Exception:
                return
            loop.call_soon_threadsafe(_put, d)

        def _put(d: dict) -> None:
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(d)

        unsub = service.bus.subscribe(on_event)
        try:
            while True:
                d = await q.get()
                # 権限は毎回見直す(PC で外された・役割が変わったら、すぐ止める)
                s = auth.session(ws.cookies.get(COOKIE))
                if s is None or s["account"]["id"] != acc_id:
                    await ws.close(code=4401)
                    break
                acc = s["account"]
                t = d.get("type")
                if t in ("state", "log", "warn", "players", "schedules", "ports"):
                    if not can_see(acc, d.get("server", "")):
                        continue
                elif t == "job":
                    if not can_see(acc, str((d.get("job") or {}).get("name", ""))):
                        continue
                elif t in ("web_pending", "ai_confirm"):
                    if acc.get("role") != "admin":
                        continue  # 新しい端末・AIの確認は管理者だけに(知らせるだけ。AIの確認の返事は PC で)
                elif t != "servers":
                    continue  # AI連携の記録などは送らない
                await ws.send_json(d)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            unsub()

    app.state.inner = inner
    return app
