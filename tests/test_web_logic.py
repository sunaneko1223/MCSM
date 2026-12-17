import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node がない")
def test_web_logic() -> None:
    # Node 21 からはフォルダでなく形で渡す
    r = subprocess.run(["node", "--test", "tests/web/*.test.js"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


def test_web_files_are_small_and_flat() -> None:
    for p in (ROOT / "mcsm" / "web").iterdir():
        assert p.is_file(), f"{p.name}: サブフォルダは出せない"
        if p.suffix in (".js", ".css") and p.name != "app.js":  # 古い app.js は Task 13 で消す
            assert len(p.read_text(encoding="utf-8").splitlines()) <= 800, p.name
