"""PID記録と管理外プロセスの検出(PID再利用対策に作成時刻も照合)。"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

import psutil

log = logging.getLogger(__name__)

# 作成時刻の許容誤差(秒)。OSによる丸めを吸収する
CREATE_TIME_TOLERANCE = 2.0


@dataclass(frozen=True)
class PidRecord:
    pid: int
    create_time: float


def pidfile_path(server_dir: Path) -> Path:
    return server_dir / ".manager" / "server.pid"


def write_pid(server_dir: Path, pid: int) -> PidRecord:
    try:
        ct = psutil.Process(pid).create_time()
    except psutil.Error:
        ct = 0.0
    rec = PidRecord(pid, ct)
    p = pidfile_path(server_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pid": rec.pid, "create_time": rec.create_time}), encoding="utf-8")
    os.replace(tmp, p)  # 書き込み途中の破損を避ける
    return rec


def read_pid(server_dir: Path) -> PidRecord | None:
    """読めない/壊れていれば破棄して None(E8)。"""
    p = pidfile_path(server_dir)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        rec = PidRecord(int(data["pid"]), float(data["create_time"]))
        if rec.pid <= 0:
            raise ValueError("pid")
        return rec
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        log.warning("PID記録が壊れているため破棄します: %s (%s)", p, e)
        clear_pid(server_dir)
        return None


def clear_pid(server_dir: Path) -> None:
    try:
        pidfile_path(server_dir).unlink(missing_ok=True)
    except OSError as e:
        log.warning("PID記録を削除できません: %s", e)


def find_orphan(server_dir: Path) -> PidRecord | None:
    """記録のプロセスが生きていて、作成時刻も一致すれば管理外として返す(E6/E7)。

    生きていない・別プログラムに再利用されている場合は記録を破棄して None。
    """
    rec = read_pid(server_dir)
    if rec is None:
        return None
    try:
        proc = psutil.Process(rec.pid)
        alive = proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
        ct = proc.create_time()
    except psutil.Error:
        alive = False
        ct = 0.0
    if alive and abs(ct - rec.create_time) <= CREATE_TIME_TOLERANCE:
        return rec
    clear_pid(server_dir)
    return None


def kill_pid(rec: PidRecord, timeout: float = 10.0) -> bool:
    """作成時刻が一致する場合だけ強制終了する(別プロセスを殺さない)。成功でTrue。"""
    try:
        proc = psutil.Process(rec.pid)
        if abs(proc.create_time() - rec.create_time) > CREATE_TIME_TOLERANCE:
            return True  # すでに別プロセス=元のサーバーは存在しない
        proc.kill()
        proc.wait(timeout)
    except psutil.NoSuchProcess:
        return True
    except (psutil.TimeoutExpired, psutil.AccessDenied) as e:
        log.error("強制終了に失敗: %s", e)
        return False
    return True
