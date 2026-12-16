"""PC の API と Web版の入口を本物でつないで、招待 → 作成 → 許可 → 権限 → BAN → 断られる まで通す。"""

from fastapi.testclient import TestClient

from mcsm.api import web_api


def _setup(tmp_path, monkeypatch):
    for k in ("MCSM_HOME", "MCSM_SERVERS_ROOT", "MCSM_JAVA_ROOT", "MCSM_BACKUPS_ROOT"):
        monkeypatch.setenv(k, str(tmp_path / k))
    from mcsm.api.local_api import create_app
    from mcsm.core import webauth as wa_mod
    from mcsm.services.server_service import ServerService

    made: list = []

    class Seen(wa_mod.WebAuth):  # create_app が作る WebAuth を手元に取る
        def __init__(self, *a, **k) -> None:
            super().__init__(*a, **k)
            made.append(self)

    monkeypatch.setattr(wa_mod, "WebAuth", Seen)
    service = ServerService(tmp_path / "servers.json")
    local = create_app(service, "t", web_host_enabled=False)
    web = web_api.create_web_app(local, "t", made[0], service, tmp_path / "up", remote=True)
    return made[0], TestClient(local), web


def test_invite_to_ban_flow(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    phone = TestClient(web, client=("8.8.4.4", 1234))
    w = {"x-mcsm": "1", web_api.HW_HEADER: "phone-hw", "user-agent": "MCSM-Android/0.4.0 (Pixel 8)"}

    assert pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h).status_code == 200
    inv = pc.post("/api/v1/web/invites", json={}, headers=h).json()["token"]

    r = phone.get(f"/web/api/auth/invite/{inv}", headers=w)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["pc_id"]
    r = phone.post("/web/api/auth/signup", json={"invite": inv, "name": "friend", "password": "correct-horse"}, headers=w)
    assert r.status_code == 200 and r.json()["state"] == "pending"
    pid = auth.data["pending"][0]["id"]
    acc = auth.data["pending"][0]["account"]

    # 許可だけ → 見るだけ・サーバー 0 台。権限は次に PC で決める
    assert pc.post(f"/api/v1/web/pending/{pid}", json={"approve": True}, headers=h).status_code == 200
    a = next(x for x in pc.get("/api/v1/web/overview", headers=h).json()["accounts"] if x["id"] == acc)
    assert a["role"] == "viewer" and a["servers"] == []
    assert pc.put(f"/api/v1/web/accounts/{acc}", json={"role": "operator", "servers": "*"}, headers=h).status_code == 200
    a = next(x for x in pc.get("/api/v1/web/overview", headers=h).json()["accounts"] if x["id"] == acc)
    assert a["role"] == "operator" and a["device_list"][0]["label"].startswith("MCSMアプリ")
    assert phone.get("/web/api/auth/status").json()["state"] == "ok"

    # オーナーは BAN できない。友達は BAN できる(IP も)
    owner = next(x for x in auth.overview()["accounts"] if x["owner"])
    assert pc.post(f"/api/v1/web/accounts/{owner['id']}/ban", json={"ip": True}, headers=h).status_code >= 400
    r = pc.post(f"/api/v1/web/accounts/{acc}/ban", json={"ip": True}, headers=h)
    assert r.status_code == 200 and r.json()["ban"]["ips"] == ["8.8.4.4"]
    assert phone.get("/web/api/auth/status").status_code == 403

    # 別の回線からでも、同じ端末(印)は招待を使えない
    other = TestClient(web, client=("9.9.9.9", 1234))
    inv2 = pc.post("/api/v1/web/invites", json={}, headers=h).json()["token"]
    r = other.get(f"/web/api/auth/invite/{inv2}", headers=w)
    assert r.status_code == 403 and r.json()["error"] == "banned"
    # 解除すると、また使える
    bid = pc.get("/api/v1/web/overview", headers=h).json()["bans"][0]["id"]
    assert pc.delete(f"/api/v1/web/bans/{bid}", headers=h).status_code == 200
    assert other.get(f"/web/api/auth/invite/{inv2}", headers=w).status_code == 200


def test_web_admin_cannot_touch_owner_devices(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    # 友達を管理者にする
    admin = TestClient(web, client=("192.168.1.5", 1234))
    inv = pc.post("/api/v1/web/invites", json={}, headers=h).json()["token"]
    admin.post("/web/api/auth/signup", json={"invite": inv, "name": "friend", "password": "correct-horse"}, headers=w)
    p = auth.data["pending"][0]
    pc.post(f"/api/v1/web/pending/{p['id']}", json={"approve": True, "role": "admin", "servers": "*"}, headers=h)
    # オーナーが別の端末からログイン → 許可待ち
    owner_phone = TestClient(web, client=("192.168.1.6", 1234))
    r = owner_phone.post("/web/api/auth/login", json={"name": "boss", "password": "correct-horse"}, headers=w)
    assert r.json()["state"] == "pending"
    op = next(x for x in auth.data["pending"] if x["account"] == auth.owner_id())
    r = admin.post(f"/web/api/v1/web/pending/{op['id']}", json={"approve": False}, headers=w)
    assert r.status_code == 403
    pc.post(f"/api/v1/web/pending/{op['id']}", json={"approve": True}, headers=h)
    r = admin.delete(f"/web/api/v1/web/devices/{op['device']}", headers=w)
    assert r.status_code == 403
    assert any(d["id"] == op["device"] for d in auth.data["devices"])
