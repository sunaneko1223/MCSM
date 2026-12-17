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
HW_HEADER = "x-mcsm-device"  # アプリの端末の印(BAN 用。PC ごとに違う値)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_UPLOAD = 200 * 1024 * 1024
MAX_WORLD_UPLOAD = 2 * 1024 * 1024 * 1024  # ワールドは大きいので別の上限
MAX_AUTH_BODY = 8 * 1024  # ログイン・アカウント作成の内容(ログインしていない人から来るので小さく)
MAX_API_BODY = 1024 * 1024  # 中の API へ渡す内容
EXPORT_TTL = 3600  # 書き出した zip をダウンロードできる時間(秒)

# 役割ごとにできること
VIEW, OPERATE, ADMIN, OWNER, DENY = "view", "operate", "admin", "owner", "deny"
LEVEL = {"viewer": 0, "operator": 1, "admin": 2}
NEED = {VIEW: 0, OPERATE: 1, ADMIN: 2, OWNER: 2}  # オーナーは管理者でもある(下の check で更にオーナーかを見る)
S = r"/servers/(?P<server>[^/]+)"
RULES: list[tuple[str, str, str]] = [
    # ---- 見る ----
    ("GET", r"/servers", VIEW),
    ("GET", S, VIEW),
    ("GET", S + r"/(console|players|metrics|worlds|backups|backup-settings|schedules|plugins|packs|ports|settings|icon)", VIEW),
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
    ("GET", S + r"/market/(search|releases)", ADMIN),  # 入れられるのは管理者だけなので、探すのも管理者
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
    ("POST", S + r"/icon", ADMIN),
    ("GET", r"/system", ADMIN),
    ("POST", r"/plan", ADMIN),
    # Web版のアカウント・端末の管理(オーナーだけ)
    ("GET", r"/web/overview", OWNER),
    ("POST", r"/web/invites", OWNER),
    ("POST", r"/web/pending/[^/]+", OWNER),
    ("PUT", r"/web/accounts/[^/]+", OWNER),
    ("DELETE", r"/web/accounts/[^/]+", OWNER),
    ("DELETE", r"/web/devices/[^/]+", OWNER),
    ("POST", r"/web/accounts/[^/]+/ban", OWNER),
    ("DELETE", r"/web/bans/[^/]+", OWNER),
    ("PUT", r"/web/accounts/[^/]+/password", OWNER),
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
    # Tailscale Funnel の X-Forwarded-For は uvicorn が読み替える(127.0.0.1 から来たときだけ、右端の値)。
    # ここでヘッダーを読み直すと、相手が書いた値を信じてしまうので、uvicorn が決めた相手だけを使う
    return req_or_ws.client.host if req_or_ws.client else ""


# Web から渡せる JVM 引数。-javaagent や -XX:OnError などで PC の中のプログラムを動かせないよう、
# よく使うチューニングだけを通す(値にパスは書けない)。
_JVM_XX = re.compile(r"^-XX:[+-]?[A-Za-z][A-Za-z0-9]*(=[\w.%+-]*)?$")
_JVM_X = re.compile(r"^-X(ss|mn)\d+[kKmMgG]?$")
_JVM_D = re.compile(
    r"^-D(file\.encoding|terminal\.[\w.]+|paper\.[\w.]+|Paper\.[\w.]+|using\.aikars\.flags|aikars\.new\.flags|"
    r"com\.mojang\.eula\.agree|IReallyKnowWhatIAmDoingISwear|disable\.watchdog|log4j2\.formatMsgNoLookups)(=[\w.%+:/-]*)?$"
)
_JVM_XX_DENY = re.compile(r"^-XX:[+-]?(OnError|OnOutOfMemoryError|Flags|VMOptionsFile|\w*(File|Path|Dir|Directory|Log))\b")


def web_jvm_args_ok(raw) -> bool:
    args = raw.split() if isinstance(raw, str) else [str(a) for a in (raw or [])]
    for a in args:
        if _JVM_XX_DENY.match(a):
            return False
        if not (_JVM_XX.match(a) or _JVM_X.match(a) or _JVM_D.match(a)):
            return False
    return True


def java_paths(listing: dict) -> set[str]:
    """/java/installs の返事から、選んでよい Java の場所(MCSM が入れたものと、PC で見つけたもの)。"""
    return {str(j.get("path")) for key in ("managed", "others") for j in listing.get(key) or []}


def clean_settings(d: dict) -> dict:
    """管理者以外に返す設定。PC の中の場所・起動の設定・一覧にない項目(rcon.password など)は見せない。"""
    out = {k: v for k, v in d.items() if k not in ("dir", "launch")}
    out["extra"] = []
    return out


_ACCOUNT_PATH = re.compile(r"^/web/(accounts|pending)/[^/]+$")


def grants_admin(method: str, path: str, d: dict) -> bool:
    """Web から管理者を増やそうとしているか(管理者を増やすのは PC の画面だけ)。"""
    if method == "POST" and path == "/web/invites":
        return d.get("role") == "admin"
    if method not in ("POST", "PUT") or not _ACCOUNT_PATH.match(path):
        return False
    if path.startswith("/web/pending/") and not d.get("approve"):
        return False
    return d.get("role") == "admin"


async def read_limited(request, limit: int) -> bytes | None:
    """内容を上限まで読む。超えたら None(大きなデータでメモリを使い切られないように)。"""
    n = request.headers.get("content-length")
    if n and n.isdigit() and int(n) > limit:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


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

    def set_cookie(resp: Response, req: Request, value: str, persistent: bool = True) -> None:
        secure = req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"
        age = 400 * 24 * 3600 if persistent else None  # 偽ならブラウザを閉じるまで
        resp.set_cookie(COOKIE, value, max_age=age, httponly=True, samesite="strict", secure=secure, path="/")

    def pc_name() -> str:
        return service.pc_name() if hasattr(service, "pc_name") else ""

    def user(req) -> dict | None:
        return auth.session(req.cookies.get(COOKIE), client_ip(req))

    def hw(req) -> str:
        return req.headers.get(HW_HEADER, "")[:64]

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if auth.is_banned_ip(client_ip(request)):
            return err("banned", "この接続は BAN されています", 403)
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
        try:
            info = auth.invite_info(tok, request.cookies.get(COOKIE), hw(request))
        except AuthError as e:
            return err(e.code, e.message, 403)
        out = {"ok": info["ok"], "pc": pc_name(), "pc_id": auth.pc_id()}
        if info["ok"]:
            out |= {k: info[k] for k in ("role", "role_label", "expires")}
        return out

    async def body(request: Request) -> dict:
        raw = await read_limited(request, MAX_AUTH_BODY)
        if not raw:
            return {}
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    @app.post("/web/api/auth/signup")
    async def signup(request: Request):
        ip = client_ip(request)
        if not remote and not is_lan(ip):
            return err("lan_only", "アカウントは、PC と同じ Wi-Fi の中からだけ作れます", 403)
        d = await body(request)
        try:
            tok, p = await asyncio.to_thread(  # パスワードの計算は重いので、ほかの操作を止めないように
                auth.signup,
                str(d.get("invite", "")),
                str(d.get("name", "")),
                str(d.get("password", "")),
                request.headers.get("user-agent", "")[:300],
                ip,
                request.cookies.get(COOKIE),
                hw(request),
            )
        except AuthError as e:
            return err(e.code, e.message, 403 if e.code == "banned" else 400)
        resp = JSONResponse({"state": "pending", "code": p["code"], "kind": p["kind"], "expires": p["expires"]})
        set_cookie(resp, request, tok)
        return resp

    @app.post("/web/api/auth/login")
    async def login(request: Request):
        d = await body(request)
        try:
            tok, p = await asyncio.to_thread(
                auth.login,
                str(d.get("name", "")),
                str(d.get("password", "")),
                request.cookies.get(COOKIE),
                request.headers.get("user-agent", "")[:300],
                client_ip(request),
                hw(request),
            )
        except AuthError as e:
            return err(e.code, e.message, 429 if e.code == "locked" else 400)
        resp = JSONResponse(auth.status(tok))
        set_cookie(resp, request, tok, d.get("remember") is not False)
        return resp

    @app.get("/web/api/auth/status")
    async def status(request: Request):
        st = auth.status(request.cookies.get(COOKIE))
        st["pc_id"] = auth.pc_id()  # アプリがログインの前に覚えて、端末の印(BAN 用)に使う
        st["pc"] = pc_name()  # ログインの前の画面にも、どの PC かを出す
        if st["state"] == "ok":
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
            headers=H | {"Content-Type": "application/json", "X-MCSM-Actor": (account or {}).get("name", "PC")},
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
            elif re.fullmatch(r"/servers/[^/]+/settings", path) and account["role"] != "admin":
                data = json.dumps(clean_settings(r.json()), ensure_ascii=False).encode()
            elif path == "/jobs":
                d = r.json()
                d["jobs"] = [j for j in d.get("jobs", []) if can_see(account, str(j.get("name", "")))]
                data = json.dumps(d, ensure_ascii=False).encode()
        return Response(data, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))

    def check(account: dict, method: str, path: str) -> JSONResponse | None:
        need, server = rule_for(method, path)
        if need == DENY:
            return err("pc_only", "この操作は PC の MCSM からだけできます", 403)
        if need == OWNER and not account.get("owner"):
            return err("forbidden", "この操作はオーナーだけができます", 403)
        if LEVEL[account["role"]] < NEED[need]:
            return err("forbidden", "この操作をする権限がありません", 403)
        if server is not None:
            from urllib.parse import unquote

            if not can_see(account, unquote(server)):
                return err("not_found", "サーバーが見つかりません", 404)
        return None

    async def _same_jvm_args(server_path: str, ja) -> bool:
        r = await inner.get(f"/api/v1{server_path}/settings", headers=H)
        try:
            cur = (r.json().get("launch") or {}).get("jvm_args") or []
        except ValueError:
            return False
        new = ja.split() if isinstance(ja, str) else [str(a) for a in ja]
        return new == [str(a) for a in cur]

    async def _installs() -> set[str]:
        r = await inner.get("/api/v1/java/installs", headers=H)
        try:
            return java_paths(r.json())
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
        content = None
        if request.method != "GET":
            content = await read_limited(request, MAX_API_BODY)
            if content is None:
                return err("too_big", "内容が大きすぎます", 413)
        d: dict = {}
        if content:
            try:
                d = json.loads(content)
            except (ValueError, UnicodeDecodeError):
                return err("invalid", "内容が正しくありません")
            if not isinstance(d, dict):
                d = {}
        # 管理者を増やす・管理者を変える/消すのは PC の画面だけ(乗っ取られた管理者のセッションで仲間を増やせないように)
        if grants_admin(request.method, path, d):
            return err("pc_only", "管理者にするのは PC の MCSM からだけできます", 403)
        mt = re.fullmatch(r"/web/accounts/([^/]+)(?:/(?:ban|password))?", path)
        if mt and request.method in ("PUT", "POST", "DELETE"):
            target = auth.account(mt.group(1))
            if target is not None and target.get("role") == "admin":
                return err("pc_only", "管理者のアカウントは PC の MCSM からだけ変えられます", 403)
        mp = re.fullmatch(r"/web/accounts/([^/]+)/password", path)
        if mp and request.method == "PUT" and mp.group(1) == acc["id"]:
            return err("pc_only", "自分のパスワードは「パスワードを変える」から変えてください", 403)
        mq = re.fullmatch(r"/web/pending/([^/]+)", path)
        if mq and d.get("approve") and auth.pending_role(mq.group(1)) == "admin":
            return err("pc_only", "管理者の許可は PC の MCSM からだけできます", 403)
        mo = re.fullmatch(r"/web/(devices|pending)/([^/]+)", path)
        if mo and auth.touches_owner(mo.group(1), mo.group(2)):
            return err("pc_only", "オーナーの端末は PC の MCSM からだけ変えられます", 403)
        # PC の中の好きなプログラムを動かせないように、Java の場所は MCSM が見つけたものだけ、JVM 引数はチューニングだけ
        if content and (path.endswith("/launch") or path == "/servers/create"):
            jp = d.get("java_path") or (d.get("launch") or {}).get("java_path")
            if jp and jp not in await _installs():
                return err("invalid", "Java は、見つかった一覧から選んでください")
            ja = d.get("jvm_args", (d.get("launch") or {}).get("jvm_args"))
            if ja and path.endswith("/launch") and await _same_jvm_args(path[: -len("/launch")], ja):
                ja = None  # PC で設定したものをそのまま送り返しているだけなら、メモリなどの変更を止めない
            if ja and not web_jvm_args_ok(ja):
                return err("invalid", "Web版で設定できる JVM 引数は -XX: などのチューニングだけです。ほかは PC の画面で設定してください")
            if path == "/servers/create":
                d.pop("dir", None)  # 置き場所は決まった場所だけ
                d.pop("servers_root", None)
                content = json.dumps(d).encode()
        return await forward(request.method, path, request, content, acc)

    # ---------- ファイルを送る(プラグイン・アドオン)----------
    @app.post("/web/api/upload/{server}/{kind}")
    async def upload(server: str, kind: str, request: Request, filename: str = "", which: str = "", name: str = "", activate: str = ""):
        if kind == "world":  # ワールドは大きいので別の受け口(下)
            return await upload_world(server, request, filename, name, activate)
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
                headers=H | {"X-MCSM-Actor": acc["name"]},
            )
            return Response(r.content, status_code=r.status_code, media_type="application/json")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # ---------- 自分のアカウント(パスワード・端末)----------
    @app.post("/web/api/me/password")
    async def me_password(request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        d = await body(request)
        try:
            await asyncio.to_thread(
                auth.change_own_password, u["account"]["id"], str(d.get("current", "")), str(d.get("new", "")),
                u["device"]["id"], client_ip(request),
            )
        except AuthError as e:
            return err(e.code, e.message, 429 if e.code == "locked" else 400)
        return {"ok": True}

    @app.get("/web/api/me/devices")
    async def me_devices(request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        return {"devices": auth.own_devices(u["account"]["id"]), "current": u["device"]["id"]}

    @app.delete("/web/api/me/devices/{did}")
    async def me_device_delete(did: str, request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        if did == u["device"]["id"]:
            return err("invalid", "この端末は「ログアウト」から")
        try:
            auth.delete_own_device(u["account"]["id"], did)
        except AuthError as e:
            return err(e.code, e.message, 404 if e.code == "not_found" else 400)
        return {"ok": True}

    @app.get("/manifest.json")
    async def manifest():
        name = pc_name() or "PC"
        icons = [{"src": f"/static/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)]
        return JSONResponse(
            {"name": f"MCSM - {name}", "short_name": name, "start_url": "/", "display": "standalone",
             "background_color": "#0f1115", "theme_color": "#0f1115", "icons": icons},
            media_type="application/manifest+json",
        )

    # ---------- 自分のアカウント(Discord とつなぐ)----------
    def bridge():
        return getattr(local_app.state, "discord", None)

    def my_links(acc_id: str) -> list[dict]:
        b = bridge()
        if b is None:
            return []
        return [b._public_link(x) for x in b.cfg.get("links", []) if x.get("account") == acc_id]

    @app.get("/web/api/me/discord")
    async def me_discord(request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        b = bridge()
        return {"available": b is not None, "enabled": bool(b and b.cfg.get("enabled")), "links": my_links(u["account"]["id"])}

    @app.post("/web/api/me/discord")
    async def me_discord_link(request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        b = bridge()
        if b is None:
            return err("unavailable", "Discord 連携が使えません")
        from .discord_bridge import DiscordError

        d = await body(request)
        try:
            b.link(str(d.get("code", "")), u["account"]["id"], confirm=d.get("confirm") is True)
        except DiscordError as e:
            return err(e.code, e.message)
        return {"links": my_links(u["account"]["id"])}

    @app.delete("/web/api/me/discord/{discord_id}")
    async def me_discord_unlink(discord_id: str, request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        b = bridge()
        acc_id = u["account"]["id"]
        if b is None or not any(x["discord_id"] == discord_id for x in my_links(acc_id)):
            return err("not_found", "つながっていません", 404)  # 自分につながっているものだけ外せる
        b.unlink(discord_id)
        return {"links": my_links(acc_id)}

    # ---------- ワールドを送る・持ち帰る ----------
    async def _after_job(job_id: str, folder: Path, keep: float = 0) -> None:
        """取り込み・書き出しの仕事が終わるまで待ってから、一時フォルダを消す。"""
        try:
            while True:
                await asyncio.sleep(1)
                j = next((x for x in service.jobs() if x.get("id") == job_id), None)
                if j is None or j.get("state") != "running":
                    break
            if keep and j is not None and j.get("state") == "done":
                await asyncio.sleep(keep)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    _exports: dict[str, dict] = {}

    async def upload_world(server: str, request: Request, filename: str = "", name: str = "", activate: str = ""):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        bad = check(u["account"], "POST", f"/servers/{server}/worlds/new")  # ワールドを変えるのと同じ権限(管理者)
        if bad is not None:
            return bad
        fname = Path(filename).name
        if not re.fullmatch(r"[^\\/:*?\"<>|\x00-\x1f]{1,150}\.(zip|mcworld)", fname, re.IGNORECASE):
            return err("invalid", "zip か .mcworld のファイルを選んでください")
        if not name.strip():
            name = Path(fname).stem
        folder = upload_dir / ("w-" + secrets.token_hex(8))
        folder.mkdir(parents=True)
        dest = folder / (Path(fname).stem + ".zip")  # .mcworld も中身は zip
        size = 0
        try:
            with open(dest, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_WORLD_UPLOAD:
                        shutil.rmtree(folder, ignore_errors=True)
                        return err("too_big", "ファイルが大きすぎます(2GBまで)")
                    f.write(chunk)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        r = await inner.post(
            f"/api/v1/servers/{server}/worlds/import",
            json={"source": str(dest), "name": name.strip(), "activate": activate in ("1", "true")},
            headers=H | {"X-MCSM-Actor": u["account"]["name"]},
        )
        if r.status_code != 200:
            shutil.rmtree(folder, ignore_errors=True)
            return Response(r.content, status_code=r.status_code, media_type="application/json")
        job = (r.json().get("job") or {}).get("id")
        if job:
            asyncio.get_running_loop().create_task(_after_job(job, folder))
        else:
            shutil.rmtree(folder, ignore_errors=True)
        return Response(r.content, status_code=200, media_type="application/json")

    @app.post("/web/api/export/{server}/world")
    async def export_world(server: str, request: Request):
        u = user(request)
        if u is None:
            return err("login", "ログインしてください", 401)
        bad = check(u["account"], "POST", f"/servers/{server}/worlds/new")
        if bad is not None:
            return bad
        world = str((await body(request)).get("world", ""))
        if not re.fullmatch(r"[^\\/:*?\"<>|\x00-\x1f]{1,100}", world) or world in (".", ".."):
            return err("invalid", "ワールドの名前が正しくありません")
        tok = secrets.token_urlsafe(18)
        folder = upload_dir / ("x-" + secrets.token_hex(8))
        folder.mkdir(parents=True)
        out = folder / f"{world}.zip"
        r = await inner.post(
            f"/api/v1/servers/{server}/worlds/export",
            json={"world": world, "out_path": str(out)},
            headers=H | {"X-MCSM-Actor": u["account"]["name"]},
        )
        if r.status_code != 200:
            shutil.rmtree(folder, ignore_errors=True)
            return Response(r.content, status_code=r.status_code, media_type="application/json")
        d = r.json()
        _exports[tok] = {"path": out, "account": u["account"]["id"], "server": server}
        job = (d.get("job") or {}).get("id")
        loop = asyncio.get_running_loop()

        async def cleanup() -> None:
            await _after_job(job, folder, keep=EXPORT_TTL)
            _exports.pop(tok, None)

        loop.create_task(cleanup())
        return {**d, "download": f"/web/api/download/{tok}"}

    @app.get("/web/api/download/{tok}")
    async def download(tok: str, request: Request):
        u = user(request)
        e = _exports.get(tok)
        if u is None or e is None or e["account"] != u["account"]["id"]:
            return err("not_found", "見つかりません。もう一度ダウンロードしてください", 404)
        if check(u["account"], "POST", f"/servers/{e['server']}/worlds/new") is not None:  # 権限を外されていないか
            return err("forbidden", "この操作をする権限がありません", 403)
        if not e["path"].is_file():
            return err("not_ready", "まだ書き出しています", 409)
        return FileResponse(e["path"], filename=e["path"].name, media_type="application/zip")

    # ---------- お知らせ ----------
    @app.websocket("/web/api/events")
    async def events(ws: WebSocket):
        if auth.is_banned_ip(client_ip(ws)):
            await ws.close(code=4403)
            return
        # ほかのサイト(同じ PC の別のポートなど)からつながれないように、MCSM の画面からだけ受ける
        origin = ws.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != ws.headers.get("host", ""):
            await ws.close(code=4403)
            return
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
