import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from mcsm.ui.account_tab import AccountTab, is_internet_ip


class Ctl:
    servers: dict = {}

    def call(self, *a, **k):
        pass


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _acc(i, name, role="admin", owner=False, devs=()):
    return {"id": i, "name": name, "role": role, "role_label": role, "servers": "*", "owner": owner, "device_list": list(devs)}


def _buttons(w) -> list[str]:
    return [b.text() for b in w.findChildren(QPushButton)]


def test_owner_card_has_no_delete_or_ban(qapp) -> None:
    t = AccountTab(Ctl())
    t._got({"accounts": [_acc("o", "boss", owner=True)], "bans": []})
    card = t.acc_lay.itemAt(0).widget()
    assert "パスワードを変える" in _buttons(card) and "BAN" not in _buttons(card) and "削除" not in _buttons(card)


def test_make_owner_only_without_owner(qapp) -> None:
    t = AccountTab(Ctl())
    t._got({"accounts": [_acc("a", "admin1")], "bans": []})
    assert "オーナーにする" in _buttons(t.acc_lay.itemAt(0).widget())
    assert t.add_btn.text() == "自分のアカウントを作る"
    t._got({"accounts": [_acc("o", "boss", owner=True), _acc("a", "admin1")], "bans": []})
    assert "オーナーにする" not in _buttons(t.acc_lay.itemAt(1).widget())


def test_names_are_plain_text(qapp) -> None:
    t = AccountTab(Ctl())
    dev = {"id": "d", "label": "<b>x</b>", "ip": "8.8.4.4", "last_seen": 0, "session": True}
    t._got({"accounts": [_acc("a", "friend", role="viewer", devs=[dev])], "bans": [{"id": "b", "name": "<i>y</i>", "at": 0}]})
    texts = [lb for lb in t.findChildren(QLabel) if "<b>x</b>" in lb.text() or "<i>y</i>" in lb.text()]
    assert texts and all(lb.textFormat().name == "PlainText" for lb in texts)


def test_is_internet_ip() -> None:
    assert is_internet_ip("8.8.4.4") and not is_internet_ip("192.168.1.2") and not is_internet_ip("100.64.0.5")
    assert not is_internet_ip("bad") and not is_internet_ip("::1")


def test_invite_dialog_defaults(qapp) -> None:
    from mcsm.ui.account_tab import InviteDialog

    d = InviteDialog(None, ["survival", "creative"])
    assert d.values() == {"role": "operator", "servers": [], "hours": 24}


def test_invite_posts_role(qapp, monkeypatch) -> None:
    from PySide6.QtWidgets import QDialog

    from mcsm.ui.account_tab import InviteDialog

    def fake_exec(self):
        self.box.role_btn["viewer"].setChecked(True)
        self.hours.setCurrentIndex(2)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(InviteDialog, "exec", fake_exec)
    calls = []

    class C(Ctl):
        servers = {"survival": 1}

        def call(self, *a, **k):
            calls.append(a)

    t = AccountTab(C())
    t._got({"accounts": [_acc("o", "boss", owner=True)], "bans": []})
    t._add()
    assert calls == [("POST", "/web/invites", {"role": "viewer", "servers": [], "hours": 168})]


def test_where_text() -> None:
    from mcsm.ui.web_tab import where_text

    assert where_text("192.168.1.5") == "192.168.1.5(家の中)"
    assert where_text("8.8.4.4") == "8.8.4.4(家の外)" and where_text("") == ""
    assert where_text("pc.local") == "pc.local"


def test_cancelled_invite_makes_no_request(qapp, monkeypatch) -> None:
    from PySide6.QtWidgets import QDialog

    from mcsm.ui.account_tab import InviteDialog

    monkeypatch.setattr(InviteDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    calls = []

    class C(Ctl):
        def call(self, *a, **k):
            calls.append(a)

    t = AccountTab(C())
    t._got({"accounts": [_acc("o", "boss", owner=True)], "bans": []})
    t._add()
    assert calls == []


def test_save_qr_failure_warns(qapp, monkeypatch) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    warned = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("/nonexistent-dir/x.png", ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a))
    AccountTab(Ctl())._save_qr("http://x")
    assert warned


def test_where_text_classes() -> None:
    from mcsm.ui.web_tab import where_text

    for ip, tag in (("10.0.0.2", "家の中"), ("169.254.1.1", "家の中"), ("fd00::1", "家の中"), ("::ffff:192.168.1.5", "家の中"),
                    ("100.64.0.5", "Tailscale"), ("127.0.0.1", "この PC"), ("::1", "この PC"),
                    ("2001:4860:4860::8888", "家の外")):  # fmt: skip
        assert where_text(ip) == f"{ip}({tag})", ip
    assert where_text("0.0.0.0") == "0.0.0.0" and where_text("bad") == "bad"
