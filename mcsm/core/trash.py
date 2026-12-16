"""フォルダをごみ箱へ移す(設計書 14-6)。Windows は SHFileOperationW(元に戻せる)。"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


class TrashUnavailable(Exception):
    """ごみ箱に移せなかった(この環境に無い・ネットワークドライブなど)。"""


class InUse(Exception):
    """ファイルが使用中などで消せなかった。"""


def send_to_trash(path: Path) -> None:
    path = Path(path).resolve()
    if not path.exists():
        return
    if os.name != "nt":
        raise TrashUnavailable("この環境ではごみ箱が使えません")
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 0x4, 0x10, 0x40, 0x400
    # ごみ箱に入りきらないときに、黙って完全に消されないようにする(Windows が確認を出し、「いいえ」なら中止)
    FOF_WANTNUKEWARNING = 0x4000
    ERROR_CANCELLED = 1223
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(path) + "\0"  # 二重のヌル終端が必要
    op.fFlags = FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        if path.exists() and op.fAnyOperationsAborted and rc in (0, ERROR_CANCELLED):
            raise TrashUnavailable("ごみ箱に入りきらないため、移すのをやめました")
        if path.exists():
            raise InUse(f"ごみ箱に移せませんでした(コード {rc})。ファイルを使っているプログラムを閉じてください。")


def delete_permanently(path: Path) -> None:
    errors: list[str] = []

    def record(_func, p, _exc):
        errors.append(str(p))

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=record)
    else:  # pragma: no cover - 3.11
        shutil.rmtree(path, onerror=record)
    if errors or Path(path).exists():
        raise InUse("一部のファイルを削除できませんでした。使っているプログラムを閉じてください。")
