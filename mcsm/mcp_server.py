"""MCSM のローカルMCPサーバー(stdio)。Claude Desktop / Claude Code / Codex(ChatGPTデスクトップ)から使う。

    python -m mcsm.mcp_server --client claude-desktop

- AIアプリが起動する。標準入出力で JSON-RPC(MCP)をやりとりし、MCSMのコアのAPIを呼ぶ
- 「AIにできること」はコアの ai/config.json に従う(毎回読み直す)
- 呼ばれた操作はすべてコアの記録(ai/activity.jsonl)に残す
- 消す操作は、MCSMの画面で「はい」を押されたときだけ実行する
- 速く起動するよう、標準ライブラリだけで書く
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from .version import __version__

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

CLIENT_LABELS = {
    "claude-desktop": "Claude Desktop",
    "claude-code": "Claude Code",
    "codex": "Codex / ChatGPT",
}


class ToolError(Exception):
    """AIに返すエラー(日本語の説明)。"""


class Core:
    """コアのAPIを呼ぶ。コアが動いていなければ起動する。"""

    def __init__(self) -> None:
        self.info = None

    def _ensure(self):
        if self.info is None:
            from .corestart import CoreUnavailable, ensure_core

            try:
                self.info = ensure_core(20.0)
            except CoreUnavailable as e:
                raise ToolError(f"MCSMのコアに接続できません。{e}") from None
        return self.info

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 60.0) -> dict:
        info = self._ensure()
        url = f"http://127.0.0.1:{info.port}/api/v1{path}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {info.token}")
        req.add_header("X-MCSM-Actor", "AI")  # コンソールの「〜が停止しました」を AI にする(付けないと PC になる)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read() or b"{}")
            except ValueError:
                d = {}
            msg = d.get("message") or d.get("detail") or f"HTTP {e.code}"
            raise ToolError(str(msg)) from None
        except (urllib.error.URLError, OSError) as e:
            self.info = None  # コアが落ちた・再起動した → 次は接続し直す
            raise ToolError(f"MCSMのコアに接続できません({e})") from None
        return json.loads(raw or b"{}")


@dataclass
class Tool:
    name: str
    label: str  # 記録に出す日本語の名前
    perm: str
    description: str
    props: dict
    required: tuple[str, ...]
    run: Callable[[Server, dict], str]

    def schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": self.props, "required": list(self.required)},
        }


S = {"server": {"type": "string", "description": "サーバー名(list_servers で分かる)"}}
SERVER_TYPES = (
    "paper", "purpur", "vanilla", "spigot", "craftbukkit", "fabric", "legacy_fabric", "forge", "neoforge", "quilt",
    "mohist", "arclight", "velocity", "bungeecord", "bds", "pocketmine", "powernukkitx", "waterdogpe",
)  # fmt: skip


def _q(name: str) -> str:
    return urllib.parse.quote(name, safe="")


class Server:
    def __init__(self, client: str = "", core: Core | None = None, out=None) -> None:
        self.client = CLIENT_LABELS.get(client, client)
        self.core = core or Core()
        self.out = out
        self.tools: dict[str, Tool] = {t.name: t for t in TOOLS}

    # ---------- JSON-RPC ----------
    def handle(self, msg: dict) -> dict | None:
        mid = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}
        if mid is None:
            return None  # 通知(notifications/initialized など)には返事しない
        try:
            result = self._dispatch(method, params)
        except _RpcError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": e.message}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            want = params.get("protocolVersion")
            if not self.client:
                self.client = str((params.get("clientInfo") or {}).get("name", ""))
            return {
                "protocolVersion": want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "mcsm", "title": "MCSM(Minecraftサーバー管理)", "version": __version__},
                "instructions": (
                    "MCSM で管理している Minecraft サーバーを操作できます。まず list_servers でサーバー名を確認してください。"
                    "できる操作は MCSM の「API & Remote」画面で利用者が決めています。断られた操作は、利用者に頼んでください。"
                ),
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [t.schema() for t in TOOLS]}
        if method == "tools/call":
            return self.call_tool(str(params.get("name", "")), params.get("arguments") or {})
        if method in ("resources/list", "prompts/list", "resources/templates/list"):
            return {method.split("/")[0]: []} if method != "resources/templates/list" else {"resourceTemplates": []}
        raise _RpcError(-32601, f"Method not found: {method}")

    # ---------- ツール ----------
    def call_tool(self, name: str, args: dict) -> dict:
        tool = self.tools.get(name)
        if tool is None:
            raise _RpcError(-32602, f"Unknown tool: {name}")
        server = str(args.get("server", ""))
        detail = _detail(args)
        try:
            cfg = self.core.call("GET", "/ai/config")
            if not cfg.get("enabled"):
                raise ToolError("MCSMのAI連携がオフです。MCSMの「アプリ設定 > API & Remote」でオンにしてもらってください。")
            if not cfg.get("perms", {}).get(tool.perm):
                raise ToolError(
                    f"「{tool.label}」は許可されていません。"
                    "MCSMの「API & Remote > AI連携 > AIにできること」で利用者が許可した操作だけ実行できます。"
                )
            self.perms = cfg.get("perms", {})  # ツールの中で、ほかの許可も見るため(スケジュールのコマンドなど)
            for k in tool.required:
                if args.get(k) in (None, ""):
                    raise ToolError(f"{k} を指定してください")
            text = tool.run(self, args)
            ok, msg = True, _first_line(text)
        except ToolError as e:
            text, ok, msg = str(e), False, str(e)
        self._log(tool, server, detail, ok, msg)
        return {"content": [{"type": "text", "text": text}], "isError": not ok}

    def _log(self, tool: Tool, server: str, detail: str, ok: bool, msg: str) -> None:
        try:
            self.core.call(
                "POST",
                "/ai/activity",
                {
                    "client": self.client,
                    "tool": tool.name,
                    "label": tool.label,
                    "server": server,
                    "detail": detail,
                    "ok": ok,
                    "message": msg,
                },
                timeout=10,
            )
        except ToolError:
            pass  # 記録できなくても操作の結果は返す(コアが止まっているときなど)

    def confirm(self, title: str, text: str) -> None:
        """消す操作の前に、MCSMの画面で聞く。「はい」以外は ToolError。"""
        d = self.core.call("POST", "/ai/confirm", {"client": self.client, "title": title, "text": text, "timeout": 120}, timeout=140)
        if d.get("approved"):
            return
        reason = d.get("reason")
        if reason == "no_gui":
            raise ToolError("MCSMの画面が開いていないため、確認できず実行しませんでした。MCSMを開いてから、もう一度頼んでください。")
        if reason == "timeout":
            raise ToolError("MCSMの画面で2分以内に返事がなかったため、実行しませんでした。")
        raise ToolError("利用者がMCSMの画面で「いいえ」を選んだため、実行しませんでした。")

    def wait_job(self, job_id: str, timeout: float = 600.0) -> dict:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for j in self.core.call("GET", "/jobs").get("jobs", []):
                if j.get("id") == job_id and j.get("state") != "running":
                    if j["state"] != "done":
                        raise ToolError(j.get("message") or f"失敗しました({j['state']})")
                    return j
            time.sleep(1.0)
        raise ToolError("時間がかかっています。MCSMの画面で進み具合を確認してください。")

    # ---------- 標準入出力 ----------
    def serve(self, stdin, stdout) -> None:
        self.out = stdout
        for raw in stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self._send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            msgs = msg if isinstance(msg, list) else [msg]
            replies = [r for r in (self.handle(m) for m in msgs if isinstance(m, dict)) if r is not None]
            for r in replies:
                self._send(r)

    def _send(self, d: dict) -> None:
        self.out.write((json.dumps(d, ensure_ascii=False) + "\n").encode("utf-8"))
        self.out.flush()


class _RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _detail(args: dict) -> str:
    rest = {k: v for k, v in args.items() if k != "server"}
    return json.dumps(rest, ensure_ascii=False) if rest else ""


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0][:200] if text.strip() else ""


def _j(d) -> str:
    return json.dumps(d, ensure_ascii=False, indent=1)


# ================= ツールの中身 =================
def t_list(s: Server, _a: dict) -> str:
    items = s.core.call("GET", "/servers")
    rows = [
        {
            "name": x["name"],
            "state": x.get("state_label", x["state"]),
            "port": x.get("port"),
            "players": x.get("online", []),
            "description": x.get("description", ""),
            "folder_missing": bool(x.get("missing")),
        }
        for x in items
    ]
    return f"{len(rows)}台のサーバーがあります。\n" + _j(rows) if rows else "サーバーはまだありません。"


def t_status(s: Server, a: dict) -> str:
    x = s.core.call("GET", f"/servers/{_q(a['server'])}")
    keep = ("name", "state_label", "port", "max_players", "online", "description", "dir", "xmx_mb", "started_at", "last_exit_code")
    return _j({k: x.get(k) for k in (*keep, "cpu", "mem_mb")})


def t_console(s: Server, a: dict) -> str:
    n = max(1, min(int(a.get("lines") or 100), 1000))
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/console?lines={n}")
    lines = [str(ln) for ln in d.get("lines", [])]
    head = "(前回の起動のログ)\n" if d.get("previous") else ""
    return head + ("\n".join(lines) if lines else "ログはまだありません。")


def t_players(s: Server, a: dict) -> str:
    return _j(s.core.call("GET", f"/servers/{_q(a['server'])}/players"))


def t_backups(s: Server, a: dict) -> str:
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/backups")
    keep = ("id", "created_at", "kind_label", "size", "note")
    items = [{k: b.get(k) for k in keep} for b in d.get("backups", [])]
    return _j(items) if items else "バックアップはまだありません。"


def t_settings(s: Server, a: dict) -> str:
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/settings")
    props = {i["key"]: i.get("value") for i in d.get("items", [])} | {e["key"]: e["value"] for e in d.get("extra", [])}
    return _j({"server.properties": props, "launch": d.get("launch"), "running": d.get("running")})


def t_start(s: Server, a: dict) -> str:
    d = s.core.call("POST", f"/servers/{_q(a['server'])}/start", {})
    w = d.get("warnings") or []
    return "起動を始めました。" + (f"\n注意: {_j(w)}" if w else "")


def t_stop(s: Server, a: dict) -> str:
    s.core.call("POST", f"/servers/{_q(a['server'])}/stop", {})
    return "停止を始めました(プレイヤーのデータを保存してから止まります)。"


def t_restart(s: Server, a: dict) -> str:
    s.core.call("POST", f"/servers/{_q(a['server'])}/restart", {})
    return "再起動を始めました。"


def t_command(s: Server, a: dict) -> str:
    cmd = str(a["command"]).strip().lstrip("/")
    if "\n" in cmd or "\r" in cmd:
        raise ToolError("コマンドは1行で送ってください")
    s.core.call("POST", f"/servers/{_q(a['server'])}/command", {"text": cmd})
    return f"コマンドを送りました: /{cmd}\n結果は get_console_log で確認できます。"


# AI に変えさせない項目(リモート操作の入口・パスワード・ワールドの場所)
_LOCKED_PROPS = ("rcon.", "enable-rcon", "management-server", "level-name", "query.")


def t_set_props(s: Server, a: dict) -> str:
    changes = a.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ToolError("changes に {項目名: 値} を指定してください")
    changes = {str(k).strip(): str(v) for k, v in changes.items()}
    locked = [k for k in changes if k.lower().startswith(_LOCKED_PROPS)]
    if locked:
        raise ToolError(f"{', '.join(locked)} は AI からは変えられません。MCSM の画面で変えてもらってください。")
    if any("\n" in v or "\r" in v for v in changes.values()):
        raise ToolError("値は1行で指定してください")
    cur = s.core.call("GET", f"/servers/{_q(a['server'])}/settings")
    s.core.call("POST", f"/servers/{_q(a['server'])}/properties", {"changes": changes, "fingerprint": cur.get("fingerprint")})
    msg = "server.properties を変更しました: " + ", ".join(f"{k}={v}" for k, v in changes.items())
    return msg + ("\n稼働中なので、反映には再起動が必要です。" if cur.get("running") else "")


def t_backup(s: Server, a: dict) -> str:
    d = s.core.call("POST", f"/servers/{_q(a['server'])}/backups", {"note": str(a.get("note") or "AIが作成")})
    s.wait_job(d["job"]["id"])
    return "バックアップを作りました。"


def t_kill(s: Server, a: dict) -> str:
    s.confirm("強制終了", f"「{a['server']}」を強制終了します。保存されていないデータは失われます。")
    s.core.call("POST", f"/servers/{_q(a['server'])}/kill", {"confirm": True})
    return "強制終了しました。"


def t_restore(s: Server, a: dict) -> str:
    s.confirm("バックアップから復元", f"「{a['server']}」をバックアップ {a['backup_id']} の状態に戻します。今のワールドは上書きされます。")
    d = s.core.call("POST", f"/servers/{_q(a['server'])}/backups/restore", {"backup_id": a["backup_id"], "confirm_name": a["server"]})
    s.wait_job(d["job"]["id"])
    return "復元しました。"


def t_del_backup(s: Server, a: dict) -> str:
    s.confirm("バックアップを削除", f"「{a['server']}」のバックアップ {a['backup_id']} を削除します(ごみ箱へ)。")
    s.core.call("POST", f"/servers/{_q(a['server'])}/backups/{_q(a['backup_id'])}/delete", {"permanent": False})
    return "バックアップを削除しました(ごみ箱に移しました)。"


def t_reset_world(s: Server, a: dict) -> str:
    s.confirm("ワールドを作り直す", f"「{a['server']}」のワールド「{a['world']}」を作り直します。今のワールドは消えます。")
    body = {"world": a["world"], "confirm_name": a["server"], "seed": a.get("seed") or None}
    d = s.core.call("POST", f"/servers/{_q(a['server'])}/worlds/reset", body)
    s.wait_job(d["job"]["id"])
    return "ワールドを作り直しました。"


def t_delete_server(s: Server, a: dict) -> str:
    s.confirm("サーバーを削除", f"「{a['server']}」をフォルダごと削除します(ごみ箱へ)。ワールドも消えます。")
    d = s.core.call("POST", f"/servers/{_q(a['server'])}/delete", {"confirm_name": a["server"], "permanent": False})
    return "サーバーを削除しました(ごみ箱に移しました)。" if d.get("trashed", True) else "サーバーを削除しました。"


# ---------- 見る(追加) ----------
RANGES = {"10m": "600", "1h": "3600", "24h": "86400", "start": "start"}


def t_monitor(s: Server, a: dict) -> str:
    rng = RANGES.get(str(a.get("range") or "1h"), "3600")
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/metrics?range={rng}")
    if not d.get("summary"):
        return "この期間の記録はありません(サーバーが止まっていた、またはコアを起動したばかり)。"
    out = {"range": a.get("range") or "1h", "running": d.get("running"), "memory_limit_mb": d.get("xmx_mb"), **d["summary"]}
    if not d.get("tps_supported"):
        out.pop("tps", None)
    return "cpu は %、mem_mb は MB、tps は 20 が最高。now=今・avg=平均・max=最大・min=最小。\n" + _j(out)


def t_ports(s: Server, a: dict) -> str:
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/ports")
    keep = {
        "ports": [{k: p.get(k) for k in ("name", "port", "proto", "status")} for p in d.get("ports", [])],
        "upnp_auto_open": d.get("upnp"),
        "families": d.get("families"),
        "join_addresses": d.get("public"),
        "router": d.get("router"),
        "firewall": {k: (d.get("firewall") or {}).get(k) for k in ("state", "auto")},
        "last_external_check": d.get("external"),
    }
    return _j(keep)


def t_java(s: Server, _a: dict) -> str:
    d = s.core.call("GET", "/java/installs")
    return _j(d)


def _kind(s: Server, server: str) -> dict:
    return s.core.call("GET", f"/servers/{_q(server)}").get("kind") or {}


def t_list_plugins(s: Server, a: dict) -> str:
    k = _kind(s, a["server"])
    if k.get("key") == "bds":
        d = s.core.call("GET", f"/servers/{_q(a['server'])}/packs")
        row = ("file", "name", "version", "enabled", "warn")
        out = {
            "world": d.get("world"),
            "resource_packs": [{x: p.get(x) for x in row} for p in d.get("resource", [])],
            "behavior_packs": [{x: p.get(x) for x in row} for p in d.get("behavior", [])],
            "resource_pack_required": d.get("required"),
        }
        return "統合版公式のアドオン(file を set_plugin_enabled に使う)。\n" + _j(out)
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/plugins")
    if d.get("vanilla"):
        return "このサーバーはプラグイン・Mod を使えません(Vanilla)。"
    items = [{x: p.get(x) for x in ("file", "name", "version", "enabled")} for p in d.get("plugins", [])]
    srcs = ", ".join(d.get("sources") or []) or "なし"
    head = f"{d.get('addon_label') or 'プラグイン'}(file を set_plugin_enabled に使う)。検索先: {srcs}\n"
    return head + (_j(items) if items else "入っていません。")


def t_search_plugins(s: Server, a: dict) -> str:
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/plugins")
    srcs = list(d.get("sources") or [])
    if d.get("hangar") and "modrinth" in srcs:
        srcs.append("hangar")
    src = str(a.get("source") or (srcs[0] if srcs else ""))
    if src not in srcs:
        raise ToolError(f"このサーバーで使える検索先は {', '.join(srcs) or 'ありません(ファイルから入れてもらってください)'} です")
    q = urllib.parse.urlencode({"source": src, "q": str(a.get("query") or ""), "sort": "downloads"})
    r = s.core.call("GET", f"/servers/{_q(a['server'])}/market/search?{q}")
    rows = [
        {k: x.get(k) for k in ("id", "title", "description", "author", "downloads", "installed")} | {"source": src}
        for x in r.get("results", [])
    ]
    return (f"{len(rows)}件(install_plugin に source と id を使う)。\n" + _j(rows)) if rows else "見つかりませんでした。"


def t_list_worlds(s: Server, a: dict) -> str:
    return _j(s.core.call("GET", f"/servers/{_q(a['server'])}/worlds"))


def t_list_schedules(s: Server, a: dict) -> str:
    d = s.core.call("GET", f"/servers/{_q(a['server'])}/schedules")
    keep = ("id", "enabled", "kind_label", "summary", "when", "next_run", "last_ok", "last_result")
    rows = [{k: t.get(k) for k in keep} for t in d.get("tasks", [])]
    return _j(rows) if rows else "スケジュールはありません。"


def t_versions(s: Server, a: dict) -> str:
    t = str(a["server_type"])
    d = s.core.call("GET", f"/catalog/{_q(t)}?snapshots={'true' if a.get('include_snapshots') else 'false'}")
    vers = d.get("versions") if isinstance(d, dict) else d
    rows = [v.get("id") + ("" if v.get("stable", True) else "(開発版)") for v in (vers or [])][:60]
    return f"{t} のバージョン(新しい順、最大60):\n" + ", ".join(rows)


# ---------- プレイヤー ----------
PLAYER_ACTIONS = ("op", "deop", "whitelist_add", "whitelist_remove", "kick", "ban", "pardon", "ban_ip", "pardon_ip")


def t_player(s: Server, a: dict) -> str:
    act = str(a["action"])
    if act not in PLAYER_ACTIONS:
        raise ToolError(f"action は {', '.join(PLAYER_ACTIONS)} のどれかです")
    d = s.core.call(
        "POST", f"/servers/{_q(a['server'])}/players", {"action": act, "target": str(a["player"]), "reason": str(a.get("reason") or "")}
    )
    via = "コマンドで" if d.get("via") == "command" else "ファイルに書いて"
    return f"{a['player']} に {act} を行いました({via})。"


# ---------- プラグイン・Mod・アドオン ----------
def t_install_plugin(s: Server, a: dict) -> str:
    # 入れたものはサーバーの起動と同じ権限で動くので、利用者に確かめてもらう
    s.confirm(
        "プラグイン・Mod を入れる",
        f"「{a['server']}」に {a['source']} の {a['id']} を入れます。入れたものはサーバーを起動すると動きます。",
    )
    t = {"source": str(a["source"]), "id": str(a["id"])}
    if a.get("version"):
        t["version"] = str(a["version"])
    d = s.core.call("POST", f"/servers/{_q(a['server'])}/market/install", {"targets": [t]})
    j = s.wait_job(d["job"]["id"])
    return j.get("message") or "入れました。"


def t_plugin_enabled(s: Server, a: dict) -> str:
    on = bool(a["enabled"])
    k = _kind(s, a["server"])
    if k.get("key") == "bds":
        pk = str(a.get("pack_type") or "")
        if pk not in ("resource", "behavior"):
            raise ToolError("統合版公式のアドオンは pack_type に resource か behavior を指定してください")
        s.core.call("POST", f"/servers/{_q(a['server'])}/packs/toggle", {"kind": pk, "folder": str(a["file"]), "enabled": on})
    else:
        s.core.call("POST", f"/servers/{_q(a['server'])}/plugins/toggle", {"file": str(a["file"]), "enabled": on})
    return f"{a['file']} を{'有効' if on else '無効'}にしました。反映には再起動が必要です。"


def t_delete_plugin(s: Server, a: dict) -> str:
    s.confirm("プラグイン・アドオンを削除", f"「{a['server']}」の {a['file']} を削除します(ごみ箱へ)。")
    k = _kind(s, a["server"])
    if k.get("key") == "bds":
        pk = str(a.get("pack_type") or "")
        if pk not in ("resource", "behavior"):
            raise ToolError("統合版公式のアドオンは pack_type に resource か behavior を指定してください")
        s.core.call("POST", f"/servers/{_q(a['server'])}/packs/delete", {"kind": pk, "folder": str(a["file"])})
    else:
        s.core.call("POST", f"/servers/{_q(a['server'])}/plugins/delete", {"file": str(a["file"])})
    return f"{a['file']} を削除しました(ごみ箱へ)。"


# ---------- ワールド ----------
def t_switch_world(s: Server, a: dict) -> str:
    s.core.call("POST", f"/servers/{_q(a['server'])}/worlds/active", {"world": str(a["world"])})
    return f"使うワールドを「{a['world']}」にしました。次の起動から使われます。"


def t_new_world(s: Server, a: dict) -> str:
    s.core.call("POST", f"/servers/{_q(a['server'])}/worlds/new", {"world": str(a["world"]), "seed": str(a.get("seed") or "")})
    return f"新しいワールド「{a['world']}」を使う設定にしました。次の起動で作られます。"


# ---------- スケジュール ----------
DAY_KEYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _days(v) -> list[int]:
    if v in (None, "", "everyday"):
        return list(range(7))
    out = []
    for x in v if isinstance(v, list) else str(v).split(","):
        x = str(x).strip().lower()[:3]
        if x not in DAY_KEYS:
            raise ToolError("days は mon,tue,wed,thu,fri,sat,sun の組み合わせです(省略で毎日)")
        out.append(DAY_KEYS[x])
    return out


def t_add_schedule(s: Server, a: dict) -> str:
    if str(a["action"]) == "command" and not getattr(s, "perms", {}).get("command"):
        raise ToolError("コマンドのスケジュールを作るには「コマンド送信」の許可が要ります。")
    if "\n" in str(a.get("command") or "") or "\r" in str(a.get("command") or ""):
        raise ToolError("コマンドは1行で送ってください")
    body = {
        "kind": str(a["action"]),
        "time": str(a["time"]),
        "days": _days(a.get("days")),
        "command": str(a.get("command") or ""),
        "notify_min": int(a.get("notify_minutes") or 0),
        "only_empty": bool(a.get("only_when_empty")),
    }
    t = s.core.call("POST", f"/servers/{_q(a['server'])}/schedules", body)
    return f"スケジュールを追加しました(id: {t.get('id')})。"


def t_schedule_enabled(s: Server, a: dict) -> str:
    on = bool(a["enabled"])
    s.core.call("PUT", f"/servers/{_q(a['server'])}/schedules/{_q(str(a['id']))}", {"enabled": on})
    return f"スケジュール {a['id']} を{'有効' if on else '無効'}にしました。"


def t_delete_schedule(s: Server, a: dict) -> str:
    s.confirm("スケジュールを削除", f"「{a['server']}」のスケジュール {a['id']} を削除します。")
    s.core.call("DELETE", f"/servers/{_q(a['server'])}/schedules/{_q(str(a['id']))}")
    return "スケジュールを削除しました。"


# ---------- サーバーを作る ----------
AGREE = {
    "bds": "Minecraft の利用規約(EULA)とプライバシーポリシー",
    "powernukkitx": "PowerNukkitX のライセンス(LGPL-3.0)",
}
NO_AGREE = ("pocketmine", "waterdogpe", "velocity", "bungeecord")


def t_create_server(s: Server, a: dict) -> str:
    name, stype, ver = str(a["name"]).strip(), str(a["server_type"]), str(a["version"])
    j = s.core.call("GET", f"/java?version={_q(ver)}&type={_q(stype)}")
    java = (j.get("chosen") or {}).get("path")
    be = stype in ("bds", "pocketmine", "powernukkitx", "waterdogpe")
    needs_java = stype not in ("bds", "pocketmine")
    if needs_java and not java:
        raise ToolError(
            f"このサーバーに合う Java({j.get('download_major') or j.get('required') or ''})がありません。"
            "MCSMの「アプリ設定 > Java」でダウンロードしてもらってから、もう一度頼んでください。"
        )
    agree = AGREE.get(stype, "" if stype in NO_AGREE else "Minecraft EULA(利用規約)")
    # 利用規約への同意は、AIが代わりにしない: MCSMの画面で利用者に はい/いいえ を押してもらう
    text = f"AIが新しいサーバー「{name}」({stype} {ver})を作ろうとしています。"
    if agree:
        text += f"\n作るには {agree} への同意が必要です。読んで同意する場合だけ「はい」を押してください。"
    s.confirm("サーバーを作る", text)
    defaults = s.core.call("GET", "/create/defaults")
    port = int(a.get("port") or defaults.get("port_be" if be else "port") or (19132 if be else 25565))
    mem = int(a.get("memory_mb") or 2048)
    body = {
        "name": name,
        "server_type": stype,
        "version": ver,
        "port": port,
        "xmx_mb": mem,
        "xms_mb": min(1024, mem),
        "max_players": int(a.get("max_players") or 20),
        "motd": str(a.get("motd") or ""),
        "java_path": java if needs_java else None,
        "java_major": (j.get("chosen") or {}).get("major") if needs_java else None,
        "eula": True,  # 画面で利用者が同意した
        "prepare": "build" if stype in ("spigot", "craftbukkit") else "",  # Spigot は公式の BuildTools でビルド
    }
    d = s.core.call("POST", "/servers/create", body)
    s.wait_job(d["job"]["id"], timeout=1800)
    return f"サーバー「{name}」を作りました(ポート {port})。start_server で起動できます。"


TOOLS: tuple[Tool, ...] = (
    Tool(
        "list_servers",
        "サーバー一覧を見る",
        "read",
        "MCSMで管理しているサーバーの一覧(名前・状態・ポート・参加中のプレイヤー)。",
        {},
        (),
        t_list,
    ),
    Tool("get_server_status", "状態を見る", "read", "サーバー1台の詳しい状態(CPU・メモリ・稼働時間など)。", S, ("server",), t_status),
    Tool(
        "get_console_log",
        "ログを見る",
        "read",
        "コンソールの最近のログ。",
        S | {"lines": {"type": "integer", "description": "行数(1〜1000、初期値100)"}},
        ("server",),
        t_console,
    ),
    Tool("get_players", "プレイヤーを見る", "read", "参加中のプレイヤー・OP・ホワイトリスト・BAN。", S, ("server",), t_players),
    Tool("list_backups", "バックアップ一覧を見る", "read", "バックアップの一覧(id・作成日時・メモ)。", S, ("server",), t_backups),
    Tool("get_server_settings", "設定を見る", "read", "server.properties の値と起動設定。", S, ("server",), t_settings),
    Tool("start_server", "起動", "power", "サーバーを起動する。", S, ("server",), t_start),
    Tool("stop_server", "停止", "power", "サーバーを安全に停止する(保存してから止まる)。", S, ("server",), t_stop),
    Tool("restart_server", "再起動", "power", "サーバーを再起動する。", S, ("server",), t_restart),
    Tool(
        "send_command",
        "コマンド送信",
        "command",
        "稼働中のサーバーのコンソールにコマンドを送る(先頭の / は不要)。例: say こんにちは / whitelist add Steve",
        S | {"command": {"type": "string", "description": "送るコマンド(1行)"}},
        ("server", "command"),
        t_command,
    ),
    Tool(
        "set_server_properties",
        "設定を変更",
        "settings",
        'server.properties の項目を変える。例: {"difficulty": "hard", "max-players": "10"}',
        S | {"changes": {"type": "object", "description": "{項目名: 値}", "additionalProperties": {"type": "string"}}},
        ("server", "changes"),
        t_set_props,
    ),
    Tool(
        "create_backup",
        "バックアップ作成",
        "backup",
        "バックアップを作る(終わるまで待つ)。",
        S | {"note": {"type": "string", "description": "メモ(省略可)"}},
        ("server",),
        t_backup,
    ),
    Tool(
        "get_monitor",
        "モニターを見る",
        "read",
        "メモリ・CPU・プレイヤー数・TPS の今・平均・最大・最小。",
        S | {"range": {"type": "string", "enum": list(RANGES), "description": "期間(10m / 1h / 24h / start=起動してから、初期値 1h)"}},
        ("server",),
        t_monitor,
    ),
    Tool(
        "get_ports", "ポートを見る", "read", "使うポート・開いているか・参加用のアドレス・ファイアウォールの状態。", S, ("server",), t_ports
    ),
    Tool("list_java", "Java を見る", "read", "PCにある Java と、MCSM がダウンロードした Java。", {}, (), t_java),
    Tool(
        "list_plugins",
        "プラグイン一覧を見る",
        "read",
        "入っているプラグイン・Mod(統合版公式はリソースパック・ビヘイビアーパック)の一覧と有効/無効。",
        S,
        ("server",),
        t_list_plugins,
    ),
    Tool(
        "search_plugins",
        "プラグインを探す",
        "read",
        "このサーバーで使えるプラグイン・Mod を探す(Modrinth・Hangar・Poggit)。統合版公式のアドオンは探せない。",
        S
        | {
            "query": {"type": "string", "description": "探す言葉(空なら人気のもの)"},
            "source": {"type": "string", "enum": ["modrinth", "hangar", "poggit"], "description": "検索先(省略で自動)"},
        },
        ("server",),
        t_search_plugins,
    ),
    Tool("list_worlds", "ワールド一覧を見る", "read", "ワールドの一覧と、いま使っているワールド。", S, ("server",), t_list_worlds),
    Tool(
        "list_schedules",
        "スケジュールを見る",
        "read",
        "スケジュール(起動・停止・再起動・コマンド)の一覧。",
        S,
        ("server",),
        t_list_schedules,
    ),
    Tool(
        "list_versions",
        "バージョン一覧を見る",
        "read",
        "サーバーを作るときに選べるバージョン。",
        {
            "server_type": {"type": "string", "enum": list(SERVER_TYPES), "description": "サーバーの種類"},
            "include_snapshots": {"type": "boolean", "description": "開発版・プレビュー版も出す"},
        },
        ("server_type",),
        t_versions,
    ),
    Tool(
        "manage_player",
        "プレイヤー管理",
        "players",
        "OP・ホワイトリスト・キック・BAN。止まっているサーバーはファイルに書く(キックは不可)。統合版公式に BAN はない。",
        S
        | {
            "action": {"type": "string", "enum": list(PLAYER_ACTIONS)},
            "player": {"type": "string", "description": "プレイヤー名(ban_ip・pardon_ip は IP アドレス)"},
            "reason": {"type": "string", "description": "理由(キック・BAN、省略可)"},
        },
        ("server", "action", "player"),
        t_player,
    ),
    Tool(
        "install_plugin",
        "プラグインを入れる",
        "addons",
        "search_plugins で見つけたものを入れる(このサーバーに合うバージョンを自動で選び、ハッシュを確かめる)。反映は再起動から。",
        S
        | {
            "source": {"type": "string", "enum": ["modrinth", "hangar", "poggit"]},
            "id": {"type": "string", "description": "search_plugins の id"},
            "version": {"type": "string", "description": "バージョン(省略で自動)"},
        },
        ("server", "source", "id"),
        t_install_plugin,
    ),
    Tool(
        "set_plugin_enabled",
        "プラグインの有効/無効",
        "addons",
        "プラグイン・Mod・アドオンを有効/無効にする(list_plugins の file)。反映は再起動から。",
        S
        | {
            "file": {"type": "string", "description": "list_plugins の file"},
            "enabled": {"type": "boolean"},
            "pack_type": {"type": "string", "enum": ["resource", "behavior"], "description": "統合版公式のアドオンのときだけ"},
        },
        ("server", "file", "enabled"),
        t_plugin_enabled,
    ),
    Tool(
        "switch_world",
        "ワールドの切り替え",
        "worlds",
        "使うワールドを切り替える(list_worlds の名前。次の起動から)。",
        S | {"world": {"type": "string"}},
        ("server", "world"),
        t_switch_world,
    ),
    Tool(
        "new_world",
        "新しいワールド",
        "worlds",
        "新しいワールドを使う設定にする(今のワールドは残る。次の起動で作られる)。",
        S
        | {"world": {"type": "string", "description": "新しいワールドの名前"}, "seed": {"type": "string", "description": "シード(省略可)"}},
        ("server", "world"),
        t_new_world,
    ),
    Tool(
        "add_schedule",
        "スケジュール追加",
        "schedule",
        "決まった時間に起動・停止・再起動・コマンドをする予定を足す。",
        S
        | {
            "action": {"type": "string", "enum": ["start", "stop", "restart", "command"]},
            "time": {"type": "string", "description": "時刻 HH:MM(24時間)"},
            "days": {"type": "string", "description": "曜日 mon,tue,wed,thu,fri,sat,sun をカンマで(省略で毎日)"},
            "command": {"type": "string", "description": "action が command のときのコマンド"},
            "notify_minutes": {"type": "integer", "enum": [0, 1, 5, 10, 30], "description": "停止・再起動の前のチャット通知(分前)"},
            "only_when_empty": {"type": "boolean", "description": "停止・再起動をプレイヤーがいないときだけにする"},
        },
        ("server", "action", "time"),
        t_add_schedule,
    ),
    Tool(
        "set_schedule_enabled",
        "スケジュールの有効/無効",
        "schedule",
        "スケジュールを有効/無効にする(list_schedules の id)。",
        S | {"id": {"type": "string"}, "enabled": {"type": "boolean"}},
        ("server", "id", "enabled"),
        t_schedule_enabled,
    ),
    Tool(
        "create_server",
        "サーバーを作る",
        "create",
        "新しいサーバーを作る(終わるまで待つ)。利用規約への同意は MCSM の画面で利用者が行う。"
        "Java がないときは作らない(MCSM で Java を入れてもらう)。",
        {
            "name": {"type": "string", "description": "サーバー名(フォルダ名にもなる)"},
            "server_type": {"type": "string", "enum": list(SERVER_TYPES)},
            "version": {"type": "string", "description": "list_versions のバージョン"},
            "port": {"type": "integer", "description": "ポート(省略で空いている番号)"},
            "memory_mb": {"type": "integer", "description": "最大メモリ MB(初期値 2048)"},
            "max_players": {"type": "integer", "description": "最大人数(初期値 20)"},
            "motd": {"type": "string", "description": "サーバー一覧に出る説明(省略可)"},
        },
        ("name", "server_type", "version"),
        t_create_server,
    ),
    Tool(
        "delete_plugin",
        "プラグイン削除",
        "danger",
        "プラグイン・Mod・アドオンを削除する(ごみ箱へ)。MCSMの画面で利用者の確認が必要。",
        S
        | {
            "file": {"type": "string", "description": "list_plugins の file"},
            "pack_type": {"type": "string", "enum": ["resource", "behavior"], "description": "統合版公式のアドオンのときだけ"},
        },
        ("server", "file"),
        t_delete_plugin,
    ),
    Tool(
        "delete_schedule",
        "スケジュール削除",
        "danger",
        "スケジュールを削除する。MCSMの画面で利用者の確認が必要。",
        S | {"id": {"type": "string"}},
        ("server", "id"),
        t_delete_schedule,
    ),
    Tool("kill_server", "強制終了", "danger", "応答しないサーバーを強制終了する。MCSMの画面で利用者の確認が必要。", S, ("server",), t_kill),
    Tool(
        "restore_backup",
        "バックアップから復元",
        "danger",
        "バックアップの状態に戻す(サーバーは止めておく)。MCSMの画面で利用者の確認が必要。",
        S | {"backup_id": {"type": "string", "description": "list_backups の id"}},
        ("server", "backup_id"),
        t_restore,
    ),
    Tool(
        "delete_backup",
        "バックアップ削除",
        "danger",
        "バックアップを削除する(ごみ箱へ)。MCSMの画面で利用者の確認が必要。",
        S | {"backup_id": {"type": "string", "description": "list_backups の id"}},
        ("server", "backup_id"),
        t_del_backup,
    ),
    Tool(
        "reset_world",
        "ワールドの作り直し",
        "danger",
        "ワールドを作り直す(サーバーは止めておく)。MCSMの画面で利用者の確認が必要。",
        S
        | {
            "world": {"type": "string", "description": "ワールドのフォルダ名(多くは world)"},
            "seed": {"type": "string", "description": "シード(省略可)"},
        },
        ("server", "world"),
        t_reset_world,
    ),
    Tool(
        "delete_server",
        "サーバー削除",
        "danger",
        "サーバーをフォルダごと削除する(ごみ箱へ)。MCSMの画面で利用者の確認が必要。",
        S,
        ("server",),
        t_delete_server,
    ),
)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    client = ""
    if "--client" in argv:
        i = argv.index("--client")
        client = argv[i + 1] if i + 1 < len(argv) else ""
    Server(client).serve(sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
