"""コンソール出力のデコード・行分割・リングバッファ。"""

from __future__ import annotations

import re
from collections import deque

MAX_LINE_CHARS = 10_000
RING_LINES = 5_000


# 色などの端末制御シーケンス(CSI: ESC[...、OSC: ESC]...BEL/ST)
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def strip_ansi(text: str) -> str:
    """Paperなどが出す色コード(ESC[33;1m など)を取り除く。"""
    return _ANSI.sub("", text) if "\x1b" in text else text


def decode_line(raw: bytes) -> str:
    """UTF-8を優先し、失敗したときだけcp932、それも失敗すれば代替文字。"""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


class LineSplitter:
    """バイト列を内部にためて、\\n と \\r\\n で行に分ける。

    - 改行が来ないまま MAX_LINE_CHARS(バイト換算で近似)を超えたら強制分割
    - 文字コードは行単位で判定(チャンク境界でマルチバイトが割れても壊れない)
    """

    def __init__(self, max_chars: int = MAX_LINE_CHARS) -> None:
        self._buf = bytearray()
        self._max_bytes = max_chars * 4  # UTF-8の最大幅で上限を見積もる
        self._max_chars = max_chars

    def feed(self, data: bytes) -> list[str]:
        out: list[str] = []
        self._buf.extend(data)
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                break
            raw = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            out.extend(self._split_long(decode_line(raw)))
        # 改行が来ないまま長くなった場合
        while len(self._buf) > self._max_bytes:
            raw = bytes(self._buf[: self._max_bytes])
            # マルチバイト文字の途中で切らない
            cut = len(raw)
            while cut > 0 and (raw[cut - 1] & 0xC0) == 0x80:
                cut -= 1
            if cut > 0 and raw[cut - 1] >= 0xC0:
                cut -= 1
            if cut == 0:
                cut = len(raw)
            piece = bytes(self._buf[:cut])
            del self._buf[:cut]
            out.extend(self._split_long(decode_line(piece)))
        return out

    def flush(self) -> list[str]:
        """プロセス終了時、改行なしで残ったデータを最後の行として返す。"""
        if not self._buf:
            return []
        raw = bytes(self._buf)
        self._buf.clear()
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        return self._split_long(decode_line(raw))

    def _split_long(self, text: str) -> list[str]:
        if len(text) <= self._max_chars:
            return [text]
        return [text[i : i + self._max_chars] for i in range(0, len(text), self._max_chars)]


class RingBuffer:
    def __init__(self, maxlen: int = RING_LINES) -> None:
        self._d: deque[str] = deque(maxlen=maxlen)

    def append(self, line: str) -> None:
        self._d.append(line)

    def extend(self, lines: list[str]) -> None:
        self._d.extend(lines)

    def tail(self, n: int | None = None) -> list[str]:
        items = list(self._d)
        return items if n is None else items[-n:]

    def __len__(self) -> int:
        return len(self._d)
