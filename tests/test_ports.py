"""ポート開放: 一覧・設定・UPnP(偽のルーター)・外からの確認(偽の確認サービス)。"""

import asyncio
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mcsm.core import portfwd, upnp
from mcsm.core.command import LaunchConfig

DESC = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
 <device><friendlyName>Aterm WX5400HP</friendlyName>
  <deviceList><device><deviceList><device>
   <serviceList><service>
    <serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
    <controlURL>/ctl/IPConn</controlURL>
   </service><service>
    <serviceType>urn:schemas-upnp-org:service:WANIPv6FirewallControl:1</serviceType>
    <controlURL>/ctl/IP6FCtl</controlURL>
   </service></serviceList>
  </device></deviceList></device></deviceList>
 </device>
</root>"""

FAULT = """<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>
<detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>{code}</errorCode>
<errorDescription>x</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"""

OK = """<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>
<u:{a}Response xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1">{inner}</u:{a}Response></s:Body></s:Envelope>"""


class FakeNet:
    """偽のルーター(説明・SOAP)と、偽の確認サービス・IP のサービス。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.mappings: dict[tuple[str, str], dict] = {}
        self.only_permanent = False
        self.conflict: set[str] = set()
        self.online = True
        self.online6 = True
        self.pinholes: dict[str, dict] = {}
        self.v6_allowed = True
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, body: str, ctype: str = "text/xml") -> None:
                b = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path == "/desc.xml":
                    return self._send(200, DESC)
                if self.path == "/desc_v4.xml":  # IGD:1 の説明(IPv6 の窓口なし)
                    return self._send(200, re.sub(r"</service><service>.*?</service>", "</service>", DESC, flags=re.S))
                if self.path == "/ip":
                    return self._send(200, "203.0.113.24", "text/plain")
                m = re.match(r"^/status/(.+):(\d+)$", self.path)
                if m:
                    on = outer.online6 if m.group(1).startswith("[") else outer.online
                    return self._send(200, json.dumps({"online": on, "ip": m.group(1)}), "application/json")
                self._send(404, "")

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                action = self.headers.get("SOAPAction", "").strip('"').split("#")[-1]
                args = dict(re.findall(r"<(New\w+)>([^<]*)</New\w+>", body))
                outer.calls.append((action, args))
                key = (args.get("NewExternalPort", ""), args.get("NewProtocol", ""))
                if action == "AddPortMapping":
                    if args["NewExternalPort"] in outer.conflict:
                        return self._send(500, FAULT.format(code=718))
                    if outer.only_permanent and args["NewLeaseDuration"] != "0":
                        return self._send(500, FAULT.format(code=725))
                    outer.mappings[key] = args
                    return self._send(200, OK.format(a=action, inner=""))
                if action == "DeletePortMapping":
                    outer.mappings.pop(key, None)
                    return self._send(200, OK.format(a=action, inner=""))
                if action == "GetFirewallStatus":
                    allowed = "1" if outer.v6_allowed else "0"
                    inner = f"<FirewallEnabled>1</FirewallEnabled><InboundPinholeAllowed>{allowed}</InboundPinholeAllowed>"
                    return self._send(200, OK.format(a=action, inner=inner))
                v6args = dict(re.findall(r"<(\w+)>([^<]*)</\1>", body))
                if action == "AddPinhole":
                    uid = str(len(outer.pinholes) + 100)
                    outer.pinholes[uid] = v6args
                    return self._send(200, OK.format(a=action, inner=f"<UniqueID>{uid}</UniqueID>"))
                if action == "UpdatePinhole":
                    return self._send(200 if v6args.get("UniqueID") in outer.pinholes else 500, OK.format(a=action, inner=""))
                if action == "DeletePinhole":
                    outer.pinholes.pop(v6args.get("UniqueID"), None)
                    return self._send(200, OK.format(a=action, inner=""))
                if action == "GetExternalIPAddress":
                    return self._send(200, OK.format(a=action, inner="<NewExternalIPAddress>198.51.100.7</NewExternalIPAddress>"))
                self._send(500, FAULT.format(code=401))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def net(monkeypatch):
    n = FakeNet()
    monkeypatch.setenv("MCSM_UPNP_LOCATION", f"{n.base}/desc.xml")
    monkeypatch.setenv("MCSM_IPV6", "2001:db8::5")
    monkeypatch.setattr(portfwd, "STATUS_API", f"{n.base}/status")
    monkeypatch.setattr(portfwd, "IP_API", f"{n.base}/ip")
    yield n
    n.close()


def test_ports_list_and_config(tmp_path):
    d = tmp_path / "鯖"
    (d / "plugins").mkdir(parents=True)
    (d / "plugins" / "Geyser-Spigot.jar").write_bytes(b"x")
    (d / "server.properties").write_text("server-port=25570\n")
    portfwd.save(d, {"upnp": True, "extra": [{"name": "Voice", "port": 24454, "proto": "UDP"}]})
    lst = portfwd.ports_for(d, False, "plugins")
    assert [(p["port"], p["proto"], p["source"]) for p in lst] == [
        (25570, "TCP", "server.properties"),
        (19132, "UDP", "プラグインから検出"),
        (24454, "UDP", "自分で追加"),
    ]
    assert portfwd.load(d)["upnp"] is True
    with pytest.raises(portfwd.PortError):
        portfwd.clean_extra({"name": "x", "port": 70000, "proto": "TCP"})
    with pytest.raises(portfwd.PortError):
        portfwd.clean_extra({"name": "", "port": 80, "proto": "TCP"})


def test_upnp_open_close_and_errors(net):
    gw = upnp.discover()
    assert gw and gw.name == "Aterm WX5400HP" and gw.control_url.endswith("/ctl/IPConn") and gw.v6_control_url.endswith("/IP6FCtl")
    f = portfwd.Forwarder()
    f.open("鯖", [{"port": 25565, "proto": "TCP"}, {"port": 24454, "proto": "TCP/UDP"}])
    assert set(net.mappings) == {("25565", "TCP"), ("24454", "TCP"), ("24454", "UDP")}
    assert net.mappings[("25565", "TCP")]["NewPortMappingDescription"] == "MCSM 鯖"
    assert f.status_of("鯖", 24454, "TCP/UDP") == {"v4": "open", "v6": "open"}
    assert len(net.pinholes) == 3 and {h["InternalClient"] for h in net.pinholes.values()} == {"2001:db8::5"}
    assert {h["Protocol"] for h in net.pinholes.values()} == {"6", "17"}
    f.renew("鯖", [])
    f.close("鯖")
    assert net.mappings == {} and net.pinholes == {} and f.status_of("鯖", 25565, "TCP") == {"v4": "closed", "v6": "closed"}
    # 期限つきに対応していないルーター → 期限なしで開け直す
    net.only_permanent = True
    f.open("鯖", [{"port": 25565, "proto": "TCP"}])
    assert net.mappings[("25565", "TCP")]["NewLeaseDuration"] == "0"
    # ほかの機器が使っているポート
    net.conflict.add("25566")
    f.open("鯖2", [{"port": 25566, "proto": "TCP"}])
    assert "ほかの機器" in f.errors["鯖2"] and f.status_of("鯖2", 25566, "TCP") == {"v4": "error", "v6": "open"}
    # IPv6 の穴あけを許可していないルーター
    net.v6_allowed = False
    f.open("鯖3", [{"port": 25567, "proto": "TCP"}])
    assert f.status_of("鯖3", 25567, "TCP")["v6"] == "error" and "許可していません" in f.errors6["鯖3"]
    assert portfwd.global_ip(gw) == "198.51.100.7"


def test_service_opens_while_running(net, tmp_path):
    from mcsm.services.server_service import ServerService

    fake = str(Path(__file__).parent / "fake_server.py")
    svc = ServerService(
        tmp_path / "servers.json",
        cmd_factory=lambda: [sys.executable, fake, "normal"],
        precheck_fn=lambda: [],
        backups_root=tmp_path / "bk",
    )
    d = tmp_path / "鯖"
    d.mkdir()
    (d / "server.properties").write_text("server-port=25565\n")
    svc.add_server("鯖", d, LaunchConfig(java_path=sys.executable))
    m = svc._managers["鯖"]

    async def go():
        info = await svc.set_ports_config("鯖", upnp=True, add={"name": "Voice", "port": 24454, "proto": "UDP"})
        assert info["upnp"] and all(p["status"] == {"v4": "closed", "v6": "closed"} for p in info["ports"])
        with pytest.raises(Exception, match="起動してから"):
            await svc.check_external("鯖")
        await svc.start("鯖")
        for _ in range(100):
            await asyncio.sleep(0.05)
            if ("24454", "UDP") in net.mappings and len(net.pinholes) == 2:
                break
        assert set(net.mappings) == {("25565", "TCP"), ("24454", "UDP")}
        info = await svc.ports_info("鯖")
        assert all(p["status"] == {"v4": "open", "v6": "open"} for p in info["ports"]) and info["router"]["v6"]
        assert info["public"] == {"v4": "198.51.100.7:25565", "v6": "[2001:db8::5]:25565"}
        res = await svc.check_external("鯖")
        assert res["v4"] == {"ok": True, "ip": "198.51.100.7"} and res["v6"] == {"ok": True, "ip": "2001:db8::5"}
        net.online = False
        res = await svc.check_external("鯖")
        assert res["v4"]["ok"] is False and res["v6"]["ok"] is True
        assert svc.public_addresses("鯖") == {"v4": "198.51.100.7:25565", "v6": "[2001:db8::5]:25565"}  # v4 は開いている
        # 追加したポートを外す → 開け直す
        info = await svc.set_ports_config("鯖", remove=0)
        assert set(net.mappings) == {("25565", "TCP")}
        await m.stop()
        for _ in range(100):
            await asyncio.sleep(0.05)
            if not net.mappings:
                break
        assert net.mappings == {} and net.pinholes == {}  # 止めたら閉じる
        assert svc.public_addresses("鯖") == {"v4": None, "v6": None}

    asyncio.run(go())


def test_discover_prefers_ipv6_description(net, monkeypatch):
    """説明が複数あるときは、IPv6 の窓口があるほうを使う。"""
    monkeypatch.setenv("MCSM_UPNP_LOCATION", f"{net.base}/desc_v4.xml {net.base}/desc.xml")
    gw = upnp.discover()
    assert gw and gw.v6_control_url.endswith("/IP6FCtl")
    monkeypatch.setenv("MCSM_UPNP_LOCATION", f"{net.base}/desc_v4.xml")
    gw = upnp.discover()
    assert gw and gw.v6_control_url == ""
    f = portfwd.Forwarder()
    f.open("鯖", [{"port": 25565, "proto": "TCP"}])
    assert f.status_of("鯖", 25565, "TCP") == {"v4": "open", "v6": "error"} and "手動で許可" in f.errors6["鯖"]
