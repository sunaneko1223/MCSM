"""PCに入っているJavaを探す(MCSM がダウンロードしたものも含む)。設計書 13-4。"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

from .precheck import no_window_flags

# java -version の出力例: openjdk version "21.0.2" / java version "1.8.0_392" / openjdk version "25" 2025-09-16
_VER = re.compile(r'version\s+"(\d+)(?:\.(\d+))?[^"]*"')

WINDOWS_DIRS = (
    r"C:\Program Files\Java\*\bin\java.exe",
    r"C:\Program Files\Eclipse Adoptium\*\bin\java.exe",
    r"C:\Program Files\Microsoft\*\bin\java.exe",
    r"C:\Program Files\Zulu\*\bin\java.exe",
    r"C:\Program Files\Amazon Corretto\*\bin\java.exe",
    r"C:\Program Files\BellSoft\*\bin\java.exe",
    r"C:\Program Files\Semeru\*\bin\java.exe",
)
DOWNLOAD_URL = "https://adoptium.net/temurin/releases/"
MANAGED_ROOT: str | None = None  # MCSM がダウンロードした Java の置き場所(サービスが設定する)


@dataclass(frozen=True)
class JavaInstall:
    path: str
    major: int
    home: str = ""  # 本当の置き場所(java.home)。javapath などの「近道」と本体を同じものと見分ける


def parse_major(output: str) -> int | None:
    m = _VER.search(output)
    if not m:
        return None
    major = int(m.group(1))
    if major == 1 and m.group(2):  # 1.8 → 8
        major = int(m.group(2))
    return major


def _run(args: list[str], timeout: float) -> tuple[int, str] | None:
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
            creationflags=no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.returncode, (r.stderr or b"").decode("utf-8", "replace") + (r.stdout or b"").decode("utf-8", "replace")


def probe(path: str, timeout: float = 10.0) -> JavaInstall | None:
    # 置き場所(java.home)も一緒に聞く。答えられない Java なら -version だけで聞き直す
    res = _run([path, "-XshowSettings:properties", "-version"], timeout)
    if res is None:
        return None
    if res[0] != 0 or parse_major(res[1]) is None:
        res = _run([path, "-version"], timeout)
        if res is None:
            return None
    code, out = res
    major = parse_major(out)
    if code != 0 or major is None:
        return None
    m = re.search(r"^\s*java\.home = (.+)$", out, re.M)
    home = m.group(1).strip() if m else ""
    return JavaInstall(os.path.abspath(path) if os.sep in path or "/" in path else path, major, home)


def candidates() -> list[str]:
    paths: list[str] = []
    jh = os.environ.get("JAVA_HOME")
    if jh:
        paths.append(os.path.join(jh, "bin", "java.exe" if os.name == "nt" else "java"))
    w = shutil.which("java")
    if w:
        paths.append(w)
    if MANAGED_ROOT:
        from .javadl import java_paths

        paths.extend(java_paths(MANAGED_ROOT))
    if os.name == "nt":
        for pat in WINDOWS_DIRS:
            paths.extend(sorted(glob.glob(pat)))
    seen, out = set(), []
    for p in paths:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen and os.path.exists(p):
            seen.add(key)
            out.append(p)
    return out


def find_all(paths: list[str] | None = None) -> list[JavaInstall]:
    """見つけた Java(同じ本体は1つにまとめ、バージョン順)。"""
    found: dict[str, JavaInstall] = {}
    for p in paths if paths is not None else candidates():
        j = probe(p)
        if not j:
            continue
        key = os.path.normcase(os.path.abspath(j.home)) if j.home else os.path.normcase(j.path)
        old = found.get(key)
        # 近道(javapath・PATH の java)より、本体のフォルダの中の java.exe を残す
        inside = bool(j.home) and os.path.normcase(os.path.abspath(j.path)).startswith(key + os.sep)
        if old is None or (inside and not os.path.normcase(os.path.abspath(old.path)).startswith(key + os.sep)):
            found[key] = j
    return sorted(found.values(), key=lambda j: (j.major, j.path))


def choose(installs: list[JavaInstall], required: int | None, maximum: int | None = None) -> JavaInstall | None:
    """必要なバージョン以上(上限があればそれ以下)で、いちばん近いもの(互換性が高い)を選ぶ。不明なら最新。"""
    if maximum is not None:
        installs = [j for j in installs if j.major <= maximum]
    if not installs:
        return None
    if required is None:
        return max(installs, key=lambda j: j.major)
    ok = [j for j in installs if j.major >= required]
    return min(ok, key=lambda j: j.major) if ok else None
