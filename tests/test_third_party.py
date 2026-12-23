import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("third_party", Path(__file__).parents[1] / "packaging" / "third_party.py")
third_party = importlib.util.module_from_spec(spec)
spec.loader.exec_module(third_party)


def test_lists_bundled_parts_with_full_texts():
    text = third_party.build(["fastapi.routing", "PySide6\\Qt6Core.dll", "_cffi_backend.cp312-win_amd64.pyd", "mcsm.app", "json"])
    for name in ("Python ", "fastapi ", "cffi ", "PySide6_Essentials ", "LGPL-3.0 ", "GPL-3.0 "):
        assert f"===== {name}" in text
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in text and "Commercial Qt" not in text
    assert "===== mcsm" not in text and "===== uvicorn" not in text  # 入れていない部品は載せない


def test_stops_when_a_part_has_no_license(monkeypatch):
    monkeypatch.setattr(third_party, "_license_texts", lambda _d: [])
    with pytest.raises(SystemExit, match="fastapi"):
        third_party.build(["fastapi"])


def test_no_mojang_textures_are_bundled():
    from mcsm.ui.create_wizard import bundled_logo

    assert bundled_logo("vanilla") is None and bundled_logo("bds") is None
    assert bundled_logo("paper") is not None
