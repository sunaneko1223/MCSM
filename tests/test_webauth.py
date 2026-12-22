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


def _friend(a, ip="8.8.4.4", hw=""):
    tok, p = a.signup(a.create_invite(), "friend", "correct-horse", "MCSM-Android", ip, None, hw)
    a.decide(p["id"], True, "operator", [])
    return tok, p["account"]


def test_ban_blocks_device_and_signup(tmp_path) -> None:
    a = WebAuth(tmp_path)
    tok, aid = _friend(a, hw="hw1")
    a.ban_account(aid, ip_ban=False, discord_ids=["42"])
    assert a.session(tok) is None and a.overview()["accounts"] == []
    inv = a.create_invite()
    for call in (
        lambda: a.invite_ok(inv, tok, ""),
        lambda: a.invite_ok(inv, None, "hw1"),
        lambda: a.signup(inv, "again", "correct-horse", "ua", "198.51.100.1", tok, ""),
    ):
        with pytest.raises(AuthError) as e:
            call()
        assert e.value.code == "banned"
    assert a.is_banned_discord("42")
    assert a.invite_ok(inv, None, "")  # 印のない端末は止まらない


def test_ban_does_not_block_other_login_on_shared_device(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, p = a.signup(a.create_invite(), "other", "correct-horse", "ua", "192.168.1.4")
    a.decide(p["id"], True)
    tok, aid = _friend(a, hw="hw1")
    a.ban_account(aid, ip_ban=False, discord_ids=[])
    a.login("other", "correct-horse", tok, "ua", "192.168.1.4", "hw1")


def test_ip_ban_ignores_lan_and_tailnet(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, aid = _friend(a, ip="192.168.1.50")
    b = a.ban_account(aid, ip_ban=True, discord_ids=[])
    assert b["ips"] == [] and not a.is_banned_ip("192.168.1.50") and not a.is_banned_ip("100.64.0.5")


def test_ip_ban_internet(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, aid = _friend(a, ip="8.8.4.4")
    b = a.ban_account(aid, ip_ban=True, discord_ids=[])
    assert a.is_banned_ip("8.8.4.4")
    assert "devices" not in a.bans()[0] and a.bans()[0]["ips"] == ["8.8.4.4"]
    a.unban(b["id"])
    assert not a.is_banned_ip("8.8.4.4") and a.bans() == []


def test_hw_ban_is_per_pc(tmp_path) -> None:
    pc_a, pc_b = WebAuth(tmp_path / "a"), WebAuth(tmp_path / "b")
    assert pc_a.pc_id() != pc_b.pc_id() and pc_a.pc_id() == WebAuth(tmp_path / "a").pc_id()
    _, aid = _friend(pc_a, hw="hashA")
    pc_a.ban_account(aid, ip_ban=False, discord_ids=[])
    assert pc_b.invite_ok(pc_b.create_invite(), None, "hashA")


def test_owner_cannot_be_banned(tmp_path) -> None:
    a = WebAuth(tmp_path)
    oid = a.create_owner("owner1", "correct-horse")["id"]
    with pytest.raises(AuthError):
        a.ban_account(oid, ip_ban=True, discord_ids=[])


def test_set_password_logs_out_devices(tmp_path) -> None:
    a = WebAuth(tmp_path)
    tok, p = a.signup(a.create_invite(), "friend", "correct-horse", "ua", "192.168.1.3")
    a.decide(p["id"], True)
    assert a.session(tok) is not None
    a.set_password(p["account"], "another-pass")
    assert a.session(tok) is None


def test_ban_counts_each_device_once(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, aid = _friend(a, hw="hw1")
    assert a.ban_account(aid, ip_ban=False, discord_ids=[])["device_count"] == 1


def test_ip_ban_skips_home_ip_and_ips_others_use(tmp_path) -> None:
    a = WebAuth(tmp_path)
    a.create_owner("boss", "correct-horse")
    # 家の Wi-Fi から外のアドレスで開く(ヘアピン NAT)と、家の外向きの IP が記録される
    _, aid = _friend(a, ip="8.8.4.4")
    tok, p = a.signup(a.create_invite(), "other", "correct-horse", "MCSM-Android", "1.1.1.1", None, "")
    a.decide(p["id"], True, "operator", [])
    _, p2 = a.signup(a.create_invite(), "third", "correct-horse", "MCSM-Android", "9.9.9.9", None, "")
    a.decide(p2["id"], True, "operator", [])
    tok3, p3 = a.signup(a.create_invite(), "bad", "correct-horse", "MCSM-Android", "9.9.9.9", None, "")
    a.decide(p3["id"], True, "operator", [])
    assert a.ban_account(aid, ip_ban=True, discord_ids=[], keep_ips=["8.8.4.4"])["ips"] == []
    assert a.ban_account(p3["account"], ip_ban=True, discord_ids=[])["ips"] == []


# ---- 招待の役割・自分のパスワードと端末 ----
def _account_with_two_devices(a):
    tok, p = a.signup(a.create_invite(), "friend", "password1", "ua-first", "192.168.1.5")
    a.decide(p["id"], True)
    keep = next(d["id"] for d in a.data["devices"] if d["account"] == p["account"])
    _, p2 = a.login("friend", "password1", None, "ua-second", "192.168.1.6")
    a.decide(p2["id"], True)
    other = next(d["id"] for d in a.data["devices"] if d["account"] == p["account"] and d["id"] != keep)
    return p["account"], keep, other


def _other_account_device(a):
    _, p = a.signup(a.create_invite(), "stranger", "password1", "ua", "192.168.1.7")
    a.decide(p["id"], True)
    return next(d["id"] for d in a.data["devices"] if d["account"] == p["account"])


def test_invite_carries_role_and_servers(auth) -> None:
    a, _ = auth
    tok = a.create_invite("operator", ["survival"], hours=2)
    info = a.invite_info(tok)
    assert info == {"ok": True, "role": "operator", "role_label": "オペレーター", "expires": info["expires"]}
    a.signup(tok, "friend", "password1", "ua", "192.168.1.5")
    pend = a.overview()["pending"][0]
    assert (pend["role"], pend["servers"]) == ("operator", ["survival"])


def test_invite_rejects_bad_role_and_hours(auth) -> None:
    a, _ = auth
    with pytest.raises(AuthError):
        a.create_invite("owner")
    with pytest.raises(AuthError):
        a.create_invite("viewer", hours=0)
    with pytest.raises(AuthError):
        a.create_invite("viewer", hours=169)


def test_used_invite_leaks_nothing(auth) -> None:
    a, _ = auth
    tok = a.create_invite("admin")
    a.signup(tok, "friend", "password1", "ua", "192.168.1.5")
    assert a.invite_info(tok) == {"ok": False}
    assert a.invite_info("nope") == {"ok": False}


def test_old_invite_without_role_is_viewer(auth) -> None:
    a, _ = auth
    tok = a.create_invite()
    for i in a.data["invites"]:
        i.pop("role", None)
        i.pop("servers", None)
    assert a.invite_ok(tok) is True
    a.signup(tok, "friend", "password1", "ua", "192.168.1.5")
    pend = a.overview()["pending"][0]
    assert (pend["role"], pend["servers"]) == ("viewer", [])


def test_invite_role_survives_plain_approval(auth) -> None:
    a, _ = auth
    _, p = a.signup(a.create_invite("operator", ["s1"]), "friend", "password1", "ua", "192.168.1.5")
    a.decide(p["id"], True)
    acc = a.account(p["account"])
    assert (acc["role"], acc["servers"]) == ("operator", ["s1"])


def test_change_own_password_logs_out_other_devices(auth) -> None:
    a, _ = auth
    acc_id, keep, other = _account_with_two_devices(a)
    with pytest.raises(AuthError):
        a.change_own_password(acc_id, "wrong", "newpassword", keep)
    with pytest.raises(AuthError):
        a.change_own_password(acc_id, "password1", "short", keep)
    a.change_own_password(acc_id, "password1", "newpassword", keep)
    assert {d["id"]: d["session"] for d in a.own_devices(acc_id)} == {keep: True, other: False}


def test_delete_own_device_only_mine(auth) -> None:
    a, _ = auth
    acc_id, keep, other = _account_with_two_devices(a)
    someone_else = _other_account_device(a)
    with pytest.raises(AuthError):
        a.delete_own_device(acc_id, someone_else)
    a.delete_own_device(acc_id, other)
    assert [d["id"] for d in a.own_devices(acc_id)] == [keep]


@pytest.mark.parametrize("name", ["AI", "PC", "ai"])
def test_actor_labels_cannot_be_account_names(auth, name) -> None:
    # コンソールの「〜が停止しました」で AI・PC と見分けがつかなくなるので、アカウント名にはできない
    a, _ = auth
    with pytest.raises(AuthError) as e:
        a.create_owner(name, "long-enough-password")
    assert e.value.code == "bad_name"
