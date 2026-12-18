import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox, QLabel

from mcsm.ui.discord_tab import DiscordTab, RoleDialog, valid_user_id


class Ctl:
    servers: dict = {}

    def __init__(self) -> None:
        self.calls: list = []

    def call(self, *a, **k):
        self.calls.append(a)

    def got_discord_config(self, d):
        pass


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _info(mode="bot", **kw):
    d = {
        "enabled": True, "mode": mode, "has_token": True, "token_hint": "…abcd", "invite_url": "x",
        "servers": {"s1": {"notify": "", "chat": "", "console": "", "events": ["start"]}}, "kinds": {},
        "roles": [], "members": [], "links": [], "status": {"state": "ready", "bot": "b"},
        "events": {"start": "起動", "stop": "停止"},
    }  # fmt: skip
    d.update(kw)
    return d


def test_valid_user_id() -> None:
    assert valid_user_id("123456789012345678") and not valid_user_id("12ab") and not valid_user_id("１２３４５６７８９０１２３４５６７８")


def test_paste_member_when_list_is_empty(qapp) -> None:
    dlg = RoleDialog(None, [], ["s1"], member=True, note="とれません")
    assert dlg.paste is not None
    dlg.paste.setText("123456789012345678")
    v = dlg.value()
    assert v["id"] == "123456789012345678" and v["name"] == "123456789012345678" and "guild" not in v


def test_webhook_hides_bot_and_people(qapp) -> None:
    t = DiscordTab(Ctl())
    t._got(_info(mode="webhook"))
    assert t.bot_fold.isHidden() and t.who_fold.isHidden()
    t._got(_info())
    assert not t.bot_fold.isHidden() and not t.who_fold.isHidden()


def test_events_are_checkboxes_on_the_card(qapp) -> None:
    ctl = Ctl()
    t = DiscordTab(ctl)
    t._got(_info())
    card = t.srv_lay.itemAt(0).widget()
    boxes = {cb.text(): cb for cb in card.findChildren(QCheckBox)}
    assert boxes["起動"].isChecked() and not boxes["停止"].isChecked()
    boxes["停止"].setChecked(True)
    assert ctl.calls[-1][:2] == ("PUT", "/discord")
    assert ctl.calls[-1][2]["servers"]["s1"]["events"] == ["start", "stop"]


def test_member_names_are_plain_text(qapp) -> None:
    t = DiscordTab(Ctl())
    t._got(_info(members=[{"id": "1", "name": "<b>x</b>", "view": True, "power": False, "cmd": False, "servers": "*"}]))
    labels = [lb for lb in t.findChildren(QLabel) if "<b>x</b>" in lb.text()]
    assert labels and all(lb.textFormat().name == "PlainText" for lb in labels)


def test_fold_numbers_follow_mode(qapp) -> None:
    t = DiscordTab(Ctl())
    t._got(_info(mode="webhook"))
    assert t.srv_fold.title().startswith("2.")
    t._got(_info())
    assert t.bot_fold.title().startswith("2.") and t.srv_fold.title().startswith("3.") and t.who_fold.title().startswith("4.")
