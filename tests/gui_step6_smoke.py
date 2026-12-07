"""ステップ⑥-1の画面の通し試験(オフスクリーン)。トレイ・閉じる動作・自動再起動の設定・二重起動。"""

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
d = home / "servers" / "鯖6"
d.mkdir(parents=True)
(d / "server.jar").write_bytes(b"x")
(d / "eula.txt").write_text("eula=true")
(d / "server.properties").write_text("server-port=0\n")

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon  # noqa: E402

QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)  # オフスクリーンでもトレイありとして試す
import httpx  # noqa: E402

from mcsm import app as A  # noqa: E402
from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import MainWindow  # noqa: E402

st = QSettings("MCSM", "MCSM")
for k in ("ui/close_to_tray", "ui/tray_hint_shown"):
    st.remove(k)
app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)
quits = []
QApplication.quit = staticmethod(lambda: quits.append(1))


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
r = httpx.post(f"{base}/servers", headers=H, json={"name": "鯖6", "dir": str(d), "java_path": sys.executable})
assert r.status_code < 300, r.text
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.6)
assert w.tray is not None and not app.quitOnLastWindowClosed()

# ---- 「×」でトレイにしまう → 開き直せる ----
w.close()
pump(0.2)
assert not w.isVisible() and not quits and st.value("ui/tray_hint_shown", type=bool)
w.show_window()
pump(0.2)
assert w.isVisible()
until(lambda: "鯖6" in w.servers)
assert w.tray_info.text() == "動いているサーバー: 0"

# ---- 二重起動: 2つ目は1つ目の窓を出して終わる ----
srv = A._listen_for_second(w)
w.hide()
pump(0.1)
assert A._already_open() is True
until(lambda: w.isVisible(), 5)

# ---- 起動設定: 自動再起動のチェック ----
w.open_server("鯖6")
pump(0.5)
dp = w.detail_page
s6 = dp.settings_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.schedule_tab))
until(lambda: bool(s6.data) and s6.l_auto.isEnabled())
assert s6.l_auto.isChecked()  # 最初からオン
s6.l_auto.setChecked(False)
pump(0.1)
until(lambda: httpx.get(f"{base}/servers/鯖6/settings", headers=H).json()["launch"]["auto_restart"] is False)  # 自動で保存
until(lambda: not s6.has_unsaved())
assert httpx.get(f"{base}/servers/鯖6/settings", headers=H).json()["launch"]["auto_restart"] is False

# ---- アプリ設定: トレイを無効にする → 「×」ですべて閉じる(未保存があれば確認) ----
w.go_page(2)
pump(0.2)
sp = w.settings_page
assert sp.sw_tray.isChecked()
sp.sw_tray.setChecked(False)
assert st.value("ui/close_to_tray", type=bool) is False
assert w.tray is None or not w.tray.isVisible()
assert not sp.sw_login.isEnabled()  # Windows以外では使えない
# 検索: 当てはまる行だけ、項目をまたいで出す
sp.search.setText("トレイ")
pump(0.1)
assert sp.sections[0].isVisible() and not sp.sections[2].isVisible()
sp.search.setText("zzzz")
pump(0.1)
assert sp.no_hit.isVisible()
sp.show_section(4)
pump(0.1)
assert sp.sections[4].isVisible() and not sp.sections[0].isVisible() and not sp.search.text()
w.grab().save("/tmp/s6_appsettings.png")
# 未保存の変更があるとき「キャンセル」なら閉じない
w.go_page(1)
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.schedule_tab))
pump(0.2)
s6._widgets["motd"][0].setText("閉じる前の変更")  # 起動設定は自動保存なので、ゲーム設定で未保存を作る
pump(0.1)
QMessageBox.exec = lambda self: setattr(self, "_c", [b for b in self.buttons() if b.text() == "キャンセル"][0]) or 0
QMessageBox.clickedButton = lambda self: getattr(self, "_c", None)
w.close()
pump(0.2)
assert w.isVisible() and not quits
asked = []


def _core_down() -> bool:
    try:
        httpx.get(f"{base}/servers", headers=H, timeout=1)
        return False
    except httpx.HTTPError:
        return True


def _pick(self):
    asked.append(self.text())
    want = ("保存しない", "サーバーを停止して終了")
    self._c = [b for b in self.buttons() if b.text() in want][0]
    return 0


QMessageBox.exec = _pick
w.close()
until(lambda: bool(quits), 30)
assert not w.isVisible()
# トレイを使わないときは、コアも終了する
until(lambda: _core_down(), 30)

srv.close()
st.remove("ui/close_to_tray")
st.remove("ui/tray_hint_shown")
print("GUI STEP6 SMOKE OK")
