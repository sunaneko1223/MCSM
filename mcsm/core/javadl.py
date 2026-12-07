"""Java のダウンロード(Adoptium の Eclipse Temurin・JRE)。

- PCに入っている Java には触れない: zip を MCSM 専用のフォルダ(C:\\MCSM\\java\\<バージョン>)に展開するだけ。
  PATH・レジストリは変えない。消すときはフォルダを消すだけ。
- 公式の SHA-256 で確かめてから使う(合わなければ使わない)。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import tarfile
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .download import Cancelled, DownloadError, download
from .sources import SourceError, _get_json

ADOPTIUM_API = os.environ.get("MCSM_ADOPTIUM_API", "https://api.adoptium.net")
VENDOR = "Eclipse Temurin"
META = "mcsm-java.json"
# 選べるバージョン(画面の一覧)。Minecraft で使うものだけ
CHOICES = (25, 21, 17, 8)
JAVA_EXE = "java.exe" if os.name == "nt" else "java"
_LOCKS: dict[int, threading.Lock] = {m: threading.Lock() for m in range(1, 64)}


@dataclass(frozen=True)
class Package:
    url: str
    sha256: str
    size: int
    name: str
    version: str  # 例: 21.0.9+10


def _os() -> str:
    if os.name == "nt":
        return "windows"
    return "mac" if platform.system() == "Darwin" else "linux"


def _arch() -> str:
    m = platform.machine().lower()
    return "aarch64" if m in ("arm64", "aarch64") else "x64"


def latest(major: int) -> Package:
    """そのバージョンの最新の JRE(公式の SHA-256 つき)。"""
    url = f"{ADOPTIUM_API}/v3/assets/latest/{int(major)}/hotspot?architecture={_arch()}&image_type=jre&os={_os()}&vendor=eclipse"
    try:
        d = _get_json(url)
    except SourceError as e:
        raise DownloadError(f"Java {major} の情報を取得できませんでした({e})") from e
    for item in d if isinstance(d, list) else []:
        pkg = (item.get("binary") or {}).get("package") or {}
        if pkg.get("link") and pkg.get("checksum"):
            ver = (item.get("version") or {}).get("openjdk_version") or item.get("release_name") or str(major)
            return Package(str(pkg["link"]), str(pkg["checksum"]), int(pkg.get("size") or 0), str(pkg.get("name") or ""), str(ver))
    raise DownloadError(f"Java {major} のこのPC向けのファイルが見つかりませんでした。")


def _java_in(d: Path) -> Path | None:
    for p in (d / "bin" / JAVA_EXE, d / "Contents" / "Home" / "bin" / JAVA_EXE):
        if p.is_file():
            return p
    return None


def _extract(archive: Path, dest: Path) -> None:
    """zip / tar.gz を展開する(フォルダの外に書くもの・リンクは拒否)。"""
    root = dest.resolve()

    def safe(name: str) -> Path:
        t = (dest / name).resolve()
        if t != root and root not in t.parents:
            raise DownloadError("ダウンロードしたファイルの中身が正しくありません。")
        return t

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                safe(n)
            z.extractall(dest)
        return
    with tarfile.open(archive) as t:
        for m in t.getmembers():
            safe(m.name)
        if hasattr(tarfile, "data_filter"):
            # "data" フィルター: フォルダの外を指すリンク・特殊ファイルを拒否する
            t.extractall(dest, filter="data")
            return
        if any(m.issym() or m.islnk() or m.isdev() for m in t.getmembers()):
            raise DownloadError("このPythonでは安全に展開できません。Pythonを新しくしてください。")
        t.extractall(dest)


def install(
    major: int,
    root: Path,
    progress: Callable[[int, int | None], None] | None = None,
    cancel: threading.Event | None = None,
    package: Package | None = None,
) -> dict:
    """Java をダウンロードして root/<major> に置く。すでにあれば入れ替える。置いたものの情報を返す。"""
    major = int(major)
    lock = _LOCKS.get(major) or threading.Lock()
    if not lock.acquire(blocking=False):
        raise DownloadError(f"Java {major} はいまダウンロード中です。")
    root = Path(root)
    tmp = root / f".tmp-{major}"
    try:
        pkg = package or latest(major)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        arc = tmp / (pkg.name or "java.zip")
        download(pkg.url, arc, sha256=pkg.sha256, progress=progress, cancel=cancel)
        out = tmp / "x"
        out.mkdir()
        _extract(arc, out)
        arc.unlink(missing_ok=True)
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        # zip の中は jdk-21.0.9+10-jre/ のように1段フォルダがある
        home = next((d for d in [out, *sorted(p for p in out.iterdir() if p.is_dir())] if _java_in(d)), None)
        if home is None:
            raise DownloadError("ダウンロードしたファイルに java が入っていませんでした。")
        (home / META).write_text(
            json.dumps({"major": major, "vendor": VENDOR, "version": pkg.version}, ensure_ascii=False), encoding="utf-8"
        )
        final = root / str(major)
        old = root / f".old-{major}"
        shutil.rmtree(old, ignore_errors=True)
        if final.exists():
            os.replace(final, old)
        os.replace(home, final)
        shutil.rmtree(old, ignore_errors=True)
        return info(final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        lock.release()


def _size(d: Path) -> int:
    total = 0
    for p in d.rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def info(d: Path) -> dict:
    meta = json.loads((d / META).read_text(encoding="utf-8"))
    exe = _java_in(d)
    return {
        "major": int(meta["major"]),
        "vendor": meta.get("vendor", VENDOR),
        "version": meta.get("version", ""),
        "dir": str(d),
        "path": str(exe) if exe else "",
        "size": _size(d),
    }


def list_installed(root: Path) -> list[dict]:
    """MCSM が入れた Java(新しいバージョンから)。"""
    out = []
    try:
        dirs = [d for d in Path(root).iterdir() if d.is_dir() and d.name.isdigit() and (d / META).is_file()]
    except OSError:
        return []
    for d in dirs:
        try:
            i = info(d)
        except (OSError, ValueError, KeyError):
            continue
        if i["path"]:
            out.append(i)
    return sorted(out, key=lambda i: -i["major"])


def java_paths(root: Path) -> list[str]:
    return [i["path"] for i in list_installed(root)]


def remove(root: Path, major: int) -> None:
    d = Path(root) / str(int(major))
    if not (d / META).is_file():
        raise DownloadError("MCSM が入れた Java ではないので消せません。")
    shutil.rmtree(d)


def is_managed(root: Path, java_path: str) -> int | None:
    """その java が MCSM の入れたものなら、そのバージョン。"""
    try:
        p = Path(java_path).resolve()
        r = Path(root).resolve()
    except OSError:
        return None
    if r not in p.parents:
        return None
    first = p.relative_to(r).parts[0]
    return int(first) if first.isdigit() else None
