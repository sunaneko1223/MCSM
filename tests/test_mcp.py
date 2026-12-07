"""AI連携(ローカルMCP)の試験。"""

import io
import json
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mcsm import mcp_clients as mc
from mcsm.api.local_api import create_app
from mcsm.core.ai import AiStore
from mcsm.mcp_server import TOOLS, Server, ToolError
from mcsm.services.server_service import ServerService

FAKE = str(Path(__file__).parent / "fake_server.py")


class TCore:
    """MCPサーバーからコアへの呼び出しを TestClient に流す。"""

    def __init__(self, c: TestClient) -> None:
        self.c = c

    def call(self, method, path, body=None, timeout=60.0):
        r = self.c.request(method, "/api/v1" + path, json=body, headers={"Authorization": "Bearer tok"})
        if r.status_code >= 400:
            d = r.json()
            raise ToolError(str(d.get("message") or d.get("detail")))
        return r.json()


@pytest.fixture
def env(tmp_path):
    svc = ServerService(tmp_path / "servers.json", cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"], precheck_fn=lambda: [])
    d = tmp_path / "鯖"
    d.mkdir()
    from mcsm.core.command import LaunchConfig

    svc.add_server("鯖", d, LaunchConfig(java_path=sys.executable))
    app = create_app(svc, "tok")
    with TestClient(app) as c:
        yield c, Server("claude-desktop", core=TCore(c)), tmp_path


def rpc(s: Server, method: str, params: dict | None = None, mid: int = 1) -> dict:
    return s.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def call(s: Server, name: str, args: dict | None = None) -> dict:
    return rpc(s, "tools/call", {"name": name, "arguments": args or {}})["result"]


def test_initialize_and_list(env):
    _c, s, _ = env
    r = rpc(s, "initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "x"}})["result"]
    assert r["protocolVersion"] == "2025-06-18" and r["serverInfo"]["name"] == "mcsm"
    assert rpc(s, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-11-25"
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in rpc(s, "tools/list")["result"]["tools"]]
    assert "list_servers" in names and "delete_server" in names and len(names) == len(TOOLS)
    assert rpc(s, "nope")["error"]["code"] == -32601


def test_disabled_and_permissions_and_log(env):
    c, s, _ = env
    r = call(s, "list_servers")
    assert r["isError"] and "オフ" in r["content"][0]["text"]
    c.post("/api/v1/ai/config", json={"enabled": True}, headers={"Authorization": "Bearer tok"})
    r = call(s, "list_servers")
    assert not r["isError"] and "鯖" in r["content"][0]["text"]
    r = call(s, "set_server_properties", {"server": "鯖", "changes": {"difficulty": "hard"}})
    assert r["isError"] and "許可されていません" in r["content"][0]["text"]  # 設定を変える は最初オフ
    r = call(s, "send_command", {"server": "鯖"})
    assert r["isError"] and "command" in r["content"][0]["text"]
    items = c.get("/api/v1/ai/activity", headers={"Authorization": "Bearer tok"}).json()["items"]
    assert [i["tool"] for i in items] == ["send_command", "set_server_properties", "list_servers", "list_servers"]
    assert items[0]["client"] == "Claude Desktop" and items[2]["ok"] and not items[3]["ok"]
    assert items[1]["server"] == "鯖" and "difficulty" in items[1]["detail"]


def test_settings_change_when_allowed(env):
    c, s, tmp = env
    c.post("/api/v1/ai/config", json={"enabled": True, "perms": {"settings": True}}, headers={"Authorization": "Bearer tok"})
    r = call(s, "set_server_properties", {"server": "鯖", "changes": {"difficulty": "hard"}})
    assert not r["isError"], r
    assert "difficulty=hard" in (tmp / "鯖" / "server.properties").read_text(encoding="utf-8")


def test_danger_needs_gui(env):
    c, s, _ = env
    c.post("/api/v1/ai/config", json={"enabled": True, "perms": {"danger": True}}, headers={"Authorization": "Bearer tok"})
    r = call(s, "delete_server", {"server": "鯖"})
    assert r["isError"] and "画面が開いていない" in r["content"][0]["text"]
    assert c.get("/api/v1/servers", headers={"Authorization": "Bearer tok"}).json()[0]["name"] == "鯖"
    assert c.post("/api/v1/ai/confirm/xxx", json={"approved": True}, headers={"Authorization": "Bearer tok"}).status_code == 404


def _ok(r: dict) -> str:
    assert not r["isError"], r["content"][0]["text"]
    return r["content"][0]["text"]


def test_new_tools(env, monkeypatch):
    """追加した操作: 見る・プレイヤー・ワールド・スケジュール。新しい許可は最初オフ。"""
    from mcsm.core import players

    monkeypatch.setattr(players, "PROFILE_API", "http://127.0.0.1:9/none")  # 名前の確認だけ置き換える
    real = players.apply_offline
    monkeypatch.setattr(players, "apply_offline", lambda d, a, n, r="": real(d, a, n, r, lookup=lambda x: (x, "0" * 32)))
    c, s, tmp = env
    H = {"Authorization": "Bearer tok"}
    c.post("/api/v1/ai/config", json={"enabled": True}, headers=H)
    assert "記録はありません" in _ok(call(s, "get_monitor", {"server": "鯖", "range": "10m"}))
    assert '"port": 25565' in _ok(call(s, "get_ports", {"server": "鯖"}))
    assert "入っていません" in _ok(call(s, "list_plugins", {"server": "鯖"}))
    _ok(call(s, "list_worlds", {"server": "鯖"}))
    assert "ありません" in _ok(call(s, "list_schedules", {"server": "鯖"}))
    _ok(call(s, "list_java"))
    for name, args in (
        ("manage_player", {"server": "鯖", "action": "whitelist_add", "player": "Steve"}),
        ("switch_world", {"server": "鯖", "world": "w2"}),
        ("add_schedule", {"server": "鯖", "action": "restart", "time": "04:00"}),
        ("create_server", {"name": "x", "server_type": "paper", "version": "1.21.11"}),
        ("set_plugin_enabled", {"server": "鯖", "file": "a.jar", "enabled": False}),
    ):
        r = call(s, name, args)
        assert r["isError"] and "許可されていません" in r["content"][0]["text"], name
    perms = {"players": True, "worlds": True, "schedule": True, "create": True, "danger": True}
    c.post("/api/v1/ai/config", json={"perms": perms}, headers=H)
    assert "ファイルに書いて" in _ok(call(s, "manage_player", {"server": "鯖", "action": "whitelist_add", "player": "Steve"}))
    assert '"Steve"' in (tmp / "鯖" / "whitelist.json").read_text(encoding="utf-8")
    r = call(s, "manage_player", {"server": "鯖", "action": "fly", "player": "Steve"})
    assert r["isError"]
    _ok(call(s, "new_world", {"server": "鯖", "world": "新世界", "seed": "42"}))
    assert "level-name=" in (tmp / "鯖" / "server.properties").read_text(encoding="utf-8")
    assert "新世界" in json.dumps(c.get("/api/v1/servers/鯖/worlds", headers=H).json(), ensure_ascii=False)
    _ok(call(s, "add_schedule", {"server": "鯖", "action": "command", "time": "21:30", "days": "sat,sun", "command": "say hi"}))
    tasks = c.get("/api/v1/servers/鯖/schedules", headers=H).json()["tasks"]
    assert tasks[0]["days"] == [5, 6] and tasks[0]["command"] == "say hi"
    _ok(call(s, "set_schedule_enabled", {"server": "鯖", "id": tasks[0]["id"], "enabled": False}))
    assert not c.get("/api/v1/servers/鯖/schedules", headers=H).json()["tasks"][0]["enabled"]
    assert call(s, "add_schedule", {"server": "鯖", "action": "restart", "time": "04:00", "days": "someday"})["isError"]
    # 消す操作・作成は MCSM の画面で確認する(画面がないので実行しない)
    r = call(s, "delete_schedule", {"server": "鯖", "id": tasks[0]["id"]})
    assert r["isError"] and "画面が開いていない" in r["content"][0]["text"]
    assert len(c.get("/api/v1/servers/鯖/schedules", headers=H).json()["tasks"]) == 1
    r = call(s, "create_server", {"name": "新", "server_type": "pocketmine", "version": "5.44.3"})
    assert r["isError"] and "画面が開いていない" in r["content"][0]["text"]
    assert [x["name"] for x in c.get("/api/v1/servers", headers=H).json()] == ["鯖"]


def test_serve_stdio(env):
    _c, s, _ = env
    inp = io.BytesIO(
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n'
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        b"not json\n"
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
    )
    out = io.BytesIO()
    s.serve(inp, out)
    replies = [json.loads(x) for x in out.getvalue().decode().splitlines()]
    assert [r.get("id") for r in replies] == [1, None, 2]
    assert replies[1]["error"]["code"] == -32700


def test_ai_store_defaults(tmp_path):
    st = AiStore(tmp_path / "ai")
    cfg = st.get_config()
    assert cfg["enabled"] is False
    assert cfg["perms"] == {
        "read": True,
        "power": True,
        "command": True,
        "settings": False,
        "backup": True,
        "players": False,
        "addons": False,
        "worlds": False,
        "schedule": False,
        "create": False,
        "danger": False,
    }
    st.set_config(perms={"danger": True, "bogus": True})
    assert st.get_config()["perms"]["danger"] is True and "bogus" not in st.get_config()["perms"]


# ================= AIアプリの設定ファイル =================
@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MCSM_FAKE_HOME", str(tmp_path))
    return tmp_path


def test_claude_desktop_keeps_others(home):
    p = mc.claude_desktop_path()
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}), encoding="utf-8")
    assert not mc.is_added("claude-desktop")
    mc.add("claude-desktop")
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["theme"] == "dark" and "other" in d["mcpServers"]
    assert d["mcpServers"]["mcsm"]["args"][-2:] == ["--client", "claude-desktop"]
    assert (p.parent / "claude_desktop_config.json.bak").exists() and mc.is_added("claude-desktop")
    mc.remove("claude-desktop")
    d = json.loads(p.read_text(encoding="utf-8"))
    assert "mcsm" not in d["mcpServers"] and "other" in d["mcpServers"]


def test_claude_desktop_new_file_and_broken(home):
    mc.add("claude-desktop", backup=False)
    assert mc.is_added("claude-desktop")
    mc.claude_desktop_path().write_text("{broken", encoding="utf-8")
    with pytest.raises(mc.ClientError):
        mc.add("claude-desktop")


def test_claude_code_file(home):
    p = mc.claude_code_path()
    p.write_text(json.dumps({"numStartups": 3}), encoding="utf-8")
    mc.add("claude-code")
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["numStartups"] == 3 and d["mcpServers"]["mcsm"]["type"] == "stdio"
    mc.remove("claude-code")
    assert not mc.is_added("claude-code")


def test_codex_toml(home):
    p = mc.codex_path()
    p.parent.mkdir(parents=True)
    p.write_text('model = "x"\n\n[mcp_servers.other]\ncommand = "npx"\n\n[profiles.a]\nmodel = "y"\n', encoding="utf-8")
    mc.add("codex")
    d = tomllib.loads(p.read_text(encoding="utf-8"))
    assert d["mcp_servers"]["mcsm"]["args"][-1] == "codex" and d["mcp_servers"]["other"]["command"] == "npx"
    assert d["profiles"]["a"]["model"] == "y" and (p.parent / "config.toml.bak").exists()
    mc.add("codex")  # 2回目は置き換え(重ならない)
    assert p.read_text(encoding="utf-8").count("[mcp_servers.mcsm]") == 1
    mc.remove("codex")
    d = tomllib.loads(p.read_text(encoding="utf-8"))
    assert "mcsm" not in d["mcp_servers"] and d["model"] == "x" and d["profiles"]["a"]["model"] == "y"
    assert not mc.is_added("codex")


def test_codex_middle_block_and_windows_path(home, monkeypatch):
    p = mc.codex_path()
    p.parent.mkdir(parents=True)
    p.write_text("[mcp_servers.mcsm]\ncommand = 'old'\n\n[mcp_servers.mcsm.env]\nA = '1'\n\n[x]\ny = 1\n", encoding="utf-8")
    monkeypatch.setattr(mc.sys, "executable", r"C:\MCSM\mcsm\.venv\Scripts\pythonw.exe")
    mc.add("codex")
    text = p.read_text(encoding="utf-8")
    d = tomllib.loads(text)
    assert d["mcp_servers"]["mcsm"]["command"].endswith("pythonw.exe") and "env" not in d["mcp_servers"]["mcsm"]
    assert d["x"]["y"] == 1


def test_claude_desktop_msix(home):
    msix = home / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    msix.mkdir(parents=True)
    (msix / "claude_desktop_config.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8")
    assert mc.config_path("claude-desktop") == msix / "claude_desktop_config.json"
    mc.add("claude-desktop")
    for p in (msix / "claude_desktop_config.json", mc.claude_desktop_path()):
        d = json.loads(p.read_text(encoding="utf-8"))
        assert "mcsm" in d["mcpServers"]
    assert "other" in json.loads((msix / "claude_desktop_config.json").read_text(encoding="utf-8"))["mcpServers"]
    assert mc.is_added("claude-desktop")
    mc.remove("claude-desktop")
    for p in (msix / "claude_desktop_config.json", mc.claude_desktop_path()):
        assert "mcsm" not in json.loads(p.read_text(encoding="utf-8"))["mcpServers"]


def test_make_mcpb(tmp_path):
    import zipfile

    p = mc.make_mcpb(tmp_path / "out" / "MCSM.mcpb")
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        m = json.loads(z.read("manifest.json"))
    assert {"manifest.json", "server/main.py", "icon.png"} <= names
    assert m["manifest_version"] == "0.3" and m["name"] == "mcsm" and m["author"]["name"]
    cfg = m["server"]["mcp_config"]
    assert cfg["args"] == ["-m", "mcsm.mcp_server", "--client", "claude-desktop"] and Path(cfg["command"]).exists()
    assert any(t["name"] == "list_servers" for t in m["tools"])
