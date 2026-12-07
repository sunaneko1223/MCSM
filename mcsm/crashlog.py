"""起動に失敗したときに、理由を残して画面に出す(pythonw では何も表示されずに消えてしまうため)。

標準ライブラリだけで書く(PySide6 などの読み込みに失敗した場合でも動くように)。
"""

from __future__ import annotations

import datetime
import os
import sys
import traceback
from pathlib import Path


def _log_dir() -> Path:
    override = os.environ.get("MCSM_HOME")
    if override:
        base = Path(override)
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "MCSM"
    else:
        base = Path.home() / ".config" / "MCSM"
    d = base / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write(kind: str, text: str) -> Path | None:
    """logs/<kind>-error.log に追記して、そのパスを返す。"""
    try:
        p = _log_dir() / f"{kind}-error.log"
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        info = f"Python {sys.version.split()[0]} / {sys.executable}\n"
        with p.open("a", encoding="utf-8") as f:
            f.write(f"===== {stamp} =====\n{info}{text}\n")
        return p
    except OSError:
        return None


def show(title: str, text: str) -> None:
    """Qt を使わずにメッセージを出す(Windows)。それ以外では標準エラーに書く。"""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR
            return
        except (AttributeError, OSError):
            pass
    if sys.stderr is not None:
        print(f"{title}: {text}", file=sys.stderr)


def report(kind: str, label: str) -> None:
    """今処理中の例外を記録して知らせる。except の中で呼ぶ。"""
    tb = traceback.format_exc()
    path = write(kind, tb)
    last = tb.strip().splitlines()[-1] if tb.strip() else "不明なエラー"
    where = f"\n\n詳しい内容は次のファイルに保存しました:\n{path}" if path else ""
    show("MCSM", f"{label}\n\n{last}{where}")


def run_module(module: str, kind: str) -> None:
    """モジュールを実行し、読み込みの失敗も含めて落ちたら記録する(コアの起動に使う)。"""
    import runpy

    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit:
        raise
    except BaseException:
        write(kind, traceback.format_exc())
        raise


if __name__ == "__main__":
    # python -m mcsm.crashlog mcsm.core_main core
    run_module(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "core")
