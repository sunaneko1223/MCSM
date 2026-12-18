"""設定の保存で、項目ごとに競合を見る(設計 5.4)。"""

import pytest

from mcsm.core.conflict import clashes


def test_same_key_changed_by_both_is_a_clash() -> None:
    assert clashes({"max-players": "30"}, {"max-players": "20"}, {"max-players": "25"}) == ["max-players"]


def test_other_key_changed_is_not_a_clash() -> None:
    assert clashes({"max-players": "30", "motd": "a"}, {"max-players": "20", "motd": "a"}, {"motd": "b"}) == []


def test_both_set_same_value_is_not_a_clash() -> None:
    assert clashes({"pvp": "false"}, {"pvp": "true"}, {"pvp": "false"}) == []


def test_values_compared_as_text() -> None:
    assert clashes({"memory": 4096}, {"memory": "4096"}, {"memory": 8192}) == []


def test_key_not_in_base_is_ignored_and_order_follows_changes() -> None:
    cur = {"a": "2", "b": "2", "c": "2"}
    assert clashes(cur, {"a": "1", "c": "1"}, {"c": "3", "b": "3", "a": "3"}) == ["c", "a"]


@pytest.fixture
def svc(tmp_path, monkeypatch):
    for k in ("MCSM_HOME", "MCSM_SERVERS_ROOT", "MCSM_JAVA_ROOT", "MCSM_BACKUPS_ROOT"):
        monkeypatch.setenv(k, str(tmp_path / k))
    from mcsm.core.command import LaunchConfig
    from mcsm.services.server_service import ServerService

    s = ServerService(tmp_path / "servers.json")
    (tmp_path / "s1").mkdir()
    s.add_server("s1", tmp_path / "s1", LaunchConfig("java"))
    return s


def _conflict(fn):
    from mcsm.services.server_service import ServiceError

    with pytest.raises(ServiceError) as e:
        fn()
    assert e.value.code == "conflict" and e.value.message == "ほかの人が先に変えました"
    return e.value.detail


def test_launch_conflict_and_force(svc) -> None:
    base = {"xmx_mb": 2048}
    svc.save_launch("s1", {"xmx_mb": 4096}, base=base, actor="friend")
    d = _conflict(lambda: svc.save_launch("s1", {"xmx_mb": 3072}, base=base, actor="boss"))
    assert d["keys"] == ["xmx_mb"]
    assert d["last"]["by"] == "friend" and d["last"]["changes"] == {"xmx_mb": [2048, 4096]}
    svc.save_launch("s1", {"xmx_mb": 3072}, base=base, force=True, actor="boss")
    assert svc.last_change("s1", "launch")["by"] == "boss" and svc._get("s1").launch.xmx_mb == 3072


def test_launch_without_base_overwrites_as_before(svc) -> None:
    svc.save_launch("s1", {"xmx_mb": 4096}, base={"xmx_mb": 2048}, actor="friend")
    svc.save_launch("s1", {"xmx_mb": 3072})
    assert svc._get("s1").launch.xmx_mb == 3072 and svc.last_change("s1", "launch")["by"] == "PC"


def test_launch_jvm_args_text_and_list_same_value(svc) -> None:
    svc.save_launch("s1", {"jvm_args": ["-XX:+UseG1GC"]}, base={"jvm_args": []}, actor="friend")
    svc.save_launch("s1", {"jvm_args": "-XX:+UseG1GC"}, base={"jvm_args": []}, actor="boss")


def test_backup_conflict_and_other_key_kept(svc) -> None:
    base = {"keep": 10, "hours": 6}
    svc.save_backup_settings("s1", {"keep": 5}, base=base, actor="friend")
    d = _conflict(lambda: svc.save_backup_settings("s1", {"keep": 7}, base=base, actor="boss"))
    assert d["keys"] == ["keep"] and d["last"]["changes"] == {"keep": [10, 5]}
    svc.save_backup_settings("s1", {"hours": 3}, base=base, actor="boss")
    b = svc.schedules.get("s1")["backup"]
    assert (b["keep"], b["hours"]) == (5, 3)


def test_schedule_conflict_per_task(svc) -> None:
    t = svc.schedules.add_task("s1", {"kind": "restart", "time": "04:00", "days": [0]})
    base = {"time": "04:00"}
    svc.update_schedule("s1", t["id"], {"time": "05:00"}, base=base, actor="friend")
    d = _conflict(lambda: svc.update_schedule("s1", t["id"], {"time": "06:00"}, base=base, actor="boss"))
    assert d["keys"] == ["time"] and d["last"]["by"] == "friend"
    assert svc.last_change("s1", f"schedule:{t['id']}")["changes"] == {"time": ["04:00", "05:00"]}


def test_last_change_follows_rename_and_note_skipped_when_nothing_changed(svc) -> None:
    said: list[str] = []
    svc.note = lambda name, text: said.append(text)
    svc.save_launch("s1", {"xmx_mb": 4096}, actor="friend")
    assert said == ["friend が設定を保存しました(xmx_mb)"]
    svc.save_launch("s1", {"xmx_mb": 4096}, actor="boss")
    assert len(said) == 1 and svc.last_change("s1", "launch")["by"] == "friend"
    svc.rename_server("s1", "s2")
    assert svc.last_change("s2", "launch")["by"] == "friend" and svc.last_change("s1", "launch") is None


def test_save_launch_keeps_app_args(tmp_path, monkeypatch) -> None:
    for k in ("MCSM_HOME", "MCSM_SERVERS_ROOT", "MCSM_JAVA_ROOT", "MCSM_BACKUPS_ROOT"):
        monkeypatch.setenv(k, str(tmp_path / k))
    from mcsm.core.command import LaunchConfig
    from mcsm.services.server_service import ServerService

    s = ServerService(tmp_path / "servers.json")
    (tmp_path / "p1").mkdir()
    s.add_server("p1", tmp_path / "p1", LaunchConfig("java", app_args=["--skip-setup"]))
    s.save_launch("p1", {"xmx_mb": 4096})
    assert s._get("p1").launch.app_args == ["--skip-setup"]


def test_last_change_cleared_when_server_removed(svc, tmp_path) -> None:
    import asyncio

    from mcsm.core.command import LaunchConfig

    svc.save_launch("s1", {"xmx_mb": 4096}, actor="friend")
    asyncio.run(svc.remove_server("s1"))
    svc.add_server("s1", tmp_path / "s1", LaunchConfig("java"))
    assert svc.last_change("s1", "launch") is None


def test_last_change_cleared_when_server_deleted(svc, tmp_path, monkeypatch) -> None:
    import asyncio

    from mcsm.services import server_service as ss

    monkeypatch.setattr(ss, "send_to_trash", lambda p: None)
    svc.save_launch("s1", {"xmx_mb": 4096}, actor="friend")
    asyncio.run(svc.delete_server("s1"))
    assert svc.last_change("s1", "launch") is None


def test_echoed_server_fields_are_not_conflicts(svc) -> None:
    from mcsm.core.scheduler import default_backup

    view = default_backup() | {"next_run": 1.0}
    svc.schedules.set_result("s1", None, True, "ok")  # PC が last_run などを書く
    svc.save_backup_settings("s1", view | {"keep": 5}, base=view, actor="boss")
    assert svc.last_change("s1", "backup")["changes"] == {"keep": [10, 5]}
    t = svc.schedules.add_task("s1", {"kind": "restart", "time": "04:00", "days": [0]})
    tv = t | {"kind_label": "再起動", "summary": "x", "when": "y", "next_run": 1.0}
    svc.schedules.set_result("s1", t["id"], True, "ok")
    svc.update_schedule("s1", t["id"], tv | {"time": "05:00"}, base=tv, actor="boss")
    assert svc.last_change("s1", f"schedule:{t['id']}")["changes"] == {"time": ["04:00", "05:00"]}
