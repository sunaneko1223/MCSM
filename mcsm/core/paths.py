"""アプリのデータ置き場(設計書 第5章)。"""

from __future__ import annotations

import os
from pathlib import Path


def app_data_dir() -> Path:
    """Windows: %APPDATA%\\MCSM。他OS(開発・テスト用): ~/.config/MCSM。環境変数 MCSM_HOME で上書き可。"""
    override = os.environ.get("MCSM_HOME")
    if override:
        base = Path(override)
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "MCSM"
    else:
        base = Path.home() / ".config" / "MCSM"
    base.mkdir(parents=True, exist_ok=True)
    return base
