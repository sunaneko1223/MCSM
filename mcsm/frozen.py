"""インストーラー版(PyInstaller で固めた MCSM.exe)と、Python で動かすとき(MCSM.bat・開発)の違いをまとめる。

インストーラー版は1つのフォルダに次の2つが入る:
- MCSM.exe     画面(窓あり)。--core でコア、--tray でトレイにしまって起動
- mcsm-mcp.exe AIアプリ用の MCP サーバー(標準入出力を使うので、コンソール用)
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    return Path(sys.executable).parent


def _pythonw() -> str:
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return str(pyw) if pyw.exists() else str(exe)


def _exe(name: str) -> str:
    return str(app_dir() / (name + (".exe" if sys.platform == "win32" else "")))


def gui_command(*args: str) -> list[str]:
    if is_frozen():
        return [_exe("MCSM"), *args]
    return [_pythonw(), "-m", "mcsm.app", *args]


def core_command() -> list[str]:
    if is_frozen():
        return [_exe("MCSM"), "--core"]
    # 読み込みの失敗も logs/core-error.log に残るよう、crashlog 経由で起動する
    return [_pythonw(), "-m", "mcsm.crashlog", "mcsm.core_main", "core"]


def mcp_command(client: str) -> tuple[str, list[str]]:
    if is_frozen():
        return _exe("mcsm-mcp"), ["--client", client]
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")
    return str(exe), ["-m", "mcsm.mcp_server", "--client", client]


MUTEX = "MCSM-Running"  # インストーラーが「MCSM を終了してから」と案内するため(画面とコアが持つ)
_mutex = None


def hold_mutex() -> None:
    global _mutex
    if sys.platform != "win32" or _mutex is not None:
        return
    try:
        import ctypes

        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX)
    except (AttributeError, OSError):
        pass


SETUP_MUTEX = "MCSM-Setup"  # インストーラーが動いている間だけある(MCSM.iss の SetupMutex)


def setup_running() -> bool:
    """更新中なら True。mcsm-mcp.exe はすぐ終わって、ファイルの入れ替えを邪魔しない。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        k = ctypes.windll.kernel32
        h = k.OpenMutexW(0x00100000, False, SETUP_MUTEX)  # SYNCHRONIZE
    except (AttributeError, OSError):
        return False
    if not h:
        return False
    k.CloseHandle(h)
    return True
