"""server.properties を壊さずに読み書きする(設計書 14-7)。

- 行単位で持ち、変えた項目の行だけ書き換える(コメント・並び順・知らない項目・読めない行は残す)
- 値の読み込みは \\uXXXX と直書きの両方に対応、書き込みは ASCII(\\uXXXX)
- 書き込みは一時ファイル → 置き換え。置き換え前に1世代だけ .bak を残す
- 開いたあとに外で書き換えられていたら上書きしない(フィンガープリントで検出)
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .creator import escape_properties

_KEY_SEP = re.compile(r"(?<!\\)[=:]")


class PropertiesConflict(Exception):
    """開いたあとに、ファイルが外で書き換えられた。"""


def unescape(value: str) -> str:
    """Java の Properties と同じく \\uXXXX・\\t・\\n・\\\\ などを戻す。"""
    out, i, n = [], 0, len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            nxt = value[i + 1]
            if nxt == "u" and i + 6 <= n:
                hexs = value[i + 2 : i + 6]
                try:
                    out.append(chr(int(hexs, 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            out.append({"t": "\t", "n": "\n", "r": "\r", "f": "\f"}.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    s = "".join(out)
    # サロゲートペア(\\ud83d\\ude00)を1文字に戻す
    try:
        return s.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeDecodeError:
        return s


def escape_key(key: str) -> str:
    return escape_properties(key).replace("=", "\\=").replace(":", "\\:").replace(" ", "\\ ")


def escape_value(value: str) -> str:
    v = escape_properties(value)
    if v.startswith(" "):
        v = "\\" + v  # 先頭の空白は保持のためエスケープ
    return v


@dataclass
class _Line:
    raw: str  # 改行コードを除いた元の行
    key: str | None = None  # 項目の行ならキー(アンエスケープ後)


@dataclass
class PropertiesFile:
    path: Path
    lines: list[_Line] = field(default_factory=list)
    newline: str = "\n"
    fingerprint: str | None = None  # 読み込んだ時点の内容のハッシュ(ファイルが無ければ None)
    # 統合版(BDS・PocketMine)は \uXXXX を読まないので、日本語などをそのまま UTF-8 で書く
    raw_utf8: bool = False

    # ---------- 読み込み ----------
    @classmethod
    def load(cls, path: Path, raw_utf8: bool = False) -> PropertiesFile:
        path = Path(path)
        pf = cls(path, raw_utf8=raw_utf8)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return pf  # S1: まだ無い。保存時に新しく作る
        pf.fingerprint = hashlib.sha256(data).hexdigest()
        text = data.decode("utf-8", errors="replace")
        if "\r\n" in text:
            pf.newline = "\r\n"
        raw_lines = text.replace("\r\n", "\n").split("\n")
        if raw_lines and raw_lines[-1] == "":
            raw_lines.pop()
        for raw in raw_lines:
            pf.lines.append(_Line(raw, _parse_key(raw)))
        return pf

    def values(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for ln in self.lines:
            if ln.key is not None:
                out[ln.key] = _parse_value(ln.raw)
        return out

    def get(self, key: str, default: str | None = None) -> str | None:
        return self.values().get(key, default)

    # ---------- 変更 ----------
    def set(self, key: str, value: str) -> None:
        if self.raw_utf8:
            new_raw = f"{key}={value}"
        else:
            new_raw = f"{escape_key(key)}={escape_value(value)}"
        hit = False
        for ln in self.lines:
            if ln.key == key:
                if not hit:
                    ln.raw = new_raw
                    hit = True
                else:
                    ln.key = None  # 同じキーが重複していたら、後ろの行はコメントにして無効化
                    ln.raw = "#" + ln.raw
        if not hit:
            self.lines.append(_Line(new_raw, key))

    def remove(self, key: str) -> None:
        self.lines = [ln for ln in self.lines if ln.key != key]

    # ---------- 書き込み ----------
    def current_fingerprint(self) -> str | None:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()
        except FileNotFoundError:
            return None

    def save(self, check_conflict: bool = True) -> None:
        if check_conflict and self.current_fingerprint() != self.fingerprint:
            raise PropertiesConflict("ファイルが外で変更されています")
        body = self.newline.join(ln.raw for ln in self.lines) + self.newline
        data = body.encode("utf-8") if self.raw_utf8 else body.encode("ascii", errors="backslashreplace")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_bytes(data)
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_name(self.path.name + ".bak"))
        os.replace(tmp, self.path)
        self.fingerprint = hashlib.sha256(data).hexdigest()


def _strip_leading(raw: str) -> str:
    return raw.lstrip(" \t\f")


def _parse_key(raw: str) -> str | None:
    s = _strip_leading(raw)
    if not s or s[0] in "#!":
        return None
    m = _KEY_SEP.search(s)
    if m is None:
        # 「key value」形式(空白区切り)も Properties では有効
        parts = re.split(r"(?<!\\)\s", s, maxsplit=1)
        key = parts[0]
    else:
        key = s[: m.start()].rstrip()
    return unescape(key) if key else None


def _parse_value(raw: str) -> str:
    s = _strip_leading(raw)
    m = _KEY_SEP.search(s)
    if m is None:
        parts = re.split(r"(?<!\\)\s", s, maxsplit=1)
        v = parts[1] if len(parts) > 1 else ""
    else:
        v = s[m.end() :]
    return unescape(v.lstrip(" \t\f"))
