"""スケジュール(起動・停止・再起動・コマンド)と自動バックアップ。コアの中で動く(GUIを閉じていても動く)。

保存先: servers.json と同じフォルダの schedules.json
    {"servers": {"サーバー名": {"tasks": [...], "backup": {...}}}}

予定(task):
    id, enabled, kind(start/stop/restart/command), time("HH:MM"), days([0..6] 月=0)
    command(コマンドのとき), notify_min(停止・再起動のチャット通知 0/1/5/10/30), only_empty(プレイヤーがいないときだけ)
    last_run, last_ok, last_result

- 1つの予定に時間は1つ。チャット通知があるときは「時間の○分前」から通知を始め、時間ちょうどに実行する
- PCのスリープなどで時間を過ぎていたときは、その回は飛ばす(あとからまとめて実行しない)
- プレイヤーがいたら、その回は実行しない
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import threading
import time as _time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

KINDS = {"start": "起動", "stop": "停止", "restart": "再起動", "command": "コマンド"}
NOTIFY_CHOICES = (0, 1, 5, 10, 30)
BACKUP_HOURS = (1, 3, 6, 12)
DAY_NAMES = "月火水木金土日"
TICK = 15.0  # 何秒ごとに見るか
MAX_GAP_MIN = 3  # これより長く止まっていたら(スリープなど)、過ぎた分は飛ばす


class ScheduleError(Exception):
    pass


# 人が変えられる項目(競合を見るのはこれだけ。last_run・next_run など PC が書く値は入れない)
TASK_FIELDS = ("enabled", "kind", "time", "days", "command", "notify_min", "only_empty")
BACKUP_FIELDS = ("enabled", "mode", "hours", "time", "days", "skip_stopped", "keep", "max_days")


def default_backup() -> dict:
    return {
        "enabled": False,
        "mode": "interval",  # interval: ○時間ごと / daily: 決まった時間
        "hours": 6,
        "time": "03:00",
        "days": list(range(7)),
        "skip_stopped": True,
        "keep": 10,
        "max_days": 0,  # 0 = 決めない
        "since": None,  # 有効にした時刻(○時間ごとの起点)
        "last_run": None,
        "last_ok": None,
        "last_result": "",
    }


def _hhmm(v) -> str:
    try:
        h, m = str(v).split(":")
        h, m = int(h), int(m)
    except ValueError:
        raise ScheduleError("時間は HH:MM で指定してください") from None
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ScheduleError("時間は 00:00〜23:59 で指定してください")
    return f"{h:02d}:{m:02d}"


def _days(v) -> list[int]:
    try:
        d = sorted({int(x) for x in (v or [])})
    except (TypeError, ValueError):
        raise ScheduleError("曜日の指定が正しくありません") from None
    if not d or any(x < 0 or x > 6 for x in d):
        raise ScheduleError("曜日を1つ以上選んでください")
    return d


def clean_task(d: dict) -> dict:
    """GUI・APIから来た予定を確かめて整える。"""
    kind = d.get("kind")
    if kind not in KINDS:
        raise ScheduleError("やることを選んでください")
    t = {
        "id": str(d.get("id") or secrets.token_hex(6)),
        "enabled": bool(d.get("enabled", True)),
        "kind": kind,
        "time": _hhmm(d.get("time", "")),
        "days": _days(d.get("days")),
        "command": "",
        "notify_min": 0,
        "only_empty": False,
    }
    if kind == "command":
        cmd = str(d.get("command") or "").strip().lstrip("/")
        if not cmd:
            raise ScheduleError("コマンドの内容を入れてください")
        if any(c in cmd for c in "\r\n\x00"):
            raise ScheduleError("コマンドは1行で入れてください")
        t["command"] = cmd
    if kind in ("stop", "restart"):
        n = int(d.get("notify_min") or 0)
        if n not in NOTIFY_CHOICES:
            raise ScheduleError("チャット通知の時間が正しくありません")
        t["notify_min"] = n
        t["only_empty"] = bool(d.get("only_empty"))
    for k in ("last_run", "last_ok", "last_result"):
        t[k] = d.get(k)
    return t


def clean_backup(d: dict, old: dict | None = None) -> dict:
    b = default_backup() | (old or {})
    b["enabled"] = bool(d.get("enabled", b["enabled"]))
    mode = d.get("mode", b["mode"])
    if mode not in ("interval", "daily"):
        raise ScheduleError("間隔の指定が正しくありません")
    b["mode"] = mode
    hours = int(d.get("hours", b["hours"]))
    if hours not in BACKUP_HOURS:
        raise ScheduleError("間隔は 1・3・6・12時間 から選んでください")
    b["hours"] = hours
    b["time"] = _hhmm(d.get("time", b["time"]))
    b["days"] = _days(d.get("days", b["days"]))
    b["skip_stopped"] = bool(d.get("skip_stopped", b["skip_stopped"]))
    keep = int(d.get("keep", b["keep"]))
    if not 1 <= keep <= 999:
        raise ScheduleError("残す数は 1〜999 にしてください")
    b["keep"] = keep
    md = int(d.get("max_days", b["max_days"]))
    if not 0 <= md <= 3650:
        raise ScheduleError("日数は 0〜3650 にしてください")
    b["max_days"] = md
    turned_on = b["enabled"] and not (old or {}).get("enabled")
    changed = old and (old.get("mode"), old.get("hours")) != (b["mode"], b["hours"])
    if turned_on or changed or not b.get("since"):
        b["since"] = _time.time()
    return b


# ================= いつ =================
def _at(day: datetime, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return day.replace(hour=h, minute=m, second=0, microsecond=0)


def next_run(time_s: str, days: list[int], now: datetime) -> datetime | None:
    """now より後で、いちばん近い実行時刻。"""
    for i in range(8):
        cand = _at(now + timedelta(days=i), time_s)
        if cand > now and cand.weekday() in days:
            return cand
    return None


def next_backup(b: dict, now: datetime) -> datetime | None:
    if not b.get("enabled"):
        return None
    if b["mode"] == "daily":
        return next_run(b["time"], b["days"], now)
    base = b.get("last_run") or b.get("since") or now.timestamp()
    nxt = datetime.fromtimestamp(float(base)) + timedelta(hours=b["hours"])
    return max(nxt, now.replace(second=0, microsecond=0) + timedelta(minutes=1)) if nxt <= now else nxt


def describe(t: dict) -> str:
    """一覧の「内容・オプション」。"""
    parts = []
    if t["kind"] == "command":
        parts.append(t["command"])
    if t.get("notify_min"):
        parts.append(f"チャット通知: {t['notify_min']}分前から")
    if t.get("only_empty"):
        parts.append("プレイヤーがいないときだけ")
    return " ・ ".join(parts)


def days_text(days: list[int]) -> str:
    d = sorted(days)
    if d == list(range(7)):
        return "毎日"
    if d == list(range(5)):
        return "月〜金"
    return "・".join(DAY_NAMES[i] for i in d)


def warn_offsets(notify_min: int) -> list[int]:
    """チャット通知を出す時刻(実行の何秒前か)。例: 5分 → 300, 60, 10"""
    if notify_min <= 0:
        return []
    out = [notify_min * 60]
    if notify_min > 1:
        out.append(60)
    out.append(10)
    return out


def warn_text(kind: str, sec: int) -> str:
    what = "再起動" if kind == "restart" else "停止"
    left = f"{sec // 60}分" if sec >= 60 else f"{sec}秒"
    return f"say [MCSM] あと{left}でサーバーを{what}します"


# ================= 保存 =================
class ScheduleStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data = self._read()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("servers"), dict):
                return d
        except (OSError, ValueError):
            pass
        return {"servers": {}}

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def _entry(self, name: str) -> dict:
        e = self._data["servers"].setdefault(name, {})
        e.setdefault("tasks", [])
        e["backup"] = default_backup() | (e.get("backup") or {})
        return e

    def names(self) -> list[str]:
        return list(self._data["servers"])

    def get(self, name: str) -> dict:
        with self._lock:
            e = self._entry(name)
            return json.loads(json.dumps(e))

    def add_task(self, name: str, task: dict) -> dict:
        t = clean_task(task | {"id": None})
        with self._lock:
            self._entry(name)["tasks"].append(t)
            self._write()
        return t

    def update_task(self, name: str, task_id: str, task: dict) -> dict:
        with self._lock:
            tasks = self._entry(name)["tasks"]
            for i, old in enumerate(tasks):
                if old["id"] == task_id:
                    keep = {k: old.get(k) for k in ("last_run", "last_ok", "last_result")}
                    t = clean_task(old | task | keep | {"id": task_id})
                    tasks[i] = t
                    self._write()
                    return t
        raise ScheduleError("その予定は見つかりません")

    def delete_task(self, name: str, task_id: str) -> None:
        with self._lock:
            e = self._entry(name)
            before = len(e["tasks"])
            e["tasks"] = [t for t in e["tasks"] if t["id"] != task_id]
            if len(e["tasks"]) == before:
                raise ScheduleError("その予定は見つかりません")
            self._write()

    def set_result(self, name: str, task_id: str | None, ok: bool, text: str) -> None:
        with self._lock:
            e = self._entry(name)
            target = e["backup"] if task_id is None else next((t for t in e["tasks"] if t["id"] == task_id), None)
            if target is None:
                return
            target["last_run"], target["last_ok"], target["last_result"] = _time.time(), ok, text
            self._write()

    def set_backup(self, name: str, d: dict) -> dict:
        with self._lock:
            e = self._entry(name)
            e["backup"] = clean_backup(d, e["backup"])
            self._write()
            return dict(e["backup"])

    def rename(self, old: str, new: str) -> None:
        with self._lock:
            if old in self._data["servers"]:
                self._data["servers"][new] = self._data["servers"].pop(old)
                self._write()

    def remove(self, name: str) -> None:
        with self._lock:
            if self._data["servers"].pop(name, None) is not None:
                self._write()


# ================= 実行 =================
class Scheduler:
    """コアのイベントループの中で動く。service は ServerService。"""

    def __init__(self, service, store: ScheduleStore, clock: Callable[[], datetime] = datetime.now) -> None:
        self.service = service
        self.store = store
        self.clock = clock
        self._last_min: datetime | None = None
        self._fired: set[tuple] = set()
        self._running: set[asyncio.Task] = set()
        self._loop_task: asyncio.Task | None = None
        self._backup_busy: set[str] = set()

    def start(self) -> None:
        self._loop_task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        for t in [self._loop_task, *self._running]:
            if t:
                t.cancel()

    async def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # 予定の1つが壊れていても、ほかの予定は動かし続ける
                pass
            await asyncio.sleep(TICK)

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.get_running_loop().create_task(coro)
        self._running.add(t)
        t.add_done_callback(self._running.discard)
        return t

    # ---- 毎回 ----
    def tick(self) -> list[asyncio.Task]:
        now = self.clock().replace(second=0, microsecond=0)
        if self._last_min is None or now - self._last_min > timedelta(minutes=MAX_GAP_MIN) or now < self._last_min:
            minutes = [now]  # 初回・スリープ明け・時計が戻ったとき: 今の分だけ
        else:
            minutes = [self._last_min + timedelta(minutes=i) for i in range(1, int((now - self._last_min).total_seconds() // 60) + 1)]
        self._last_min = now
        started = []
        names = set(self.service.server_names())
        for name in self.store.names():
            if name not in names:
                continue
            e = self.store.get(name)
            for minute in minutes:
                for t in e["tasks"]:
                    if not t["enabled"]:
                        continue
                    target = minute + timedelta(minutes=t.get("notify_min") or 0)
                    if target.strftime("%H:%M") != t["time"] or target.weekday() not in t["days"]:
                        continue
                    key = (name, t["id"], target.isoformat())
                    if key in self._fired:
                        continue
                    self._fired.add(key)
                    started.append(self._spawn(self.run_task(name, t, target)))
                b = e["backup"]
                if b["enabled"] and self._backup_due(b, minute) and name not in self._backup_busy:
                    started.append(self._spawn(self.run_backup(name)))
        if len(self._fired) > 5000:
            self._fired.clear()
        return started

    def _backup_due(self, b: dict, minute: datetime) -> bool:
        if b["mode"] == "daily":
            return minute.strftime("%H:%M") == b["time"] and minute.weekday() in b["days"]
        base = b.get("last_run") or b.get("since")
        if not base:
            return False
        return minute.timestamp() >= float(base) + b["hours"] * 3600 - 30

    # ---- 予定を1つ実行 ----
    def _say(self, name: str, text: str) -> None:
        try:
            self.service.say(name, text)
        except Exception:
            pass

    async def run_task(self, name: str, t: dict, target: datetime | None = None, manual: bool = False) -> tuple[bool, str]:
        kind = t["kind"]
        label = KINDS[kind]
        try:
            state = self.service.state_of(name)
            if kind == "start":
                if state != "STOPPED" and state != "CRASHED":
                    return self._done(name, t, False, "すでに動いていたので、起動しませんでした")
                problems = await self.service.start(name)
                fatal = [p for p in problems if getattr(p, "fatal", False)]
                if fatal:
                    return self._done(name, t, False, "起動できませんでした: " + fatal[0].message)
                return self._done(name, t, True, "起動しました")
            if state != "RUNNING":
                return self._done(name, t, False, f"サーバーが動いていなかったので、{label}しませんでした")
            if kind == "command":
                await self.service.send_command(name, t["command"])
                return self._done(name, t, True, f"コマンドを送りました: /{t['command']}")
            # 停止・再起動
            if t.get("only_empty") and self.service.online_of(name):
                return self._done(name, t, False, f"プレイヤーがいたので、{label}しませんでした")
            if not manual and target is not None:
                # プレイヤーがいないときだけ実行する予定は、知らせる相手がいないので通知はしない
                offsets = [] if t.get("only_empty") else warn_offsets(t.get("notify_min") or 0)
                for sec in offsets:
                    wait = (target - timedelta(seconds=sec) - self.clock()).total_seconds()
                    if wait > 0:
                        await asyncio.sleep(wait)
                    if self.service.state_of(name) != "RUNNING":
                        return self._done(name, t, False, f"通知のあいだにサーバーが止まったので、{label}しませんでした")
                    await self.service.send_command(name, warn_text(kind, sec))
                wait = (target - self.clock()).total_seconds()
                if wait > 0:
                    await asyncio.sleep(wait)
            if t.get("only_empty") and self.service.online_of(name):
                return self._done(name, t, False, f"プレイヤーがいたので、{label}しませんでした")
            if kind == "stop":
                await self.service.stop(name)
            else:
                await self.service.restart(name)
            return self._done(name, t, True, f"{label}しました")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            msg = getattr(e, "message", None) or str(e)
            return self._done(name, t, False, f"{label}できませんでした: {msg}")

    def _done(self, name: str, t: dict, ok: bool, text: str) -> tuple[bool, str]:
        self.store.set_result(name, t["id"], ok, text)
        self._say(name, f"スケジュール({KINDS[t['kind']]}): {text}")
        self.service.schedules_changed(name)
        return ok, text

    # ---- 自動バックアップ ----
    async def run_backup(self, name: str) -> tuple[bool, str]:
        self._backup_busy.add(name)
        try:
            b = self.store.get(name)["backup"]
            if b["skip_stopped"] and self.service.state_of(name) not in ("RUNNING", "STARTING"):
                text = "サーバーが止まっていたので、作りませんでした"
                ok = False
            else:
                try:
                    await self.service.auto_backup(name, b["keep"], b["max_days"])
                    ok, text = True, "自動バックアップを作りました"
                except Exception as e:
                    ok, text = False, "自動バックアップに失敗しました: " + (getattr(e, "message", None) or str(e))
            self.store.set_result(name, None, ok, text)
            if ok or "失敗" in text:
                self._say(name, text)
            self.service.schedules_changed(name)
            return ok, text
        finally:
            self._backup_busy.discard(name)
