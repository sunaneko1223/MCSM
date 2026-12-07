"""コアの起動と待ち合わせ。GUIの重い部品(PySide6・httpx)を読み込む前に使えるよう、標準ライブラリだけで書く。

起動を速く見せるため、app.py はまずここでコアの起動を始め、そのあいだに画面の準備を進める。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .core.paths import app_data_dir


class CoreUnavailable(Exception):
    pass


@dataclass
class CoreInfo:
    port: int
    token: str


def read_core_info(data_dir: Path) -> CoreInfo | None:
    try:
        d = json.loads((data_dir / "core.json").read_text(encoding="utf-8"))
        return CoreInfo(int(d["port"]), str(d["token"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_core_info_pid(data_dir: Path) -> int | None:
    """core.json に記録されたコアのPIDが、まだ生きていればそのPIDを返す。"""
    try:
        pid = int(json.loads((data_dir / "core.json").read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    import psutil  # 失敗したときだけ使うので、ここで読み込む

    return pid if psutil.pid_exists(pid) else None


def healthy(info: CoreInfo, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info.port}/api/v1/health", timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def launch_core() -> None:
    """GUIとは独立したプロセスとしてコアを起動する(GUIを閉じてもコアは残る)。"""
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    exe = sys.executable
    if os.name == "nt":
        # 窓のないpythonw.exeで起動する(python.exe + DETACHED_PROCESS だと、venvの起動ランチャーが
        # 空のコンソール窓を作ってしまう)。DETACHEDは使わず、新しいプロセスグループで独立させる
        pyw = Path(exe).with_name("pythonw.exe")
        if pyw.exists():
            exe = str(pyw)
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    # 読み込みの失敗も logs/core-error.log に残るよう、crashlog 経由で起動する
    subprocess.Popen([exe, "-m", "mcsm.crashlog", "mcsm.core_main", "core"], **kwargs)


class CoreStarter:
    """start() でコアの起動を始め(すでに動いていれば何もしない)、wait() で準備ができるまで待つ。"""

    def __init__(self) -> None:
        self.data = app_data_dir()
        self.info: CoreInfo | None = None
        self.launched = False
        self.started_at = 0.0

    def start(self) -> None:
        self.started_at = time.monotonic()
        info = read_core_info(self.data)
        if info and healthy(info, timeout=0.5):
            self.info = info  # すでに動いている(GUIだけ閉じていた場合)
            return
        launch_core()
        self.launched = True

    def poll(self) -> CoreInfo | None:
        """準備ができていれば接続情報を返す。まだなら None。"""
        if self.info is None:
            info = read_core_info(self.data)
            if info and healthy(info, timeout=0.5):
                self.info = info
        return self.info

    def wait(self, timeout: float = 15.0, tick: Callable[[float], None] | None = None) -> CoreInfo:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.poll():
                return self.info  # type: ignore[return-value]
            if tick:
                tick(time.monotonic() - self.started_at)
            time.sleep(0.1)
        raise self.failure()

    def failure(self) -> CoreUnavailable:
        stale = read_core_info_pid(self.data)
        if stale is not None:
            return CoreUnavailable(
                f"前回のコア(PID {stale})が応答しないまま残っています。\n"
                "タスクマネージャーの「詳細」タブで、そのPIDのpythonw.exe(またはpython.exe)を終了してから、もう一度起動してください。\n"
                "※動いているMinecraftサーバー(java.exe)は止まりません。"
            )
        err = self.data / "logs" / "core-error.log"
        tail = ""
        try:
            lines = err.read_text(encoding="utf-8").strip().splitlines()
            if lines and err.stat().st_mtime >= time.time() - 60:
                tail = "\n\n" + lines[-1]
        except OSError:
            pass
        return CoreUnavailable("コアを起動できませんでした。" + tail + "\n\nログ: %APPDATA%\\MCSM\\logs\\core.log と core-error.log")


def ensure_core(timeout: float = 15.0) -> CoreInfo:
    s = CoreStarter()
    s.start()
    return s.wait(timeout)
