"""起動コマンドの組み立て。シェルを使わず引数リストで返す。"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field

MAX_PATH_WARN = 240  # Windowsの260文字制限に余裕を持たせた警告ライン

_ENCODING_ARGS = [
    "-Dfile.encoding=UTF-8",
    "-Dstdout.encoding=UTF-8",
    "-Dstderr.encoding=UTF-8",
]


@dataclass
class LaunchConfig:
    java_path: str
    jar_name: str = "server.jar"
    xms_mb: int = 1024
    xmx_mb: int = 2048
    jvm_args: list[str] = field(default_factory=list)
    priority: str = "normal"  # normal / above_normal / high(設計書 16-2。リアルタイムは使わない)
    auto_restart: bool = True  # 異常終了したら自動で再起動する(設計書 17-2)
    app_args: list[str] = field(default_factory=list)  # jar の後ろに付けるもの(PowerNukkitX の --skip-setup など)


# 優先度: 値 → (画面の表示, Windowsの作成フラグ名, psutilの優先度クラス名)
PRIORITIES: dict[str, tuple[str, str, str]] = {
    "normal": ("通常", "", "NORMAL_PRIORITY_CLASS"),
    "above_normal": ("通常以上", "ABOVE_NORMAL_PRIORITY_CLASS", "ABOVE_NORMAL_PRIORITY_CLASS"),
    "high": ("高", "HIGH_PRIORITY_CLASS", "HIGH_PRIORITY_CLASS"),
}


def priority_label(p: str) -> str:
    return PRIORITIES.get(p, PRIORITIES["normal"])[0]


def priority_flag(p: str) -> int:
    """起動時の作成フラグ。Windows以外、または通常なら 0(何もしない)。"""
    if os.name != "nt" or p not in PRIORITIES:
        return 0
    name = PRIORITIES[p][1]
    return int(getattr(subprocess, name, 0)) if name else 0


class InvalidConfig(ValueError):
    pass


def resolve_launch(jar_name: str) -> str:
    """Forge・NeoForge の引数ファイルは OS ごとに違う(win_args.txt / unix_args.txt)。"""
    if jar_name.startswith("@"):
        want = "win_args.txt" if os.name == "nt" else "unix_args.txt"
        return jar_name.replace("win_args.txt", want).replace("unix_args.txt", want)
    return jar_name


def build_command(cfg: LaunchConfig, nogui: bool = True, runtime: str = "java", server_dir: str | os.PathLike | None = None) -> list[str]:
    """runtime: java / native(統合版公式の bedrock_server.exe)/ php(PocketMine。java_path に php.exe の場所)。"""
    for a in cfg.app_args:
        if not isinstance(a, str) or "\n" in a or "\r" in a or "\x00" in a:
            raise InvalidConfig("起動の引数に使えない文字が含まれています")
    if runtime == "native":
        if not cfg.jar_name or "/" in cfg.jar_name or "\\" in cfg.jar_name:
            raise InvalidConfig("サーバーのプログラム名が正しくありません")
        exe = os.path.join(os.fspath(server_dir), cfg.jar_name) if server_dir is not None else cfg.jar_name
        return [exe, *cfg.app_args]
    if runtime == "php":
        if not cfg.java_path:
            raise InvalidConfig("PHP の場所が設定されていません")
        if not cfg.jar_name or cfg.jar_name != cfg.jar_name.strip():
            raise InvalidConfig("phar ファイル名が正しくありません")
        php = cfg.java_path
        if server_dir is not None and not os.path.isabs(php):
            php = os.path.join(os.fspath(server_dir), php)  # サーバーのフォルダの中の bin/php/php.exe(名前を変えても動く)
        return [php, cfg.jar_name, *cfg.app_args]
    if not cfg.java_path:
        raise InvalidConfig("Javaのパスが設定されていません")
    if not cfg.jar_name or cfg.jar_name != cfg.jar_name.strip():
        raise InvalidConfig("jarファイル名が正しくありません")
    if cfg.xms_mb <= 0 or cfg.xmx_mb <= 0:
        raise InvalidConfig("メモリ設定は1MB以上にしてください")
    if cfg.xms_mb > cfg.xmx_mb:
        raise InvalidConfig("最小メモリが最大メモリを超えています")
    for a in cfg.jvm_args:
        if not isinstance(a, str) or "\n" in a or "\r" in a or "\x00" in a:
            raise InvalidConfig("JVM引数に使えない文字が含まれています")
    return [
        cfg.java_path,
        *cfg.jvm_args,
        f"-Xms{cfg.xms_mb}M",
        f"-Xmx{cfg.xmx_mb}M",
        *_ENCODING_ARGS,
        # Forge・NeoForge(1.17 以降)は「@引数ファイル」で起動する。それ以外は -jar
        *([resolve_launch(cfg.jar_name)] if cfg.jar_name.startswith("@") else ["-jar", cfg.jar_name]),
        *(["nogui"] if nogui else []),  # プロキシは nogui を受け付けない
        *cfg.app_args,
    ]
