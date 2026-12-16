"""zip の安全な作成と展開(設計書 15-5 W2)。

- 展開時: フォルダの外へ出るパス・絶対パス・シンボリックリンクは拒否
- 展開時: 合計サイズとファイル数に上限(zip爆弾対策)
- 作成時: 一時ファイルに書いて、完成したら置き換える
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath

MAX_TOTAL_BYTES = 50 * 1024**3  # 50GB
MAX_FILES = 500_000


class ZipError(Exception):
    pass


class Cancelled(Exception):
    pass


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def safe_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_FILES:
        raise ZipError("zipの中のファイルが多すぎます")
    total = 0
    for i in infos:
        name = i.filename.replace("\\", "/")
        p = PurePosixPath(name)
        # 「:」はドライブ名と NTFS の代替ストリーム(a.txt:x)を防ぐ
        if name.startswith("/") or ":" in name or ".." in p.parts:
            raise ZipError(f"zipの中に危険なパスがあります: {i.filename}")
        mode = (i.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise ZipError(f"zipの中にリンクがあります: {i.filename}")
        total += i.file_size
        if total > MAX_TOTAL_BYTES:
            raise ZipError("展開後のサイズが大きすぎます")
    return infos


def total_size(zf: zipfile.ZipFile) -> int:
    return sum(i.file_size for i in zf.infolist())


def extract(
    zip_path: Path,
    dest: Path,
    prefix: str = "",
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """prefix(zip内のフォルダ)以下だけを dest に展開する。"""
    prefix = prefix.strip("/")
    with zipfile.ZipFile(zip_path) as zf:
        infos = safe_members(zf)
        chosen = []
        for i in infos:
            name = i.filename.replace("\\", "/")
            if prefix:
                if not (name == prefix + "/" or name.startswith(prefix + "/")):
                    continue
                rel = name[len(prefix) + 1 :]
            else:
                rel = name
            if rel:
                chosen.append((i, rel))
        total = sum(i.file_size for i, _ in chosen) or 1
        done = 0
        dest.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(dest).free < total:
            raise ZipError("展開する先のドライブの空きが足りません")
        root = dest.resolve()
        for i, rel in chosen:
            _check_cancel(cancel)
            target = (dest / rel).resolve()
            if root != target and root not in target.parents:
                raise ZipError(f"zipの中に危険なパスがあります: {i.filename}")
            if i.is_dir() or rel.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(i) as src, open(target, "wb") as out:
                while True:
                    _check_cancel(cancel)
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)


def iter_files(root: Path, skip: Callable[[Path], bool] | None = None) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if not (skip and skip((d / n).relative_to(root)))]
        for f in filenames:
            p = d / f
            rel = p.relative_to(root)
            if skip and skip(rel):
                continue
            if p.is_symlink():
                continue
            yield p


def make_zip(
    sources: list[tuple[Path, str]],
    out: Path,
    skip: Callable[[Path], bool] | None = None,
    extra: dict[str, bytes] | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> int:
    """sources = [(フォルダ, zip内の名前)]。完成した zip のサイズを返す。"""
    files: list[tuple[Path, str]] = []
    for folder, arc_root in sources:
        for p in iter_files(folder, skip):
            rel = p.relative_to(folder).as_posix()
            files.append((p, f"{arc_root}/{rel}" if arc_root else rel))
    total = sum(_size(p) for p, _ in files) or 1
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    done = 0
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            for name, data in (extra or {}).items():
                zf.writestr(name, data)
            for p, arc in files:
                _check_cancel(cancel)
                try:
                    zf.write(p, arc)
                except FileNotFoundError:
                    continue  # 途中で消えたファイル(ログの回転など)は飛ばす
                done += _size(p)
                if progress:
                    progress(done, total)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return out.stat().st_size


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def dir_size(root: Path) -> int:
    return sum(_size(p) for p in iter_files(root)) if root.is_dir() else 0
