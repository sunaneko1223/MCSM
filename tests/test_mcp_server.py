import sys

import pytest

from mcsm import mcp_server as m


class FakeCore:
    def __init__(self) -> None:
        self.calls = []

    def call(self, method, path, body=None, timeout=None):
        self.calls.append((method, path, body))
        return {"fingerprint": "x", "running": False, "id": "1"}


class S:
    def __init__(self, perms=None, confirmed=True):
        self.core = FakeCore()
        self.perms = perms or {}
        self.confirmed = []

    def confirm(self, title, text):
        self.confirmed.append(title)


def test_schedule_command_needs_command_perm() -> None:
    with pytest.raises(m.ToolError):
        m.t_add_schedule(S({"schedule": True}), {"server": "a", "action": "command", "time": "03:00", "command": "op x"})


def test_schedule_restart_ok_without_command_perm() -> None:
    s = S({"schedule": True})
    m.t_add_schedule(s, {"server": "a", "action": "restart", "time": "03:00"})
    assert any(c[1].endswith("/schedules") for c in s.core.calls)


@pytest.mark.parametrize("key", ["rcon.password", "enable-rcon", "level-name", "management-server-secret"])
def test_set_props_locks_dangerous_keys(key) -> None:
    with pytest.raises(m.ToolError):
        m.t_set_props(S(), {"server": "a", "changes": {key: "x"}})


def test_install_plugin_asks_user() -> None:
    s = S()
    s.wait_job = lambda _id: {"message": "ok"}
    s.core.call = lambda *a, **k: {"job": {"id": "1"}}
    m.t_install_plugin(s, {"server": "a", "source": "modrinth", "id": "x"})
    assert s.confirmed


def test_core_calls_say_ai_did_it(monkeypatch) -> None:
    """コアのコンソールに「PC が停止しました」ではなく「AI が停止しました」と出るように、操作した人を付ける。"""
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(req, timeout=None):
        seen.update({k.lower(): v for k, v in req.header_items()})
        return Resp()

    monkeypatch.setattr(m.urllib.request, "urlopen", fake_urlopen)
    core = m.Core()
    core.info = type("I", (), {"port": 1, "token": "t"})()
    core.call("POST", "/servers/a/stop")
    assert seen.get("x-mcsm-actor") == "AI"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows のミューテックス")
def test_setup_running_sees_the_installer_mutex() -> None:
    import ctypes

    from mcsm import frozen

    assert not frozen.setup_running()
    h = ctypes.windll.kernel32.CreateMutexW(None, False, frozen.SETUP_MUTEX)
    try:
        assert frozen.setup_running()
    finally:
        ctypes.windll.kernel32.CloseHandle(h)


def test_access_denied_mutex_counts_as_running() -> None:
    from mcsm import frozen

    # 全ユーザー版のインストーラーは管理者として動くので、普通の権限では開けない(エラー 5)。それでも「ある」
    assert frozen._mutex_seen(0, 5)
    assert not frozen._mutex_seen(0, 2)  # ERROR_FILE_NOT_FOUND: ない
    assert frozen._mutex_seen(1234, 0)
