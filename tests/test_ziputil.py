import zipfile
from pathlib import Path

import pytest

from mcsm.core import ziputil


def _zip(tmp_path: Path, names: list[str]) -> Path:
    p = tmp_path / "t.zip"
    with zipfile.ZipFile(p, "w") as z:
        for n in names:
            z.writestr(n, b"x")
    return p


@pytest.mark.parametrize("bad", ["../evil.txt", "/abs.txt", "C:/win.txt", "a/b:stream", "ok/../../x"])
def test_extract_rejects_dangerous_names(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ziputil.ZipError):
        ziputil.extract(_zip(tmp_path, [bad]), tmp_path / "out")


def test_extract_checks_free_space(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: shutil._ntuple_diskusage(10, 10, 0))
    with pytest.raises(ziputil.ZipError):
        ziputil.extract(_zip(tmp_path, ["a.txt"]), tmp_path / "out")


def test_extract_normal(tmp_path: Path) -> None:
    ziputil.extract(_zip(tmp_path, ["w/level.dat", "w/region/r.mca"]), tmp_path / "out")
    assert (tmp_path / "out" / "w" / "region" / "r.mca").read_bytes() == b"x"
