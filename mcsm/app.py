"""GUIの起動。コアが動いていなければ起動して接続する。

python -m mcsm.app

速く見せるための順番:
1. まずコアの起動を始める(重い部品を読み込む前。コアは別プロセスなので、ここから並行して進む)
2. 起動中の窓を出して、何%まで進んだかを見せる
3. そのあいだに画面の部品を読み込み、コアの準備ができたらメイン画面を出す
"""

from __future__ import annotations

import math
import os
import sys
import time

from .corestart import CoreStarter, CoreUnavailable

CORE_TIMEOUT = 15.0


def _set_app_id() -> None:
    if os.name == "nt":
        # タスクバーにPythonではなくMCSMのアイコンを出すため、アプリのIDを設定する
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MCSM.App")
        except (AttributeError, OSError):
            pass


GUI_KEY = "MCSM-GUI"  # 2つ目のMCSMを開こうとしたら、1つ目の窓を出す(トレイ常駐で二重に開かないように)


def _already_open() -> bool:
    """すでにMCSMの画面が開いていれば、その窓を前に出すよう頼んで True。"""
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(GUI_KEY)
    if not sock.waitForConnected(300):
        return False
    sock.write(b"show")
    sock.waitForBytesWritten(300)
    sock.disconnectFromServer()
    return True


def _listen_for_second(window) -> object:
    from PySide6.QtNetwork import QLocalServer

    QLocalServer.removeServer(GUI_KEY)  # 前回落ちて残った名前を片付ける
    srv = QLocalServer()
    if not srv.listen(GUI_KEY):
        return srv

    def on_conn() -> None:
        c = srv.nextPendingConnection()
        if c is not None:
            c.disconnected.connect(c.deleteLater)
            window.show_window()

    srv.newConnection.connect(on_conn)
    return srv


def main() -> int:
    from .frozen import hold_mutex

    hold_mutex()
    tray_start = "--tray" in sys.argv  # ログイン時の自動起動(設計書 17-4)。窓を出さずトレイで起動する
    starter = CoreStarter()
    starter.start()  # ① コアの起動を先に始める

    _set_app_id()
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .ui import theme

    app = QApplication.instance() or QApplication(sys.argv)
    if _already_open():
        return 0
    app.setApplicationName("MCSM")
    app.setWindowIcon(theme.app_icon())
    app.setStyle("Fusion")
    from .ui import appearance

    appearance.apply(app, appearance.load())  # カスタマイズ(テーマ・色・フォントなど)

    from .ui.splash import Splash

    splash = Splash()  # ② 起動中の窓(トレイで起動するときは出さない)
    splash.center()
    if not tray_start:
        splash.show()
    splash.step(5, "画面を準備しています")

    from .ui.client import CoreClient  # ③ 画面の部品(重い)
    from .ui.main_window import MainWindow

    splash.step(40, "コアに接続しています" if starter.info else "コアを起動しています")

    def tick(elapsed: float) -> None:
        # コアの起動時間は環境で違うので、40%→88%へだんだん近づける(止まって見えないように)
        splash.step(40 + int(48 * (1 - math.exp(-elapsed / 3.0))))

    end = time.monotonic() + CORE_TIMEOUT
    info = starter.poll()
    while info is None and time.monotonic() < end:
        tick(time.monotonic() - starter.started_at)
        time.sleep(0.05)
        info = starter.poll()
    if info is None:
        splash.close()
        QMessageBox.critical(None, "MCSM", str(starter.failure()))
        return 1

    splash.step(90, "サーバー一覧を読み込んでいます")
    w = MainWindow(CoreClient(info))
    _cfg = appearance.load()
    w.bg.set_image(_cfg.get("background") or "", _cfg.get("dim", 55), _cfg.get("blur", 6))

    _last_mode = [appearance.mode_of(_cfg)]

    def _scheme_changed(*_a) -> None:  # 「Windows に合わせる」: Windows のダーク/ライトが変わったら合わせる
        c = appearance.load()
        if c.get("theme") != "system":
            return
        m = appearance.mode_of(c)
        if m == _last_mode[0]:  # 色を塗り直したことで同じ知らせがまた来ても、何度も塗り直さない
            return
        _last_mode[0] = m
        w.apply_appearance(c)

    try:
        app.styleHints().colorSchemeChanged.connect(_scheme_changed)
    except AttributeError:
        pass
    splash.step(100, "完了")
    if not (tray_start and w.tray and w.tray.isVisible()):  # トレイを使わない設定なら窓を出す
        w.show()
    splash.close()
    keep = _listen_for_second(w)  # 2つ目の起動を受け付ける
    w._gui_server = keep
    _repair_autostart()
    return app.exec()


def _repair_autostart() -> None:
    """MCSMのフォルダを動かしたなどで、自動起動の登録がずれていたら直す(設計書 17-4)。"""
    from . import autostart

    if autostart.supported():
        try:
            autostart.repair()
        except OSError:
            pass


def _excepthook(kind, value, tb) -> None:
    """画面の操作中に起きた想定外のエラーは、ログに残す(pythonw では見えないため)。"""
    import traceback

    from . import crashlog

    crashlog.write("gui", "".join(traceback.format_exception(kind, value, tb)))


def run() -> int:
    from . import crashlog

    sys.excepthook = _excepthook
    try:
        return main()
    except CoreUnavailable as e:  # 念のため(通常は main の中で知らせる)
        crashlog.write("gui", str(e))
        crashlog.show("MCSM", str(e))
        return 1
    except Exception:
        crashlog.report("gui", "MCSMの画面を起動できませんでした。")
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
