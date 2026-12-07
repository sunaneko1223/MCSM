"""Web版: アカウント(招待 → Webで作る → PCで許可)・端末・役割とサーバーごとの許可・入口の守り。"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.api.web_api import create_web_app, rule_for
from mcsm.core.command import LaunchConfig
from mcsm.core.webauth import AuthError, WebAuth, check_password, device_label, hash_password
from mcsm.services.server_service import ServerService

FAKE = str(Path(__file__).parent / "fake_server.py")
LAN = ("192.168.1.23", 50000)
X = {"X-MCSM": "1"}
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"}


@pytest.fixture
def web(tmp_path):
    svc = ServerService(tmp_path / "servers.json", cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"], precheck_fn=lambda: [])
    for n in ("鯖", "別鯖"):
        d = tmp_path / n
        d.mkdir()
        svc.add_server(n, d, LaunchConfig(java_path=sys.executable))
    local = create_app(svc, "tok", web_host_enabled=False)
    auth = local.state.webauth
    app = create_web_app(local, "tok", auth, svc, tmp_path / "up")
    with TestClient(local) as pc:  # 中の API(コア)を動かしておく
        yield app, auth, pc, tmp_path


def client(app, ip=LAN):
    return TestClient(app, client=ip, headers=UA)


def pc_get(pc, path):
    return pc.get("/api/v1" + path, headers={"Authorization": "Bearer tok"}).json()


def pc_post(pc, path, body):
    return pc.post("/api/v1" + path, json=body, headers={"Authorization": "Bearer tok"})


def make_account(app, pc, name="isikazu", role="operator", servers=("鯖",)):
    inv = pc_post(pc, "/web/invites", {}).json()["token"]
    c = client(app)
    assert c.get(f"/web/api/auth/invite/{inv}").json()["ok"]
    r = c.post("/web/api/auth/signup", json={"invite": inv, "name": name, "password": "password123"}, headers=X)
    assert r.status_code == 200, r.text
    code = r.json()["code"]
    pend = pc_get(pc, "/web/overview")["pending"]
    assert pend[0]["code"] == code and pend[0]["kind"] == "account" and pend[0]["label"] == "Android・Chrome"
    assert pc_post(pc, f"/web/pending/{pend[0]['id']}", {"approve": True, "role": role, "servers": list(servers)}).status_code == 200
    return c


def test_passwords_and_labels():
    h = hash_password("secret-pass")
    assert check_password("secret-pass", h) and not check_password("x", h) and "secret" not in h
    assert device_label("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1") == "iPhone・Safari"
    assert device_label("Mozilla/5.0 (Windows NT 10.0) Chrome/131.0 Edg/131.0") == "Windows・Edge"


def test_signup_approve_and_roles(web):
    app, _auth, pc, _ = web
    c = client(app)
    assert c.get("/web/api/auth/status").json()["state"] == "none"
    assert c.get("/web/api/v1/servers").status_code == 401
    c = make_account(app, pc)
    st = c.get("/web/api/auth/status").json()
    assert st["state"] == "ok" and st["account"]["role"] == "operator" and st["account"]["servers"] == ["鯖"]
    # 見られるサーバーだけ
    assert [s["name"] for s in c.get("/web/api/v1/servers").json()] == ["鯖"]
    assert c.get("/web/api/v1/servers/別鯖").status_code == 404
    assert c.get("/web/api/v1/servers/鯖/console").status_code == 200
    # オペレーター: 起動・コマンドはできる、設定の変更・削除はできない
    assert c.post("/web/api/v1/servers/鯖/start", headers=X).status_code == 200
    assert c.post("/web/api/v1/servers/鯖/properties", json={"changes": {}}, headers=X).status_code == 403
    assert c.post("/web/api/v1/servers/別鯖/start", headers=X).status_code == 404
    # PC の中だけの操作は、役割に関係なく通さない
    assert c.get("/web/api/v1/ai/config").json()["error"] == "pc_only"
    assert c.post("/web/api/v1/core/shutdown", json={}, headers=X).json()["error"] == "pc_only"
    # 書き込みには MCSM の画面の印が要る(よそのサイトからの書き込みを防ぐ)
    assert c.post("/web/api/v1/servers/鯖/stop").status_code == 403
    assert c.post("/web/api/v1/servers/鯖/stop", headers=X).status_code in (200, 409)
    # PC で役割を変える → すぐ効く
    acc = pc_get(pc, "/web/overview")["accounts"][0]
    pc.put(f"/api/v1/web/accounts/{acc['id']}", json={"role": "viewer", "servers": ["鯖"]}, headers={"Authorization": "Bearer tok"})
    assert c.post("/web/api/v1/servers/鯖/start", headers=X).status_code == 403


def test_new_device_needs_pc(web):
    app, _auth, pc, _ = web
    make_account(app, pc)
    other = client(app, ("192.168.1.40", 1))
    r = other.post("/web/api/auth/login", json={"name": "isikazu", "password": "password123"}, headers=X).json()
    assert r["state"] == "pending" and len(r["code"]) == 6
    assert other.get("/web/api/v1/servers").status_code == 401
    p = pc_get(pc, "/web/overview")["pending"][0]
    assert p["kind"] == "device" and p["ip"] == "192.168.1.40"
    pc_post(pc, f"/web/pending/{p['id']}", {"approve": True})
    assert other.get("/web/api/auth/status").json()["state"] == "ok"
    # ログアウトしても端末は覚えている(次はパスワードだけ)
    other.post("/web/api/auth/logout", headers=X)
    assert other.get("/web/api/v1/servers").status_code == 401
    assert other.post("/web/api/auth/login", json={"name": "isikazu", "password": "password123"}, headers=X).json()["state"] == "ok"
    # PC で端末を外す → 入れなくなる
    dev = next(d for d in pc_get(pc, "/web/overview")["devices"] if d["ip"] == "192.168.1.40")
    pc.delete(f"/api/v1/web/devices/{dev['id']}", headers={"Authorization": "Bearer tok"})
    assert other.get("/web/api/v1/servers").status_code == 401


def test_deny_and_lockout(web):
    app, auth, pc, _ = web
    make_account(app, pc)
    c = client(app, ("192.168.1.99", 1))
    for _ in range(5):
        r = c.post("/web/api/auth/login", json={"name": "isikazu", "password": "wrong-password"}, headers=X)
        assert r.status_code == 400
    r = c.post("/web/api/auth/login", json={"name": "isikazu", "password": "password123"}, headers=X)
    assert r.status_code == 429 and "待って" in r.json()["message"]
    # 拒否されたアカウントは消える
    inv = pc_post(pc, "/web/invites", {}).json()["token"]
    c2 = client(app, ("192.168.1.98", 1))
    c2.post("/web/api/auth/signup", json={"invite": inv, "name": "badguy", "password": "password123"}, headers=X)
    p = pc_get(pc, "/web/overview")["pending"][0]
    pc_post(pc, f"/web/pending/{p['id']}", {"approve": False})
    assert c2.get("/web/api/auth/status").json()["state"] == "none"
    assert [a["name"] for a in pc_get(pc, "/web/overview")["accounts"]] == ["isikazu"]
    # 招待は1回だけ・同じ Wi-Fi の中からだけ
    r = c2.post("/web/api/auth/signup", json={"invite": inv, "name": "again", "password": "password123"}, headers=X)
    assert r.json()["error"] == "bad_invite"
    inv2 = pc_post(pc, "/web/invites", {}).json()["token"]
    far = client(app, ("8.8.4.4", 1))
    assert far.get(f"/web/api/auth/invite/{inv2}").status_code == 403
    assert far.post("/web/api/auth/signup", json={"invite": inv2, "name": "far", "password": "password123"}, headers=X).status_code == 403
    with pytest.raises(AuthError):
        auth.signup(inv2, "a!", "password123", "", "192.168.1.2")


def test_admin_and_java_guard(web):
    app, _auth, pc, _ = web
    c = make_account(app, pc, "owner", "admin", ())
    assert [s["name"] for s in c.get("/web/api/v1/servers").json()] == ["鯖", "別鯖"]  # 管理者はすべて
    r = c.post("/web/api/v1/servers/鯖/launch", json={"java_path": "C:/Windows/System32/cmd.exe"}, headers=X)
    assert r.status_code == 400 and "Java" in r.json()["message"]
    assert c.post("/web/api/v1/servers/鯖/plugins/add", json={"path": "C:/x.jar"}, headers=X).json()["error"] == "pc_only"
    assert c.get("/web/api/v1/servers/鯖/settings").status_code == 200


def test_upload_plugin(web, tmp_path):
    app, _auth, pc, root = web
    c = make_account(app, pc, "owner", "admin", ())
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("plugin.yml", "name: Hello\nversion: 1.0\nmain: a.B\n")
    r = c.post("/web/api/upload/鯖/plugin?filename=hello.jar", content=buf.getvalue(), headers=X)
    assert r.status_code == 200, r.text
    assert (root / "鯖" / "plugins" / "hello.jar").is_file()
    assert not list((root / "up").glob("*/*"))  # 送られたファイルは残さない
    v = make_account(app, pc, "viewer1", "viewer", ("鯖",))
    assert v.post("/web/api/upload/鯖/plugin?filename=x.jar", content=b"x", headers=X).status_code == 403
    assert c.post("/web/api/upload/鯖/plugin?filename=../x.jar", content=b"x", headers=X).status_code == 400


def test_rules():
    assert rule_for("GET", "/servers/a/console") == ("view", "a")
    assert rule_for("POST", "/servers/a/kill") == ("admin", "a")
    assert rule_for("POST", "/servers/create")[0] == "admin"
    assert rule_for("POST", "/servers")[0] == "deny"  # PC のフォルダを取り込む
    assert rule_for("POST", "/servers/a/worlds/import")[0] == "deny"
    assert rule_for("GET", "/web/overview")[0] == "deny"
