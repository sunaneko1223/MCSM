import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.core.instance import AlreadyRunning, SingleInstance
from mcsm.services.server_service import ServerService

FAKE = str(Path(__file__).parent / "fake_server.py")
H = {"Authorization": "Bearer tok"}


@pytest.fixture
def client(tmp_path):
    svc = ServerService(
        tmp_path / "servers.json",
        cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"],
        precheck_fn=lambda: [],
    )
    app = create_app(svc, "tok")
    with TestClient(app) as c:
        c.svc = svc
        c.tmp = tmp_path
        yield c


def add(c, name="s1", sub="s1"):
    d = c.tmp / sub
    d.mkdir(exist_ok=True)
    return c.post("/api/v1/servers", headers=H, json={"name": name, "dir": str(d)})


def test_auth_required(client):
    assert client.get("/api/v1/servers").status_code == 401
    assert client.get("/api/v1/servers", headers={"Authorization": "Bearer x"}).status_code == 401
    assert client.get("/api/v1/servers", headers=H).status_code == 200


def test_add_duplicate_dir_and_name(client):
    assert add(client).status_code == 200
    assert add(client, "s1", "other").json()["error"] == "dup_name"
    assert add(client, "s2", "s1").json()["error"] == "dup_dir"
    assert add(client, " ", "x").json()["error"] == "bad_name"


def test_not_found(client):
    r = client.post("/api/v1/servers/zzz/start", headers=H)
    assert r.status_code == 404


def test_not_allowed_is_409_and_kill_needs_confirm(client):
    add(client)
    assert client.post("/api/v1/servers/s1/stop", headers=H).status_code == 409
    assert client.post("/api/v1/servers/s1/command", headers=H, json={"text": "x"}).status_code == 409
    assert client.post("/api/v1/servers/s1/kill", headers=H, json={"confirm": True}).status_code == 409
    d = client.get("/api/v1/servers/s1", headers=H).json()
    assert d["state"] == "STOPPED" and d["allowed_actions"] == ["start"]


def test_full_cycle_over_api(client):
    import time

    add(client)
    assert client.post("/api/v1/servers/s1/start", headers=H).status_code == 200
    for _ in range(100):
        if client.get("/api/v1/servers/s1", headers=H).json()["state"] == "RUNNING":
            break
        time.sleep(0.1)
    d = client.get("/api/v1/servers/s1", headers=H).json()
    assert d["state"] == "RUNNING" and "kill" in d["allowed_actions"]
    # 確認なしの強制終了は拒否
    r = client.post("/api/v1/servers/s1/kill", headers=H, json={})
    assert r.status_code == 400 and r.json()["error"] == "confirm_required"
    assert any("Done" in x for x in client.get("/api/v1/servers/s1/console", headers=H).json()["lines"])
    # コア終了は、稼働中なら明示が必要
    assert client.post("/api/v1/core/shutdown", headers=H, json={}).status_code == 409
    client.post("/api/v1/servers/s1/stop", headers=H)
    for _ in range(100):
        if client.get("/api/v1/servers/s1", headers=H).json()["state"] == "STOPPED":
            break
        time.sleep(0.1)
    assert client.get("/api/v1/servers/s1", headers=H).json()["state"] == "STOPPED"


def test_websocket_events(client):
    add(client)
    with client.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": "tok"})
        assert ws.receive_json()["type"] == "hello"
        client.post("/api/v1/servers/s1/start", headers=H)
        seen = set()
        for _ in range(50):
            m = ws.receive_json()
            seen.add(m["type"])
            if m["type"] == "state" and m["new"] == "RUNNING":
                break
        assert {"state", "log"} <= seen
        client.post("/api/v1/servers/s1/stop", headers=H)


def test_websocket_bad_token(client):
    from starlette.websockets import WebSocketDisconnect

    with client.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": "bad"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_registry_persisted_and_broken_file(tmp_path):
    reg = tmp_path / "servers.json"
    a = ServerService(reg)
    d = tmp_path / "x"
    d.mkdir()
    from mcsm.core.command import LaunchConfig

    a.add_server("x", d, LaunchConfig("java"))
    assert [s["name"] for s in ServerService(reg).list_servers()] == ["x"]
    reg.write_text("{broken")
    assert ServerService(reg).list_servers() == []  # 壊れていても起動できる
    assert reg.with_suffix(".broken").exists()


def test_single_instance(tmp_path):
    a = SingleInstance(tmp_path / "l")
    a.acquire()
    b = SingleInstance(tmp_path / "l")
    with pytest.raises(AlreadyRunning):
        b.acquire()
    a.release()
    b.acquire()
    b.release()


def test_remove_server(client):
    import time

    add(client)
    assert client.delete("/api/v1/servers/s1", headers=H).status_code == 200
    assert client.get("/api/v1/servers", headers=H).json() == []
    assert client.delete("/api/v1/servers/s1", headers=H).status_code == 404
    assert (client.tmp / "s1").exists()  # フォルダは消さない
    # 再登録できる。動いている間は解除できない
    add(client)
    client.post("/api/v1/servers/s1/start", headers=H)
    for _ in range(100):
        if client.get("/api/v1/servers/s1", headers=H).json()["state"] == "RUNNING":
            break
        time.sleep(0.1)
    r = client.delete("/api/v1/servers/s1", headers=H)
    assert r.status_code == 400 and r.json()["error"] == "busy"
    client.post("/api/v1/servers/s1/stop", headers=H)
    for _ in range(100):
        if client.get("/api/v1/servers/s1", headers=H).json()["state"] == "STOPPED":
            break
        time.sleep(0.1)
    assert client.delete("/api/v1/servers/s1", headers=H).status_code == 200
    # 解除は永続化される
    from mcsm.services.server_service import ServerService

    assert ServerService(client.tmp / "servers.json").list_servers() == []
