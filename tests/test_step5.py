"""ステップ⑤(設計書 16章): 優先度・MCSMのメッセージ・前回のログ・PC全体の値。"""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.core import command
from mcsm.core.command import LaunchConfig, priority_flag, priority_label
from mcsm.core.events import LogLine
from mcsm.core.logparse import Level, parse_line
from mcsm.core.state import State
from mcsm.services.server_service import ServerService, ServiceError, _read_log_tail

FAKE = str(Path(__file__).parent / "fake_server.py")
H = {"Authorization": "Bearer tok"}


def run(coro):
    return asyncio.run(coro)


# ---------------- 優先度 ----------------
def test_priority_flag_off_windows_is_zero():
    assert priority_flag("high") == 0 or command.os.name == "nt"


def test_priority_flag_on_windows(monkeypatch):
    monkeypatch.setattr(command.os, "name", "nt")
    monkeypatch.setattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0x8000, raising=False)
    monkeypatch.setattr(subprocess, "HIGH_PRIORITY_CLASS", 0x80, raising=False)
    assert priority_flag("normal") == 0
    assert priority_flag("above_normal") == 0x8000
    assert priority_flag("high") == 0x80
    assert priority_flag("realtime") == 0  # リアルタイムは使わない
    assert priority_flag("???") == 0


def test_priority_labels():
    assert [priority_label(p) for p in ("normal", "above_normal", "high", "x")] == ["通常", "通常以上", "高", "通常"]


def test_launchconfig_old_registry_defaults_to_normal():
    cfg = LaunchConfig(**{"java_path": "j", "jar_name": "server.jar", "xms_mb": 1024, "xmx_mb": 2048, "jvm_args": []})
    assert cfg.priority == "normal"


@pytest.fixture
def api(tmp_path):
    svc = ServerService(
        tmp_path / "data" / "servers.json",
        servers_root=tmp_path / "servers",
        cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"],
        precheck_fn=lambda: [],
    )
    with TestClient(create_app(svc, "tok")) as c:
        c.svc, c.tmp = svc, tmp_path
        yield c


def _add(api, name="s"):
    d = api.tmp / "servers" / name
    d.mkdir(parents=True)
    r = api.post("/api/v1/servers", headers=H, json={"name": name, "dir": str(d), "java_path": sys.executable})
    assert r.status_code < 300, r.text
    return d


def test_save_launch_priority_and_persist(api):
    _add(api)
    r = api.post("/api/v1/servers/s/launch", headers=H, json={"xms_mb": 1024, "xmx_mb": 2048, "priority": "above_normal"})
    assert r.status_code < 300, r.text
    assert api.svc._get("s").launch.priority == "above_normal"
    # 登録ファイルに残り、読み直しても同じ
    svc2 = ServerService(api.tmp / "data" / "servers.json", servers_root=api.tmp / "servers")
    assert svc2._get("s").launch.priority == "above_normal"
    assert api.get("/api/v1/servers/s/settings", headers=H).json()["launch"]["priority"] == "above_normal"


def test_save_launch_rejects_realtime(api):
    _add(api)
    with pytest.raises(ServiceError):
        api.svc.save_launch("s", {"priority": "realtime"})
    assert api.svc._get("s").launch.priority == "normal"


# ---------------- MCSMのメッセージ ----------------
def test_mcsm_line_is_not_server_log():
    p = parse_line("[MCSM] Done (1.0s)! For help, type help")
    assert p.level is Level.MCSM and not p.is_done and not p.is_stopping


def test_manager_says_start_and_stop(make_manager):
    async def go():
        m = make_manager("normal")
        m.launch.priority = "high"
        await m.start()
        assert await m.wait_for_state({State.RUNNING}, 10)
        await m.stop()
        assert await m.wait_for_state({State.STOPPED}, 10)
        mcsm = [e.text for e in m.events if isinstance(e, LogLine) and e.level is Level.MCSM]
        assert mcsm[0].startswith("[MCSM] Javaを起動しています") and "優先度: 高" in mcsm[0]
        assert any("停止コマンド" in t for t in mcsm)
        assert mcsm[-1] == "[MCSM] サーバーが停止しました(終了コード 0)"
        # 起動完了の判定はサーバーのログだけで行われている
        assert m.stopped_at is not None

    run(go())


def test_manager_says_crash(make_manager):
    async def go():
        m = make_manager("crash_start")
        await m.start()
        assert await m.wait_for_state({State.CRASHED}, 10)
        mcsm = [e.text for e in m.events if isinstance(e, LogLine) and e.level is Level.MCSM]
        assert any("予期せず終了" in t for t in mcsm)

    run(go())


# ---------------- 前回のログ ----------------
def test_console_running_is_not_previous(api):
    _add(api)
    api.post("/api/v1/servers/s/start", headers=H)
    m = api.svc._get("s")
    for _ in range(200):
        if m.state is State.RUNNING:
            break
        asyncio.run(asyncio.sleep(0.05))
    d = api.get("/api/v1/servers/s/console", headers=H).json()
    assert d["previous"] is False and any("Done" in x for x in d["lines"])
    api.post("/api/v1/servers/s/stop", headers=H)
    for _ in range(200):
        if m.state is State.STOPPED:
            break
        asyncio.run(asyncio.sleep(0.05))
    d = api.get("/api/v1/servers/s/console", headers=H).json()
    assert d["previous"] is True and d["from_file"] is False and d["stopped_at"]


def test_console_reads_latest_log_after_core_restart(api):
    d = _add(api)
    (d / "logs").mkdir()
    (d / "logs" / "latest.log").write_bytes("[12:00:00] [Server thread/INFO]: こんにちは\r\n\x1b[31mred\x1b[0m\n".encode())
    r = api.get("/api/v1/servers/s/console", headers=H).json()
    assert r["lines"] == ["[12:00:00] [Server thread/INFO]: こんにちは", "red"]
    assert r["previous"] is True and r["from_file"] is True and r["stopped_at"]


def test_console_no_log_file(api):
    _add(api)
    r = api.get("/api/v1/servers/s/console", headers=H).json()
    assert r == {"lines": [], "previous": False, "from_file": False, "stopped_at": None}


def test_read_log_tail_big_file(tmp_path):
    p = tmp_path / "latest.log"
    p.write_bytes(b"".join(f"line {i}\n".encode() for i in range(100000)))
    lines, mtime = _read_log_tail(p, 500, max_bytes=4096)
    assert lines[-1] == "line 99999" and len(lines) <= 500 and mtime
    assert all(x.startswith("line ") for x in lines)  # 欠けた最初の行は入らない
    lines, _ = _read_log_tail(p, 3)
    assert lines == ["line 99997", "line 99998", "line 99999"]
    assert _read_log_tail(tmp_path / "none.log", 5) == ([], None)


def test_read_log_tail_shift_jis(tmp_path):
    p = tmp_path / "latest.log"
    p.write_bytes("日本語のログ\n".encode("cp932"))
    assert _read_log_tail(p, 5)[0] == ["日本語のログ"]


# ---------------- PC全体の値 ----------------
def test_system_usage(api):
    a = api.get("/api/v1/system", headers=H).json()
    b = api.get("/api/v1/system", headers=H).json()
    for v in (a, b):
        assert set(v) == {"cpu", "mem_used_mb", "mem_total_mb"}
        assert 0 <= v["cpu"] <= 100 and 0 < v["mem_used_mb"] <= v["mem_total_mb"]
    assert api.get("/api/v1/system").status_code == 401
