"""ステップ⑤の画面の通し試験(オフスクリーン)。リソース欄・[MCSM]の行・前回のログ・優先度。"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
fs = Path(__file__).parent / "fake_server.py"
java = home / "java"
java.write_text(
    f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "21.0.5"\' 1>&2; exit 0; fi\nexec {sys.executable} {fs} normal\n'
)
java.chmod(0o755)
d = home / "servers" / "鯖5"
d.mkdir(parents=True)
(d / "server.jar").write_bytes(b"x")
(d / "eula.txt").write_text("eula=true")
(d / "server.properties").write_text("server-port=0\nmax-players=10\n")
(d / "logs").mkdir()
(d / "logs" / "latest.log").write_text("[10:00:00] [Server thread/INFO]: 前回の最後の行\n", encoding="utf-8")

import httpx  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import MainWindow  # noqa: E402

QSettings("MCSM", "MCSM").remove("console/resources_open")
app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)


def until(cond, t=15):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if cond():
            return True
    raise AssertionError("timeout")


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
r = httpx.post(f"{base}/servers", headers=H, json={"name": "鯖5", "dir": str(d), "java_path": str(java)})
assert r.status_code < 300, r.text
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.6)
w.open_server("鯖5")
pump(0.8)
dp = w.detail_page
sp, con = dp.side_players, dp.console

# ---- 停止中: latest.log から前回のログ、帯、「—」----
dp.tabs.setCurrentIndex(1)
until(lambda: any("前回の最後の行" in t for t, _ in w.logs_for("鯖5")))
until(lambda: w.system is not None)  # PC全体の値は止まっていても出る
pump(0.3)
until(lambda: con.prev_banner.text().startswith("■ 停止中 ・ 下は前回の起動のログです(停止: "))
assert not con.prev_banner.isVisible() and not sp.isVisible()  # 青い帯もプレイヤー欄も出さない
assert dp.st_cpu.value.text() == "—" and dp.st_cpu.sub.text().startswith("PC全体 ")
w.grab().save("/tmp/s5_stopped.png")

# ---- 起動: [MCSM] の行、帯が消える、サーバーの値が出る ----
w.action("鯖5", "start")
until(lambda: w.servers["鯖5"]["state"] == "RUNNING")
until(lambda: any(lv == "MCSM" and "Javaを起動しています" in t for t, lv in w.logs_for("鯖5")))
until(lambda: con.prev_banner.text() == "")
w.send_command("鯖5", "join Steve")
until(lambda: sp.list.count() == 1 and sp.list.item(0).text() == "Steve", 10)
until(lambda: dp.st_mem.value.text().endswith(" / 2 GB") and "MB" in dp.st_mem.value.text(), 10)
assert sp.title.text() == "プレイヤーリスト(1人)"
# MCSMの行は青で描かれている
doc = con.view.document()
blk = next(doc.findBlock(i) for i in range(doc.characterCount()) if "[MCSM] Javaを起動" in doc.findBlock(i).text())
fmt = blk.begin().fragment().charFormat()
assert fmt.foreground().color().name() == theme.MCSM_COLOR, fmt.foreground().color().name()
# ダッシュボードのカード
assert dp.st_cpu.sub.text().startswith("PC全体 ") and dp.st_mem.sub.text().startswith("PC全体 ")
assert " / " in dp.st_mem.value.text()
w.grab().save("/tmp/s5_running.png")
_ac, _sb = con.autoscroll.mapTo(w, con.autoscroll.rect().topRight()), con.send_btn.mapTo(w, con.send_btn.rect().topRight())
assert _ac.y() < _sb.y() and abs(_ac.x() - _sb.x()) < 8, (_ac, _sb)  # オートスクロールは送信ボタンの真上

# ---- オートスクロール: オフなら新しいログが来ても動かない ----
dp.tabs.setCurrentIndex(1)
pump(0.1)
bar = con.view.verticalScrollBar()
for i in range(60):
    w.send_command("鯖5", f"say line{i}")
until(lambda: bar.maximum() > 0, 10)
con.autoscroll.setChecked(False)
bar.setValue(0)
pump(0.1)
w.send_command("鯖5", "say 動かない")
pump(1.0)
assert bar.value() == 0
con.autoscroll.setChecked(True)
pump(0.1)
assert bar.value() == bar.maximum()

# ---- 停止: 終了の[MCSM]、前回のログの帯 ----
w.action("鯖5", "stop")
until(lambda: w.servers["鯖5"]["state"] == "STOPPED")
until(lambda: any("サーバーが停止しました" in t for t, lv in w.logs_for("鯖5") if lv == "MCSM"))
until(lambda: con.prev_banner.text() != "" and not con.prev_banner.isVisible())
until(lambda: dp.st_cpu.value.text() == "—")

# ---- 優先度: 高を選ぶと注意、保存される ----
st = dp.settings_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.schedule_tab))
until(lambda: st.l_prio.isEnabled() and st.data)
assert st.l_prio.currentData() == "normal" and st.l_prio_warn.isHidden()
st.l_prio.setCurrentIndex(st.l_prio.findData("high"))
pump(0.1)
assert not st.l_prio_warn.isHidden() and st._launch_timer.isActive()  # 少し待って自動で保存
st._group.button(2).click()
pump(0.2)
w.grab().save("/tmp/s5_priority.png")
until(lambda: w.servers["鯖5"].get("priority") == "high")
until(lambda: not st.has_unsaved())

w.quit_gui()  # 画面だけ閉じる(コアは最後に止める)
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
print("GUI STEP5 SMOKE OK")
