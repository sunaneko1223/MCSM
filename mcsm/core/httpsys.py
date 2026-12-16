"""Windows: ポート 80 を「HTTP.sys」(Windows の HTTP の仕組み)と共有して、Let's Encrypt の確認に答える。

IIS などが HTTP.sys でポート 80 を使っていると、ふつうのソケットでは 80 を開けない(WinError 10013/10048)。
HTTP.sys は URL ごとに分けて共有できるので、/.well-known/acme-challenge/ の下だけを MCSM が受け持つ。

- 受け持つには URL の予約(urlacl)が1回だけ要る(管理者)。ファイアウォールの許可と同じ Windows の確認で一緒に行う。
- 待つのは PowerShell(.NET の HttpListener)。答えはフォルダのファイルから返す(トークンの形だけ受け付ける)。
- HTTP.sys の通信は Windows(System)が受けるので、ファイアウォールは 80 番だけプログラムを限らずに通す。
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from pathlib import Path

from .precheck import no_window_flags

PREFIX_PATH = "/.well-known/acme-challenge/"
FW_RULE = "MCSM - Web版の証明書 (TCP 80)"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,200}$")


def url(port: int = 80) -> str:
    return f"http://+:{port}{PREFIX_PATH}"


def _ps(script: str) -> list[str]:
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc]


def listener_script(folder: Path, port: int = 80) -> str:
    d = str(folder).replace("'", "''")
    return (
        "$ErrorActionPreference='Stop'\n"
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"  # 日本語の Windows でも文字化けしないように
        "$l = New-Object System.Net.HttpListener\n"
        f"$l.Prefixes.Add('{url(port)}')\n"
        "try { $l.Start() } catch {\n"
        "  $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }\n"
        "  [Console]::Out.WriteLine('ERR ' + [string]$e.ErrorCode + ' ' + $e.Message); [Console]::Out.Flush(); exit 2\n"
        "}\n"
        "[Console]::Out.WriteLine('READY'); [Console]::Out.Flush()\n"
        "while ($l.IsListening) {\n"
        "  $c = $l.GetContext()\n"
        "  $t = Split-Path -Leaf $c.Request.Url.AbsolutePath\n"
        f"  $f = Join-Path '{d}' $t\n"
        "  if ($t -match '^[A-Za-z0-9_-]{1,200}$' -and (Test-Path -LiteralPath $f)) {\n"
        "    $b = [IO.File]::ReadAllBytes($f); $c.Response.StatusCode = 200\n"
        "  } else {\n"
        "    $b = [Text.Encoding]::ASCII.GetBytes('not found'); $c.Response.StatusCode = 404\n"
        "  }\n"
        "  $c.Response.ContentType = 'text/plain'\n"
        "  $c.Response.ContentLength64 = $b.Length\n"
        "  $c.Response.OutputStream.Write($b, 0, $b.Length)\n"
        "  $c.Response.Close()\n"
        "}\n"
    )


class Listener:
    """PowerShell の HttpListener を動かしておく(証明書をもらう間だけ)。"""

    def __init__(self, folder: Path, port: int = 80) -> None:
        self.folder = Path(folder)
        self.port = port
        self.proc: subprocess.Popen | None = None

    def put(self, token: str, answer: str) -> None:
        if not TOKEN_RE.match(token):
            raise ValueError("bad token")
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / token).write_text(answer, encoding="ascii")

    def start(self, timeout: float = 30) -> str:
        """待ち始めたら ""、だめなら理由。"""
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            self.proc = subprocess.Popen(
                _ps(listener_script(self.folder, self.port)),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=no_window_flags(),
            )
        except OSError as e:
            return f"PowerShell を起動できませんでした({e})"
        import threading

        line: list[bytes] = []
        t = threading.Thread(
            target=lambda: line.append(self.proc.stdout.readline() if self.proc and self.proc.stdout else b""), daemon=True
        )
        t.start()
        t.join(timeout)
        text = _decode(line[0] if line else b"").strip()
        if text == "READY":
            return ""
        self.stop()
        return explain(text)

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(5)
            except Exception:
                pass
            self.proc = None
        for f in self.folder.glob("*") if self.folder.is_dir() else []:
            try:
                f.unlink()
            except OSError:
                pass


def _decode(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp932", "replace")  # 古い PowerShell の既定(日本語の Windows)


def explain(text: str) -> str:
    """HttpListener の失敗 → 理由。"ERR <番号> <説明>" の番号で分ける(5=アクセス拒否、183/32=ほかのソフトと重なる)。"""
    m = re.match(r"ERR\s+(-?\d+)\s*(.*)", text)
    code = int(m.group(1)) if m else None
    msg = (m.group(2) if m else text.removeprefix("ERR ")).strip()
    if code == 5 or "denied" in text.lower() or "拒否" in text:
        return "need_urlacl"
    if code in (183, 32):
        return f"ほかのソフトが同じ URL({PREFIX_PATH})を使っています({msg})"
    return msg or "Windows の HTTP の仕組みで待てませんでした"


# ---------------- 予約(urlacl)とファイアウォール(管理者・1回だけ)----------------
def setup_lines(port: int = 80) -> list[str]:
    """ファイアウォールを許可するときの Windows の確認で、一緒に行うこと(PowerShell の行)。"""
    from .paths import user_sid

    u = url(port)
    # この URL を受け持てるのは MCSM を使っている本人だけ(ほかのユーザーが証明書の確認に答えて、証明書を取れないように)
    who = user_sid() or "WD"  # shortcut: 自分の SID がわからないときは前と同じ(だれでも)。ふつうは起きない
    return [
        f"  netsh http delete urlacl url={u} | Out-Null",
        f"  netsh http add urlacl url={u} sddl='D:(A;;GX;;;{who})' | Out-Null",
        f"  Get-NetFirewallRule -DisplayName '{FW_RULE}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule",
        f"  New-NetFirewallRule -DisplayName '{FW_RULE}' -Group 'MCSM' -Direction Inbound -Action Allow -Protocol TCP"
        f" -LocalPort {port} -Profile Any | Out-Null",
    ]


def remove_lines(port: int = 80) -> list[str]:
    return [
        f"  netsh http delete urlacl url={url(port)} | Out-Null",
        f"  Get-NetFirewallRule -DisplayName '{FW_RULE}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule",
    ]


def status(port: int = 80) -> dict:
    """予約と 80 番のファイアウォールのルールがあるか(管理者なしで見られる)。"""
    fake = os.environ.get("MCSM_FIREWALL_FAKE", "")
    if fake:
        try:
            d = json.loads((Path(fake) / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"urlacl": bool(d.get("urlacl", True)), "rule80": bool(d.get("rule80", True))}
    if os.name != "nt":
        return {"urlacl": True, "rule80": True}
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"$a = (netsh http show urlacl url={url(port)}) -join ' ';"
        f"$r = [bool](Get-NetFirewallRule -DisplayName '{FW_RULE}');"
        "@{urlacl = ($a -match 'acme-challenge'); rule80 = $r} | ConvertTo-Json -Compress"
    )
    try:
        r = subprocess.run(_ps(script), capture_output=True, timeout=60, check=False, creationflags=no_window_flags())
        d = json.loads((r.stdout or b"{}").decode("utf-8", "replace") or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        d = {}
    return {"urlacl": bool(d.get("urlacl")), "rule80": bool(d.get("rule80"))}
