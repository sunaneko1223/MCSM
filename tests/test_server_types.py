"""サーバーの種類を増やした分の試験(Purpur・Velocity・BungeeCord・Fabric・Legacy Fabric・Spigot・CraftBukkit)。"""

import hashlib
import json
import os
import stat
import sys
import textwrap
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mcsm.core import market, plugins, servertypes, sources
from mcsm.core.command import LaunchConfig, build_command
from mcsm.core.creator import CreateRequest, new_job, read_instance, run_create
from mcsm.core.logparse import parse_line
from mcsm.core.manager import is_stop_command
from mcsm.core.precheck import read_port


def _zip_bytes(main: str = "", pad: bytes = b"") -> bytes:
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n" + (f"Main-Class: {main}\n" if main else ""))
        if pad:
            z.writestr("pad.bin", pad)
    return buf.getvalue()


PURPUR = b"PURPUR-JAR" * 500
BUNGEE = _zip_bytes("net.md_5.bungee.Bootstrap", b"BUNGEE" * 500)
INSTALLER = b"FABRIC-INSTALLER" * 100
BT = _zip_bytes("org.spigotmc.builder.Bootstrap", b"BUILDTOOLS" * 100)
MIRROR_JAR = _zip_bytes()


class Fake:
    def __init__(self) -> None:
        self.hits: list[str] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits.append(self.path)
                path = self.path
                r = outer.routes().get(path)
                if r is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = r if isinstance(r, bytes) else (r.encode() if isinstance(r, str) else json.dumps(r).encode())
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def routes(self) -> dict:
        b = self.base
        md5 = lambda x: hashlib.md5(x).hexdigest()
        return {
            "/purpur": {"project": "purpur", "versions": ["1.20.4", "1.21.11", "1.21.4"]},
            "/purpur/1.21.11/latest": {"build": "2500", "md5": md5(PURPUR)},
            "/purpur/1.21.11/latest/download": PURPUR,
            "/fabric/versions/game": [{"version": "26.1-snapshot-1", "stable": False}, {"version": "1.21.11", "stable": True}],
            "/fabric/versions/loader/1.21.11": [
                {"loader": {"version": "0.19.0-beta", "stable": False}},
                {"loader": {"version": "0.18.4", "stable": True}},
            ],
            "/fabric/versions/installer": [{"url": f"{b}/maven/installer-1.1.jar", "version": "1.1", "stable": True}],
            "/maven/installer-1.1.jar": INSTALLER,
            "/maven/installer-1.1.jar.sha1": hashlib.sha1(INSTALLER).hexdigest(),
            "/legacy/versions/game": [{"version": "1.8.9", "stable": True}],
            "/legacy/versions/loader/1.8.9": [{"loader": {"version": "0.15.0", "stable": True}}],
            "/legacy/versions/installer": [{"url": f"{b}/maven/installer-1.1.jar", "version": "1.1", "stable": True}],
            "/hub/versions/": '<a href="1.21.11.json">1.21.11.json</a> <a href="4562.json">4562.json</a>'
            ' <a href="1.8.json">1.8.json</a> <a href="latest.json">latest.json</a> <a href="1.21.11-pre2.json">x</a>',
            "/hub/jenkins/job/BungeeCord/lastSuccessfulBuild/api/json?tree=number,fingerprint[fileName,hash]": {
                "number": 2086,
                "fingerprint": [{"fileName": "BungeeCord.jar", "hash": md5(BUNGEE)}],
            },
            "/hub/jenkins/job/BungeeCord/lastSuccessfulBuild/artifact/bootstrap/target/BungeeCord.jar": BUNGEE,
            "/hub/jenkins/job/BuildTools/lastSuccessfulBuild/api/json?tree=number,fingerprint[fileName,hash]": {
                "number": 191,
                "fingerprint": [{"fileName": "BuildTools.jar", "hash": md5(BT)}],
            },
            "/hub/jenkins/job/BuildTools/lastSuccessfulBuild/artifact/target/BuildTools.jar": BT,
            "/getbukkit/spigot/spigot-1.21.4.jar": MIRROR_JAR,
            "/getbukkit/spigot/spigot-1.21.5.jar": "<html>Not here</html>",
        }

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(sources, "PURPUR_API", f"{f.base}/purpur")
    monkeypatch.setattr(sources, "FABRIC_META", f"{f.base}/fabric")
    monkeypatch.setattr(sources, "LEGACY_FABRIC_META", f"{f.base}/legacy")
    monkeypatch.setattr(sources, "SPIGOT_HUB", f"{f.base}/hub")
    monkeypatch.setattr(sources, "GETBUKKIT", f"{f.base}/getbukkit")
    yield f
    f.close()


@pytest.fixture
def fake_java(tmp_path):
    """インストーラーと BuildTools の動きをまねる「java」。"""
    if os.name == "nt":
        pytest.skip("偽のjavaはLinux/Macだけ")
    script = tmp_path / "fakejava"
    script.write_text(
        textwrap.dedent(
            f"""\
            #!{sys.executable}
            import sys, os, pathlib
            a = sys.argv[1:]
            if "server" in a:  # Fabric のインストーラー
                print("Installing Fabric Loader", a[a.index("-loader") + 1])
                if os.environ.get("FAKE_FAIL"):
                    print("Something broke"); sys.exit(3)
                pathlib.Path("fabric-server-launch.jar").write_bytes(b"launch")
                pathlib.Path("server.jar").write_bytes(b"vanilla")
                print("Done")
            elif "--rev" in a:  # BuildTools
                rev = a[a.index("--rev") + 1]; what = a[a.index("--compile") + 1]; out = pathlib.Path(a[a.index("--output-dir") + 1])
                for ln in ["Loading BuildTools version: git-BuildTools-x-191", "*** Could not find PortableGit installation, downloading. ***",
                           "Pulling updates for Bukkit", "Compiling Bukkit", "[INFO] Building Spigot", "Success! Everything compiled successfully. Copying final .jar files now."]:
                    print(ln, flush=True)
                (out / f"{{what}}-{{rev}}.jar").write_bytes(b"built-" + what.encode())
            """
        )
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def _req(tmp_path, **kw):
    base = dict(
        name="鯖",
        server_type="purpur",
        version="1.21.11",
        target_dir=tmp_path / "servers" / "鯖",
        port=25570,
        xms_mb=1024,
        xmx_mb=2048,
        max_players=10,
        view_distance=10,
        java_path="java",
        java_major=21,
        eula=True,
        tools_dir=tmp_path / "bt",
    )
    base.update(kw)
    return CreateRequest(**base)


def _run(req):
    job = new_job(req.name)
    events = []
    run_create(req, job, lambda j: events.append(j.event_dict()))
    return job, events


# ================= 種類の表 =================
def test_kinds_table(tmp_path):
    assert servertypes.get("bukkit").key == "craftbukkit" and servertypes.get(None).key == "paper"
    v = servertypes.get("velocity")
    assert v.proxy and v.stop_command == "shutdown" and not v.nogui and not v.needs_eula and v.default_port == 25577
    assert servertypes.get("fabric").addon_dir == "mods" and servertypes.get("vanilla").addon_dir is None
    assert build_command(LaunchConfig("java"), nogui=False)[-1] == "server.jar"
    assert build_command(LaunchConfig("java"))[-1] == "nogui"
    assert is_stop_command("end", ("end",)) and not is_stop_command("end")
    assert parse_line("[12:00:00 INFO]: Done (2.15s)!").is_done
    assert parse_line("12:00:01 [情報] Listening on /0.0.0.0:25577").is_done


def test_proxy_port_and_mod_dir(tmp_path):
    d = tmp_path / "p"
    (d / ".manager").mkdir(parents=True)
    (d / ".manager" / "instance.json").write_text(json.dumps({"type": "velocity"}))
    assert read_port(d) == 25577  # まだ設定ファイルがない
    (d / "velocity.toml").write_text('config-version = "2.7"\nbind = "0.0.0.0:25600"\n')
    assert read_port(d) == 25600
    (d / ".manager" / "instance.json").write_text(json.dumps({"type": "bungeecord"}))
    (d / "config.yml").write_text("listeners:\n- query_port: 25577\n  host: 0.0.0.0:25601\n")
    assert read_port(d) == 25601
    (d / ".manager" / "instance.json").write_text(json.dumps({"type": "fabric"}))
    assert plugins.plugins_dir(d) == d / "mods"
    mods = d / "mods"
    mods.mkdir()
    with zipfile.ZipFile(mods / "sodium.jar", "w") as z:
        z.writestr("fabric.mod.json", json.dumps({"id": "sodium", "name": "Sodium", "version": "0.6", "authors": [{"name": "jellysquid"}]}))
    info = plugins.read_info(mods / "sodium.jar")
    assert info["name"] == "Sodium" and info["version"] == "0.6" and info["authors"] == ["jellysquid"] and info["readable"]


def test_market_uses_kind(monkeypatch):
    seen = {}

    def fake_get(url, params):
        seen["url"], seen["params"] = url, params
        return {"hits": []} if "search" in url else {"result": []}

    monkeypatch.setattr(market, "_get", fake_get)
    market.search("modrinth", "x", "1.21.11", kind=servertypes.get("fabric"))
    facets = json.loads(seen["params"]["facets"])
    assert facets[0] == ["project_type:mod"] and facets[1] == ["categories:fabric"]
    market.search("hangar", "x", "", kind=servertypes.get("velocity"))
    assert seen["params"]["platform"] == "VELOCITY"
    with pytest.raises(market.MarketError):
        market.search("hangar", "x", "1.21.11", kind=servertypes.get("fabric"))


# ================= 取得元 =================
def test_version_lists(fake):
    assert [v.id for v in sources.list_versions("purpur", False)] == ["1.21.11", "1.21.4", "1.20.4"]
    assert [v.id for v in sources.list_versions("fabric", False)] == ["1.21.11"]
    assert [v.id for v in sources.list_versions("fabric", True)] == ["26.1-snapshot-1", "1.21.11"]
    assert [v.id for v in sources.list_versions("legacy_fabric", False)] == ["1.8.9"]
    assert [v.id for v in sources.list_versions("spigot", False)] == ["1.21.11", "1.8"]
    assert [v.id for v in sources.list_versions("bukkit", True)][:2] == ["1.21.11", "1.21.11-pre2"]
    assert [v.id for v in sources.list_versions("bungeecord", False)] == ["latest"]
    assert sources.required_java_for("bungeecord", "latest") == 17
    assert sources.velocity_java("4.0.0-SNAPSHOT") in (25, 21, 17)


def test_fabric_jar_picks_stable_loader(fake):
    j = sources.jar_for("fabric", "1.21.11")
    assert j.method == "installer" and j.jar_name == "fabric-server-launch.jar"
    assert j.extra == {"loader": "0.18.4", "installer": "1.1", "mc": "1.21.11"} and j.sha1 == hashlib.sha1(INSTALLER).hexdigest()
    with pytest.raises(sources.SourceError):
        sources.jar_for("fabric", "1.0")  # 対応していないバージョン


def test_spigot_jar_methods(fake):
    assert sources.jar_for("spigot", "1.21.11", "build").method == "buildtools"
    m = sources.jar_for("craftbukkit", "1.21.4", "mirror")
    assert m.method == "mirror" and m.url.endswith("/craftbukkit/craftbukkit-1.21.4.jar")


# ================= 作成 =================
def test_create_purpur(fake, tmp_path):
    job, _ = _run(_req(tmp_path))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "鯖"
    assert (d / "server.jar").read_bytes() == PURPUR and read_instance(d)["type"] == "purpur" and read_instance(d)["build"] == 2500


def test_create_bungeecord_proxy(fake, tmp_path):
    job, _ = _run(_req(tmp_path, server_type="bungeecord", version="latest"))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "鯖"
    assert (d / "server.jar").read_bytes() == BUNGEE
    assert not (d / "server.properties").exists() and not (d / "eula.txt").exists()  # プロキシは書かない
    assert read_port(d) == 25577


def test_create_fabric_runs_installer(fake, tmp_path, fake_java):
    job, events = _run(_req(tmp_path, server_type="fabric", java_path=fake_java))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "鯖"
    assert (d / "fabric-server-launch.jar").exists() and not (d / ".manager" / "installer.jar").exists()
    assert job.jar_name == "fabric-server-launch.jar" and read_instance(d)["loader"] == "0.18.4"
    lines = [ln for e in events for ln in e["lines"]]
    assert any("Installing Fabric Loader 0.18.4" in ln for ln in lines)
    assert any("-downloadMinecraft" in ln for ln in lines)  # 実行したコマンドも残す


def test_create_fabric_installer_failure(fake, tmp_path, fake_java, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "1")
    job, _ = _run(_req(tmp_path, server_type="fabric", java_path=fake_java))
    assert job.state == "error" and "Something broke" in job.message
    assert not (tmp_path / "servers" / "鯖").exists() and not (tmp_path / "servers" / ".鯖.creating").exists()


def test_create_spigot_with_buildtools(fake, tmp_path, fake_java):
    job, events = _run(_req(tmp_path, server_type="spigot", prepare="build", java_path=fake_java))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "鯖"
    assert (d / "server.jar").read_bytes() == b"built-spigot"
    assert (tmp_path / "bt" / "BuildTools.jar").read_bytes() == BT  # 使い回す場所に置く
    assert any(e["build"] for e in events) and max(e["step"] for e in events) == 4
    lines = [ln for e in events for ln in e["lines"]]
    assert any("BuildTools.jar を公式" in ln for ln in lines) and any("Compiling Bukkit" in ln for ln in lines)
    assert read_instance(d)["prepare"] == "build"


def test_jenkins_without_checksum(fake, tmp_path, fake_java):
    """SpigotMC の Jenkins がチェックサムを出していなくても、公式の jar として確かめて使う。"""
    real = fake.routes

    def routes():
        r = dict(real())
        for k in list(r):
            if k.endswith("fingerprint[fileName,hash]"):
                r[k] = {"number": r[k]["number"]}  # fingerprint なし
        return r

    fake.routes = routes
    job, _ = _run(_req(tmp_path, server_type="spigot", prepare="build", java_path=fake_java))
    assert job.state == "done", job.message
    job2, _ = _run(_req(tmp_path, name="鯖2", target_dir=tmp_path / "servers" / "鯖2", server_type="bungeecord", version="latest"))
    assert job2.state == "done", job2.message
    assert (tmp_path / "servers" / "鯖2" / "server.jar").read_bytes() == BUNGEE


def test_jenkins_without_checksum_broken_jar(fake, tmp_path, fake_java):
    real = fake.routes

    def routes():
        r = dict(real())
        for k in list(r):
            if k.endswith("fingerprint[fileName,hash]"):
                r[k] = {"number": r[k]["number"]}
            if k.endswith("BuildTools.jar"):
                r[k] = b"<html>error</html>"
        return r

    fake.routes = routes
    job, _ = _run(_req(tmp_path, server_type="spigot", prepare="build", java_path=fake_java))
    assert job.state == "error" and "壊れているか" in job.message
    assert not (tmp_path / "bt" / "BuildTools.jar").exists()


def test_create_spigot_mirror_ok_and_missing(fake, tmp_path):
    job, _ = _run(_req(tmp_path, server_type="spigot", version="1.21.4", prepare="mirror"))
    assert job.state == "done", job.message
    job2, _ = _run(
        _req(tmp_path, name="鯖2", target_dir=tmp_path / "servers" / "鯖2", server_type="spigot", version="1.21.5", prepare="mirror")
    )
    assert job2.state == "error" and job2.code == "mirror_missing"  # jar ではなかった
    job3, _ = _run(
        _req(tmp_path, name="鯖3", target_dir=tmp_path / "servers" / "鯖3", server_type="spigot", version="1.99", prepare="mirror")
    )
    assert job3.state == "error" and job3.code == "mirror_missing"  # 404
    assert not (tmp_path / "servers" / "鯖3").exists()


def test_api_spigot_needs_prepare(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from mcsm.api.local_api import create_app
    from mcsm.services.server_service import ServerService

    svc = ServerService(tmp_path / "servers.json", servers_root=tmp_path / "servers")
    with TestClient(create_app(svc, "t")) as c:
        body = {"name": "s", "server_type": "spigot", "version": "1.21.11", "eula": True, "java_path": "java"}
        r = c.post("/api/v1/servers/create", json=body, headers={"Authorization": "Bearer t"})
        assert r.status_code == 400 and r.json()["error"] == "bad_prepare"
        r = c.post("/api/v1/servers/create", json=body | {"server_type": "nope"}, headers={"Authorization": "Bearer t"})
        assert r.json()["error"] == "bad_type"
