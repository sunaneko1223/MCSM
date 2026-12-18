"""サービス層。GUI(将来はWeb/Androidも)はここ(を包んだAPI)だけを通してコアを操作する。"""

from __future__ import annotations

import asyncio as _asyncio
import dataclasses
import hashlib
import json
import os
import shutil as _shutil
import threading as _threading
import time as _time
from dataclasses import asdict
from pathlib import Path

import psutil as _psutil

from ..core import (
    autoplan,
    backups,
    bepacks,
    firewall,
    fwhelper,
    javadl,
    javafind,
    market,
    players,
    plugins,
    portfwd,
    propschema,
    servertypes,
    sources,
    worlds,
    yamlkv,
)
from ..core.command import MAX_PATH_WARN, PRIORITIES, LaunchConfig
from ..core.conflict import clashes
from ..core.console import decode_line, strip_ansi
from ..core.creator import (
    CreateRequest,
    default_servers_root,
    folder_name_problem,
    new_job,
    php_path,
    read_instance,
    run_create,
    staging_dir,
)
from ..core.download import Cancelled as DlCancelled
from ..core.download import DownloadError, download
from ..core.events import EventBus, JobProgress, ServersChanged
from ..core.ipv6 import global_ipv6 as _global_ipv6
from ..core.manager import SaveHoldError, ServerManager, StartRefused
from ..core.precheck import Problem, java_ok, port_in_use, read_port, read_port_v6
from ..core.properties import PropertiesConflict, PropertiesFile
from ..core.scheduler import BACKUP_FIELDS, TASK_FIELDS
from ..core.state import ALLOWED_ACTIONS, State
from ..core.trash import InUse, TrashUnavailable, delete_permanently, send_to_trash
from ..core.ziputil import Cancelled as ZipCancelled


class ServiceError(Exception):
    def __init__(self, code: str, message: str, detail: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _max_players(server_dir: Path) -> int | None:
    try:
        if servertypes.kind_of(server_dir).props == "pnx":
            return int(yamlkv.get(server_dir / "pnx.yml", "settings.maxPlayers") or 20)
        return int(PropertiesFile.load(server_dir / "server.properties").get("max-players", "20"))
    except (ValueError, OSError):
        return None


def _create_jvm_args(raw) -> tuple[str, ...]:
    """作成時のJVM引数。起動設定の保存と同じ決まり(改行なし・メモリと -jar は専用の欄)。"""
    args = raw.split() if isinstance(raw, str) else [str(a) for a in (raw or [])]
    args = [a for a in args if a.strip()]
    if any(any(c in a for c in "\r\n\x00") for a in args):
        raise ServiceError("invalid", "JVM引数に使えない文字があります")
    if any(a.startswith(("-Xmx", "-Xms", "-jar")) for a in args):
        raise ServiceError("invalid", "メモリや -jar はJVM引数ではなく専用の欄で指定してください")
    return tuple(args)


def _launch_from(d: dict) -> LaunchConfig:
    """登録ファイルの起動設定を読む。知らない項目(新しい版で増えたもの)は無視し、足りない項目は既定値にする。"""
    import dataclasses

    names = {f.name for f in dataclasses.fields(LaunchConfig)}
    return LaunchConfig(**{k: v for k, v in d.items() if k in names})


def _read_log_tail(path: Path, n: int, max_bytes: int = 2 * 1024 * 1024) -> tuple[list[str], float | None]:
    """ログファイルの最後の n 行(大きなファイルでも末尾 max_bytes だけ読む)。読めなければ空。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
        mtime = path.stat().st_mtime
    except OSError:
        return [], None
    raw_lines = data.split(b"\n")
    if size > max_bytes:
        raw_lines = raw_lines[1:]  # 途中から読んだ最初の行は欠けているので捨てる
    lines = [strip_ansi(decode_line(b.rstrip(b"\r"))) for b in raw_lines if b.strip()]
    return lines[-n:], mtime


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def settings_note(actor: str, keys: list[str]) -> str:
    """設定を保存したときのコンソールの一行。項目は 3 つまで並べ、残りは件数にする。"""
    shown = "、".join(keys[:3]) + (f" ほか {len(keys) - 3} 件" if len(keys) > 3 else "")
    return f"{actor} が設定を保存しました({shown})"


class ServerService:
    def __init__(
        self,
        registry_path: Path,
        bus: EventBus | None = None,
        servers_root: Path | None = None,
        jar_lookup=None,
        **manager_kwargs,
    ) -> None:
        self.bus = bus or EventBus()
        _psutil.cpu_percent(None)  # PC全体のCPUの基準を取っておく(初回の値は意味がないため)
        self._registry = registry_path
        self._backups_root_arg = manager_kwargs.pop("backups_root", None)
        self._mk = manager_kwargs
        self._managers: dict[str, ServerManager] = {}
        self.servers_root = Path(servers_root) if servers_root else default_servers_root()
        self._jar_lookup = jar_lookup or sources.jar_for
        self._jobs: dict = {}
        self._last: dict[str, dict[str, dict]] = {}  # サーバー → まとまり → 最後の変更(設計 5.4。履歴は持たない)
        self._staging_record = registry_path.with_name("creating.json")
        self.backups_root = Path(self._backups_root_arg or backups.default_backups_root())
        self._load()
        self._cleanup_leftover_staging()
        from ..core.scheduler import ScheduleStore

        self.schedules = ScheduleStore(registry_path.with_name("schedules.json"))
        # MCSM がダウンロードした Java の置き場所(C:\\MCSM\\java)。PCの Java には触れない
        self.java_root = Path(os.environ.get("MCSM_JAVA_ROOT") or self.servers_root.parent / "java")
        javafind.MANAGED_ROOT = str(self.java_root)
        self._java_cfg_path = registry_path.with_name("java.json")
        # ポート開放(UPnP): 起動したら開けて、止まったら閉じる
        self.ports = portfwd.Forwarder()
        self._ext_check: dict[str, dict] = {}
        self._fw_cache: dict[str, tuple] = {}
        self._fw_dir = registry_path.parent / "fw"  # 手伝い役(Windows ファイアウォール)とのやりとり
        self._helper_cache: tuple[float, bool] = (0.0, False)
        self.bus.subscribe(self._on_port_event)

    # ---- 登録 ----
    @property
    def registry_path(self) -> Path:
        return self._registry

    def _load(self) -> None:
        if not self._registry.exists():
            return
        try:
            data = json.loads(self._registry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # 壊れた登録ファイルは退避して空から始める(握りつぶさない)
            try:
                self._registry.replace(self._registry.with_suffix(".broken"))
            except OSError:
                pass
            return
        for s in data.get("servers", []):
            try:
                m = self._register(s["name"], Path(s["dir"]), _launch_from(s["launch"]), save=False)
                m.description = str(s.get("description", ""))
            except (KeyError, TypeError, ServiceError):
                continue

    def _save(self) -> None:
        data = {
            "servers": [
                {"name": m.name, "dir": str(m.dir), "launch": asdict(m.launch), "description": getattr(m, "description", "")}
                for m in self._managers.values()
            ]
        }
        tmp = self._registry.with_suffix(".tmp")
        self._registry.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._registry)

    def _register(self, name: str, directory: Path, launch: LaunchConfig, save: bool = True) -> ServerManager:
        name = name.strip()
        if not name:
            raise ServiceError("bad_name", "サーバー名を入力してください")
        if name in self._managers:
            raise ServiceError("dup_name", "この名前は登録済みです")
        key = _norm(directory)
        if any(_norm(m.dir) == key for m in self._managers.values()):
            raise ServiceError("dup_dir", "このフォルダは登録済みです")  # E13
        m = ServerManager(name, directory, launch, self.bus, **self._mk)
        m.description = ""
        self._managers[name] = m
        if save:
            self._save()
            self.bus.publish(ServersChanged())
        return m

    def add_server(self, name: str, directory: Path, launch: LaunchConfig) -> list[Problem]:
        self._register(name, directory, launch)
        warns = []
        if len(str(directory)) > MAX_PATH_WARN:
            warns.append(Problem("long_path", "パスが長すぎます。短い場所に移動してください。", fatal=False))
        return warns

    async def remove_server(self, name: str) -> None:
        """登録を解除する。フォルダやワールドは消さない。動いているサーバーは解除できない。"""
        m = self._get(name)
        if m.state not in (State.STOPPED, State.CRASHED):
            raise ServiceError("busy", "起動中・稼働中・停止処理中・管理外のサーバーは、登録を解除できません。先に停止してください。")
        await m.shutdown_tasks()
        del self._managers[name]
        self._save()
        self.schedules.remove(name)
        self._last.pop(name, None)
        self.bus.publish(ServersChanged())

    # ---- 設定(ステップ③) ----
    def _stopped(self, m: ServerManager, what: str) -> None:
        if m.state not in (State.STOPPED, State.CRASHED):
            raise ServiceError("busy", f"{what}は、サーバーを停止してから行ってください")

    def _schema(self, m: ServerManager) -> str | None:
        return m.kind.props

    def _read_config(self, m: ServerManager) -> tuple[dict[str, str], str | None]:
        """(値, ファイルのハッシュ)。設定ファイルの種類は Java版・統合版公式・PocketMine が server.properties、PowerNukkitX が pnx.yml。"""
        schema = self._schema(m)
        if schema == "pnx":
            path = m.dir / "pnx.yml"
            try:
                data = path.read_bytes()
            except OSError:
                return {}, None
            keys = [i.key for i in propschema.PNX_ITEMS]
            return yamlkv.values(path, keys), hashlib.sha256(data).hexdigest()
        pf = PropertiesFile.load(m.dir / "server.properties", raw_utf8=m.kind.edition == "be")
        return pf.values(), pf.fingerprint

    # ---- 保存の競合(設計 5.4) ----
    def last_change(self, name: str, section: str) -> dict | None:
        return self._last.get(name, {}).get(section)

    def _check_clash(self, name: str, section: str, current: dict, changes: dict, base: dict | None, force: bool) -> None:
        """base(読んだときの値)が来ていて、ほかの人が同じ項目を先に変えていたら断る。base がなければ今どおり上書き。"""
        if base is None or force:
            return
        keys = clashes(current, base, changes)
        if keys:
            raise ServiceError("conflict", "ほかの人が先に変えました", detail={"keys": keys, "last": self.last_change(name, section)})

    def _record(self, name: str, section: str, actor: str, before: dict, after: dict, keys) -> None:
        """実際に変わった項目だけ、最後の変更として持ち、コンソールに残す。何も変わっていなければ何もしない。"""
        diff = {k: [before.get(k), after.get(k)] for k in keys if str(before.get(k)) != str(after.get(k))}
        if diff:
            self._last.setdefault(name, {})[section] = {"by": actor, "at": _time.time(), "changes": diff}
            self.note(name, settings_note(actor, list(diff)))

    def get_settings(self, name: str) -> dict:
        m = self._get(name)
        schema = self._schema(m)
        items = propschema.items_for(schema)
        values, fp = self._read_config(m) if schema else ({}, None)
        keys = {i.key for i in items}
        known = [dict(i.to_dict(), value=values.get(i.key, i.default), present=i.key in values) for i in items] if schema else []
        extra = [{"key": k, "value": v} for k, v in values.items() if k not in keys] if schema not in (None, "pnx") else []
        return {
            "groups": list(propschema.GROUPS),
            "items": known,
            "extra": extra,
            "fingerprint": fp,
            "exists": fp is not None,
            "schema": schema,
            "config_file": propschema.CONFIG_FILE.get(schema or "", ""),
            "kind": self._kind_info(m),
            "running": m.state in (State.STARTING, State.RUNNING, State.STOPPING),
            "launch": asdict(m.launch),
            "description": getattr(m, "description", ""),
            "name": m.name,
            "dir": str(m.dir),
        }

    def save_properties(
        self,
        name: str,
        changes: dict[str, str],
        fingerprint: str | None,
        base: dict | None = None,
        force: bool = False,
        actor: str = "PC",
    ) -> dict:
        m = self._get(name)
        schema = self._schema(m)
        if schema is None:
            raise ServiceError("unsupported", "このサーバーの設定は、設定ファイルを直接編集してください")
        problems = {}
        known = {i.key: i for i in propschema.items_for(schema)}
        for k, v in changes.items():
            if not propschema.valid_key(k) or (schema == "pnx" and k not in known):
                problems[k] = "項目名が正しくありません"
                continue
            prob = propschema.validate(k, str(v), schema)
            if prob:
                problems[k] = prob
        port_keys = [k for k in (propschema.PORT_KEY.get(schema), "server-portv6") if k]
        for pk in port_keys:
            if pk in changes and pk not in problems:
                port = int(changes[pk])
                if any(o is not m and port in (read_port(o.dir), read_port_v6(o.dir)) for o in self._managers.values()):
                    problems[pk] = f"ポート {port} は別のサーバーが使っています"
        if problems:
            raise ServiceError("invalid", "入力に問題があります", detail=problems)
        conflict = "設定ファイルが外で変更されています。読み込み直してから変更してください。"
        if schema == "pnx":
            path = m.dir / "pnx.yml"
            _v, fp = self._read_config(m)
            if fp is None:
                raise ServiceError("no_config", "pnx.yml がまだありません。一度サーバーを起動すると作られます。")
            before = _v
            if base is None and fp != fingerprint:
                raise ServiceError("conflict", conflict)
            self._check_clash(name, "properties", before, changes, base, force)
            try:
                yamlkv.set_many(path, {k: yamlkv.dump_scalar(str(v), known[k].kind) for k, v in changes.items()})
            except OSError as e:
                raise ServiceError("io", f"保存できませんでした({e})。") from e
            new_fp = self._read_config(m)[1]
        else:
            pf = PropertiesFile.load(m.dir / "server.properties", raw_utf8=m.kind.edition == "be")
            before = pf.values()
            # base が来たら、ファイルの印ではなく項目ごとに見て、読み直した内容に changes だけを当てる
            if base is None and pf.fingerprint != fingerprint:
                raise ServiceError("conflict", conflict)
            self._check_clash(name, "properties", before, changes, base, force)
            for k, v in changes.items():
                pf.set(k, str(v))
            try:
                pf.save()
            except PropertiesConflict as e:
                raise ServiceError("conflict", conflict) from e
            except OSError as e:
                raise ServiceError("io", f"保存できませんでした({e})。元のファイルは変わっていません。") from e
            new_fp = pf.fingerprint
        self._record(name, "properties", actor, before, {k: str(v) for k, v in changes.items()}, changes)
        running = m.state in (State.STARTING, State.RUNNING, State.STOPPING)
        return {"fingerprint": new_fp, "restart_needed": running}

    def _kind_info(self, m: ServerManager) -> dict:
        k = m.kind
        return {
            "key": k.key,
            "proxy": k.proxy,
            "edition": k.edition,
            "runtime": k.runtime,
            "protocol": k.protocol,
            "props": k.props,
            "players": k.players,
            "addon_label": k.addon_label,
            "addons": k.addon_dir is not None,
            "addon_ext": k.addon_ext,
        }

    def save_launch(self, name: str, launch: dict, base: dict | None = None, force: bool = False, actor: str = "PC") -> None:
        m = self._get(name)
        self._stopped(m, "起動設定の変更")
        before = asdict(m.launch)
        ja = launch.get("jvm_args")
        changes = launch | {"jvm_args": ja.split()} if isinstance(ja, str) else launch
        self._check_clash(name, "launch", before, changes, base, force)
        try:
            xmx = int(launch.get("xmx_mb", m.launch.xmx_mb))
            xms = int(launch.get("xms_mb", m.launch.xms_mb))
        except (TypeError, ValueError) as e:
            raise ServiceError("invalid", "メモリは数字で指定してください") from e
        if xmx < 512 or xms < 128 or xms > xmx:
            raise ServiceError("invalid", "メモリは最大512MB以上、最小は最大以下にしてください")
        java = str(launch.get("java_path") or m.launch.java_path).strip()
        args = launch.get("jvm_args", m.launch.jvm_args)
        if isinstance(args, str):
            args = args.split()
        if not isinstance(args, list) or any(not isinstance(a, str) or any(c in a for c in "\r\n\x00") for a in args):
            raise ServiceError("invalid", "JVM引数に使えない文字があります")
        if any(a.startswith(("-Xmx", "-Xms", "-jar")) for a in args):
            raise ServiceError("invalid", "メモリや -jar はJVM引数ではなく専用の欄で指定してください")
        prio = str(launch.get("priority", m.launch.priority) or "normal")
        if prio not in PRIORITIES:
            raise ServiceError("invalid", "優先度は 通常・通常以上・高 から選んでください")
        auto = launch.get("auto_restart", m.launch.auto_restart)
        if not isinstance(auto, bool):
            raise ServiceError("invalid", "自動再起動の設定が正しくありません")
        m.launch = LaunchConfig(java, m.launch.jar_name, xms, xmx, list(args), prio, auto, list(m.launch.app_args))
        self._save()
        self._record(name, "launch", actor, before, asdict(m.launch), changes)
        self.bus.publish(ServersChanged())

    def save_backup_settings(self, name: str, d: dict, base: dict | None = None, force: bool = False, actor: str = "PC") -> dict:
        """自動バックアップの設定。確かめられなければ ScheduleError。"""
        self._get(name)
        before = self.schedules.get(name)["backup"]
        changes = {k: v for k, v in d.items() if k in BACKUP_FIELDS}  # 画面が送り返した PC 側の値(last_run など)は見ない
        self._check_clash(name, "backup", before, changes, base, force)
        after = self.schedules.set_backup(name, d)
        self._record(name, "backup", actor, before, after, changes)
        self.schedules_changed(name)
        return after

    def update_schedule(self, name: str, task_id: str, d: dict, base: dict | None = None, force: bool = False, actor: str = "PC") -> dict:
        """予定を書き換える。見つからない・確かめられなければ ScheduleError。"""
        self._get(name)
        section = f"schedule:{task_id}"
        before = next((t for t in self.schedules.get(name)["tasks"] if t["id"] == task_id), {})
        changes = {k: v for k, v in d.items() if k in TASK_FIELDS}
        if before:  # 消されていたら、競合ではなく「見つかりません」にする
            self._check_clash(name, section, before, changes, base, force)
        after = self.schedules.update_task(name, task_id, d)
        self._record(name, section, actor, before, after, changes)
        self.schedules_changed(name)
        return after

    def set_description(self, name: str, text: str) -> None:
        m = self._get(name)
        m.description = text.replace("\r", " ").replace("\n", " ").strip()[:200]
        self._save()
        self.bus.publish(ServersChanged())

    def set_icon(self, name: str, png: bytes | None) -> None:
        m = self._get(name)
        path = m.dir / "server-icon.png"
        if png is None:
            path.unlink(missing_ok=True)
            return
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) < 24:
            raise ServiceError("invalid", "画像ファイル(PNG)を指定してください")
        w = int.from_bytes(png[16:20], "big")
        h = int.from_bytes(png[20:24], "big")
        if (w, h) != (64, 64):
            raise ServiceError("invalid", "アイコンは64×64のPNGにしてください")
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(png)
        os.replace(tmp, path)

    def rename_server(self, name: str, new_name: str) -> str:
        """名前とフォルダ名を一緒に変える。停止中のみ。失敗したら何も変えない。"""
        m = self._get(name)
        self._stopped(m, "名前の変更")
        new_name = new_name.strip()
        if new_name == name:
            return name
        prob = folder_name_problem(new_name)
        if prob:
            raise ServiceError("bad_name", prob)
        if new_name in self._managers:
            raise ServiceError("dup_name", "この名前は登録済みです")
        new_dir = m.dir.parent / new_name
        same_dir = _norm(new_dir) == _norm(m.dir)  # 大文字小文字だけの変更(Windows)
        if not same_dir and new_dir.exists():
            raise ServiceError("dir_exists", f"「{new_name}」というフォルダがすでにあります")
        if len(str(new_dir)) > MAX_PATH_WARN:
            raise ServiceError("long_path", "新しいパスが長すぎます")
        try:
            if same_dir:
                tmp = m.dir.with_name(m.dir.name + ".renaming")
                os.rename(m.dir, tmp)
                os.rename(tmp, new_dir)
            else:
                os.rename(m.dir, new_dir)
        except OSError as e:
            raise ServiceError(
                "in_use", f"フォルダ名を変えられませんでした({e.strerror or e})。フォルダを開いているプログラムを閉じてください。"
            ) from e
        del self._managers[name]
        m.name, m.dir = new_name, new_dir
        self._managers[new_name] = m
        old_b, new_b = self.backups_root / name, self.backups_root / new_name
        if old_b.is_dir() and not new_b.exists():
            try:
                os.rename(old_b, new_b)
            except OSError:
                pass  # バックアップの付け替えに失敗してもサーバーの名前変更は有効(古い名前のフォルダに残る)
        self._save()
        self.schedules.rename(name, new_name)
        if name in self._last:
            self._last[new_name] = self._last.pop(name)
        self.bus.publish(ServersChanged())
        return new_name

    async def delete_server(self, name: str, permanent: bool = False) -> dict:
        """フォルダごと削除。既定はごみ箱へ。ごみ箱が使えないときは permanent=True の確認が必要。"""
        m = self._get(name)
        self._stopped(m, "サーバーの削除")
        try:
            if permanent:
                await _asyncio.to_thread(delete_permanently, m.dir)
            else:
                await _asyncio.to_thread(send_to_trash, m.dir)
        except TrashUnavailable as e:
            raise ServiceError("no_trash", "ごみ箱に移せませんでした。完全に削除してよいか確認してください。") from e
        except (InUse, OSError) as e:
            raise ServiceError("in_use", str(e)) from e
        await m.shutdown_tasks()
        del self._managers[name]
        self._save()
        self.schedules.remove(name)
        self._last.pop(name, None)
        self.bus.publish(ServersChanged())
        return {"trashed": not permanent}

    # ---- プレイヤー(ステップ③) ----
    def get_players(self, name: str) -> dict:
        m = self._get(name)
        style = m.kind.players
        try:
            if style in ("bds", "txt"):
                lists = players.read_lists_be(m.dir, style)
            elif style is None:
                lists = {"ops": [], "whitelist": [], "bans": [], "ipbans": []}
            else:
                lists = players.read_lists(m.dir)
        except players.PlayerError as e:
            raise ServiceError("broken", str(e)) from e
        return {"online": list(m.online), "running": m.state is State.RUNNING, "style": style, **lists}

    async def player_action(self, name: str, action: str, target: str, reason: str = "") -> dict:
        m = self._get(name)
        style = m.kind.players
        if action not in players.ACTIONS:
            raise ServiceError("invalid", "その操作はできません")
        if style is None:
            raise ServiceError("invalid", "このサーバーではプレイヤーを管理できません")
        be = style in ("bds", "txt")
        ip_action = action in ("ban_ip", "pardon_ip")
        if be and style == "bds" and action in ("ban", "pardon", "ban_ip", "pardon_ip"):
            raise ServiceError("invalid", "統合版公式サーバーには BAN の仕組みがありません(キックか許可リストを使ってください)")
        ok = bool(players.IP_RE.match(target)) if ip_action else players.valid_name(target, style)
        if not ok:
            if ip_action:
                msg = "IPアドレスが正しくありません"
            elif be:
                msg = "プレイヤー名(ゲーマータグ)は英数字・_・空白の16文字以内です"
            else:
                msg = "プレイヤー名は英数字と _ の16文字以内です"
            raise ServiceError("invalid", msg)
        reason = players.clean_reason(reason)
        if m.state is State.RUNNING:
            if style == "bds" and action in ("op", "deop") and target.lower() not in (n.lower() for n in m.online):
                # 統合版公式の op は、入っている人にしか効かない → 覚えている xuid で permissions.json を書いて読み直させる
                try:
                    await _asyncio.to_thread(players.apply_offline_be, m.dir, style, action, target)
                except players.PlayerError as e:
                    raise ServiceError("player", str(e)) from e
                await m.send_command("permission reload")
                return {"via": "file"}
            cmd = players.command_for_be(style, action, target, reason) if be else players.command_for(action, target, reason)
            await m.send_command(cmd)
            return {"via": "command"}
        if m.state not in (State.STOPPED, State.CRASHED):
            raise ServiceError("busy", "起動中・停止処理中は変更できません。少し待ってから試してください")
        if action == "kick":
            raise ServiceError("invalid", "サーバーが止まっているので、キックはできません")
        try:
            if be:
                await _asyncio.to_thread(players.apply_offline_be, m.dir, style, action, target)
            else:
                await _asyncio.to_thread(players.apply_offline, m.dir, action, target, reason)
        except players.PlayerError as e:
            raise ServiceError("player", str(e)) from e
        return {"via": "file"}

    # ---- 汎用ジョブ(ステップ④) ----
    def _new_job(self, server: str, label: str):
        job = new_job(server)
        job.kind = "task"
        job.stage = label
        self._jobs[job.id] = {"job": job, "target": None, "staging": "", "req": None}
        self.bus.publish(JobProgress(job.to_dict()))
        return job

    def _progress_cb(self, job, prefix: str, lo: int, hi: int):
        loop = _asyncio.get_running_loop()
        last = [0.0]

        def cb(done: int, total: int) -> None:
            import time as _t

            now = _t.monotonic()
            if now - last[0] < 0.2 and done < total:
                return
            last[0] = now
            job.percent = lo + int((hi - lo) * min(1.0, done / max(total, 1)))
            job.stage = f"{prefix} {done / 1024**2:.0f} / {total / 1024**2:.0f} MB"
            loop.call_soon_threadsafe(self.bus.publish, JobProgress(job.to_dict()))

        return cb

    def _report(self, job, stage: str | None = None, percent: int | None = None) -> None:
        if stage is not None:
            job.stage = stage
        if percent is not None:
            job.percent = percent
        self.bus.publish(JobProgress(job.to_dict()))

    def _start_job(self, job, coro) -> dict:
        async def runner():
            try:
                await coro
                job.state, job.percent = "done", 100
                if not job.stage or job.stage.endswith("MB"):
                    job.stage = "完了"
            except (ZipCancelled, DlCancelled):
                job.state, job.stage = "cancelled", "取り消しました"
            except ServiceError as e:
                job.state, job.stage, job.message = "error", "失敗しました", e.message
            except (
                worlds.WorldError,
                backups.BackupError,
                plugins.PluginError,
                market.MarketError,
                DownloadError,
                SaveHoldError,
            ) as e:
                job.state, job.stage, job.message = "error", "失敗しました", str(e)
            except OSError as e:
                job.state, job.stage, job.message = "error", "失敗しました", f"ファイル操作に失敗しました({e})"
            except Exception as e:
                job.state, job.stage, job.message = "error", "失敗しました", f"想定外のエラー: {e}"
            self.bus.publish(JobProgress(job.to_dict()))
            if job.state == "done":
                self.bus.publish(ServersChanged())

        t = _asyncio.get_running_loop().create_task(runner())
        self._bg = getattr(self, "_bg", set())
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return job.to_dict()

    def _check_free(self, folder: Path, need: int) -> None:
        try:
            free = _shutil.disk_usage(folder).free
        except OSError:
            return
        if free < need + 200 * 1024**2:
            raise ServiceError("disk", f"空き容量が足りません(約{(need + 200 * 1024**2) // 1024**2}MB必要です)")

    # ---- ワールド(ステップ④) ----
    def _wdir(self, m: ServerManager) -> Path:
        """ワールドの置き場所(Java版はサーバーのフォルダ、統合版は worlds フォルダ)。"""
        return m.dir / m.kind.world_dir if m.kind.world_dir else m.dir

    def _level_name(self, m: ServerManager) -> str:
        schema = self._schema(m) or "je"
        default = {"bds": "Bedrock level"}.get(schema, "world")
        values, _fp = self._read_config(m)
        return values.get(propschema.LEVEL_KEY[schema], default) or default

    def _set_config(self, m: ServerManager, changes: dict[str, str]) -> None:
        """MCSM が決める設定(ワールド名・シード値)を書く。pnx.yml がまだなければ書けない。"""
        schema = self._schema(m) or "je"
        if schema == "pnx":
            path = m.dir / "pnx.yml"
            if not path.is_file():
                raise ServiceError("no_config", "pnx.yml がまだありません。一度サーバーを起動してから変更してください。")
            kinds = {i.key: i.kind for i in propschema.PNX_ITEMS}
            yamlkv.set_many(path, {k: yamlkv.dump_scalar(v, kinds.get(k, "text")) for k, v in changes.items()})
            return
        pf = PropertiesFile.load(m.dir / "server.properties", raw_utf8=m.kind.edition == "be")
        for k, v in changes.items():
            pf.set(k, v)
        pf.save()

    async def list_worlds(self, name: str) -> dict:
        m = self._get(name)
        level = self._level_name(m)
        items = await _asyncio.to_thread(worlds.list_worlds, self._wdir(m), level)
        return {"worlds": items, "active": level, "running": m.state is State.RUNNING}

    def set_active_world(self, name: str, world: str) -> None:
        m = self._get(name)
        self._stopped(m, "使うワールドの切り替え")
        if folder_name_problem(world) or not worlds.is_world(self._wdir(m) / world):
            raise ServiceError("invalid", "そのワールドは見つかりません")
        self._set_config(m, {propschema.LEVEL_KEY[self._schema(m) or "je"]: world})

    def new_world(self, name: str, world: str, seed: str | None) -> None:
        """新しいワールドを使うように設定する。ワールド自体は次の起動でサーバーが作る(設計書 19-3)。"""
        m = self._get(name)
        self._stopped(m, "ワールドの新規作成")
        world = (world or "").strip()
        prob = folder_name_problem(world)
        if prob:
            raise ServiceError("bad_name", prob)
        if worlds.world_folders(self._wdir(m), world) or (self._wdir(m) / world).exists():
            raise ServiceError("dir_exists", f"「{world}」というフォルダがすでにあります。別の名前にしてください")
        seed = (seed or "").strip()
        if len(seed) > 100 or "\n" in seed:
            raise ServiceError("invalid", "シード値が長すぎます")
        schema = self._schema(m) or "je"
        changes = {propschema.LEVEL_KEY[schema]: world}
        if propschema.SEED_KEY[schema]:
            changes[propschema.SEED_KEY[schema]] = seed
        self._set_config(m, changes)

    async def delete_world(self, name: str, world: str, permanent: bool) -> dict:
        """使っていないワールドを消す(停止中だけ。ごみ箱へ)。"""
        m = self._get(name)
        self._stopped(m, "ワールドの削除")
        if folder_name_problem(world) or not worlds.is_world(self._wdir(m) / world):
            raise ServiceError("invalid", "そのワールドは見つかりません")
        if world == self._level_name(m):
            raise ServiceError("in_use", "使用中のワールドは削除できません。先に別のワールドを使うようにしてください")

        def work() -> None:
            for f in worlds.world_folders(self._wdir(m), world):
                if permanent:
                    delete_permanently(f)
                else:
                    send_to_trash(f)

        try:
            await _asyncio.to_thread(work)
        except TrashUnavailable as e:
            raise ServiceError("no_trash", "ごみ箱に移せませんでした。完全に削除してよいか確認してください。") from e
        except (InUse, OSError) as e:
            raise ServiceError("in_use", f"削除できませんでした({e})") from e
        return {"trashed": not permanent}

    def import_world(self, name: str, source: str, new_name: str, activate: bool, actor: str = "") -> dict:
        m = self._get(name)
        src = Path(source)
        if not src.exists():
            raise ServiceError("invalid", "選んだファイル・フォルダが見つかりません")
        if folder_name_problem(new_name):
            raise ServiceError("bad_name", folder_name_problem(new_name))
        if (self._wdir(m) / new_name).exists():
            raise ServiceError("dir_exists", f"「{new_name}」というフォルダがすでにあります")
        if activate and m.state not in (State.STOPPED, State.CRASHED):
            raise ServiceError("busy", "使うワールドに切り替えるのは、サーバーを停止してから行ってください")
        job = self._new_job(name, "ワールドを取り込んでいます")

        async def work():
            self._wdir(m).mkdir(parents=True, exist_ok=True)
            await _asyncio.to_thread(
                worlds.import_world, self._wdir(m), src, new_name, self._progress_cb(job, "取り込み中", 2, 95), job.cancel
            )
            if activate:
                self.set_active_world(m.name, new_name)
                if actor:
                    self.note(name, f"{actor} がワールドを「{new_name}」に切り替えました")
            self._report(job, "取り込みました", 100)

        return self._start_job(job, work())

    def export_world(self, name: str, world: str, out_path: str) -> dict:
        m = self._get(name)
        out = Path(out_path)
        if out.suffix.lower() != ".zip":
            raise ServiceError("invalid", "保存先は .zip を指定してください")
        if folder_name_problem(world) or not worlds.world_folders(self._wdir(m), world):
            raise ServiceError("invalid", "そのワールドはまだありません")
        job = self._new_job(name, "ワールドを書き出しています")

        async def work():
            async with m.hold_saves() as held:
                if held:
                    self._report(job, "サーバーの保存を待っています", 2)
                await _asyncio.to_thread(
                    worlds.export_world, self._wdir(m), world, out, self._progress_cb(job, "書き出し中", 5, 98), job.cancel
                )
            self._report(job, f"書き出しました: {out.name}", 100)

        return self._start_job(job, work())

    def reset_world(self, name: str, world: str, seed: str | None) -> dict:
        m = self._get(name)
        self._stopped(m, "ワールドの作り直し")
        if seed is not None and (len(seed) > 100 or "\n" in seed or "\r" in seed):
            raise ServiceError("invalid", "シード値が長すぎるか、使えない文字があります")
        if folder_name_problem(world) or not worlds.is_world(self._wdir(m) / world):
            raise ServiceError("invalid", "そのワールドは見つかりません")
        job = self._new_job(name, "作り直しの前にバックアップしています")

        async def work():
            await self._backup(m, job, "pre_reset", f"ワールド「{world}」を作り直す前", 0, 85)
            self._stopped(m, "ワールドの作り直し")
            self._report(job, "ワールドを消しています", 90)
            await _asyncio.to_thread(worlds.delete_world_folders, self._wdir(m), world)
            sk = propschema.SEED_KEY[self._schema(m) or "je"]
            if seed is not None and sk:
                self._set_config(m, {sk: seed})
            self._report(job, "作り直しました(次の起動で新しく作られます)", 100)

        return self._start_job(job, work())

    # ---- バックアップ(ステップ④) ----
    def _bdir(self, m: ServerManager) -> Path:
        return self.backups_root / m.name

    async def _backup(self, m: ServerManager, job, kind: str, note: str, lo: int, hi: int) -> dict:
        size = await _asyncio.to_thread(lambda: sum(p.stat().st_size for p in m.dir.rglob("*") if p.is_file()))
        self._bdir(m).mkdir(parents=True, exist_ok=True)
        self._check_free(self._bdir(m), size)
        async with m.hold_saves() as held:
            if held:
                self._report(job, "サーバーの保存を待っています", lo + 1)
            return await _asyncio.to_thread(
                backups.create, m.dir, self._bdir(m), kind, note, self._progress_cb(job, "バックアップ中", lo + 2, hi), job.cancel
            )

    def list_backups(self, name: str) -> dict:
        m = self._get(name)
        return {"backups": backups.list_backups(self._bdir(m)), "dir": str(self._bdir(m))}

    async def auto_backup(self, name: str, keep: int, max_days: int) -> dict:
        """自動バックアップを作り(終わるまで待つ)、古い自動バックアップを片付ける。"""
        m = self._get(name)
        job = self._new_job(name, "自動バックアップしています")
        done = _asyncio.get_running_loop().create_future()

        async def work():
            try:
                meta = await self._backup(m, job, "auto", "自動", 0, 95)
                self._report(job, "古い自動バックアップを片付けています", 96)
                await self.prune_auto_backups(name, keep, max_days)
                self._report(job, f"自動バックアップしました({meta['size'] / 1024**2:.0f} MB)", 100)
                done.set_result(meta)
            except BaseException as e:
                if not done.done():
                    done.set_exception(e)
                raise

        self._start_job(job, work())
        return await done

    async def prune_auto_backups(self, name: str, keep: int, max_days: int) -> list[str]:
        """自動で作ったものだけを、残す数・日数に合わせてごみ箱へ。手動のものには触らない。"""
        import time as _t

        m = self._get(name)
        autos = sorted(
            (b for b in backups.list_backups(self._bdir(m)) if b.get("kind") == "auto"), key=lambda b: b["created_at"], reverse=True
        )
        drop = autos[keep:]
        if max_days > 0:
            limit = _t.time() - max_days * 86400
            drop += [b for b in autos[:keep] if b["created_at"] < limit]
        removed = []
        for b in drop:
            try:
                await self.delete_backup(name, b["id"], permanent=False)
                removed.append(b["id"])
            except ServiceError:
                pass  # ごみ箱が使えないときは消さない(勝手に完全削除はしない)
        return removed

    def create_backup(self, name: str, note: str, actor: str = "") -> dict:
        m = self._get(name)
        job = self._new_job(name, "バックアップしています")

        async def work():
            meta = await self._backup(m, job, "manual", note, 0, 99)
            self._report(job, f"バックアップしました({meta['size'] / 1024**2:.0f} MB)", 100)
            if actor:
                self.note(name, f"{actor} がバックアップを作りました")

        return self._start_job(job, work())

    def restore_backup(self, name: str, backup_id: str, actor: str = "") -> dict:
        m = self._get(name)
        self._stopped(m, "復元")
        try:
            z = backups.path_of(self._bdir(m), backup_id)
        except backups.BackupError as e:
            raise ServiceError("not_found", str(e)) from e
        job = self._new_job(name, "バックアップを確認しています")

        async def work():
            await _asyncio.to_thread(backups.verify, z)
            self._report(job, "復元の前に今の状態をバックアップしています", 3)
            await self._backup(m, job, "pre_restore", f"{backup_id} を復元する前", 3, 50)
            self._stopped(m, "復元")
            self._report(job, "復元しています", 52)
            await _asyncio.to_thread(backups.restore, m.dir, z, self._progress_cb(job, "復元中", 52, 99), job.cancel)
            self._report(job, "復元しました", 100)
            if actor:
                self.note(name, f"{actor} がバックアップから戻しました")

        return self._start_job(job, work())

    async def delete_backup(self, name: str, backup_id: str, permanent: bool) -> dict:
        m = self._get(name)

        def remover(p: Path) -> None:
            if permanent:
                p.unlink()
            else:
                send_to_trash(p)

        try:
            await _asyncio.to_thread(backups.delete, self._bdir(m), backup_id, remover)
        except backups.BackupError as e:
            raise ServiceError("not_found", str(e)) from e
        except TrashUnavailable as e:
            raise ServiceError("no_trash", "ごみ箱に移せませんでした。完全に削除してよいか確認してください。") from e
        except (InUse, OSError) as e:
            raise ServiceError("in_use", f"削除できませんでした({e})") from e
        return {"trashed": not permanent}

    def set_backup_note(self, name: str, backup_id: str, note: str) -> None:
        m = self._get(name)
        try:
            backups.set_note(self._bdir(m), backup_id, note)
        except (backups.BackupError, KeyError) as e:
            raise ServiceError("not_found", "そのバックアップは見つかりません") from e

    # ---- プラグイン(ステップ④) ----
    def _plugin_server(self, m: ServerManager) -> str:
        """プラグイン/Modを探すときのMinecraftのバージョン(プロキシは絞らないので空)。"""
        info = read_instance(m.dir)
        kind = servertypes.get(info.get("type"))
        if kind.addon_dir is None:
            raise ServiceError("vanilla", "Vanillaはプラグインを使えません(Paperなら使えます)")
        if kind.key == "pocketmine":
            return str(info.get("version") or "")  # Poggit: PocketMine のバージョン(5.x)で絞る
        return "" if not kind.uses_mc_version else str(info.get("version") or "")

    def _which(self, m: ServerManager, which: str | None):
        """(which, 検索に使う種類)。which="mods" はハイブリッド(Mohist・Arclight)の Mod 側だけ。"""
        kind = servertypes.kind_of(m.dir)
        if which in (None, "", "plugins"):
            return None, kind
        if which != "mods" or not kind.hybrid:
            raise ServiceError("invalid", "このサーバーでは Mod の切り替えは使えません")
        return "mods", servertypes.mod_kind(kind, read_instance(m.dir).get("loader"))

    async def list_plugins(self, name: str, which: str | None = None) -> dict:
        m = self._get(name)
        info = read_instance(m.dir)
        which, mk = self._which(m, which)
        items = await _asyncio.to_thread(plugins.list_plugins, m.dir, which)
        kind = servertypes.get(info.get("type"))
        return {
            "which": which or "plugins",
            "hybrid": kind.hybrid,
            "mod_loader": servertypes.mod_kind(kind, info.get("loader")).modrinth_loaders[0] if kind.hybrid else None,
            "plugins": items,
            "vanilla": kind.addon_dir is None,
            "addon_label": mk.addon_label,
            "hangar": mk.hangar_platform is not None,
            # 検索先: Java版は Modrinth(+Hangar)、PocketMine は Poggit の保管庫、ほかの統合版はなし
            "sources": ["poggit"] if kind.key == "pocketmine" else ([] if kind.edition == "be" else ["modrinth"]),
            "mc_version": info.get("version"),
            "running": m.state is State.RUNNING,
        }

    def toggle_plugin(self, name: str, file: str, enabled: bool, which: str | None = None) -> str:
        m = self._get(name)
        which, _k = self._which(m, which)
        try:
            return plugins.set_enabled(m.dir, file, enabled, which)
        except plugins.PluginError as e:
            raise ServiceError("invalid", str(e)) from e
        except OSError as e:
            raise ServiceError("in_use", f"切り替えられませんでした({e})。サーバーを停止してから試してください") from e

    async def delete_plugin(self, name: str, file: str, permanent: bool, which: str | None = None) -> dict:
        m = self._get(name)
        which, _k = self._which(m, which)
        try:
            p = plugins._file(m.dir, file, which)
            await _asyncio.to_thread(p.unlink if permanent else (lambda: send_to_trash(p)))
        except plugins.PluginError as e:
            raise ServiceError("invalid", str(e)) from e
        except TrashUnavailable as e:
            raise ServiceError("no_trash", "ごみ箱に移せませんでした。完全に削除してよいか確認してください。") from e
        except (InUse, OSError) as e:
            raise ServiceError("in_use", f"削除できませんでした({e})。サーバーを停止してから試してください") from e
        return {"trashed": not permanent}

    # ---- 統合版公式のアドオン(リソースパック・ビヘイビアーパック) ----
    def _bds(self, name: str) -> ServerManager:
        m = self._get(name)
        if m.kind.key != "bds":
            raise ServiceError("invalid", "アドオンは統合版公式サーバー(Bedrock)だけで使えます")
        return m

    def _pack_world(self, m: ServerManager) -> Path:
        return self._wdir(m) / self._level_name(m)

    async def list_packs(self, name: str) -> dict:
        m = self._bds(name)
        world = self._pack_world(m)
        packs = await _asyncio.to_thread(bepacks.list_packs, m.dir, world)
        values, _fp = self._read_config(m)
        return {
            **packs,
            "world": world.name,
            "required": values.get("texturepack-required", "false").lower() == "true",
            "running": m.state is State.RUNNING,
        }

    def toggle_pack(self, name: str, kind: str, folder: str, enabled: bool) -> None:
        m = self._bds(name)
        try:
            bepacks.set_enabled(m.dir, self._pack_world(m), kind, folder, enabled)
        except bepacks.PackError as e:
            raise ServiceError("invalid", str(e)) from e
        except OSError as e:
            raise ServiceError("io", f"切り替えられませんでした({e})") from e

    async def delete_pack(self, name: str, kind: str, folder: str, permanent: bool) -> dict:
        m = self._bds(name)
        try:
            p = await _asyncio.to_thread(bepacks.remove, m.dir, self._pack_world(m), kind, folder)
            await _asyncio.to_thread((lambda: _shutil.rmtree(p)) if permanent else (lambda: send_to_trash(p)))
        except bepacks.PackError as e:
            raise ServiceError("invalid", str(e)) from e
        except TrashUnavailable as e:
            raise ServiceError("no_trash", "ごみ箱に移せませんでした。完全に削除してよいか確認してください。") from e
        except (InUse, OSError) as e:
            raise ServiceError("in_use", f"削除できませんでした({e})。サーバーを停止してから試してください") from e
        return {"trashed": not permanent}

    async def add_pack_file(self, name: str, path: str) -> dict:
        m = self._bds(name)
        try:
            done = await _asyncio.to_thread(bepacks.install, m.dir, self._pack_world(m), Path(path))
        except bepacks.PackError as e:
            raise ServiceError("invalid", str(e)) from e
        except OSError as e:
            raise ServiceError("io", f"入れられませんでした({e})") from e
        return {"added": done, "running": m.state is State.RUNNING}

    def set_pack_required(self, name: str, value: bool) -> None:
        m = self._bds(name)
        try:
            self._set_config(m, {"texturepack-required": "true" if value else "false"})
        except (OSError, PropertiesConflict) as e:
            raise ServiceError("io", f"保存できませんでした({e})") from e

    def add_plugin_file(self, name: str, path: str, which: str | None = None) -> dict:
        m = self._get(name)
        self._plugin_server(m)
        which, _k = self._which(m, which)
        try:
            return plugins.add_from_file(m.dir, Path(path), which)
        except plugins.PluginError as e:
            raise ServiceError("invalid", str(e)) from e

    async def market_search(self, name: str, source: str, query: str, sort: str, offset: int, which: str | None = None) -> dict:
        m = self._get(name)
        ver = self._plugin_server(m)
        which, kind = self._which(m, which)
        if which == "mods" and source != "modrinth":
            raise ServiceError("invalid", "Mod は Modrinth から探します")
        try:
            items = await _asyncio.to_thread(market.search, source, query.strip()[:100], ver, sort, max(0, offset), kind)
        except market.MarketError as e:
            raise ServiceError("market", str(e)) from e
        installed = await _asyncio.to_thread(plugins.installed_names, m.dir, which)
        return {
            "results": [dict(p.to_dict(), installed=p.title.lower() in installed or p.slug.lower() in installed) for p in items],
            "mc_version": ver,
        }

    async def market_releases(self, name: str, source: str, project_id: str, which: str | None = None) -> dict:
        m = self._get(name)
        ver = self._plugin_server(m)
        _w, kind = self._which(m, which)
        try:
            rels = await _asyncio.to_thread(market.releases, source, project_id, ver, kind)
            best = market.pick_best(rels)
            titles = {}
            if best and source == "modrinth":
                ids = [d["id"] for d in best.dependencies]
                titles = await _asyncio.to_thread(market.modrinth_titles, ids) if ids else {}
        except market.MarketError as e:
            raise ServiceError("market", str(e)) from e
        out = []
        for r in rels:
            d = r.to_dict()
            d["installable"] = r.installable
            for dep in d["dependencies"]:
                dep["title"] = dep["title"] or titles.get(dep["id"], dep["id"])
            out.append(d)
        return {"releases": out, "best": out[rels.index(best)] if best else None, "mc_version": ver}

    def install_plugins(self, name: str, targets: list[dict], which: str | None = None) -> dict:
        """targets = [{source, id, version?}]。それぞれ合う版を選んでダウンロードする。"""
        m = self._get(name)
        ver = self._plugin_server(m)
        which, kind = self._which(m, which)
        if not targets or len(targets) > 20:
            raise ServiceError("invalid", "入れるプラグインを選んでください")
        job = self._new_job(name, "プラグインを準備しています")

        async def work():
            d = plugins.plugins_dir(m.dir, which)
            d.mkdir(parents=True, exist_ok=True)
            done_names = []
            skipped = []
            n = len(targets)
            for i, t in enumerate(targets):
                lo, hi = int(100 * i / n), int(100 * (i + 1) / n)
                self._report(job, f"{t.get('title') or t['id']} のバージョンを選んでいます", lo)
                rels = await _asyncio.to_thread(market.releases, t["source"], t["id"], ver, kind)
                if t.get("version"):
                    rel = next((r for r in rels if r.version == t.get("version")), None)
                else:
                    rel = market.pick_best(rels)
                if rel is None:
                    raise market.MarketError(
                        f"{t.get('title') or t['id']}: このサーバーのバージョン({ver or '不明'})に対応したバージョンがありません"
                    )
                if not rel.installable:
                    raise market.MarketError(
                        f"{t.get('title') or t['id']}: ファイルが外部サイトにあるため自動では入れられません。配布ページから入れてください"
                        + (f"({rel.external_url})" if rel.external_url else "")
                    )
                dest = d / rel.filename
                if dest.exists() or (d / (rel.filename + ".disabled")).exists():
                    skipped.append(rel.filename)
                    continue
                if rel.git_sha1:  # Poggit の保管庫: Git のハッシュで確かめる
                    part = d / (rel.filename + ".mcsm-part")
                    await _asyncio.to_thread(
                        download,
                        rel.file_url,
                        part,
                        allow_unverified=True,
                        progress=self._progress_cb(job, f"{rel.filename}", lo, hi),
                        cancel=job.cancel,
                    )
                    if await _asyncio.to_thread(market.git_blob_sha1, part) != rel.git_sha1:
                        part.unlink(missing_ok=True)
                        raise market.MarketError(
                            f"{rel.filename}: ダウンロードしたファイルのハッシュが合いません。時間をおいて試してください"
                        )
                    os.replace(part, dest)
                else:
                    await _asyncio.to_thread(
                        download,
                        rel.file_url,
                        dest,
                        sha1=rel.sha1,
                        sha256=rel.sha256,
                        sha512=rel.sha512,
                        progress=self._progress_cb(job, f"{rel.filename}", lo, hi),
                        cancel=job.cancel,
                    )
                done_names.append(rel.filename)
            msg = f"{len(done_names)}個入れました" + (f"(すでにあるため飛ばした: {', '.join(skipped)})" if skipped else "")
            if m.state is State.RUNNING and done_names:
                msg += "。再起動すると使えます"
            self._report(job, msg, 100)

        return self._start_job(job, work())

    # ---- 統合版公式のアップデート ----
    BDS_CHECK_TTL = 6 * 3600  # 新しいバージョンを確かめる間隔(秒)

    async def _bds_latest(self, force: bool = False) -> dict:
        """{"release": "1.21.130.3", "preview": "..."}。6時間は覚えておく。"""
        import time as _t

        cache = getattr(self, "_bds_cache", None)
        if cache and not force and _t.time() - cache[0] < self.BDS_CHECK_TTL:
            return cache[1]
        try:
            vs = await _asyncio.to_thread(sources.bds_versions, True)
        except sources.SourceError as e:
            raise ServiceError("source", str(e)) from e
        d = {"release": next((v.id for v in vs if v.stable), ""), "preview": next((v.id for v in vs if not v.stable), "")}
        self._bds_cache = (_t.time(), d)
        return d

    def _instance_set(self, m: ServerManager, **kw) -> None:
        path = m.dir / ".manager" / "instance.json"
        d = read_instance(m.dir)
        d.update(kw)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    async def bds_update_info(self, name: str, force: bool = False) -> dict:
        m = self._bds(name)
        from ..core import bdsupdate

        info = read_instance(m.dir)
        cur = str(info.get("version") or "")
        latest = await self._bds_latest(force)
        preview = bool(info.get("preview"))
        if not preview and cur and latest["release"] and bdsupdate.newer(cur, latest["release"]):
            preview = True  # 正式版より新しい = プレビュー版で作った
        target = latest["preview"] if preview else latest["release"]
        return {
            "current": cur,
            "latest": target,
            "preview": preview,
            "available": bool(cur and target and bdsupdate.newer(target, cur)),
            "auto": bool(info.get("auto_update")),
            "running": m.state is State.RUNNING,
            "online": len(m.online),
            "updating": any(j["job"].server == name and j["job"].state == "running" for j in self._jobs.values()),
        }

    def set_bds_auto_update(self, name: str, on: bool) -> None:
        m = self._bds(name)
        self._instance_set(m, auto_update=bool(on))

    async def bds_update(self, name: str, force: bool = False, auto: bool = False) -> dict:
        """バックアップ → ダウンロードして確かめる → 止めて入れ替える → (動いていたら)起動。"""
        from ..core import bdsupdate
        from ..core.events import BdsUpdate

        m = self._bds(name)
        info = await self.bds_update_info(name)
        if info["updating"]:
            raise ServiceError("busy", "アップデートしています")
        if not info["available"]:
            raise ServiceError("latest", f"もう新しいバージョン({info['current']})です")
        if m.online and not force:
            raise ServiceError("players", f"{len(m.online)} 人が遊んでいます。止めてもいいか確かめてください")
        if m.state in (State.STARTING, State.STOPPING):
            raise ServiceError("busy", "起動中・停止中はアップデートできません")
        cur, target = info["current"], info["latest"]
        job = self._new_job(name, f"{target} にアップデートします")
        exe = sources.bds_exe()

        async def work():
            was_running = m.state is State.RUNNING
            try:
                self._report(job, "バックアップを作っています", 2)
                await self._backup(m, job, "pre_update", f"{target} にアップデートする前({cur})", 2, 35)
                jar = await _asyncio.to_thread(sources.bds_zip, target)
                zpath = m.dir / ".manager" / "update.zip"
                urls = [jar.url] + ([jar.extra["alt"]] if (jar.extra or {}).get("alt") else [])
                for i, url in enumerate(urls):
                    try:
                        await _asyncio.to_thread(
                            download,
                            url,
                            zpath,
                            allow_unverified=True,
                            progress=self._progress_cb(job, "ダウンロード", 35, 75),
                            cancel=job.cancel,
                            retries=2,
                            user_agent=sources.BROWSER_UA,
                        )
                        break
                    except DownloadError:
                        if i == len(urls) - 1:
                            raise
                self._report(job, "中身を確かめています", 76)
                await _asyncio.to_thread(bdsupdate.check_zip, zpath, exe)
                if m.state is State.RUNNING:
                    self._report(job, "サーバーを止めています", 78)
                    await m.stop()
                    if not await m.wait_for_state({State.STOPPED, State.CRASHED}, m.stop_timeout):
                        raise ServiceError("stop", "サーバーが止まらないので、入れ替えをやめました(バックアップは作ってあります)")
                self._report(job, "入れ替えています", 82)
                await _asyncio.to_thread(bdsupdate.apply_zip, zpath, m.dir, exe, job.cancel)
                zpath.unlink(missing_ok=True)
                self._instance_set(m, version=target, update_notified=target)
                if was_running:
                    self._report(job, "起動しています", 95)
                    await self.start(name)
                self._report(job, f"{target} にアップデートしました", 100)
                self.bus.publish(BdsUpdate(name, cur, target, "done", "自動で入れました" if auto else ""))
            except Exception as e:
                (m.dir / ".manager" / "update.zip").unlink(missing_ok=True)
                msg = getattr(e, "message", None) or str(e)
                self.bus.publish(BdsUpdate(name, cur, target, "failed", msg))
                if isinstance(e, bdsupdate.UpdateError):
                    raise ServiceError("update", msg) from e
                raise

        return self._start_job(job, work())

    async def bds_watch_once(self) -> None:
        """新しいバージョンを知らせる(1回だけ)。自動アップデートがオンなら、遊んでいる人がいないときに入れる。"""
        from ..core.events import BdsUpdate

        for name, m in list(self._managers.items()):
            if m.kind.key != "bds" or not m.dir.is_dir():
                continue
            try:
                info = await self.bds_update_info(name)
            except ServiceError:
                continue
            if not info["available"]:
                continue
            if read_instance(m.dir).get("update_notified") != info["latest"]:
                self._instance_set(m, update_notified=info["latest"])
                self.bus.publish(BdsUpdate(name, info["current"], info["latest"], "available"))
            if info["auto"] and not info["updating"] and not m.online and m.state in (State.RUNNING, State.STOPPED, State.CRASHED):
                try:
                    await self.bds_update(name, auto=True)
                except ServiceError:
                    pass

    # ---- 作成(ステップ②) ----
    def _cleanup_leftover_staging(self) -> None:
        """前回の作成中にコアが落ちて残った作業用フォルダを消す(C9)。"""
        try:
            paths = json.loads(self._staging_record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            paths = []
        for p in paths:
            if isinstance(p, str) and Path(p).name.endswith(".creating"):
                _shutil.rmtree(p, ignore_errors=True)
        self._write_staging([])

    def _write_staging(self, paths: list[str]) -> None:
        try:
            self._staging_record.parent.mkdir(parents=True, exist_ok=True)
            self._staging_record.write_text(json.dumps(paths, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _active_staging(self) -> list[str]:
        return [j["staging"] for j in self._jobs.values() if j["job"].state == "running"]

    async def catalog(self, server_type: str, snapshots: bool) -> list[dict]:
        try:
            vs = await _asyncio.to_thread(sources.list_versions, server_type, snapshots)
        except sources.SourceError as e:
            raise ServiceError("source", str(e)) from e
        return [{"id": v.id, "stable": v.stable} for v in vs]

    async def arclight_loaders(self, version: str) -> list[str]:
        try:
            return await _asyncio.to_thread(sources.arclight_loaders, version)
        except sources.SourceError as e:
            raise ServiceError("source", str(e)) from e

    async def pocketmine_php(self, version: str) -> str:
        return await _asyncio.to_thread(sources.pocketmine_php, version)

    async def java_status(self, version: str | None, server_type: str = "") -> dict:
        required = await _asyncio.to_thread(sources.required_java_for, server_type, version) if version else None
        maximum = sources.max_java_for(server_type, version)
        installs = await _asyncio.to_thread(javafind.find_all)
        chosen = javafind.choose(installs, required, maximum)
        size = 0
        if chosen is None:  # ダウンロードのボタンに大きさを出す(分からなければ出さない)
            try:
                size = (await _asyncio.to_thread(javadl.latest, self._download_major(required, maximum))).size
            except Exception:
                size = 0
        return {
            "required": required,
            "max": maximum,
            "installs": [{"path": j.path, "major": j.major} for j in installs],
            "chosen": {"path": chosen.path, "major": chosen.major} if chosen else None,
            "download_url": javafind.DOWNLOAD_URL,
            "auto_download": self.java_config()["auto_download"],
            "download_major": self._download_major(required, maximum),
            "download_size": size,
        }

    # ---- ポート開放 ----
    def _on_port_event(self, e) -> None:
        from ..core.events import StateChanged

        if not isinstance(e, StateChanged) or e.server not in self._managers:
            return
        m = self._managers[e.server]
        try:
            loop = _asyncio.get_running_loop()
        except RuntimeError:
            return
        cfg = portfwd.load(m.dir)
        if e.new is State.RUNNING and cfg["upnp"]:
            loop.create_task(self._ports_open(e.server))
            if cfg["fw_auto"]:
                loop.create_task(self._fw_auto(e.server, True))
        elif e.new in (State.STOPPED, State.CRASHED):
            if e.server in self.ports.opened:
                loop.create_task(self._ports_close(e.server))
            if cfg["fw_auto"]:
                loop.create_task(self._fw_auto(e.server, False))

    def _port_list(self, m: ServerManager) -> list[dict]:
        kind = m.kind
        src = "pnx.yml" if kind.props == "pnx" else ("config.yml" if kind.key == "waterdogpe" else "")
        return portfwd.ports_for(m.dir, kind.proxy, kind.addon_dir, kind.protocol, read_port_v6(m.dir), src)

    async def _ports_open(self, name: str) -> None:
        from ..core.events import PortsChanged

        m = self._managers.get(name)
        if m is None:
            return
        await _asyncio.to_thread(self.ports.open, name, self._port_list(m), tuple(portfwd.load(m.dir)["families"]))
        self.bus.publish(PortsChanged(name))
        say = self._get(name)._say
        if self.ports.opened.get(name):
            opened = "、".join(f"{p}/{pr}" for p, pr in self.ports.opened[name])
            say(f"ルーターのポートを開けました(IPv4: {opened})。止めると閉じます")
        if self.ports.errors.get(name):
            say(f"IPv4 のポートを開けられませんでした: {self.ports.errors[name]}")
        if self.ports.opened6.get(name):
            opened = "、".join(f"{p}/{pr}" for p, pr, _u in self.ports.opened6[name])
            say(f"ルーターの IPv6 のファイアウォールを開けました({opened})。止めると閉じます")
        elif self.ports.errors6.get(name):
            say(f"IPv6 は開けられませんでした: {self.ports.errors6[name]}")

    async def _ports_close(self, name: str) -> None:
        from ..core.events import PortsChanged

        await _asyncio.to_thread(self.ports.close, name)
        self.bus.publish(PortsChanged(name))

    async def renew_ports(self) -> None:
        """開けたポートの期限を延ばす(コアが定期的に呼ぶ)。"""
        import time as _t

        for name in self.ports.due(_t.time()):
            m = self._managers.get(name)
            if m is not None and m.state is State.RUNNING:
                await _asyncio.to_thread(self.ports.renew, name, self._port_list(m))

    async def close_all_ports(self) -> None:
        for name in list(self.ports.opened):
            await _asyncio.to_thread(self.ports.close, name)

    async def ports_info(self, name: str, fresh: bool = False) -> dict:
        m = self._get(name)
        cfg = portfwd.load(m.dir)
        lst = self._port_list(m)
        for p in lst:
            p["status"] = self.ports.status_of(name, p["port"], p["proto"])
        fw = await self._fw_status(m, lst, fresh=fresh)
        ip6 = await _asyncio.to_thread(_global_ipv6)
        helper = await _asyncio.to_thread(self.helper_ok)  # schtasks を呼ぶことがあるので別のスレッドで
        return {
            "upnp": cfg["upnp"],
            "families": cfg["families"],
            "ipv6_pc": bool(ip6),
            "ipv6_addr": ip6 or "",
            "ports": lst,
            "router": self.ports.router_info(),
            "error": self.ports.errors.get(name, ""),
            "error6": self.ports.errors6.get(name, ""),
            "public": self.public_addresses(name),
            "running": m.state is State.RUNNING,
            "external": self._ext_check.get(name),
            "firewall": {**fw, "auto": cfg["fw_auto"] and helper, "helper": helper},
            "protos": list(portfwd.PROTOS),
        }

    async def set_ports_config(
        self, name: str, upnp: bool | None = None, add: dict | None = None, remove: int | None = None, families: list | None = None
    ) -> dict:
        m = self._get(name)
        cfg = portfwd.load(m.dir)
        if add is not None:
            try:
                e = portfwd.clean_extra(add)
            except portfwd.PortError as err:
                raise ServiceError("invalid", str(err)) from err
            if any(p["port"] == e["port"] and p["proto"] == e["proto"] for p in self._port_list(m)):
                raise ServiceError("invalid", f"ポート {e['port']}({e['proto']})はもう一覧にあります")
            cfg["extra"].append(e)
        if remove is not None:
            if not 0 <= remove < len(cfg["extra"]):
                raise ServiceError("invalid", "そのポートは見つかりません")
            cfg["extra"].pop(remove)
        if upnp is not None:
            cfg["upnp"] = bool(upnp)
        if families is not None:
            fam = [f for f in ("v4", "v6") if f in families]
            if not fam:
                raise ServiceError("invalid", "IPv4 か IPv6 のどちらかは選んでください")
            cfg["families"] = fam
            self._ext_check.pop(name, None)  # 前の結果は使わない
        try:
            await _asyncio.to_thread(portfwd.save, m.dir, cfg)
        except OSError as e:
            raise ServiceError("io", f"保存できませんでした({e})") from e
        running = m.state is State.RUNNING
        if running and cfg["upnp"]:
            if name in self.ports.opened:
                await self._ports_close(name)  # 一覧が変わったので開け直す
            await self._ports_open(name)
        elif name in self.ports.opened:
            await self._ports_close(name)
        if cfg["fw_auto"]:
            await self._fw_auto(name, running and cfg["upnp"])  # ポートが変わったら作り直す・自動開放をやめたら外す
        return await self.ports_info(name)

    # ---- Windows ファイアウォールの自動(手伝い役) ----
    def helper_ok(self, fresh: bool = False) -> bool:
        import time as _t

        if not fwhelper.supported():
            return False
        t, ok = self._helper_cache
        if fresh or _t.monotonic() - t > 30:
            ok = fwhelper.installed()
            self._helper_cache = (_t.monotonic(), ok)
        return ok

    async def _fw_auto(self, name: str, on: bool) -> None:
        """起動したら このサーバーの Java とポートを許可、止めたら外す(手伝い役があるときだけ・確認なし)。"""
        from ..core.events import PortsChanged

        m = self._managers.get(name)
        if m is None or not await _asyncio.to_thread(self.helper_ok):
            return
        op = fwhelper.set_op(name, self._program(m), self._port_list(m)) if on else fwhelper.remove_op(name)
        try:
            await _asyncio.to_thread(fwhelper.run, self._fw_dir, [op])
        except fwhelper.HelperError as e:
            m._say(f"Windows ファイアウォールを変えられませんでした: {e}")
        self._fw_cache.pop(name, None)
        self.bus.publish(PortsChanged(name))

    async def enable_fw_auto(self, name: str, disable: list[str] | None = None) -> dict:
        """このサーバーの Windows ファイアウォールを自動にする(手伝い役がなければ、最初に1回だけ準備する)。"""
        m = self._get(name)
        lst = self._port_list(m)
        cur = await self._fw_status(m, lst, fresh=True)
        known = {r["id"] for r in cur.get("broad", []) + cur.get("block", [])}
        ids = [i for i in (disable or []) if i in known]  # 見つけたものだけ(ほかのルールは触らない)
        cfg = portfwd.load(m.dir)
        on = m.state is State.RUNNING and cfg["upnp"]
        ops = ([fwhelper.disable_op(ids)] if ids else []) + ([fwhelper.set_op(name, self._program(m), lst)] if on else [])
        try:
            if await _asyncio.to_thread(self.helper_ok, True):
                await _asyncio.to_thread(fwhelper.run, self._fw_dir, ops)
            else:
                await _asyncio.to_thread(fwhelper.install, self._fw_dir, ops)  # Windows の確認が1回出る
                self.helper_ok(fresh=True)
        except fwhelper.HelperError as e:
            raise ServiceError("firewall", str(e)) from e
        cfg["fw_auto"] = True
        await _asyncio.to_thread(portfwd.save, m.dir, cfg)
        await self._fw_status(m, lst, fresh=True)
        return await self.ports_info(name)

    def helper_info(self) -> dict:
        return {"supported": fwhelper.supported(), "installed": self.helper_ok(fresh=True)}

    async def uninstall_helper(self) -> dict:
        """手伝い役を削除する(MCSM のルールも消す。Windows の確認が出る)。"""
        try:
            await _asyncio.to_thread(fwhelper.uninstall)
        except fwhelper.HelperError as e:
            raise ServiceError("firewall", str(e)) from e
        self._fw_cache.clear()
        self.helper_ok(fresh=True)
        return self.helper_info()

    async def check_router(self, name: str) -> dict:
        self._get(name)
        await _asyncio.to_thread(self.ports.gateway, True)
        return await self.ports_info(name)

    async def check_external(self, name: str) -> dict:
        import time as _t

        m = self._get(name)
        if m.state is not State.RUNNING:
            raise ServiceError("not_running", "サーバーを起動してから確認してください(動いているサーバーにつないで確かめます)")
        from ..core.ipv6 import global_ipv6

        plist = self._port_list(m)
        port = plist[0]["port"]
        be = m.kind.edition == "be"
        port6 = next((p["port"] for p in plist if p["name"] == "Minecraft(IPv6)"), port)  # 統合版公式は IPv6 だけ別のポート
        # 確かめるのは開いているもの(UPnP がオフなら、手動で開けたかもしれないので両方)
        opened = self.ports.is_open(name)
        cfg = portfwd.load(m.dir)
        upnp_on, fam = cfg["upnp"], cfg["families"]
        res: dict = {"at": _t.time(), "port": port}
        if "v4" in fam and (opened["v4"] or not upnp_on):
            try:
                ip = await _asyncio.to_thread(portfwd.global_ip, self.ports.gw)
                res["v4"] = {"ok": await _asyncio.to_thread(portfwd.check_external, ip, port, be), "ip": ip}
            except portfwd.PortError as e:
                res["v4"] = {"ok": False, "ip": "", "error": str(e)}
        # IPv6 は UPnP で開けられなくても、手動で許可した・ルーターが元々通している、ことがあるので確かめる
        ip6 = None
        if "v6" in fam:
            ip6 = self.ports.ip6 if opened["v6"] else await _asyncio.to_thread(global_ipv6)
        if ip6:
            try:
                res["v6"] = {"ok": await _asyncio.to_thread(portfwd.check_external, ip6, port6, be), "ip": ip6}
                if port6 != port:
                    res["v6"]["port"] = port6
            except portfwd.PortError as e:
                res["v6"] = {"ok": False, "ip": ip6, "error": str(e)}
        if "v4" not in res and "v6" not in res:
            raise ServiceError("check_failed", "開いているポートがありません(UPnP で開けられなかった可能性があります)")
        self._ext_check[name] = res
        return res

    @staticmethod
    def pc_name() -> str:
        """この PC の名前(スマホのアプリ・Web版に出す)。"""
        import socket as _socket

        return _socket.gethostname()

    def public_addresses(self, name: str) -> dict:
        """友達に伝えるアドレス(開いているもの・外から確かめられたものだけ)。"""
        m = self._managers.get(name)
        if m is None or m.state is not State.RUNNING:
            return {"v4": None, "v6": None}
        port = read_port(m.dir)
        port6 = read_port_v6(m.dir) or port
        fam = portfwd.load(m.dir)["families"]
        ext = self._ext_check.get(name) or {}
        opened = self.ports.is_open(name)
        v4 = (ext.get("v4") or {}).get("ip") if (ext.get("v4") or {}).get("ok") else (self.ports.ext_ip if opened["v4"] else "")
        v6 = (ext.get("v6") or {}).get("ip") if (ext.get("v6") or {}).get("ok") else (self.ports.ip6 if opened["v6"] else "")
        return {
            "v4": f"{v4}:{port}" if v4 and "v4" in fam else None,
            "v6": f"[{v6}]:{port6}" if v6 and "v6" in fam else None,
        }

    def _program(self, m: ServerManager) -> str:
        """ファイアウォールで許可するプログラム(Java / bedrock_server.exe / php.exe)。"""
        prog = servertypes.program_path(m.dir, m.kind, m.launch.java_path, m.launch.jar_name)
        if m.kind.runtime == "php" and not os.path.isabs(prog):
            prog = str(m.dir / prog)
        return prog

    async def _fw_status(self, m: ServerManager, ports: list[dict], fresh: bool = False) -> dict:
        """Windows ファイアウォールの状態(見るのに少し時間がかかるので、1分は覚えておく)。"""
        import time as _t

        key = (m.name, self._program(m), firewall.ports_label(firewall.needed(ports)))
        hit = self._fw_cache.get(m.name)
        if not fresh and hit and hit[0] == key and _t.monotonic() - hit[1] < 60:
            return hit[2]
        st = await _asyncio.to_thread(firewall.status, m.name, self._program(m), ports)
        st["java"] = self._program(m)
        self._fw_cache[m.name] = (key, _t.monotonic(), st)
        return st

    async def allow_firewall(self, name: str, disable: list[str] | None = None) -> dict:
        """このサーバーの Java の、使用ポートだけを許可する(選ばれたら、その Java の広い許可・ブロックを無効にする)。"""
        m = self._get(name)
        lst = self._port_list(m)
        cur = await self._fw_status(m, lst, fresh=True)
        known = {r["id"] for r in cur.get("broad", []) + cur.get("block", [])}
        ids = [i for i in (disable or []) if i in known]  # 見つけたものだけ(ほかのルールは触らない)
        try:
            await _asyncio.to_thread(firewall.allow, m.name, self._program(m), lst, ids)
        except firewall.FirewallError as e:
            raise ServiceError("firewall", str(e)) from e
        await self._fw_status(m, lst, fresh=True)
        return await self.ports_info(name)

    async def remove_firewall(self, name: str) -> dict:
        m = self._get(name)
        try:
            await _asyncio.to_thread(firewall.remove, m.name)
        except firewall.FirewallError as e:
            raise ServiceError("firewall", str(e)) from e
        await self._fw_status(m, self._port_list(m), fresh=True)
        return await self.ports_info(name)

    # ---- Tailscale でマイクラに入る ----
    async def tailscale_info(self, name: str) -> dict:
        from ..core import tailscale as ts

        m = self._get(name)
        lst = self._port_list(m)
        st = await _asyncio.to_thread(ts.status)
        fw = await _asyncio.to_thread(firewall.status, f"{m.name} Tailscale", self._program(m), lst)
        port = lst[0]["port"] if lst else read_port(m.dir)
        return {
            **st,
            "allowed": fw.get("state") == "mine",
            "fw_state": fw.get("state"),
            "fw_supported": fw.get("supported"),
            "ports": fw.get("ports", ""),
            "address": f"{st['name']}:{port}" if st.get("name") else "",
            "address_ip": f"{st['ipv4']}:{port}" if st.get("ipv4") else "",
            "download": ts.DOWNLOAD,
            "admin": ts.ADMIN_MACHINES,
        }

    async def tailscale_allow(self, name: str, on: bool) -> dict:
        """このサーバーのポートを、Tailscale(100.64.0.0/10 など)からだけ許可する / 外す。"""
        from ..core import tailscale as ts

        m = self._get(name)
        try:
            if on:
                await _asyncio.to_thread(firewall.allow, f"{m.name} Tailscale", self._program(m), self._port_list(m), [], ts.REMOTE)
            else:
                await _asyncio.to_thread(firewall.remove, f"{m.name} Tailscale")
        except firewall.FirewallError as e:
            raise ServiceError("firewall", str(e)) from e
        return await self.tailscale_info(name)

    # ---- Java のダウンロード ----
    def java_config(self) -> dict:
        try:
            d = json.loads(self._java_cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"auto_download": bool(d.get("auto_download", False))}  # はじめは OFF(毎回ボタンで)

    def set_java_config(self, auto_download: bool) -> dict:
        cfg = {"auto_download": bool(auto_download)}
        self._java_cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._java_cfg_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg), encoding="utf-8")
        os.replace(tmp, self._java_cfg_path)
        return cfg

    @staticmethod
    def _download_major(required: int | None, maximum: int | None = None) -> int:
        """ダウンロードするバージョン: 必要なバージョン以上(上限以下)で、配っているもの(例: 16 → 17)。"""
        req = required or 21
        ok = [m for m in sorted(javadl.CHOICES) if m >= req and (maximum is None or m <= maximum)]
        return ok[0] if ok else (maximum or req)

    def _users_of(self, java_dir: str) -> list[str]:
        d = os.path.normcase(os.path.abspath(java_dir))
        return [m.name for m in self._managers.values() if os.path.normcase(os.path.abspath(m.launch.java_path)).startswith(d + os.sep)]

    async def java_list(self) -> dict:
        managed = await _asyncio.to_thread(javadl.list_installed, self.java_root)
        mkeys = {os.path.normcase(os.path.abspath(i["path"])) for i in managed}
        others = [
            {"major": j.major, "path": j.path}
            for j in await _asyncio.to_thread(javafind.find_all)
            if os.path.normcase(os.path.abspath(j.path)) not in mkeys
        ]
        for i in managed:
            i["used_by"] = self._users_of(i["dir"])
        return {
            "root": str(self.java_root),
            "managed": managed,
            "others": others,
            "choices": list(javadl.CHOICES),
            "auto_download": self.java_config()["auto_download"],
        }

    async def _install_java(self, job, major: int, lo: int = 2, hi: int = 95) -> dict:
        prog = self._progress_cb(job, f"Java {major} をダウンロードしています", lo, hi)
        i = await _asyncio.to_thread(javadl.install, major, self.java_root, prog, job.cancel)
        job.result = {"major": i["major"], "path": i["path"], "version": i["version"]}
        return i

    def download_java(self, major: int) -> dict:
        major = int(major)
        if major not in javadl.CHOICES:
            raise ServiceError("invalid", "そのバージョンの Java はダウンロードできません")
        for m in self._managers.values():  # 入れ替えるときに使っているサーバーが動いていると困る
            if m.state not in (State.STOPPED, State.CRASHED) and m.name in self._users_of(str(self.java_root / str(major))):
                raise ServiceError("busy", f"Java {major} を使っているサーバー「{m.name}」が動いています。止めてから試してください")
        job = self._new_job(f"Java {major}", f"Java {major} をダウンロードしています")

        async def work():
            i = await self._install_java(job, major)
            self._report(job, f"Java {major} を用意しました({i['version']})", 100)

        return self._start_job(job, work())

    def delete_java(self, major: int) -> None:
        d = self.java_root / str(int(major))
        users = self._users_of(str(d))
        if users:
            raise ServiceError("in_use", f"「{'」「'.join(users)}」が使っているので消せません。先にサーバーの Java を変えてください")
        try:
            javadl.remove(self.java_root, major)
        except DownloadError as e:
            raise ServiceError("invalid", str(e)) from e
        except OSError as e:
            raise ServiceError("io", f"消せませんでした({e})") from e

    def update_java(self) -> dict:
        """MCSM が入れた Java を新しいアップデートにする(使っているサーバーが動いているものは後回し)。"""
        job = self._new_job("Java の更新", "Java の更新を確認しています")

        async def work():
            done, skipped = [], []
            for i in await _asyncio.to_thread(javadl.list_installed, self.java_root):
                pkg = await _asyncio.to_thread(javadl.latest, i["major"])
                if pkg.version == i["version"]:
                    continue
                busy = [n for n in self._users_of(i["dir"]) if self._managers[n].state not in (State.STOPPED, State.CRASHED)]
                if busy:
                    skipped.append(f"Java {i['major']}")
                    continue
                prog = self._progress_cb(job, f"Java {i['major']} を更新しています", 5, 95)
                await _asyncio.to_thread(javadl.install, i["major"], self.java_root, prog, job.cancel, pkg)
                done.append(f"Java {i['major']}({pkg.version})")
            msg = ("更新しました: " + "、".join(done)) if done else "すべて最新です"
            if skipped:
                msg += f"(動いているサーバーが使っている {'、'.join(skipped)} は止めてから)"
            job.result = {"updated": done, "skipped": skipped}
            self._report(job, msg, 100)

        return self._start_job(job, work())

    async def _required_java(self, m: ServerManager) -> int:
        info = read_instance(m.dir)
        t, v = str(info.get("type") or ""), str(info.get("version") or "")
        try:
            req = await _asyncio.to_thread(sources.required_java_for, t, v)
        except Exception:
            req = None
        return self._download_major(req, sources.max_java_for(t, v))

    async def fix_java(self, name: str, start: bool) -> dict:
        """サーバーに合う Java をダウンロードして、そのサーバーの Java にする(start なら続けて起動)。"""
        m = self._get(name)
        self._stopped(m, "Java の変更")
        major = await self._required_java(m)
        job = self._new_job(name, f"Java {major} をダウンロードしています")

        async def work():
            i = await self._install_java(job, major)
            m.launch = dataclasses.replace(m.launch, java_path=i["path"])
            self._save()
            self.bus.publish(ServersChanged())
            if start:
                self._report(job, "起動しています", 97)
                try:
                    await m.start()
                except StartRefused as e:
                    raise ServiceError("start_refused", " ".join(p.message for p in e.problems if p.fatal)) from e
                self._report(job, f"Java {major} を用意して起動しました", 100)
            else:
                self._report(job, f"Java {major} を用意しました", 100)

        return self._start_job(job, work())

    def plan(self, play_style: str, players: str) -> dict:
        try:
            total = _psutil.virtual_memory().total // 1024**2
            p = autoplan.suggest(play_style, players, total)
        except ValueError as e:
            raise ServiceError("bad_plan", "おまかせの選択が正しくありません") from e
        d = p.to_dict()
        d["total_ram_mb"] = total
        return d

    def suggest_port(self) -> int:
        used = {read_port(m.dir) for m in self._managers.values()}
        for port in range(25565, 25665):
            if port not in used and not port_in_use(port):
                return port
        return 25565

    def suggest_port_be(self) -> int:
        """統合版の空きポート(IPv4 と IPv6 で2つずつ使うので、19132・19134…と2つおき)。"""
        used: set[int] = set()
        for m in self._managers.values():
            used |= {read_port(m.dir), read_port_v6(m.dir) or 0}
        for port in range(19132, 19232, 2):
            if port not in used and port + 1 not in used and not port_in_use(port, udp=True):
                return port
        return 19132

    def defaults(self) -> dict:
        return {"servers_root": str(self.servers_root), "port": self.suggest_port(), "port_be": self.suggest_port_be()}

    def validate_create(self, name: str, target: Path, port: int) -> None:
        prob = folder_name_problem(name)
        if prob:
            raise ServiceError("bad_name", prob)
        if name in self._managers:
            raise ServiceError("dup_name", "この名前は登録済みです")
        if any(_norm(m.dir) == _norm(target) for m in self._managers.values()):
            raise ServiceError("dup_dir", "このフォルダは登録済みです")
        if any(j["job"].state == "running" and _norm(j["target"]) == _norm(target) for j in self._jobs.values()):
            raise ServiceError("busy", "このフォルダには、いま別のサーバーを作成中です")
        if target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise ServiceError("dir_exists", "保存先のフォルダがすでにあります。別の名前か場所を選んでください。")
        if len(str(target)) > MAX_PATH_WARN:
            raise ServiceError("long_path", "保存先のパスが長すぎます。短い場所を選んでください。")
        if not (1 <= port <= 65535):
            raise ServiceError("bad_port", "ポートは1〜65535で指定してください")
        if any(read_port(m.dir) == port for m in self._managers.values()):
            raise ServiceError("dup_port", f"ポート {port} は別のサーバーが使っています(空き: {self.suggest_port()})")

    async def start_create(self, p: dict) -> dict:
        name = str(p.get("name", "")).strip()
        target = Path(p.get("dir") or (self.servers_root / name))
        stype = servertypes.ALIASES.get(str(p.get("server_type")), str(p.get("server_type")))
        if stype not in sources.SERVER_TYPES:
            raise ServiceError("bad_type", "サーバーの種類が正しくありません")
        kind = servertypes.get(stype)
        port = kind.default_port if kind.proxy else int(p.get("port", kind.default_port))  # プロキシは最初の起動で設定ファイルを作る
        port_v6 = int(p.get("port_v6") or port + 1)
        self.validate_create(name, target, port)
        if kind.props in ("bds", "pmmp"):
            if not (1 <= port_v6 <= 65535) or port_v6 == port:
                raise ServiceError("bad_port", "IPv6 のポートは 1〜65535 で、IPv4 のポートと別の番号にしてください")
            if any(port_v6 in (read_port(m.dir), read_port_v6(m.dir)) for m in self._managers.values()):
                raise ServiceError("dup_port", f"ポート {port_v6} は別のサーバーが使っています")
        prepare = str(p.get("prepare") or "")
        if stype in ("spigot", "craftbukkit") and prepare not in ("build", "mirror"):
            raise ServiceError("bad_prepare", "ビルドするか、ミラーサイトからダウンロードするかを選んでください")
        if stype == "arclight" and prepare and prepare not in sources.ARCLIGHT_LOADERS:
            raise ServiceError("bad_prepare", "Arclight のローダーが正しくありません")
        if not p.get("version"):
            raise ServiceError("bad_version", "バージョンを選んでください")
        # 同意が必要なもの: Java版の EULA / 統合版公式の利用規約とプライバシーポリシー / PowerNukkitX のライセンス
        if (kind.needs_eula or stype in ("bds", "powernukkitx")) and not p.get("eula"):
            raise ServiceError("eula", "利用規約(EULA)に同意すると作成できます")
        xmx = int(p.get("xmx_mb", 2048))
        xms = min(int(p.get("xms_mb", 1024)), xmx)
        if xmx < 512 and kind.runtime != "native":
            raise ServiceError("bad_mem", "メモリは512MB以上にしてください")
        if kind.runtime == "java" and not str(p.get("java_path") or "").strip() and kind.edition == "be":
            raise ServiceError(
                "no_java", f"このサーバーには Java {kind.java_min or 17} 以上が必要です。Java を選ぶかダウンロードしてください"
            )
        req = CreateRequest(
            name=name,
            server_type=stype,
            version=str(p["version"]),
            target_dir=target,
            port=port,
            xms_mb=xms,
            xmx_mb=xmx,
            max_players=max(1, int(p.get("max_players", 20))),
            view_distance=min(32, max(2, int(p.get("view_distance", 10)))),
            java_path=str(p.get("java_path") or "java"),
            java_major=p.get("java_major"),
            eula=True,
            motd=str(p.get("motd", "")),
            whitelist=bool(p.get("whitelist", False)),
            jvm_args=_create_jvm_args(p.get("jvm_args")),
            # Spigot・CraftBukkit: ビルドかミラーか / Arclight: ローダー(neoforge・forge・fabric)
            prepare=prepare if stype in ("spigot", "craftbukkit", "arclight") else "",
            tools_dir=self._registry.parent / "buildtools",
            port_v6=port_v6,
        )
        job = new_job(name)
        self._jobs[job.id] = {"job": job, "target": target, "staging": str(staging_dir(target)), "req": req}
        self._write_staging(self._active_staging())
        loop = _asyncio.get_running_loop()

        def report(j) -> None:
            d = j.event_dict()  # インストーラー・BuildTools の出力の増えた分も付ける
            loop.call_soon_threadsafe(self._on_job_report, j.id, d)

        _threading.Thread(target=run_create, args=(req, job, report, self._jar_lookup), daemon=True).start()
        return job.to_dict()

    def _on_job_report(self, job_id: str, d: dict) -> None:
        entry = self._jobs.get(job_id)
        if entry is None:
            return
        if d["state"] == "done" and not entry.get("registered"):
            entry["registered"] = True
            req = entry["req"]
            try:
                jar = entry["job"].jar_name or "server.jar"  # Fabric は fabric-server-launch.jar
                kind = servertypes.get(req.server_type)
                java = req.java_path
                if kind.runtime == "native":
                    java = ""  # 統合版公式は bedrock_server.exe をそのまま動かす
                elif kind.runtime == "php":
                    java = php_path(req.target_dir)  # サーバーのフォルダの中の PHP(相対パス)
                app = list(kind.app_args)
                if req.server_type == "powernukkitx":  # pnx.yml がまだないとき(初回)だけ使われる
                    app += ["--port", str(req.port), "--server-name", req.motd or f"{req.name} (MCSM)"]
                launch = LaunchConfig(java, jar, req.xms_mb, req.xmx_mb, list(req.jvm_args), app_args=app)
                self._register(req.name, req.target_dir, launch)
            except ServiceError as e:
                d = {**d, "state": "error", "stage": "登録に失敗しました", "message": e.message}
                entry["job"].state = "error"
        if d["state"] != "running":
            self._write_staging(self._active_staging())
        self.bus.publish(JobProgress(d))

    def cancel_job(self, job_id: str) -> None:
        entry = self._jobs.get(job_id)
        if entry is None:
            raise ServiceError("not_found", "その作成ジョブは見つかりません")
        entry["job"].cancel.set()

    def jobs(self) -> list[dict]:
        return [e["job"].to_dict() for e in self._jobs.values()]

    def detect_orphans(self) -> None:
        for m in self._managers.values():
            m.detect_orphan()

    # ---- 参照 ----
    def _get(self, name: str) -> ServerManager:
        try:
            return self._managers[name]
        except KeyError:
            raise ServiceError("not_found", "サーバーが見つかりません") from None

    def describe(self, name: str) -> dict:
        m = self._get(name)
        # エクスプローラーでフォルダを消した・名前を変えた(止まっているときだけ見る)
        missing = m.state in (State.STOPPED, State.CRASHED) and not m.dir.is_dir()
        allowed = [] if missing else sorted(a.value for a in ALLOWED_ACTIONS[m.state])
        return {
            "name": m.name,
            "dir": str(m.dir),
            "missing": missing,
            "state": m.state.value,
            "state_label": m.state.label,
            "allowed_actions": allowed,
            "last_exit_code": m.last_exit_code,
            "port": read_port(m.dir),
            "max_players": _max_players(m.dir),
            "java_path": m.launch.java_path,
            "description": getattr(m, "description", ""),
            "online": list(m.online),
            "has_icon": (m.dir / "server-icon.png").is_file(),
            "info": read_instance(m.dir),
            "kind": self._kind_info(m),
            "pid": m.pid,
            "started_at": m.started_at,
            "stopped_at": m.stopped_at,
            "xmx_mb": m.launch.xmx_mb if m.kind.runtime != "native" else None,  # 統合版公式はメモリの上限がない
            "priority": m.launch.priority,
            "public": self.public_addresses(m.name),
            **m.usage(),
        }

    def list_servers(self) -> list[dict]:
        # 別のスレッドから呼ばれるので、一覧を写してから回す(途中で追加・削除されても落ちない)
        out = []
        for n in list(self._managers):
            try:
                out.append(self.describe(n))
            except ServiceError:
                continue  # 回している間に消えたサーバー
        return out

    def console_tail(self, name: str, lines: int = 500) -> dict:
        """コンソールの過去ログ。止まっていれば「前回の起動のログ」の印を付ける(設計書 16-5)。

        コアを起動し直してメモリにログがないときは、logs/latest.log の最後を読む。
        """
        m = self._get(name)
        n = max(1, min(lines, 5000))
        previous = m.state in (State.STOPPED, State.CRASHED)
        out = m.ring.tail(n)
        from_file = False
        stopped_at = m.stopped_at
        if not out and previous:
            out, mtime = _read_log_tail(m.dir / "logs" / "latest.log", n)
            from_file = bool(out)
            stopped_at = stopped_at or mtime
        return {"lines": out, "previous": previous and bool(out), "from_file": from_file, "stopped_at": stopped_at}

    def system_usage(self) -> dict:
        """PC全体のCPU(%)とメモリ(MB)。CPUは前回呼んだときからの平均(初回は0)。"""
        vm = _psutil.virtual_memory()
        return {
            "cpu": round(_psutil.cpu_percent(None), 1),
            "mem_used_mb": round((vm.total - vm.available) / 1024**2),
            "mem_total_mb": round(vm.total / 1024**2),
        }

    # ---- 操作 ----
    async def start(self, name: str) -> list[Problem]:
        m = self._get(name)
        if (
            self.java_config()["auto_download"]
            and m.kind.runtime == "java"
            and m.state in (State.STOPPED, State.CRASHED)
            and m.dir.is_dir()
            and not await _asyncio.to_thread(java_ok, m.launch.java_path)
        ):
            # Java がない: 自動でダウンロードしてから起動する(スケジュール・AI からの起動も同じ)
            await self.fix_java(name, start=True)
            return [Problem("java_downloading", "Java がないため、ダウンロードしてから起動します。", fatal=False)]
        if m.kind.runtime == "php" and m.state in (State.STOPPED, State.CRASHED):
            await _asyncio.to_thread(self._pmmp_memory, m)
        return await m.start()

    def _pmmp_memory(self, m: ServerManager) -> None:
        """PocketMine のメモリの上限(pocketmine.yml の memory.main-hard-limit)を、起動設定のメモリに合わせる。
        pocketmine.yml は最初の起動で PocketMine が作るので、2回目の起動から効く。"""
        path = m.dir / "pocketmine.yml"
        want = str(int(m.launch.xmx_mb))
        try:
            if path.is_file() and yamlkv.get(path, "memory.main-hard-limit") not in (None, want):
                yamlkv.set_many(path, {"memory.main-hard-limit": want})
        except OSError:
            pass

    async def stop(self, name: str) -> None:
        await self._get(name).stop()

    async def restart(self, name: str) -> None:
        await self._get(name).restart()

    async def kill(self, name: str, confirmed: bool) -> bool:
        """強制終了は、呼び出し側が確認済み(confirmed=True)でなければ拒否する。"""
        if not confirmed:
            raise ServiceError("confirm_required", "強制終了にはワールドが壊れる可能性があります。確認が必要です。")
        return await self._get(name).kill()

    async def send_command(self, name: str, text: str) -> None:
        await self._get(name).send_command(text)

    # ---- スケジュールから使う ----
    def server_names(self) -> list[str]:
        return list(self._managers)

    def state_of(self, name: str) -> str:
        return self._get(name).state.value

    def online_of(self, name: str) -> list[str]:
        return list(self._get(name).online)

    def note(self, name: str, text: str) -> None:
        """「誰が何をしたか」をそのサーバーのコンソールに残す。サーバーがなければ何もしない。"""
        m = self._managers.get(name)
        if m:
            m._say(text)

    def say(self, name: str, text: str) -> None:
        """コンソールにMCSMのメッセージを出す(サーバーには送らない)。"""
        self._get(name)._say(text)

    def schedules_changed(self, name: str) -> None:
        from ..core.events import SchedulesChanged

        self.bus.publish(SchedulesChanged(name))

    def is_running_any(self) -> bool:
        return any(m.state in (State.STARTING, State.RUNNING, State.STOPPING) for m in self._managers.values())

    # ---- PCの終了(設計書 17-1) ----
    @property
    def _os_marker(self) -> Path:
        return self._registry.parent / "os_shutdown.json"

    def busy_for_os(self) -> bool:
        """PCの終了を待たせる必要があるか(止めるべきサーバーが動いているか)。"""
        return any(m.state in (State.STARTING, State.RUNNING, State.STOPPING) for m in self._managers.values())

    async def stop_all_for_os(self, timeout: float = 60.0) -> list[str]:
        """PCの終了時に全サーバーを止める。起動中のものは起動し終わるのを待って止める。
        上限までに止まらなかったサーバー名を返す(次の起動で知らせるため、記録に残す)。"""
        for m in self._managers.values():
            m.suppress_auto_restart = True
            m._cancel_auto_restart()
        targets = [m for m in self._managers.values() if m.state in (State.STARTING, State.RUNNING, State.STOPPING)]
        if not targets:
            return []
        self._write_os_marker([m.name for m in targets])
        loop = _asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            for m in targets:
                if m.state is State.RUNNING:
                    try:
                        await m.stop()
                    except Exception:
                        pass
            if all(m.state in (State.STOPPED, State.CRASHED) for m in targets):
                break
            await _asyncio.sleep(0.2)
        left = [m.name for m in targets if m.state not in (State.STOPPED, State.CRASHED)]
        self._write_os_marker(left)
        return left

    def _write_os_marker(self, names: list[str]) -> None:
        try:
            if names:
                self._os_marker.parent.mkdir(parents=True, exist_ok=True)
                self._os_marker.write_text(json.dumps({"servers": names}, ensure_ascii=False), encoding="utf-8")
            else:
                self._os_marker.unlink(missing_ok=True)
        except OSError:
            pass

    def report_unsafe_os_shutdown(self) -> list[str]:
        """前回のPCの終了で止めきれなかったサーバーを、コンソールに知らせる(コア起動時に1回)。"""
        try:
            names = json.loads(self._os_marker.read_text(encoding="utf-8")).get("servers", [])
        except (OSError, ValueError, AttributeError):
            return []
        out = []
        for n in names:
            m = self._managers.get(n) if isinstance(n, str) else None
            if m is not None:
                m._say("前回はPCの終了時に安全に止められませんでした。ワールドに問題がないか確認してください")
                out.append(n)
        self._write_os_marker([])
        return out

    async def stop_all_and_wait(self, timeout: float) -> bool:
        """コアを終了させる前の安全停止。時間切れならFalse(強制終了はしない)。"""
        import asyncio

        for m in self._managers.values():
            if m.state is State.RUNNING:
                await m.stop()
        deadline = timeout
        for m in self._managers.values():
            if m.state in (State.STOPPING, State.STARTING):
                ok = await m.wait_for_state({State.STOPPED, State.CRASHED, State.RUNNING}, deadline)
                if not ok:
                    return False
        await asyncio.sleep(0)
        return not self.is_running_any()
