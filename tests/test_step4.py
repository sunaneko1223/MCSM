import hashlib
import io
import json
import os
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.core import backups, market, plugins, worlds, ziputil
from mcsm.services import server_service
from mcsm.services.server_service import ServerService

FAKE = str(Path(__file__).parent / "fake_server.py")
H = {"Authorization": "Bearer tok"}


def make_jar(name="Demo", version="1.0", extra_yml=""):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "plugin.yml", f"name: {name}\nversion: '{version}'\nmain: x.Main\nauthors: [Alice, Bob]\ndescription: テスト用\n{extra_yml}"
        )
        zf.writestr("x/Main.class", b"\xca\xfe")
    return buf.getvalue()


def make_world_zip(prefix="", with_level=True, evil=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        p = f"{prefix}/" if prefix else ""
        if with_level:
            zf.writestr(f"{p}level.dat", b"LEVEL")
        zf.writestr(f"{p}region/r.0.0.mca", b"R" * 1000)
        zf.writestr(f"{p}session.lock", b"x")
        if evil:
            zf.writestr("../evil.txt", b"bad")
    return buf.getvalue()


# ---------------- 偽 Modrinth / Hangar ----------------
JAR_A = make_jar("Alpha", "2.0")
JAR_DEP = make_jar("LibCore", "1.5")
JAR_H = make_jar("HangarOne", "3.1")


class FakeMarket:
    def __init__(self):
        outer = self
        self.hits = []

        class Hd(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                outer.hits.append((u.path, q, self.headers.get("User-Agent")))
                b = outer.base
                body = None
                if u.path == "/modrinth/search":
                    body = {
                        "hits": [
                            {"project_id": "AAA", "slug": "alpha", "title": "Alpha", "description": "d", "author": "me", "downloads": 10}
                        ]
                    }
                elif u.path == "/modrinth/project/AAA/version":
                    body = [
                        {
                            "version_number": "2.1-beta",
                            "version_type": "beta",
                            "files": [{"url": f"{b}/f/a", "filename": "Alpha-2.1.jar", "primary": True, "hashes": {"sha512": "0"}}],
                            "dependencies": [],
                        },
                        {
                            "version_number": "2.0",
                            "version_type": "release",
                            "files": [
                                {
                                    "url": f"{b}/f/a",
                                    "filename": "Alpha-2.0.jar",
                                    "primary": True,
                                    "hashes": {"sha512": hashlib.sha512(JAR_A).hexdigest()},
                                }
                            ],
                            "dependencies": [
                                {"project_id": "DEP", "dependency_type": "required"},
                                {"project_id": "OPT", "dependency_type": "embedded"},
                            ],
                        },
                    ]
                elif u.path == "/modrinth/project/DEP/version":
                    body = [
                        {
                            "version_number": "1.5",
                            "version_type": "release",
                            "files": [
                                {
                                    "url": f"{b}/f/dep",
                                    "filename": "LibCore.jar",
                                    "primary": True,
                                    "hashes": {"sha1": hashlib.sha1(JAR_DEP).hexdigest()},
                                }
                            ],
                            "dependencies": [],
                        }
                    ]
                elif u.path == "/modrinth/project/NONE/version":
                    body = []
                elif u.path == "/modrinth/project/BAD/version":
                    body = [
                        {
                            "version_number": "1",
                            "version_type": "release",
                            "files": [{"url": f"{b}/f/a", "filename": "Bad.jar", "primary": True, "hashes": {"sha512": "00"}}],
                        }
                    ]
                elif u.path == "/modrinth/project/EVIL/version":
                    body = [
                        {
                            "version_number": "1",
                            "version_type": "release",
                            "files": [{"url": f"{b}/f/a", "filename": "../../evil.jar", "primary": True, "hashes": {"sha512": "00"}}],
                        }
                    ]
                elif u.path == "/modrinth/projects":
                    body = [{"id": "DEP", "title": "LibCore"}]
                elif u.path == "/hangar/projects":
                    body = {
                        "result": [
                            {
                                "name": "HangarOne",
                                "namespace": {"owner": "bob", "slug": "HangarOne"},
                                "description": "h",
                                "stats": {"downloads": 5},
                            }
                        ]
                    }
                elif u.path == "/hangar/projects/HangarOne/versions":
                    body = {
                        "result": [
                            {
                                "name": "3.1",
                                "channel": {"name": "Release"},
                                "downloads": {
                                    "PAPER": {
                                        "fileInfo": {"name": "HangarOne-3.1.jar", "sha256Hash": hashlib.sha256(JAR_H).hexdigest()},
                                        "downloadUrl": f"{b}/f/h",
                                    }
                                },
                                "pluginDependencies": {"PAPER": [{"name": "Vault", "required": True}]},
                            }
                        ]
                    }
                elif u.path == "/hangar/projects/External/versions":
                    body = {
                        "result": [
                            {"name": "1", "channel": {"name": "Release"}, "downloads": {"PAPER": {"externalUrl": "https://example.com/x"}}}
                        ]
                    }
                elif u.path in ("/f/a", "/f/dep", "/f/h"):
                    data = {"/f/a": JAR_A, "/f/dep": JAR_DEP, "/f/h": JAR_H}[u.path]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fm(monkeypatch):
    f = FakeMarket()
    monkeypatch.setattr(market, "MODRINTH_API", f"{f.base}/modrinth")
    monkeypatch.setattr(market, "HANGAR_API", f"{f.base}/hangar")
    yield f
    f.close()


# ---------------- zip の安全 ----------------
def test_extract_rejects_traversal(tmp_path):
    z = tmp_path / "w.zip"
    z.write_bytes(make_world_zip(evil=True))
    with pytest.raises(ziputil.ZipError):
        ziputil.extract(z, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_extract_limits(tmp_path, monkeypatch):
    z = tmp_path / "w.zip"
    z.write_bytes(make_world_zip())
    monkeypatch.setattr(ziputil, "MAX_TOTAL_BYTES", 100)
    with pytest.raises(ziputil.ZipError, match="大きすぎ"):
        ziputil.extract(z, tmp_path / "out")


def test_make_zip_partial_removed_on_cancel(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for i in range(5):
        (src / f"{i}.bin").write_bytes(b"x" * 100)
    ev = threading.Event()
    ev.set()
    with pytest.raises(ziputil.Cancelled):
        ziputil.make_zip([(src, "")], tmp_path / "o.zip", cancel=ev)
    assert not list(tmp_path.glob("o.zip*"))


# ---------------- ワールド ----------------
def _mkworld(d: Path, name: str):
    (d / name / "region").mkdir(parents=True)
    (d / name / "level.dat").write_bytes(b"L")
    (d / name / "region" / "r.mca").write_bytes(b"R" * 500)


def test_list_worlds_groups_legacy_dims(tmp_path):
    _mkworld(tmp_path, "world")
    _mkworld(tmp_path, "world_nether")
    _mkworld(tmp_path, "world_the_end")
    _mkworld(tmp_path, "other")
    ws = worlds.list_worlds(tmp_path, "world")
    assert [w["name"] for w in ws] == ["other", "world"]
    w = next(w for w in ws if w["name"] == "world")
    assert w["active"] and w["parts"] == ["world", "world_nether", "world_the_end"] and w["size"] > 1000
    # 初回起動前(まだフォルダがない)も出る
    assert worlds.list_worlds(tmp_path / "x", "world")[0] == {**worlds.list_worlds(tmp_path / "x", "world")[0], "exists": False}


@pytest.mark.parametrize("prefix", ["", "MyMap"])
def test_import_world_zip(tmp_path, prefix):
    z = tmp_path / "m.zip"
    z.write_bytes(make_world_zip(prefix))
    sd = tmp_path / "srv"
    sd.mkdir()
    worlds.import_world(sd, z, "配布ワールド")
    assert (sd / "配布ワールド" / "level.dat").is_file() and (sd / "配布ワールド" / "region" / "r.0.0.mca").is_file()
    assert not (sd / "配布ワールド" / "session.lock").exists()
    assert not list(sd.glob(".*importing"))


def test_import_world_errors_leave_nothing(tmp_path):
    sd = tmp_path / "srv"
    sd.mkdir()
    z = tmp_path / "n.zip"
    z.write_bytes(make_world_zip(with_level=False))
    with pytest.raises(worlds.WorldError, match="level.dat"):
        worlds.import_world(sd, z, "x")
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    with pytest.raises(worlds.WorldError, match="壊れて"):
        worlds.import_world(sd, tmp_path / "bad.zip", "x")
    _mkworld(sd, "taken")
    z.write_bytes(make_world_zip())
    with pytest.raises(worlds.WorldError, match="すでに"):
        worlds.import_world(sd, z, "taken")
    assert sorted(p.name for p in sd.iterdir()) == ["taken"]


def test_import_world_from_folder_and_export(tmp_path):
    src = tmp_path / "save"
    _mkworld(src, "SinglePlayerWorld")
    sd = tmp_path / "srv"
    sd.mkdir()
    worlds.import_world(sd, src, "single")  # 1段深いフォルダから見つける
    assert (sd / "single" / "level.dat").is_file()
    _mkworld(sd, "single_nether")
    (sd / "single" / "session.lock").write_bytes(b"x")
    out = tmp_path / "out" / "w.zip"
    worlds.export_world(sd, "single", out)
    names = zipfile.ZipFile(out).namelist()
    assert "single/level.dat" in names and "single_nether/level.dat" in names and "single/session.lock" not in names


# ---------------- バックアップ ----------------
def _server(tmp_path) -> Path:
    sd = tmp_path / "servers" / "s"
    _mkworld(sd, "world")
    (sd / "server.jar").write_bytes(b"JAR" * 1000)
    (sd / "server.properties").write_text("level-name=world\n")
    (sd / "logs").mkdir()
    (sd / "logs" / "latest.log").write_text("log")
    (sd / "plugins").mkdir()
    (sd / "plugins" / "A.jar").write_bytes(b"a")
    return sd


def test_backup_excludes_rebuildables(tmp_path):
    sd = _server(tmp_path)
    meta = backups.create(sd, tmp_path / "b", note="テスト")
    names = zipfile.ZipFile(tmp_path / "b" / f"{meta['id']}.zip").namelist()
    assert "world/level.dat" in names and "plugins/A.jar" in names and "server.properties" in names
    assert "server.jar" not in names and not any(n.startswith("logs/") for n in names) and backups.META_NAME in names
    lst = backups.list_backups(tmp_path / "b")
    assert lst[0]["note"] == "テスト" and lst[0]["kind_label"] == "手動"


def test_restore_replaces_and_keeps_jar(tmp_path):
    sd = _server(tmp_path)
    meta = backups.create(sd, tmp_path / "b")
    (sd / "world" / "level.dat").write_bytes(b"CHANGED")
    (sd / "plugins" / "New.jar").write_bytes(b"n")  # バックアップ後に増えたもの
    (sd / "server.jar").write_bytes(b"NEWJAR")
    backups.restore(sd, tmp_path / "b" / f"{meta['id']}.zip")
    assert (sd / "world" / "level.dat").read_bytes() == b"L"
    assert not (sd / "plugins" / "New.jar").exists()
    assert (sd / "server.jar").read_bytes() == b"NEWJAR"  # 作り直せるものは残す
    assert not list(sd.parent.glob(".s.restor*"))


def test_restore_rollback_on_failure(tmp_path, monkeypatch):
    sd = _server(tmp_path)
    meta = backups.create(sd, tmp_path / "b")
    (sd / "world" / "level.dat").write_bytes(b"CURRENT")
    real = os.replace
    calls = {"n": 0}

    def flaky(a, b):
        calls["n"] += 1
        if ".restoring" in str(a):  # 入れる途中で失敗させる
            raise OSError("disk error")
        return real(a, b)

    monkeypatch.setattr(backups.os, "replace", flaky)
    with pytest.raises(OSError):
        backups.restore(sd, tmp_path / "b" / f"{meta['id']}.zip")
    monkeypatch.setattr(backups.os, "replace", real)
    assert (sd / "world" / "level.dat").read_bytes() == b"CURRENT"  # 元のまま
    assert (sd / "plugins" / "A.jar").exists() and (sd / "server.properties").exists()


def test_restore_broken_zip_changes_nothing(tmp_path):
    sd = _server(tmp_path)
    bd = tmp_path / "b"
    bd.mkdir()
    (bd / "x.zip").write_bytes(b"broken")
    with pytest.raises(backups.BackupError):
        backups.restore(sd, bd / "x.zip")
    assert (sd / "world" / "level.dat").read_bytes() == b"L"


def test_backup_path_injection():
    with pytest.raises(backups.BackupError):
        backups.path_of(Path("/tmp"), "../x")


# ---------------- プラグイン(入っているもの) ----------------
def test_plugins_list_toggle_add(tmp_path):
    sd = tmp_path / "s"
    (sd / "plugins").mkdir(parents=True)
    (sd / "plugins" / "Alpha.jar").write_bytes(JAR_A)
    (sd / "plugins" / "broken.jar").write_bytes(b"not zip")
    (sd / "plugins" / "readme.txt").write_text("x")
    lst = plugins.list_plugins(sd)
    assert [p["file"] for p in lst] == ["Alpha.jar", "broken.jar"]
    a = lst[0]
    assert a["name"] == "Alpha" and a["version"] == "2.0" and a["authors"] == ["Alice", "Bob"] and a["enabled"]
    assert lst[1]["readable"] is False
    new = plugins.set_enabled(sd, "Alpha.jar", False)
    assert new == "Alpha.jar.disabled" and not plugins.list_plugins(sd)[0]["enabled"]
    plugins.set_enabled(sd, new, True)
    jar = tmp_path / "Alpha-copy.jar"
    jar.write_bytes(JAR_A)
    with pytest.raises(plugins.PluginError, match="すでに"):
        plugins.add_from_file(sd, jar)
    other = tmp_path / "Other.jar"
    other.write_bytes(make_jar("Other"))
    assert plugins.add_from_file(sd, other)["warning"] is None
    with pytest.raises(plugins.PluginError):
        plugins.set_enabled(sd, "../x.jar", False)


def test_parse_yml_variants():
    d = plugins._parse_yml("name: \"Q\"\nversion: 1.2 # c\nauthors:\n  - a\n  - 'b'\ncommands:\n  x:\n    description: y\n")
    assert d["name"] == "Q" and d["version"] == "1.2" and d["authors"] == ["a", "b"]


# ---------------- 検索と導入 ----------------
def test_market_search_and_pick(fm):
    r = market.search("modrinth", "alpha", "1.21.11")
    assert r[0].title == "Alpha"
    path, q, ua = fm.hits[-1]
    assert json.loads(q["facets"])[-1] == ["versions:1.21.11"] and ua.startswith("MCSM/")
    rels = market.releases("modrinth", "AAA", "1.21.11")
    best = market.pick_best(rels)
    assert (
        best.version == "2.0"
        and best.stable
        and best.dependencies[0] == {"source": "modrinth", "id": "DEP", "title": None, "required": True}
    )
    h = market.search("hangar", "", "1.21.11")
    assert h[0].id == "HangarOne" and h[0].page_url.endswith("/bob/HangarOne")
    hr = market.pick_best(market.releases("hangar", "HangarOne", "1.21.11"))
    assert hr.installable and hr.dependencies[0]["title"] == "Vault"
    ext = market.pick_best(market.releases("hangar", "External", ""))
    assert not ext.installable and ext.external_url
    evil = market.pick_best(market.releases("modrinth", "EVIL", ""))
    assert evil.filename is None and not evil.installable
    with pytest.raises(market.MarketError):
        market.releases("modrinth", "../x", "")


# ---------------- サービス+API ----------------
@pytest.fixture
def api(tmp_path, fm, monkeypatch):
    root = tmp_path / "servers"
    svc = ServerService(
        tmp_path / "data" / "servers.json",
        servers_root=root,
        backups_root=tmp_path / "backups",
        cmd_factory=lambda: [sys.executable, FAKE, "normal", "0"],
        precheck_fn=lambda: [],
    )
    with TestClient(create_app(svc, "tok")) as c:
        c.svc, c.tmp, c.root = svc, tmp_path, root
        yield c


def reg(c, name="s", kind="paper"):
    sd = _server(c.tmp)
    if sd.name != name:
        sd = sd.rename(sd.parent / name)
    (sd / ".manager").mkdir(exist_ok=True)
    (sd / ".manager" / "instance.json").write_text(json.dumps({"type": kind, "version": "1.21.11"}))
    assert c.post("/api/v1/servers", headers=H, json={"name": name, "dir": str(sd)}).status_code == 200
    return sd


def job_done(c, jid, t=15):
    end = time.time() + t
    while time.time() < end:
        js = {j["id"]: j for j in c.get("/api/v1/jobs", headers=H).json()["jobs"]}
        if js[jid]["state"] != "running":
            return js[jid]
        time.sleep(0.05)
    raise AssertionError("job timeout")


def wait_state(c, name, st):
    end = time.time() + 10
    while time.time() < end:
        if c.get(f"/api/v1/servers/{name}", headers=H).json()["state"] == st:
            return
        time.sleep(0.05)
    raise AssertionError(st)


def test_api_worlds_flow(api):
    sd = reg(api)
    ws = api.get("/api/v1/servers/s/worlds", headers=H).json()
    assert ws["active"] == "world" and ws["worlds"][0]["name"] == "world"
    z = api.tmp / "map.zip"
    z.write_bytes(make_world_zip("Map"))
    j = api.post("/api/v1/servers/s/worlds/import", headers=H, json={"source": str(z), "name": "map", "activate": True}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done"
    assert api.get("/api/v1/servers/s/worlds", headers=H).json()["active"] == "map"
    out = api.tmp / "exp" / "map.zip"
    j = api.post("/api/v1/servers/s/worlds/export", headers=H, json={"world": "map", "out_path": str(out)}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done" and out.is_file()
    # 作り直し: 名前確認・事前バックアップ・シード設定
    assert api.post("/api/v1/servers/s/worlds/reset", headers=H, json={"world": "map", "confirm_name": "x"}).status_code == 400
    j = api.post("/api/v1/servers/s/worlds/reset", headers=H, json={"world": "map", "confirm_name": "s", "seed": "12345"}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done"
    assert not (sd / "map").exists() and "level-seed=12345" in (sd / "server.properties").read_text()
    bl = api.get("/api/v1/servers/s/backups", headers=H).json()["backups"]
    assert bl[0]["kind"] == "pre_reset"


def test_api_export_while_running_holds_saves(api):
    reg(api)
    api.post("/api/v1/servers/s/start", headers=H)
    wait_state(api, "s", "RUNNING")
    j = api.post("/api/v1/servers/s/backups", headers=H, json={"note": "稼働中"}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done"
    time.sleep(0.3)
    lines = api.get("/api/v1/servers/s/console", headers=H).json()["lines"]
    joined = "\n".join(lines)
    i_off, i_saved, i_on = joined.find("disabled"), joined.find("Saved the game"), joined.find("enabled")
    assert -1 < i_off < i_saved < i_on, joined[-600:]
    # 稼働中は復元・作り直し不可
    bid = api.get("/api/v1/servers/s/backups", headers=H).json()["backups"][0]["id"]
    assert api.post("/api/v1/servers/s/backups/restore", headers=H, json={"backup_id": bid, "confirm_name": "s"}).json()["error"] == "busy"
    api.post("/api/v1/servers/s/stop", headers=H)
    wait_state(api, "s", "STOPPED")


def test_api_backup_restore_flow(api, monkeypatch):
    sd = reg(api)
    j = api.post("/api/v1/servers/s/backups", headers=H, json={"note": "初期"}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done"
    bid = api.get("/api/v1/servers/s/backups", headers=H).json()["backups"][0]["id"]
    (sd / "world" / "level.dat").write_bytes(b"BROKEN")
    j = api.post("/api/v1/servers/s/backups/restore", headers=H, json={"backup_id": bid, "confirm_name": "s"}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done"
    assert (sd / "world" / "level.dat").read_bytes() == b"L"
    kinds = [b["kind"] for b in api.get("/api/v1/servers/s/backups", headers=H).json()["backups"]]
    assert "pre_restore" in kinds and "manual" in kinds
    api.post(f"/api/v1/servers/s/backups/{bid}/note", headers=H, json={"note": "メモ"})
    assert any(b["note"] == "メモ" for b in api.get("/api/v1/servers/s/backups", headers=H).json()["backups"])
    monkeypatch.setattr(server_service, "send_to_trash", lambda p: p.unlink())
    assert api.post(f"/api/v1/servers/s/backups/{bid}/delete", headers=H, json={}).json()["trashed"]
    assert api.post("/api/v1/servers/s/backups/restore", headers=H, json={"backup_id": "../x", "confirm_name": "s"}).status_code == 404


def test_api_plugins_market_install(api, fm):
    sd = reg(api)
    r = api.get("/api/v1/servers/s/market/search?source=modrinth&q=alpha", headers=H).json()
    assert r["results"][0]["id"] == "AAA" and r["mc_version"] == "1.21.11"
    rel = api.get("/api/v1/servers/s/market/releases?source=modrinth&project_id=AAA", headers=H).json()
    assert rel["best"]["version"] == "2.0" and rel["best"]["dependencies"][0]["title"] == "LibCore"
    j = api.post(
        "/api/v1/servers/s/market/install",
        headers=H,
        json={"targets": [{"source": "modrinth", "id": "AAA", "title": "Alpha"}, {"source": "modrinth", "id": "DEP", "title": "LibCore"}]},
    ).json()["job"]
    res = job_done(api, j["id"])
    assert res["state"] == "done", res
    assert (sd / "plugins" / "Alpha-2.0.jar").read_bytes() == JAR_A and (sd / "plugins" / "LibCore.jar").read_bytes() == JAR_DEP
    names = [p["name"] for p in api.get("/api/v1/servers/s/plugins", headers=H).json()["plugins"]]
    assert "Alpha" in names and "LibCore" in names
    # もう一度入れても上書きしない
    j = api.post("/api/v1/servers/s/market/install", headers=H, json={"targets": [{"source": "modrinth", "id": "AAA"}]}).json()["job"]
    assert "飛ばした" in job_done(api, j["id"])["stage"]
    # Hangar
    j = api.post("/api/v1/servers/s/market/install", headers=H, json={"targets": [{"source": "hangar", "id": "HangarOne"}]}).json()["job"]
    assert job_done(api, j["id"])["state"] == "done" and (sd / "plugins" / "HangarOne-3.1.jar").exists()


@pytest.mark.parametrize(
    "src,pid,msg",
    [
        ("modrinth", "NONE", "対応したバージョン"),
        ("modrinth", "BAD", "チェックサム"),
        ("hangar", "External", "外部サイト"),
        ("modrinth", "EVIL", "外部サイト"),
    ],
)
def test_api_install_failures_leave_nothing(api, src, pid, msg):
    sd = reg(api)
    before = sorted(p.name for p in (sd / "plugins").iterdir())
    j = api.post("/api/v1/servers/s/market/install", headers=H, json={"targets": [{"source": src, "id": pid}]}).json()["job"]
    res = job_done(api, j["id"], 20)
    assert res["state"] == "error" and msg in res["message"], res
    assert sorted(p.name for p in (sd / "plugins").iterdir()) == before
    assert not (api.tmp / "evil.jar").exists()


def test_api_vanilla_refuses_plugins(api):
    reg(api, "v", kind="vanilla")
    r = api.get("/api/v1/servers/v/market/search?q=x", headers=H)
    assert r.status_code == 400 and r.json()["error"] == "vanilla"
    assert api.get("/api/v1/servers/v/plugins", headers=H).json()["vanilla"] is True


def test_api_plugin_toggle_delete(api, monkeypatch):
    sd = reg(api)
    (sd / "plugins" / "Alpha.jar").write_bytes(JAR_A)
    f = api.post("/api/v1/servers/s/plugins/toggle", headers=H, json={"file": "Alpha.jar", "enabled": False}).json()["file"]
    assert (sd / "plugins" / f).exists()
    monkeypatch.setattr(server_service, "send_to_trash", lambda p: p.unlink())
    assert api.post("/api/v1/servers/s/plugins/delete", headers=H, json={"file": f}).json()["trashed"]
    assert not (sd / "plugins" / f).exists()


def test_rename_moves_backups(api):
    reg(api)
    j = api.post("/api/v1/servers/s/backups", headers=H, json={}).json()["job"]
    job_done(api, j["id"])
    api.post("/api/v1/servers/s/info", headers=H, json={"name": "t"})
    assert len(api.get("/api/v1/servers/t/backups", headers=H).json()["backups"]) == 1
