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


def lock_private_dir(path: Path, marker_dir: Path) -> bool:
    """MCSM の置き場所(サーバー・Java・バックアップ)を、自分と管理者と SYSTEM だけが書けるようにする(Windows)。

    C:\\ の直下に作ったフォルダは、ほかのユーザーも書き換えられることが多い。java.exe や
    バックアップを差し替えられると、そのユーザーのプログラムを自分の権限で動かしてしまう。
    一度うまくいったフォルダは印を付けて、次からは何もしない(中のファイルが多いと時間がかかるため)。
    """
    if os.name != "nt":
        return False
    import hashlib
    import subprocess

    from .precheck import no_window_flags

    path = Path(path)
    marker = marker_dir / "acl" / hashlib.sha256(os.path.normcase(str(path.resolve())).encode()).hexdigest()[:16]
    if marker.exists():
        return True
    path.mkdir(parents=True, exist_ok=True)
    sid = user_sid()
    if not sid:
        return False
    grant = ["/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"]
    # まずフォルダそのもの。ほかのユーザーが先に作ったフォルダは、持ち主がその人なので変えられない(失敗として扱う)
    r = subprocess.run(["icacls", str(path), *grant, "/Q"], capture_output=True, text=True, timeout=60, creationflags=no_window_flags())
    if r.returncode != 0:
        return False
    # 中のファイルにも広げる。動いているサーバーが使っているファイルは失敗することがあるが、
    # フォルダの設定はもう済んでいて、新しいファイルはそれを引き継ぐので、うまくいったものとする
    subprocess.run(
        # path\* は中身だけ(フォルダそのものに /reset をかけると、上で外した継承が戻ってしまう)
        ["icacls", str(Path(path) / "*"), "/reset", "/T", "/C", "/Q"],
        capture_output=True,
        text=True,
        timeout=600,
        creationflags=no_window_flags(),
    )
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(path), encoding="utf-8")
    return True


def user_sid() -> str:
    import re
    import subprocess

    from .precheck import no_window_flags

    try:
        out = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=10, creationflags=no_window_flags()
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"S-1-5-[0-9-]+", out)
    return m.group(0) if m else ""
