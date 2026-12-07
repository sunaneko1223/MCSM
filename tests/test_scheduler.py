"""スケジュール・自動バックアップの試験(時計を差し替えて動かす)。"""

import asyncio
from datetime import datetime, timedelta

import pytest

from mcsm.core import scheduler as sc
from mcsm.core.scheduler import ScheduleError, Scheduler, ScheduleStore


class FakeService:
    def __init__(self) -> None:
        self.state = "RUNNING"
        self.online: list[str] = []
        self.calls: list[tuple] = []
        self.lines: list[str] = []

    def server_names(self):
        return ["鯖"]

    def state_of(self, _n):
        return self.state

    def online_of(self, _n):
        return list(self.online)

    def say(self, _n, text):
        self.lines.append(text)

    def schedules_changed(self, _n):
        pass

    async def start(self, n):
        self.calls.append(("start", n))
        self.state = "RUNNING"
        return []

    async def stop(self, n):
        self.calls.append(("stop", n))

    async def restart(self, n):
        self.calls.append(("restart", n))

    async def send_command(self, n, text):
        self.calls.append(("cmd", text))

    async def auto_backup(self, n, keep, max_days):
        self.calls.append(("backup", keep, max_days))


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path):
    svc = FakeService()
    store = ScheduleStore(tmp_path / "schedules.json")
    clock = Clock(datetime(2026, 12, 7, 4, 50))  # 月曜 04:50
    return svc, store, clock, Scheduler(svc, store, clock)


def run(coro):
    return asyncio.run(coro)


def test_clean_task_rules():
    t = sc.clean_task({"kind": "restart", "time": "5:0", "days": [0, 6, 6], "notify_min": 5, "only_empty": 1, "command": "x"})
    assert t["time"] == "05:00" and t["days"] == [0, 6] and t["notify_min"] == 5 and t["only_empty"] is True and t["command"] == ""
    s = sc.clean_task({"kind": "start", "time": "17:00", "days": [1], "notify_min": 5, "only_empty": True})
    assert s["notify_min"] == 0 and s["only_empty"] is False  # 起動には通知・プレイヤー条件はない
    c = sc.clean_task({"kind": "command", "time": "19:30", "days": [5, 6], "command": "/say hi"})
    assert c["command"] == "say hi"
    for bad in (
        {"kind": "x", "time": "05:00", "days": [0]},
        {"kind": "start", "time": "25:00", "days": [0]},
        {"kind": "start", "time": "05:00", "days": []},
        {"kind": "command", "time": "05:00", "days": [0], "command": ""},
        {"kind": "command", "time": "05:00", "days": [0], "command": "a\nb"},
        {"kind": "stop", "time": "05:00", "days": [0], "notify_min": 7},
    ):
        with pytest.raises(ScheduleError):
            sc.clean_task(bad)


def test_next_run_and_text():
    now = datetime(2026, 12, 7, 4, 50)  # 月曜
    assert sc.next_run("05:00", [0], now) == datetime(2026, 12, 7, 5, 0)
    assert sc.next_run("04:00", [0], now) == datetime(2026, 12, 14, 4, 0)
    assert sc.next_run("19:30", [5, 6], now) == datetime(2026, 12, 12, 19, 30)
    assert sc.days_text(list(range(7))) == "毎日" and sc.days_text([0, 1, 2, 3, 4]) == "月〜金" and sc.days_text([5, 6]) == "土・日"
    assert sc.warn_offsets(5) == [300, 60, 10] and sc.warn_offsets(1) == [60, 10] and sc.warn_offsets(0) == []
    assert sc.warn_text("restart", 300) == "say [MCSM] あと5分でサーバーを再起動します"
    assert sc.warn_text("stop", 10) == "say [MCSM] あと10秒でサーバーを停止します"


def test_store_crud_rename_remove(env):
    _svc, store, _c, _s = env
    t = store.add_task("鯖", {"kind": "start", "time": "17:00", "days": [0]})
    assert store.get("鯖")["tasks"][0]["id"] == t["id"]
    store.set_result("鯖", t["id"], True, "起動しました")
    u = store.update_task("鯖", t["id"], {"kind": "start", "time": "18:00", "days": [1], "enabled": False})
    assert u["time"] == "18:00" and u["last_result"] == "起動しました" and not u["enabled"]
    store.rename("鯖", "新")
    assert store.get("新")["tasks"][0]["time"] == "18:00" and store.get("鯖")["tasks"] == []
    store.remove("新")
    assert "新" not in ScheduleStore(store.path).names()
    with pytest.raises(ScheduleError):
        store.delete_task("鯖", "nope")


def test_restart_with_notify(env):
    svc, store, clock, s = env
    store.add_task("鯖", {"kind": "restart", "time": "05:00", "days": list(range(7)), "notify_min": 5})

    async def go():
        clock.t = datetime(2026, 12, 7, 4, 54)
        assert s.tick() == []  # 6分前: まだ
        clock.t = datetime(2026, 12, 7, 4, 55)
        tasks = s.tick()  # 5分前: 通知が始まる
        assert len(tasks) == 1
        assert s.tick() == []  # 同じ分にもう一度見ても2回動かない

        # 時計を進めながら待つ
        async def advance():
            for _ in range(400):
                await asyncio.sleep(0)
                clock.t += timedelta(seconds=1)

        orig_sleep = asyncio.sleep

        async def fast_sleep(sec):
            clock.t += timedelta(seconds=sec)
            await orig_sleep(0)

        sc.asyncio.sleep = fast_sleep
        try:
            await tasks[0]
        finally:
            sc.asyncio.sleep = orig_sleep

    run(go())
    cmds = [c[1] for c in svc.calls if c[0] == "cmd"]
    assert cmds == [
        "say [MCSM] あと5分でサーバーを再起動します",
        "say [MCSM] あと1分でサーバーを再起動します",
        "say [MCSM] あと10秒でサーバーを再起動します",
    ]
    assert svc.calls[-1] == ("restart", "鯖")
    t = store.get("鯖")["tasks"][0]
    assert t["last_ok"] is True and t["last_result"] == "再起動しました"


def test_only_empty_skips_and_waits_until_time(env):
    svc, store, clock, s = env
    store.add_task("鯖", {"kind": "stop", "time": "05:00", "days": [0], "notify_min": 5, "only_empty": True})
    svc.online = ["Steve"]

    async def go():
        clock.t = datetime(2026, 12, 7, 4, 55)
        [task] = s.tick()
        orig = asyncio.sleep

        async def fast(sec):
            clock.t += timedelta(seconds=sec)
            await orig(0)

        sc.asyncio.sleep = fast
        try:
            return await task, clock.t
        finally:
            sc.asyncio.sleep = orig

    (ok, text), _ = run(go())
    assert not ok and "プレイヤーがいた" in text and svc.calls == []


def test_only_empty_runs_at_time_without_warnings(env):
    svc, store, clock, s = env
    store.add_task("鯖", {"kind": "stop", "time": "05:00", "days": [0], "notify_min": 5, "only_empty": True})

    async def go():
        clock.t = datetime(2026, 12, 7, 4, 55)
        [task] = s.tick()
        orig = asyncio.sleep

        async def fast(sec):
            clock.t += timedelta(seconds=sec)
            await orig(0)

        sc.asyncio.sleep = fast
        try:
            await task
            return clock.t
        finally:
            sc.asyncio.sleep = orig

    t = run(go())
    assert svc.calls == [("stop", "鯖")] and t >= datetime(2026, 12, 7, 5, 0)  # 時間ちょうどまで待ってから止める


def test_start_command_and_state_checks(env):
    svc, store, clock, s = env
    store.add_task("鯖", {"kind": "start", "time": "05:00", "days": [0]})
    store.add_task("鯖", {"kind": "command", "time": "05:00", "days": [0], "command": "say おはよう"})

    async def go():
        clock.t = datetime(2026, 12, 7, 5, 0)
        return await asyncio.gather(*s.tick())

    svc.state = "STOPPED"
    res = run(go())
    assert res[0] == (True, "起動しました")
    assert svc.calls[0] == ("start", "鯖")
    # コマンドは起動と同じ分。起動したあとなら送られる / 止まっていれば送らない
    assert ("cmd", "say おはよう") in svc.calls or "動いていなかった" in res[1][1]
    assert any("スケジュール(起動): 起動しました" in ln for ln in svc.lines)


def test_skip_after_sleep(env):
    svc, store, clock, s = env
    store.add_task("鯖", {"kind": "command", "time": "05:00", "days": [0], "command": "say x"})

    async def go():
        clock.t = datetime(2026, 12, 7, 4, 59)
        s.tick()
        clock.t = datetime(2026, 12, 7, 6, 0)  # スリープ明け: 05:00 は過ぎている
        return s.tick()

    assert run(go()) == [] and svc.calls == []


def test_catches_short_gap(env):
    svc, store, clock, s = env
    store.add_task("鯖", {"kind": "command", "time": "05:00", "days": [0], "command": "say x"})

    async def go():
        clock.t = datetime(2026, 12, 7, 4, 59)
        s.tick()
        clock.t = datetime(2026, 12, 7, 5, 1)  # 少し遅れても 05:00 は拾う
        return await asyncio.gather(*s.tick())

    assert run(go()) == [(True, "コマンドを送りました: /say x")]


def test_auto_backup_interval_and_skip_stopped(env):
    svc, store, clock, s = env
    clock.t = datetime(2026, 12, 7, 0, 0)
    sc_time = sc._time.time
    sc._time.time = lambda: clock.t.timestamp()
    try:
        store.set_backup("鯖", {"enabled": True, "mode": "interval", "hours": 6, "keep": 3})
    finally:
        sc._time.time = sc_time
    assert sc.next_backup(store.get("鯖")["backup"], clock.t) == datetime(2026, 12, 7, 6, 0)

    async def go():
        clock.t = datetime(2026, 12, 7, 5, 59)
        a = s.tick()
        clock.t = datetime(2026, 12, 7, 6, 0)
        b = await asyncio.gather(*s.tick())
        return a, b

    a, b = run(go())
    assert a == [] and b == [(True, "自動バックアップを作りました")] and svc.calls == [("backup", 3, 0)]
    svc.state = "STOPPED"
    assert run(s.run_backup("鯖")) == (False, "サーバーが止まっていたので、作りませんでした")
    with pytest.raises(ScheduleError):
        store.set_backup("鯖", {"hours": 5})


def test_service_auto_backup_prune_and_api(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    from fastapi.testclient import TestClient

    from mcsm.api.local_api import create_app
    from mcsm.core import backups
    from mcsm.core.command import LaunchConfig
    from mcsm.services import server_service
    from mcsm.services.server_service import ServerService

    trashed = []
    monkeypatch.setattr(server_service, "send_to_trash", lambda p: (trashed.append(p), p.unlink()))
    fake = str(Path(__file__).parent / "fake_server.py")
    svc = ServerService(
        tmp_path / "servers.json",
        cmd_factory=lambda: [sys.executable, fake, "normal", "0"],
        precheck_fn=lambda: [],
        backups_root=tmp_path / "bk",
    )
    d = tmp_path / "鯖"
    d.mkdir()
    (d / "a.txt").write_text("x")
    svc.add_server("鯖", d, LaunchConfig(java_path=sys.executable))
    bdir = tmp_path / "bk" / "鯖"

    async def go():
        backups.create(d, bdir, "manual", "手動", None, None)
        for _ in range(4):
            await svc.auto_backup("鯖", 2, 0)

    asyncio.run(go())
    kinds = sorted(b["kind"] for b in backups.list_backups(bdir))
    assert kinds == ["auto", "auto", "manual"]  # 自動は2個まで、手動はそのまま
    assert len(trashed) == 2  # 消すときはごみ箱へ

    H = {"Authorization": "Bearer t"}
    with TestClient(create_app(svc, "t")) as c:
        r = c.post(
            "/api/v1/servers/鯖/schedules", json={"kind": "command", "time": "19:30", "days": [5, 6], "command": "say hi"}, headers=H
        )
        assert r.status_code == 200, r.text
        tid = r.json()["id"]
        v = c.get("/api/v1/servers/鯖/schedules", headers=H).json()
        t = v["tasks"][0]
        assert t["when"] == "土・日 19:30" and t["summary"] == "say hi" and t["kind_label"] == "コマンド" and t["next_run"]
        assert c.post("/api/v1/servers/鯖/schedules", json={"kind": "start", "time": "x", "days": [0]}, headers=H).status_code == 400
        r = c.put(f"/api/v1/servers/鯖/schedules/{tid}", json={"kind": "restart", "time": "05:00", "days": [0], "notify_min": 5}, headers=H)
        assert r.json()["notify_min"] == 5
        r = c.post(f"/api/v1/servers/鯖/schedules/{tid}/run", headers=H)
        assert r.json()["ok"] is False and "動いていなかった" in r.json()["message"]
        b = c.post("/api/v1/servers/鯖/backup-settings", json={"enabled": True, "hours": 3, "keep": 5}, headers=H).json()
        assert b["enabled"] and b["hours"] == 3 and b["next_run"]
        assert c.delete(f"/api/v1/servers/鯖/schedules/{tid}", headers=H).json() == {"ok": True}
        assert c.get("/api/v1/servers/nope/schedules", headers=H).status_code == 404
