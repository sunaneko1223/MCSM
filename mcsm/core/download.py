"""安全なダウンロード(一時ファイル+チェックサム検証+再試行+取り消し)。設計書 13-5。"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .sources import TIMEOUT, USER_AGENT

RETRIES = 3


class DownloadError(Exception):
    pass


class Cancelled(Exception):
    pass


def download(
    url: str,
    dest: Path,
    *,
    sha1: str | None = None,
    sha256: str | None = None,
    sha512: str | None = None,
    md5: str | None = None,
    allow_unverified: bool = False,
    progress: Callable[[int, int | None], None] | None = None,
    cancel: threading.Event | None = None,
    retries: int = RETRIES,
    backoff: float = 1.0,
    user_agent: str = USER_AGENT,
) -> Path:
    """url を dest に保存する。チェックサムが一致したときだけ dest が現れる。"""
    if not sha1 and not sha256 and not sha512 and not md5 and not allow_unverified:
        # 未検証のファイルは使わない(例外: ミラーサイトのように、利用者が確認したうえで選んだもの)
        raise DownloadError("検証用のチェックサムがありません")
    if not str(url).lower().startswith("https://"):
        # 途中で書き換えられないよう、ダウンロードは https だけ
        raise DownloadError("https 以外のダウンロード元は使えません")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        try:
            _fetch(url, part, sha1, sha256, sha512, progress, cancel, md5, user_agent)
            os.replace(part, dest)
            return dest
        except Cancelled:
            part.unlink(missing_ok=True)
            raise
        except (httpx.HTTPError, DownloadError, OSError) as e:
            last_err = e
            part.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(backoff * attempt)
    if isinstance(last_err, DownloadError):
        raise last_err
    if isinstance(last_err, OSError) and not isinstance(last_err, httpx.HTTPError):
        raise DownloadError(f"ファイルを書き込めませんでした({last_err})。空き容量や権限を確認してください。")
    raise DownloadError("ダウンロードできませんでした。ネット接続を確認してください。")


def _fetch(url, part: Path, sha1, sha256, sha512, progress, cancel, md5=None, user_agent: str = USER_AGENT) -> None:
    h5 = hashlib.md5(usedforsecurity=False) if md5 else None
    h1 = hashlib.sha1(usedforsecurity=False) if sha1 else None
    h256 = hashlib.sha256() if sha256 else None
    h512 = hashlib.sha512() if sha512 else None
    with (
        httpx.Client(headers={"User-Agent": user_agent}, timeout=TIMEOUT, follow_redirects=True) as c,
        c.stream("GET", url) as r,
    ):
        if r.status_code >= 400:
            raise DownloadError(f"ダウンロード元がエラーを返しました(HTTP {r.status_code})。")
        if r.url.scheme != "https" or any(h.url.scheme != "https" for h in r.history):  # https から http へ転送されたもの
            raise DownloadError("https 以外のダウンロード元には転送できません")
        total = int(r.headers.get("content-length") or 0) or None
        done = 0
        with open(part, "wb") as f:
            for chunk in r.iter_bytes(65536):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                f.write(chunk)
                done += len(chunk)
                if h1:
                    h1.update(chunk)
                if h256:
                    h256.update(chunk)
                if h512:
                    h512.update(chunk)
                if h5:
                    h5.update(chunk)
                if progress:
                    progress(done, total)
    if h1 and h1.hexdigest().lower() != sha1.lower():
        raise DownloadError("ダウンロードしたファイルが壊れていました(チェックサム不一致)。")
    if h256 and h256.hexdigest().lower() != sha256.lower():
        raise DownloadError("ダウンロードしたファイルが壊れていました(チェックサム不一致)。")
    if h512 and h512.hexdigest().lower() != sha512.lower():
        raise DownloadError("ダウンロードしたファイルが壊れていました(チェックサム不一致)。")
    if h5 and h5.hexdigest().lower() != md5.lower():
        raise DownloadError("ダウンロードしたファイルが壊れていました(チェックサム不一致)。")
