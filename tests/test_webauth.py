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


def test_create_owner_and_protect(tmp_path) -> None:
    a = WebAuth(tmp_path)
    o = a.create_owner("owner1", "correct-horse")
    assert o["owner"] and o["role"] == "admin" and o["servers"] == "*"
    with pytest.raises(AuthError) as e:
        a.create_owner("owner2", "correct-horse")
    assert e.value.code == "owner_exists"
    tok, p = a.login("owner1", "correct-horse", None, "ua", "192.168.1.9")
    assert p is not None and p["kind"] == "device"  # オーナーでも新しい端末は PC で許可


def test_owner_cannot_be_deleted_or_changed(tmp_path) -> None:
    a = WebAuth(tmp_path)
    oid = a.create_owner("owner1", "correct-horse")["id"]
    for call in (lambda: a.delete_account(oid), lambda: a.update_account(oid, "viewer", [])):
        with pytest.raises(AuthError) as e:
            call()
        assert e.value.code == "owner"


def test_make_owner_only_admin(auth) -> None:
    a, _ = auth
    aid = a.overview()["accounts"][0]["id"]
    a.make_owner(aid)
    assert a.owner_id() == aid
    assert a.overview()["accounts"][0]["owner"] is True


def test_make_owner_refuses_non_admin(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, p = a.signup(a.create_invite(), "friend", "correct-horse", "ua", "192.168.1.3")
    a.decide(p["id"], True)
    with pytest.raises(AuthError) as e:
        a.make_owner(p["account"])
    assert e.value.code == "not_admin"


def test_set_password(auth) -> None:
    a, _ = auth
    aid = a.overview()["accounts"][0]["id"]
    with pytest.raises(AuthError):
        a.set_password(aid, "short")
    a.set_password(aid, "new-password-1")
    a.login("admin", "new-password-1", None, "ua", "192.168.1.2")


def test_approve_without_role_is_viewer_no_servers(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, p = a.signup(a.create_invite(), "friend", "correct-horse", "ua", "192.168.1.3")
    assert p["account"]
    a.decide(p["id"], True)
    acc = a.overview()["accounts"][0]
    assert acc["role"] == "viewer" and acc["servers"] == []


def test_overview_lists_devices_per_account(auth) -> None:
    a, _ = auth
    acc = a.overview()["accounts"][0]
    assert len(acc["device_list"]) == 1 and acc["device_list"][0]["ip"] == "192.168.1.2"


def test_old_file_loads_without_new_keys(tmp_path) -> None:
    (tmp_path / "accounts.json").write_text(
        '{"config": {}, "accounts": [], "devices": [], "invites": [], "pending": []}', encoding="utf-8"
    )
    a = WebAuth(tmp_path)
    assert a.owner_id() is None and a.overview()["accounts"] == []


def test_device_label_strips_markup_from_model() -> None:
    assert webauth.device_label("MCSM-Android/1 (<b>x</b>&y)") == "MCSMアプリ(bxby)"
