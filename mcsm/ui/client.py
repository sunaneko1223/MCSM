"""GUIからコアへ接続するクライアント。コアが動いていなければ起動して接続する。"""

from __future__ import annotations

import json
import threading

import httpx
from PySide6.QtCore import QObject, Signal

from ..corestart import CoreInfo, CoreUnavailable, ensure_core, launch_core, read_core_info  # noqa: F401 - 互換のため再公開

RETRY_MIN, RETRY_MAX = 1.5, 10.0  # お知らせの接続をつなぎ直す間隔(秒)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, data: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.data = data or {}


class CoreClient(QObject):
    """REST呼び出しは別スレッドで行い、結果はQtのシグナルで画面スレッドへ返す。"""

    result = Signal(object, object, object)  # (token, data, error)
    event = Signal(dict)
    connection_lost = Signal()

    def __init__(self, info: CoreInfo) -> None:
        super().__init__()
        self.info = info
        self._http = httpx.Client(
            base_url=f"http://127.0.0.1:{info.port}/api/v1",
            headers={"Authorization": f"Bearer {info.token}"},
            timeout=130.0,
        )
        self._stop = threading.Event()
        self._ws_thread: threading.Thread | None = None
        self._lost = False  # 切れたことを知らせ済みか(つながるまで何度も知らせない)

    def request(self, token, method: str, path: str, body: dict | None = None) -> None:
        if self._stop.is_set():
            return  # 画面を閉じたあとの要求は送らない

        def run() -> None:
            try:
                r = self._http.request(method, path, json=body)
                data = r.json() if r.content else {}
                if r.status_code >= 400:
                    msg = data.get("message") or data.get("detail") or "エラーが発生しました"
                    self.result.emit(token, None, ApiError(r.status_code, data.get("error", ""), msg, data))
                else:
                    self._lost = False  # 通信できた: 次に切れたらまた知らせる
                    self.result.emit(token, data, None)
            except httpx.HTTPError:
                if self._stop.is_set():
                    return
                self.result.emit(token, None, CoreUnavailable("コアに接続できません"))
                self._report_lost()
            except RuntimeError:
                return  # 画面を閉じて接続を片付けた直後(送信前に閉じられた)

        threading.Thread(target=run, daemon=True).start()

    def start_events(self) -> None:
        from websockets.sync.client import connect

        def run() -> None:
            wait = RETRY_MIN
            while not self._stop.is_set():
                try:
                    with connect(f"ws://127.0.0.1:{self.info.port}/api/v1/events", open_timeout=5) as ws:
                        ws.send(json.dumps({"token": self.info.token}))
                        self._lost = False
                        wait = RETRY_MIN
                        while not self._stop.is_set():
                            try:
                                msg = ws.recv(timeout=1.0)
                            except TimeoutError:
                                continue
                            self.event.emit(json.loads(msg))
                except Exception:
                    if self._stop.is_set():
                        return
                    self._report_lost()
                    self._stop.wait(wait)
                    wait = min(wait * 2, RETRY_MAX)  # コアが落ちている間は、だんだん間をあける

        self._ws_thread = threading.Thread(target=run, daemon=True)
        self._ws_thread.start()

    def _report_lost(self) -> None:
        if not self._lost:
            self._lost = True
            self.connection_lost.emit()

    def close(self) -> None:
        self._stop.set()
        self._http.close()
