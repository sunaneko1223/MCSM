"""バックアップの作成・一覧・復元(設計書 15-4)。

zip の中身はサーバーフォルダ全体(作り直せるものを除く)+ mcsm-backup.json(情報)。
一覧を速く出すため、同じ情報を zip の横に .json でも置く。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from .ziputil import ZipError, extract, make_zip, safe_members

META_NAME = "mcsm-backup.json"
EXCLUDE_TOP = {"server.jar", "libraries", "versions", "cache", "logs", "crash-reports", "bundler"}
EXCLUDE_ANY_SUFFIX = (".tmp", ".part")
KINDS = {"manual": "手動", "auto": "自動", "pre_restore": "復元前", "pre_reset": "作り直し前", "pre_update": "アップデート前"}


class BackupError(Exception):
    pass


def default_backups_root() -> Path:
    override = os.environ.get("MCSM_BACKUPS_ROOT")
    if override:
        return Path(override)
    if os.name == "nt":
        return Path(r"C:\MCSM\backups")
    return Path.home() / "MCSM" / "backups"


def _skip(rel: Path) -> bool:
    parts = rel.parts
    if not parts:
        return False
    if parts[0] in EXCLUDE_TOP:
        return True
    if parts[0] == ".manager" and rel.name == "server.pid":
        return True
    if rel.name == "session.lock":
        return True
    return rel.name.endswith(EXCLUDE_ANY_SUFFIX)


def create(
    server_dir: Path,
    dest_dir: Path,
    kind: str = "manual",
    note: str = "",
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> dict:
    t0 = time.monotonic()
    now = _dt.datetime.now()
    stem = now.strftime("%Y%m%d-%H%M%S")
    out = dest_dir / f"{stem}.zip"
    i = 1
    while out.exists():
        out = dest_dir / f"{stem}-{i}.zip"
        i += 1
    meta = {
        "id": out.stem,
        "created_at": now.timestamp(),
        "kind": kind if kind in KINDS else "manual",
        "note": note.replace("\n", " ")[:200],
        "server_dir": str(server_dir),
    }
    size = make_zip(
        [(server_dir, "")],
        out,
        skip=_skip,
        extra={META_NAME: json.dumps(meta, ensure_ascii=False).encode()},
        progress=progress,
        cancel=cancel,
    )
    meta["size"] = size
    meta["duration_s"] = round(time.monotonic() - t0, 1)  # かかった時間(設計書 18-4。横の記録だけに残す)
    _write_meta(out, meta)
    return meta


def _meta_path(zip_path: Path) -> Path:
    return zip_path.with_suffix(".json")


def _write_meta(zip_path: Path, meta: dict) -> None:
    p = _meta_path(zip_path)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def list_backups(dest_dir: Path) -> list[dict]:
    if not dest_dir.is_dir():
        return []
    out = []
    for z in dest_dir.glob("*.zip"):
        try:
            meta = json.loads(_meta_path(z).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {"id": z.stem, "created_at": z.stat().st_mtime, "kind": "manual", "note": ""}
        meta["id"] = z.stem
        meta["size"] = z.stat().st_size
        meta["kind_label"] = KINDS.get(meta.get("kind", "manual"), "手動")
        out.append(meta)
    return sorted(out, key=lambda m: m.get("created_at", 0), reverse=True)


def path_of(dest_dir: Path, backup_id: str) -> Path:
    if not backup_id or "/" in backup_id or "\\" in backup_id or ".." in backup_id:
        raise BackupError("バックアップの指定が正しくありません")
    p = dest_dir / f"{backup_id}.zip"
    if not p.is_file():
        raise BackupError("そのバックアップは見つかりません")
    return p


def set_note(dest_dir: Path, backup_id: str, note: str) -> None:
    z = path_of(dest_dir, backup_id)
    metas = {m["id"]: m for m in list_backups(dest_dir)}
    meta = metas[backup_id]
    meta["note"] = note.replace("\n", " ")[:200]
    meta.pop("kind_label", None)
    _write_meta(z, meta)


def verify(zip_path: Path) -> None:
    """復元の前に、zip が壊れていないかを確かめる(B2)。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            safe_members(zf)
            bad = zf.testzip()
    except (zipfile.BadZipFile, OSError) as e:
        raise BackupError("バックアップのファイルが壊れています") from e
    except ZipError as e:
        raise BackupError(str(e)) from e
    if bad is not None:
        raise BackupError(f"バックアップのファイルが壊れています({bad})")


def restore(
    server_dir: Path,
    zip_path: Path,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """展開 → 入れ替え。途中で失敗したら元に戻す(B1)。作り直せるもの(server.jar等)はそのまま残す。"""
    verify(zip_path)
    parent = server_dir.parent
    staging = parent / f".{server_dir.name}.restoring"
    old = parent / f".{server_dir.name}.restore-old"
    for p in (staging, old):
        shutil.rmtree(p, ignore_errors=True)
    try:
        extract(zip_path, staging, progress=progress, cancel=cancel)
        (staging / META_NAME).unlink(missing_ok=True)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    moved_out: list[str] = []
    moved_in: list[str] = []
    try:
        old.mkdir()
        for p in list(server_dir.iterdir()):
            if _skip(Path(p.name)) or (p.name == ".manager" and not (staging / ".manager").exists()):
                continue
            os.replace(p, old / p.name)
            moved_out.append(p.name)
        for p in list(staging.iterdir()):
            os.replace(p, server_dir / p.name)
            moved_in.append(p.name)
    except BaseException:
        # 元に戻す
        for n in moved_in:
            src = server_dir / n
            if src.exists():
                shutil.rmtree(src) if src.is_dir() else src.unlink()
        for n in moved_out:
            os.replace(old / n, server_dir / n)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)


def delete(dest_dir: Path, backup_id: str, remover: Callable[[Path], None]) -> None:
    z = path_of(dest_dir, backup_id)
    remover(z)
    _meta_path(z).unlink(missing_ok=True)
