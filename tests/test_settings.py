import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.core import players, propschema, trash
from mcsm.core.properties import PropertiesConflict, PropertiesFile, unescape
from mcsm.services import server_service
from mcsm.services.server_service import ServerService

FAKE = str(Path(__file__).parent / "fake_server.py")
H = {"Authorization": "Bearer tok"}


# ---------------- server.properties ----------------
SAMPLE = (
    "#Minecraft server properties\r\n"
    "#Wed Dec 02 12:00:00 JST 2026\r\n"
    "motd=\\u65e5\\u672c\\u8a9e\\u306e\\u9bd6\r\n"
    "server-port=25565\r\n"
    "unknown-new-key=hello\r\n"
    "this line is broken\r\n"
    "white-list=true\r\n"
)


def test_properties_roundtrip_keeps_everything(tmp_path):
    p = tmp_path / "server.properties"
    p.write_bytes(SAMPLE.encode())
    pf = PropertiesFile.load(p)
    v = pf.values()
    assert v["motd"] == "日本語の鯖" and v["white-list"] == "true" and v["unknown-new-key"] == "hello"
    pf.save()
    assert p.read_bytes() == SAMPLE.encode()  # 何も変えなければ1バイトも変わらない


def test_properties_change_only_one_line(tmp_path):
    p = tmp_path / "server.properties"
    p.write_bytes(SAMPLE.encode())
    pf = PropertiesFile.load(p)
    pf.set("white-list", "false")
    pf.set("motd", "新しい 説明 😀")
    pf.set("new-key", "x")
    pf.save()
    out = p.read_bytes().decode("ascii")
    assert "#Wed Dec 02" in out and "this line is broken" in out and "unknown-new-key=hello" in out
    assert "white-list=false" in out and out.endswith("new-key=x\r\n")
    assert PropertiesFile.load(p).get("motd") == "新しい 説明 😀"
    assert (tmp_path / "server.properties.bak").read_bytes() == SAMPLE.encode()
    assert not (tmp_path / "server.properties.tmp").exists()


def test_properties_conflict_detected(tmp_path):
    p = tmp_path / "server.properties"
    p.write_text("a=1\n")
    pf = PropertiesFile.load(p)
    p.write_text("a=2\n")  # 外で書き換え
    pf.set("a", "3")
    with pytest.raises(PropertiesConflict):
        pf.save()
    assert p.read_text() == "a=2\n"


def test_properties_missing_file_created(tmp_path):
    pf = PropertiesFile.load(tmp_path / "server.properties")
    assert pf.fingerprint is None and pf.values() == {}
    pf.set("motd", "x")
    pf.save()
    assert (tmp_path / "server.properties").read_text() == "motd=x\n"


@pytest.mark.parametrize(
    "line,key,val",
    [
        ("a = b", "a", "b"),
        ("a:b", "a", "b"),
        ("a b", "a", "b"),
        ("  a=b=c", "a", "b=c"),
        ("level-type=minecraft\\:normal", "level-type", "minecraft:normal"),
    ],
)
def test_properties_syntax(tmp_path, line, key, val):
    (tmp_path / "s").write_text(line + "\n")
    assert PropertiesFile.load(tmp_path / "s").get(key) == val


def test_properties_duplicate_key(tmp_path):
    (tmp_path / "s").write_text("a=1\na=2\n")
    pf = PropertiesFile.load(tmp_path / "s")
    pf.set("a", "3")
    pf.save()
    assert PropertiesFile.load(tmp_path / "s").values() == {"a": "3"}


def test_unescape():
    assert unescape("\\u3042\\t\\\\") == "あ\t\\"
    assert unescape("\\ud83d\\ude00") == "😀"


# ---------------- 項目の定義 ----------------
def test_schema_defaults_are_valid_and_groups_known():
    for it in propschema.ITEMS:
        assert it.group in propschema.GROUPS
        assert propschema.validate(it.key, it.default) is None, it.key


@pytest.mark.parametrize(
    "k,v,ok",
    [
        ("pvp", "true", True),
        ("pvp", "yes", False),
        ("max-players", "0", False),
        ("max-players", "abc", False),
        ("difficulty", "hard", True),
        ("difficulty", "extreme", False),
        ("motd", "x" * 201, False),
        ("unknown", "anything", True),
        ("unknown", "a\nb", False),
    ],
)
def test_schema_validate(k, v, ok):
    assert (propschema.validate(k, v) is None) is ok


# ---------------- プレイヤー ----------------
@pytest.mark.parametrize(
    "msg,res",
    [("Steve joined the game", ("join", "Steve")), ("Alex_1 left the game", ("leave", "Alex_1")), ("<Steve> Bob joined the game", None)],
)
def test_presence(msg, res):
    assert players.parse_presence(msg) == res


def test_parse_list():
    assert players.parse_list("There are 2 of a max of 20 players online: Steve, Alex") == ["Steve", "Alex"]
    assert players.parse_list("There are 0 of a max of 20 players online: ") == []
    assert players.parse_list("There are 1 of a max of 20 players online: default: Steve") == ["Steve"]
    assert players.parse_list("hello") is None


@pytest.mark.parametrize(
    "name,ok", [("Steve", True), ("a_b_123", True), ("a" * 17, False), ("bad name", False), ("x;stop", False), ("", False)]
)
def test_valid_name(name, ok):
    assert players.valid_name(name) is ok


def test_apply_offline_files(tmp_path):
    lookup = lambda n: (n.capitalize(), "11111111-2222-3333-4444-555555555555")
    players.apply_offline(tmp_path, "op", "steve", lookup=lookup)
    players.apply_offline(tmp_path, "whitelist_add", "steve", lookup=lookup)
    players.apply_offline(tmp_path, "ban", "bob", "荒らし", lookup=lookup)
    players.apply_offline(tmp_path, "ban_ip", "192.168.1.5", "x")
    lists = players.read_lists(tmp_path)
    assert lists["ops"][0]["name"] == "Steve" and lists["whitelist"][0]["uuid"].count("-") == 4
    assert lists["bans"][0]["reason"] == "荒らし" and lists["ipbans"][0]["ip"] == "192.168.1.5"
    players.apply_offline(tmp_path, "op", "Steve", lookup=lookup)  # 重複は増やさない
    assert len(players.read_lists(tmp_path)["ops"]) == 1
    players.apply_offline(tmp_path, "deop", "STEVE")
    players.apply_offline(tmp_path, "pardon", "bob")
    players.apply_offline(tmp_path, "pardon_ip", "192.168.1.5")
    lists = players.read_lists(tmp_path)
    assert lists["ops"] == [] and lists["bans"] == [] and lists["ipbans"] == []
    with pytest.raises(players.PlayerError):
        players.apply_offline(tmp_path, "deop", "nobody")
    with pytest.raises(players.PlayerError):
        players.apply_offline(tmp_path, "kick", "Steve")


def test_broken_json_reported(tmp_path):
    (tmp_path / "ops.json").write_text("{broken")
    with pytest.raises(players.PlayerError, match="ops.json"):
        players.read_lists(tmp_path)


def test_command_for_has_no_injection():
    assert players.command_for("kick", "Steve", "理由") == "kick Steve 理由"
    assert players.clean_reason("a\nstop") == "a stop"


# ---------------- サービス+API ----------------
@pytest.fixture
def api(tmp_path, monkeypatch):
    root = tmp_path / "servers"
    svc = ServerService(
        tmp_path / "data" / "servers.json",
        servers_root=root,
        cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"],
        precheck_fn=lambda: [],
    )
    with TestClient(create_app(svc, "tok")) as c:
        c.svc, c.tmp, c.root = svc, tmp_path, root
        yield c


def add(c, name):
    d = c.root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "server.properties").write_text("#c\nserver-port=25565\nmotd=x\n")
    assert c.post("/api/v1/servers", headers=H, json={"name": name, "dir": str(d)}).status_code == 200
    return d


def wait_state(c, name, state, t=10):
    end = time.time() + t
    while time.time() < end:
        if c.get(f"/api/v1/servers/{name}", headers=H).json()["state"] == state:
            return
        time.sleep(0.05)
    raise AssertionError(state)


def test_settings_get_and_save(api):
    d = add(api, "a")
    s = api.get("/api/v1/servers/a/settings", headers=H).json()
    items = {i["key"]: i for i in s["items"]}
    assert items["motd"]["value"] == "x" and items["pvp"]["value"] == "true" and not items["pvp"]["present"]
    r = api.post(
        "/api/v1/servers/a/properties", headers=H, json={"changes": {"pvp": "false", "motd": "日本語"}, "fingerprint": s["fingerprint"]}
    )
    assert r.status_code == 200 and r.json()["restart_needed"] is False
    text = (d / "server.properties").read_text()
    assert text.startswith("#c\n") and "pvp=false" in text and "\\u65e5" in text
    # 古いフィンガープリントでは保存できない
    r = api.post("/api/v1/servers/a/properties", headers=H, json={"changes": {"pvp": "true"}, "fingerprint": s["fingerprint"]})
    assert r.status_code == 409 and r.json()["error"] == "conflict"


def test_settings_validation(api):
    add(api, "a")
    fp = api.get("/api/v1/servers/a/settings", headers=H).json()["fingerprint"]
    r = api.post("/api/v1/servers/a/properties", headers=H, json={"changes": {"max-players": "0", "bad=key": "1"}, "fingerprint": fp})
    assert r.status_code == 400 and set(r.json()["detail"]) == {"max-players", "bad=key"}


def test_settings_port_conflict_between_servers(api):
    add(api, "a")
    add(api, "b")
    for n, port in (("a", "25570"), ("b", "25570")):
        fp = api.get(f"/api/v1/servers/{n}/settings", headers=H).json()["fingerprint"]
        r = api.post(f"/api/v1/servers/{n}/properties", headers=H, json={"changes": {"server-port": port}, "fingerprint": fp})
    assert r.status_code == 400 and "server-port" in r.json()["detail"]


def test_launch_and_info_and_icon(api):
    add(api, "a")
    r = api.post("/api/v1/servers/a/launch", headers=H, json={"xms_mb": 1024, "xmx_mb": 4096, "jvm_args": "-XX:+UseG1GC"})
    assert r.status_code == 200
    s = api.get("/api/v1/servers/a/settings", headers=H).json()
    assert s["launch"]["xmx_mb"] == 4096 and s["launch"]["jvm_args"] == ["-XX:+UseG1GC"]
    assert api.post("/api/v1/servers/a/launch", headers=H, json={"jvm_args": ["-Xmx8G"]}).status_code == 400
    assert api.post("/api/v1/servers/a/launch", headers=H, json={"xms_mb": 8000, "xmx_mb": 4096}).status_code == 400
    api.post("/api/v1/servers/a/info", headers=H, json={"description": "友達用\nの鯖"})
    assert api.get("/api/v1/servers/a", headers=H).json()["description"] == "友達用 の鯖"
    # アイコン: 64x64 PNG だけ
    import base64
    import struct
    import zlib

    def png(w, h):
        raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )

    ok = api.post("/api/v1/servers/a/icon", headers=H, json={"png_base64": base64.b64encode(png(64, 64)).decode()})
    assert ok.status_code == 200 and api.get("/api/v1/servers/a", headers=H).json()["has_icon"]
    assert api.post("/api/v1/servers/a/icon", headers=H, json={"png_base64": base64.b64encode(png(32, 32)).decode()}).status_code == 400
    assert api.post("/api/v1/servers/a/icon", headers=H, json={"png_base64": base64.b64encode(b"GIF89a").decode()}).status_code == 400
    assert api.get("/api/v1/servers/a/icon", headers=H).json()["png_base64"]
    api.post("/api/v1/servers/a/icon", headers=H, json={"png_base64": None})
    assert not api.get("/api/v1/servers/a", headers=H).json()["has_icon"]


def test_rename_moves_folder(api):
    d = add(api, "古い名前")
    (d / "world").mkdir()
    r = api.post("/api/v1/servers/古い名前/info", headers=H, json={"name": "新しい 名前"})
    assert r.status_code == 200 and r.json()["name"] == "新しい 名前"
    nd = api.root / "新しい 名前"
    assert nd.is_dir() and (nd / "world").is_dir() and not d.exists()
    s = api.get("/api/v1/servers/新しい 名前", headers=H).json()
    assert Path(s["dir"]) == nd
    assert api.get("/api/v1/servers/古い名前", headers=H).status_code == 404
    # 登録ファイルにも反映(コア再起動後も残る)
    assert [x["name"] for x in ServerService(api.tmp / "data" / "servers.json", servers_root=api.root).list_servers()] == ["新しい 名前"]


def test_rename_refused_cases(api):
    add(api, "a")
    add(api, "b")
    (api.root / "taken").mkdir()
    assert api.post("/api/v1/servers/a/info", headers=H, json={"name": "b"}).json()["error"] == "dup_name"
    assert api.post("/api/v1/servers/a/info", headers=H, json={"name": "taken"}).json()["error"] == "dir_exists"
    assert api.post("/api/v1/servers/a/info", headers=H, json={"name": "CON"}).json()["error"] == "bad_name"
    assert (api.root / "a").is_dir()  # 失敗時は何も変わらない


def test_running_refuses_rename_launch_delete(api):
    add(api, "a")
    api.post("/api/v1/servers/a/start", headers=H)
    wait_state(api, "a", "RUNNING")
    assert api.post("/api/v1/servers/a/info", headers=H, json={"name": "z"}).json()["error"] == "busy"
    assert api.post("/api/v1/servers/a/launch", headers=H, json={"xmx_mb": 4096}).json()["error"] == "busy"
    assert api.post("/api/v1/servers/a/delete", headers=H, json={"confirm_name": "a"}).json()["error"] == "busy"
    # 稼働中のプロパティ保存は可能(再起動で反映)
    fp = api.get("/api/v1/servers/a/settings", headers=H).json()["fingerprint"]
    r = api.post("/api/v1/servers/a/properties", headers=H, json={"changes": {"pvp": "false"}, "fingerprint": fp})
    assert r.json()["restart_needed"] is True
    api.post("/api/v1/servers/a/stop", headers=H)
    wait_state(api, "a", "STOPPED")


def test_delete_to_trash(api, monkeypatch):
    d = add(api, "a")
    moved = []
    monkeypatch.setattr(server_service, "send_to_trash", lambda p: (moved.append(p), __import__("shutil").rmtree(p)))
    assert api.post("/api/v1/servers/a/delete", headers=H, json={"confirm_name": "x"}).json()["error"] == "confirm_required"
    assert d.exists()
    r = api.post("/api/v1/servers/a/delete", headers=H, json={"confirm_name": "a"})
    assert r.status_code == 200 and r.json()["trashed"] is True and moved == [d]
    assert api.get("/api/v1/servers", headers=H).json() == []
    # 同じ名前で取り込み直せる
    add(api, "a")


def test_delete_no_trash_needs_permanent(api, monkeypatch):
    d = add(api, "a")

    def no_trash(_p):
        raise trash.TrashUnavailable("x")

    monkeypatch.setattr(server_service, "send_to_trash", no_trash)
    r = api.post("/api/v1/servers/a/delete", headers=H, json={"confirm_name": "a"})
    assert r.json()["error"] == "no_trash" and d.exists()
    r = api.post("/api/v1/servers/a/delete", headers=H, json={"confirm_name": "a", "permanent": True})
    assert r.status_code == 200 and not d.exists()


def test_players_running_online_and_commands(api):
    add(api, "a")
    with api.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": "tok"})
        ws.receive_json()
        api.post("/api/v1/servers/a/start", headers=H)
        wait_state(api, "a", "RUNNING")
        api.post("/api/v1/servers/a/command", headers=H, json={"text": "join Steve\njoin Alex"})
        end = time.time() + 5
        while time.time() < end:
            m = ws.receive_json()
            if m["type"] == "players" and m["online"] == ["Steve", "Alex"]:
                break
        assert m["online"] == ["Steve", "Alex"]
    assert api.get("/api/v1/servers/a/players", headers=H).json()["online"] == ["Steve", "Alex"]
    r = api.post("/api/v1/servers/a/players", headers=H, json={"action": "op", "target": "Steve"})
    assert r.json()["via"] == "command"
    time.sleep(0.3)
    assert any("echo op Steve" in x for x in api.get("/api/v1/servers/a/console", headers=H).json()["lines"])
    # 名前の検証(コマンド注入の防止)
    assert api.post("/api/v1/servers/a/players", headers=H, json={"action": "kick", "target": "x\nstop"}).status_code == 400
    assert api.post("/api/v1/servers/a/players", headers=H, json={"action": "explode", "target": "Steve"}).status_code == 400
    api.post("/api/v1/servers/a/command", headers=H, json={"text": "leave Steve"})
    time.sleep(0.3)
    assert api.get("/api/v1/servers/a", headers=H).json()["online"] == ["Alex"]
    api.post("/api/v1/servers/a/stop", headers=H)
    wait_state(api, "a", "STOPPED")
    assert api.get("/api/v1/servers/a", headers=H).json()["online"] == []


def test_players_offline_uses_files(api, monkeypatch):
    d = add(api, "a")
    monkeypatch.setattr(players, "lookup_uuid", lambda n: (n, "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"))
    monkeypatch.setattr(
        players, "apply_offline", lambda sd, a, t, r="", lookup=players.lookup_uuid, _orig=players.apply_offline: _orig(sd, a, t, r, lookup)
    )
    r = api.post("/api/v1/servers/a/players", headers=H, json={"action": "whitelist_add", "target": "Steve"})
    assert r.json()["via"] == "file"
    assert json.loads((d / "whitelist.json").read_text())[0]["name"] == "Steve"
    assert api.get("/api/v1/servers/a/players", headers=H).json()["whitelist"][0]["name"] == "Steve"
    assert api.post("/api/v1/servers/a/players", headers=H, json={"action": "kick", "target": "Steve"}).status_code == 400


def test_log_handler_exception_does_not_stop_reading(api, monkeypatch):
    add(api, "a")
    import mcsm.core.manager as mgr

    calls = {"n": 0}
    orig = mgr.parse_presence

    def boom(msg):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("bug!")
        return orig(msg)

    monkeypatch.setattr(mgr, "parse_presence", boom)
    api.post("/api/v1/servers/a/start", headers=H)
    wait_state(api, "a", "RUNNING")  # 1行目で例外が出ても、Done 行まで読めている
    api.post("/api/v1/servers/a/stop", headers=H)
    wait_state(api, "a", "STOPPED")


def test_unused_imports_guard():
    assert asyncio and os
