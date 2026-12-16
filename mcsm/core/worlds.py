"""ワールドの一覧・取り込み・書き出し・作り直し(設計書 15-2)。"""

from __future__ import annotations

import os
import shutil
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path

from .creator import folder_name_problem
from .ziputil import Cancelled, ZipError, dir_size, extract, make_zip, safe_members

SUFFIXES = ("_nether", "_the_end")


class WorldError(Exception):
    pass


def is_world(p: Path) -> bool:
    return p.is_dir() and (p / "level.dat").is_file()


def world_folders(server_dir: Path, name: str) -> list[Path]:
    """そのワールドに属するフォルダ(本体+Paper旧形式のネザー/エンド)。"""
    # 「.」「..」やパスが来ても、サーバーのフォルダ直下のフォルダ以外は返さない(消す処理もここを通る)
    if not name or name in (".", "..") or any(c in name for c in "/\\:"):
        return []
    base = server_dir / name
    out = [base] if base.is_dir() else []
    for s in SUFFIXES:
        p = server_dir / f"{name}{s}"
        if p.is_dir():
            out.append(p)
    return out


def list_worlds(server_dir: Path, level_name: str) -> list[dict]:
    names = sorted(p.name for p in Path(server_dir).iterdir() if is_world(p)) if Path(server_dir).is_dir() else []
    bases = [n for n in names if not any(n.endswith(s) and n[: -len(s)] in names for s in SUFFIXES)]
    if level_name and level_name not in bases:
        bases.insert(0, level_name)  # まだ生成されていない(初回起動前)
    out = []
    for n in bases:
        folders = world_folders(server_dir, n)
        size = sum(dir_size(f) for f in folders)
        mtime = max((f.stat().st_mtime for f in folders), default=None)
        out.append(
            {
                "name": n,
                "active": n == level_name,
                "exists": bool(folders),
                "size": size,
                "mtime": mtime,
                "parts": [f.name for f in folders],
            }
        )
    return out


def find_level_root_in_zip(zip_path: Path) -> str:
    """zip の中で level.dat がある場所(""=直下 / "world" など)。1段より深くは探さない。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [i.filename.replace("\\", "/") for i in safe_members(zf)]
    except zipfile.BadZipFile as e:
        raise WorldError("zipファイルが壊れているか、zipではありません") from e
    except ZipError as e:
        raise WorldError(str(e)) from e
    if "level.dat" in names:
        return ""
    cands = sorted({n[: -len("/level.dat")] for n in names if n.endswith("/level.dat") and n.count("/") == 1})
    if not cands:
        raise WorldError("zipの中にワールド(level.dat)が見つかりませんでした")
    return cands[0]


def find_level_root_in_dir(folder: Path) -> Path:
    if (folder / "level.dat").is_file():
        return folder
    cands = sorted(p for p in folder.iterdir() if is_world(p)) if folder.is_dir() else []
    if not cands:
        raise WorldError("フォルダの中にワールド(level.dat)が見つかりませんでした")
    return cands[0]


def import_world(
    server_dir: Path,
    source: Path,
    new_name: str,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> None:
    prob = folder_name_problem(new_name)
    if prob:
        raise WorldError(prob)
    target = server_dir / new_name
    if target.exists():
        raise WorldError(f"「{new_name}」というフォルダがすでにあります。別の名前にしてください")
    staging = server_dir / f".{new_name}.importing"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        if source.is_dir():
            root = find_level_root_in_dir(source)
            total = dir_size(root) or 1
            done = [0]

            def copy(src, dst):
                if cancel is not None and cancel.is_set():
                    raise KeyboardInterrupt
                shutil.copy2(src, dst)
                done[0] += os.path.getsize(src)
                if progress:
                    progress(done[0], total)

            try:
                shutil.copytree(root, staging, copy_function=copy, symlinks=False)
            except KeyboardInterrupt:
                raise Cancelled() from None
        else:
            prefix = find_level_root_in_zip(source)
            extract(source, staging, prefix=prefix, progress=progress, cancel=cancel)
        if not (staging / "level.dat").is_file():
            raise WorldError("取り込んだ中身にワールド(level.dat)がありませんでした")
        (staging / "session.lock").unlink(missing_ok=True)  # 別のサーバーのロックが残っていると起動できない
        os.replace(staging, target)
    except ZipError as e:
        raise WorldError(str(e)) from e
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def export_world(
    server_dir: Path,
    name: str,
    out_zip: Path,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> int:
    folders = world_folders(server_dir, name)
    if not folders:
        raise WorldError("そのワールドはまだありません(一度も起動していません)")
    skip = lambda rel: rel.name == "session.lock"
    return make_zip([(f, f.name) for f in folders], out_zip, skip=skip, progress=progress, cancel=cancel)


def delete_world_folders(server_dir: Path, name: str) -> None:
    for f in world_folders(server_dir, name):
        shutil.rmtree(f)
