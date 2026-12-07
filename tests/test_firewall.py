"""Windows ファイアウォール(サーバーごとの許可)。ここでは PowerShell に渡す中身と、結果の読み取りを試す。"""

import json
import os

from mcsm.core import firewall as fw

JAVA = os.path.abspath("C:/Java/jdk-21/bin/java.exe") if os.name == "nt" else "/opt/java/bin/java"
PORTS = [
    {"port": 32761, "proto": "TCP"},
    {"port": 24454, "proto": "UDP"},
    {"port": 19132, "proto": "TCP/UDP"},
]


def test_needed_and_label():
    need = fw.needed(PORTS)
    assert need == {"TCP": [19132, 32761], "UDP": [19132, 24454]}
    assert fw.ports_label(need) == "19132,32761/TCP、19132,24454/UDP"


def test_apply_script_quotes_and_rules():
    s = fw.apply_script("鯖 'a'", JAVA, {"TCP": [32761]}, ["{abc}", "TCP Query User{x}"])
    assert "'MCSM - 鯖 ''a'' (TCP)'" in s  # ' はエスケープ
    assert "-Protocol TCP -LocalPort 32761" in s and "-Group 'MCSM'" in s and "-Direction Inbound -Action Allow" in s
    assert "Disable-NetFirewallRule -Name '{abc}'" in s and "Disable-NetFirewallRule -Name 'TCP Query User{x}'" in s
    assert "Remove-NetFirewallRule" in s.splitlines()[2]  # 先に古い MCSM のルールを消す
    assert s.rstrip().endswith("} catch { exit 1 }")
    r = fw.remove_script("鯖")
    assert "StartsWith('MCSM - 鯖 (')" in r and "Remove-NetFirewallRule" in r


def _raw(mine, other):
    return json.dumps({"mine": mine, "other": other})


def test_parse_status_states():
    need = {"TCP": [32761], "UDP": [24454]}
    ok = [
        {"name": "MCSM - 鯖 (TCP)", "enabled": "True", "program": JAVA, "protocol": "TCP", "ports": "32761"},
        {"name": "MCSM - 鯖 (UDP)", "enabled": "True", "program": JAVA, "protocol": "UDP", "ports": "24454"},
    ]
    broad = {"id": "TCP Query User{1}", "name": "Java(TM) Platform SE binary", "action": "Allow", "ports": "Any"}
    block = {"id": "UDP Query User{2}", "name": "Java(TM) Platform SE binary", "action": "Block", "ports": "Any"}
    narrow = {"id": "x", "name": "自分で作った", "action": "Allow", "ports": "25565"}
    st = fw.parse_status(_raw(ok, [broad, block, narrow]), JAVA, need)
    assert st["state"] == "mine" and [b["id"] for b in st["broad"]] == ["TCP Query User{1}"] and st["block"][0]["id"] == "UDP Query User{2}"
    # ポートが変わった
    assert fw.parse_status(_raw(ok, []), JAVA, {"TCP": [25565], "UDP": [24454]})["state"] == "stale"
    # Java が変わった
    assert fw.parse_status(_raw(ok, []), JAVA + "x", need)["state"] == "stale"
    # 使わなくなった UDP のルールが残っている
    assert fw.parse_status(_raw(ok, []), JAVA, {"TCP": [32761]})["state"] == "stale"
    # MCSM のルールなし(PowerShell は1件だけだと配列にしない)
    st = fw.parse_status(json.dumps({"mine": None, "other": broad}), JAVA, need)
    assert st["state"] == "none" and len(st["broad"]) == 1
    assert fw.parse_status("", JAVA, need)["state"] == "none"  # 読めないとき


def test_helper_scripts():
    from pathlib import Path

    from mcsm.core import fwhelper

    s = fwhelper.install_script(Path("C:/Users/a/AppData/Roaming/MCSM/fw"), "PC\\a", [fwhelper.disable_op(["TCP Query User{1}"])])
    assert "icacls $dir /inheritance:r" in s and "*S-1-5-32-545:(OI)(CI)RX" in s  # ふつうのユーザーは読むだけ
    assert "-RunLevel Highest" in s and "-UserId 'PC\\a'" in s and "-TaskPath '\\MCSM\\'" in s
    assert "Disable-NetFirewallRule -Name 'TCP Query User{1}'" in s
    assert "request.json" in s and "result.json" in s
    import base64
    import re

    b64 = re.search(r"FromBase64String\('([^']+)'\)", s).group(1)
    ps = base64.b64decode(b64).decode("utf-8")
    assert "Test-Java" in ps and "'java.exe', 'javaw.exe'" in ps and "-Group 'MCSM'" in ps  # Java 以外は許可しない
    u = fwhelper.uninstall_script()
    assert "Unregister-ScheduledTask" in u and "Get-NetFirewallRule -Group 'MCSM'" in u
    op = fwhelper.set_op("鯖", JAVA, PORTS)
    assert op == {"op": "set", "server": "鯖", "program": os.path.abspath(JAVA), "tcp": [19132, 32761], "udp": [19132, 24454]}


def test_auto_firewall_with_fake(tmp_path, monkeypatch):
    """手伝い役(偽)で: 自動にする → 起動で許可 → 止めて外す。"""
    import asyncio
    import sys
    from pathlib import Path

    from mcsm.core.command import LaunchConfig
    from mcsm.services.server_service import ServerService

    fake = tmp_path / "fw"
    fake.mkdir()
    monkeypatch.setattr(fw, "FAKE", str(fake))
    broad = {"id": "TCP Query User{1}", "name": "Java(TM) Platform SE binary", "action": "Allow", "ports": "Any"}
    (fake / "status.json").write_text(json.dumps({"mine": None, "other": [broad]}))
    fs = str(Path(__file__).parent / "fake_server.py")
    svc = ServerService(
        tmp_path / "app" / "servers.json",
        cmd_factory=lambda: [sys.executable, fs, "normal"],
        precheck_fn=lambda: [],
        backups_root=tmp_path / "bk",
    )
    d = tmp_path / "鯖"
    d.mkdir()
    (d / "server.properties").write_text("server-port=32761\n")
    svc.add_server("鯖", d, LaunchConfig(java_path=sys.executable))
    m = svc._managers["鯖"]

    async def go():
        info = await svc.ports_info("鯖", fresh=True)
        assert info["firewall"]["broad"] and not info["firewall"]["helper"] and not info["firewall"]["auto"]
        await svc.set_ports_config("鯖", upnp=True)
        info = await svc.enable_fw_auto("鯖", ["TCP Query User{1}", "知らないルール"])
        assert info["firewall"]["helper"] and info["firewall"]["auto"] and not info["firewall"]["broad"]
        log = (fake / "helper.log").read_text(encoding="utf-8")
        assert "知らないルール" not in log  # 見つけたものだけ無効にする
        await svc.start("鯖")
        for _ in range(100):
            await asyncio.sleep(0.05)
            if (await svc.ports_info("鯖", fresh=True))["firewall"]["state"] == "mine":
                break
        assert (await svc.ports_info("鯖", fresh=True))["firewall"]["state"] == "mine"
        await m.stop()
        for _ in range(100):
            await asyncio.sleep(0.05)
            if (await svc.ports_info("鯖", fresh=True))["firewall"]["state"] == "none":
                break
        assert (await svc.ports_info("鯖", fresh=True))["firewall"]["state"] == "none"  # 止めたら外す
        h = await svc.uninstall_helper()
        assert h == {"supported": True, "installed": False}

    asyncio.run(go())
