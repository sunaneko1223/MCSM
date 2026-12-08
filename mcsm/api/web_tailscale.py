"""Web版を Tailscale でつなぐ(Tailscale の中から / Funnel でだれでも)。

Funnel は Tailscale が https://<この PC>.ts.net で受けて、この PC の 127.0.0.1 の入口に渡す。
LAN 用の入口(0.0.0.0)に渡すと「PC の中から来た」ように見えるので、Funnel 専用の入口を
127.0.0.1 に別に開く(インターネット用と同じ扱い: 招待・アカウント作成を家の外から受け付ける)。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path

import uvicorn

from ..core import tailscale as ts
from .web_api import create_web_app
from .web_host import _Server

log = logging.getLogger("mcsm.web")
DEFAULT_PORT = 8792  # Funnel から渡される入口(127.0.0.1 だけ)


class TailscaleWeb:
    def __init__(self, local_app, token: str, auth, service, upload_dir: Path, folder: Path) -> None:
        self.local_app, self.token, self.auth, self.service, self.upload_dir = local_app, token, auth, service, upload_dir
        self.path = Path(folder) / "tailscale.json"
        self.server: _Server | None = None
        self.task: asyncio.Task | None = None
        self.error = ""
        self.enable_url = ""
        self._st: dict = {}

    # ---- 設定 ----
    def config(self) -> dict:
        c = {"funnel": False, "port": DEFAULT_PORT}
        try:
            c |= json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        return c

    def _save(self, c: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

    @property
    def running(self) -> bool:
        return self.server is not None and self.server.started and self.task is not None and not self.task.done()

    def urls(self) -> dict:
        """{"funnel": https://…, "tailnet": http://…:ポート}(使えないものは "")"""
        st = self._st
        if not st.get("ready") or not st.get("name"):
            return {"funnel": "", "tailnet": ""}
        port = self.auth.config()["port"]
        return {
            "funnel": f"https://{st['name']}" if self.config()["funnel"] and self.running and not self.enable_url else "",
            "tailnet": f"http://{st['name']}:{port}",
        }

    async def info(self, fresh: bool = True) -> dict:
        if fresh or not self._st:
            self._st = await asyncio.to_thread(ts.status)
        c = self.config()
        return {
            **self._st,
            "funnel": c["funnel"],
            "funnel_running": self.running,
            "funnel_port": c["port"],
            "error": self.error,
            "enable_url": self.enable_url,
            "urls": self.urls(),
            "download": ts.DOWNLOAD,
            "admin": ts.ADMIN_MACHINES,
        }

    # ---- Funnel ----
    async def set_funnel(self, on: bool) -> dict:
        c = self.config()
        c["funnel"] = bool(on)
        self._save(c)
        if on:
            await self.start()
        else:
            await self.stop()
            with contextlib.suppress(ts.TailscaleError):
                await asyncio.to_thread(ts.funnel_off)
        return await self.info()

    async def start(self) -> None:
        """Funnel がオンなら: 127.0.0.1 の入口を開いて、Tailscale に Funnel を頼む。"""
        await self.stop()
        self.error = self.enable_url = ""
        c = self.config()
        if not c["funnel"] or not self.auth.config()["enabled"]:
            return
        self._st = await asyncio.to_thread(ts.status)
        if not self._st.get("ready"):
            self.error = "Tailscale が入っていないか、ログインしていません"
            return
        app = create_web_app(self.local_app, self.token, self.auth, self.service, self.upload_dir, remote=True)
        cfg = uvicorn.Config(app, host="127.0.0.1", port=c["port"], log_level="warning", log_config=None, timeout_graceful_shutdown=2)
        self.server = _Server(cfg)
        self.task = asyncio.get_running_loop().create_task(self.server.serve())
        for _ in range(100):
            if self.server.started or self.task.done():
                break
            await asyncio.sleep(0.05)
        if not self.server.started:
            self.error = f"ポート {c['port']} を使えませんでした"
            await self.stop()
            return
        try:
            if not await asyncio.to_thread(ts.funnel_status, c["port"]):
                r = await asyncio.to_thread(ts.funnel_on, c["port"])
                if not r.get("ok"):
                    self.enable_url = r.get("url", "")
                    self.error = r.get("message", "")
        except ts.TailscaleError as e:
            self.error = str(e)
        log.info("Tailscale Funnel の入口を開きました port=%s", c["port"])

    async def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
            if self.task is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.task, 5)
        self.server, self.task = None, None
