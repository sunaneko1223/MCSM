"""サーバー1台を束ねる(ロック・状態・プロセス)。asyncioで動く。

設計書 12-1〜12-5。状態の持ち主はここだけ(GUIは表示するだけ)。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import psutil

from . import pidfile
from .command import PRIORITIES, LaunchConfig, build_command, priority_flag, priority_label
from .console import LineSplitter, RingBuffer, strip_ansi
from .events import EventBus, LogLine, PlayersChanged, StateChanged, Warn
from .logparse import MCSM_PREFIX, Level, parse_line
from .players import BDS_CONNECTED, parse_list, parse_presence, record_xuid
from .precheck import Problem, has_fatal, run_prechecks
from .state import Action, State, check_action, check_transition

log = logging.getLogger(__name__)

CRASH_TAIL_LINES = 20
_SAVED = re.compile(r"^Saved the game\b", re.IGNORECASE)
SAVE_WAIT = 120.0


class SaveHoldError(Exception):
    pass


STOP_COMMANDS = {"stop"}
CONSOLE_STOP_WINDOW = 60.0  # stop を送ってからこの秒数以内の終了は、正常な停止とみなす


def is_stop_command(line: str, commands=STOP_COMMANDS) -> bool:
    """コンソールに打たれたのがサーバーを止めるコマンドか。

    Minecraftのコマンドは大文字小文字を区別するので「STOP」は対象外(サーバー側でも不明なコマンドになる)。
    """
    s = line.strip()
    if s.startswith("/"):
        s = s[1:]
    words = s.split()
    return bool(words) and words[0] in commands


class StartRefused(Exception):
    """起動前チェックで止まった。problems に日本語の理由が入る。"""

    def __init__(self, problems: list[Problem]) -> None:
        super().__init__("; ".join(p.message for p in problems if p.fatal) or "起動できません")
        self.problems = problems


class ServerManager:
    def __init__(
        self,
        name: str,
        server_dir: Path,
        launch: LaunchConfig,
        bus: EventBus,
        *,
        cmd_factory: Callable[[], list[str]] | None = None,
        precheck_fn: Callable[[], list[Problem]] | None = None,
        stop_timeout: float = 60.0,
        start_warn_after: float = 300.0,
        restart_delay: float = 10.0,
        restart_window: float = 600.0,
        restart_max: int = 3,
    ) -> None:
        self.name = name
        self.dir = Path(server_dir)
        self.launch = launch
        self.bus = bus
        self._cmd_factory = cmd_factory or (
            lambda: build_command(self.launch, nogui=self.kind.nogui, runtime=self.kind.runtime, server_dir=self.dir)
        )
        self._precheck_fn = precheck_fn or (
            lambda: run_prechecks(self.dir, self.launch.java_path, self.launch.jar_name, self.launch.xmx_mb)
        )
        self.stop_timeout = stop_timeout
        self.start_warn_after = start_warn_after
        self.restart_delay = restart_delay
        self.restart_window = restart_window
        self.restart_max = restart_max
        self._restart_times: list[float] = []  # 自動再起動した時刻(monotonic)
        self._restart_task: asyncio.Task | None = None
        self._unrecoverable: str | None = None  # やり直しても直らない理由(今回の起動で見つかったもの)
        self.suppress_auto_restart = False  # PCの終了中など、自動再起動してはいけないとき

        self.state = State.STOPPED
        self.ring = RingBuffer()
        self.last_exit_code: int | None = None
        self._lock = asyncio.Lock()
        self._proc: asyncio.subprocess.Process | None = None
        self._orphan: pidfile.PidRecord | None = None
        self._kill_requested = False
        self._tasks: set[asyncio.Task] = set()
        self.started_at: float | None = None  # 起動した時刻(UNIX秒)
        self._console_stop_at: float | None = None  # コンソールから stop を送った時刻
        self.online: list[str] = []  # オンラインのプレイヤー(参加順)
        self._save_waiters: list[asyncio.Future] = []  # 「Saved the game」を待つもの
        self._ps: psutil.Process | None = None  # 使用量の計測用
        self._usage_lock = threading.Lock()
        self.stopped_at: float | None = None  # 最後に止まった時刻(UNIX秒)
        # MCSM が裏で送ったコマンド(TPS の確認など)の返事をコンソールに出さないためのもの。True を返した行は出さない
        self.line_filter = None

    # ---------- 状態 ----------
    def _set_state(self, new: State, **info) -> None:
        check_transition(self.state, new)
        old, self.state = self.state, new
        log.info("[%s] %s -> %s %s", self.name, old.value, new.value, info or "")
        self.bus.publish(StateChanged(self.name, old, new, dict(info)))

    @property
    def kind(self):
        """サーバーの種類(.manager/instance.json)。種類で起動・停止のしかたが変わる。"""
        from .servertypes import kind_of

        return kind_of(self.dir)

    def _say(self, message: str) -> None:
        """MCSM自身のメッセージをコンソールに出す(サーバーのログとは区別する。判定には使わない)。"""
        text = MCSM_PREFIX + message
        self.ring.append(text)
        self.bus.publish(LogLine(self.name, text, Level.MCSM))

    def _warn(self, code: str, message: str) -> None:
        self.bus.publish(Warn(self.name, code, message))

    def _spawn_task(self, coro) -> asyncio.Task:
        t = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    # ---------- 状況 ----------
    @property
    def pid(self) -> int | None:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc.pid
        if self._orphan is not None:
            return self._orphan.pid
        return None

    def usage(self) -> dict:
        """CPU(%、PC全体比)とメモリ(MB)。動いていなければ None。"""
        pid = self.pid
        if pid is None:
            return {"cpu": None, "mem_mb": None}
        with self._usage_lock:  # 2つのスレッドから同時に測ると CPU の値がぶれる
            return self._usage(pid)

    def _usage(self, pid: int) -> dict:
        try:
            if self._ps is None or self._ps.pid != pid:
                self._ps = psutil.Process(pid)
                self._ps.cpu_percent(None)  # 初回は基準を取るだけ
                return {"cpu": 0.0, "mem_mb": round(self._ps.memory_info().rss / 1024**2)}
            cpu = self._ps.cpu_percent(None) / (psutil.cpu_count() or 1)
            return {"cpu": round(cpu, 1), "mem_mb": round(self._ps.memory_info().rss / 1024**2)}
        except psutil.Error:
            self._ps = None
            return {"cpu": None, "mem_mb": None}

    # ---------- 起動時の管理外検出 ----------
    def detect_orphan(self) -> bool:
        """コア起動時に呼ぶ。生きている記録があれば ORPHAN にする(STOPPED のときだけ)。"""
        if self.state is not State.STOPPED:
            return False
        rec = pidfile.find_orphan(self.dir)
        if rec is None:
            return False
        self._orphan = rec
        # STOPPED -> ORPHAN は初期状態の確定のため、遷移表を通さず直接設定する
        old, self.state = self.state, State.ORPHAN
        self.bus.publish(StateChanged(self.name, old, State.ORPHAN, {"pid": rec.pid}))
        self._spawn_task(self._watch_orphan())
        return True

    async def _watch_orphan(self) -> None:
        while self.state is State.ORPHAN:
            await asyncio.sleep(2.0)
            if self.state is not State.ORPHAN:
                return
            alive = await asyncio.to_thread(pidfile.find_orphan, self.dir)
            if alive is None and self.state is State.ORPHAN:
                self._orphan = None
                self._set_state(State.STOPPED, reason="orphan_exited")
                return

    # ---------- 操作 ----------
    async def start(self) -> list[Problem]:
        """起動する。警告(非致命)があれば返す。致命的なら StartRefused。"""
        async with self._lock:
            check_action(self.state, Action.START)  # 連打・二重起動はここで拒否(E1)
            self._cancel_auto_restart()
            problems = await asyncio.to_thread(self._precheck_fn)
            if has_fatal(problems):
                raise StartRefused(problems)
            cmd = self._cmd_factory()
            self._kill_requested = False
            self._unrecoverable = None
            self.last_exit_code = None
            flags = 0
            kwargs: dict = {}
            prio = self.launch.priority if self.launch.priority in PRIORITIES else "normal"
            if os.name == "nt":
                flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | priority_flag(prio)
                kwargs["creationflags"] = flags
            else:
                kwargs["start_new_session"] = True
            rt = self.kind.runtime
            if rt == "native":
                self._say(f"サーバーを起動しています({self.launch.jar_name} / 優先度: {priority_label(prio)})")
                if os.name != "nt":
                    kwargs["env"] = {**os.environ, "LD_LIBRARY_PATH": "."}  # Linux 版の BDS は自分のフォルダのライブラリを使う
            elif rt == "php":
                self._say(f"PHPを起動しています(PHP: {self.launch.java_path} / 優先度: {priority_label(prio)})")
            else:
                self._say(
                    f"Javaを起動しています(Java: {self.launch.java_path} / メモリ: {self.launch.xms_mb}〜{self.launch.xmx_mb} MB"
                    f" / 優先度: {priority_label(prio)})"
                )
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=str(self.dir),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    **kwargs,
                )
            except (OSError, ValueError) as e:
                # 起動前チェックをすり抜けた起動失敗(例: 実行権限)。状態は変えず理由を返す
                self._say(f"起動できませんでした: {e}")
                raise StartRefused([Problem("spawn", f"プロセスを起動できませんでした: {e}")]) from e
            self._proc = proc
            self.started_at = time.time()
            self._ps = None
            self._set_state(State.STARTING, pid=proc.pid)
            try:
                await asyncio.to_thread(pidfile.write_pid, self.dir, proc.pid)
            except OSError as e:
                self._warn("pidfile", f"PID記録を書けませんでした: {e}")
            reader = self._spawn_task(self._read_loop(proc))
            self._spawn_task(self._wait_loop(proc, reader))
            self._spawn_task(self._start_slow_watch(proc))
            if prio != "normal" and os.name == "nt":
                self._spawn_task(self._check_priority(proc.pid, prio))
            return [p for p in problems if not p.fatal]

    # ---------- 自動再起動(設計書 17-2) ----------
    def _cancel_auto_restart(self) -> None:
        t, self._restart_task = self._restart_task, None
        if t is not None and not t.done() and t is not asyncio.current_task():
            t.cancel()

    def _plan_auto_restart(self) -> None:
        if not self.launch.auto_restart or self.suppress_auto_restart:
            return
        if self._unrecoverable:
            self._say(f"{self._unrecoverable}のため、自動では再起動しません")
            return
        now = time.monotonic()
        self._restart_times = [t for t in self._restart_times if now - t < self.restart_window]
        if len(self._restart_times) >= self.restart_max:
            minutes = round(self.restart_window / 60)
            msg = f"{minutes}分の間に{self.restart_max}回再起動しても落ちたため、自動再起動をやめました。ログを確認してください"
            self._say(msg)
            self._warn("auto_restart_gave_up", msg)
            return
        self._restart_times.append(now)
        n = len(self._restart_times)
        self._say(f"{self.restart_delay:.0f}秒後に自動で再起動します({n}/{self.restart_max}回目)")
        self._restart_task = self._spawn_task(self._auto_restart_later())

    async def _auto_restart_later(self) -> None:
        await asyncio.sleep(self.restart_delay)
        if self.state is not State.CRASHED:
            return  # 待っている間に誰かが操作した
        self._restart_task = None
        try:
            await self.start()
        except StartRefused as e:
            self._say(f"自動再起動できませんでした: {e}")
            self._warn("auto_restart_failed", f"自動再起動できませんでした: {e}")
        except Exception as e:
            log.info("[%s] 自動再起動を見送りました: %s", self.name, e)

    async def _check_priority(self, pid: int, prio: str) -> None:
        """指定した優先度になっているか確かめる。違っても止めず、1行知らせるだけ(設計書 16-5)。"""
        want = getattr(psutil, PRIORITIES[prio][2], None)
        try:
            got = await asyncio.to_thread(lambda: psutil.Process(pid).nice())
        except psutil.Error:
            return  # すぐ終了したなど。ここでは何もしない
        if want is not None and got != want:
            self._say(f"優先度を「{priority_label(prio)}」にできませんでした(通常のまま動きます)")

    async def stop(self) -> None:
        """安全停止(stopを送る)。終了の完了は待たない。停止処理中は強制終了を使えない。"""
        async with self._lock:
            check_action(self.state, Action.STOP)
            self._set_state(State.STOPPING)
            proc = self._proc
            self._spawn_task(self._stop_slow_watch(proc))
            cmd = self.kind.stop_command
            if await self._write_line(cmd):
                self._say(f"停止コマンド({cmd})を送りました。保存が終わるまで待っています")
            else:
                self._warn("already_exited", "すでに終了しています")

    async def restart(self) -> None:
        """安全停止が完了したあとで起動し直す。停止が時間切れなら中止する。"""
        async with self._lock:
            check_action(self.state, Action.RESTART)
        await self.stop()
        if not await self.wait_for_state({State.STOPPED, State.CRASHED}, self.stop_timeout):
            self._warn("restart_aborted", "停止に時間がかかっているため、再起動を中止しました")
            return
        if self.state is State.STOPPED:
            await self.start()

    async def kill(self) -> bool:
        """強制終了。呼び出し側(サービス層/GUI)が確認ダイアログを出してから呼ぶ。"""
        self._cancel_auto_restart()
        async with self._lock:
            check_action(self.state, Action.KILL)
            if self.state is State.ORPHAN:
                rec = self._orphan
                ok = await asyncio.to_thread(pidfile.kill_pid, rec) if rec else True
                if ok:
                    pidfile.clear_pid(self.dir)
                    self._orphan = None
                    self._set_state(State.STOPPED, reason="orphan_killed")
                else:
                    self._warn("kill_failed", "強制終了に失敗しました(権限を確認してください)")
                return ok
            proc = self._proc
            self._kill_requested = True
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            return True

    async def send_command(self, text: str) -> None:
        async with self._lock:
            check_action(self.state, Action.SEND_COMMAND)
            lines = [ln for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if ln.strip()]
            for ln in lines:
                if self.state is not State.RUNNING:
                    return  # 途中で停止処理に入ったら、残りは送らない
                if is_stop_command(ln, self.kind.stop_commands):
                    # コンソールから打った stop。状態はサーバーが本当に止まり始めたとき(ログ)に変える。
                    # ログが出ずに終わった場合も、直後の終了なら正常な停止として扱う
                    self._console_stop_at = time.monotonic()
                if not await self._write_line(ln):
                    self._warn("already_exited", "すでに終了しています")
                    return

    async def _write_line(self, text: str) -> bool:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            return False
        try:
            proc.stdin.write((text + "\n").encode("utf-8"))
            await proc.stdin.drain()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    async def wait_for_state(self, targets: set[State], timeout: float) -> bool:
        async def _poll() -> None:
            while self.state not in targets:
                await asyncio.sleep(0.05)

        try:
            await asyncio.wait_for(_poll(), timeout)
            return True
        except TimeoutError:
            return False

    # ---------- バックグラウンドタスク ----------
    async def _read_loop(self, proc: asyncio.subprocess.Process) -> None:
        splitter = LineSplitter()
        assert proc.stdout is not None
        errors = 0
        while True:
            try:
                chunk = await proc.stdout.read(4096)
            except Exception:
                log.exception("[%s] ログ読み取りで例外", self.name)
                errors += 1
                if errors >= 5:
                    self._warn("read_error", "コンソールの読み取りに問題が起きました")
                    return
                continue
            if not chunk:
                break
            self._handle_lines(splitter.feed(chunk))
        self._handle_lines(splitter.flush())

    def _handle_lines(self, lines: list[str]) -> None:
        for raw_text in lines:
            try:
                self._handle_line(raw_text)
            except Exception:
                log.exception("[%s] ログ行の処理で例外", self.name)

    def _handle_line(self, raw_text: str) -> None:
        text = strip_ansi(raw_text)
        parsed = parse_line(text)
        if self.line_filter is not None and self.line_filter(parsed.message):
            return
        self.ring.append(text)
        self.bus.publish(LogLine(self.name, text, parsed.level))
        if parsed.is_done and self.state is State.STARTING:
            self._set_state(State.RUNNING)
            self._spawn_task(self._write_line("list"))  # 念のため今いる人を取り直す
        self._track_players(parsed.message)
        if parsed.level is not Level.UNKNOWN and _SAVED.match(parsed.message.strip()):
            for f in self._save_waiters:
                if not f.done():
                    f.set_result(True)
            self._save_waiters.clear()
        if parsed.is_stopping and self.state is State.RUNNING:
            # ゲーム内の /stop やプラグインによる停止も、正常な停止として扱う
            self._set_state(State.STOPPING, reason="server")
            self._spawn_task(self._stop_slow_watch(self._proc))
        if parsed.is_bind_failure:
            self._unrecoverable = "ポートが使用中"
            self._warn("port", "ポートが使用中です。使っているプログラムを閉じるか、ポートを変更してください。")

    @contextlib.asynccontextmanager
    async def hold_saves(self):
        """稼働中なら自動保存を止めて全部書き出してから中に入る。出るときに必ず保存を再開する。

        停止中は何もしない(ファイルは動かないので、そのまま固めてよい)。
        """
        if self.state is not State.RUNNING or not self.kind.save_hold:
            yield False  # プロキシは保存の止め方がない(ワールドを持たないので、そのまま固めてよい)
            return
        fut = asyncio.get_running_loop().create_future()
        self._save_waiters.append(fut)
        held = False
        try:
            if not await self._write_line("save-off"):
                raise SaveHoldError("サーバーにコマンドを送れませんでした")
            held = True
            if not await self._write_line("save-all flush"):
                raise SaveHoldError("サーバーにコマンドを送れませんでした")
            try:
                await asyncio.wait_for(asyncio.shield(fut), SAVE_WAIT)
            except TimeoutError as e:
                raise SaveHoldError("サーバーの保存が終わりませんでした。時間をおいて試してください。") from e
            yield True
        finally:
            if fut in self._save_waiters:
                self._save_waiters.remove(fut)
            if held and self.state is State.RUNNING:
                await self._write_line("save-on")

    def _set_online(self, names: list[str]) -> None:
        if names != self.online:
            self.online = names
            self.bus.publish(PlayersChanged(self.name, list(names)))

    def _track_players(self, message: str) -> None:
        msg = message.strip()
        style = self.kind.players
        p = parse_presence(msg, style)
        if p and style == "bds" and p[0] == "join":
            m = BDS_CONNECTED.match(msg)
            if m and m.group("xuid"):
                record_xuid(self.dir, p[1], m.group("xuid"))  # 止まっているときに OP にできるように覚えておく
        if p:
            kind, name = p
            names = [n for n in self.online if n != name]
            if kind == "join":
                names.append(name)
            self._set_online(names)
            return
        lst = parse_list(msg)
        if lst is not None:
            self._set_online(lst)

    async def _wait_loop(self, proc: asyncio.subprocess.Process, reader: asyncio.Task) -> None:
        code = await proc.wait()
        # 出力を読み切ってから状態を確定する(最後のログ行を落とさない)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(reader), 5.0)
        self.last_exit_code = code
        await asyncio.to_thread(pidfile.clear_pid, self.dir)
        if self._proc is proc:
            self._proc = None
            self.started_at = None
            self._ps = None
        tail = self.ring.tail(CRASH_TAIL_LINES)
        console_stop = self._console_stop_at is not None and time.monotonic() - self._console_stop_at <= CONSOLE_STOP_WINDOW
        self._console_stop_at = None
        self._set_online([])
        for f in self._save_waiters:
            if not f.done():
                f.set_exception(SaveHoldError("保存の途中でサーバーが止まりました"))
        self._save_waiters.clear()
        if self.state is State.RUNNING and console_stop:
            self._set_state(State.STOPPING, reason="console")
        self.stopped_at = time.time()
        if self.state is State.STOPPING or self._kill_requested:
            # 停止要求後の終了は終了コードが何でも正常な停止(コードは記録する)
            if self.state is State.STOPPING:
                self._say(f"サーバーが停止しました(終了コード {code})")
                self._set_state(State.STOPPED, exit_code=code)
            else:
                self._say(f"強制終了しました(終了コード {code})")
                self._set_state(State.STOPPED, exit_code=code, killed=True)
        elif self.state in (State.STARTING, State.RUNNING):
            self._say(f"サーバーが予期せず終了しました(終了コード {code})")
            self._set_state(State.CRASHED, exit_code=code, tail=tail)
            self._plan_auto_restart()
        self._kill_requested = False

    async def _stop_slow_watch(self, proc) -> None:
        await asyncio.sleep(self.stop_timeout)
        if self.state is State.STOPPING and self._proc is proc:
            self._warn("stop_slow", "停止に時間がかかっています(ワールド保存中の可能性があります)。終了するまでお待ちください。")

    async def _start_slow_watch(self, proc) -> None:
        await asyncio.sleep(self.start_warn_after)
        if self.state is State.STARTING and self._proc is proc:
            self._warn("start_slow", "起動に時間がかかっています(大きなワールドの可能性があります)。")

    async def shutdown_tasks(self) -> None:
        """コア終了時の後始末(サーバー自体は止めない)。"""
        for t in list(self._tasks):
            t.cancel()
        for t in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
