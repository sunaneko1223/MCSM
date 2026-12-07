"""ステップ⑥-1(設計書 17章): 自動再起動・PCの終了時の停止・ログイン時の自動起動。"""

import asyncio
import json
import sys
from pathlib import Path

from mcsm import autostart
from mcsm.core.command import LaunchConfig
from mcsm.core.events import EventBus, LogLine, StateChanged, Warn
from mcsm.core.logparse import Level
from mcsm.core.manager import ServerManager
from mcsm.core.state import State
from mcsm.services.server_service import ServerService, _launch_from

FAKE = str(Path(__file__).parent / "fake_server.py")


def run(coro):
    return asyncio.run(coro)


def mk(tmp_path, mode, **kw):
    bus = EventBus()
    events = []
    bus.subscribe(events.append)
    kw.setdefault("restart_delay", 0.2)
    m = ServerManager(
        "t",
        tmp_path,
        LaunchConfig(java_path="x"),
        bus,
        cmd_factory=lambda: [sys.executable, FAKE, mode, "0"],
        precheck_fn=lambda: [],
        **kw,
    )
    m.events = events
    return m


def starts(m):
    return sum(1 for e in m.events if isinstance(e, StateChanged) and e.new is State.STARTING)


def says(m):
    return [e.text for e in m.events if isinstance(e, LogLine) and e.level is Level.MCSM]


# ---------------- 自動再起動 ----------------
def test_crash_restarts_up_to_limit_then_gives_up(tmp_path):
    async def go():
        m = mk(tmp_path, "crash_start", restart_max=3)
        await m.start()
        for _ in range(200):
            await asyncio.sleep(0.05)
            if any("自動再起動をやめました" in t for t in says(m)):
                break
        await asyncio.sleep(0.5)
        assert starts(m) == 4  # 最初の1回 + 再起動3回
        assert m.state is State.CRASHED
        assert any(isinstance(e, Warn) and e.code == "auto_restart_gave_up" for e in m.events)
        assert any("(1/3回目)" in t for t in says(m)) and any("(3/3回目)" in t for t in says(m))

    run(go())


def test_old_restarts_fall_out_of_window(tmp_path):
    async def go():
        m = mk(tmp_path, "crash_start", restart_max=1, restart_window=0.1)
        await m.start()
        for _ in range(160):
            if starts(m) >= 3:
                break
            await asyncio.sleep(0.05)
        # 窓(0.1秒)より間隔(0.2秒+起動)が長いので、毎回「1回目」として再起動し続ける
        assert starts(m) >= 3
        m.launch.auto_restart = False  # 片付け
        m._cancel_auto_restart()
        await asyncio.sleep(0.5)

    run(go())


def test_auto_restart_off(tmp_path):
    async def go():
        m = mk(tmp_path, "crash_start")
        m.launch.auto_restart = False
        await m.start()
        assert await m.wait_for_state({State.CRASHED}, 10)
        await asyncio.sleep(0.6)
        assert starts(m) == 1 and not any("再起動します" in t for t in says(m))

    run(go())


def test_normal_stop_and_kill_do_not_restart(tmp_path):
    async def go():
        m = mk(tmp_path, "normal")
        await m.start()
        assert await m.wait_for_state({State.RUNNING}, 10)
        await m.stop()
        assert await m.wait_for_state({State.STOPPED}, 10)
        await m.start()
        assert await m.wait_for_state({State.RUNNING}, 10)
        await m.kill()
        assert await m.wait_for_state({State.STOPPED}, 10)
        await asyncio.sleep(0.6)
        assert starts(m) == 2 and m.state is State.STOPPED

    run(go())


def test_bind_failure_is_not_restarted(tmp_path):
    async def go():
        m = mk(tmp_path, "bindfail")
        await m.start()
        assert await m.wait_for_state({State.CRASHED}, 10)
        await asyncio.sleep(0.6)
        assert starts(m) == 1
        assert any("ポートが使用中のため" in t for t in says(m))

    run(go())


def test_manual_start_during_wait_cancels(tmp_path):
    async def go():
        m = mk(tmp_path, "crash_start", restart_delay=1.0)
        await m.start()
        assert await m.wait_for_state({State.CRASHED}, 10)
        m.launch.auto_restart = False  # 手動で起動したあと、また落ちても再起動しないように
        await m.start()  # 待っている間に手動で起動 → 予定の再起動は取りやめ
        assert await m.wait_for_state({State.CRASHED}, 10)
        await asyncio.sleep(1.5)
        assert starts(m) == 2

    run(go())


# ---------------- PCの終了 ----------------
def _svc(tmp_path, mode):
    svc = ServerService(
        tmp_path / "data" / "servers.json",
        servers_root=tmp_path / "servers",
        cmd_factory=lambda: [sys.executable, FAKE, mode, "0"],
        precheck_fn=lambda: [],
        restart_delay=0.2,
    )
    for n in ("a", "b"):
        d = tmp_path / "servers" / n
        d.mkdir(parents=True)
        svc._register(n, d, LaunchConfig("x"))
    return svc


def test_os_shutdown_stops_running_servers(tmp_path):
    async def go():
        svc = _svc(tmp_path, "normal")
        assert not svc.busy_for_os()
        assert await svc.stop_all_for_os(5) == []  # 何も動いていなければ待たない
        await svc._get("a").start()
        assert await svc._get("a").wait_for_state({State.RUNNING}, 10)
        assert svc.busy_for_os()
        left = await svc.stop_all_for_os(10)
        assert left == [] and svc._get("a").state is State.STOPPED and svc._get("b").state is State.STOPPED
        assert not svc._os_marker.exists()
        assert svc.report_unsafe_os_shutdown() == []

    run(go())


def test_os_shutdown_waits_for_starting_server(tmp_path):
    async def go():
        svc = _svc(tmp_path, "normal")
        m = svc._get("a")
        await m.start()  # まだ起動中のうちにPCの終了が来る
        left = await svc.stop_all_for_os(10)
        assert left == [] and m.state is State.STOPPED

    run(go())


def test_os_shutdown_timeout_is_recorded_and_reported(tmp_path):
    async def go():
        svc = _svc(tmp_path, "ignore_stop")
        m = svc._get("a")
        await m.start()
        assert await m.wait_for_state({State.RUNNING}, 10)
        left = await svc.stop_all_for_os(0.8)
        assert left == ["a"]
        assert json.loads(svc._os_marker.read_text(encoding="utf-8")) == {"servers": ["a"]}
        m._proc.kill()  # 停止処理中は強制終了ボタンを使えない決まりなので、テストでは直接片付ける
        assert await m.wait_for_state({State.STOPPED}, 10)
        # 次にコアが起動したとき
        svc2 = ServerService(tmp_path / "data" / "servers.json", servers_root=tmp_path / "servers")
        if not svc2._managers:
            svc2._register("a", tmp_path / "servers" / "a", LaunchConfig("x"))
        assert svc2.report_unsafe_os_shutdown() == ["a"]
        assert any("安全に止められませんでした" in x for x in svc2._get("a").ring.tail())
        assert not svc2._os_marker.exists()

    run(go())


def test_os_shutdown_suppresses_auto_restart(tmp_path):
    async def go():
        m = mk(tmp_path, "crash_start")
        m.suppress_auto_restart = True  # stop_all_for_os が立てる印
        await m.start()
        assert await m.wait_for_state({State.CRASHED}, 10)
        await asyncio.sleep(0.6)
        assert starts(m) == 1

    run(go())


# ---------------- 起動設定の読み込み ----------------
def test_launch_from_ignores_unknown_and_fills_defaults():
    c = _launch_from({"java_path": "j", "xmx_mb": 4096, "future_option": 1})
    assert c.java_path == "j" and c.xmx_mb == 4096 and c.auto_restart is True and c.priority == "normal"


# ---------------- ログイン時の自動起動 ----------------
class FakeReg(autostart.Registry):
    def __init__(self):
        self.v = None

    def get(self):
        return self.v

    def set(self, value):
        self.v = value

    def delete(self):
        self.v = None


def test_autostart_enable_disable_repair(tmp_path):
    exe = tmp_path / "venv" / "python.exe"
    exe.parent.mkdir()
    exe.write_text("")
    (exe.parent / "pythonw.exe").write_text("")
    reg = FakeReg()
    assert not autostart.is_enabled(reg)
    assert autostart.repair(reg, str(exe)) is False  # 登録していなければ何もしない
    autostart.set_enabled(True, reg, str(exe))
    assert reg.v == f'"{exe.parent / "pythonw.exe"}" -m mcsm.app --tray' and autostart.is_enabled(reg)
    assert autostart.repair(reg, str(exe)) is False
    moved = tmp_path / "new" / "python.exe"
    moved.parent.mkdir()
    moved.write_text("")
    assert autostart.repair(reg, str(moved)) is True and str(moved) in reg.v
    autostart.set_enabled(False, reg)
    assert reg.v is None


# ---------------- コアの終了でイベントの接続が閉じる ----------------
def test_core_shutdown_closes_event_socket(tmp_path):
    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from mcsm.api.local_api import create_app

    svc = ServerService(tmp_path / "data" / "servers.json", servers_root=tmp_path / "servers")
    called = []
    with TestClient(create_app(svc, "tok", on_shutdown=lambda: called.append(1))) as c:
        with c.websocket_connect("/api/v1/events") as ws:
            ws.send_text(json.dumps({"token": "tok"}))
            assert ws.receive_json()["type"] == "hello"
            r = c.post("/api/v1/core/shutdown", headers={"Authorization": "Bearer tok"}, json={"stop_servers": False})
            assert r.status_code == 200
            with pytest.raises(WebSocketDisconnect) as ei:
                ws.receive_json()
            assert ei.value.code == 1001


# ---------------- バックアップの所要時間(設計書 18-4) ----------------
def test_backup_records_duration(tmp_path):
    from mcsm.core import backups

    srv = tmp_path / "srv"
    (srv / "world").mkdir(parents=True)
    (srv / "world" / "level.dat").write_bytes(b"x" * 1000)
    meta = backups.create(srv, tmp_path / "bk")
    assert isinstance(meta["duration_s"], float) and meta["duration_s"] >= 0
    listed = backups.list_backups(tmp_path / "bk")
    assert listed[0]["duration_s"] == meta["duration_s"]
    # 記録のない古いバックアップ
    (tmp_path / "bk" / f"{meta['id']}.json").unlink()
    assert "duration_s" not in backups.list_backups(tmp_path / "bk")[0]


# ---------------- ワールドの新規作成・削除(設計書 19-3) ----------------
def _wsvc(tmp_path):
    svc = ServerService(tmp_path / "data" / "servers.json", servers_root=tmp_path / "servers")
    d = tmp_path / "servers" / "w"
    (d / "world" / "region").mkdir(parents=True)
    (d / "world" / "level.dat").write_bytes(b"L")
    (d / "old" / "region").mkdir(parents=True)
    (d / "old" / "level.dat").write_bytes(b"O")
    (d / "old_nether").mkdir()
    (d / "server.properties").write_text("level-name=world\nlevel-seed=123\n")
    svc._register("w", d, LaunchConfig("x"))
    return svc, d


def test_new_world_sets_level_name_and_seed(tmp_path):
    import pytest

    from mcsm.services.server_service import ServiceError

    svc, d = _wsvc(tmp_path)
    svc.new_world("w", "world2", "")
    txt = (d / "server.properties").read_text()
    assert "level-name=world2" in txt and "level-seed=\n" in txt + "\n"
    svc.new_world("w", "world3", "abc")
    assert "level-seed=abc" in (d / "server.properties").read_text()
    for bad in ("world", "old", "../x", ""):
        with pytest.raises(ServiceError):
            svc.new_world("w", bad, None)


def test_delete_world_rules(tmp_path):
    import pytest

    from mcsm.services.server_service import ServiceError

    svc, d = _wsvc(tmp_path)

    async def go():
        with pytest.raises(ServiceError) as ei:
            await svc.delete_world("w", "world", True)  # 使用中は消せない
        assert ei.value.code == "in_use"
        with pytest.raises(ServiceError):
            await svc.delete_world("w", "none", True)
        r = await svc.delete_world("w", "old", True)
        assert r == {"trashed": False}
        assert not (d / "old").exists() and not (d / "old_nether").exists() and (d / "world").exists()

    run(go())


def test_world_new_delete_api(tmp_path):
    from fastapi.testclient import TestClient

    from mcsm.api.local_api import create_app

    svc, d = _wsvc(tmp_path)
    H = {"Authorization": "Bearer tok"}
    with TestClient(create_app(svc, "tok")) as c:
        assert c.post("/api/v1/servers/w/worlds/new", headers=H, json={"world": "w2", "seed": "9"}).status_code == 200
        assert c.post("/api/v1/servers/w/worlds/delete", headers=H, json={"world": "old", "permanent": True}).status_code == 200
        r = c.post("/api/v1/servers/w/worlds/delete", headers=H, json={"world": "w2"})
        assert r.status_code >= 400  # まだフォルダがない(次の起動で作られる)
