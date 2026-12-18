"""Web版のアカウントと端末。

流れ(ユーザー指定):
    1. PC で招待リンク(QR)を作る
    2. Web でアカウントを作る(名前とパスワード)
    3. PC で許可する(このとき役割とサーバーを決める)
新しい端末でログインしたときも、最初の1回だけ PC で許可する。

- パスワードは scrypt のハッシュだけを持つ
- 端末ごとにランダムなトークン(クッキー)。保存するのはハッシュだけ
- 許可の画面には6桁の確認コードを出し、端末の画面と見比べてもらう(なりすまし対策)
- ログインを何度も間違えたら、しばらく止める
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from .tailscale import in_tailnet

ROLES = {"admin": "管理者", "operator": "オペレーター", "viewer": "見るだけ"}
NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")
MIN_PASSWORD = 8
INVITE_TTL = 24 * 3600
PENDING_TTL = 5 * 60
FAIL_LIMIT = 5  # 同じ IP から同じ名前でこれだけ間違えたら
FAIL_LOCK = 5 * 60  # この間ログインを止める(秒)
IP_FAIL_LIMIT = 20  # 1つの IP からの間違い(いろいろな名前を試すのを止める)
NAME_FAIL_LIMIT = 30  # 1つの名前への間違い(いろいろな IP からの総当たり用。本人を締め出しにくいよう多め)
MAX_FAIL_KEYS = 10_000  # 覚えておく数の上限(大量の名前を送られてもメモリが増え続けないように)
MAX_PASSWORD = 256  # 長すぎるパスワードは計算させない
SESSION_IDLE = 60 * 24 * 3600  # これだけ使われなかった端末はログインし直し(なくしたスマホなど)
_DUMMY_PW = "scrypt$" + "00" * 16 + "$" + "00" * 32  # ない名前でも同じだけ時間をかける(名前を当てられないように)


class AuthError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def is_internet(ip: str) -> bool:
    """家の外の IP か。LAN・Tailscale・おかしな値は False(IP BAN に入れない)。"""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or in_tailnet(ip))


def hash_password(pw: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    d = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${d.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        kind, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        return hmac.compare_digest(hash_password(pw, bytes.fromhex(salt)).split("$")[2], digest)
    except (ValueError, TypeError):
        return False


def device_label(ua: str) -> str:
    """User-Agent から「Android・Chrome」のような名前。"""
    ua = ua or ""
    if ua.startswith("MCSM-Android"):
        model = re.sub(r"[^A-Za-z0-9 ._-]", "", ua.partition("(")[2].partition(")")[0]).strip()[:40]  # 画面で HTML として読まれないように
        return f"MCSMアプリ({model})" if model else "MCSMアプリ"
    os_ = (
        "iPhone"
        if "iPhone" in ua
        else "iPad"
        if "iPad" in ua
        else "Android"
        if "Android" in ua
        else "Windows"
        if "Windows" in ua
        else "Mac"
        if "Mac OS" in ua
        else "Linux"
        if "Linux" in ua
        else "不明"
    )
    br = (
        "Edge"
        if "Edg/" in ua
        else "Firefox"
        if "Firefox" in ua
        else "Chrome"
        if "Chrome" in ua or "CriOS" in ua
        else "Safari"
        if "Safari" in ua
        else "ブラウザ"
    )
    return f"{os_}・{br}"


class WebAuth:
    """アカウント・端末・招待・許可待ちを1つのファイル(web/accounts.json)に持つ。"""

    def __init__(self, folder: Path, clock=time.time) -> None:
        self.dir = Path(folder)
        self.path = self.dir / "accounts.json"
        self.clock = clock
        self._lock = threading.RLock()
        self._fails: dict[str, list[float]] = {}  # IP・名前 → 間違えた時刻
        self.on_pending = None  # 許可待ちができたら呼ぶ(GUIに知らせる)
        self.data = self._load()

    # ---- 保存 ----
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for k in ("accounts", "devices", "invites", "pending", "bans"):
                    d.setdefault(k, [])
                d.setdefault("config", {})
                return d
        except (OSError, ValueError):
            pass
        return {"config": {}, "accounts": [], "devices": [], "invites": [], "pending": [], "bans": []}

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def _gc(self) -> None:
        now = self.clock()
        self.data["invites"] = [i for i in self.data["invites"] if i["expires"] > now and not i.get("used")]
        self.data["pending"] = [p for p in self.data["pending"] if p["expires"] > now]
        # 許可されないまま期限が切れたアカウント・端末は消す
        live_acc = {p["account"] for p in self.data["pending"]}
        self.data["accounts"] = [a for a in self.data["accounts"] if a["approved"] or a["id"] in live_acc]
        acc_ids = {a["id"] for a in self.data["accounts"]}
        live_dev = {p["device"] for p in self.data["pending"]}
        self.data["devices"] = [d for d in self.data["devices"] if d["account"] in acc_ids and (d["approved"] or d["id"] in live_dev)]

    # ---- 設定(PCの画面から) ----
    def config(self) -> dict:
        c = self.data["config"]
        return {"enabled": bool(c.get("enabled", False)), "port": int(c.get("port", 8790))}

    def set_config(self, enabled: bool | None = None, port: int | None = None) -> dict:
        with self._lock:
            if port is not None:
                if not 1024 <= int(port) <= 65535:
                    raise AuthError("bad_port", "ポートは 1024〜65535 にしてください")
                self.data["config"]["port"] = int(port)
            if enabled is not None:
                self.data["config"]["enabled"] = bool(enabled)
            self._save()
            return self.config()

    # ---- 招待 ----
    def create_invite(self, role: str = "viewer", servers: list[str] | str = (), hours: int = 24) -> str:
        """招待のトークン(URL に入れる)。役割と見えるサーバーを持つ。1人だけ。"""
        if role not in ROLES:
            raise AuthError("invalid", "役割が正しくありません")
        if not isinstance(hours, int) or not 1 <= hours <= 168:
            raise AuthError("invalid", "有効期間は1〜168時間にしてください")
        token = secrets.token_urlsafe(18)
        keep = "*" if servers == "*" else [str(s) for s in servers]
        with self._lock:
            self._gc()
            self.data["invites"].append(
                {"hash": _h(token), "expires": self.clock() + hours * 3600, "used": False, "role": role, "servers": keep}
            )
            self._save()
        return token

    def _invite(self, token: str) -> dict | None:
        return next((i for i in self.data["invites"] if hmac.compare_digest(i["hash"], _h(token or ""))), None)

    def invite_info(self, token: str, device_token: str | None = None, hw: str = "") -> dict:
        with self._lock:
            self._refuse_banned(device_token, hw)
            self._gc()
            inv = self._invite(token)
            if inv is None:
                return {"ok": False}
            role = inv.get("role", "viewer")
            return {"ok": True, "role": role, "role_label": ROLES[role], "expires": inv["expires"]}

    def invite_ok(self, token: str, device_token: str | None = None, hw: str = "") -> bool:
        return self.invite_info(token, device_token, hw)["ok"]

    # ---- 失敗の数え方 ----
    def _check_fails(self, key: str, limit: int = FAIL_LIMIT) -> None:
        now = self.clock()
        fails = [t for t in self._fails.get(key, []) if now - t < FAIL_LOCK]
        if fails:
            self._fails[key] = fails
        else:
            self._fails.pop(key, None)
        if len(fails) >= limit:
            wait = int(FAIL_LOCK - (now - fails[0])) // 60 + 1
            raise AuthError("locked", f"何度も間違えたので、{wait}分ほど待ってから試してください")

    def _fail(self, key: str) -> None:
        if key not in self._fails and len(self._fails) >= MAX_FAIL_KEYS:
            now = self.clock()
            self._fails = {k: v for k, v in self._fails.items() if v and now - v[-1] < FAIL_LOCK}
            while len(self._fails) >= MAX_FAIL_KEYS:  # それでも多ければ古いものから捨てる
                self._fails.pop(next(iter(self._fails)))
        self._fails.setdefault(key, []).append(self.clock())

    def _fail_keys(self, name: str, ip: str) -> list[tuple[str, int]]:
        # 名前だけで止めると、だれでも本人を締め出せる。IP と名前の組で数え、名前だけの上限は多めにする
        n = (name or "").lower()
        return [(f"pair:{ip}:{n}", FAIL_LIMIT), (f"ip:{ip}", IP_FAIL_LIMIT), (f"name:{n}", NAME_FAIL_LIMIT)]

    # ---- 端末と許可待ち ----
    def _new_device(self, account_id: str, ua: str, ip: str, hw: str = "") -> tuple[dict, str]:
        token = secrets.token_urlsafe(32)
        dev = {
            "id": secrets.token_hex(6),
            "account": account_id,
            "hash": _h(token),
            "label": device_label(ua),
            "ip": ip,
            "created": self.clock(),
            "last_seen": self.clock(),
            "approved": False,
            "session": True,
            "hw": (hw or "")[:64],  # アプリの端末の印(BAN 用)
        }
        self.data["devices"].append(dev)
        return dev, token

    def _new_pending(self, kind: str, account: dict, dev: dict) -> dict:
        p = {
            "id": secrets.token_hex(6),
            "kind": kind,  # account(新しいアカウント)/ device(新しい端末)
            "account": account["id"],
            "device": dev["id"],
            "name": account["name"],
            "label": dev["label"],
            "ip": dev["ip"],
            "code": f"{secrets.randbelow(1_000_000):06d}",
            "expires": self.clock() + PENDING_TTL,
        }
        self.data["pending"].append(p)
        return p

    def _notify(self, p: dict) -> None:
        if self.on_pending:
            try:
                self.on_pending(self.public_pending(p))
            except Exception:
                pass

    @staticmethod
    def public_pending(p: dict) -> dict:
        return {k: p[k] for k in ("id", "kind", "account", "name", "label", "ip", "code", "expires")}

    @staticmethod
    def _check_name_pw(name: str, password: str) -> None:
        if not NAME_RE.match(name or ""):
            raise AuthError("bad_name", "名前は英数字と _ の3〜16文字にしてください")
        WebAuth._check_pw(password)

    @staticmethod
    def _check_pw(password: str) -> None:
        if len(password or "") < MIN_PASSWORD:
            raise AuthError("bad_password", f"パスワードは{MIN_PASSWORD}文字以上にしてください")
        if len(password) > MAX_PASSWORD:
            raise AuthError("bad_password", f"パスワードは{MAX_PASSWORD}文字以内にしてください")

    def _name_taken(self, name: str) -> bool:
        return any(a["name"].lower() == name.lower() for a in self.data["accounts"])

    def signup(
        self, invite: str, name: str, password: str, ua: str, ip: str, device_token: str | None = None, hw: str = ""
    ) -> tuple[str, dict]:
        """招待からアカウントを作る。(端末のトークン, 許可待ち)を返す。"""
        self._check_name_pw(name, password)
        with self._lock:
            self._refuse_banned(device_token, hw)
            self._gc()
            inv = self._invite(invite)
            if inv is None:
                raise AuthError("bad_invite", "招待リンクが使えません(期限切れ・使用済み)。PC でもう一度作ってもらってください")
            if self._name_taken(name):
                raise AuthError("name_taken", "その名前はもう使われています")
            inv["used"] = True
            acc = {
                "id": secrets.token_hex(6),
                "name": name,
                "pw": hash_password(password),
                "approved": False,
                "created": self.clock(),
            }
            self._set_role(acc, inv.get("role", "viewer"), inv.get("servers", []))
            self.data["accounts"].append(acc)
            dev, token = self._new_device(acc["id"], ua, ip, hw)
            p = self._new_pending("account", acc, dev)
            self._save()
        self._notify(p)
        return token, self.public_pending(p)

    def login(
        self, name: str, password: str, device_token: str | None, ua: str, ip: str, hw: str = ""
    ) -> tuple[str, dict | None]:
        """(端末のトークン, 許可待ち)。許可済みの端末なら許可待ちは None。"""
        if not NAME_RE.match(name or "") or len(password or "") > MAX_PASSWORD:
            raise AuthError("bad_login", "名前かパスワードが違います")
        with self._lock:
            keys = self._fail_keys(name, ip)
            for key, limit in keys:
                self._check_fails(key, limit)
            self._gc()
            acc = next((a for a in self.data["accounts"] if a["name"].lower() == (name or "").lower()), None)
            ok = check_password(password or "", acc["pw"] if acc else _DUMMY_PW)
            if acc is None or not ok:
                for key, _ in keys:
                    self._fail(key)
                raise AuthError("bad_login", "名前かパスワードが違います")
            dev = self._device(device_token) if device_token else None
            if dev is not None and dev["account"] == acc["id"] and dev["approved"] and acc["approved"]:
                dev["session"] = True
                dev["last_seen"], dev["ip"] = self.clock(), ip
                self._save()
                return device_token or "", None
            # 新しい端末(またはまだ許可されていない): PC の許可がいる
            old = next((p for p in self.data["pending"] if dev is not None and p["device"] == dev["id"]), None)
            if old is not None:
                return device_token or "", self.public_pending(old)
            if not acc["approved"]:
                raise AuthError("not_approved", "このアカウントはまだ PC で許可されていません")
            dev, token = self._new_device(acc["id"], ua, ip, hw)
            p = self._new_pending("device", acc, dev)
            self._save()
        self._notify(p)
        return token, self.public_pending(p)

    def _device(self, token: str | None) -> dict | None:
        if not token:
            return None
        h = _h(token)
        return next((d for d in self.data["devices"] if hmac.compare_digest(d["hash"], h)), None)

    def session(self, token: str | None, ip: str = "") -> dict | None:
        """クッキーのトークン → ログイン中のアカウント(なければ None)。"""
        with self._lock:
            dev = self._device(token)
            if dev is None or not dev["approved"] or not dev.get("session", True):
                return None
            acc = next((a for a in self.data["accounts"] if a["id"] == dev["account"] and a["approved"]), None)
            if acc is None:
                return None
            now = self.clock()
            if now - dev.get("last_seen", now) > SESSION_IDLE:
                dev["session"] = False  # 長く使っていない端末は、もう一度パスワードを入れてもらう
                self._save()
                return None
            if now - dev.get("last_seen", 0) > 60:  # 書き込みを減らす
                dev["last_seen"], dev["ip"] = now, ip or dev["ip"]
                self._save()
            return {"account": acc, "device": dev}

    def status(self, token: str | None) -> dict:
        """Web の画面用: ok / pending(確認コード)/ none。"""
        with self._lock:
            self._gc()
            dev = self._device(token)
            if dev is None:
                return {"state": "none"}
            p = next((p for p in self.data["pending"] if p["device"] == dev["id"]), None)
            if p is not None:
                return {"state": "pending", "code": p["code"], "kind": p["kind"], "expires": p["expires"]}
            s = self.session(token)
            if s is None:
                return {"state": "none"}
            a = s["account"]
            return {"state": "ok", "account": self.public_account(a), "device": dev["label"]}

    def logout(self, token: str | None) -> None:
        with self._lock:
            dev = self._device(token)
            if dev is not None:
                if dev["approved"]:
                    dev["session"] = False  # 端末は覚えておく(次はパスワードだけで入れる)
                else:
                    self.data["devices"].remove(dev)
                    self.data["pending"] = [p for p in self.data["pending"] if p["device"] != dev["id"]]
                self._save()

    # ---- PC からの操作 ----
    def decide(self, pending_id: str, approve: bool, role: str | None = None, servers: list[str] | str | None = None) -> None:
        with self._lock:
            self._gc()
            p = next((p for p in self.data["pending"] if p["id"] == pending_id), None)
            if p is None:
                raise AuthError("not_found", "その許可待ちは見つかりません(期限切れ)")
            self.data["pending"].remove(p)
            acc = next(a for a in self.data["accounts"] if a["id"] == p["account"])
            dev = next(d for d in self.data["devices"] if d["id"] == p["device"])
            if not approve:
                self.data["devices"].remove(dev)
                if p["kind"] == "account":
                    self.data["accounts"].remove(acc)
                self._save()
                return
            if p["kind"] == "account":
                # 指定がなければ、招待で決めた役割・サーバーのまま
                self._set_role(acc, role or acc["role"], servers if servers is not None else acc["servers"])
                acc["approved"] = True
            dev["approved"] = True
            self._save()

    @staticmethod
    def _set_role(acc: dict, role: str, servers) -> None:
        if role not in ROLES:
            raise AuthError("bad_role", "役割が正しくありません")
        acc["role"] = role
        if role == "admin" or servers == "*":
            acc["servers"] = "*"  # 管理者はいつもすべてのサーバー
        else:
            acc["servers"] = [str(s) for s in servers or []]

    # ---- オーナー(PC の持ち主。1人だけ。消す・変える・BAN はできない) ----
    def owner_id(self) -> str | None:
        return next((a["id"] for a in self.data["accounts"] if a.get("owner")), None)

    def touches_owner(self, kind: str, item_id: str) -> bool:
        """Web の管理者が、オーナーの端末(devices)・許可待ち(pending)に手を出そうとしていないか。"""
        with self._lock:
            oid = self.owner_id()
            items = self.data["devices"] if kind == "devices" else self.data["pending"]
            return oid is not None and any(x["id"] == item_id and x["account"] == oid for x in items)

    def pending_role(self, pending_id: str) -> str | None:
        """許可待ちのアカウントの今の役割(招待で決めたもの、または許可済みのアカウントの役割)。"""
        with self._lock:
            p = next((x for x in self.data["pending"] if x["id"] == pending_id), None)
            a = p and next((x for x in self.data["accounts"] if x["id"] == p["account"]), None)
            return a["role"] if a else None

    def _acc(self, account_id: str) -> dict:
        acc = next((a for a in self.data["accounts"] if a["id"] == account_id and a["approved"]), None)
        if acc is None:
            raise AuthError("not_found", "アカウントが見つかりません")
        return acc

    @staticmethod
    def _not_owner(acc: dict) -> None:
        if acc.get("owner"):
            raise AuthError("owner", "オーナーのアカウントは変えられません")

    def create_owner(self, name: str, password: str) -> dict:
        """PC から自分のアカウントを作る(招待・許可なし)。"""
        self._check_name_pw(name, password)
        with self._lock:
            if self.owner_id():
                raise AuthError("owner_exists", "オーナーのアカウントはもうあります")
            if self._name_taken(name):
                raise AuthError("name_taken", "その名前はもう使われています")
            acc = {
                "id": secrets.token_hex(6),
                "name": name,
                "pw": hash_password(password),
                "role": "admin",
                "servers": "*",
                "approved": True,
                "owner": True,
                "created": self.clock(),
            }
            self.data["accounts"].append(acc)
            self._save()
            return self.public_account(acc)

    def make_owner(self, account_id: str) -> None:
        with self._lock:
            acc = self._acc(account_id)
            if self.owner_id():
                raise AuthError("owner_exists", "オーナーのアカウントはもうあります")
            if acc["role"] != "admin":
                raise AuthError("not_admin", "オーナーにできるのは管理者のアカウントだけです")
            acc["owner"] = True
            self._save()

    def set_password(self, account_id: str, password: str) -> None:
        self._check_pw(password)
        with self._lock:
            self._acc(account_id)["pw"] = hash_password(password)
            for d in self.data["devices"]:
                if d["account"] == account_id:
                    d["session"] = False  # 漏れたときのために、全部の端末でログインし直してもらう
            self._save()

    def change_own_password(self, account_id: str, current: str, new: str, keep_device_id: str, ip: str = "") -> None:
        """自分のパスワードを変える。いま使っている端末以外はログインし直し。間違いはログインと同じ数え方で止める。"""
        with self._lock:
            acc = self._acc(account_id)
            keys = self._fail_keys(acc["name"], ip)
            for key, limit in keys:
                self._check_fails(key, limit)
            if len(current or "") > MAX_PASSWORD or not check_password(current or "", acc["pw"]):
                for key, _ in keys:
                    self._fail(key)
                raise AuthError("bad_password", "今のパスワードが違います")
            self._check_pw(new)
            acc["pw"] = hash_password(new)
            for d in self.data["devices"]:
                if d["account"] == account_id and d["id"] != keep_device_id:
                    d["session"] = False
            self._save()

    def own_devices(self, account_id: str) -> list[dict]:
        with self._lock:
            devs = [d for d in self.data["devices"] if d["account"] == account_id and d["approved"]]
            return [
                {"id": d["id"], "label": d["label"], "last_seen": d["last_seen"], "ip": d["ip"], "session": d.get("session", True)}
                for d in sorted(devs, key=lambda x: -x["last_seen"])
            ]

    def delete_own_device(self, account_id: str, device_id: str) -> None:
        with self._lock:
            if not any(d["id"] == device_id and d["account"] == account_id for d in self.data["devices"]):
                raise AuthError("not_found", "端末が見つかりません")
            self.delete_device(device_id)

    def update_account(self, account_id: str, role: str, servers) -> None:
        with self._lock:
            acc = next((a for a in self.data["accounts"] if a["id"] == account_id), None)
            if acc is None:
                raise AuthError("not_found", "アカウントが見つかりません")
            self._not_owner(acc)
            self._set_role(acc, role, servers)
            self._save()

    def delete_account(self, account_id: str) -> None:
        with self._lock:
            acc = next((a for a in self.data["accounts"] if a["id"] == account_id), None)
            if acc is not None:
                self._not_owner(acc)
            self.data["accounts"] = [a for a in self.data["accounts"] if a["id"] != account_id]
            self.data["devices"] = [d for d in self.data["devices"] if d["account"] != account_id]
            self.data["pending"] = [p for p in self.data["pending"] if p["account"] != account_id]
            self._save()

    # ---- BAN(この PC だけ。ほかの人の PC には関係しない) ----
    def pc_id(self) -> str:
        """この PC の印。アプリは端末の ID とこれを混ぜて送る(PC ごとに違う値になる)。"""
        with self._lock:
            c = self.data["config"]
            if not c.get("pc_id"):
                c["pc_id"] = secrets.token_hex(16)
                self._save()
            return c["pc_id"]

    def is_banned_device(self, device_token: str | None, hw: str = "") -> bool:
        h = _h(device_token) if device_token else None
        return any((h and h in b["devices"]) or (hw and hw in b["hw"]) for b in self.data["bans"])

    def is_banned_ip(self, ip: str) -> bool:
        return is_internet(ip) and any(ip in b["ips"] for b in self.data["bans"])

    def is_banned_discord(self, discord_id: str) -> bool:
        return bool(discord_id) and any(str(discord_id) in b["discord"] for b in self.data["bans"])

    def _refuse_banned(self, device_token: str | None, hw: str) -> None:
        if self.is_banned_device(device_token, hw):
            raise AuthError("banned", "この端末は BAN されています")

    def ban_account(self, account_id: str, ip_ban: bool, discord_ids: list[str], keep_ips=()) -> dict:
        """アカウントを消し、その人の端末(と、選べば家の外の IP)を締め出す。
        keep_ips(この PC の外向きの IP)と、ほかの人の端末も使っている IP は BAN しない
        (家の Wi-Fi から外のアドレスで開くと家の IP が記録される・同じ回線を使う人がいる)。"""
        with self._lock:
            acc = self._acc(account_id)
            self._not_owner(acc)
            devs = [d for d in self.data["devices"] if d["account"] == account_id]
            shared = set(keep_ips) | {d["ip"] for d in self.data["devices"] if d["account"] != account_id}
            ban = {
                "id": secrets.token_hex(6),
                "name": acc["name"],
                "devices": [d["hash"] for d in devs],
                "hw": sorted({d["hw"] for d in devs if d.get("hw")}),
                "ips": sorted({d["ip"] for d in devs if is_internet(d["ip"]) and d["ip"] not in shared}) if ip_ban else [],
                "discord": [str(i) for i in discord_ids],
                "at": self.clock(),
            }
            self.data["bans"].append(ban)
            self.data["accounts"].remove(acc)
            self.data["devices"] = [d for d in self.data["devices"] if d["account"] != account_id]
            self.data["pending"] = [p for p in self.data["pending"] if p["account"] != account_id]
            self._save()
            return self._public_ban(ban)

    def unban(self, ban_id: str) -> None:
        with self._lock:
            self.data["bans"] = [b for b in self.data["bans"] if b["id"] != ban_id]
            self._save()

    @staticmethod
    def _public_ban(b: dict) -> dict:
        return {
            "id": b["id"],
            "name": b["name"],
            "device_count": len(b["devices"]),
            "ips": b["ips"],
            "discord": b["discord"],
            "at": b["at"],
        }

    def bans(self) -> list[dict]:
        with self._lock:
            return [self._public_ban(b) for b in self.data["bans"]]

    def delete_device(self, device_id: str) -> None:
        with self._lock:
            self.data["devices"] = [d for d in self.data["devices"] if d["id"] != device_id]
            self.data["pending"] = [p for p in self.data["pending"] if p["device"] != device_id]
            self._save()

    def rename_server(self, old: str, new: str) -> None:
        with self._lock:
            for a in self.data["accounts"]:
                if isinstance(a["servers"], list) and old in a["servers"]:
                    a["servers"] = [new if s == old else s for s in a["servers"]]
            self._save()

    def account(self, account_id: str) -> dict | None:
        """許可済みのアカウント(写し)。Discord 連携のリンクから使う。"""
        with self._lock:
            a = next((x for x in self.data["accounts"] if x["id"] == account_id and x["approved"]), None)
            return dict(a) if a else None

    @staticmethod
    def public_account(a: dict) -> dict:
        return {
            "id": a["id"],
            "name": a["name"],
            "role": a["role"],
            "role_label": ROLES[a["role"]],
            "servers": a["servers"],
            "owner": bool(a.get("owner")),
        }

    def _pending_row(self, p: dict) -> dict:
        a = next((x for x in self.data["accounts"] if x["id"] == p["account"]), {})
        return self.public_pending(p) | {"role": a.get("role", "viewer"), "servers": a.get("servers", [])}

    def overview(self) -> dict:
        """PC の画面用: アカウント・端末・許可待ち。"""
        with self._lock:
            self._gc()
            accs = []
            for a in self.data["accounts"]:
                if not a["approved"]:
                    continue
                devs = [d for d in self.data["devices"] if d["account"] == a["id"] and d["approved"]]
                dl = [
                    {"id": d["id"], "label": d["label"], "ip": d["ip"], "last_seen": d["last_seen"], "session": d.get("session", True)}
                    for d in sorted(devs, key=lambda x: -x["last_seen"])
                ]
                accs.append(self.public_account(a) | {"devices": len(devs), "device_list": dl, "created": a["created"]})
            devices = []
            for d in self.data["devices"]:
                a = next((x for x in self.data["accounts"] if x["id"] == d["account"]), None)
                if d["approved"] and a is not None:
                    devices.append(
                        {
                            "id": d["id"],
                            "account": a["name"],
                            "label": d["label"],
                            "ip": d["ip"],
                            "last_seen": d["last_seen"],
                            "session": d.get("session", True),
                        }
                    )
            return {
                "accounts": accs,
                "devices": sorted(devices, key=lambda x: -x["last_seen"]),
                "pending": [self._pending_row(p) for p in self.data["pending"]],
                "bans": [self._public_ban(b) for b in self.data["bans"]],
            }


def can_see(account: dict, server: str) -> bool:
    s = account.get("servers")
    return account.get("role") == "admin" or s == "*" or (isinstance(s, list) and server in s)
