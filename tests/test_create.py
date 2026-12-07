import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mcsm.api.local_api import create_app
from mcsm.core import autoplan, javafind, sources
from mcsm.core.creator import (
    CreateRequest,
    escape_properties,
    folder_name_problem,
    new_job,
    run_create,
    staging_dir,
)
from mcsm.core.download import Cancelled, DownloadError, download
from mcsm.services.server_service import ServerService
from tests.fake_sources import PAPER_JAR, VANILLA_JAR, FakeSources, sha1


@pytest.fixture
def fake(monkeypatch):
    f = FakeSources()
    monkeypatch.setattr(sources, "MOJANG_MANIFEST", f"{f.base}/mojang/manifest.json")
    monkeypatch.setattr(sources, "PAPER_API", f"{f.base}/paper")
    yield f
    f.close()


# ---------------- 取得元 ----------------
def test_vanilla_versions_release_only_and_snapshots(fake):
    assert [v.id for v in sources.vanilla_versions(False)] == ["1.21.11", "1.0"]
    vs = sources.vanilla_versions(True)
    assert [v.id for v in vs] == ["26.1-snapshot-1", "1.21.11", "1.0"]
    assert vs[0].stable is False


def test_required_java_from_mojang(fake):
    assert sources.required_java("1.21.11") == 21
    assert sources.required_java("26.1-snapshot-1") == 25
    assert sources.required_java("1.0") is None
    assert sources.required_java("9.9.9") is None


def test_vanilla_jar_and_missing_server(fake):
    j = sources.vanilla_jar("1.21.11")
    assert j.sha1 == sha1(VANILLA_JAR) and j.url.endswith("/files/vanilla.jar")
    with pytest.raises(sources.SourceError, match="サーバー用"):
        sources.vanilla_jar("1.0")


def test_paper_versions_order_and_prerelease_filter(fake):
    assert [v.id for v in sources.paper_versions(False)] == ["26.1.2", "1.21.11", "1.21.4"]
    ids = [v.id for v in sources.paper_versions(True)]
    assert ids.index("1.21.11") < ids.index("1.21.11-pre3") < ids.index("1.21.4")


def test_paper_jar_picks_newest_stable(fake):
    j = sources.paper_jar("1.21.11")
    assert j.build == 5 and j.url.endswith("/files/paper.jar")
    with pytest.raises(sources.SourceError, match="安定版"):
        sources.paper_jar("26.1.2")
    with pytest.raises(sources.SourceError):
        sources.paper_jar("0.0.0")  # 404


def test_source_unreachable(monkeypatch):
    monkeypatch.setattr(sources, "MOJANG_MANIFEST", "http://127.0.0.1:9/none.json")
    with pytest.raises(sources.SourceError, match="接続"):
        sources.vanilla_versions(False)


def test_user_agent_sent(fake):
    seen = {}
    import http.server  # noqa: F401

    orig = sources._client

    def spy():
        c = orig()
        seen["ua"] = c.headers["User-Agent"]
        return c

    sources._client = spy
    try:
        sources.paper_versions(False)
    finally:
        sources._client = orig
    assert seen["ua"].startswith("MCSM/") and "(" in seen["ua"]


# ---------------- ダウンロード ----------------
def test_download_ok_and_no_part_left(fake, tmp_path):
    p = download(f"{fake.base}/files/vanilla.jar", tmp_path / "a.jar", sha1=sha1(VANILLA_JAR), backoff=0)
    assert p.read_bytes() == VANILLA_JAR
    assert not list(tmp_path.glob("*.part"))


def test_download_checksum_mismatch_leaves_nothing(fake, tmp_path):
    with pytest.raises(DownloadError, match="チェックサム"):
        download(f"{fake.base}/files/bad.jar", tmp_path / "a.jar", sha256="00", backoff=0)
    assert not list(tmp_path.iterdir())
    assert fake.hits["/files/bad.jar"] == 3  # 3回試してから諦める


def test_download_retries_after_cut(fake, tmp_path):
    fake.fail_next = 2
    p = download(f"{fake.base}/files/vanilla.jar", tmp_path / "a.jar", sha1=sha1(VANILLA_JAR), backoff=0)
    assert p.read_bytes() == VANILLA_JAR


def test_download_requires_checksum(tmp_path):
    with pytest.raises(DownloadError):
        download("http://x", tmp_path / "a", backoff=0)


def test_download_cancel(fake, tmp_path):
    ev = threading.Event()
    threading.Timer(0.1, ev.set).start()
    with pytest.raises(Cancelled):
        download(f"{fake.base}/files/slow.jar", tmp_path / "s.jar", sha256="00", cancel=ev, backoff=0)
    assert not list(tmp_path.iterdir())


# ---------------- Java ----------------
@pytest.mark.parametrize(
    "out,major",
    [
        ('openjdk version "21.0.2" 2024-01-16', 21),
        ('java version "1.8.0_392"', 8),
        ('openjdk version "25" 2025-09-16', 25),
        ('openjdk version "17-ea"', 17),
        ("garbage", None),
    ],
)
def test_parse_major(out, major):
    assert javafind.parse_major(out) == major


def test_probe_and_choose(tmp_path):
    def fake_java(name, ver):
        p = tmp_path / name
        p.write_text(f"#!/bin/sh\necho 'openjdk version \"{ver}\"' 1>&2\n")
        p.chmod(0o755)
        return str(p)

    a, b, c = fake_java("j17", "17.0.1"), fake_java("j21", "21.0.2"), fake_java("j25", "25")
    found = javafind.find_all([a, b, c, str(tmp_path / "none")])
    assert sorted(j.major for j in found) == [17, 21, 25]
    assert javafind.choose(found, 21).major == 21  # 足りる中でいちばん近い版
    assert javafind.choose(found, 22).major == 25
    assert javafind.choose(found, 26) is None
    assert javafind.choose(found, None).major == 25
    assert javafind.choose([], 21) is None


# ---------------- おまかせ ----------------
@pytest.mark.parametrize("style", autoplan.PLAY_STYLES)
@pytest.mark.parametrize("players", autoplan.PLAYER_BUCKETS)
@pytest.mark.parametrize("ram", [2048, 4096, 8192, 16384, 65536])
def test_plan_all_combinations(style, players, ram):
    p = autoplan.suggest(style, players, ram)
    assert p.server_type == ("vanilla" if style == "vanilla" else "paper")
    assert autoplan.MIN_MEM_MB <= p.xmx_mb <= max(autoplan.MIN_MEM_MB, ram // 2)
    assert p.xmx_mb % 512 == 0 and p.xms_mb <= p.xmx_mb
    assert p.reasons and all(isinstance(r, str) and r for r in p.reasons)
    assert 2 <= p.view_distance <= 32 and p.max_players >= 5


def test_plan_expected_values():
    assert autoplan.suggest("plugins", "10", 32768).xmx_mb == 4096
    p = autoplan.suggest("plugins", "more", 8192)
    assert p.xmx_mb == 4096 and any("半分" in r for r in p.reasons)
    with pytest.raises(ValueError):
        autoplan.suggest("x", "10", 8192)


# ---------------- 作成 ----------------
@pytest.mark.parametrize(
    "name,ok",
    [
        ("サバイバル鯖", True),
        ("my server", True),
        ("a/b", False),
        ("CON", False),
        ("con.txt", False),
        (" x", False),
        ("x.", False),
        ("", False),
    ],
)
def test_folder_name_problem(name, ok):
    assert (folder_name_problem(name) is None) == ok


def test_escape_properties():
    assert escape_properties("abc") == "abc"
    assert escape_properties("あ") == "\\u3042"
    assert escape_properties("a\\b") == "a\\\\b"
    assert escape_properties("😀") == "\\ud83d\\ude00"


def _req(tmp_path, **kw):
    base = dict(
        name="鯖",
        server_type="paper",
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
        motd="日本語のMOTD",
    )
    base.update(kw)
    return CreateRequest(**base)


def test_run_create_success(fake, tmp_path):
    req = _req(tmp_path)
    job = new_job(req.name)
    reports = []
    run_create(req, job, lambda j: reports.append(j.to_dict()))
    assert job.state == "done", job.message
    d = req.target_dir
    assert (d / "server.jar").read_bytes() == PAPER_JAR
    assert "eula=true" in (d / "eula.txt").read_text()
    props = (d / "server.properties").read_text()
    assert "server-port=25570" in props and "\\u65e5" in props and props.isascii()
    assert "white-list=false" in props and "enforce-whitelist=false" in props  # 26.3の初期値に頼らない
    info = json.loads((d / ".manager" / "instance.json").read_text())
    assert info["type"] == "paper" and info["build"] == 5
    assert not staging_dir(d).exists()
    assert reports[-1]["state"] == "done" and reports[-1]["percent"] == 100


def test_run_create_whitelist_on(fake, tmp_path):
    req = _req(tmp_path, whitelist=True)
    job = new_job(req.name)
    run_create(req, job, lambda j: None)
    props = (req.target_dir / "server.properties").read_text()
    assert "white-list=true" in props and "enforce-whitelist=true" in props


def test_run_create_error_cleans_staging(fake, tmp_path):
    req = _req(tmp_path, version="1.21.4")  # チェックサム不一致
    job = new_job(req.name)
    run_create(req, job, lambda j: None)
    assert job.state == "error" and "チェックサム" in job.message
    assert not req.target_dir.exists() and not staging_dir(req.target_dir).exists()


def test_run_create_no_stable_build(fake, tmp_path):
    job = new_job("x")
    run_create(_req(tmp_path, version="26.1.2"), job, lambda j: None)
    assert job.state == "error" and "安定版" in job.message


def test_run_create_cancel_cleans(fake, tmp_path, monkeypatch):
    from mcsm.core.sources import JarInfo

    req = _req(tmp_path)
    job = new_job(req.name)
    threading.Timer(0.15, job.cancel.set).start()
    lookup = lambda t, v: JarInfo(url=f"{fake.base}/files/slow.jar", file_name="server.jar", sha256="00")
    run_create(req, job, lambda j: None, jar_lookup=lookup)
    assert job.state == "cancelled"
    assert not req.target_dir.exists() and not staging_dir(req.target_dir).exists()


def test_run_create_vanilla(fake, tmp_path):
    job = new_job("v")
    req = _req(tmp_path, server_type="vanilla", version="1.21.11")
    run_create(req, job, lambda j: None)
    assert job.state == "done" and (req.target_dir / "server.jar").read_bytes() == VANILLA_JAR


# ---------------- サービス+API ----------------
H = {"Authorization": "Bearer tok"}


@pytest.fixture
def api(fake, tmp_path):
    svc = ServerService(tmp_path / "data" / "servers.json", servers_root=tmp_path / "servers")
    with TestClient(create_app(svc, "tok")) as c:
        c.svc = svc
        c.tmp = tmp_path
        yield c


def _wait_job(c, job_id, t=10):
    end = time.time() + t
    while time.time() < end:
        js = {j["id"]: j for j in c.get("/api/v1/jobs", headers=H).json()["jobs"]}
        if js[job_id]["state"] != "running":
            return js[job_id]
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_api_catalog_java_plan_defaults(api):
    vs = api.get("/api/v1/catalog/paper", headers=H).json()["versions"]
    assert vs[0]["id"] == "26.1.2"
    vs = api.get("/api/v1/catalog/vanilla?snapshots=true", headers=H).json()["versions"]
    assert vs[0] == {"id": "26.1-snapshot-1", "stable": False}
    assert api.get("/api/v1/catalog/forge", headers=H).status_code == 400
    j = api.get("/api/v1/java?version=1.21.11", headers=H).json()
    assert j["required"] == 21 and "download_url" in j
    p = api.post("/api/v1/plan", headers=H, json={"play_style": "plugins", "players": "10"}).json()
    assert p["server_type"] == "paper" and p["reasons"]
    d = api.get("/api/v1/create/defaults", headers=H).json()
    assert d["servers_root"].endswith("servers") and 1 <= d["port"] <= 65535


def test_api_create_end_to_end(api):
    body = {"name": "テスト 鯖", "server_type": "paper", "version": "1.21.11", "port": 25600, "eula": True}
    with api.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": "tok"})
        ws.receive_json()
        r = api.post("/api/v1/servers/create", headers=H, json=body)
        assert r.status_code == 200, r.text
        jid = r.json()["job"]["id"]
        types = set()
        for _ in range(200):
            m = ws.receive_json()
            types.add(m["type"])
            if m["type"] == "job" and m["job"]["state"] != "running":
                break
        assert m["job"]["state"] == "done", m
        assert "job" in types
    assert _wait_job(api, jid)["state"] == "done"
    s = api.get("/api/v1/servers/テスト 鯖", headers=H).json()
    assert s["state"] == "STOPPED" and s["port"] == 25600 and s["info"]["type"] == "paper"
    assert Path(s["dir"]) == api.tmp / "servers" / "テスト 鯖"
    # 同じ名前・同じポートは作成前に止まる
    r = api.post("/api/v1/servers/create", headers=H, json=body)
    assert r.json()["error"] in ("dup_name", "dir_exists")
    r = api.post("/api/v1/servers/create", headers=H, json={**body, "name": "別"})
    assert r.json()["error"] == "dup_port"


@pytest.mark.parametrize(
    "patch,code",
    [
        ({"eula": False}, "eula"),
        ({"name": "a/b"}, "bad_name"),
        ({"server_type": "folia"}, "bad_type"),
        ({"version": ""}, "bad_version"),
        ({"port": 70000}, "bad_port"),
        ({"xmx_mb": 100}, "bad_mem"),
    ],
)
def test_api_create_validation(api, patch, code):
    body = {"name": "x", "server_type": "paper", "version": "1.21.11", "port": 25601, "eula": True, **patch}
    r = api.post("/api/v1/servers/create", headers=H, json=body)
    assert r.status_code == 400 and r.json()["error"] == code, r.text
    assert not (api.tmp / "servers" / "x").exists()


def test_api_create_dir_exists(api):
    d = api.tmp / "servers" / "taken"
    d.mkdir(parents=True)
    (d / "something.txt").write_text("x")
    body = {"name": "taken", "server_type": "paper", "version": "1.21.11", "port": 25602, "eula": True}
    assert api.post("/api/v1/servers/create", headers=H, json=body).json()["error"] == "dir_exists"
    assert (d / "something.txt").exists()  # 既存のものは消さない
    # 空のフォルダなら作れる
    e = api.tmp / "servers" / "empty"
    e.mkdir()
    body = {**body, "name": "empty", "port": 25603}
    jid = api.post("/api/v1/servers/create", headers=H, json=body).json()["job"]["id"]
    assert _wait_job(api, jid)["state"] == "done"


def test_api_create_failure_registers_nothing(api):
    body = {"name": "bad", "server_type": "paper", "version": "1.21.4", "port": 25604, "eula": True}
    jid = api.post("/api/v1/servers/create", headers=H, json=body).json()["job"]["id"]
    j = _wait_job(api, jid)
    assert j["state"] == "error" and "チェックサム" in j["message"]
    assert api.get("/api/v1/servers", headers=H).json() == []
    assert not (api.tmp / "servers" / "bad").exists()
    assert not list((api.tmp / "servers").glob(".*.creating"))


def test_leftover_staging_cleaned_on_start(tmp_path):
    reg = tmp_path / "data" / "servers.json"
    reg.parent.mkdir(parents=True)
    left = tmp_path / "servers" / ".old.creating"
    left.mkdir(parents=True)
    (left / "server.jar.part").write_bytes(b"x")
    (reg.parent / "creating.json").write_text(json.dumps([str(left)]))
    ServerService(reg, servers_root=tmp_path / "servers")
    assert not left.exists()


def test_cancel_unknown_job(api):
    assert api.post("/api/v1/jobs/nope/cancel", headers=H).status_code == 404


def test_pythonpath():
    assert sys.version_info >= (3, 11)


@pytest.mark.skipif(os.name == "nt", reason="偽の java はシェルスクリプト")
def test_find_all_merges_shortcut(tmp_path):
    """Oracle の javapath のような「近道」と本体は1つにまとめ、本体のほうを残す。"""
    home = tmp_path / "jdk-25"
    (home / "bin").mkdir(parents=True)
    body = f"#!/bin/sh\necho '    java.home = {home}' 1>&2\necho 'java version \"25.0.3\"' 1>&2\n"
    real = home / "bin" / "java"
    real.write_text(body)
    short = tmp_path / "javapath" / "java"
    short.parent.mkdir()
    short.write_text(body)
    j17 = tmp_path / "j17"
    j17.write_text("#!/bin/sh\necho 'openjdk version \"17.0.19\"' 1>&2\n")
    for p in (real, short, j17):
        p.chmod(0o755)
    found = javafind.find_all([str(short), str(j17), str(real)])
    assert [(j.major, j.path) for j in found] == [(17, str(j17)), (25, str(real))]
