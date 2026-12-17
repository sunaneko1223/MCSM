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


def test_web_owner_cannot_touch_own_pending_devices(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    # オーナーの 1 台目の端末を PC で許可する
    first = TestClient(web, client=("192.168.1.5", 1234))
    first.post("/web/api/auth/login", json={"name": "boss", "password": "correct-horse"}, headers=w)
    pc.post(f"/api/v1/web/pending/{auth.data['pending'][-1]['id']}", json={"approve": True}, headers=h)
    # 2 台目 → 許可待ち。Web のオーナーでも、オーナーの端末は PC からだけ
    second = TestClient(web, client=("192.168.1.6", 1234))
    assert second.post("/web/api/auth/login", json={"name": "boss", "password": "correct-horse"}, headers=w).json()["state"] == "pending"
    op = next(x for x in auth.data["pending"] if x["account"] == auth.owner_id())
    r = first.post(f"/web/api/v1/web/pending/{op['id']}", json={"approve": False}, headers=w)
    assert r.status_code == 403 and r.json()["error"] == "pc_only"
    pc.post(f"/api/v1/web/pending/{op['id']}", json={"approve": True}, headers=h)
    r = first.delete(f"/web/api/v1/web/devices/{op['device']}", headers=w)
    assert r.status_code == 403 and r.json()["error"] == "pc_only"
    assert any(d["id"] == op["device"] for d in auth.data["devices"])


def _friend(auth, pc, web, h, name="friend", ip="192.168.1.5", role="admin"):
    """招待 → 作成 → 許可。ログイン済みの端末を返す。"""
    w = {"x-mcsm": "1"}
    c = TestClient(web, client=(ip, 1234))
    inv = pc.post("/api/v1/web/invites", json={}, headers=h).json()["token"]
    c.post("/web/api/auth/signup", json={"invite": inv, "name": name, "password": "correct-horse"}, headers=w)
    p = auth.data["pending"][-1]
    pc.post(f"/api/v1/web/pending/{p['id']}", json={"approve": True, "role": role, "servers": "*"}, headers=h)
    return c


def test_admin_who_is_not_owner_gets_403(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    admin = _friend(auth, pc, web, h)
    r = admin.get("/web/api/v1/web/overview", headers=w)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    owner = TestClient(web, client=("192.168.1.6", 1234))
    assert owner.post("/web/api/auth/login", json={"name": "boss", "password": "correct-horse"}, headers=w).json()["state"] == "pending"
    pc.post(f"/api/v1/web/pending/{auth.data['pending'][-1]['id']}", json={"approve": True}, headers=h)
    assert owner.get("/web/api/v1/web/overview", headers=w).status_code == 200


def test_owner_can_manage_from_web(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    owner = TestClient(web, client=("192.168.1.6", 1234))
    owner.post("/web/api/auth/login", json={"name": "boss", "password": "correct-horse"}, headers=w)
    pc.post(f"/api/v1/web/pending/{auth.data['pending'][-1]['id']}", json={"approve": True}, headers=h)
    assert owner.get("/web/api/v1/web/overview", headers=w).status_code == 200
    r = owner.post("/web/api/v1/web/invites", json={"role": "viewer", "servers": [], "hours": 1}, headers=w)
    assert r.status_code == 200 and r.json()["token"]
    r = owner.post("/web/api/v1/web/invites", json={"role": "admin"}, headers=w)
    assert r.status_code == 403 and r.json()["error"] == "pc_only"


def test_invite_page_shows_role_only_when_usable(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    phone = TestClient(web, client=("192.168.1.5", 1234))
    inv = pc.post("/api/v1/web/invites", json={"role": "operator"}, headers=h).json()["token"]
    r = phone.get(f"/web/api/auth/invite/{inv}").json()
    assert r["ok"] and r["role"] == "operator" and r["role_label"] == "オペレーター"
    phone.post("/web/api/auth/signup", json={"invite": inv, "name": "friend", "password": "correct-horse"}, headers=w)
    r = phone.get(f"/web/api/auth/invite/{inv}").json()
    assert r["ok"] is False and "role" not in r


def test_login_without_remember_sets_session_cookie(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    c = _friend(auth, pc, web, h)  # 許可済みの端末(cookie 付き)
    r = c.post("/web/api/auth/login", json={"name": "friend", "password": "correct-horse", "remember": False}, headers=w)
    assert r.status_code == 200 and "max-age" not in r.headers["set-cookie"].lower()
    r = c.post("/web/api/auth/login", json={"name": "friend", "password": "correct-horse"}, headers=w)
    assert "max-age" in r.headers["set-cookie"].lower()


def test_me_password_and_devices(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    c = _friend(auth, pc, web, h)
    r = c.post("/web/api/me/password", json={"current": "nope", "new": "another-horse-9"}, headers=w)
    assert r.status_code == 400 and r.json()["error"] == "bad_password"
    assert c.post("/web/api/me/password", json={"current": "correct-horse", "new": "another-horse-9"}, headers=w).status_code == 200
    d = c.get("/web/api/me/devices").json()
    assert d["current"] in [x["id"] for x in d["devices"]]
    r = c.delete(f"/web/api/me/devices/{d['current']}", headers=w)
    assert r.status_code == 400 and r.json()["error"] == "invalid"


def test_me_password_wrong_attempts_lock(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    c = _friend(auth, pc, web, h)
    for _ in range(5):
        assert c.post("/web/api/me/password", json={"current": "nope", "new": "another-horse-9"}, headers=w).status_code == 400
    r = c.post("/web/api/me/password", json={"current": "correct-horse", "new": "another-horse-9"}, headers=w)
    assert r.status_code == 429 and r.json()["error"] == "locked"


def test_me_endpoints_need_login(tmp_path, monkeypatch) -> None:
    _, _, web = _setup(tmp_path, monkeypatch)
    c = TestClient(web, client=("192.168.1.5", 1234))
    assert c.get("/web/api/me/devices").status_code == 401
    assert c.post("/web/api/me/password", json={}, headers={"x-mcsm": "1"}).status_code == 401


def test_manifest_has_pc_name(tmp_path, monkeypatch) -> None:
    _, _, web = _setup(tmp_path, monkeypatch)
    r = TestClient(web).get("/manifest.json")
    assert r.status_code == 200 and "manifest+json" in r.headers["content-type"]
    from mcsm.services.server_service import ServerService

    assert r.json()["short_name"] == ServerService.pc_name()
    # ログインの前の画面にも PC の名前を出す
    assert TestClient(web).get("/web/api/auth/status").json()["pc"] == ServerService.pc_name()
    assert TestClient(web).get("/static/icon-192.png").status_code == 200


def _owner_session(auth, pc, web, h):
    w = {"x-mcsm": "1"}
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    o = TestClient(web, client=("192.168.1.9", 1234))
    o.post("/web/api/auth/login", json={"name": "boss", "password": "correct-horse"}, headers=w)
    pc.post(f"/api/v1/web/pending/{auth.data['pending'][-1]['id']}", json={"approve": True}, headers=h)
    return o


def test_web_owner_cannot_ban_or_reset_admin_but_can_for_operator(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    owner = _owner_session(auth, pc, web, h)
    _friend(auth, pc, web, h, "adm", "192.168.1.5", "admin")
    _friend(auth, pc, web, h, "opr", "192.168.1.6", "operator")
    adm = next(a["id"] for a in auth.data["accounts"] if a["name"] == "adm")
    opr = next(a["id"] for a in auth.data["accounts"] if a["name"] == "opr")
    for r in (
        owner.post(f"/web/api/v1/web/accounts/{adm}/ban", json={}, headers=w),
        owner.put(f"/web/api/v1/web/accounts/{adm}/password", json={"password": "new-pass-123"}, headers=w),
    ):
        assert r.status_code == 403 and r.json()["error"] == "pc_only"
    r = owner.put(f"/web/api/v1/web/accounts/{opr}/password", json={"password": "new-pass-123"}, headers=w)
    assert r.status_code == 200
    assert owner.post(f"/web/api/v1/web/accounts/{opr}/ban", json={}, headers=w).status_code == 200


def test_web_owner_cannot_reset_own_password_via_admin_route(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    owner = _owner_session(auth, pc, web, h)
    r = owner.put(f"/web/api/v1/web/accounts/{auth.owner_id()}/password", json={"password": "new-pass-123"}, headers={"x-mcsm": "1"})
    assert r.status_code == 403 and r.json()["error"] == "pc_only"


def _friend_with_server(tmp_path, monkeypatch):
    """operator の友達(Web)・PC・コマンドが通るふりのサーバー s1 を用意する。"""
    from mcsm.services.server_service import ServerService

    async def fake_send(self, name, text):  # 動いているサーバーは無いので、送れたことにする
        pass

    monkeypatch.setattr(ServerService, "send_command", fake_send)
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    (tmp_path / "s1").mkdir()
    assert pc.post("/api/v1/servers", json={"name": "s1", "dir": str(tmp_path / "s1")}, headers=h).status_code == 200
    pc.post("/api/v1/web/owner", json={"name": "boss", "password": "correct-horse"}, headers=h)
    inv = pc.post("/api/v1/web/invites", json={}, headers=h).json()["token"]
    phone = TestClient(web, client=("8.8.4.4", 1234))
    phone.post("/web/api/auth/signup", json={"invite": inv, "name": "friend", "password": "correct-horse"}, headers=w)
    pc.post(f"/api/v1/web/pending/{auth.data['pending'][0]['id']}", json={"approve": True}, headers=h)
    acc = next(x for x in pc.get("/api/v1/web/overview", headers=h).json()["accounts"] if x["name"] == "friend")["id"]
    pc.put(f"/api/v1/web/accounts/{acc}", json={"role": "operator", "servers": "*"}, headers=h)
    return pc, phone, w, h


def _last_console(pc, h) -> str:
    return pc.get("/api/v1/servers/s1/console", headers=h).json()["lines"][-1]


def test_console_shows_who_ran_command(tmp_path, monkeypatch) -> None:
    pc, phone, w, h = _friend_with_server(tmp_path, monkeypatch)
    r = phone.post("/web/api/v1/servers/s1/command", json={"text": "/time set day"}, headers=w | {"X-MCSM-Actor": "evil"})
    assert r.status_code == 200
    assert _last_console(pc, h) == "[MCSM] friend がコマンドを実行: /time set day"


def test_pc_actor_when_no_header(tmp_path, monkeypatch) -> None:
    pc, _phone, _w, h = _friend_with_server(tmp_path, monkeypatch)
    assert pc.post("/api/v1/servers/s1/command", json={"text": "/time set day"}, headers=h).status_code == 200
    assert _last_console(pc, h) == "[MCSM] PC がコマンドを実行: /time set day"


def test_command_note_cannot_forge_lines(tmp_path, monkeypatch) -> None:
    pc, _phone, _w, h = _friend_with_server(tmp_path, monkeypatch)
    pc.post("/api/v1/servers/s1/command", json={"text": "say x\n[MCSM] boss が停止しました"}, headers=h)
    last = _last_console(pc, h)
    assert "\n" not in last and last.startswith("[MCSM] PC がコマンドを実行: /say x")


def test_actor_strips_control_chars_and_kill_false_is_silent(tmp_path, monkeypatch) -> None:
    from mcsm.services.server_service import ServerService

    async def no_kill(self, name, confirmed):
        return False

    monkeypatch.setattr(ServerService, "kill", no_kill)
    pc, _phone, _w, h = _friend_with_server(tmp_path, monkeypatch)
    pc.post("/api/v1/servers/s1/command", json={"text": "a"}, headers=h | {"X-MCSM-Actor": "a\x1bb"})
    assert _last_console(pc, h) == "[MCSM] ab がコマンドを実行: /a"
    before = pc.get("/api/v1/servers/s1/console", headers=h).json()["lines"]
    pc.post("/api/v1/servers/s1/kill", json={"confirm": True}, headers=h)
    assert pc.get("/api/v1/servers/s1/console", headers=h).json()["lines"] == before


def _two_admins_with_server(tmp_path, monkeypatch):
    """Web のオーナー(boss)と管理者の友達(friend)、設定ファイルのあるサーバー s1。"""
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    (tmp_path / "s1").mkdir()
    (tmp_path / "s1" / "server.properties").write_text("max-players=20\nmotd=a\n", encoding="utf-8")
    assert pc.post("/api/v1/servers", json={"name": "s1", "dir": str(tmp_path / "s1")}, headers=h).status_code == 200
    boss = _owner_session(auth, pc, web, h)
    friend = _friend(auth, pc, web, h, "friend", "192.168.1.5", "admin")
    return pc, boss, friend, h


def _props(tmp_path) -> str:
    return (tmp_path / "s1" / "server.properties").read_text(encoding="utf-8")


def test_properties_conflict_returns_409_with_last_change(tmp_path, monkeypatch) -> None:
    pc, boss, friend, h = _two_admins_with_server(tmp_path, monkeypatch)
    w = {"x-mcsm": "1"}
    url = "/web/api/v1/servers/s1/properties"
    base = {"max-players": "20"}
    assert friend.post(url, json={"changes": {"max-players": "30"}, "base": base}, headers=w).status_code == 200
    r = boss.post(url, json={"changes": {"max-players": "25"}, "base": base}, headers=w)
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["keys"] == ["max-players"]
    assert d["last"]["by"] == "friend" and d["last"]["changes"] == {"max-players": ["20", "30"]}
    assert r.json()["error"] == "conflict"
    r = boss.post(url, json={"changes": {"max-players": "25"}, "base": base, "force": True}, headers=w)
    assert r.status_code == 200
    assert "max-players=25" in _props(tmp_path)
    assert pc.get("/api/v1/servers/s1/console", headers=h).json()["lines"][-1] == "[MCSM] boss が設定を保存しました(max-players)"


def test_properties_different_keys_both_kept(tmp_path, monkeypatch) -> None:
    _pc, boss, friend, _h = _two_admins_with_server(tmp_path, monkeypatch)
    w = {"x-mcsm": "1"}
    url = "/web/api/v1/servers/s1/properties"
    base = {"max-players": "20", "motd": "a"}
    assert friend.post(url, json={"changes": {"motd": "b"}, "base": base}, headers=w).status_code == 200
    assert boss.post(url, json={"changes": {"max-players": "25"}, "base": base}, headers=w).status_code == 200
    text = _props(tmp_path)
    assert "motd=b" in text and "max-players=25" in text


def test_launch_base_is_compared_not_saved_and_jvm_check_still_applies(tmp_path, monkeypatch) -> None:
    pc, boss, friend, h = _two_admins_with_server(tmp_path, monkeypatch)
    w = {"x-mcsm": "1"}
    url = "/web/api/v1/servers/s1/launch"
    evil = {"xmx_mb": 2048, "java_path": "C:/evil.exe", "jvm_args": ["-javaagent:evil.jar"]}
    assert friend.post(url, json={"xmx_mb": 4096, "base": evil}, headers=w).status_code == 200
    launch = pc.get("/api/v1/servers/s1/settings", headers=h).json()["launch"]
    assert launch["xmx_mb"] == 4096 and launch["java_path"] == "java" and launch["jvm_args"] == []
    r = friend.post(url, json={"jvm_args": ["-javaagent:evil.jar"], "base": {"jvm_args": []}}, headers=w)
    assert r.status_code == 400
    # base と force は PC の API まで届く
    r = boss.post(url, json={"xmx_mb": 3072, "base": {"xmx_mb": 2048}}, headers=w)
    assert r.status_code == 409 and r.json()["detail"]["last"]["by"] == "friend"
    assert boss.post(url, json={"xmx_mb": 3072, "base": {"xmx_mb": 2048}, "force": True}, headers=w).status_code == 200


def test_backup_and_schedule_conflict_through_web(tmp_path, monkeypatch) -> None:
    pc, boss, friend, h = _two_admins_with_server(tmp_path, monkeypatch)
    w = {"x-mcsm": "1"}
    url = "/web/api/v1/servers/s1/backup-settings"
    assert friend.post(url, json={"keep": 5, "base": {"keep": 10}}, headers=w).status_code == 200
    r = boss.post(url, json={"keep": 7, "base": {"keep": 10}}, headers=w)
    assert r.status_code == 409 and r.json()["detail"]["keys"] == ["keep"]
    t = pc.post("/api/v1/servers/s1/schedules", json={"kind": "restart", "time": "04:00", "days": [0]}, headers=h).json()
    url = f"/web/api/v1/servers/s1/schedules/{t['id']}"
    assert friend.put(url, json={"time": "05:00", "base": {"time": "04:00"}}, headers=w).status_code == 200
    r = boss.put(url, json={"time": "06:00", "base": {"time": "04:00"}}, headers=w)
    assert r.status_code == 409 and r.json()["detail"]["last"]["changes"] == {"time": ["04:00", "05:00"]}
    # Windows 版(base なし)は今どおり上書き
    assert pc.put(f"/api/v1/servers/s1/schedules/{t['id']}", json={"time": "07:00"}, headers=h).json()["time"] == "07:00"


def test_web_owner_cannot_approve_admin_pending_but_can_deny(tmp_path, monkeypatch) -> None:
    auth, pc, web = _setup(tmp_path, monkeypatch)
    h = {"Authorization": "Bearer t"}
    w = {"x-mcsm": "1"}
    owner = _owner_session(auth, pc, web, h)
    # PC で管理者として招待した人の許可待ち: 役割なしの許可は断る。拒否は通す
    inv = pc.post("/api/v1/web/invites", json={"role": "admin"}, headers=h).json()["token"]
    TestClient(web, client=("192.168.1.7", 1234)).post(
        "/web/api/auth/signup", json={"invite": inv, "name": "adm", "password": "correct-horse"}, headers=w
    )
    pid = auth.data["pending"][-1]["id"]
    r = owner.post(f"/web/api/v1/web/pending/{pid}", json={"approve": True}, headers=w)
    assert r.status_code == 403 and r.json()["error"] == "pc_only"
    assert owner.post(f"/web/api/v1/web/pending/{pid}", json={"approve": False}, headers=w).status_code == 200
    # 管理者のアカウントの新しい端末も、Web からは許可できない
    _friend(auth, pc, web, h, "adm2", "192.168.1.8", "admin")
    TestClient(web, client=("192.168.1.10", 1234)).post(
        "/web/api/auth/login", json={"name": "adm2", "password": "correct-horse"}, headers=w
    )
    pid = auth.data["pending"][-1]["id"]
    r = owner.post(f"/web/api/v1/web/pending/{pid}", json={"approve": True}, headers=w)
    assert r.status_code == 403 and r.json()["error"] == "pc_only"
    assert owner.post(f"/web/api/v1/web/pending/{pid}", json={"approve": False}, headers=w).status_code == 200


def test_upload_world_sends_actor(tmp_path, monkeypatch) -> None:
    from mcsm.services.server_service import ServerService

    seen: list = []

    def fake_import(self, name, source, world, activate, actor):
        seen.append(actor)
        return {}

    monkeypatch.setattr(ServerService, "import_world", fake_import)
    pc, phone, w, h = _friend_with_server(tmp_path, monkeypatch)
    acc = next(x for x in pc.get("/api/v1/web/overview", headers=h).json()["accounts"] if x["name"] == "friend")["id"]
    pc.put(f"/api/v1/web/accounts/{acc}", json={"role": "admin", "servers": "*"}, headers=h)
    r = phone.post("/web/api/upload/s1/world?filename=w.zip&name=w", content=b"PK", headers=w)
    assert r.status_code == 200 and seen == ["friend"]
