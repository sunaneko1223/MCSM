"""MCSM そのもののアップデート(GitHub Releases の最新のインストーラー)。

インストーラー版(MCSM.exe)なら、ダウンロード → コアごと終了 → インストーラーを静かに動かす → 自動で起動し直す。
MCSM.bat 版(Python で動かしているとき)は、Releases のページを開くだけ。
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from ..version import __version__
from . import sources
from .bdsupdate import newer

REPO = "sunaneko1223/MCSM"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
_VERSION = re.compile(r"^\d+(\.\d+){1,3}$")
TTL = 6 * 3600
_cache: tuple[float, dict] | None = None


class UpdateError(Exception):
    pass


def latest(force: bool = False, fetch=None) -> dict:
    """{"version", "url"(インストーラー), "size", "sha256", "page", "notes"}。6時間は覚えておく。"""
    global _cache
    if _cache and not force and time.time() - _cache[0] < TTL:
        return _cache[1]
    try:
        d = (fetch or sources._get_json)(API)
    except sources.SourceError as e:
        raise UpdateError(str(e)) from e
    ver = str(d.get("tag_name") or "").lstrip("v")
    if not _VERSION.match(ver):
        ver = ""  # 変な名前のタグ(ファイル名に使うので、パスになるものは入れない)
    asset = next(
        (a for a in d.get("assets") or [] if str(a.get("name", "")).lower().endswith(".exe") and "setup" in a["name"].lower()), None
    )
    digest = str((asset or {}).get("digest") or "")
    url = str((asset or {}).get("browser_download_url") or "")
    if not ver or not url.startswith(DOWNLOAD_PREFIX):
        url = ""  # 自分のリポジトリの Releases 以外からは入れない
    out = {
        "version": ver,
        "url": url,
        "size": int((asset or {}).get("size") or 0),
        "sha256": digest.split(":", 1)[1] if digest.startswith("sha256:") else "",
        "page": d.get("html_url") or PAGE,
        "notes": str(d.get("body") or "")[:2000],
    }
    _cache = (time.time(), out)
    return out


def info(force: bool = False, frozen: bool | None = None, fetch=None) -> dict:
    from ..frozen import is_frozen

    lt = latest(force, fetch)
    fz = is_frozen() if frozen is None else frozen
    return {
        "current": __version__,
        "latest": lt["version"],
        "available": bool(lt["version"]) and newer(lt["version"], __version__),
        "installer": fz and bool(lt["url"]),  # アプリの中から入れられる(インストーラー版だけ)
        "page": lt["page"],
        "notes": lt["notes"],
    }


def check_file(path: Path, size: int, sha256: str) -> None:
    if size and path.stat().st_size != size:
        raise UpdateError("ダウンロードしたインストーラーの大きさが合いません。時間をおいて試してください。")
    if sha256:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != sha256.lower():
            raise UpdateError("ダウンロードしたインストーラーが壊れています(SHA-256 が合いません)。")


def installer_command(path: Path, log: Path | None = None) -> list[str]:
    """静かに入れて、終わったら MCSM を起動し直す(MCSM.iss の [Run] の WizardSilent)。
    前の MCSM(画面・コア)が終わるのは、インストーラーの方で待つ(MCSM.iss の InitializeSetup)。"""
    cmd = [str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    if log is not None:
        cmd.append(f"/LOG={log}")
    return cmd
