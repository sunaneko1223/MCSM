import pytest

from mcsm.api import web_api


@pytest.mark.parametrize(
    "args",
    [
        ["-XX:+UseG1GC", "-XX:MaxGCPauseMillis=200", "-Dfile.encoding=UTF-8"],
        "-XX:+ParallelRefProcEnabled -XX:G1HeapRegionSize=8M -Dusing.aikars.flags=https://mcflags.emc.gs",
        [],
        "",
    ],
)
def test_web_jvm_args_allows_tuning(args) -> None:
    assert web_jvm_args_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        ["-javaagent:C:\\evil.jar"],
        ["-XX:OnError=cmd /c calc"],
        ["-XX:OnOutOfMemoryError=calc"],
        ["@C:\\args.txt"],
        ["-agentpath:C:\\x.dll"],
        ["-XX:Flags=C:\\f"],
        ["-XX:ErrorFile=C:\\x"],
        ["-Djava.library.path=C:\\x"],
        ["-cp", "C:\\x"],
        "-XX:+UseG1GC -javaagent:x.jar",
    ],
)
def test_web_jvm_args_blocks_code_execution(args) -> None:
    assert not web_jvm_args_ok(args)


def web_jvm_args_ok(a):
    return web_api.web_jvm_args_ok(a)


def test_settings_hidden_from_non_admin() -> None:
    d = {"items": [{"key": "motd", "value": "hi"}], "extra": [{"key": "rcon.password", "value": "s3cret"}],
         "launch": {"java_path": "C:\\java"}, "dir": "C:\\MCSM\\servers\\a", "name": "a"}  # fmt: skip
    out = web_api.clean_settings(d)
    assert "launch" not in out and "dir" not in out and out["extra"] == []
    assert out["items"] == d["items"]


@pytest.mark.parametrize(
    ("method", "path", "body", "blocked"),
    [
        ("PUT", "/web/accounts/abc", {"role": "admin"}, True),
        ("POST", "/web/pending/abc", {"approve": True, "role": "admin"}, True),
        ("PUT", "/web/accounts/abc", {"role": "operator"}, False),
        ("POST", "/web/pending/abc", {"approve": True, "role": "viewer"}, False),
        ("POST", "/web/pending/abc", {"approve": False}, False),
        ("POST", "/web/invites", {"role": "admin"}, True),
        ("POST", "/web/invites", {"role": "viewer"}, False),
    ],
)
def test_admin_grants_need_pc(method, path, body, blocked) -> None:
    assert web_api.grants_admin(method, path, body) is blocked


def test_market_search_needs_admin() -> None:
    assert web_api.rule_for("GET", "/servers/a/market/search")[0] == web_api.ADMIN


def _web(tmp_path, ip="8.8.4.4", remote=True):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from mcsm.core.webauth import WebAuth

    auth = WebAuth(tmp_path / "auth")
    app = web_api.create_web_app(FastAPI(), "t", auth, object(), tmp_path, remote=remote)
    return auth, TestClient(app, client=(ip, 1234))


def _banned_friend(auth, ip="8.8.4.4", hw="hw1"):
    tok, p = auth.signup(auth.create_invite(), "friend", "correct-horse", "MCSM-Android", ip, None, hw)
    auth.decide(p["id"], True)
    auth.ban_account(p["account"], ip_ban=True, discord_ids=[])
    return tok


def test_banned_ip_is_refused_everywhere(tmp_path) -> None:
    auth, c = _web(tmp_path)
    _banned_friend(auth)
    assert c.get("/web/api/auth/status").status_code == 403
    assert c.get("/").status_code == 403


def test_invite_check_returns_pc_id_and_refuses_banned_device(tmp_path) -> None:
    auth, c = _web(tmp_path, ip="192.168.1.5")
    tok = _banned_friend(auth, ip="192.168.1.5")
    inv = auth.create_invite()
    r = c.get(f"/web/api/auth/invite/{inv}")
    assert r.status_code == 200 and r.json()["pc_id"] == auth.pc_id()
    r = c.get(f"/web/api/auth/invite/{inv}", headers={web_api.HW_HEADER: "hw1"})
    assert r.status_code == 403 and r.json()["error"] == "banned"
    c.cookies.set(web_api.COOKIE, tok)
    r = c.post("/web/api/auth/signup", json={"invite": inv, "name": "again", "password": "correct-horse"},
               headers={"x-mcsm": "1"})  # fmt: skip
    assert r.status_code == 403 and r.json()["error"] == "banned"


def test_status_returns_pc_id_before_login(tmp_path) -> None:
    auth, c = _web(tmp_path, ip="192.168.1.5")
    assert c.get("/web/api/auth/status").json()["pc_id"] == auth.pc_id()


@pytest.mark.parametrize("method,path", [
    ("GET", "/web/overview"), ("POST", "/web/invites"), ("POST", "/web/pending/x"),
    ("PUT", "/web/accounts/x"), ("DELETE", "/web/accounts/x"), ("DELETE", "/web/devices/x"),
    ("POST", "/web/accounts/x/ban"), ("DELETE", "/web/bans/x"), ("PUT", "/web/accounts/x/password"),
])
def test_web_management_is_owner_only(method, path) -> None:
    assert web_api.rule_for(method, path)[0] == web_api.OWNER


@pytest.mark.parametrize("method,path", [("POST", "/servers/a/icon"), ("GET", "/system"), ("POST", "/plan")])
def test_parity_routes_need_admin(method, path) -> None:
    assert web_api.rule_for(method, path)[0] == web_api.ADMIN


def test_java_paths_collects_managed_and_found() -> None:
    # /java/installs が返すのは managed(MCSM が入れた)と others(PC で見つけた)。どちらも選んでよい
    listing = {"managed": [{"path": "C:\\m\\21\\bin\\java.exe"}], "others": [{"path": "C:\\j\\bin\\java.exe", "major": 17}]}
    assert web_api.java_paths(listing) == {"C:\\m\\21\\bin\\java.exe", "C:\\j\\bin\\java.exe"}
    assert web_api.java_paths({}) == set()
