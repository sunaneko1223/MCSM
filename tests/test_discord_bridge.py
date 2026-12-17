from pathlib import Path

import pytest

from mcsm.api import discord_bridge as db


class FakeAuth:
    def account(self, aid):
        return {"id": aid, "name": "me", "role": "viewer", "approved": True}


class FakeService:
    def __init__(self) -> None:
        self.notes: list[tuple[str, str]] = []

    def list_servers(self):
        return []

    async def send_command(self, name, text):
        pass

    def note(self, name, text):
        self.notes.append((name, text))


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def bridge(tmp_path: Path):
    return db.DiscordBridge(service=FakeService(), webauth=FakeAuth(), folder=tmp_path, clock=Clock())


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


def test_member_gets_perms_without_account(bridge) -> None:
    bridge.set_config(members=[{"id": "7", "name": "taro", "power": True, "servers": ["a"]}])
    assert bridge.perms({"id": "7", "roles": []}, "a") == {"view", "power"}
    assert bridge.perms({"id": "7", "roles": []}, "b") == set()


def test_banned_discord_user_has_no_perms(tmp_path) -> None:
    class BannedAuth(FakeAuth):
        def is_banned_discord(self, i):
            return i == "7"

    b = db.DiscordBridge(service=FakeService(), webauth=BannedAuth(), folder=tmp_path, clock=Clock())
    b.set_config(members=[{"id": "7", "name": "taro", "power": True, "servers": "*"}])
    assert b.perms({"id": "7", "roles": []}, "a") == set()


def test_forget_users_removes_member_and_link(bridge) -> None:
    bridge.set_config(members=[{"id": "7", "name": "taro", "servers": "*"}])
    bridge.link(bridge.make_link_code("7", "taro"), "acc1", confirm=True)
    assert bridge.discord_ids_of("acc1") == ["7"]
    bridge.forget_users(["7"])
    assert bridge.cfg["members"] == [] and bridge.cfg["links"] == []


def test_rename_server_updates_members(bridge) -> None:
    bridge.set_config(members=[{"id": "7", "name": "taro", "servers": ["a"]}])
    bridge.rename_server("a", "b")
    assert bridge.cfg["members"][0]["servers"] == ["b"]


def test_old_config_without_members_loads(tmp_path) -> None:
    (tmp_path / "discord.json").write_text('{"enabled": false, "roles": []}', encoding="utf-8")
    b = db.DiscordBridge(service=FakeService(), webauth=FakeAuth(), folder=tmp_path, clock=Clock())
    assert b.cfg["members"] == []


def test_guild_members_without_bot_says_how(bridge) -> None:
    import asyncio

    d = asyncio.run(bridge.guild_members())
    assert d["members"] == [] and "Server Members Intent" in d["error"]

    class T:
        async def guild_members(self):
            return [{"id": "7", "name": "taro", "guild": "g"}]

    bridge.transport = T()
    assert asyncio.run(bridge.guild_members()) == {"members": [{"id": "7", "name": "taro", "guild": "g"}]}


def test_discord_command_is_noted(bridge, monkeypatch) -> None:
    import asyncio

    monkeypatch.setattr(bridge, "check", lambda *a: None)
    asyncio.run(bridge.run_action({"id": "1", "name": "alice"}, "cmd", "s1", "/say hi"))
    assert bridge.service.notes == [("s1", "Discord: alice がコマンドを実行: /say hi")]


def test_settings_note() -> None:
    from mcsm.services.server_service import settings_note

    assert settings_note("a", ["x", "y", "z", "w", "v"]) == "a が設定を保存しました(x、y、z ほか 2 件)"
    assert settings_note("a", ["x"]) == "a が設定を保存しました(x)"
    assert settings_note("a", ["x", "y", "z"]) == "a が設定を保存しました(x、y、z)"
