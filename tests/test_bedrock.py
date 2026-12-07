"""統合版(Bedrock 公式・PocketMine-MP・PowerNukkitX・WaterdogPE)。偽の配布元と偽のサーバーで試す。"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import stat
import sys
import tarfile
import textwrap
import zipfile
from pathlib import Path

import pytest

from mcsm.core import players, propschema, servertypes, sources, yamlkv
from mcsm.core.command import InvalidConfig, LaunchConfig, build_command
from mcsm.core.creator import php_path, read_instance
from mcsm.core.events import EventBus
from mcsm.core.logparse import parse_line
from mcsm.core.manager import ServerManager
from mcsm.core.precheck import read_port, read_port_v6, run_prechecks
from mcsm.core.properties import PropertiesFile
from mcsm.core.state import State
from tests.test_server_types import Fake, _req, _run

EXE = "bedrock_server.exe" if os.name == "nt" else "bedrock_server"
PHAR = b"<?php __HALT_COMPILER();" * 20
PNX = b"PNX-JAR" * 100
WD = b"WATERDOG-JAR" * 100

FAKE_BDS = textwrap.dedent(
    f"""\
    #!{sys.executable}
    import sys
    def out(s):
        print("[2026-12-06 12:00:00:000 INFO] " + s, flush=True)
    out("Starting Server")
    out("Version: 1.26.66.1")
    out("Server started.")
    for line in sys.stdin:
        line = line.strip()
        if line == "join":
            out("Player connected: Steve BE, xuid: 2535400000000001")
        elif line == "leave":
            out("Player disconnected: Steve BE, xuid: 2535400000000001, pfid: abc")
        elif line == "stop":
            out("Server stop requested.")
            out("Stopping server...")
            out("Quit correctly")
            break
    """
)


def _bds_zip(with_exe: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if with_exe:
            z.writestr(EXE, FAKE_BDS)
        z.writestr("server.properties", "server-name=Dedicated Server\ngamemode=survival\nserver-port=19132\nserver-portv6=19133\n")
        z.writestr("allowlist.json", "[]")
        z.writestr("permissions.json", "[]")
    return buf.getvalue()


def _php_archive() -> bytes:
    buf = io.BytesIO()
    if os.name == "nt":
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("bin/php/php.exe", b"MZ")
        return buf.getvalue()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = b"#!/bin/sh\necho php\n"
        ti = tarfile.TarInfo("bin/php7/bin/php")
        ti.size = len(data)
        ti.mode = 0o755
        t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


BDS = _bds_zip()
PHP = _php_archive()
PHP_NAME = sources.php_asset_name("8.2")


def _sha(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


class BFake(Fake):
    broken_bds = False

    def routes(self) -> dict:
        b = self.base
        os_name = "Windows" if os.name == "nt" else "Linux"
        folder = "bin-win" if os.name == "nt" else "bin-linux"

        def asset(name, data):
            return {"name": name, "digest": _sha(data), "size": len(data), "browser_download_url": f"{b}/dl/{name}"}

        build_info = json.dumps({"php_version": "8.2.29"}).encode()
        pmmp = {
            "tag_name": "5.44.3",
            "prerelease": False,
            "assets": [asset("PocketMine-MP.phar", PHAR), asset("build_info.json", build_info)],
        }
        pnx = {"tag_name": "3.0.6", "prerelease": False, "assets": [asset("powernukkitx.jar", PNX)]}
        bds = _bds_zip(not self.broken_bds)
        return {
            "/links": {
                "result": {
                    "links": [
                        {"downloadType": f"serverBedrock{os_name}", "downloadUrl": f"{b}/bds/{folder}/bedrock-server-1.26.66.1.zip"},
                        {
                            "downloadType": f"serverBedrockPreview{os_name}",
                            "downloadUrl": f"{b}/bds/{folder}-preview/bedrock-server-1.27.0.20.zip",
                        },
                        {"downloadType": "serverJar", "downloadUrl": f"{b}/x.jar"},
                    ]
                }
            },
            f"/bds/{folder}/bedrock-server-1.26.66.1.zip": bds,
            f"/bds/{folder}/bedrock-server-1.21.50.07.zip": bds,  # 一覧にない古い番号
            f"/bds/{folder}-preview/bedrock-server-1.27.0.20.zip": bds,
            "/gh/repos/pmmp/PocketMine-MP/releases?per_page=40": [
                {"tag_name": "5.45.0-beta1", "prerelease": True, "assets": [asset("PocketMine-MP.phar", PHAR)]},
                pmmp,
                {"tag_name": "5.0.0", "prerelease": False, "assets": [asset("start.cmd", b"x")]},  # phar がない
            ],
            "/gh/repos/pmmp/PocketMine-MP/releases/tags/5.44.3": pmmp,
            "/gh/repos/pmmp/PHP-Binaries/releases/tags/pm5-php-8.2-latest": {
                "tag_name": "pm5-php-8.2-latest",
                "assets": [asset(PHP_NAME, PHP)],
            },
            "/gh/repos/PowerNukkitX/PowerNukkitX/releases?per_page=40": [
                {"tag_name": "nightly", "prerelease": True, "assets": [asset("powernukkitx.jar", PNX)]},
                pnx,
            ],
            "/gh/repos/PowerNukkitX/PowerNukkitX/releases/tags/3.0.6": pnx,
            "/gh/repos/WaterdogPE/WaterdogPE/releases/tags/latest": {"tag_name": "latest", "assets": [asset("Waterdog.jar", WD)]},
            "/dl/PocketMine-MP.phar": PHAR,
            "/dl/build_info.json": build_info,
            f"/dl/{PHP_NAME}": PHP,
            "/dl/powernukkitx.jar": PNX,
            "/dl/Waterdog.jar": WD,
        }


@pytest.fixture
def bfake(monkeypatch):
    f = BFake()
    monkeypatch.setattr(sources, "BDS_LINKS", f"{f.base}/links")
    monkeypatch.setattr(sources, "BDS_BIN", f"{f.base}/bds")
    monkeypatch.setattr(sources, "GITHUB_API", f"{f.base}/gh")
    yield f
    f.httpd.shutdown()


def _be(tmp_path, name, server_type, version, **kw):
    d = tmp_path / "servers" / name
    return _req(tmp_path, name=name, target_dir=d, server_type=server_type, version=version, port=19140, **kw)


# ================= 種類・バージョン =================
def test_kinds():
    b = servertypes.get("bds")
    assert b.edition == "be" and b.runtime == "native" and b.protocol == "UDP" and b.addon_dir is None and not b.needs_eula
    assert servertypes.get("pocketmine").addon_ext == ".phar" and servertypes.get("pocketmine").runtime == "php"
    assert servertypes.get("powernukkitx").java_min == 21 and servertypes.get("powernukkitx").props == "pnx"
    w = servertypes.get("waterdogpe")
    assert w.proxy and w.stop_command == "end" and w.protocol == "UDP"
    assert sources.required_java_for("powernukkitx", "3.0.6") == 21 and sources.required_java_for("waterdogpe", "latest") == 17
    assert sources.required_java_for("bds", "1.26.66.1") is None


def test_versions(bfake):
    assert [(v.id, v.stable) for v in sources.list_versions("bds", False)] == [("1.26.66.1", True)]
    assert [v.id for v in sources.list_versions("bds", True)] == ["1.27.0.20", "1.26.66.1"]
    assert [v.id for v in sources.list_versions("pocketmine", False)] == ["5.44.3"]
    assert [v.id for v in sources.list_versions("pocketmine", True)] == ["5.45.0-beta1", "5.44.3"]
    assert [v.id for v in sources.list_versions("powernukkitx", False)] == ["3.0.6"]
    assert [v.id for v in sources.list_versions("waterdogpe", False)] == ["latest"]
    assert sources.pocketmine_php("5.44.3") == "8.2"
    with pytest.raises(sources.SourceError):
        sources.bds_zip("1.2; rm")


# ================= 作成 =================
def test_create_bds(bfake, tmp_path):
    job, _ = _run(_be(tmp_path, "統合版", "bds", "1.26.66.1", motd="日本語の鯖"))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "統合版"
    assert (d / EXE).is_file() and job.jar_name == EXE
    if os.name != "nt":
        assert os.stat(d / EXE).st_mode & stat.S_IXUSR
    text = (d / "server.properties").read_text(encoding="utf-8")
    assert "server-name=日本語の鯖" in text and "\\u" not in text  # 統合版は \uXXXX を読まないので UTF-8 のまま
    assert "server-port=19140" in text and "server-portv6=19133" in text and "gamemode=survival" in text
    info = read_instance(d)
    assert info["type"] == "bds" and info["edition"] == "be" and not (d / "eula.txt").exists()
    assert read_port(d) == 19140 and read_port_v6(d) == 19133
    assert not list(d.glob(".manager/*.zip"))


def test_create_bds_typed_version_and_missing(bfake, tmp_path):
    job, _ = _run(_be(tmp_path, "古い", "bds", "1.21.50.07"))
    assert job.state == "done", job.message
    job2, _ = _run(_be(tmp_path, "ない", "bds", "1.2.3.4"))
    assert job2.state == "error" and "バージョン番号" in job2.message
    assert not (tmp_path / "servers" / "ない").exists()


def test_create_bds_broken_zip(bfake, tmp_path):
    bfake.broken_bds = True
    job, _ = _run(_be(tmp_path, "壊れ", "bds", "1.26.66.1"))
    assert job.state == "error" and EXE in job.message


def test_create_pocketmine(bfake, tmp_path):
    job, _ = _run(_be(tmp_path, "PM", "pocketmine", "5.44.3"))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "PM"
    assert (d / "PocketMine-MP.phar").read_bytes() == PHAR and php_path(d)
    text = (d / "server.properties").read_text(encoding="utf-8")
    assert "motd=PM (MCSM)" in text and "language=eng" in text and "server-port=19140" in text
    cmd = build_command(LaunchConfig(php_path(d), "PocketMine-MP.phar", app_args=["--no-wizard"]), runtime="php", server_dir=d)
    assert cmd[0] == os.path.join(str(d), php_path(d)) and cmd[1:] == ["PocketMine-MP.phar", "--no-wizard"]


def test_create_pnx_and_waterdog(bfake, tmp_path):
    job, _ = _run(_be(tmp_path, "PNX", "powernukkitx", "3.0.6"))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "PNX"
    assert (d / "server.jar").read_bytes() == PNX and not (d / "server.properties").exists()  # pnx.yml は最初の起動で作られる
    assert read_port(d) == 19140  # 設定ファイルができるまでは作成のときの番号
    job2, _ = _run(_be(tmp_path, "WD", "waterdogpe", "latest"))
    assert job2.state == "done", job2.message
    w = tmp_path / "servers" / "WD"
    assert (w / "server.jar").read_bytes() == WD and read_port(w) == 19132
    (w / "config.yml").write_text("listener:\n  motd: x\n  host: 0.0.0.0:19150\n")
    assert read_port(w) == 19150


def test_github_digest_mismatch(bfake, tmp_path, monkeypatch):
    real = bfake.routes

    def routes():
        r = real()
        rel = r["/gh/repos/PowerNukkitX/PowerNukkitX/releases/tags/3.0.6"]
        rel["assets"][0]["digest"] = "sha256:" + "0" * 64
        return r

    bfake.routes = routes
    job, _ = _run(_be(tmp_path, "PNX2", "powernukkitx", "3.0.6"))
    assert job.state == "error"


# ================= 起動 =================
def test_build_command_runtimes(tmp_path):
    assert build_command(LaunchConfig("", EXE), runtime="native", server_dir=tmp_path) == [str(tmp_path / EXE)]
    with pytest.raises(InvalidConfig):
        build_command(LaunchConfig("", "../evil"), runtime="native", server_dir=tmp_path)
    cmd = build_command(LaunchConfig("java", app_args=["--skip-setup", "--port", "19140"]), nogui=False)
    assert cmd[-4:] == ["server.jar", "--skip-setup", "--port", "19140"]


def test_prechecks_bedrock(tmp_path):
    d = tmp_path / "b"
    (d / ".manager").mkdir(parents=True)
    (d / ".manager" / "instance.json").write_text(json.dumps({"type": "bds"}))
    (d / EXE).write_text("x")
    (d / "server.properties").write_text("server-port=19199\n")
    assert [p.code for p in run_prechecks(d, "", EXE) if p.fatal] == []  # Java も EULA もいらない
    p = tmp_path / "p"
    (p / ".manager").mkdir(parents=True)
    (p / ".manager" / "instance.json").write_text(json.dumps({"type": "pocketmine"}))
    (p / "PocketMine-MP.phar").write_text("x")
    assert [x.code for x in run_prechecks(p, "bin/php/php.exe", "PocketMine-MP.phar") if x.fatal] == ["no_php"]


def test_logs():
    assert parse_line("[2026-12-06 12:00:00:123 INFO] Server started.").is_done
    assert parse_line("[2026-12-06 12:00:00:123 INFO] Stopping server...").is_stopping
    assert parse_line("[2026-12-06 12:00:00:123 ERROR] Network port occupied, can't start server.").is_bind_failure
    assert parse_line('[12:34:56.789] [Server thread/INFO]: Done (1.2s)! For help, type "help" or "?"').is_done
    assert parse_line('12:34:56 [main] [INFO] Done (3.2s)! For help, type "help" or "?"').is_done
    assert parse_line("12:34:56 [INFO ] Binding to /0.0.0.0:19132").is_done
    assert parse_line("[12:34:56.789] [Server thread/INFO]: Steve joined the game").message == "Steve joined the game"


def test_bds_manager_runs(tmp_path):
    if os.name == "nt":
        pytest.skip("偽のサーバーはLinux/Macだけ")
    d = tmp_path / "bds"
    (d / ".manager").mkdir(parents=True)
    (d / ".manager" / "instance.json").write_text(json.dumps({"type": "bds"}))
    (d / EXE).write_text(FAKE_BDS)
    (d / EXE).chmod(0o755)
    (d / "server.properties").write_text("server-port=19198\n")

    async def go():
        m = ServerManager("b", d, LaunchConfig("", EXE), EventBus(), precheck_fn=lambda: [])
        await m.start()
        for _ in range(100):
            if m.state is State.RUNNING:
                break
            await asyncio.sleep(0.05)
        assert m.state is State.RUNNING
        await m.send_command("join")
        for _ in range(100):
            if m.online:
                break
            await asyncio.sleep(0.05)
        assert m.online == ["Steve BE"]
        await m.send_command("leave")
        for _ in range(100):
            if not m.online:
                break
            await asyncio.sleep(0.05)
        assert m.online == []
        await m.stop()
        for _ in range(100):
            if m.state is State.STOPPED:
                break
            await asyncio.sleep(0.05)
        assert m.state is State.STOPPED
        await m.shutdown_tasks()

    asyncio.run(go())
    assert players.xuid_for(d, "steve be") == "2535400000000001"


# ================= プレイヤー =================
def test_bds_players(tmp_path):
    d = tmp_path
    (d / "allowlist.json").write_text("[]")
    assert players.valid_name("Steve BE", "bds") and not players.valid_name(" x", "bds") and not players.valid_name("a;b", "txt")
    players.apply_offline_be(d, "bds", "whitelist_add", "Alex 5678")
    assert json.loads((d / "allowlist.json").read_text()) == [{"ignoresPlayerLimit": False, "name": "Alex 5678"}]
    with pytest.raises(players.PlayerError, match="入ったことがない"):
        players.apply_offline_be(d, "bds", "op", "Alex 5678")
    players.record_xuid(d, "Alex 5678", "111")
    players.apply_offline_be(d, "bds", "op", "alex 5678")
    assert json.loads((d / "permissions.json").read_text()) == [{"permission": "operator", "xuid": "111"}]
    lists = players.read_lists_be(d, "bds")
    assert lists["ops"][0]["name"] == "Alex 5678" and lists["whitelist"][0]["name"] == "Alex 5678" and lists["bans"] == []
    players.apply_offline_be(d, "bds", "deop", "Alex 5678")
    assert json.loads((d / "permissions.json").read_text()) == []
    with pytest.raises(players.PlayerError, match="BAN"):
        players.apply_offline_be(d, "bds", "ban", "Alex 5678")
    assert players.command_for_be("bds", "whitelist_add", "Alex 5678") == 'allowlist add "Alex 5678"'
    assert players.parse_presence("Player connected: Alex 5678, xuid: 111", "bds") == ("join", "Alex 5678")


def test_txt_players(tmp_path):
    d = tmp_path
    players.apply_offline_be(d, "txt", "op", "Steve")
    players.apply_offline_be(d, "txt", "whitelist_add", "Alex")
    assert (d / "ops.txt").read_text() == "steve\n"
    (d / "banned-players.txt").write_text("# comment\nbad|2026|src|Forever|griefing\n")
    (d / "banned-players.json").write_text(json.dumps([{"name": "worse", "reason": "x"}]))
    lists = players.read_lists_be(d, "txt")
    assert [o["name"] for o in lists["ops"]] == ["steve"] and [b["name"] for b in lists["bans"]] == ["bad", "worse"]
    assert lists["bans"][0]["reason"] == "griefing"
    players.apply_offline_be(d, "txt", "deop", "STEVE")
    assert (d / "ops.txt").read_text() == ""
    assert players.command_for_be("txt", "ban", "Bad Guy", "x") == 'ban "Bad Guy" x'
    assert players.parse_presence("Steve joined the game", "txt") == ("join", "Steve")


# ================= 設定 =================
def test_schemas_and_yaml(tmp_path):
    assert propschema.validate("difficulty", "hard", "bds") is None and propschema.validate("difficulty", "3", "bds")
    assert propschema.validate("server-portv6", "70000", "bds")
    p = tmp_path / "pnx.yml"
    p.write_text("settings:\n  # c\n  port: 19132\n  motd: PowerNukkitX Server\ngameplay-settings:\n  gamemode: 0\n")
    assert yamlkv.values(p, ["settings.port", "gameplay-settings.gamemode"]) == {
        "settings.port": "19132",
        "gameplay-settings.gamemode": "0",
    }
    yamlkv.set_many(p, {"settings.motd": yamlkv.dump_scalar("日本 鯖", "text"), "settings.port": "19140"})
    assert yamlkv.get(p, "settings.motd") == "日本 鯖" and "# c" in p.read_text()
    (tmp_path / ".manager").mkdir()
    (tmp_path / ".manager" / "instance.json").write_text(json.dumps({"type": "powernukkitx"}))
    assert read_port(tmp_path) == 19140
    pf = PropertiesFile.load(tmp_path / "server.properties", raw_utf8=True)
    pf.set("server-name", "統合版")
    pf.save(check_conflict=False)
    assert (tmp_path / "server.properties").read_text(encoding="utf-8") == "server-name=統合版\n"


def test_service_settings_and_worlds(tmp_path, monkeypatch):
    """サービス: 統合版公式の設定・ワールド(worlds フォルダ)・ポート(UDP と IPv6)。"""
    from mcsm.services.server_service import ServerService

    async def go():
        (tmp_path / "app").mkdir()
        svc = ServerService(tmp_path / "app" / "servers.json", EventBus(), tmp_path / "servers", backups_root=tmp_path / "backups")
        d = tmp_path / "servers" / "B"
        (d / ".manager").mkdir(parents=True)
        (d / ".manager" / "instance.json").write_text(json.dumps({"type": "bds"}))
        (d / EXE).write_text("x")
        (d / "server.properties").write_text("server-name=x\nserver-port=19160\nserver-portv6=19161\nlevel-name=Bedrock level\n")
        svc._register("B", d, LaunchConfig("", EXE))
        st = svc.get_settings("B")
        assert st["schema"] == "bds" and st["kind"]["edition"] == "be" and st["kind"]["players"] == "bds"
        assert {i["key"] for i in st["items"]} >= {"server-name", "server-portv6", "allow-list"}
        r = svc.save_properties("B", {"server-name": "統合版", "difficulty": "hard"}, st["fingerprint"])
        assert r["fingerprint"] and "server-name=統合版" in (d / "server.properties").read_text(encoding="utf-8")
        w = d / "worlds" / "Bedrock level"
        w.mkdir(parents=True)
        (w / "level.dat").write_bytes(b"x")
        res = await svc.list_worlds("B")
        assert res["active"] == "Bedrock level" and res["worlds"][0]["exists"]
        svc.new_world("B", "新しい", "123")
        assert "level-name=新しい" in (d / "server.properties").read_text(encoding="utf-8")
        ports = svc._port_list(svc._get("B"))
        assert [(p["port"], p["proto"]) for p in ports[:2]] == [(19160, "UDP"), (19161, "UDP")]
        assert svc._program(svc._get("B")) == str(d / EXE)
        pl = svc.get_players("B")
        assert pl["style"] == "bds" and pl["bans"] == []

    asyncio.run(go())


def test_service_create_bedrock(bfake, tmp_path):
    """作成から登録まで: 統合版公式は Java なし、PocketMine は PHP、PowerNukkitX は Java が必要。"""
    from mcsm.services.server_service import ServerService, ServiceError

    async def go():
        (tmp_path / "app").mkdir()
        svc = ServerService(tmp_path / "app" / "servers.json", EventBus(), tmp_path / "servers", backups_root=tmp_path / "b")
        assert svc.defaults()["port_be"] == 19132
        with pytest.raises(ServiceError) as e:
            await svc.start_create({"name": "x", "server_type": "bds", "version": "1.26.66.1", "port": 19170})
        assert e.value.code == "eula"
        with pytest.raises(ServiceError) as e:
            await svc.start_create({"name": "x", "server_type": "powernukkitx", "version": "3.0.6", "port": 19170, "eula": True})
        assert e.value.code == "no_java"
        with pytest.raises(ServiceError) as e:
            await svc.start_create(
                {"name": "x", "server_type": "bds", "version": "1.26.66.1", "port": 19170, "port_v6": 19170, "eula": True}
            )
        assert e.value.code == "bad_port"
        for name, t, v in (("B", "bds", "1.26.66.1"), ("P", "pocketmine", "5.44.3")):
            job = await svc.start_create(
                {"name": name, "server_type": t, "version": v, "port": 19170 if t == "bds" else 19172, "eula": t == "bds"}
            )
            for _ in range(200):
                if name in svc._managers or svc._jobs[job["id"]]["job"].state not in ("running", "done"):
                    break
                await asyncio.sleep(0.05)
            assert name in svc._managers, svc._jobs[job["id"]]["job"].message
        b, p = svc._get("B"), svc._get("P")
        assert b.launch.java_path == "" and b.launch.jar_name == EXE
        assert p.launch.java_path == php_path(p.dir) and p.launch.app_args == ["--no-wizard"]
        assert svc.describe("B")["kind"]["runtime"] == "native"

    asyncio.run(go())


# ================= アドオン(リソースパック・ビヘイビアーパック) =================
RP_UUID = "11111111-2222-3333-4444-555555555555"
BP_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _manifest(uuid, mtype, version=(1, 0, 0), name="pack.name", beta=False):
    deps = [{"module_name": "@minecraft/server", "version": "2.1.0-beta"}] if beta else []
    return (
        "// コメントがあっても読める\n"
        + json.dumps(
            {
                "format_version": 2,
                "header": {"name": name, "description": "§a説明", "uuid": uuid, "version": list(version)},
                "modules": [{"type": mtype, "uuid": "99999999-9999-9999-9999-999999999999", "version": [1, 0, 0]}],
                "dependencies": deps,
            }
        )[:-1]
        + ",}\n"  # 最後のカンマ
    )


def _mcpack(uuid, mtype, **kw) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", _manifest(uuid, mtype, **kw))
        z.writestr("texts/en_US.lang", "pack.name=Fancy Furniture\n")
    return buf.getvalue()


def _mcaddon(tmp_path, version=(1, 0, 0)) -> Path:
    p = tmp_path / f"furniture-{version[0]}.mcaddon"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Furniture RP.mcpack", _mcpack(RP_UUID, "resources", version=version))
        z.writestr("Furniture BP/manifest.json", _manifest(BP_UUID, "data", version=version, name="Furniture BP", beta=True))
    return p


def test_bepacks(tmp_path):
    from mcsm.core import bepacks

    d = tmp_path / "srv"
    (d / "resource_packs" / "vanilla").mkdir(parents=True)  # 最初から入っているもの
    (d / "resource_packs" / "vanilla" / "manifest.json").write_text(_manifest("22222222-2222-2222-2222-222222222222", "resources"))
    world = d / "worlds" / "Bedrock level"
    done = bepacks.install(d, world, _mcaddon(tmp_path))
    assert sorted((a["kind"], a["name"]) for a in done) == [("behavior", "Furniture BP"), ("resource", "Fancy Furniture")]
    lst = bepacks.list_packs(d, world)
    assert [p["name"] for p in lst["resource"]] == ["Fancy Furniture"]  # vanilla は出さない
    rp, bp = lst["resource"][0], lst["behavior"][0]
    assert rp["enabled"] and bp["enabled"] and bp["warn"] and rp["description"] == "説明" and rp["version"] == "1.0.0"
    assert json.loads((world / "world_resource_packs.json").read_text()) == [{"pack_id": RP_UUID, "version": [1, 0, 0]}]
    bepacks.set_enabled(d, world, "resource", rp["file"], False)
    assert json.loads((world / "world_resource_packs.json").read_text()) == []
    # 同じ uuid の新しい版で入れ替え(更新)
    done = bepacks.install(d, world, _mcaddon(tmp_path, (2, 0, 0)))
    assert all(a["updated"] for a in done)
    lst = bepacks.list_packs(d, world)
    assert len(lst["resource"]) == 1 and lst["resource"][0]["version"] == "2.0.0" and lst["resource"][0]["enabled"]
    p = bepacks.remove(d, world, "behavior", lst["behavior"][0]["file"])
    assert json.loads((world / "world_behavior_packs.json").read_text()) == [] and p.is_dir()
    with pytest.raises(bepacks.PackError):
        bepacks.set_enabled(d, world, "resource", "../x", True)
    with pytest.raises(bepacks.PackError):
        bepacks.remove(d, world, "resource", "vanilla")
    bad = tmp_path / "bad.mcpack"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil/manifest.json", _manifest(RP_UUID, "resources"))
    with pytest.raises(bepacks.PackError, match="フォルダの外"):
        bepacks.install(d, world, bad)
    empty = tmp_path / "empty.mcpack"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("readme.txt", "x")
    with pytest.raises(bepacks.PackError, match="見つかりません"):
        bepacks.install(d, world, empty)


def test_service_packs(tmp_path):
    from mcsm.services.server_service import ServerService, ServiceError

    async def go():
        (tmp_path / "app").mkdir()
        svc = ServerService(tmp_path / "app" / "servers.json", EventBus(), tmp_path / "servers", backups_root=tmp_path / "b")
        d = tmp_path / "servers" / "B"
        (d / ".manager").mkdir(parents=True)
        (d / ".manager" / "instance.json").write_text(json.dumps({"type": "bds"}))
        (d / EXE).write_text("x")
        (d / "server.properties").write_text("level-name=My World\ntexturepack-required=false\n")
        svc._register("B", d, LaunchConfig("", EXE))
        r = await svc.add_pack_file("B", str(_mcaddon(tmp_path)))
        assert len(r["added"]) == 2
        lst = await svc.list_packs("B")
        assert lst["world"] == "My World" and not lst["required"] and lst["resource"][0]["enabled"]
        assert (d / "worlds" / "My World" / "world_behavior_packs.json").is_file()
        svc.toggle_pack("B", "resource", lst["resource"][0]["file"], False)
        svc.set_pack_required("B", True)
        lst = await svc.list_packs("B")
        assert lst["required"] and not lst["resource"][0]["enabled"]
        await svc.delete_pack("B", "behavior", lst["behavior"][0]["file"], permanent=True)
        assert (await svc.list_packs("B"))["behavior"] == []
        p = tmp_path / "servers" / "P"
        (p / ".manager").mkdir(parents=True)
        (p / ".manager" / "instance.json").write_text(json.dumps({"type": "pocketmine"}))
        svc._register("P", p, LaunchConfig("bin/php/php.exe", "PocketMine-MP.phar"))
        with pytest.raises(ServiceError):
            await svc.list_packs("P")

    asyncio.run(go())


# ================= Poggit の保管庫 =================
def _blob(b: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()


ECON5 = b"<?php __HALT_COMPILER(); econ 5.7" * 10
ECON4 = b"<?php __HALT_COMPILER(); econ 4" * 10


class PFake(Fake):
    bad_hash = False

    def routes(self) -> dict:
        tree = [
            {"path": "onebone/EconomyAPI/5.7.2/EconomyAPI_5.7.2.phar", "type": "blob", "sha": _blob(ECON5), "size": len(ECON5)},
            {"path": "onebone/EconomyAPI/5.7.2/info.json", "type": "blob", "sha": "0" * 40},
            {"path": "onebone/EconomyAPI/4.0.0/EconomyAPI_4.0.0.phar", "type": "blob", "sha": _blob(ECON4), "size": len(ECON4)},
            {"path": "onebone/EconomyShop/2.0.1/EconomyShop_2.0.1.phar", "type": "blob", "sha": "1" * 40},
            {"path": "onebone/EconomyAPI", "type": "tree", "sha": "2" * 40},
        ]
        if self.bad_hash:
            tree[0]["sha"] = "3" * 40
        return {
            "/tree": {"tree": tree, "truncated": False},
            "/raw/onebone/EconomyAPI/5.7.2/info.json": {
                "tagline": "お金",
                "downloads": 1200000,
                "api": [{"from": "5.0.0", "to": "5.36.0"}],
            },
            "/raw/onebone/EconomyAPI/4.0.0/info.json": {"tagline": "お金", "downloads": 5, "api": [{"from": "4.0.0", "to": "4.12.0"}]},
            "/raw/onebone/EconomyShop/2.0.1/info.json": {
                "tagline": "看板",
                "downloads": 50,
                "api": [{"from": "5.0.0", "to": "5.20.0"}],
                "deps": [{"name": "EconomyAPI", "version": "5.7", "isHard": True}],
            },
            "/raw/onebone/EconomyAPI/5.7.2/EconomyAPI_5.7.2.phar": ECON5,
        }


@pytest.fixture
def pfake(monkeypatch):
    from mcsm.core import market

    f = PFake()
    monkeypatch.setattr(market, "POGGIT_TREE", f"{f.base}/tree")
    monkeypatch.setattr(market, "POGGIT_RAW", f"{f.base}/raw")
    market._POGGIT.update(at=0.0, plugins={})
    market._POGGIT_INFO.clear()
    yield f
    f.httpd.shutdown()


def test_poggit_search_and_releases(pfake):
    from mcsm.core import market

    res = market.search("poggit", "economy", "5.44.3")
    assert [p.title for p in res] == ["EconomyAPI", "EconomyShop"] and res[0].downloads == 1200000 and res[0].description == "お金"
    rels = market.releases("poggit", "onebone/EconomyAPI", "5.44.3")
    assert [r.version for r in rels] == ["5.7.2"] and rels[0].installable and rels[0].git_sha1 == _blob(ECON5)  # 4.x は動かないので出さない
    shop = market.releases("poggit", "onebone/EconomyShop", "5.44.3")
    assert shop[0].dependencies[0]["id"] == "EconomyAPI"
    with pytest.raises(market.MarketError):
        market.releases("poggit", "../x", "5.44.3")


def test_poggit_install(pfake, tmp_path):
    from mcsm.services.server_service import ServerService

    async def go():
        (tmp_path / "app").mkdir()
        svc = ServerService(tmp_path / "app" / "servers.json", EventBus(), tmp_path / "servers", backups_root=tmp_path / "b")
        p = tmp_path / "servers" / "P"
        (p / ".manager").mkdir(parents=True)
        (p / ".manager" / "instance.json").write_text(json.dumps({"type": "pocketmine", "version": "5.44.3"}))
        svc._register("P", p, LaunchConfig("bin/php/php.exe", "PocketMine-MP.phar"))
        assert (await svc.list_plugins("P"))["sources"] == ["poggit"]

        async def run(targets):
            j = svc.install_plugins("P", targets)
            for _ in range(200):
                job = svc._jobs[j["id"]]["job"]
                if job.state != "running":
                    return job
                await asyncio.sleep(0.05)

        job = await run([{"source": "poggit", "id": "onebone/EconomyAPI"}])
        assert job.state == "done", job.message
        assert (p / "plugins" / "EconomyAPI_5.7.2.phar").read_bytes() == ECON5
        items = (await svc.list_plugins("P"))["plugins"]
        assert items[0]["name"] == "EconomyAPI" and items[0]["version"] == "5.7.2"
        (p / "plugins" / "EconomyAPI_5.7.2.phar").unlink()
        pfake.bad_hash = True
        from mcsm.core import market

        market._POGGIT.update(at=0.0, plugins={})
        job = await run([{"source": "poggit", "id": "onebone/EconomyAPI"}])
        assert job.state == "error" and "ハッシュ" in job.message
        assert not list((p / "plugins").iterdir())

    asyncio.run(go())
