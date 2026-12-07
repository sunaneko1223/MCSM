"""モニターの記録(CPU・メモリ・プレイヤー・TPS)。コアが10秒ごとに記録し、24時間分を持つ。

TPS は MCSM が裏でコマンドを送って読み取る(返事はコンソールに出さない):
- Paper・Purpur・Spigot: `tps`
- Vanilla・Fabric・CraftBukkit など(1.20.3 以降): `tick query`
- プロキシ・それより古いバージョン: 取れない
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from typing import TYPE_CHECKING

from . import servertypes
from .creator import read_instance
from .sources import _version_key
from .state import State

if TYPE_CHECKING:
    from ..services.server_service import ServerService

SAMPLE_SEC = 10
TPS_SEC = 30
KEEP = 24 * 3600 // SAMPLE_SEC  # 24時間分
POINTS = 240  # 画面に送る点の数(多いときはまとめる)
RANGES = {"600": 600, "3600": 3600, "86400": 86400}

TPS_CMD = {"paper": "tps", "purpur": "tps", "spigot": "tps"}
_PAPER = re.compile(r"TPS from last 1m, 5m, 15m:\s*\*?([\d.]+)")
_TARGET = re.compile(r"Target tick rate:\s*([\d.]+)")
_AVG = re.compile(r"Average time per tick:\s*([\d.]+)\s*ms")
# tick query の返事(まとめて隠す)
_TICK_LINES = re.compile(r"^(The game is |Target tick rate|Average time per tick|Percentiles|P50|P95|P99|Tick rate|.*sprint)", re.I)


def tps_command(server_type: str, version: str) -> str | None:
    kind = servertypes.get(server_type)
    if kind.proxy or kind.edition == "be":  # 統合版は TPS を返すコマンドの書き方がそれぞれ違うので、今は取らない
        return None
    if server_type in TPS_CMD:
        return TPS_CMD[server_type]
    try:
        ok = _version_key(version) >= _version_key("1.20.3")
    except ValueError:
        ok = False
    return "tick query" if ok and version else None


class _Probe:
    """1つのサーバーの TPS の読み取り。返事の行を隠して値を取り出す。"""

    def __init__(self, cmd: str) -> None:
        self.cmd = cmd
        self.until = 0.0  # この時刻までは返事を待つ(隠す)
        self.value: float | None = None
        self.at = 0.0
        self._target = 20.0

    def sent(self) -> None:
        self.until = time.monotonic() + 5

    def __call__(self, message: str) -> bool:
        if time.monotonic() > self.until:
            return False
        m = message.strip()
        if self.cmd == "tps":
            g = _PAPER.search(m)
            if g:
                self._set(float(g.group(1)))
                self.until = 0
                return True
            return False
        if not _TICK_LINES.match(m):
            return False
        g = _TARGET.search(m)
        if g:
            self._target = float(g.group(1))
        g = _AVG.search(m)
        if g:
            avg = float(g.group(1))
            self._set(min(self._target, 1000 / avg) if avg > 0 else self._target)
        return True

    def _set(self, v: float) -> None:
        self.value = round(min(v, 20.0 if self.cmd == "tps" else max(self._target, 20.0)), 1)
        self.at = time.time()


class Metrics:
    def __init__(self, service: ServerService, clock=time.time) -> None:
        self.service = service
        self.clock = clock
        self.data: dict[str, deque] = {}
        self.probes: dict[str, _Probe | None] = {}
        self._last_tps: dict[str, float] = {}
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # 記録の失敗でコアを止めない
                pass
            await asyncio.sleep(SAMPLE_SEC)

    def _probe(self, name: str, m) -> _Probe | None:
        if name not in self.probes:
            info = read_instance(m.dir)
            cmd = tps_command(str(info.get("type") or ""), str(info.get("version") or ""))
            self.probes[name] = _Probe(cmd) if cmd else None
        return self.probes[name]

    def tick(self) -> None:
        now = self.clock()
        names = set(self.service.server_names())
        for gone in set(self.data) - names:  # 消した・名前を変えたサーバー
            self.data.pop(gone, None)
            self.probes.pop(gone, None)
        for name in names:
            m = self.service._managers[name]
            if m.state not in (State.STARTING, State.RUNNING):
                if m.line_filter is not None:
                    m.line_filter = None
                self.probes.pop(name, None)  # 次の起動で種類・バージョンを読み直す
                continue
            u = m.usage()
            if u.get("mem_mb") is None:
                continue
            probe = self._probe(name, m) if m.state is State.RUNNING else None
            tps = probe.value if probe and now - probe.at < TPS_SEC * 2.5 else None
            self.data.setdefault(name, deque(maxlen=KEEP)).append((now, u.get("cpu"), u.get("mem_mb"), len(m.online), tps))
            if probe and now - self._last_tps.get(name, 0) >= TPS_SEC:
                self._last_tps[name] = now
                m.line_filter = probe
                probe.sent()
                asyncio.get_running_loop().create_task(self._send(m, probe.cmd))

    @staticmethod
    async def _send(m, cmd: str) -> None:
        try:
            await m._write_line(cmd)
        except Exception:  # 止まる直前など
            pass

    # ---- 画面へ ----
    def query(self, name: str, rng: str) -> dict:
        m = self.service._managers[name]
        now = self.clock()
        if rng == "start":
            t0 = m.started_at if m.state not in (State.STOPPED, State.CRASHED) and m.started_at else None
            if t0 is None:
                return {"points": [], "t0": now - 600, "t1": now, "running": False, "summary": None, **self._meta(name, m)}
        else:
            t0 = now - RANGES.get(rng, 3600)
        rows = [r for r in self.data.get(name, ()) if r[0] >= t0]
        return {
            "points": _bucket(rows, t0, now),
            "t0": t0,
            "t1": now,
            "running": m.state in (State.STARTING, State.RUNNING),
            "summary": _summary(rows),
            **self._meta(name, m),
        }

    def _meta(self, name: str, m) -> dict:
        info = read_instance(m.dir)
        cmd = tps_command(str(info.get("type") or ""), str(info.get("version") or ""))
        return {"xmx_mb": m.launch.xmx_mb, "tps_supported": cmd is not None, "tps_command": cmd or ""}


def _bucket(rows: list[tuple], t0: float, t1: float) -> list[list]:
    """POINTS 個の区間にまとめる(平均。人数は最大)。記録のない区間は null(止まっていた間で線を切る)。"""
    if not rows:
        return []
    span = max(t1 - t0, 1)
    if len(rows) <= POINTS:
        out = []
        prev = None
        for r in rows:
            if prev is not None and r[0] - prev > SAMPLE_SEC * 3:
                out.append([(prev + r[0]) / 2, None, None, None, None])  # 止まっていた間
            out.append(list(r))
            prev = r[0]
        return out
    width = span / POINTS
    buckets: list[list[tuple]] = [[] for _ in range(POINTS)]
    for r in rows:
        buckets[min(POINTS - 1, int((r[0] - t0) / width))].append(r)
    out = []
    for i, b in enumerate(buckets):
        t = t0 + width * (i + 0.5)
        if not b:
            if out and out[-1][1] is not None:
                out.append([t, None, None, None, None])
            continue

        def avg(k: int, b=b):
            vals = [r[k] for r in b if r[k] is not None]
            return round(sum(vals) / len(vals), 1) if vals else None

        out.append([t, avg(1), avg(2), max(r[3] for r in b), avg(4)])
    return out


def _summary(rows: list[tuple]) -> dict | None:
    if not rows:
        return None
    out = {}
    for k, key in ((1, "cpu"), (2, "mem_mb"), (3, "players"), (4, "tps")):
        vals = [r[k] for r in rows if r[k] is not None]
        last = next((r[k] for r in reversed(rows) if r[k] is not None), None)
        out[key] = {"now": last, "avg": round(sum(vals) / len(vals), 1), "max": max(vals), "min": min(vals)} if vals else None
    return out
