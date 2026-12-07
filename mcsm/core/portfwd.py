"""ポート開放: 開けるポートの一覧・設定(ports.json)・UPnP での開け閉め・外からの確認。"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import httpx

from . import upnp
from .precheck import read_port
from .sources import USER_AGENT

# 一緒に開けることが多いプラグイン・Mod(ファイル名に含まれる文字, 表示名, ポート, 種類)
KNOWN_PLUGIN_PORTS: list[tuple[str, str, int, str]] = [
    ("voicechat", "Simple Voice Chat", 24454, "UDP"),
    ("geyser", "Geyser(統合版から参加)", 19132, "UDP"),
    ("dynmap", "Dynmap(Webの地図)", 8123, "TCP"),
    ("bluemap", "BlueMap(Webの地図)", 8100, "TCP"),
]
PROTOS = ("TCP", "UDP", "TCP/UDP")
STATUS_API = os.environ.get("MCSM_MCSRVSTAT_API", "https://api.mcsrvstat.us/3")
IP_API = os.environ.get("MCSM_IP_API", "https://api.ipify.org")
LEASE = 3600  # ルーターの開放は1時間ごとに更新する(MCSM が落ちても、いずれ閉じる)


class PortError(Exception):
    pass


def _cfg_path(server_dir: Path) -> Path:
    return Path(server_dir) / ".manager" / "ports.json"


def load(server_dir: Path) -> dict:
    try:
        d = json.loads(_cfg_path(server_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    extra = [e for e in d.get("extra", []) if isinstance(e, dict) and _valid(e)]
    fam = [f for f in d.get("families", ["v4", "v6"]) if f in ("v4", "v6")]
    return {"upnp": bool(d.get("upnp", False)), "extra": extra, "families": fam, "fw_auto": bool(d.get("fw_auto", False))}


def save(server_dir: Path, cfg: dict) -> None:
    p = _cfg_path(server_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _valid(e: dict) -> bool:
    try:
        return 1 <= int(e.get("port", 0)) <= 65535 and e.get("proto") in PROTOS and bool(str(e.get("name", "")).strip())
    except (TypeError, ValueError):
        return False


def clean_extra(e: dict) -> dict:
    out = {"name": str(e.get("name", "")).strip()[:40], "port": int(e.get("port", 0)), "proto": str(e.get("proto", ""))}
    if not _valid(out):
        raise PortError("名前・ポート(1〜65535)・種類(TCP/UDP)を正しく入れてください")
    return out


def ports_for(
    server_dir: Path, proxy: bool, addon_dir: str | None, protocol: str = "TCP", v6_port: int | None = None, source: str = ""
) -> list[dict]:
    """開けるポートの一覧: ゲーム(またはプロキシ)+プラグインから分かるもの+自分で追加したもの。

    統合版は UDP。統合版公式・PocketMine は IPv6 用に別のポート(server-portv6)も使う。
    """
    d = Path(server_dir)
    out = [
        {
            "name": "プロキシ(参加の入口)" if proxy else "Minecraft(ゲーム)",
            "port": read_port(d),
            "proto": protocol,
            "source": source or ("設定ファイル" if proxy else "server.properties"),
            "extra": False,
        }
    ]
    if v6_port:
        out.append({"name": "Minecraft(IPv6)", "port": v6_port, "proto": protocol, "source": source or "server.properties", "extra": False})
    names = ""
    if addon_dir:
        try:
            names = " ".join(p.name.lower() for p in (d / addon_dir).iterdir() if p.suffix.lower() == ".jar")
        except OSError:
            names = ""
    for needle, title, pt, proto in KNOWN_PLUGIN_PORTS:
        if needle in names:
            out.append({"name": title, "port": pt, "proto": proto, "source": "プラグインから検出", "extra": False})
    for i, e in enumerate(load(d)["extra"]):
        out.append({**e, "source": "自分で追加", "extra": True, "index": i})
    seen: set[tuple[int, str]] = set()
    uniq = []
    for p in out:
        k = (p["port"], p["proto"])
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _protos(proto: str) -> list[str]:
    return ["TCP", "UDP"] if proto == "TCP/UDP" else [proto]


class Forwarder:
    """ルーターを1つ覚えておき、サーバーごとに開けたポートを管理する(IPv4 は転送、IPv6 は穴あけ。両方まとめて)。"""

    def __init__(self) -> None:
        self.gw: upnp.Gateway | None = None
        self.gw_checked = 0.0
        self.gw_error = ""
        self.opened: dict[str, list[tuple[int, str]]] = {}  # サーバー名 → IPv4 で開けた (ポート, TCP/UDP)
        self.opened6: dict[str, list[tuple[int, str, str]]] = {}  # IPv6 で開けた (ポート, TCP/UDP, 穴の番号)
        self.errors: dict[str, str] = {}
        self.errors6: dict[str, str] = {}
        self.ext_ip: str = ""  # ルーターの外側の IPv4
        self.ip6: str = ""  # 穴あけした このPCの IPv6
        self.renewed: dict[str, float] = {}
        self._lock = threading.Lock()

    def gateway(self, force: bool = False) -> upnp.Gateway | None:
        with self._lock:
            if force or not self.gw_checked or (self.gw is None and time.time() - self.gw_checked > 60):
                try:
                    self.gw = upnp.discover()
                    none = "UPnP に対応したルーターが見つかりませんでした(ルーターの UPnP が切ってある可能性があります)"
                    self.gw_error = "" if self.gw else none
                except OSError as e:
                    self.gw, self.gw_error = None, f"ルーターを探せませんでした({e})"
                self.gw_checked = time.time()
            return self.gw

    def router_info(self) -> dict:
        return {
            "checked": bool(self.gw_checked),
            "found": self.gw is not None,
            "name": self.gw.name if self.gw else "",
            "error": self.gw_error,
            "v6": bool(self.gw and self.gw.v6_control_url),
        }

    def open(self, server: str, ports: list[dict], families: tuple[str, ...] = ("v4", "v6")) -> None:
        gw = self.gateway()
        if gw is None:
            self.errors[server] = self.errors6[server] = self.gw_error
            return
        self.close(server, keep_errors=False)
        # IPv4: ポート転送
        done: list[tuple[int, str]] = []
        errs = []
        for p in ports if "v4" in families else []:
            for proto in _protos(p["proto"]):
                try:
                    upnp.add_mapping(gw, p["port"], proto, f"MCSM {server}"[:60], LEASE)
                    done.append((p["port"], proto))
                except upnp.UPnPError as e:
                    errs.append(f"{p['port']}/{proto}: {e}")
        self.opened[server] = done
        self.errors[server] = " / ".join(errs)
        if done and not self.ext_ip:
            try:
                self.ext_ip = upnp.external_ip(gw)
            except upnp.UPnPError:
                pass
        # IPv6: ルーターのファイアウォールに穴をあける
        if "v6" in families:
            self._open6(server, gw, ports)
        else:
            self.opened6[server] = []
            self.errors6[server] = ""
        self.renewed[server] = time.time()

    def _open6(self, server: str, gw: upnp.Gateway, ports: list[dict]) -> None:
        from .ipv6 import global_ipv6

        self.opened6[server] = []
        ip6 = global_ipv6()
        if not ip6:
            self.errors6[server] = "このPCに IPv6 のアドレスがありません"
            return
        self.ip6 = ip6
        if not gw.v6_control_url:
            self.errors6[server] = (
                "ルーターが UPnP での IPv6 の穴あけに対応していません。IPv6 で入ってもらうには、ルーターの設定画面の"
                "「IPv6 パケットフィルタ」「IPv6 ファイアウォール」などで、このPCのポートを手動で許可してください"
            )
            return
        try:
            enabled, allowed = upnp.v6_status(gw)
        except upnp.UPnPError as e:
            self.errors6[server] = f"IPv6: {e}"
            return
        if not enabled:  # ルーターの IPv6 ファイアウォールが切ってある → 穴あけなしで入れる
            self.opened6[server] = [(p["port"], pr, "") for p in ports for pr in _protos(p["proto"])]
            self.errors6[server] = ""
            return
        if not allowed:
            self.errors6[server] = "ルーターが IPv6 の穴あけを許可していません(ルーターの設定を確認してください)"
            return
        errs = []
        for p in ports:
            for proto in _protos(p["proto"]):
                try:
                    uid = upnp.add_pinhole(gw, ip6, p["port"], proto, LEASE)
                    self.opened6[server].append((p["port"], proto, uid))
                except upnp.UPnPError as e:
                    errs.append(f"{p['port']}/{proto}: {e}")
        self.errors6[server] = " / ".join(errs)

    def renew(self, server: str, ports: list[dict]) -> None:
        """期限を延ばす(IPv4 は開け直し、IPv6 は穴の期限を延ばす)。"""
        gw = self.gw
        if gw is None:
            return
        for port, proto in self.opened.get(server, []):
            try:
                upnp.add_mapping(gw, port, proto, f"MCSM {server}"[:60], LEASE)
            except upnp.UPnPError:
                pass
        for _port, _proto, uid in self.opened6.get(server, []):
            if uid:
                try:
                    upnp.update_pinhole(gw, uid, LEASE)
                except upnp.UPnPError:
                    self._open6(server, gw, ports)  # 穴が消えていた(ルーターの再起動など)
                    break
        self.renewed[server] = time.time()

    def close(self, server: str, keep_errors: bool = False) -> None:
        ports = self.opened.pop(server, [])
        holes = self.opened6.pop(server, [])
        if not keep_errors:
            self.errors.pop(server, None)
            self.errors6.pop(server, None)
        self.renewed.pop(server, None)
        if self.gw is None:
            return
        for port, proto in ports:
            try:
                upnp.delete_mapping(self.gw, port, proto)
            except upnp.UPnPError:
                pass  # もう閉じている・ルーターが再起動したなど
        for _port, _proto, uid in holes:
            if uid:
                try:
                    upnp.delete_pinhole(self.gw, uid)
                except upnp.UPnPError:
                    pass

    def due(self, now: float) -> list[str]:
        """開放の更新が必要なサーバー(期限の半分を過ぎたもの)。"""
        return [n for n, t in self.renewed.items() if now - t > LEASE / 2]

    def status_of(self, server: str, port: int, proto: str) -> dict:
        need = set((port, p) for p in _protos(proto))

        def one(opened: set, err: str) -> str:
            if need and need <= opened:
                return "open"
            return "error" if err else "closed"

        return {
            "v4": one(set(self.opened.get(server, [])), self.errors.get(server, "")),
            "v6": one({(a, b) for a, b, _u in self.opened6.get(server, [])}, self.errors6.get(server, "")),
        }

    def is_open(self, server: str) -> dict:
        return {"v4": bool(self.opened.get(server)), "v6": bool(self.opened6.get(server))}


def global_ip(gw: upnp.Gateway | None) -> str:
    if gw is not None:
        try:
            ip = upnp.external_ip(gw)
            if ip and not ip.startswith(("10.", "192.168.", "172.", "100.64.", "0.")):
                return ip
        except upnp.UPnPError:
            pass
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=10) as c:
            r = c.get(IP_API)
        ip = r.text.strip()
    except httpx.HTTPError as e:
        raise PortError("このPCのグローバルIPを調べられませんでした(ネット接続を確認してください)") from e
    if r.status_code != 200 or not ip or len(ip) > 45:
        raise PortError("このPCのグローバルIPを調べられませんでした")
    return ip


def check_external(ip: str, port: int, bedrock: bool = False) -> bool:
    """外部の確認サービス(mcsrvstat.us)に、外からサーバーへつないでもらう。統合版は /bedrock/3/ を使う。"""
    host = f"[{ip}]" if ":" in ip else ip
    base = STATUS_API
    if bedrock:
        head, _, ver = STATUS_API.rstrip("/").rpartition("/")
        base = f"{head}/bedrock/{ver}"
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20) as c:
            r = c.get(f"{base}/{host}:{int(port)}")
    except httpx.HTTPError as e:
        raise PortError("確認サービスに接続できませんでした。時間をおいて試してください") from e
    if r.status_code != 200:
        raise PortError(f"確認サービスがエラーを返しました(HTTP {r.status_code})")
    try:
        return bool(r.json().get("online"))
    except ValueError as e:
        raise PortError("確認サービスの返事を読めませんでした") from e
