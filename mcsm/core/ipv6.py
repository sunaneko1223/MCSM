"""このPCの IPv6 のグローバルアドレス(外から入ってもらうときのもの)。

Windows は外へ出るときに「一時アドレス」(毎日変わる)を使うので、なるべく変わらない「パブリック」のほうを選ぶ。
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess

from .precheck import no_window_flags


def _is_global(a: str) -> bool:
    try:
        ip = ipaddress.IPv6Address(a.split("%")[0])
    except ValueError:
        return False
    return ip.is_global and not ip.is_multicast


def _by_route() -> str | None:
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    except OSError:  # IPv6 が使えないPC
        return None
    try:
        s.connect(("2001:4860:4860::8888", 9))  # 実際には送らない(経路を決めるだけ)
        a = s.getsockname()[0]
        return a if _is_global(a) else None
    except OSError:
        return None
    finally:
        s.close()


def _windows_public() -> str | None:
    try:
        r = subprocess.run(
            ["netsh", "interface", "ipv6", "show", "addresses"],
            capture_output=True,
            timeout=10,
            check=False,
            creationflags=no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = r.stdout.decode("utf-8", "replace") if r.stdout else ""
    if "�" in text:
        text = r.stdout.decode("cp932", "replace")
    public, other = [], []
    for line in text.splitlines():
        m = re.search(r"([0-9a-fA-F:]{2,}:[0-9a-fA-F:]+)(%\d+)?\s*$", line)
        if not m or not _is_global(m.group(1)):
            continue
        kind = line.split()[0] if line.split() else ""
        (public if kind in ("Public", "パブリック") else other).append(m.group(1))
    if public:
        return public[0]
    return other[0] if other else None  # 一時アドレスしかないとき


def global_ipv6() -> str | None:
    fixed = os.environ.get("MCSM_IPV6")  # 試験用("none" ならないことにする)
    if fixed:
        return None if fixed == "none" else fixed
    if os.name == "nt":
        a = _windows_public()
        if a:
            return a
    return _by_route()
