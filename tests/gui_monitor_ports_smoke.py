"""モニターのグラフと、ポート開放(偽のルーター・偽の確認サービス)の画面試験。"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from tests.fake_sources import FakeSources
from tests.test_ports import FakeNet

fake = FakeSources()
net = FakeNet()
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_MOJANG_MANIFEST"] = f"{fake.base}/mojang/manifest.json"
os.environ["MCSM_PAPER_API"] = f"{fake.base}/paper"
os.environ["MCSM_UPNP_LOCATION"] = f"{net.base}/desc.xml"
os.environ["MCSM_MCSRVSTAT_API"] = f"{net.base}/status"
os.environ["MCSM_IP_API"] = f"{net.base}/ip"
os.environ["MCSM_IPV6"] = "2001:db8::5"
fwdir = home / "fw"
fwdir.mkdir()
os.environ["MCSM_FIREWALL_FAKE"] = str(fwdir)
bindir = home / "bin"
bindir.mkdir()
fs = Path(__file__).parent / "fake_server.py"
(bindir / "java").write_text(
    f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "21.0.5"\' 1>&2; exit 0; fi\n'
    f"exec {sys.executable} {fs} normal\n"
)
(bindir / "java").chmod(0o755)
os.environ["PATH"] = f"{bindir}:{os.environ['PATH']}"
os.environ.pop("JAVA_HOME", None)

import json  # noqa: E402

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(cond, t=15):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if cond():
            return True
    raise AssertionError("timeout")


info = ensure_core()
w = MainWindow(CoreClient(info))
w.resize(1280, 900)
w.show()
pump(0.5)
w.open_create()
pump(0.3)
wz = w.wizard
wz._choose_mode("beginner")
pump(0.2)
next(b for b in wz.type_group.buttons() if b.key == "paper").setChecked(True)
wz._next()
wz.s_name.setText("サバイバル")
wz._next()
until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None)
wz.l_ver.setCurrentIndex(wz.l_ver.findData("1.21.11"))
wz._next()
until(lambda: wz.l_java.count() > 0)
wz.eula.setChecked(True)
wz._next()
until(lambda: wz.p_stage.text() == "作成しました!", 20)
wz._next()
until(lambda: w.detail_page.name == "サバイバル")
dp = w.detail_page

# ---- ポート: UPnP をオン → 起動したら開く ----
st = dp.settings_tab
dp.tabs.setCurrentWidget(st)
pump(0.3)
st._group.button(3).click()
until(lambda: st._ports.get("ports"))
assert not st.pf_check.isEnabled()  # 止まっている間は外からの確認はできない
assert st.pf_list.count() == 1 and any("手動" in x.text() for x in st.pf_list.itemAt(0).widget().findChildren(type(st.pf_note)))
until(lambda: st.pf_router_av["v4"].text() == "自動で開けられます" and st.pf_router_av["v6"].text() == "自動で開けられます")
assert "Aterm" in st.pf_rows["router"].desc.text()
assert all(b.isChecked() for b in st.pf_fam.values())
st.pf_upnp.setChecked(True)
until(lambda: st._ports.get("upnp"))
st._ports_call("", {"add": {"name": "Simple Voice Chat", "port": 24454, "proto": "UDP"}})
until(lambda: len(st._ports.get("ports", [])) == 2)
w.action("サバイバル", "start")
until(lambda: ("24454", "UDP") in net.mappings and ("25565", "TCP") in net.mappings, 20)
until(lambda: all(p.get("status") == {"v4": "open", "v6": "open"} for p in st._ports.get("ports", [])))
assert len(net.pinholes) == 2
until(lambda: st.pf_check.isEnabled())
st.pf_check.click()
until(lambda: st.pf_res["v4"][1].text() == "✅" and st.pf_res["v6"][1].text() == "✅")
assert st.pf_res["v4"][0].text() == "198.51.100.7:25565" and st.pf_res["v6"][0].text() == "[2001:db8::5]:25565"
assert not st.pf_note.isVisibleTo(st)
pump(0.3)
w.grab().save("/tmp/mp_ports.png")
# IPv6 を外す → IPv6 の穴を閉じて、結果も IPv4 だけ
st.pf_fam["v6"].click()
until(lambda: not net.pinholes and ("25565", "TCP") in net.mappings)
until(lambda: st._ports.get("families") == ["v4"] and "使わない" in st.pf_res["v6"][0].text())
st.pf_fam["v4"].click()  # 両方は外せない
pump(0.5)
assert st.pf_fam["v4"].isChecked()
st.pf_fam["v6"].click()
until(lambda: len(net.pinholes) == 2)
until(lambda: st._ports.get("families") == ["v4", "v6"])
print("ポート OK")

# ---- Windows ファイアウォール(偽): Java 全体の許可がある → 自動にする(手伝い役を準備)----
java = w.servers["サバイバル"]["java_path"]
broad = {"id": "TCP Query User{1}", "name": "Java(TM) Platform SE binary", "action": "Allow", "ports": "Any"}
(fwdir / "status.json").write_text(json.dumps({"mine": None, "other": [broad]}))
st._fill_ports(fresh=True)
until(lambda: "広すぎ" in st.pf_fw_state.text())
assert st.pf_fw.isVisibleTo(st) and st.pf_fw.text() == "自動にする(最初に1回準備)"
st.grab().save("/tmp/mp_fw_before.png")


def fw_exec(self):
    if self is getattr(st, "_fw_dialog", None) or self is getattr(st, "_howto_dialog", None):
        self.show()
        pump(0.3)
        self.grab().save("/tmp/mp_fw_dialog.png" if self is getattr(st, "_fw_dialog", None) else "/tmp/mp_howto.png")
        self.hide()
    return QDialog.DialogCode.Accepted


QDialog.exec = fw_exec
st.pf_fw.click()
until(lambda: "自動(起動中だけ" in st.pf_fw_state.text())
log = (fwdir / "helper.log").read_text(encoding="utf-8")
assert '"op": "disable", "ids": ["TCP Query User{1}"]' in log and '"op": "set"' in log and "25565" in log
assert (fwdir / "helper").exists() and not st.pf_fw.isVisibleTo(st) and not st.pf_fw_off.isVisibleTo(st)
pump(0.3)
w.grab().save("/tmp/mp_fw.png")
# アプリ設定 → 基本設定 に手伝い役の行が出る
from mcsm.ui.main_window import PAGE_SETTINGS  # noqa: E402

w.go_page(PAGE_SETTINGS)
sp = w.settings_page
sp.show_section(0)
until(lambda: sp.fw_helper_row.isVisibleTo(sp))
w.grab().save("/tmp/mp_fw_settings.png")
w.go_page(1)
dp.tabs.setCurrentWidget(st)
pump(0.2)
# IPv6 の設定のしかた(画面だけ確かめる)
st._ipv6_howto()
print("ファイアウォール OK")


# ---- モニター(参加方法に IPv4・IPv6 も出る) ----
dp.tabs.setCurrentIndex(0)
until(lambda: dp.conn["IPv4"].text() == "198.51.100.7:25565" and dp.conn["IPv6"].text() == "[2001:db8::5]:25565")
dp.mon_range_group.button(0).click()  # 10分
until(lambda: dp._mon_data and len(dp._mon_data.get("points", [])) >= 2, 40)
assert dp.chart.points and dp.mon_now.text().endswith(("MB", "GB")) or dp.mon_now.text() != "—"
dp.mon_group.button(3).click()  # TPS
until(lambda: dp._mon_data and dp._mon_data["summary"] and dp._mon_data["summary"]["tps"], 50)
dp._mon_fetch(force=True)
until(lambda: dp.mon_now.text() == "19.5", 10)
pump(0.3)
w.grab().save("/tmp/mp_tps.png")
dp.mon_group.button(0).click()
pump(0.3)
w.grab().save("/tmp/mp_mem.png")
assert not any("TPS from last" in t for t, _lv in w.logs_for("サバイバル"))  # 返事はコンソールに出さない
print("モニター OK")

# ---- 止めたら閉じる ----
w.action("サバイバル", "stop")
until(lambda: not net.mappings and not net.pinholes, 20)
until(lambda: not json.loads((fwdir / "status.json").read_text())["mine"])  # 止めたら Windows の許可も外す
until(lambda: dp.conn["IPv4"].text() == "—")
print("停止で閉じる OK")

w.quit_gui()
pump(0.3)
import httpx  # noqa: E402

httpx.post(
    f"http://127.0.0.1:{info.port}/api/v1/core/shutdown", headers={"Authorization": f"Bearer {info.token}"}, json={"stop_servers": True}
)
print("GUI MONITOR PORTS SMOKE OK")
