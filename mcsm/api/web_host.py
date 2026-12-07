"""Web版のサーバー(0.0.0.0 で待ち受け)を、コアと同じイベントループの中で動かしたり止めたりする。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket

import uvicorn

from ..core.webauth import WebAuth
from .web_api import create_web_app

log = logging.getLogger("mcsm.web")


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # シグナルはコア本体の担当
        yield

    async def serve(self, sockets=None) -> None:
        try:
            await super().serve(sockets)
        except SystemExit:  # 待ち受けに失敗すると uvicorn は sys.exit する。コアまで止めない
            log.warning("Web版の待ち受けに失敗しました")


def lan_addresses() -> list[str]:
    """この PC の LAN の IPv4(QR・アドレスに出す)。いちばん使われていそうなものが先。"""
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.0.1", 9))  # 送らない。どのアドレスから出るかだけ見る
        out.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in out and not ip.startswith("127."):
                out.append(ip)
    except OSError:
        pass
    return [ip for ip in out if not ip.startswith("127.")] or ["127.0.0.1"]


class WebHost:
    def __init__(self, local_app, token: str, auth: WebAuth, service, upload_dir) -> None:
        self.local_app, self.token, self.auth, self.service, self.upload_dir = local_app, token, auth, service, upload_dir
        self.server: _Server | None = None
        self.task: asyncio.Task | None = None
        self.error = ""
        self.port = 0

    @property
    def running(self) -> bool:
        return self.server is not None and self.server.started and self.task is not None and not self.task.done()

    async def start(self) -> None:
        await self.stop()
        port = self.auth.config()["port"]
        try:  # 先に空いているか確かめる
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as t:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: ほかのソフトと同じポートを共有しない
                    t.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:  # 閉じた直後(TIME_WAIT)のポートは使えるように(uvicorn と同じ)
                    t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                t.bind(("0.0.0.0", port))
        except OSError:
            self.error = f"ポート {port} はほかのソフトが使っています。Web版のポートを変えてください"
            return
        app = create_web_app(self.local_app, self.token, self.auth, self.service, self.upload_dir)
        cfg = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", log_config=None, timeout_graceful_shutdown=2)
        self.server = _Server(cfg)
        self.error = ""
        self.port = port
        self.task = asyncio.get_running_loop().create_task(self.server.serve())
        for _ in range(100):  # 待ち受けが始まるか、失敗するまで待つ
            if self.server.started or self.task.done():
                break
            await asyncio.sleep(0.05)
        if not self.server.started:
            self.error = f"ポート {port} を使えませんでした(ほかのソフトが使っているかもしれません)"
            log.warning("Web版を起動できませんでした port=%s", port)
            await self.stop()
        else:
            log.info("Web版を起動しました port=%s", port)

    async def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
            if self.task is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.task, 5)
        self.server, self.task = None, None

    def info(self) -> dict:
        c = self.auth.config()
        addrs = [f"http://{ip}:{c['port']}" for ip in lan_addresses()]
        return {**c, "running": self.running, "error": self.error, "addresses": addrs}
