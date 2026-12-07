"""ログ行の解析(最小限)。Vanilla と Paper の両書式に対応。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Level(StrEnum):
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"
    FATAL = "FATAL"
    DEBUG = "DEBUG"
    UNKNOWN = "UNKNOWN"
    MCSM = "MCSM"  # MCSM自身が出すメッセージ(サーバーのログではない)


MCSM_PREFIX = "[MCSM] "


# Vanilla: [12:34:56] [Server thread/INFO]: msg(PocketMine は [12:34:56.789])
_VANILLA = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\]\s*\[[^\]/]*/(?P<lv>[A-Z]+)\]\s*(?:\[[^\]]*\])?:\s?(?P<msg>.*)$")
# Paper: [12:34:56 INFO]: msg
_PAPER = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\s+(?P<lv>[A-Z]+)\]\s*:?\s?(?P<msg>.*)$")
# 統合版公式: [2026-12-06 12:34:56:789 INFO] msg
_BDS = re.compile(r"^\[\d{4}-\d{2}-\d{2} [\d:]+\s+(?P<lv>[A-Z]+)\]\s?(?P<msg>.*)$")
# PowerNukkitX: 12:34:56 [main] [INFO] msg / WaterdogPE: 12:34:56 [INFO ] msg
_NUKKIT = re.compile(r"^\d{1,2}:\d{2}:\d{2}\s+(?:\[[^\]]*\]\s+)?\[(?P<lv>[A-Z]+)\s*\]\s?(?P<msg>.*)$")

_DONE = re.compile(
    r'Done\s*\(\s*[0-9]+(?:[.,][0-9]+)?\s*s\s*\)!\s*For help, type "help"'  # Vanilla・Paper など
    r"|Done\s*\(\s*[0-9]+(?:[.,][0-9]+)?\s*s\s*\)!\s*$"  # Velocity
    r"|Listening on /[0-9a-fA-F.:\[\]]+:\d+"  # BungeeCord
    r"|\sINFO\] Server started\.\s*$"  # 統合版公式
    r"|\] Binding to /?[0-9a-fA-F.:\[\]]+:\d+\s*$"  # WaterdogPE
)
# Vanilla/Paper とも停止時に出す行("Stopping server" / "Stopping the server")
_STOPPING = re.compile(r"^Stopping (the )?server\b", re.IGNORECASE)
_BIND = re.compile(
    r"Failed to bind to port|FAILED TO BIND TO PORT|Address already in use"
    r"|Network port occupied|Failed to bind to [0-9a-fA-F.:\[\]]+:\d+",  # 統合版公式 / PocketMine
    re.IGNORECASE,
)

_LEVEL_ALIASES = {"WARNING": "WARN", "SEVERE": "ERROR", "CRITICAL": "FATAL"}


@dataclass(frozen=True)
class ParsedLine:
    level: Level
    message: str
    is_done: bool = False
    is_bind_failure: bool = False
    is_stopping: bool = False


def _to_level(raw: str) -> Level:
    raw = _LEVEL_ALIASES.get(raw, raw)
    try:
        return Level(raw)
    except ValueError:
        return Level.UNKNOWN


def parse_line(line: str) -> ParsedLine:
    """1行を解析する。読み取れない行も捨てず、UNKNOWNとして返す。"""
    line = line.rstrip("\r\n")
    if line.startswith(MCSM_PREFIX):
        return ParsedLine(Level.MCSM, line[len(MCSM_PREFIX) :])  # 起動完了などの判定には使わない
    level = Level.UNKNOWN
    msg = line
    for rx in (_VANILLA, _PAPER, _BDS, _NUKKIT):
        m = rx.match(line)
        if m:
            level = _to_level(m.group("lv"))
            msg = m.group("msg")
            break
    return ParsedLine(
        level=level,
        message=msg,
        is_done=bool(_DONE.search(line)),
        is_bind_failure=bool(_BIND.search(line)),
        is_stopping=level is not Level.UNKNOWN and bool(_STOPPING.match(msg.strip())),
    )
