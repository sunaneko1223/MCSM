import pytest

from mcsm.api import web_api


@pytest.mark.parametrize(
    "args",
    [
        ["-XX:+UseG1GC", "-XX:MaxGCPauseMillis=200", "-Dfile.encoding=UTF-8"],
        "-XX:+ParallelRefProcEnabled -XX:G1HeapRegionSize=8M -Dusing.aikars.flags=https://mcflags.emc.gs",
        [],
        "",
    ],
)
def test_web_jvm_args_allows_tuning(args) -> None:
    assert web_jvm_args_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        ["-javaagent:C:\\evil.jar"],
        ["-XX:OnError=cmd /c calc"],
        ["-XX:OnOutOfMemoryError=calc"],
        ["@C:\\args.txt"],
        ["-agentpath:C:\\x.dll"],
        ["-XX:Flags=C:\\f"],
        ["-XX:ErrorFile=C:\\x"],
        ["-Djava.library.path=C:\\x"],
        ["-cp", "C:\\x"],
        "-XX:+UseG1GC -javaagent:x.jar",
    ],
)
def test_web_jvm_args_blocks_code_execution(args) -> None:
    assert not web_jvm_args_ok(args)


def web_jvm_args_ok(a):
    return web_api.web_jvm_args_ok(a)


def test_settings_hidden_from_non_admin() -> None:
    d = {"items": [{"key": "motd", "value": "hi"}], "extra": [{"key": "rcon.password", "value": "s3cret"}],
         "launch": {"java_path": "C:\\java"}, "dir": "C:\\MCSM\\servers\\a", "name": "a"}  # fmt: skip
    out = web_api.clean_settings(d)
    assert "launch" not in out and "dir" not in out and out["extra"] == []
    assert out["items"] == d["items"]


@pytest.mark.parametrize(
    ("method", "path", "body", "blocked"),
    [
        ("PUT", "/web/accounts/abc", {"role": "admin"}, True),
        ("POST", "/web/pending/abc", {"approve": True, "role": "admin"}, True),
        ("PUT", "/web/accounts/abc", {"role": "operator"}, False),
        ("POST", "/web/pending/abc", {"approve": True, "role": "viewer"}, False),
        ("POST", "/web/pending/abc", {"approve": False}, False),
    ],
)
def test_admin_grants_need_pc(method, path, body, blocked) -> None:
    assert web_api.grants_admin(method, path, body) is blocked


def test_market_search_needs_admin() -> None:
    assert web_api.rule_for("GET", "/servers/a/market/search")[0] == web_api.ADMIN
