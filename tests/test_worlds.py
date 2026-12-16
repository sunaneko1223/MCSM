from pathlib import Path

import pytest

from mcsm.core import worlds


@pytest.fixture
def server(tmp_path: Path) -> Path:
    srv = tmp_path / "srv"
    (srv / "world").mkdir(parents=True)
    (srv / "world_nether").mkdir()
    (srv / "server.properties").write_text("level-name=world\n")
    (tmp_path / "other").mkdir()
    return srv


@pytest.mark.parametrize("bad", [".", "..", "../other", "..\\other", "", "a/b", "C:\\Windows"])
def test_world_folders_rejects_names_outside_server(server: Path, bad: str) -> None:
    assert worlds.world_folders(server, bad) == []


def test_delete_world_folders_never_touches_server_or_siblings(server: Path) -> None:
    for bad in (".", "..", "../other"):
        worlds.delete_world_folders(server, bad)
    assert (server / "server.properties").exists()
    assert (server.parent / "other").exists()


def test_delete_world_folders_removes_world_and_dimensions(server: Path) -> None:
    worlds.delete_world_folders(server, "world")
    assert not (server / "world").exists()
    assert not (server / "world_nether").exists()
    assert (server / "server.properties").exists()
