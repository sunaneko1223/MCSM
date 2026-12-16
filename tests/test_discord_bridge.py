from pathlib import Path

import pytest

from mcsm.api import discord_bridge as db


class FakeAuth:
    def account(self, aid):
        return {"id": aid, "name": "me", "role": "viewer", "approved": True}


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def bridge(tmp_path: Path):
    return db.DiscordBridge(service=None, webauth=FakeAuth(), folder=tmp_path, clock=Clock())


def test_link_asks_to_confirm_name_first(bridge) -> None:
    code = bridge.make_link_code("42", "alice")
    with pytest.raises(db.DiscordError) as e:
        bridge.link(code, "acc1")
    assert e.value.code == "confirm" and "alice" in e.value.message
    assert bridge.link(code, "acc1", confirm=True)["discord_name"] == "alice"


def test_link_guessing_is_limited(bridge) -> None:
    bridge.make_link_code("42", "alice")
    codes = []
    for _ in range(db.LINK_FAIL_LIMIT):
        with pytest.raises(db.DiscordError) as e:
            bridge.link("ZZZ-ZZZ", "acc1", confirm=True)
        codes.append(e.value.code)
    with pytest.raises(db.DiscordError) as e:
        bridge.link("ZZZ-ZZZ", "acc1", confirm=True)
    assert e.value.code == "locked"


def test_one_code_per_discord_user(bridge) -> None:
    a = bridge.make_link_code("42", "alice")
    bridge.make_link_code("42", "alice")
    assert a not in bridge._codes


def test_one_line_strips_format_codes_and_separators() -> None:
    assert "§" not in db.one_line("a§lb") and "\u2028" not in db.one_line("a\u2028b")


def test_mask_ip() -> None:
    s = db.mask_ip("Steve[/203.0.113.7:51234] logged in with entity id 1")
    assert "203.0.113.7" not in s
