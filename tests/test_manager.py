import asyncio
import os
import subprocess
import sys

import pytest

from mcsm.core import pidfile
from mcsm.core.events import LogLine, StateChanged, Warn
from mcsm.core.manager import StartRefused
from mcsm.core.precheck import Problem
from mcsm.core.state import ActionNotAllowed, State


def run(coro):
    return asyncio.run(coro)


def states(m):
    return [e.new for e in m.events if isinstance(e, StateChanged)]


async def until(m, targets, t=10):
    assert await m.wait_for_state(set(targets), t), f"state={m.state}"


def test_start_running_stop_normal(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.stop()
        await until(m, {State.STOPPED})
        assert states(m) == [State.STARTING, State.RUNNING, State.STOPPING, State.STOPPED]
        assert m.last_exit_code == 0
        assert not pidfile.pidfile_path(m.dir).exists()
        assert any("Done" in x for x in m.ring.tail())

    run(go())


def test_double_start_rejected(make_manager):
    async def go():
        m = make_manager("normal")
        results = await asyncio.gather(m.start(), m.start(), m.start(), return_exceptions=True)
        assert sum(isinstance(r, ActionNotAllowed) for r in results) == 2
        await until(m, {State.RUNNING})
        await m.stop()
        await until(m, {State.STOPPED})

    run(go())


def test_crash_during_start(make_manager):
    async def go():
        m = make_manager("crash_start")
        await m.start()
        await until(m, {State.CRASHED})
        ev = [e for e in m.events if isinstance(e, StateChanged) and e.new is State.CRASHED][0]
        assert ev.info["exit_code"] == 1 and any("fatal problem" in x for x in ev.info["tail"])
        await m.start()  # 異常終了から再び起動できる

    run(go())


def test_crash_while_running(make_manager):
    async def go():
        m = make_manager("crash_run")
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command("crash")
        await until(m, {State.CRASHED})
        assert m.last_exit_code == 3
        with pytest.raises(ActionNotAllowed):
            await m.send_command("x")

    run(go())


def test_stop_with_nonzero_exit_is_normal(make_manager):
    async def go():
        m = make_manager("exit2")
        await m.start()
        await until(m, {State.RUNNING})
        await m.stop()
        await until(m, {State.STOPPED})
        assert m.last_exit_code == 2 and State.CRASHED not in states(m)

    run(go())


def test_stopping_forbids_kill_and_everything(make_manager):
    async def go():
        m = make_manager("ignore_stop", stop_timeout=0.3)
        await m.start()
        await until(m, {State.RUNNING})
        await m.stop()
        assert m.state is State.STOPPING
        for fn in (m.kill, m.stop, m.restart, m.start):
            with pytest.raises(ActionNotAllowed):
                await fn()
        with pytest.raises(ActionNotAllowed):
            await m.send_command("x")
        await asyncio.sleep(0.6)
        assert m.state is State.STOPPING  # 自動で殺さない
        assert any(isinstance(e, Warn) and e.code == "stop_slow" for e in m.events)
        # 後始末: プロセスを外から終了(テスト用)
        m._proc.kill()
        await until(m, {State.STOPPED})

    run(go())


def test_kill_when_running_and_starting(make_manager):
    async def go():
        m = make_manager("ignore_stop")
        await m.start()
        await until(m, {State.RUNNING})
        assert await m.kill()
        await until(m, {State.STOPPED})
        ev = [e for e in m.events if isinstance(e, StateChanged) and e.new is State.STOPPED][-1]
        assert ev.info.get("killed") is True

    run(go())


def test_restart(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.restart()
        await until(m, {State.RUNNING})
        assert states(m).count(State.STARTING) == 2
        await m.stop()
        await until(m, {State.STOPPED})

    run(go())


def test_restart_aborted_when_stop_hangs(make_manager):
    async def go():
        m = make_manager("ignore_stop", stop_timeout=0.3)
        await m.start()
        await until(m, {State.RUNNING})
        await m.restart()
        assert m.state is State.STOPPING
        assert any(isinstance(e, Warn) and e.code == "restart_aborted" for e in m.events)
        m._proc.kill()
        await until(m, {State.STOPPED})

    run(go())


def test_command_echo_and_multiline(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command("say こんにちは\nlist\n")
        for _ in range(100):
            if any("echo say" in x for x in m.ring.tail()) and sum("players online" in x for x in m.ring.tail()) >= 2:
                break
            await asyncio.sleep(0.05)
        tail = m.ring.tail()
        assert any("echo say こんにちは" in x for x in tail) and any("players online" in x for x in tail)
        await m.stop()
        await until(m, {State.STOPPED})

    run(go())


def test_command_not_allowed_when_not_running(make_manager):
    async def go():
        m = make_manager("normal")
        with pytest.raises(ActionNotAllowed):
            await m.send_command("list")

    run(go())


def test_cp932_and_huge_line_and_spam(make_manager):
    async def go():
        for mode, check in (
            ("jp932", lambda m: any("日本語メッセージ" in x for x in m.ring.tail())),
            ("hugeline", lambda m: any(len(x) == 10000 for x in m.ring.tail())),
            ("spam", lambda m: any("line 19999" in x for x in m.ring.tail())),
        ):
            m = make_manager(mode)
            await m.start()
            await until(m, {State.RUNNING})
            for _ in range(200):
                if check(m):
                    break
                await asyncio.sleep(0.05)
            assert check(m), mode
            assert len(m.ring) <= 5000
            await m.stop()
            await until(m, {State.STOPPED})

    run(go())


def test_bind_failure_warns_and_crashes(make_manager):
    async def go():
        m = make_manager("bindfail")
        await m.start()
        await until(m, {State.CRASHED})
        assert any(isinstance(e, Warn) and e.code == "port" for e in m.events)

    run(go())


def test_subscriber_exception_does_not_stop_core(make_manager):
    async def go():
        m = make_manager("normal")
        m.bus.subscribe(lambda e: 1 / 0)
        await m.start()
        await until(m, {State.RUNNING})
        await m.stop()
        await until(m, {State.STOPPED})
        assert any(isinstance(e, LogLine) for e in m.events)

    run(go())


def test_precheck_fatal_refuses_and_state_unchanged(make_manager):
    async def go():
        m = make_manager("normal")
        m._precheck_fn = lambda: [Problem("eula", "EULAに同意していません。")]
        with pytest.raises(StartRefused) as ei:
            await m.start()
        assert "EULA" in str(ei.value) and m.state is State.STOPPED

    run(go())


def test_precheck_warnings_returned(make_manager):
    async def go():
        m = make_manager("normal")
        m._precheck_fn = lambda: [Problem("disk", "空き容量が少ないです。", fatal=False)]
        warns = await m.start()
        assert [w.code for w in warns] == ["disk"]
        await until(m, {State.RUNNING})
        await m.stop()
        await until(m, {State.STOPPED})

    run(go())


def test_spawn_failure_keeps_state(make_manager):
    async def go():
        m = make_manager("normal")
        m._cmd_factory = lambda: ["/nonexistent/binary"]
        with pytest.raises(StartRefused):
            await m.start()
        assert m.state is State.STOPPED

    run(go())


def test_orphan_detect_and_kill(make_manager, tmp_path):
    async def go():
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            pidfile.write_pid(tmp_path, p.pid)
            m = make_manager("normal")
            assert m.detect_orphan() and m.state is State.ORPHAN
            for act in (m.start, m.stop, m.restart):
                with pytest.raises(ActionNotAllowed):
                    await act()
            with pytest.raises(ActionNotAllowed):
                await m.send_command("x")
            assert await m.kill()
            assert m.state is State.STOPPED
            p.wait(timeout=5)
            assert not pidfile.pidfile_path(tmp_path).exists()
        finally:
            if p.poll() is None:
                p.kill()

    run(go())


def test_orphan_exits_by_itself(make_manager, tmp_path, monkeypatch):
    async def go():
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        pidfile.write_pid(tmp_path, p.pid)
        m = make_manager("normal")
        real_sleep = asyncio.sleep

        async def fast(_):
            await real_sleep(0.05)

        monkeypatch.setattr("mcsm.core.manager.asyncio.sleep", fast)
        assert m.detect_orphan()
        p.kill()
        p.wait()
        await until(m, {State.STOPPED})

    run(go())


def test_no_orphan_when_not_recorded(make_manager):
    m = make_manager("normal")
    assert not m.detect_orphan() and m.state is State.STOPPED


@pytest.mark.skipif(not os.environ.get("MCSM_STRESS"), reason="繰り返し試験(MCSM_STRESS=1で実行)")
def test_repeat_start_stop_100(make_manager):
    async def go():
        m = make_manager("normal")
        for _ in range(100):
            await m.start()
            await until(m, {State.RUNNING})
            await m.stop()
            await until(m, {State.STOPPED})
        assert states(m).count(State.CRASHED) == 0

    run(go())


@pytest.mark.parametrize("mode", ["exit2", "nolog_stop"])
@pytest.mark.parametrize("cmd", ["stop", "/stop", "  stop  "])
def test_console_stop_is_normal_stop(make_manager, cmd, mode):
    async def go():
        m = make_manager(mode)  # 終了コード2でも、停止ログが出なくても、stop直後の終了なら正常
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command(cmd)
        await until(m, {State.STOPPED, State.CRASHED})
        assert State.CRASHED not in states(m)

    run(go())


def test_console_multiline_stop_stops_sending_rest(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command("say a\nstop\nsay b")
        await until(m, {State.STOPPED})
        assert State.CRASHED not in states(m)
        assert not any("echo say b" in x for x in m.ring.tail())

    run(go())


def test_ingame_stop_detected_from_log(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command("selfstop")
        await until(m, {State.STOPPED})
        assert State.CRASHED not in states(m) and State.STOPPING in states(m)

    run(go())


def test_chat_saying_stopping_is_not_stop(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command("say Stopping server")
        await asyncio.sleep(0.5)
        assert m.state is State.RUNNING
        await m.stop()
        await until(m, {State.STOPPED})

    run(go())


@pytest.mark.parametrize(
    "line,ok",
    [("stop", True), ("/stop", True), (" stop ", True), ("STOP", False), ("stopall", False), ("say stop", False), ("", False)],
)
def test_is_stop_command(line, ok):
    from mcsm.core.manager import is_stop_command

    assert is_stop_command(line) is ok


def test_uppercase_stop_does_not_change_state(make_manager):
    async def go():
        m = make_manager("normal")
        await m.start()
        await until(m, {State.RUNNING})
        await m.send_command("STOP")  # サーバー側では不明なコマンド
        await asyncio.sleep(0.5)
        assert m.state is State.RUNNING
        await m.send_command("say まだ使える")
        await m.stop()
        await until(m, {State.STOPPED})

    run(go())


def test_crash_long_after_console_stop_attempt_is_crash(make_manager, monkeypatch):
    import mcsm.core.manager as mgr

    async def go():
        monkeypatch.setattr(mgr, "CONSOLE_STOP_WINDOW", 0.2)
        m = make_manager("crash_run")
        await m.start()
        await until(m, {State.RUNNING})
        m._console_stop_at = __import__("time").monotonic()  # 以前に stop を送ったが効かなかった想定
        await asyncio.sleep(0.4)
        await m.send_command("crash")
        await until(m, {State.CRASHED})

    run(go())
