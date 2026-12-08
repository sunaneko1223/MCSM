"""統合版公式サーバー(BDS)のアップデート(設計: 2026-12-07 の画面案)。

公式の ZIP を展開して、サーバーのフォルダに上書きする。残すもの(ユーザー指定):
worlds・server.properties・allowlist.json・permissions.json・自分で入れたパック・config。
ZIP にないファイル(自分で入れたパックなど)は触らないので、そのまま残る。
"""

from __future__ import annotations

import os
import shutil
import threading
import zipfile
from pathlib import Path

KEEP_FILES = {"server.properties", "allowlist.json", "whitelist.json", "permissions.json"}
KEEP_DIRS = {"worlds", "config", ".manager"}


class UpdateError(Exception):
    pass


def vkey(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return ()


def newer(latest: str, current: str) -> bool:
    a, b = vkey(latest), vkey(current)
    return bool(a) and bool(b) and a > b


def check_zip(zpath: Path, exe_name: str) -> None:
    try:
        with zipfile.ZipFile(zpath) as z:
            names = {n.replace("\\", "/") for n in z.namelist()}
            ok = z.testzip() is None and exe_name in names
    except (OSError, zipfile.BadZipFile):
        ok = False
    if not ok:
        raise UpdateError(f"ダウンロードした ZIP が壊れているか、{exe_name} が入っていませんでした。時間をおいて試してください。")


def _kept(rel: Path) -> bool:
    parts = rel.parts
    return (len(parts) == 1 and parts[0] in KEEP_FILES) or (parts and parts[0] in KEEP_DIRS)


def apply_zip(zpath: Path, server_dir: Path, exe_name: str, cancel: threading.Event | None = None) -> int:
    """ZIP の中身をサーバーのフォルダに上書きする(残すものは飛ばす)。上書きしたファイルの数を返す。"""
    from .ziputil import extract

    server_dir = Path(server_dir)
    tmp = server_dir / ".manager" / "update"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        extract(zpath, tmp, cancel=cancel)
        if not (tmp / exe_name).is_file():
            raise UpdateError(f"{exe_name} が見つかりませんでした")
        n = 0
        for src in sorted(tmp.rglob("*")):
            if not src.is_file():
                continue
            rel = src.relative_to(tmp)
            dest = server_dir / rel
            if _kept(rel) and dest.exists():
                continue  # 新しいサーバーで初めて作るもの(なければ入れる)以外は残す
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".mcsm-new")
            shutil.copy2(src, part)
            os.replace(part, dest)
            n += 1
        exe = server_dir / exe_name
        if os.name != "nt":
            exe.chmod(exe.stat().st_mode | 0o111)
        return n
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
