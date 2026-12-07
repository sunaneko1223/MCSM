"""ルーターのポートを開ける(UPnP IGD)。標準ライブラリ+httpx だけで書いた小さなクライアント。

1. SSDP(239.255.255.250:1900)でルーターを探す
2. ルーターの説明(XML)から WANIPConnection / WANPPPConnection の操作先を探す
3. SOAP で AddPortMapping / DeletePortMapping / GetExternalIPAddress
"""

from __future__ import annotations

import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import httpx

SSDP = ("239.255.255.250", 1900)
SEARCH = (
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)
SERVICES = ("WANIPConnection", "WANPPPConnection")
V6_SERVICE = "WANIPv6FirewallControl"  # IPv6 はポート転送ではなく「ファイアウォールの穴あけ」
MAX_XML = 512 * 1024


class UPnPError(Exception):
    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Gateway:
    control_url: str
    service_type: str
    name: str  # ルーターの名前(例: NEC Aterm WX5400HP)
    local_ip: str  # このPCの LAN の IP(ルーターに向かうときのもの)
    v6_control_url: str = ""  # IPv6 の穴あけ(なければ空)
    v6_service_type: str = ""


def _local_ip_to(host: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 9))
        return s.getsockname()[0]
    finally:
        s.close()


def _ssdp(timeout: float) -> list[str]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.settimeout(timeout)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    try:
        for st in SEARCH:
            msg = f'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: {st}\r\n\r\n'
            s.sendto(msg.encode(), SSDP)
        found: list[str] = []
        while True:
            try:
                data, _ = s.recvfrom(4096)
            except TimeoutError:
                break
            m = re.search(rb"^location:\s*(\S+)", data, re.I | re.M)
            if m:
                loc = m.group(1).decode("ascii", "replace")
                if loc not in found:
                    found.append(loc)
        return found
    finally:
        s.close()


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _read_description(location: str) -> Gateway | None:
    try:
        with httpx.Client(timeout=5, trust_env=False) as c:  # ルーターは家の中(プロキシを通さない)
            r = c.get(location)
    except httpx.HTTPError:
        return None
    if r.status_code != 200 or len(r.content) > MAX_XML:
        return None
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        return None
    base = location
    for el in root.iter():
        if _strip_ns(el.tag) == "URLBase" and (el.text or "").strip():
            base = el.text.strip()
    name = ""
    for el in root.iter():
        if _strip_ns(el.tag) == "device":
            vals = {_strip_ns(c.tag): (c.text or "").strip() for c in el}
            name = vals.get("friendlyName") or " ".join(x for x in (vals.get("manufacturer"), vals.get("modelName")) if x)
            break
    v4: tuple[str, str] | None = None
    v6 = ("", "")
    for svc in root.iter():
        if _strip_ns(svc.tag) != "service":
            continue
        vals = {_strip_ns(c.tag): (c.text or "").strip() for c in svc}
        st = vals.get("serviceType", "")
        if not vals.get("controlURL"):
            continue
        if v4 is None and any(k in st for k in SERVICES):
            v4 = (urljoin(base, vals["controlURL"]), st)
        elif V6_SERVICE in st and not v6[0]:
            v6 = (urljoin(base, vals["controlURL"]), st)
    if v4 is None:
        return None
    host = urlparse(location).hostname or ""
    return Gateway(v4[0], v4[1], name or "ルーター", _local_ip_to(host), v6[0], v6[1])


def discover(timeout: float = 2.5) -> Gateway | None:
    """ルーターを探す。見つからない(UPnP が切ってある・対応していない)ときは None。"""
    fixed = os.environ.get("MCSM_UPNP_LOCATION")  # 試験用(空白区切りで複数)
    locations = fixed.split() if fixed else _ssdp(timeout)
    # ルーターは説明を複数返すことがある(IGD:1 と IGD:2 など)。IPv6 の穴あけは IGD:2 側にだけ書かれていることが多いので、
    # 全部読んで、IPv6 の窓口があるものを選ぶ
    first: Gateway | None = None
    for loc in locations:
        gw = _read_description(loc)
        if gw and gw.v6_control_url:
            return gw
        first = first or gw
    return first


def _soap(gw: Gateway, action: str, args: dict, v6: bool = False) -> dict:
    st, url = (gw.v6_service_type, gw.v6_control_url) if v6 else (gw.service_type, gw.control_url)
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in args.items())
    xml = (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{st}">{body}</u:{action}></s:Body></s:Envelope>'
    )
    headers = {"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{st}#{action}"'}
    try:
        with httpx.Client(timeout=8, trust_env=False) as c:
            r = c.post(url, content=xml.encode(), headers=headers)
    except httpx.HTTPError as e:
        raise UPnPError(f"ルーターと通信できませんでした({e.__class__.__name__})") from e
    try:
        root = ET.fromstring(r.content[:MAX_XML])
    except ET.ParseError as e:
        raise UPnPError("ルーターの返事を読めませんでした") from e
    vals = {_strip_ns(el.tag): (el.text or "").strip() for el in root.iter()}
    if r.status_code >= 400 or "errorCode" in vals:
        code = vals.get("errorCode", str(r.status_code))
        raise UPnPError(_error_text(code, vals.get("errorDescription", "")), code)
    return vals


def _error_text(code: str, desc: str) -> str:
    known = {
        "718": "そのポートは、ほかの機器がすでにルーターで使っています",
        "725": "このルーターは期限つきの開放に対応していません",
        "606": "ルーターが許可しませんでした(UPnP の設定を確認してください)",
        "501": "ルーターが操作を受け付けませんでした",
    }
    return known.get(code, f"ルーターがエラーを返しました({code} {desc})".strip())


def add_mapping(gw: Gateway, port: int, proto: str, desc: str, lease: int = 3600) -> None:
    args = {
        "NewRemoteHost": "",
        "NewExternalPort": int(port),
        "NewProtocol": proto,
        "NewInternalPort": int(port),
        "NewInternalClient": gw.local_ip,
        "NewEnabled": 1,
        "NewPortMappingDescription": desc,
        "NewLeaseDuration": lease,
    }
    try:
        _soap(gw, "AddPortMapping", args)
    except UPnPError as e:
        if e.code == "725" and lease:
            args["NewLeaseDuration"] = 0  # 期限なしだけのルーター(止めるときに必ず閉じる)
            _soap(gw, "AddPortMapping", args)
        else:
            raise


def delete_mapping(gw: Gateway, port: int, proto: str) -> None:
    _soap(gw, "DeletePortMapping", {"NewRemoteHost": "", "NewExternalPort": int(port), "NewProtocol": proto})


def external_ip(gw: Gateway) -> str:
    return _soap(gw, "GetExternalIPAddress", {}).get("NewExternalIPAddress", "")


# ---- IPv6(ファイアウォールの穴あけ) ----
PROTO_NUM = {"TCP": 6, "UDP": 17}


def v6_status(gw: Gateway) -> tuple[bool, bool]:
    """(ルーターの IPv6 ファイアウォールが有効か, 穴あけを許可しているか)。"""
    v = _soap(gw, "GetFirewallStatus", {}, v6=True)
    return v.get("FirewallEnabled", "1") not in ("0", "false"), v.get("InboundPinholeAllowed", "0") in ("1", "true")


def add_pinhole(gw: Gateway, ip6: str, port: int, proto: str, lease: int = 3600) -> str:
    v = _soap(
        gw,
        "AddPinhole",
        {
            "RemoteHost": "",
            "RemotePort": 0,
            "InternalClient": ip6,
            "InternalPort": int(port),
            "Protocol": PROTO_NUM[proto],
            "LeaseTime": max(1, min(int(lease), 86400)),
        },
        v6=True,
    )
    return v.get("UniqueID", "")


def update_pinhole(gw: Gateway, uid: str, lease: int = 3600) -> None:
    _soap(gw, "UpdatePinhole", {"UniqueID": uid, "NewLeaseTime": max(1, min(int(lease), 86400))}, v6=True)


def delete_pinhole(gw: Gateway, uid: str) -> None:
    _soap(gw, "DeletePinhole", {"UniqueID": uid}, v6=True)
