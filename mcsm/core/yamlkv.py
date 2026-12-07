"""YAML の「キー: 値」を1つだけ読み書きする(PowerNukkitX の pnx.yml 用)。

ファイル全体を読み直して書き戻すと、コメントや並びが変わってしまう。
ここでは、入れ子のマップ(インデントの深さ)だけを見て、目的の1行の値だけを書き換える。
リストや複数行の値は扱わない(そういう項目は画面に出さない)。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_LINE = re.compile(r"^(?P<ind>\s*)(?P<key>[^\s#:'\"][^:#]*?|'[^']*'|\"[^\"]*\")\s*:(?P<rest>.*)$")


def _unquote(k: str) -> str:
    k = k.strip()
    if len(k) >= 2 and k[0] == k[-1] and k[0] in "'\"":
        return k[1:-1]
    return k


def _split_value(rest: str) -> tuple[str, str]:
    """「 値 # コメント」→(値, コメント部分)。引用符の中の # はコメントではない。"""
    r = rest.strip()
    if r[:1] in ("'", '"'):
        q = r[0]
        i = 1
        while i < len(r):
            if r[i] == q and (q == "'" or r[i - 1] != "\\"):
                if q == "'" and i + 1 < len(r) and r[i + 1] == "'":
                    i += 2
                    continue
                break
            i += 1
        val, tail = r[: i + 1], r[i + 1 :]
    else:
        m = re.search(r"\s#", " " + r)
        val, tail = (r[: m.start() - 1], r[m.start() - 1 :]) if m else (r, "")
    return val.strip(), tail


def _scalar(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), v[1:-1])
    return v


def _find(lines: list[str], path: str) -> int | None:
    keys = path.split(".")
    stack: list[tuple[int, str]] = []  # (インデント, キー)
    for i, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith(("#", "-")):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        ind = len(m.group("ind").expandtabs(2))
        while stack and stack[-1][0] >= ind:
            stack.pop()
        stack.append((ind, _unquote(m.group("key"))))
        if [k for _i, k in stack] == keys:
            return i
    return None


def read_lines(path: Path) -> list[str] | None:
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None


def get(path: Path, key: str) -> str | None:
    """値(文字列)。ファイルや項目がなければ None。"""
    lines = read_lines(path)
    if lines is None:
        return None
    i = _find(lines, key)
    if i is None:
        return None
    m = _LINE.match(lines[i])
    assert m is not None
    val, _tail = _split_value(m.group("rest"))
    return _scalar(val)


def dump_scalar(value: str, kind: str) -> str:
    if kind in ("bool", "int"):
        return value
    if (
        re.fullmatch(r"[A-Za-z0-9_.\-/ ]*", value)
        and value.strip() == value
        and value.lower() not in ("true", "false", "null", "yes", "no", "on", "off", "~", "")
    ):
        if not re.fullmatch(r"[-+]?\d+(\.\d+)?", value):
            return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def set_many(path: Path, values: dict[str, str]) -> list[str]:
    """値を書き換える(すでにある項目だけ)。見つからなかったキーの一覧を返す。"""
    lines = read_lines(path)
    if lines is None:
        raise OSError(f"{Path(path).name} を読めませんでした")
    missing = []
    for key, raw in values.items():
        i = _find(lines, key)
        if i is None:
            missing.append(key)
            continue
        m = _LINE.match(lines[i])
        assert m is not None
        _val, tail = _split_value(m.group("rest"))
        lines[i] = f"{m.group('ind')}{m.group('key')}: {raw}{(' ' + tail.strip()) if tail.strip() else ''}"
    tmp = Path(path).with_name(Path(path).name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return missing


def values(path: Path, keys: list[str]) -> dict[str, str]:
    lines = read_lines(path)
    if lines is None:
        return {}
    out = {}
    for k in keys:
        i = _find(lines, k)
        if i is not None:
            m = _LINE.match(lines[i])
            assert m is not None
            out[k] = _scalar(_split_value(m.group("rest"))[0])
    return out
