"""起動前チェック(設計書 12-2 の8項目の2〜8。1は状態ロックで別途)。"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

import psutil

from .command import MAX_PATH_WARN
from .pidfile import find_orphan


@dataclass(frozen=True)
class Problem:
    code: str
    message: str  # 何がいけないか+直し方(日本語)
    fatal: bool = True  # False は警告のみ(起動は止めない)


def port_in_use(port: int, host: str = "0.0.0.0", udp: bool = False) -> bool:
    """試しにバインドしてすぐ閉じる。統合版は UDP。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def read_eula(server_dir: Path) -> bool:
    p = server_dir / "eula.txt"
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            k, _, v = line.partition("=")
            if k.strip().lower() == "eula":
                return v.strip().lower() == "true"
    except OSError:
        pass
    return False


def read_port(server_dir: Path, default: int = 25565) -> int:
    """サーバーのポート。プロキシ(Velocity・BungeeCord)は自分の設定ファイルから読む。"""
    from .servertypes import kind_of, proxy_port

    kind = kind_of(Path(server_dir))
    if kind.proxy:
        return proxy_port(Path(server_dir), kind)
    if kind.props == "pnx":
        from . import yamlkv

        v = yamlkv.get(Path(server_dir) / "pnx.yml", "settings.port")
        try:
            return int(v) if v is not None else _instance_port(server_dir, kind.default_port)
        except ValueError:
            return kind.default_port
    if kind.edition == "be":
        default = kind.default_port
    p = Path(server_dir) / "server.properties"
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip() == "server-port":
                return int(v.strip())
    except (OSError, ValueError):
        pass
    return default


def read_port_v6(server_dir: Path) -> int | None:
    """統合版の IPv6 のポート(server-portv6)。ないものは None。"""
    from .servertypes import kind_of

    kind = kind_of(Path(server_dir))
    if kind.props not in ("bds", "pmmp"):
        return None
    try:
        for line in (Path(server_dir) / "server.properties").read_text(encoding="utf-8", errors="replace").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "server-portv6":
                return int(v.strip())
    except (OSError, ValueError):
        pass
    return 19133


def _instance_port(server_dir: Path, default: int) -> int:
    """設定ファイルがまだない(初回起動前)ときに、作成のときに決めたポート。"""
    from .creator import read_instance

    try:
        return int(read_instance(Path(server_dir)).get("port") or default)
    except (TypeError, ValueError):
        return default


def no_window_flags() -> int:
    """Windowsで子プロセスがコンソール窓を出さないためのフラグ(他OSでは0)。"""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def java_ok(java_path: str, timeout: float = 10.0) -> bool:
    try:
        r = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
            creationflags=no_window_flags(),
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_prechecks(
    server_dir: Path,
    java_path: str,
    jar_name: str = "server.jar",
    xmx_mb: int = 2048,
    min_free_gb: float = 1.0,
) -> list[Problem]:
    problems: list[Problem] = []

    # 2. 前回のサーバーが残っていないか
    if find_orphan(server_dir) is not None:
        problems.append(Problem("orphan", "前回のサーバーが残っています。「管理外で稼働中」を強制終了してから起動してください。"))
        return problems

    # 3. フォルダとjar
    if not server_dir.is_dir():
        problems.append(Problem("no_dir", f"サーバーフォルダが見つかりません: {server_dir}。場所を確認してください。"))
        return problems
    from .command import resolve_launch

    if not (server_dir / resolve_launch(jar_name).lstrip("@")).is_file():
        problems.append(Problem("no_jar", f"{jar_name} が見つかりません。サーバーフォルダを確認してください。"))
        return problems

    from .servertypes import kind_of

    kind = kind_of(server_dir)
    # 4. Java(統合版公式はそのまま動く。PocketMine は PHP)
    if kind.runtime == "php":
        if not java_path or not Path(server_dir, java_path).is_file():
            problems.append(
                Problem("no_php", "PHP が見つかりません(bin\\php)。サーバーを作り直すか、PocketMine 公式の PHP を入れてください。")
            )
            return problems
    elif kind.runtime == "java" and not java_ok(java_path):
        problems.append(Problem("no_java", "Javaが見つからない、または動きません。パスを確認するかJavaを導入してください。"))
        return problems

    # 5. EULA(プロキシはMinecraftのサーバーそのものではないので不要)
    if kind.needs_eula and not read_eula(server_dir):
        problems.append(Problem("eula", "EULAに同意していません。同意してから起動してください(eula.txtでeula=true)。"))

    # 6. ポート
    port = read_port(server_dir)
    if port_in_use(port, udp=kind.protocol == "UDP"):
        problems.append(Problem("port", f"ポート({port})が使用中です。使っているプログラムを閉じるか、ポートを変更してください。"))

    # 長いパス(警告)
    if len(str(server_dir)) > MAX_PATH_WARN:
        problems.append(Problem("long_path", "フォルダのパスが長すぎます。短い場所に移動してください。", fatal=False))

    # 7. 空き容量(警告のみ)
    try:
        free_gb = shutil.disk_usage(server_dir).free / 1024**3
        if free_gb < min_free_gb:
            problems.append(Problem("disk", "空き容量が少ないです。", fatal=False))
    except OSError:
        pass

    # 8. メモリ(警告のみ。Java 以外は上限を決めないので見ない)
    try:
        if kind.runtime != "java":
            raise ValueError
        avail_mb = psutil.virtual_memory().available / 1024**2
        if xmx_mb > avail_mb:
            problems.append(Problem("memory", "割り当てメモリが大きすぎるかもしれません。", fatal=False))
    except Exception:
        pass

    return problems


def has_fatal(problems: list[Problem]) -> bool:
    return any(p.fatal for p in problems)
