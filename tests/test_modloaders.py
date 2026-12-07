"""Forge・NeoForge・Quilt(公式インストーラーで作る)。偽の配布元と偽の java で試す。"""

import hashlib
import os
import stat
import sys
import textwrap

import pytest

from mcsm.core import plugins, servertypes, sources
from mcsm.core.command import LaunchConfig, build_command, resolve_launch
from mcsm.core.creator import read_instance
from mcsm.core.precheck import run_prechecks
from tests.test_server_types import Fake, _req, _run

INST = b"MODLOADER-INSTALLER" * 50
FORGE_OLD_V = "1.16.5-36.2.39"
MOHIST = b"MOHIST-JAR" * 100


def _jar(main: str) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", f"Manifest-Version: 1.0\nMain-Class: {main}\n")
    return buf.getvalue()


ARC = _jar("io.izzel.arclight.boot.Main")


class MFake(Fake):
    def routes(self) -> dict:
        sha = hashlib.sha1(INST).hexdigest()
        out = {
            "/forge/promotions_slim.json": {
                "homepage": "x",
                "promos": {
                    "1.7.10-latest": "10.13.4.1614",  # 古すぎるので出さない
                    "1.16.5-latest": "36.2.39",
                    "1.16.5-recommended": "36.2.34",
                    "1.21.11-latest": "61.2.5",
                    "1.21.11-recommended": "61.2.4",
                    "26.3-latest": "66.1.9",  # recommended なし → 安定版ではない
                },
            },
            "/neoforge/net/neoforged/neoforge/maven-metadata.xml": (
                "<metadata><versioning><versions>"
                "<version>20.4.237</version><version>21.1.267</version><version>21.1.268</version>"
                "<version>26.3.0.118</version><version>26.3.0.119-beta</version><version>26.1.2.130</version>"
                "</versions></versioning></metadata>"
            ),
            "/quilt/versions/game": [{"version": "26.3-pre1", "stable": False}, {"version": "1.21.11", "stable": True}],
            "/quilt/versions/loader/1.21.11": [{"loader": {"version": "0.30.0-beta.2"}}, {"loader": {"version": "0.29.2"}}],
            "/quilt/versions/installer": [{"url": f"{self.base}/qmaven/quilt-installer-0.15.1.jar", "version": "0.15.1"}],
            "/qmaven/quilt-installer-0.15.1.jar": INST,
            "/qmaven/quilt-installer-0.15.1.jar.sha1": sha,
        }
        for full in ("1.21.11-61.2.4", "1.16.5-36.2.34"):
            p = f"/fmaven/net/minecraftforge/forge/{full}/forge-{full}-installer.jar"
            out[p] = INST
            out[p + ".sha1"] = sha
        out["/mohist/versions"] = [{"name": "1.20.1"}, {"name": "1.12.2"}, {"name": "1.21.1"}]
        out["/mohist/1.20.1/builds"] = [
            {"id": 1002, "file_sha256": hashlib.sha256(b"old").hexdigest(), "loader": {"forge_version": "47.4.28"}},
            {"id": 1003, "file_sha256": hashlib.sha256(MOHIST).hexdigest(), "loader": {"forge_version": "47.4.29"}},
        ]
        out["/mohist/1.20.1/builds/1003/download"] = MOHIST
        out["/arc/minecraft"] = {"files": [{"name": "1.21.1"}, {"name": "1.20.1"}, {"name": "1.21.11"}]}
        out["/arc/minecraft/1.21.1/loaders"] = {"files": [{"name": "forge"}, {"name": "neoforge"}, {"name": "fabric"}]}
        for ld in ("forge", "neoforge"):
            out[f"/arc/minecraft/1.21.1/loaders/{ld}"] = {"files": [{"name": "latest-stable"}, {"name": "latest-snapshot"}]}
        out["/arc/minecraft/1.21.1/loaders/fabric"] = {"files": [{"name": "latest-snapshot"}]}  # 安定版なし
        out["/arc/minecraft/1.21.1/loaders/forge/latest-stable"] = ARC
        out["/arc/minecraft/1.21.1/loaders/neoforge/latest-stable"] = b"<html>not a jar</html>"
        p = "/neoforge/net/neoforged/neoforge/21.1.268/neoforge-21.1.268-installer.jar"
        out[p] = INST
        out[p + ".sha1"] = sha
        return out


@pytest.fixture
def mfake(monkeypatch):
    f = MFake()
    monkeypatch.setattr(sources, "FORGE_PROMOS", f"{f.base}/forge/promotions_slim.json")
    monkeypatch.setattr(sources, "FORGE_MAVEN", f"{f.base}/fmaven")
    monkeypatch.setattr(sources, "NEOFORGE_MAVEN", f"{f.base}/neoforge")
    monkeypatch.setattr(sources, "QUILT_META", f"{f.base}/quilt")
    monkeypatch.setattr(sources, "MOHIST_API", f"{f.base}/mohist")
    monkeypatch.setattr(sources, "ARCLIGHT_API", f"{f.base}/arc")
    yield f
    f.close()


@pytest.fixture
def mjava(tmp_path):
    """Forge・NeoForge・Quilt のインストーラーの動きをまねる「java」。"""
    if os.name == "nt":
        pytest.skip("偽のjavaはLinux/Macだけ")
    script = tmp_path / "fakejava"
    script.write_text(
        textwrap.dedent(
            f"""\
            #!{sys.executable}
            import sys, os, pathlib
            a = sys.argv[1:]
            if "--installServer" in a:  # Forge / NeoForge
                d = pathlib.Path(a[a.index("--installServer") + 1])
                print("Extracting main jar", flush=True)
                kind = os.environ.get("FAKE_KIND", "new")
                (d / "installer.jar.log").write_text("log")
                (d / "run.bat").write_text("java @libraries/x/win_args.txt")
                if kind == "old":
                    (d / "forge-{FORGE_OLD_V}.jar").write_bytes(b"forge")
                else:
                    lib = d / os.environ["FAKE_LIB"]
                    lib.mkdir(parents=True)
                    (lib / "win_args.txt").write_text("-cp x")
                    (lib / "unix_args.txt").write_text("-cp x")
                print("The server installed successfully", flush=True)
            elif a[2:4] == ["install", "server"]:  # Quilt
                d = pathlib.Path(next(x for x in a if x.startswith("--install-dir=")).split("=", 1)[1])
                print("Installing Quilt server", a[4], a[5], flush=True)
                (d / "quilt-server-launch.jar").write_bytes(b"q")
                (d / "server.jar").write_bytes(b"v")
            """
        )
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_kinds_and_versions(mfake):
    for k in ("forge", "neoforge", "quilt"):
        kd = servertypes.get(k)
        assert kd.key == k and kd.addon_dir == "mods" and kd.addon_label == "Mod"
    fv = sources.list_versions("forge", False)
    assert [v.id for v in fv] == ["1.21.11", "1.16.5"]  # 1.7.10 は出さない・26.3 はおすすめなし
    assert "26.3" in [v.id for v in sources.list_versions("forge", True)]
    assert sources.neoforge_mc("21.1.268") == "1.21.1" and sources.neoforge_mc("20.4.237") == "1.20.4"
    assert sources.neoforge_mc("21.0.5") == "1.21" and sources.neoforge_mc("26.3.0.118") == "26.3"
    assert sources.neoforge_mc("26.1.2.130") == "26.1.2"
    assert [v.id for v in sources.list_versions("neoforge", False)] == ["26.3", "26.1.2", "1.21.1", "1.20.4"]
    assert [v.id for v in sources.list_versions("quilt", False)] == ["1.21.11"]
    assert sources.max_java_for("forge", "1.16.5") == 8 and sources.max_java_for("forge", "1.21.11") is None
    assert sources.max_java_for("neoforge", "1.21.1") is None


def test_forge_new_uses_argfile(mfake, mjava, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_LIB", "libraries/net/minecraftforge/forge/1.21.11-61.2.4")
    job, events = _run(_req(tmp_path, server_type="forge", version="1.21.11", java_path=mjava))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "鯖"
    assert job.jar_name == "@libraries/net/minecraftforge/forge/1.21.11-61.2.4/win_args.txt"  # おすすめ(recommended)を使う
    assert not (d / "installer.jar.log").exists() and not (d / "run.bat").exists()  # 片付ける
    assert read_instance(d)["loader"] == "61.2.4"
    cmd = build_command(LaunchConfig("java", job.jar_name, 1024, 2048))
    want = "win_args.txt" if os.name == "nt" else "unix_args.txt"
    assert cmd[-2] == f"@libraries/net/minecraftforge/forge/1.21.11-61.2.4/{want}" and "-jar" not in cmd and cmd[-1] == "nogui"
    assert resolve_launch("server.jar") == "server.jar"
    # 起動前チェックも引数ファイルを見る
    probs = run_prechecks(d, sys.executable, job.jar_name, 2048)
    assert not any(p.code == "no_jar" for p in probs)
    assert any("Extracting main jar" in ln for e in events for ln in e["lines"])


def test_forge_old_uses_jar(mfake, mjava, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_KIND", "old")
    monkeypatch.setenv("FAKE_LIB", "x")
    job, _ = _run(_req(tmp_path, server_type="forge", version="1.16.5", java_path=mjava))
    assert job.state == "done", job.message
    assert job.jar_name == f"forge-{FORGE_OLD_V}.jar"


def test_neoforge_and_quilt(mfake, mjava, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_LIB", "libraries/net/neoforged/neoforge/21.1.268")
    job, _ = _run(_req(tmp_path, server_type="neoforge", version="1.21.1", java_path=mjava))
    assert job.state == "done", job.message
    assert job.jar_name == "@libraries/net/neoforged/neoforge/21.1.268/win_args.txt"
    job2, ev = _run(
        _req(tmp_path, name="鯖2", target_dir=tmp_path / "servers" / "鯖2", server_type="quilt", version="1.21.11", java_path=mjava)
    )
    assert job2.state == "done", job2.message
    assert job2.jar_name == "quilt-server-launch.jar" and read_instance(tmp_path / "servers" / "鯖2")["loader"] == "0.29.2"
    assert any("Installing Quilt server 1.21.11 0.29.2" in ln for e in ev for ln in e["lines"])


def test_mod_info_toml_and_quilt(tmp_path):
    import json
    import zipfile

    j = tmp_path / "a.jar"
    with zipfile.ZipFile(j, "w") as z:
        z.writestr(
            "META-INF/neoforge.mods.toml",
            'modLoader="javafml"\n[[mods]]\nmodId="jei"\nversion="${file.jarVersion}"\ndisplayName="Just Enough Items"\nauthors="mezz, x"\n',
        )
    i = plugins.read_info(j)
    assert i["name"] == "Just Enough Items" and i["version"] is None and i["authors"] == ["mezz", "x"]
    q = tmp_path / "q.jar"
    with zipfile.ZipFile(q, "w") as z:
        z.writestr("quilt.mod.json", json.dumps({"quilt_loader": {"id": "qsl", "version": "7.0", "metadata": {"name": "QSL"}}}))
    assert plugins.read_info(q)["name"] == "QSL"


def test_mohist_and_arclight(mfake, tmp_path):
    assert [v.id for v in sources.list_versions("mohist", False)] == ["1.21.1", "1.20.1", "1.12.2"]
    assert sources.max_java_for("mohist", "1.12.2") == 8 and sources.max_java_for("mohist", "1.20.1") is None
    job, _ = _run(_req(tmp_path, server_type="mohist", version="1.20.1"))
    assert job.state == "done", job.message
    d = tmp_path / "servers" / "鯖"
    assert (d / "server.jar").read_bytes() == MOHIST and read_instance(d)["loader"] == "47.4.29"  # 新しいビルド
    assert [v.id for v in sources.list_versions("arclight", False)] == ["1.21.11", "1.21.1", "1.20.1"]
    assert sources.arclight_loaders("1.21.1") == ["neoforge", "forge"]  # Fabric は安定版なし
    job2, _ = _run(
        _req(tmp_path, name="鯖2", target_dir=tmp_path / "servers" / "鯖2", server_type="arclight", version="1.21.1", prepare="forge")
    )
    assert job2.state == "done", job2.message
    assert (tmp_path / "servers" / "鯖2" / "server.jar").read_bytes() == ARC
    assert read_instance(tmp_path / "servers" / "鯖2")["loader"] == "forge"
    # jar ではないものが来たら使わない
    job3, _ = _run(
        _req(tmp_path, name="鯖3", target_dir=tmp_path / "servers" / "鯖3", server_type="arclight", version="1.21.1", prepare="neoforge")
    )
    assert job3.state == "error" and "jar" in job3.message
    for k in ("mohist", "arclight"):
        assert servertypes.get(k).key == k and servertypes.get(k).addon_dir == "plugins"
