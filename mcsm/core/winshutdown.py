"""PCのシャットダウン・再起動・サインアウトのとき、サーバーを先に安全に止める(設計書 17-1)。Windows専用。

コアは窓のない pythonw.exe で動くので、Windowsの「終了してよいか」の問い合わせを受けるために、
見えない窓を1つ作ってメッセージを受け取る。

流れ:
  WM_QUERYENDSESSION … 動いているサーバーがあれば、終了待ち画面に理由を出して TRUE を返す(終了は取り消さない)
  WM_ENDSESSION      … 終了が決まったら、全サーバーを止め終わるまで(上限あり)ここで待つ。Windowsは待ってくれる
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
SHUTDOWN_LEVEL = 0x3FF  # 一般アプリが指定できる一番早い順番(既定は 0x280)。java より先に知らせを受ける
REASON = "MCSM: Minecraftサーバーを安全に停止しています"


class ShutdownGuard:
    """is_busy() が True のときだけ終了を待たせ、stop_all() で止める。どちらも別スレッドから呼ばれる。"""

    def __init__(self, is_busy: Callable[[], bool], stop_all: Callable[[], None]) -> None:
        self.is_busy = is_busy
        self.stop_all = stop_all
        self._thread: threading.Thread | None = None
        self._hwnd = None
        self._blocking = False

    def start(self) -> bool:
        if os.name != "nt":
            return False
        self._thread = threading.Thread(target=self._run, name="mcsm-shutdown-guard", daemon=True)
        self._thread.start()
        return True

    # ---- ここから Windows のみ ----
    def _run(self) -> None:
        try:
            self._loop()
        except Exception:
            log.exception("シャットダウン時の安全停止を準備できませんでした")

    def _loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        lresult = ctypes.c_ssize_t
        wndproc_t = ctypes.WINFUNCTYPE(lresult, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_t),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        user32.DefWindowProcW.restype = lresult
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.ShutdownBlockReasonCreate.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        user32.ShutdownBlockReasonDestroy.argtypes = [wintypes.HWND]

        # java(既定の順番)より先に知らせを受ける
        if not kernel32.SetProcessShutdownParameters(SHUTDOWN_LEVEL, 0):
            log.warning("終了の順番を設定できませんでした(%s)", ctypes.get_last_error())

        def proc(hwnd, msg, wparam, lparam):
            if msg == WM_QUERYENDSESSION:
                busy = False
                try:
                    busy = self.is_busy()
                except Exception:
                    log.exception("終了前の確認に失敗")
                if busy:
                    self._blocking = True
                    user32.ShutdownBlockReasonCreate(hwnd, REASON)
                    log.info("PCの終了を検知しました。サーバーを止めます")
                return 1  # 終了は取り消さない
            if msg == WM_ENDSESSION:
                if wparam and self._blocking:
                    try:
                        self.stop_all()  # 止め終わる(または上限)まで戻らない
                    except Exception:
                        log.exception("終了時の停止に失敗")
                    finally:
                        user32.ShutdownBlockReasonDestroy(hwnd)
                        self._blocking = False
                elif self._blocking:  # 終了が取り消された
                    user32.ShutdownBlockReasonDestroy(hwnd)
                    self._blocking = False
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc_ref = wndproc_t(proc)  # 参照を持っておかないと解放されて落ちる
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc_ref
        wc.hInstance = hinst
        wc.lpszClassName = "MCSMShutdownGuard"
        if not user32.RegisterClassW(ctypes.byref(wc)):
            log.warning("受け口を登録できませんでした(%s)", ctypes.get_last_error())
            return
        # 終了の知らせはトップレベルの窓にしか来ないので、見えない窓を作る。
        # 普通の窓(WS_OVERLAPPED=0)だと、タイトル「MCSM」の小さな窓が一瞬見えることがあるので、
        # 枠のない WS_POPUP・タスクバーに出ないツール窓にして、念のため隠す
        ws_popup, ws_ex_toolwindow, ws_ex_noactivate = 0x80000000, 0x00000080, 0x08000000
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]  # fmt: skip
        hwnd = user32.CreateWindowExW(
            ws_ex_toolwindow | ws_ex_noactivate, wc.lpszClassName, "MCSM", ws_popup, 0, 0, 0, 0, None, None, hinst, None
        )
        if hwnd:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
        if not hwnd:
            log.warning("受け口の窓を作れませんでした(%s)", ctypes.get_last_error())
            return
        self._hwnd = hwnd
        log.info("PCの終了時の安全停止を準備しました")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
