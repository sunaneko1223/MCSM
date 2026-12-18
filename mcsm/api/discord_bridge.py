"""Discord 連携(設計: 2026-12-07 の画面案)。

つなぎ方は2つ(使う人が選ぶ):
- Bot: 使う人が Discord の開発者ページで作った Bot のトークンを貼る。通知・チャット(両方向)・
  スラッシュコマンド・コンソールのチャンネルが使える。Discord との通信は discord_bot.py。
- Webhook だけ: サーバーごとにチャンネルの Webhook URL を貼る。通知と マイクラ → Discord のチャットだけ。

この中は Discord の部品に頼らない(テストで偽物の送り先を使えるように)。
操作できる人: Discord のロール(ロールごとに 見る/起動・停止/コマンド と対象のサーバー)と、
Web版のアカウントとのリンク(/mcsm link のコード)。両方に当てはまるときは足し合わせる(強いほう)。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

from ..core.events import BdsUpdate, LogLine, PlayersChanged, StateChanged
from ..core.logparse import parse_line
from ..core.state import State
from ..core.webauth import can_see

log = logging.getLogger("mcsm.discord")

EVENTS = {"start": "起動", "stop": "停止", "crash": "落ちた", "join": "参加", "leave": "退出", "update": "アップデート"}
PERMS = ("view", "power", "cmd")
ACCOUNT_PERMS = {"admin": set(PERMS), "operator": set(PERMS), "viewer": {"view"}}
LINK_TTL = 600  # /mcsm link のコードの有効時間(秒)
LINK_FAIL_LIMIT = 5  # コードの入れ間違いの上限(アカウントごと、10分間。当てずっぽうで他人の Discord をつながせないように)
CHAT_RATE = (5, 10.0)  # Discord からマイクラへのチャット: 1人あたり 10秒に5回まで
CONSOLE_FLUSH = 3.0  # コンソールのログをまとめて流す間隔(秒)
CONSOLE_KEEP = 200  # 送りきれないときに残す行数
INVITE_PERMS = 1024 + 2048 + 16384 + 65536  # チャンネルを見る・送る・埋め込み・履歴
COLORS = {"update": 0x7AA2F7, "start": 0x34D399, "stop": 0x949BA4, "crash": 0xF2A65A, "join": 0x7AA2F7, "leave": 0x949BA4, "test": 0x34D399}
CHAT_RE = re.compile(r"^(?:\[Not Secure\]\s*)?<(?P<name>[^<>]{1,40})>\s(?P<text>.+)$")
WEBHOOK_RE = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$")
_MD = re.compile(r"([\\*_~|`>])")
_CTRL = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029§]")  # 制御文字・改行のなかま・マイクラの色コード
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\[[0-9A-Fa-f:]{3,}\]")


def default_cfg() -> dict:
    return {"enabled": False, "mode": "bot", "token": "", "app_id": "", "servers": {}, "roles": [], "members": [], "links": []}


def default_server() -> dict:
    return {"notify": "", "chat": "", "console": "", "notify_hook": "", "chat_hook": "", "events": list(EVENTS)}


def clean_perm_entry(r: dict) -> dict:
    """ロール・メンバー共通: できること(view/power/cmd)と、どのサーバーか。"""
    servers_ = r.get("servers", "*")
    return {
        "id": str(r["id"]),
        "name": str(r.get("name", "")),
        "view": bool(r.get("view", True)),
        "power": bool(r.get("power", False)),
        "cmd": bool(r.get("cmd", False)),
        "servers": "*" if servers_ == "*" else [str(x) for x in servers_],
    }


def escape_md(text: str) -> str:
    """マイクラの文を Discord の太字などにしない。"""
    return _MD.sub(r"\\\1", text)


def one_line(text: str, limit: int = 256) -> str:
    """Discord からの文をマイクラに送れる1行にする(改行・制御文字を消す)。"""
    return _CTRL.sub(" ", text).strip()[:limit]


def mask_ip(text: str) -> str:
    """コンソールを Discord に流すとき、プレイヤーの IP アドレスを伏せる。"""
    return _IP.sub("***", text)


def invite_url(app_id: str) -> str:
    return f"https://discord.com/oauth2/authorize?client_id={app_id}&scope=bot+applications.commands&permissions={INVITE_PERMS}"


class DiscordError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class WebhookTransport:
    """Webhook だけのとき。target は Webhook の URL。"""

    def __init__(self, client=None) -> None:
        import httpx

        self.http = client or httpx.AsyncClient(timeout=15)

    async def send(self, target: str, msg: dict) -> None:
        body: dict = {"allowed_mentions": {"parse": []}}
        if msg.get("content"):
            body["content"] = msg["content"]
        if msg.get("username"):
            body["username"] = msg["username"][:80]
        if msg.get("embed"):
            body["embeds"] = [msg["embed"]]
        for _ in range(3):
            r = await self.http.post(target, json=body)
            if r.status_code == 429:  # 送りすぎ: 言われた時間だけ待つ
                try:
                    wait = float(r.json().get("retry_after", 1))
                except Exception:
                    wait = 1.0
                await asyncio.sleep(min(wait, 10))
                continue
            if r.status_code >= 400:
                raise DiscordError("webhook", f"Webhook に送れませんでした({r.status_code})")
            return

    async def close(self) -> None:
        await self.http.aclose()


class DiscordBridge:
    def __init__(self, service, webauth, folder: Path, clock=time.time) -> None:
        self.service = service
        self.webauth = webauth
        self.folder = folder
        self.path = folder / "config.json"
        self.clock = clock
        self._lock = threading.RLock()
        self.cfg = self._load()
        self.transport = None  # WebhookTransport / BotTransport
        self.status: dict = {"state": "off", "error": "", "warning": "", "bot": "", "guilds": []}
        self._online: dict[str, list[str]] = {}
        self._console: dict[str, list[str]] = {}
        self._codes: dict[str, dict] = {}
        self._link_fails: dict[str, list[float]] = {}
        self._chat_times: dict[str, list[float]] = {}
        self._unsub = None
        self._flush_task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self.catalog = lambda: {"channels": [], "roles": []}  # Bot がつながると中身が入る

    # ---------------- 設定 ----------------
    def _load(self) -> dict:
        cfg = default_cfg()
        try:
            cfg |= json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        for k, v in list(cfg["servers"].items()):
            cfg["servers"][k] = default_server() | v
        return cfg

    def _save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def server_cfg(self, name: str) -> dict:
        return self.cfg["servers"].get(name) or default_server()

    def info(self) -> dict:
        """PC の画面用。トークンそのものは返さない。"""
        with self._lock:
            c = self.cfg
            tok = c["token"]
            servers, kinds = {}, {}
            for s in self.service.list_servers():
                servers[s["name"]] = self.server_cfg(s["name"])
                kinds[s["name"]] = (s.get("kind") or {}).get("key", "") if isinstance(s.get("kind"), dict) else ""
            return {
                "enabled": c["enabled"],
                "mode": c["mode"],
                "has_token": bool(tok),
                "token_hint": ("…" + tok[-4:]) if tok else "",
                "app_id": c["app_id"],
                "invite_url": invite_url(c["app_id"]) if c["app_id"] else "",
                "servers": servers,
                "kinds": kinds,  # 統合版公式(bds)はチャットをログに出さないので、マイクラ → Discord のチャットは使えない
                "roles": c["roles"],
                "members": c["members"],
                "links": [self._public_link(x) for x in c["links"]],
                "status": dict(self.status),
                "events": EVENTS,
            }

    def _public_link(self, x: dict) -> dict:
        acc = self.webauth.account(x["account"]) if hasattr(self.webauth, "account") else None
        return {
            "discord_id": x["discord_id"],
            "discord_name": x["discord_name"],
            "account": x["account"],
            "account_name": acc["name"] if acc else "(消えたアカウント)",
            "role": acc["role"] if acc else "",
            "at": x.get("at", 0),
        }

    def set_config(
        self,
        enabled: bool | None = None,
        mode: str | None = None,
        token: str | None = None,
        app_id: str | None = None,
        servers: dict | None = None,
        roles: list | None = None,
        members: list | None = None,
    ) -> dict:
        with self._lock:
            c = self.cfg
            if mode is not None:
                if mode not in ("bot", "webhook"):
                    raise DiscordError("bad_mode", "つなぎ方が正しくありません")
                c["mode"] = mode
            if token is not None:
                c["token"] = token.strip()
                if not c["token"]:
                    c["app_id"] = ""
            if app_id is not None:
                c["app_id"] = str(app_id)
            if servers is not None:
                for name, v in servers.items():
                    s = default_server() | {k: v[k] for k in default_server() if k in v}
                    for k in ("notify_hook", "chat_hook"):
                        s[k] = str(s[k]).strip()
                        if s[k] and not WEBHOOK_RE.match(s[k]):
                            raise DiscordError("bad_webhook", f"{name}: Webhook の URL が正しくありません")
                    for k in ("notify", "chat", "console"):
                        s[k] = str(s[k] or "")
                    s["events"] = [e for e in s["events"] if e in EVENTS]
                    c["servers"][name] = s
            if roles is not None:
                c["roles"] = [clean_perm_entry(r) | {"guild": str(r.get("guild", ""))} for r in roles]
            if members is not None:
                # MCSM のアカウントがなくても、Bot のコマンドで操作できる Discord の人
                c["members"] = [clean_perm_entry(m) for m in members]
            if enabled is not None:
                c["enabled"] = bool(enabled)
            self._save()
        return self.info()

    def rename_server(self, old: str, new: str) -> None:
        with self._lock:
            if old in self.cfg["servers"]:
                self.cfg["servers"][new] = self.cfg["servers"].pop(old)
            for r in self.cfg["roles"] + self.cfg["members"]:
                if isinstance(r["servers"], list):
                    r["servers"] = [new if s == old else s for s in r["servers"]]
            self._save()

    # ---------------- 動かす・止める ----------------
    @property
    def running(self) -> bool:
        return self.transport is not None

    async def start(self, make_bot=None) -> None:
        await self.stop()
        c = self.cfg
        if not c["enabled"]:
            return
        if c["mode"] == "bot":
            if not c["token"]:
                self.status = {"state": "error", "error": "Bot のトークンを入れてください", "warning": "", "bot": "", "guilds": []}
                return
            if make_bot is None:
                try:
                    from .discord_bot import BotTransport
                except ImportError as e:
                    self.status["state"], self.status["error"] = "error", f"Discord の部品を読み込めませんでした: {e}"
                    return
                make_bot = BotTransport
            self.status = {"state": "connecting", "error": "", "warning": "", "bot": "", "guilds": []}
            self.transport = make_bot(self, c["token"])
            self.catalog = self.transport.catalog
            await self.transport.start()
        else:
            self.transport = WebhookTransport()
            self.status = {"state": "ready", "error": "", "warning": "", "bot": "Webhook", "guilds": []}
        self._unsub = self.service.bus.subscribe(self.on_event)
        self._flush_task = asyncio.get_running_loop().create_task(self._flush_loop())

    async def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        if self._flush_task:
            self._flush_task.cancel()
            self._flush_task = None
        t, self.transport = self.transport, None
        if t is not None:
            try:
                await t.close()
            except Exception:
                log.exception("Discord の接続を閉じられませんでした")
        self.catalog = lambda: {"channels": [], "roles": []}
        self._console.clear()
        self.status = {"state": "off", "error": "", "warning": "", "bot": "", "guilds": []}

    def _spawn(self, coro) -> None:
        try:
            t = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()
            return
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _send(self, target: str, msg: dict) -> None:
        if not target or self.transport is None:
            return
        try:
            await self.transport.send(target, msg)
        except Exception as e:
            log.warning("Discord に送れませんでした: %s", e)

    # ---------------- MCSM → Discord ----------------
    def _targets(self, server: str, what: str) -> str:
        s = self.server_cfg(server)
        if self.cfg["mode"] == "webhook":
            return s["notify_hook"] if what == "notify" else s["chat_hook"] if what == "chat" else ""
        return s[what]

    def notify(self, server: str, kind: str, title: str, desc: str = "") -> None:
        s = self.server_cfg(server)
        if kind != "test" and kind not in s["events"]:
            return
        target = self._targets(server, "notify")
        embed = {"title": title, "color": COLORS.get(kind, 0x949BA4)}
        if desc:
            embed["description"] = desc
        self._spawn(self._send(target, {"embed": embed, "username": "MCSM"}))

    def _describe(self, server: str) -> dict:
        try:
            return next(s for s in self.service.list_servers() if s["name"] == server)
        except StopIteration:
            return {}

    def on_event(self, e) -> None:
        if isinstance(e, StateChanged):
            self._on_state(e)
        elif isinstance(e, PlayersChanged):
            self._on_players(e.server, list(e.online))
        elif isinstance(e, LogLine):
            self._on_log(e.server, e.text)
        elif isinstance(e, BdsUpdate):
            title = {
                "available": f"{e.server}: 新しいバージョン {e.latest} があります",
                "done": f"{e.server} を {e.latest} にアップデートしました",
                "failed": f"{e.server} を {e.latest} にアップデートできませんでした",
            }.get(e.state, "")
            desc = f"今は {e.current}。MCSM の画面から入れられます" if e.state == "available" else e.message
            self.notify(e.server, "update", title, desc)

    def _on_state(self, e: StateChanged) -> None:
        d = self._describe(e.server)
        kind = d.get("kind") or {}
        if e.new is State.RUNNING and e.old is State.STARTING:
            parts = [kind.get("label", "")] if isinstance(kind, dict) and kind.get("label") else []
            if d.get("max_players"):
                parts.append(f"0/{d['max_players']} 人")
            self.notify(e.server, "start", f"{e.server} が起動しました", " ・ ".join(parts))
        elif e.new is State.STOPPED and e.old in (State.STOPPING, State.RUNNING):
            self._online.pop(e.server, None)
            self.notify(e.server, "stop", f"{e.server} が停止しました")
        elif e.new is State.CRASHED:
            self._online.pop(e.server, None)
            code = e.info.get("exit_code") if isinstance(e.info, dict) else None
            desc = f"終了コード {code}" if code is not None else ""
            self.notify(e.server, "crash", f"{e.server} が落ちました", desc)

    def _on_players(self, server: str, online: list[str]) -> None:
        before = self._online.get(server, [])
        self._online[server] = online
        d = self._describe(server)
        mx = d.get("max_players")
        count = f"{len(online)}/{mx} 人" if mx else f"{len(online)} 人"
        for n in online:
            if n not in before:
                self.notify(server, "join", f"{n} が参加しました", f"{server} ・ {count}")
        for n in before:
            if n not in online:
                self.notify(server, "leave", f"{n} が抜けました", f"{server} ・ {count}")

    def _on_log(self, server: str, text: str) -> None:
        s = self.server_cfg(server)
        if self.cfg["mode"] == "bot" and s["console"]:
            buf = self._console.setdefault(server, [])
            buf.append(mask_ip(text.rstrip("\r\n")))
            if len(buf) > CONSOLE_KEEP:
                del buf[: len(buf) - CONSOLE_KEEP]
                buf[0] = "…(多すぎるので省略しました)"
        target = self._targets(server, "chat")
        if not target:
            return
        pl = parse_line(text)
        # プラグインなどが出した「<名前> 文」をチャットと間違えないよう、サーバーの INFO の行だけ
        m = CHAT_RE.match(pl.message.strip()) if pl.level == "INFO" else None
        if not m:
            return
        name, said = m.group("name").strip(), m.group("text").strip()
        if self.cfg["mode"] == "webhook":
            msg = {"username": name, "content": escape_md(said)}
        else:
            msg = {"content": f"**[マイクラ] {escape_md(name)}**: {escape_md(said)}"}
        self._spawn(self._send(target, msg))

    def console_chunks(self, server: str) -> list[str]:
        """たまったログを Discord の1通(2000文字)に入る大きさに分ける。"""
        lines = self._console.pop(server, [])
        out, cur = [], ""
        for ln in lines:
            ln = ln.replace("```", "`​``")[:1800]
            if len(cur) + len(ln) + 1 > 1880:
                out.append(f"```\n{cur}```")
                cur = ""
            cur += ln + "\n"
        if cur:
            out.append(f"```\n{cur}```")
        return out

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(CONSOLE_FLUSH)
            for server in list(self._console):
                target = self.server_cfg(server)["console"]
                for chunk in self.console_chunks(server):
                    await self._send(target, {"content": chunk})

    # ---------------- 権限 ----------------
    def linked_account(self, discord_id: str) -> dict | None:
        link = next((x for x in self.cfg["links"] if x["discord_id"] == str(discord_id)), None)
        if link is None:
            return None
        return self.webauth.account(link["account"])

    def perms(self, user: dict, server: str) -> set[str]:
        """この Discord の人が、このサーバーにできること(view/power/cmd)。"""
        banned = getattr(self.webauth, "is_banned_discord", None)
        if banned and banned(str(user["id"])):
            return set()
        got: set[str] = set()
        roles = {str(r) for r in user.get("roles", [])}
        mine = [r for r in self.cfg["roles"] if r["id"] in roles]
        mine += [m for m in self.cfg["members"] if m["id"] == str(user["id"])]
        for r in mine:
            if r["servers"] == "*" or server in r["servers"]:
                got |= {p for p in PERMS if r.get(p)}
        acc = self.linked_account(user["id"])
        if acc and acc.get("approved", True) and can_see(acc, server):
            got |= ACCOUNT_PERMS.get(acc["role"], set())
        if got & {"power", "cmd"}:
            got.add("view")
        return got

    def visible_servers(self, user: dict) -> list[dict]:
        return [s for s in self.service.list_servers() if "view" in self.perms(user, s["name"])]

    # ---------------- Discord → MCSM ----------------
    def check(self, user: dict, action: str, server: str) -> None:
        """この人がこの操作をできるか(できなければ DiscordError)。"""
        need = {"start": "power", "stop": "power", "restart": "power", "players": "view", "cmd": "cmd"}[action]
        if not any(s["name"] == server for s in self.service.list_servers()):
            raise DiscordError("not_found", f"「{server}」というサーバーはありません")
        if need not in self.perms(user, server):
            raise DiscordError("not_allowed", "この操作はできません")

    async def run_action(self, user: dict, action: str, server: str, arg: str = "") -> str:
        """スラッシュコマンド・ボタンから。できたら知らせる文、できなければ DiscordError。"""
        self.check(user, action, server)
        who = user.get("name", "")
        by = f"Discord: {one_line(who)}"[:32]
        if action == "start":
            problems = await self.service.start(server)
            fatal = [p for p in problems if getattr(p, "fatal", True)]
            if fatal:
                raise DiscordError("start_refused", fatal[0].message)
            self.service.note(server, f"{by} が起動しました")
            return f"{who} が {server} を起動しました"
        if action == "stop":
            await self.service.stop(server)
            self.service.note(server, f"{by} が停止しました")
            return f"{who} が {server} を停止しました"
        if action == "restart":
            await self.service.restart(server)
            self.service.note(server, f"{by} が再起動しました")
            return f"{who} が {server} を再起動しました"
        if action == "players":
            d = self._describe(server)
            names = d.get("online") or []
            return f"{server}: {len(names)} 人" + (f"\n{', '.join(escape_md(n) for n in names)}" if names else "")
        text = one_line(arg, 1000)
        if not text:
            raise DiscordError("empty", "コマンドを入れてください")
        await self.service.send_command(server, text.lstrip("/"))
        self.service.note(server, f"{by} がコマンドを実行: /{text.lstrip('/')}")
        return f"{who} が {server} に送りました: `{text.replace('`', '')}`"

    def status_rows(self, user: dict) -> list[dict]:
        rows = []
        for s in self.visible_servers(user):
            p = self.perms(user, s["name"])
            rows.append(
                {
                    "name": s["name"],
                    "state": s["state"],
                    "state_label": s["state_label"],
                    "online": len(s.get("online") or []),
                    "max": s.get("max_players"),
                    "power": "power" in p,
                }
            )
        return rows

    def _chat_command(self, server: str, name: str, text: str) -> str:
        style = None
        try:
            style = self.service._get(server).kind.players
        except Exception:
            pass
        line = f"[Discord] {name}: {text}"
        if style == "je":
            comp = ["", {"text": "[Discord] ", "color": "aqua"}, {"text": f"{name}: {text}"}]
            return "tellraw @a " + json.dumps(comp, ensure_ascii=False)
        if style == "bds":
            return "tellraw @a " + json.dumps({"rawtext": [{"text": line}]}, ensure_ascii=False)
        return "say " + line

    async def on_message(self, channel_id: str, user: dict, text: str) -> str | None:
        """Bot が見たチャンネルの書き込み。返り値は本人に返す文(None なら何もしない)。"""
        channel_id = str(channel_id)
        reply = None
        for name, s in list(self.cfg["servers"].items()):
            if not any(x["name"] == name for x in self.service.list_servers()):
                continue
            d = self._describe(name)
            if s["chat"] == channel_id and d.get("state") == State.RUNNING.value:
                said = one_line(text, 200)
                if said and not self._chat_allowed(str(user.get("id", ""))):
                    reply = "送るのが速すぎます。少し待ってから送ってください"
                    said = ""
                if said:
                    try:
                        await self.service.send_command(name, self._chat_command(name, one_line(user.get("name", ""), 32), said))
                    except Exception as e:
                        log.warning("チャットをマイクラに送れませんでした: %s", e)
            if s["console"] == channel_id:
                if "cmd" not in self.perms(user, name):
                    reply = "この操作はできません(コマンドの権限がありません)"
                    continue
                if d.get("state") != State.RUNNING.value:
                    reply = f"{name} は動いていません"
                    continue
                cmd = one_line(text, 1000).lstrip("/")
                if cmd.split(" ", 1)[0].lower() in ("stop", "restart") and "power" not in self.perms(user, name):
                    reply = "この操作はできません(起動・停止の権限がありません)"
                    continue
                if cmd:
                    try:
                        await self.service.send_command(name, cmd)
                    except Exception as e:
                        log.warning("Discord からのコマンドを送れませんでした: %s", e)
                        reply = f"{name} にコマンドを送れませんでした"
        return reply

    def _chat_allowed(self, user_id: str) -> bool:
        n, span = CHAT_RATE
        now = self.clock()
        times = [t for t in self._chat_times.get(user_id, []) if now - t < span]
        if len(times) >= n:
            self._chat_times[user_id] = times
            return False
        self._chat_times[user_id] = [*times, now]
        if len(self._chat_times) > 5000:  # 覚える人数が増え続けないように
            self._chat_times = {k: v for k, v in self._chat_times.items() if v and now - v[-1] < span}
        return True

    # ---------------- アカウントとつなぐ ----------------
    def make_link_code(self, discord_id: str, discord_name: str) -> str:
        now = self.clock()
        # 1人につき使えるコードは最新の1つだけ
        self._codes = {k: v for k, v in self._codes.items() if v["exp"] > now and v["discord_id"] != str(discord_id)}
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        code = "".join(secrets.choice(alphabet) for _ in range(3)) + "-" + "".join(secrets.choice(alphabet) for _ in range(3))
        self._codes[code] = {"discord_id": str(discord_id), "discord_name": discord_name, "exp": now + LINK_TTL}
        return code

    def link(self, code: str, account_id: str, confirm: bool = False) -> dict:
        """confirm=False のときはつながず、相手の Discord の名前を知らせる(他人のコードを貼らされていないか確かめてもらう)。"""
        now = self.clock()
        fails = [t for t in self._link_fails.get(account_id, []) if now - t < LINK_TTL]
        self._link_fails[account_id] = fails
        if len(fails) >= LINK_FAIL_LIMIT:
            raise DiscordError("locked", "何度も間違えたので、10分ほど待ってから試してください")
        code = code.strip().upper().replace(" ", "")
        if len(code) == 6:
            code = code[:3] + "-" + code[3:]
        c = self._codes.get(code)
        if c is None or c["exp"] <= now:
            fails.append(now)
            raise DiscordError("bad_code", "コードが正しくないか、時間が切れています。Discord で /mcsm link をやり直してください")
        if self.webauth.account(account_id) is None:
            raise DiscordError("not_found", "アカウントが見つかりません")
        if not confirm:
            raise DiscordError(
                "confirm",
                f"Discord の「{c['discord_name']}」とつなぎます。"
                "自分の Discord アカウントで間違いなければ、もう一度「つなぐ」を押してください。"
                "人に頼まれて入れたコードなら、つながないでください。",
            )
        del self._codes[code]
        with self._lock:
            self.cfg["links"] = [x for x in self.cfg["links"] if x["discord_id"] != c["discord_id"]]
            entry = {"discord_id": c["discord_id"], "discord_name": c["discord_name"], "account": account_id, "at": int(time.time())}
            self.cfg["links"].append(entry)
            self._save()
        return self._public_link(entry)

    async def guild_members(self) -> dict:
        """メンバーを足す画面用: Bot が入っている Discord サーバーの人。取れなければ ID を貼ってもらう。"""
        fn = getattr(self.transport, "guild_members", None)
        if fn is not None:
            try:
                return {"members": await fn()}
            except Exception as e:  # 権限がない(Server Members Intent がオフ)など
                log.warning("Discord のメンバーを取れませんでした: %s", e)
        return {
            "members": [],
            "error": "一覧を取れませんでした。Discord の開発者ページで「Server Members Intent」をオンにするか、"
            "ユーザー ID を貼ってください",
        }

    def discord_ids_of(self, account_id: str) -> list[str]:
        return [x["discord_id"] for x in self.cfg["links"] if x["account"] == account_id]

    def forget_users(self, discord_ids: list[str]) -> None:
        """BAN のとき: メンバーとアカウントのつながりから消す。"""
        ids = {str(i) for i in discord_ids}
        with self._lock:
            self.cfg["members"] = [m for m in self.cfg["members"] if m["id"] not in ids]
            self.cfg["links"] = [x for x in self.cfg["links"] if x["discord_id"] not in ids]
            self._save()

    def unlink(self, discord_id: str) -> None:
        with self._lock:
            self.cfg["links"] = [x for x in self.cfg["links"] if x["discord_id"] != str(discord_id)]
            self._save()


async def check_token(token: str, client=None) -> dict:
    """トークンで Bot の名前と ID を確かめる(招待リンクを作るため)。"""
    import httpx

    http = client or httpx.AsyncClient(timeout=15)
    try:
        r = await http.get("https://discord.com/api/v10/users/@me", headers={"Authorization": f"Bot {token.strip()}"})
    except httpx.HTTPError as e:
        raise DiscordError("network", f"Discord につながりませんでした: {e}") from e
    finally:
        if client is None:
            await http.aclose()
    if r.status_code == 401:
        raise DiscordError("bad_token", "トークンが正しくありません")
    if r.status_code >= 400:
        raise DiscordError("discord", f"Discord から答えがありませんでした({r.status_code})")
    d = r.json()
    name = d.get("username", "")
    if d.get("discriminator") not in (None, "0"):
        name += "#" + d["discriminator"]
    return {"id": str(d["id"]), "name": name, "invite_url": invite_url(str(d["id"]))}
