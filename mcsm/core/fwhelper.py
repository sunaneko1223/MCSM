"""Windows ファイアウォールの「手伝い役」: 確認なしで MCSM のルールを作る・消すためのもの。

仕組み(最初に1回だけ管理者の確認が出る):
- 管理者だけが書ける場所(C:\\ProgramData\\MCSM\\fwhelper)に helper.ps1 を置く(ほかの人・アプリが中身を書き換えられないように)
- Windows のタスク スケジューラに「\\MCSM\\FirewallHelper」(最上位の特権で実行)を登録する
- MCSM は、やってほしいこと(request.json)を書いて、タスクを動かす(schtasks /run は確認なしで動く)
- 手伝い役ができるのは「グループ MCSM のルールを作る・消す」と「java.exe の受信ルールを無効にする」だけ
  (Java 以外のアプリや、ほかのルールは触らない。request.json の中身もここで確かめる)
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

from . import firewall
from .precheck import no_window_flags

TASK_PATH = "\\MCSM\\"
TASK_NAME = "FirewallHelper"
TASK = TASK_PATH + TASK_NAME
REG_TAIL = "-Action $a -Principal $pr -Settings $st -Force | Out-Null"

HELPER_PS1 = r"""param([string]$Req, [string]$Res)
$ErrorActionPreference = 'Stop'
$r = $null
function Test-Java([string]$p) { return (Split-Path -Leaf $p) -in @('java.exe', 'javaw.exe') }
# 確認なしで許可を作れるのは、署名のある本物の Java だけ(名前を java.exe に変えたほかのプログラムを通さない)
# 署名した会社も確かめる(ほかの会社が署名したプログラムの名前を変えただけのものを通さない)
$JavaVendors = 'O="?(Oracle America|Eclipse\.org Foundation|Microsoft Corporation|Azul Systems|Amazon\.com Services|' +
  'BellSoft|Red Hat|International Business Machines|SAP SE)'
function Test-SignedJava([string]$p) {
  if (-not (Test-Java $p)) { return $false }
  $sig = Get-AuthenticodeSignature -LiteralPath $p
  # 元のファイル名は署名の中に入っているので、名前を変えただけのほかのプログラム(同じ会社のもの)も見分けられる
  $orig = [string](Get-Item -LiteralPath $p).VersionInfo.OriginalFilename
  $vendorOk = [string]$sig.SignerCertificate.Subject -match $JavaVendors
  return ($sig.Status -eq 'Valid') -and $vendorOk -and ($orig -in @('java.exe', 'javaw.exe'))
}
function Remove-Mine([string]$s) {
  Get-NetFirewallRule -Group 'MCSM' -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -in @(($s + 'TCP)'), ($s + 'UDP)')) } | Remove-NetFirewallRule
}
try {
  $r = Get-Content -Raw -Encoding UTF8 -LiteralPath $Req | ConvertFrom-Json
  foreach ($o in @($r.ops)) {
    $s = 'MCSM - ' + [string]$o.server + ' ('
    switch ([string]$o.op) {
      'set' {
        $p = [string]$o.program
        if (-not (Test-Path -LiteralPath $p -PathType Leaf) -or -not (Test-SignedJava $p)) {
          throw '署名のある Java ではないので、確認なしでは許可しません(PC の画面から管理者の確認つきで設定してください)'
        }
        Remove-Mine $s
        foreach ($proto in @('TCP', 'UDP')) {
          $ports = @(@($o.($proto.ToLower())) | ForEach-Object { [int]$_ } | Where-Object { $_ -ge 1 -and $_ -le 65535 })
          if ($ports.Count -gt 0) {
            New-NetFirewallRule -DisplayName ($s + $proto + ')') -Group 'MCSM' -Direction Inbound -Action Allow `
              -Program $p -Protocol $proto -LocalPort $ports -Profile Any | Out-Null
          }
        }
      }
      'remove' {
        Remove-Mine $s
      }
      'disable' {
        foreach ($id in @($o.ids)) {
          $rule = Get-NetFirewallRule -Name ([string]$id) -ErrorAction SilentlyContinue
          if ($rule -and $rule.Direction -eq 'Inbound' -and $rule.Group -ne 'MCSM') {
            $af = $rule | Get-NetFirewallApplicationFilter
            if (Test-Java ([string]$af.Program)) { $rule | Disable-NetFirewallRule }
          }
        }
      }
    }
  }
  @{ id = [string]$r.id; ok = $true } | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 -LiteralPath $Res
} catch {
  @{ id = [string]$r.id; ok = $false; error = [string]$_ } | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 -LiteralPath $Res
}
"""


class HelperError(Exception):
    pass


def supported() -> bool:
    return firewall.supported()


def _fake() -> str:
    return firewall.FAKE


def _q(s: str) -> str:
    return firewall._q(s)


def installed() -> bool:
    if _fake():
        return os.path.exists(os.path.join(_fake(), "helper"))
    if os.name != "nt":
        return False
    try:
        r = subprocess.run(
            ["schtasks", "/query", "/tn", TASK],
            capture_output=True,
            timeout=15,
            check=False,
            creationflags=no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _ops_script(ops: list[dict]) -> str:
    """最初の準備のときに一緒にやること(広い許可の無効化・最初のルール)を PowerShell にする。"""
    lines = []
    for o in ops:
        if o["op"] == "disable":
            for rid in o["ids"]:
                lines.append(f"  Disable-NetFirewallRule -Name {_q(rid)} -ErrorAction SilentlyContinue")
        elif o["op"] == "set":
            need = {k.upper(): v for k, v in (("tcp", o.get("tcp", [])), ("udp", o.get("udp", []))) if v}
            body = firewall.apply_script(o["server"], o["program"], need, []).splitlines()
            lines += [ln for ln in body if ln.startswith("  ") and "exit 0" not in ln]
    return "\n".join(lines)


def install_script(work_dir: Path, user: str, ops: list[dict]) -> str:
    req, res = work_dir / "request.json", work_dir / "result.json"
    b64 = base64.b64encode(HELPER_PS1.encode("utf-8")).decode("ascii")
    arg = f'-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{{0}}" -Req "{req}" -Res "{res}"'
    return (
        "\n".join(
            [
                "$ErrorActionPreference='Stop'",
                "try {",
                # 親のフォルダ(ProgramData\MCSM)をほかのユーザーが先に作っていても、乗っ取られないようにする:
                # リンク(ジャンクション)なら止める。持ち主を管理者にして、管理者と SYSTEM だけが書けるようにする
                "  $parent = Join-Path $env:ProgramData 'MCSM'",
                "  $dir = Join-Path $parent 'fwhelper'",
                "  foreach ($d in @($parent, $dir)) {",
                "    if ((Test-Path -LiteralPath $d) -and ((Get-Item -LiteralPath $d -Force).Attributes -band"
                " [IO.FileAttributes]::ReparsePoint)) { throw 'link' }",
                "  }",
                "  New-Item -ItemType Directory -Force -Path $parent | Out-Null",
                "  icacls $parent /setowner '*S-1-5-32-544' /T /C /Q | Out-Null",
                "  icacls $parent /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F'"
                " '*S-1-5-32-545:(OI)(CI)RX' /T /C /Q | Out-Null",
                "  if (Test-Path -LiteralPath $dir) { Remove-Item -Recurse -Force -LiteralPath $dir }",
                "  New-Item -ItemType Directory -Force -Path $dir | Out-Null",
                # 管理者と SYSTEM だけが書ける(ふつうのユーザー・アプリは読むだけ)
                "  icacls $dir /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F'"
                " '*S-1-5-32-545:(OI)(CI)RX' | Out-Null",
                "  $file = Join-Path $dir 'helper.ps1'",
                f"  [IO.File]::WriteAllText($file, [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')),"
                " (New-Object Text.UTF8Encoding $true))",
                f"  $a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ({_q(arg)} -f $file)",
                f"  $pr = New-ScheduledTaskPrincipal -UserId {_q(user)} -LogonType Interactive -RunLevel Highest",
                "  $st = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries"
                " -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances Queue",
                f"  Register-ScheduledTask -TaskName {_q(TASK_NAME)} -TaskPath {_q(TASK_PATH)} {REG_TAIL}",
                _ops_script(ops),
                "  exit 0",
                "} catch { exit 1 }",
            ]
        )
        + "\n"
    )


def uninstall_script() -> str:
    return (
        "$ErrorActionPreference='Stop'\ntry {\n"
        "  Get-NetFirewallRule -Group 'MCSM' -ErrorAction SilentlyContinue | Remove-NetFirewallRule\n"
        f"  Unregister-ScheduledTask -TaskName {_q(TASK_NAME)} -TaskPath {_q(TASK_PATH)} -Confirm:$false -ErrorAction SilentlyContinue\n"
        "  Remove-Item -Recurse -Force -LiteralPath (Join-Path $env:ProgramData 'MCSM\\fwhelper') -ErrorAction SilentlyContinue\n"
        "  exit 0\n} catch { exit 1 }\n"
    )


def _user() -> str:
    dom, name = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    return f"{dom}\\{name}" if dom else name


def install(work_dir: Path, ops: list[dict]) -> None:
    """手伝い役を登録する(Windows の確認が1回出る)。ops は一緒にやること(広い許可の無効化など)。"""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    if _fake():
        Path(_fake(), "helper").write_text("installed", encoding="utf-8")
        _fake_apply(ops)
        return
    try:
        firewall._run_elevated(install_script(work_dir, _user(), ops))
    except firewall.FirewallError as e:
        raise HelperError(str(e)) from e
    if not installed():
        raise HelperError("手伝い役を登録できませんでした")


def uninstall() -> None:
    if _fake():
        Path(_fake(), "helper").unlink(missing_ok=True)
        _fake_apply([{"op": "remove_all"}])
        return
    try:
        firewall._run_elevated(uninstall_script())
    except firewall.FirewallError as e:
        raise HelperError(str(e)) from e


def run(work_dir: Path, ops: list[dict], timeout: float = 30.0) -> None:
    """手伝い役に頼む(確認なし)。終わるまで待つ。"""
    if not ops:
        return
    if _fake():
        if not installed():
            raise HelperError("手伝い役が準備されていません")
        _fake_apply(ops)
        return
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex
    res = work_dir / "result.json"
    res.unlink(missing_ok=True)
    tmp = work_dir / "request.tmp"
    tmp.write_text(json.dumps({"id": rid, "ops": ops}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, work_dir / "request.json")
    try:
        r = subprocess.run(
            ["schtasks", "/run", "/tn", TASK],
            capture_output=True,
            timeout=15,
            check=False,
            creationflags=no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise HelperError("手伝い役を動かせませんでした") from e
    if r.returncode != 0:
        raise HelperError("手伝い役が見つかりません(アプリ設定 → 基本設定 で準備し直してください)")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(0.25)
        try:
            d = json.loads(res.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if d.get("id") != rid:
            continue
        if not d.get("ok"):
            raise HelperError(f"ファイアウォールを変えられませんでした({d.get('error', '')})")
        return
    raise HelperError("手伝い役の返事がありませんでした")


def set_op(server: str, java: str, ports: list[dict]) -> dict:
    need = firewall.needed(ports)
    return {"op": "set", "server": server, "program": os.path.abspath(java), "tcp": need.get("TCP", []), "udp": need.get("UDP", [])}


def remove_op(server: str) -> dict:
    return {"op": "remove", "server": server}


def disable_op(ids: list[str]) -> dict:
    return {"op": "disable", "ids": list(ids)}


# ---------------- 試験用(Windows 以外) ----------------
def _fake_apply(ops: list[dict]) -> None:
    """status.json を、手伝い役がやったあとの状態に書き換える(firewall.status が読む)。"""
    p = Path(_fake(), "status.json")
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    mine = [m for m in (d.get("mine") or []) if isinstance(m, dict)]
    other = d.get("other") or []
    other = other if isinstance(other, list) else [other]
    with open(Path(_fake(), "helper.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(ops, ensure_ascii=False) + "\n")
    for o in ops:
        if o["op"] == "set":
            mine = [m for m in mine if m["name"] not in (firewall.rule_name(o["server"], "TCP"), firewall.rule_name(o["server"], "UDP"))]
            for proto in ("TCP", "UDP"):
                ports = o.get(proto.lower()) or []
                if ports:
                    mine.append(
                        {
                            "name": firewall.rule_name(o["server"], proto),
                            "enabled": "True",
                            "program": o["program"],
                            "protocol": proto,
                            "ports": ",".join(map(str, ports)),
                        }
                    )
        elif o["op"] == "remove":
            mine = [m for m in mine if m["name"] not in (firewall.rule_name(o["server"], "TCP"), firewall.rule_name(o["server"], "UDP"))]
        elif o["op"] == "disable":
            other = [x for x in other if x.get("id") not in o["ids"]]
        elif o["op"] == "remove_all":
            mine = []
    p.write_text(json.dumps({"mine": mine, "other": other}, ensure_ascii=False), encoding="utf-8")
