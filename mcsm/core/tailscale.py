"""Tailscale(設計: 2026-12-07 の画面案)。ポートを開けられない人向け。

- 入っているか・ログインしているか・この PC の名前とアドレス(tailscale status --json)
- Web版を Tailscale の中から: ファイアウォールで 100.64.0.0/10(と Tailscale の IPv6)からだけ通す
- Web版をだれでも(Funnel): tailscale funnel で https://<この PC>.ts.net を 127.0.0.1 の入口につなぐ
- マイクラ: サーバーのポートを Tailscale からだけ通す(ルールはサーバーごと)
Tailscale のアプリ・アカウントは利用者が用意する(MCSM は入れない)。
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess

from .precheck import no_window_flags

TS_V4 = ipaddress.ip_network("100.64.0.0/10")
TS_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
REMOTE = f"{TS_V4},{TS_V6}"  # ファイアウォールの「相手」
DOWNLOAD = "https://tailscale.com/download"
ADMIN_MACHINES = "https://login.tailscale.com/admin/machines"
FAKE = os.environ.get("MCSM_TAILSCALE_FAKE", "")  # 試験: tailscale の代わりに動かすもの(python のスクリプト)
_URL = re.compile(r"https://login\.tailscale\.com/\S+")


class TailscaleError(Exception):
    pass


def in_tailnet(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a in TS_V4 if a.version == 4 else a in TS_V6


def cli() -> list[str] | None:
    if FAKE:
        import sys

        return [sys.executable, FAKE]
    for c in (
        shutil.which("tailscale"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe"),
    ):
        if c and os.path.isfile(c):
            return [c]
    return None


def _run(args: list[str], timeout: float = 20) -> tuple[int, str]:
    c = cli()
    if c is None:
        raise TailscaleError("Tailscale が入っていません")
    try:
        r = subprocess.run(c + args, capture_output=True, timeout=timeout, check=False, creationflags=no_window_flags())
    except subprocess.TimeoutExpired as e:
        raise TailscaleError("Tailscale から答えがありませんでした") from e
    except OSError as e:
        raise TailscaleError(f"Tailscale を動かせませんでした: {e}") from e
    out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
    return r.returncode, out


def status() -> dict:
    """{installed, state(Running/NeedsLogin/Stopped/...), ready, name(DNS 名), ipv4, ipv6}"""
    base = {"installed": cli() is not None, "state": "", "ready": False, "name": "", "ipv4": "", "ipv6": ""}
    if not base["installed"]:
        return base
    try:
        code, out = _run(["status", "--json"])
    except TailscaleError as e:
        return {**base, "state": "error", "error": str(e)}
    try:
        d = json.loads(out[out.find("{") :])
    except ValueError:
        return {**base, "state": "error" if code else "Stopped"}
    me = d.get("Self") or {}
    ips = me.get("TailscaleIPs") or []
    st = str(d.get("BackendState") or "")
    return {
        **base,
        "state": st,
        "ready": st == "Running",
        "name": str(me.get("DNSName") or "").rstrip("."),
        "ipv4": next((i for i in ips if ":" not in i), ""),
        "ipv6": next((i for i in ips if ":" in i), ""),
    }


def funnel_status(local_port: int) -> bool:
    """この PC の Funnel が、MCSM の入口(127.0.0.1:local_port)を出しているか。"""
    try:
        code, out = _run(["funnel", "status", "--json"])
    except TailscaleError:
        return False
    try:
        d = json.loads(out[out.find("{") :]) if "{" in out else {}
    except ValueError:
        return False
    allowed = any((d.get("AllowFunnel") or {}).values())
    target = f"127.0.0.1:{local_port}"
    web = d.get("Web") or {}
    proxied = any(target in str((h or {}).get("Proxy", "")) for site in web.values() for h in ((site or {}).get("Handlers") or {}).values())
    return allowed and proxied


def funnel_on(local_port: int) -> dict:
    """だれでも開けるようにする。Funnel がまだ許されていないときは、許可のページ(url)を返す。"""
    code, out = _run(["funnel", "--bg", "--yes", f"http://127.0.0.1:{local_port}"], timeout=40)
    m = _URL.search(out)
    if code != 0 or (m and "funnel" in out.lower() and not funnel_status(local_port)):
        if m:
            return {"ok": False, "url": m.group(0), "message": "Tailscale のページで Funnel を許可してから、もう一度オンにしてください"}
        raise TailscaleError(out.strip().splitlines()[-1] if out.strip() else "Funnel をオンにできませんでした")
    return {"ok": True}


def funnel_off() -> None:
    _run(["funnel", "--https=443", "off"])
