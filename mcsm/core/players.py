"""プレイヤー管理(設計書 14-4)。オンライン一覧の読み取りと、ops/whitelist/BAN の読み書き。

- 稼働中はサーバーへコマンドを送る(サーバー自身がファイルを書くので食い違わない)
- 停止中は JSON を直接書く。名前 → UUID は Mojang の公開APIで引く
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
from pathlib import Path

import httpx

from .sources import TIMEOUT, USER_AGENT

PROFILE_API = os.environ.get("MCSM_PROFILE_API", "https://api.mojang.com/users/profiles/minecraft")

NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")
IP_RE = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$|^[0-9A-Fa-f:]{2,39}$")

# ログ: 「Steve joined the game」「Steve left the game」(Vanilla/Paper共通。メッセージ部分に対して照合)
JOINED = re.compile(r"^([A-Za-z0-9_]{1,16}) joined the game$")
LEFT = re.compile(r"^([A-Za-z0-9_]{1,16}) left the game$")
# list の返答: 「There are 2 of a max of 20 players online: Steve, Alex」
LIST = re.compile(r"^There are \d+ of a max(?: of)? \d+ players online:\s*(.*)$")

FILES = {
    "ops": "ops.json",
    "whitelist": "whitelist.json",
    "bans": "banned-players.json",
    "ipbans": "banned-ips.json",
}


class PlayerError(Exception):
    pass


# 統合版(Xbox のゲーマータグ): 英数字と空白。最初と最後は空白にできない
BE_NAME_RE = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9_ ]{0,14}[A-Za-z0-9_])?$")
# 統合版公式: 「Player connected: Steve, xuid: 2535…」「Player disconnected: Steve, xuid: …, pfid: …」
BDS_CONNECTED = re.compile(r"^Player connected:\s*(?P<name>.+?),\s*xuid:\s*(?P<xuid>\d*)")
BDS_DISCONNECTED = re.compile(r"^Player disconnected:\s*(?P<name>.+?),\s*xuid:")
BE_JOINED = re.compile(r"^(.{1,32}?) joined the game$")
BE_LEFT = re.compile(r"^(.{1,32}?) left the game$")


def valid_name(name: str, style: str | None = "je") -> bool:
    if style in ("bds", "txt"):
        return bool(BE_NAME_RE.match(name or ""))
    return bool(NAME_RE.match(name or ""))


def clean_reason(reason: str | None) -> str:
    r = (reason or "").replace("\r", " ").replace("\n", " ").strip()
    return r[:100]


def parse_presence(message: str, style: str | None = "je") -> tuple[str, str] | None:
    """('join'|'leave', 名前) か None。"""
    if style == "bds":
        m = BDS_CONNECTED.match(message)
        if m:
            return ("join", m.group("name").strip())
        m = BDS_DISCONNECTED.match(message)
        return ("leave", m.group("name").strip()) if m else None
    if style == "txt":
        m = BE_JOINED.match(message)
        if m:
            return ("join", m.group(1))
        m = BE_LEFT.match(message)
        return ("leave", m.group(1)) if m else None
    m = JOINED.match(message)
    if m:
        return ("join", m.group(1))
    m = LEFT.match(message)
    if m:
        return ("leave", m.group(1))
    return None


def parse_list(message: str) -> list[str] | None:
    m = LIST.match(message)
    if not m:
        return None
    names = [n.strip() for n in m.group(1).split(",") if n.strip()]
    # Paperは「default: Steve」のようにグループ名を付けることがある
    return [n.split(":")[-1].strip() for n in names if valid_name(n.split(":")[-1].strip())]


# ---------------- ファイル ----------------
def _read(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise PlayerError(f"{path.name} を読めませんでした。ファイルが壊れている可能性があります。") from e
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _write(path: Path, items: list[dict]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_lists(server_dir: Path) -> dict[str, list[dict]]:
    out = {}
    for key, fn in FILES.items():
        items = _read(Path(server_dir) / fn)
        if key == "ipbans":
            out[key] = [{"ip": i.get("ip", ""), "reason": i.get("reason", "")} for i in items]
        else:
            out[key] = [{"name": i.get("name", ""), "uuid": i.get("uuid", ""), "reason": i.get("reason", "")} for i in items]
    return out


def lookup_uuid(name: str) -> tuple[str, str]:
    """(正しい表記の名前, ハイフン付きUUID)。見つからない・つながらないときは PlayerError。"""
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT) as c:
            r = c.get(f"{PROFILE_API}/{name}")
    except httpx.HTTPError as e:
        raise PlayerError("プレイヤー名を確認できませんでした(ネットにつながりません)。サーバーを起動してから追加してください。") from e
    if r.status_code in (204, 404):
        raise PlayerError(f"「{name}」というプレイヤー名は見つかりませんでした。")
    if r.status_code >= 400:
        raise PlayerError("プレイヤー名を確認できませんでした。時間をおいて試すか、サーバーを起動してから追加してください。")
    try:
        d = r.json()
        raw = d["id"].replace("-", "")
        uuid = f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:32]}"
        return d.get("name", name), uuid
    except (ValueError, KeyError, TypeError) as e:
        raise PlayerError("プレイヤー名の確認結果を読めませんでした。") from e


def _now() -> str:
    return _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def apply_offline(server_dir: Path, action: str, name: str, reason: str = "", lookup=lookup_uuid) -> None:
    """停止中の変更。ファイルを直接書き換える。"""
    d = Path(server_dir)
    if action in ("ban_ip", "pardon_ip"):
        path = d / FILES["ipbans"]
        items = _read(path)
        items = [i for i in items if i.get("ip") != name]
        if action == "ban_ip":
            items.append(
                {"ip": name, "created": _now(), "source": "MCSM", "expires": "forever", "reason": reason or "Banned by an operator."}
            )
        _write(path, items)
        return
    file_key = {
        "op": "ops",
        "deop": "ops",
        "whitelist_add": "whitelist",
        "whitelist_remove": "whitelist",
        "ban": "bans",
        "pardon": "bans",
    }.get(action)
    if file_key is None:
        raise PlayerError("サーバーが止まっているときは、この操作はできません。")
    path = d / FILES[file_key]
    items = _read(path)
    removing = action in ("deop", "whitelist_remove", "pardon")
    if removing:
        new = [i for i in items if str(i.get("name", "")).lower() != name.lower()]
        if len(new) == len(items):
            raise PlayerError(f"「{name}」はリストにありません。")
        _write(path, new)
        return
    if any(str(i.get("name", "")).lower() == name.lower() for i in items):
        return  # すでにある
    real, uuid = lookup(name)
    if action == "op":
        items.append({"uuid": uuid, "name": real, "level": 4, "bypassesPlayerLimit": False})
    elif action == "whitelist_add":
        items.append({"uuid": uuid, "name": real})
    else:  # ban
        items.append(
            {
                "uuid": uuid,
                "name": real,
                "created": _now(),
                "source": "MCSM",
                "expires": "forever",
                "reason": reason or "Banned by an operator.",
            }
        )
    _write(path, items)


def command_for(action: str, name: str, reason: str = "") -> str:
    """稼働中に送るコマンド。名前は必ず検証済みのものを渡す。"""
    r = f" {reason}" if reason else ""
    return {
        "op": f"op {name}",
        "deop": f"deop {name}",
        "whitelist_add": f"whitelist add {name}",
        "whitelist_remove": f"whitelist remove {name}",
        "ban": f"ban {name}{r}",
        "pardon": f"pardon {name}",
        "kick": f"kick {name}{r}",
        "ban_ip": f"ban-ip {name}{r}",
        "pardon_ip": f"pardon-ip {name}",
    }[action]


ACTIONS = ("op", "deop", "whitelist_add", "whitelist_remove", "ban", "pardon", "kick", "ban_ip", "pardon_ip")


# ================= 統合版 =================
# 統合版公式(BDS): allowlist.json(名前・xuid)と permissions.json(xuid と権限)。BAN はない。
# PocketMine-MP・PowerNukkitX: ops.txt・white-list.txt(1行に1人、小文字)。BAN は起動中にコマンドで。
XUIDS = ".manager/xuids.json"


def record_xuid(server_dir: Path, name: str, xuid: str) -> None:
    """入ってきた人の xuid を覚える(止まっているときに OP にするのに使う)。"""
    if not xuid:
        return
    path = Path(server_dir) / XUIDS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    if data.get(name) == xuid:
        return
    data[name] = xuid
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def known_xuids(server_dir: Path) -> dict[str, str]:
    try:
        data = json.loads((Path(server_dir) / XUIDS).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def xuid_for(server_dir: Path, name: str) -> str | None:
    """名前 → xuid。覚えたもの・allowlist.json の順に探す(大文字小文字は区別しない)。"""
    low = name.lower()
    for k, v in known_xuids(server_dir).items():
        if k.lower() == low and v:
            return v
    for i in _read(Path(server_dir) / "allowlist.json"):
        if str(i.get("name", "")).lower() == low and i.get("xuid"):
            return str(i["xuid"])
    return None


def _txt(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise PlayerError(f"{path.name} を読めませんでした。") from e
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def _write_txt(path: Path, names: list[str]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(f"{n}\n" for n in names), encoding="utf-8")
    os.replace(tmp, path)


def _be_bans(d: Path) -> tuple[list[dict], list[dict]]:
    """PocketMine は banned-players.txt(名前|日時|…|理由)、PowerNukkitX は banned-players.json。"""

    def rows(stem: str, field: str) -> list[dict]:
        out = []
        for ln in _txt(d / f"{stem}.txt"):
            parts = ln.split("|")
            out.append({field: parts[0], "reason": parts[4] if len(parts) > 4 else ""})
        for i in _read(d / f"{stem}.json"):
            out.append({field: str(i.get("name", "")), "reason": str(i.get("reason", ""))})
        return out

    names = [{"name": r["name"], "uuid": "", "reason": r["reason"]} for r in rows("banned-players", "name")]
    ips = [{"ip": r["ip"], "reason": r["reason"]} for r in rows("banned-ips", "ip")]
    return names, ips


def read_lists_be(server_dir: Path, style: str) -> dict[str, list[dict]]:
    d = Path(server_dir)
    if style == "bds":
        names = {v: k for k, v in known_xuids(d).items()}
        allow = _read(d / "allowlist.json")
        for i in allow:
            if i.get("xuid") and i.get("name"):
                names.setdefault(str(i["xuid"]), str(i["name"]))
        ops = [
            {
                "name": names.get(str(i.get("xuid", "")), f"xuid {i.get('xuid', '')}"),
                "uuid": str(i.get("xuid", "")),
                "reason": i.get("permission", ""),
            }
            for i in _read(d / "permissions.json")
            if i.get("permission") == "operator"
        ]
        wl = [{"name": str(i.get("name", "")), "uuid": str(i.get("xuid", "")), "reason": ""} for i in allow]
        return {"ops": ops, "whitelist": wl, "bans": [], "ipbans": []}
    bans, ipbans = _be_bans(d)
    return {
        "ops": [{"name": n, "uuid": "", "reason": ""} for n in _txt(d / "ops.txt")],
        "whitelist": [{"name": n, "uuid": "", "reason": ""} for n in _txt(d / "white-list.txt")],
        "bans": bans,
        "ipbans": ipbans,
    }


def apply_offline_be(server_dir: Path, style: str, action: str, name: str) -> None:
    d = Path(server_dir)
    low = name.lower()
    if style == "bds":
        if action in ("whitelist_add", "whitelist_remove"):
            path = d / "allowlist.json"
            items = _read(path)
            exists = any(str(i.get("name", "")).lower() == low for i in items)
            if action == "whitelist_add":
                if not exists:
                    entry = {"ignoresPlayerLimit": False, "name": name}
                    x = xuid_for(d, name)
                    if x:
                        entry["xuid"] = x
                    items.append(entry)
                    _write(path, items)
                return
            if not exists:
                raise PlayerError(f"「{name}」はリストにありません。")
            _write(path, [i for i in items if str(i.get("name", "")).lower() != low])
            return
        if action in ("op", "deop"):
            xuid = xuid_for(d, name)
            if not xuid:
                raise PlayerError(
                    f"「{name}」はまだこのサーバーに入ったことがないので、OPにできません"
                    "(統合版は Xbox の ID が必要です)。一度入ってもらってから設定してください。"
                )
            path = d / "permissions.json"
            items = [i for i in _read(path) if str(i.get("xuid", "")) != xuid]
            if action == "op":
                items.append({"permission": "operator", "xuid": xuid})
            _write(path, items)
            return
        raise PlayerError("統合版公式サーバーには BAN の仕組みがありません(キックか許可リストを使ってください)。")
    file = {"op": "ops.txt", "deop": "ops.txt", "whitelist_add": "white-list.txt", "whitelist_remove": "white-list.txt"}.get(action)
    if file is None:
        raise PlayerError("BAN は、サーバーを起動してから行ってください。")
    path = d / file
    names = _txt(path)
    if action in ("op", "whitelist_add"):
        if low not in (n.lower() for n in names):
            _write_txt(path, [*names, low])
        return
    new = [n for n in names if n.lower() != low]
    if len(new) == len(names):
        raise PlayerError(f"「{name}」はリストにありません。")
    _write_txt(path, new)


def command_for_be(style: str, action: str, name: str, reason: str = "") -> str:
    """統合版のコマンド。空白のある名前は "" で囲む。"""
    q = f'"{name}"' if " " in name else name
    r = f" {reason}" if reason else ""
    if style == "bds":
        cmd = {
            "op": f"op {q}",
            "deop": f"deop {q}",
            "whitelist_add": f"allowlist add {q}",
            "whitelist_remove": f"allowlist remove {q}",
            "kick": f"kick {q}{r}",
        }.get(action)
        if cmd is None:
            raise PlayerError("統合版公式サーバーには BAN の仕組みがありません(キックか許可リストを使ってください)。")
        return cmd
    return command_for(action, q, reason)
