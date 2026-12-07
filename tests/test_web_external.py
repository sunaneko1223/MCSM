"""Web版をインターネットから: Let's Encrypt(偽物)で IP の証明書 → HTTPS の入口。自分で用意した証明書。"""

import asyncio
import datetime as dt
import os
import ssl
import sys
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.api.web_api import create_web_app
from mcsm.core import acme, portfwd
from mcsm.core.command import LaunchConfig
from mcsm.services.server_service import ServerService

sys.path.insert(0, str(Path(__file__).parent))
from fake_acme import FakeAcme, free_port

FAKE = str(Path(__file__).parent / "fake_server.py")
V6, V4 = "2001:4860:4860::8844", "8.8.4.4"


@pytest.fixture
def env(tmp_path, monkeypatch):
    cport = free_port()
    monkeypatch.setenv("MCSM_ACME_HTTP_PORT", str(cport))
    monkeypatch.setenv("MCSM_IPV6", V6)
    monkeypatch.setattr(portfwd, "global_ip", lambda gw: V4)
    fake = FakeAcme(cport)
    monkeypatch.setenv("MCSM_ACME_DIRECTORY", f"{fake.base}/dir")
    svc = ServerService(tmp_path / "servers.json", cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"], precheck_fn=lambda: [])
    from mcsm.core import upnp

    monkeypatch.setattr(upnp, "discover", lambda *a, **k: None)  # UPnP のルーターはない
    d = tmp_path / "鯖"
    d.mkdir()
    svc.add_server("鯖", d, LaunchConfig(java_path=sys.executable))
    local = create_app(svc, "tok", web_host_enabled=False)
    yield local, fake, tmp_path
    fake.close()


def _has_v6() -> bool:
    import socket

    try:
        socket.socket(socket.AF_INET6).close()
        return True
    except OSError:
        return False


def _client_ctx(fake: FakeAcme) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cadata=fake.ca_pem.decode())
    ctx.check_hostname = False  # 試験では 127.0.0.1 につなぐ(証明書は外の IP の名前)
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # 偽の CA は簡単な作り
    return ctx


def test_issue_ip_cert_and_serve_https(env):
    local, fake, _ = env
    ext = local.state.web_ext
    port = free_port()

    async def main():
        ext.set_config(enabled=True, port=port, agreed=True)
        await ext.start()
        info = ext.info()
        assert info["running"] and info["cert_ok"], info
        assert set(info["cert"]["names"]) == {V6, V4} and fake.profiles == ["shortlived"]
        assert info["urls"] == [f"https://[{V6}]:{port}", f"https://{V4}:{port}"]
        assert info["reached"] == {"v6": True, "v4": True}
        async with httpx.AsyncClient(verify=_client_ctx(fake)) as c:
            r = await c.get(f"https://127.0.0.1:{port}/")
            assert r.status_code == 200 and '<div id="root">' in r.text
            assert r.headers["strict-transport-security"]
            r = await c.get(f"https://127.0.0.1:{port}/web/api/auth/status")
            assert r.json()["state"] == "none"
            if _has_v6():  # IPv6 でも(試験環境に IPv6 がないときは IPv4 だけで待つ)
                assert (await c.get(f"https://[::1]:{port}/web/api/auth/status")).status_code == 200
        # 期限まで十分ある → 取り直さない
        assert not ext._needs_cert()
        n = len(fake.profiles)
        await ext.stop()
        assert not ext.running and len(fake.profiles) == n

    asyncio.run(main())


def test_partial_reach_and_retry_rules(env):
    local, fake, _ = env
    ext = local.state.web_ext
    fake.fail = {V4}  # IPv4 は外から届かない(ルーターで止まっている)

    async def main():
        ext.set_config(enabled=True, port=free_port(), agreed=True)
        await ext.start()
        info = ext.info()
        assert info["running"] and info["cert"]["names"] == [V6], info  # 届いた IPv6 だけで取り直した
        assert info["reached"] == {"v6": True, "v4": False}
        assert info["urls"] == [f"https://[{V6}]:{info['port']}"]  # IPv4 は出さない
        # 全部届かない → エラー。すぐには取り直さない(回数制限のため)
        new6 = "2001:4860:4860::6464"
        fake.fail = {V4, new6}
        os.environ["MCSM_IPV6"] = new6  # アドレスが変わった(新しいアドレスにも届かない)
        await ext._detect()
        assert ext._needs_cert()
        await ext._issue()
        assert "外から確かめられませんでした" in ext.error and "ポート 80" in ext.error
        assert not ext._needs_cert()  # 1時間は待つ
        await ext.stop()
        os.environ["MCSM_IPV6"] = V6

    asyncio.run(main())


def test_needs_agreement_and_api(env):
    local, fake, _ = env
    with TestClient(local) as pc:
        h = {"Authorization": "Bearer tok"}
        r = pc.put("/api/v1/web/external", json={"enabled": True}, headers=h)
        assert r.status_code == 400 and "利用規約" in r.json()["message"]
        r = pc.put("/api/v1/web/external", json={"port": local.state.webauth.config()["port"]}, headers=h)
        assert r.status_code == 400  # LAN と同じポートはだめ
        r = pc.put("/api/v1/web/external", json={"domain": "not a domain"}, headers=h)
        assert r.status_code == 400
        r = pc.put("/api/v1/web/external", json={"enabled": True, "agreed": True}, headers=h)
        assert r.status_code == 400 and "Web版を使う" in r.json()["message"]  # LAN の Web版がオフ
        info = pc.get("/api/v1/web/external", headers=h).json()
        assert not info["enabled"] and info["terms_url"].startswith("https://")


def _selfsigned(names: list[str], key=None):
    key = key or ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    san = x509.SubjectAlternativeName([x509.DNSName(n) for n in names])
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=90))
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert, key


def test_upload_formats():
    cert, key = _selfsigned(["mc.example.com"])
    pem = cert.public_bytes(serialization.Encoding.PEM)
    kpem = acme.key_pem(key)
    c, k = acme.load_upload(pem, "", kpem)
    assert acme.cert_info(c)["names"] == ["mc.example.com"]
    # 1つのファイルに証明書と鍵
    c2, _ = acme.load_upload(pem + kpem)
    assert c2 == c
    # .pfx(パスワード付き)
    pfx = pkcs12.serialize_key_and_certificates(b"mc", key, cert, None, serialization.BestAvailableEncryption(b"pw"))
    c3, _ = acme.load_upload(pfx, "pw")
    assert acme.cert_info(c3)["names"] == ["mc.example.com"]
    with pytest.raises(acme.AcmeError, match="パスワード"):
        acme.load_upload(pfx, "bad")
    # 組になっていない
    _other, other_key = _selfsigned(["x.example.com"])
    with pytest.raises(acme.AcmeError, match="組"):
        acme.load_upload(pem, "", acme.key_pem(other_key))
    with pytest.raises(acme.AcmeError, match="鍵"):
        acme.load_upload(pem)
    assert acme.covers(["*.example.com"], "mc.example.com") and not acme.covers(["*.example.com"], "a.b.example.com")
    assert acme.covers(["2001:db8:0:0::1"], "2001:db8::1") and not acme.covers(["mc.example.com"], "8.8.8.8")


def test_manual_cert_serves(env):
    local, fake, _ = env
    ext = local.state.web_ext
    cert, key = _selfsigned(["mc.example.com"])
    port = free_port()

    async def main():
        ext.set_config(enabled=True, port=port, mode="manual", domain="mc.example.com")
        await ext.set_manual(cert.public_bytes(serialization.Encoding.PEM), acme.key_pem(key))
        await ext.start()
        info = ext.info()
        assert info["running"] and info["cert"]["source"] == "manual" and info["cert_ok"], info
        assert info["urls"] == [f"https://mc.example.com:{port}"] and fake.profiles == []  # Let's Encrypt は使わない
        ctx = ssl.create_default_context(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())
        ctx.check_hostname = False
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
        async with httpx.AsyncClient(verify=ctx) as c:
            assert (await c.get(f"https://127.0.0.1:{port}/")).status_code == 200
        await ext.remove_manual()
        assert not ext.running and ext.info()["cert"] is None
        await ext.stop()

    asyncio.run(main())


def test_remote_app_allows_invite_from_internet(tmp_path):
    svc = ServerService(tmp_path / "servers.json")
    local = create_app(svc, "tok", web_host_enabled=False)
    auth = local.state.webauth
    inv = auth.create_invite()
    far = ("203.0.114.9", 4000)
    lan_app = create_web_app(local, "tok", auth, svc, tmp_path / "up")
    net_app = create_web_app(local, "tok", auth, svc, tmp_path / "up", remote=True)
    assert TestClient(lan_app, client=far).get(f"/web/api/auth/invite/{inv}").status_code == 403
    assert TestClient(net_app, client=far).get(f"/web/api/auth/invite/{inv}").json()["ok"]
    r = TestClient(net_app, client=far, base_url="https://testserver").post(
        "/web/api/auth/signup", json={"invite": inv, "name": "far_friend", "password": "password123"}, headers={"X-MCSM": "1"}
    )
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()


def test_share_port80_with_httpsys(env, monkeypatch):
    """IIS など(HTTP.sys)が 80 番を使っている Windows: HTTP.sys と共有して答える(ここでは HTTP.sys の代わりを置く)。"""
    import http.server
    import threading

    from mcsm.api import web_external
    from mcsm.core import httpsys

    local, fake, tmp = env
    ext = local.state.web_ext
    folder = ext.folder / "acme-challenge"
    folder.mkdir(parents=True, exist_ok=True)

    class H(http.server.BaseHTTPRequestHandler):  # HTTP.sys の代わり: フォルダのファイルを返す
        def do_GET(self):
            f = folder / self.path.rsplit("/", 1)[-1]
            body = f.read_bytes() if f.is_file() else b"no"
            self.send_response(200 if f.is_file() else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("0.0.0.0", fake.challenge_port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    started = []
    monkeypatch.setattr(web_external, "can_share_httpsys", lambda: True)
    monkeypatch.setattr(httpsys.Listener, "start", lambda self, timeout=30: started.append(self.port) or "")
    monkeypatch.setattr(httpsys.Listener, "stop", lambda self: None)

    async def main():
        ext.set_config(enabled=True, port=free_port(), agreed=True)
        await ext.start()
        info = ext.info()
        assert started == [fake.challenge_port] and info["cert_ok"] and info["running"], info
        await ext.stop()

    try:
        asyncio.run(main())
    finally:
        srv.shutdown()
        srv.server_close()
    # 準備がまだ(予約なし) → 何をすればいいか言う
    monkeypatch.setattr(httpsys.Listener, "start", lambda self, timeout=30: "need_urlacl")
    srv2 = http.server.HTTPServer(("0.0.0.0", fake.challenge_port), H)
    threading.Thread(target=srv2.serve_forever, daemon=True).start()

    async def main2():
        ext.state["last_error"] = ""
        await ext._issue(force=True)
        assert "許可する" in ext.error and "HTTP.sys" in ext.error, ext.error

    try:
        asyncio.run(main2())
    finally:
        srv2.shutdown()
        srv2.server_close()
    # 準備の中身(管理者で1回)
    lines = "\n".join(httpsys.setup_lines(80))
    assert "netsh http add urlacl url=http://+:80/.well-known/acme-challenge/" in lines and "D:(A;;GX;;;WD)" in lines
    assert "-LocalPort 80" in lines and "-Program" not in lines
    script = httpsys.listener_script(Path("C:/x"), 80)
    assert "HttpListener" in script and "^[A-Za-z0-9_-]{1,200}$" in script
