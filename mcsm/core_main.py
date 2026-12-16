"""コアの起動。GUIとは別プロセスで裏で動き続ける(GUIを閉じてもサーバーは止まらない)。

python -m mcsm.core_main
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

import uvicorn

from .api.local_api import create_app
from .core.instance import AlreadyRunning, SingleInstance
from .core.paths import app_data_dir
from .services.server_service import ServerService


def _bind_local() -> socket.socket:
    # 先に自分で待ち受けておく(ポートを調べて閉じてから使うと、そのすきにほかのプログラムに取られ、
    # 画面がそちらへトークンを送ってしまうため)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    return s


def _lock_dirs(service: ServerService, data, log) -> None:
    from .core.paths import lock_private_dir

    for d in (service.servers_root, service.java_root, service.backups_root):
        try:
            if not lock_private_dir(d, data):
                log.warning("フォルダをほかのユーザーから守る設定ができませんでした: %s", d)
        except Exception:
            log.exception("フォルダの権限の設定に失敗しました: %s", d)


OS_STOP_TIMEOUT = 60.0  # PCの終了時に待つ上限(秒)


def main() -> int:
    # pythonw.exe(窓なし)では標準出力が無い。出力しようとして落ちないように捨て先を用意する
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    from .frozen import hold_mutex

    hold_mutex()
    data = app_data_dir()
    logs = data / "logs"
    logs.mkdir(exist_ok=True)
    handler = RotatingFileHandler(logs / "core.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("mcsm.core_main")

    lock = SingleInstance(data / "core.lock")
    # 直前のコアが終了処理中のことがあるので、少し待ってから判断する(最大10秒)
    deadline = time.monotonic() + 10.0
    while True:
        try:
            lock.acquire()
            break
        except AlreadyRunning:
            if time.monotonic() >= deadline:
                log.error("別のコアが起動中のため、このコアは終了します(core.lock が解放されませんでした)")
                print("すでに起動しています", file=sys.stderr)
                return 1
            time.sleep(0.3)

    token = secrets.token_urlsafe(32)
    sock = _bind_local()
    port = sock.getsockname()[1]
    info_path = data / "core.json"
    server_ref: dict = {}

    service = ServerService(data / "servers.json")
    threading.Thread(target=_lock_dirs, args=(service, data, log), daemon=True).start()

    def request_exit() -> None:
        server_ref["s"].should_exit = True
        # 終了処理が途中で止まっても、プロセスが居座って次のコアを妨げないようにする(最終手段)。
        # 管理するサーバーは別プロセスなので、ここで終了しても止まらない
        t = threading.Timer(8.0, lambda: os._exit(0))
        t.daemon = True
        t.start()

    def start_guard(loop) -> None:
        # PCのシャットダウン・再起動・サインアウトのとき、サーバーを先に止める(設計書 17-1。Windowsのみ)
        from .core.winshutdown import ShutdownGuard

        def stop_all() -> None:
            fut = asyncio.run_coroutine_threadsafe(service.stop_all_for_os(OS_STOP_TIMEOUT), loop)
            left = fut.result(OS_STOP_TIMEOUT + 5)
            log.info("PCの終了前の停止: 止められなかったサーバー=%s", left)

        ShutdownGuard(service.busy_for_os, stop_all).start()

    app = create_app(service, token, on_shutdown=request_exit, on_startup=start_guard)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None, timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    server_ref["s"] = server

    # 接続情報(トークン)は本人だけが読めるようにする
    tmp = info_path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"port": port, "token": token, "pid": os.getpid()}), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    os.replace(tmp, info_path)
    log.info("コアを起動しました port=%s", port)
    try:
        server.run(sockets=[sock])
    finally:
        info_path.unlink(missing_ok=True)
        lock.release()
        log.info("コアを終了しました")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
