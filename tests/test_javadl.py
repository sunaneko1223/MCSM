"""Java のダウンロード(Adoptium)。偽のダウンロード元で、展開・確認・置き場所・自動ダウンロードを試す。"""

import asyncio
import hashlib
import io
import os
import sys
import tarfile
import time
from pathlib import Path

import pytest

from mcsm.core import javadl, javafind
from mcsm.core.download import DownloadError
from tests.test_server_types import Fake

pytestmark = pytest.mark.skipif(os.name == "nt", reason="偽の java はシェルスクリプト")


def _java_tgz(major: int, top: str = "jdk-21.0.9+10-jre", evil: bool = False) -> bytes:
    script = f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "{major}.0.9"\' 1>&2; exit 0; fi\nexit 0\n'.encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        ti = tarfile.TarInfo(f"{top}/bin/java")
        ti.size, ti.mode = len(script), 0o755
        t.addfile(ti, io.BytesIO(script))
        if evil:
            e = tarfile.TarInfo("../../evil.txt")
            e.size = 1
            t.addfile(e, io.BytesIO(b"x"))
    return buf.getvalue()


class JFake(Fake):
    def __init__(self) -> None:
        self.bad_sum = False
        self.evil = False
        self.version = "21.0.9+10"
        super().__init__()

    def routes(self) -> dict:
        out = {}
        for m in javadl.CHOICES:
            data = _java_tgz(m, evil=self.evil)
            q = f"/v3/assets/latest/{m}/hotspot?architecture={javadl._arch()}&image_type=jre&os={javadl._os()}&vendor=eclipse"
            out[q] = [
                {
                    "binary": {
                        "package": {
                            "link": f"{self.base}/files/jre{m}.tar.gz",
                            "checksum": "0" * 64 if self.bad_sum else hashlib.sha256(data).hexdigest(),
                            "size": len(data),
                            "name": f"jre{m}.tar.gz",
                        }
                    },
                    "version": {"openjdk_version": self.version if m == 21 else f"{m}.0.1"},
                }
            ]
            out[f"/files/jre{m}.tar.gz"] = data
        return out


@pytest.fixture
def jfake(monkeypatch):
    f = JFake()
    monkeypatch.setattr(javadl, "ADOPTIUM_API", f.base)
    yield f
    f.close()


def test_install_list_and_replace(jfake, tmp_path):
    root = tmp_path / "java"
    i = javadl.install(21, root)
    assert i["major"] == 21 and i["version"] == "21.0.9+10" and Path(i["path"]).is_file()
    assert Path(i["path"]) == root / "21" / "bin" / "java"  # 1段フォルダを外して置く
    assert [x["major"] for x in javadl.list_installed(root)] == [21]
    # 見つけるときに含まれる
    javafind.MANAGED_ROOT = str(root)
    try:
        assert any(j.major == 21 and j.path == i["path"] for j in javafind.find_all())
    finally:
        javafind.MANAGED_ROOT = None
    jfake.version = "21.0.10+7"
    assert javadl.install(21, root)["version"] == "21.0.10+7"  # 入れ替え
    assert sorted(p.name for p in root.iterdir()) == ["21"]  # 作業用のフォルダは残らない
    assert javadl.is_managed(root, i["path"]) == 21 and javadl.is_managed(root, "/usr/bin/java") is None
    javadl.remove(root, 21)
    assert javadl.list_installed(root) == []
    with pytest.raises(DownloadError):
        javadl.remove(root, 17)


def test_bad_checksum_and_evil_archive(jfake, tmp_path):
    root = tmp_path / "java"
    jfake.bad_sum = True
    with pytest.raises(DownloadError, match="チェックサム"):
        javadl.install(21, root)
    assert not (root / "21").exists()
    jfake.bad_sum, jfake.evil = False, True
    with pytest.raises(DownloadError):
        javadl.install(21, root)
    assert not (root / "21").exists() and not (tmp_path / "evil.txt").exists()


def _svc(tmp_path):
    from mcsm.core.command import LaunchConfig
    from mcsm.services.server_service import ServerService

    fake = str(Path(__file__).parent / "fake_server.py")
    svc = ServerService(
        tmp_path / "app" / "servers.json",
        servers_root=tmp_path / "servers",
        cmd_factory=lambda: [sys.executable, fake, "normal", "0"],
        precheck_fn=lambda: [],
        backups_root=tmp_path / "bk",
    )
    d = tmp_path / "servers" / "鯖"
    d.mkdir(parents=True)
    svc.add_server("鯖", d, LaunchConfig(java_path=str(tmp_path / "nai" / "java")))
    return svc


def test_service_auto_download_then_start(jfake, tmp_path, monkeypatch):
    from mcsm.core import sources

    monkeypatch.setattr(sources, "required_java_for", lambda t, v: 21)
    svc = _svc(tmp_path)
    assert svc.java_root == tmp_path / "java"  # servers と同じ場所の java
    assert svc.java_config() == {"auto_download": False}  # はじめは OFF
    svc.set_java_config(True)
    m = svc._managers["鯖"]

    async def go():
        warns = await svc.start("鯖")
        assert warns and warns[0].code == "java_downloading"
        for _ in range(200):
            await asyncio.sleep(0.05)
            if m.state.value == "RUNNING":
                break
        assert m.state.value == "RUNNING"
        assert m.launch.java_path == str(tmp_path / "java" / "21" / "bin" / "java")
        lst = await svc.java_list()
        assert lst["managed"][0]["used_by"] == ["鯖"] and lst["auto_download"]
        with pytest.raises(Exception, match="使っているので"):
            svc.delete_java(21)
        await m.stop()

    asyncio.run(go())


def test_api_java_endpoints(jfake, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from mcsm.api.local_api import create_app

    svc = _svc(tmp_path)
    H = {"Authorization": "Bearer t"}
    with TestClient(create_app(svc, "t")) as c:
        assert c.put("/api/v1/java/config", json={"auto_download": True}, headers=H).json() == {"auto_download": True}
        assert c.get("/api/v1/java?version=1.21.11&type=paper", headers=H).json()["auto_download"] is True
        assert c.post("/api/v1/java/download", json={"major": 12}, headers=H).status_code == 400
        job = c.post("/api/v1/java/download", json={"major": 17}, headers=H).json()["job"]
        for _ in range(100):
            j = next(x for x in c.get("/api/v1/jobs", headers=H).json()["jobs"] if x["id"] == job["id"])
            if j["state"] != "running":
                break
            time.sleep(0.05)
        assert j["state"] == "done" and j["result"]["major"] == 17 and j["result"]["path"].endswith("17/bin/java")
        lst = c.get("/api/v1/java/installs", headers=H).json()
        assert [i["major"] for i in lst["managed"]] == [17] and lst["managed"][0]["used_by"] == []
        assert c.delete("/api/v1/java/17", headers=H).json() == {"ok": True}
        assert c.get("/api/v1/java/installs", headers=H).json()["managed"] == []


def test_download_major():
    from mcsm.services.server_service import ServerService

    assert ServerService._download_major(16) == 17 and ServerService._download_major(21) == 21
    assert ServerService._download_major(None) == 21 and ServerService._download_major(8) == 8
