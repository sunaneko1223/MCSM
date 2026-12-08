"""PCにログインしたらMCSMを起動する(設計書 17-4)。Windows専用。

現在のユーザーの「スタートアップ」(HKCU\\...\\Run)に登録する。管理者権限はいらない。
自動起動のときは窓を出さず、トレイにしまった状態で起動する(--tray)。
"""

from __future__ import annotations

import os
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "MCSM"


class Registry:
    """登録先(テストでは差し替える)。"""

    def get(self) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                v, _t = winreg.QueryValueEx(k, VALUE_NAME)
                return str(v)
        except OSError:
            return None

    def set(self, value: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, value)

    def delete(self) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, VALUE_NAME)
        except FileNotFoundError:
            pass


def supported() -> bool:
    return os.name == "nt"


def command_line(executable: str | None = None) -> str:
    """登録するコマンド。窓のない pythonw.exe で、トレイにしまって起動する。"""
    from .frozen import gui_command, is_frozen

    if executable is None or is_frozen():
        return " ".join(f'"{a}"' if i == 0 else a for i, a in enumerate(gui_command("--tray")))
    exe = Path(executable)
    pyw = exe.with_name("pythonw.exe")
    if pyw.exists():
        exe = pyw
    return f'"{exe}" -m mcsm.app --tray'


def is_enabled(reg: Registry | None = None) -> bool:
    return (reg or Registry()).get() is not None


def set_enabled(on: bool, reg: Registry | None = None, executable: str | None = None) -> None:
    reg = reg or Registry()
    if on:
        reg.set(command_line(executable))
    else:
        reg.delete()


def repair(reg: Registry | None = None, executable: str | None = None) -> bool:
    """登録してあるのに中身が今のMCSMと違う(フォルダを動かしたなど)なら直す。直したら True。"""
    reg = reg or Registry()
    cur = reg.get()
    want = command_line(executable)
    if cur is not None and cur != want:
        reg.set(want)
        return True
    return False
