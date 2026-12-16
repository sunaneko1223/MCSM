from pathlib import Path

import pytest

from mcsm.core import webauth
from mcsm.core.webauth import AuthError, WebAuth


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def auth(tmp_path: Path) -> tuple[WebAuth, Clock]:
    c = Clock()
    a = WebAuth(tmp_path, clock=c)
    inv = a.create_invite()
    tok, p = a.signup(inv, "admin", "correct-horse", "ua", "192.168.1.2")
    a.decide(p["id"], True, "admin")
    return a, c


def _bad(a: WebAuth, ip: str, name: str = "admin") -> str:
    with pytest.raises(AuthError) as e:
        a.login(name, "wrong-password", None, "ua", ip)
    return e.value.code


def test_attacker_cannot_lock_out_owner_from_other_ip(auth) -> None:
    a, _ = auth
    for _ in range(10):
        _bad(a, "203.0.113.9")
    assert _bad(a, "203.0.113.9") == "locked"
    tok, pending = a.login("admin", "correct-horse", None, "ua", "192.168.1.2")
    assert tok


def test_many_ips_on_one_name_eventually_lock(auth) -> None:
    a, _ = auth
    for i in range(webauth.NAME_FAIL_LIMIT):
        _bad(a, f"198.51.100.{i}")
    assert _bad(a, "198.51.100.250") == "locked"


def test_unknown_name_still_runs_scrypt(auth, monkeypatch) -> None:
    a, _ = auth
    calls = []
    real = webauth.check_password
    monkeypatch.setattr(webauth, "check_password", lambda pw, st: calls.append(st) or real(pw, st))
    _bad(a, "10.0.0.5", name="nobody")
    assert calls, "存在しない名前でもパスワードの計算をする(時間で名前を当てられないように)"


def test_fail_table_is_bounded(auth) -> None:
    a, _ = auth
    for i in range(webauth.MAX_FAIL_KEYS + 50):
        a._fail(f"k{i}")
    assert len(a._fails) <= webauth.MAX_FAIL_KEYS


def test_overlong_input_rejected_without_hashing(auth) -> None:
    a, _ = auth
    assert _bad(a, "10.0.0.6", name="x" * 5000) == "bad_login"
    with pytest.raises(AuthError):
        a.login("admin", "p" * 5000, None, "ua", "10.0.0.6")


def test_idle_session_expires(auth) -> None:
    a, c = auth
    tok, _ = a.login("admin", "correct-horse", None, "ua", "192.168.1.2")
    dev_tok = next(iter([tok]))
    # 新しい端末は許可が要るので、許可してからセッションを確かめる
    pend = a.overview()["pending"]
    if pend:
        a.decide(pend[0]["id"], True)
    assert a.session(dev_tok) is not None
    c.t += webauth.SESSION_IDLE + 10
    assert a.session(dev_tok) is None


def test_device_label_app_and_browser() -> None:
    assert webauth.device_label("MCSM-Android") == "MCSMアプリ"
    assert webauth.device_label("MCSM-Android/0.3.3 (Pixel 8)") == "MCSMアプリ(Pixel 8)"
    assert webauth.device_label("Mozilla/5.0 (Linux; Android 14) Chrome/120") == "Android・Chrome"
