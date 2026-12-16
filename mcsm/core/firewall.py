"""Windows ファイアウォール: サーバーごとに「この Java の、このポートだけ」を許可する。

- 読むだけ(状態を見る)は管理者はいらない。作る・消すときは Windows の確認(管理者)が1回出る。
- ルールはグループ「MCSM」、名前は「MCSM - <サーバー名> (TCP/UDP)」。
- 以前 Windows の「アクセスを許可しますか?」で作られた、その Java の広い許可(どのポートでも通す)や
  ブロックのルールも見つけて、利用者が選べば無効にする(消さずに無効にするので、Windows の画面で戻せる)。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess

from .precheck import no_window_flags

GROUP = "MCSM"
# 試験用: Windows 以外で画面を試すときに、PowerShell の代わりに このフォルダの status.json を読み、スクリプトを書き出す
FAKE = os.environ.get("MCSM_FIREWALL_FAKE", "")


class FirewallError(Exception):
    pass


def supported() -> bool:
    return os.name == "nt" or bool(FAKE)


def _q(s: str) -> str:
    """PowerShell の '…' の中に入れる文字列。"""
    return "'" + str(s).replace("'", "''") + "'"


def prefix(server: str) -> str:
    return f"MCSM - {server} ("


def rule_name(server: str, proto: str) -> str:
    # 名前で完全に一致させる(「A」の操作で「A (2)」のルールまで消さないように)
    return prefix(server) + proto + ")"


def _names(server: str) -> str:
    return f"@({_q(rule_name(server, 'TCP'))}, {_q(rule_name(server, 'UDP'))})"


def needed(ports: list[dict]) -> dict[str, list[int]]:
    """開けるポートの一覧 → {"TCP": [...], "UDP": [...]}。"""
    out: dict[str, list[int]] = {"TCP": [], "UDP": []}
    for p in ports:
        for proto in ("TCP", "UDP") if p["proto"] == "TCP/UDP" else (p["proto"],):
            if p["port"] not in out[proto]:
                out[proto].append(int(p["port"]))
    return {k: sorted(v) for k, v in out.items() if v}


def ports_label(need: dict[str, list[int]]) -> str:
    return "、".join(f"{','.join(map(str, v))}/{k}" for k, v in need.items())


# ---------------- 状態を見る(管理者なし) ----------------
def status_script(server: str, java: str) -> str:
    return (
        "$ErrorActionPreference='SilentlyContinue';"
        f"$p={_q(os.path.abspath(java))};$s={_names(server)};"
        "$mine=@(Get-NetFirewallRule -Group 'MCSM' | Where-Object { $_.DisplayName -in $s } | ForEach-Object {"
        " $pf=$_ | Get-NetFirewallPortFilter; $af=$_ | Get-NetFirewallApplicationFilter;"
        " [pscustomobject]@{name=$_.DisplayName; enabled=[string]$_.Enabled; program=[string]$af.Program;"
        " protocol=[string]$pf.Protocol; ports=(@($pf.LocalPort) -join ',')} });"
        "$other=@(Get-NetFirewallApplicationFilter | Where-Object { $_.Program -eq $p } | Get-NetFirewallRule |"
        " Where-Object { $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Group -ne 'MCSM' } | ForEach-Object {"
        " $pf=$_ | Get-NetFirewallPortFilter;"
        " [pscustomobject]@{id=$_.Name; name=$_.DisplayName; action=[string]$_.Action; ports=(@($pf.LocalPort) -join ',')} });"
        "@{mine=$mine; other=$other} | ConvertTo-Json -Depth 4 -Compress"
    )


def parse_status(raw: str, java: str, need: dict[str, list[int]]) -> dict:
    """PowerShell の結果 → 状態。

    state: mine(このサーバーだけ許可・一致)/ stale(作ったが、ポートか Java が変わった)/ none(MCSM のルールなし)
    broad: その Java をどのポートでも通す許可 / block: その Java を止めるルール(許可より強い)
    """
    try:
        d = json.loads(raw or "{}")
    except ValueError:
        d = {}

    def lst(v) -> list[dict]:
        if v is None:
            return []
        return v if isinstance(v, list) else [v]

    mine, other = lst(d.get("mine")), lst(d.get("other"))
    jn = os.path.normcase(os.path.abspath(java))
    ok = True
    for proto, ports in need.items():
        r = next((m for m in mine if m.get("protocol", "").upper() == proto), None)
        if (
            r is None
            or r.get("enabled") != "True"
            or os.path.normcase(r.get("program", "")) != jn
            or sorted(int(x) for x in str(r.get("ports", "")).split(",") if x.strip().isdigit()) != ports
        ):
            ok = False
    extra = {m.get("protocol", "").upper() for m in mine} - set(need)  # 使わなくなった TCP/UDP のルール
    state = "mine" if ok and mine and not extra else ("stale" if mine else "none")
    broad = [
        {"id": o["id"], "name": o.get("name", "")}
        for o in other
        if o.get("action") == "Allow" and str(o.get("ports", "Any")) in ("Any", "")
    ]
    block = [{"id": o["id"], "name": o.get("name", "")} for o in other if o.get("action") == "Block"]
    return {"state": state, "broad": broad, "block": block}


def status(server: str, java: str, ports: list[dict]) -> dict:
    need = needed(ports)
    base = {"supported": supported(), "ports": ports_label(need)}
    if not supported():
        return {**base, "state": "none", "broad": [], "block": []}
    if FAKE:
        try:
            raw = open(os.path.join(FAKE, "status.json"), encoding="utf-8").read()
        except OSError:
            raw = ""
        return {**base, **parse_status(raw, java, need)}
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", status_script(server, java)],
            capture_output=True,
            timeout=60,
            check=False,
            creationflags=no_window_flags(),
        )
        raw = (r.stdout or b"").decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        raw = ""
    return {**base, **parse_status(raw, java, need)}


# ---------------- 作る・消す(管理者) ----------------
def _remove_mine(server: str) -> str:
    return (
        "Get-NetFirewallRule -Group 'MCSM' -ErrorAction SilentlyContinue"
        f" | Where-Object {{ $_.DisplayName -in {_names(server)} }} | Remove-NetFirewallRule"
    )


def apply_script(
    server: str, java: str, need: dict[str, list[int]], disable_ids: list[str], remote: str = "", extra: list[str] | None = None
) -> str:
    """remote: 相手を絞る(Web版は "LocalSubnet" = 同じ Wi-Fi・LAN の中だけ。ネットワークが「パブリック」でも通す)。"""
    lines = [
        "$ErrorActionPreference='Stop'",
        "try {",
        "  " + _remove_mine(server),
    ]
    for proto, ports in need.items():
        lines.append(
            f"  New-NetFirewallRule -DisplayName {_q(rule_name(server, proto))} -Group 'MCSM' -Direction Inbound -Action Allow"
            f" -Program {_q(os.path.abspath(java))} -Protocol {proto} -LocalPort {','.join(map(str, ports))} -Profile Any"
            + (f" -RemoteAddress {remote}" if remote else "")
            + " | Out-Null"
        )
    for rid in disable_ids:
        lines.append(f"  Disable-NetFirewallRule -Name {_q(rid)}")
    lines += [*(extra or []), "  exit 0", "} catch { exit 1 }"]
    return "\n".join(lines) + "\n"


def remove_script(server: str) -> str:
    return "$ErrorActionPreference='Stop'\ntry {\n  " + _remove_mine(server) + "\n  exit 0\n} catch { exit 1 }\n"


def powershell_exe() -> str:
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


MAX_CMDLINE = 32000  # Windows のコマンドラインの上限(32767 文字)より少し下


def encoded_args(script: str) -> str:
    """PowerShell に渡す引数。スクリプトは -EncodedCommand で直接渡す。

    一時ファイルに書くと、管理者の確認が出ている間にほかのアプリが中身を書き換えられるため。
    """
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    args = f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {enc}"
    if len(args) > MAX_CMDLINE:
        raise FirewallError("ファイアウォールの設定が長すぎます")
    return args


def _run_elevated(script: str) -> None:
    """管理者として PowerShell を動かす(Windows の確認画面が出る)。終わるまで待つ。"""
    if not supported():
        raise FirewallError("Windows だけで使えます")
    if FAKE:
        with open(os.path.join(FAKE, "scripts.log"), "a", encoding="utf-8") as f:
            f.write(script + "----\n")
        return
    params = encoded_args(script)
    import ctypes
    from ctypes import wintypes

    class SEI(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS(終わるのを待つため)
    sei.lpVerb = "runas"
    sei.lpFile = powershell_exe()  # 名前だけだと、PATH の先に置かれた偽物を管理者で動かしてしまうおそれがある
    sei.lpParameters = params
    sei.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):  # type: ignore[attr-defined]
        if ctypes.GetLastError() == 1223:  # type: ignore[attr-defined]
            raise FirewallError("Windows の確認で「いいえ」が選ばれました")
        raise FirewallError("ファイアウォールの設定を始められませんでした")
    k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    k32.WaitForSingleObject(sei.hProcess, 120_000)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
    k32.CloseHandle(sei.hProcess)
    if code.value != 0:
        raise FirewallError("ファイアウォールのルールを変えられませんでした")


def allow(server: str, java: str, ports: list[dict], disable_ids: list[str], remote: str = "", extra: list[str] | None = None) -> None:
    if not os.path.isfile(java):
        raise FirewallError("サーバーの Java が見つかりません。起動設定の Java を確認してください")
    need = needed(ports)
    if not need:
        raise FirewallError("開けるポートがありません")
    _run_elevated(apply_script(server, java, need, disable_ids, remote, extra))


def remove(server: str) -> None:
    _run_elevated(remove_script(server))
