"""スケジュールタブ・バックアップの設定の画面試験。"""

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
os.environ["MCSM_BACKUPS_ROOT"] = str(home / "backups")
d = home / "servers" / "鯖S"
d.mkdir(parents=True)
(d / "server.jar").write_bytes(b"x")

import httpx  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_DETAIL, MainWindow  # noqa: E402
from mcsm.ui.widgets import Switch  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)
Y, N = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No
asked: list[str] = []
answer = {"warning": Y}
QMessageBox.question = staticmethod(lambda *a, **k: Y)


def _warn(_p, title, text, *a, **k):
    asked.append(f"{title}\n{text}")
    return answer["warning"]


QMessageBox.warning = staticmethod(_warn)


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


from PySide6.QtCore import QTime  # noqa: E402

from mcsm.ui.backups_tab import BackupSettingsDialog  # noqa: E402
from mcsm.ui.schedule_tab import ScheduleDialog  # noqa: E402

info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
httpx.post(f"{base}/servers", headers=H, json={"name": "鯖S", "dir": str(d), "java_path": sys.executable})
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.8)
w.open_server("鯖S")
w.go_page(PAGE_DETAIL)
pump(0.5)
dp = w.detail_page
st = dp.schedule_tab
dp.tabs.setCurrentWidget(st)
pump(0.3)
assert st.empty.isVisible() and not st.table.isVisible()

# ---- 追加: 再起動(通知5分・プレイヤーがいないとき) ----
plan = {}


def fill(self):
    k = plan["kind"]
    self.kind_btns[k].setChecked(True)
    self.time.setTime(QTime(*plan["time"]))
    self.days.set_days(plan["days"])
    if k == "command":
        self.cmd.setText(plan["command"])
    if k in ("stop", "restart"):
        self.notify.setCurrentIndex(self.notify.findData(plan["notify"]))
        self.only_empty.setChecked(plan["empty"])
    assert self.opt_panel.isVisibleTo(self) == (k in ("stop", "restart"))
    assert self.cmd.isVisibleTo(self) == (k == "command")
    plan["shot"] and self.grab().save(plan["shot"])
    return QDialog.DialogCode.Accepted


ScheduleDialog.exec = fill
plan.update(kind="restart", time=(5, 0), days=list(range(7)), notify=5, empty=True, shot="/tmp/sc_dialog_restart.png")
st.add_btn.click()
until(lambda: st.table.rowCount() == 1)
plan.update(kind="command", time=(19, 30), days=[5, 6], command="/say 週末イベント", shot="/tmp/sc_dialog_command.png")
st.add_btn.click()
until(lambda: st.table.rowCount() == 2)
plan.update(kind="start", time=(17, 0), days=[0, 1, 2, 3, 4], shot="")
st.add_btn.click()
until(lambda: st.table.rowCount() == 3)
rows = [[st.table.item(r, c).text() for c in range(1, 6)] for r in range(3)]
assert rows[0][:3] == ["再起動", "チャット通知: 5分前から ・ プレイヤーがいないときだけ", "毎日 05:00"], rows
assert rows[1][:3] == ["コマンド", "say 週末イベント", "土・日 19:30"], rows
assert rows[2][:3] == ["起動", "", "月〜金 17:00"] and rows[2][4] == "—", rows
w.grab().save("/tmp/sc_tab.png")

# 無効にする(スイッチ)
sw0 = st.table.cellWidget(0, 0).findChildren(Switch)[0]
sw0.setChecked(False)
until(lambda: st.table.item(0, 4).text() == "(無効)")

# 今すぐ実行(止まっているのでコマンドは送らない)
st._run_now(st.tasks[1])
until(lambda: st.tasks[1].get("last_run"))
assert st.table.item(1, 5).text().endswith("✕") and "動いていなかった" in st.table.item(1, 5).toolTip()

# 編集: コマンドの時間を変える
plan.update(kind="command", time=(20, 0), days=[6], command="say 日曜", shot="")
st._edit(st.tasks[1])
until(lambda: st.table.item(1, 3).text() == "日 20:00")

# 削除
st._delete(st.tasks[2])
until(lambda: st.table.rowCount() == 2)

# ---- バックアップの設定 ----
bt = dp.backups_tab
dp.tabs.setCurrentWidget(bt)
pump(0.3)
assert bt.b_settings.isVisible() and bt.b_settings.text() == "設定"
seen = {}


def bfill(self):
    assert not self.row_time.isVisibleTo(self)  # ○時間ごとのときは時間・曜日を出さない
    self.enabled.setChecked(True)
    self.freq.setCurrentIndex(self.freq.findData("daily:0"))
    assert self.row_time.isVisibleTo(self) and self.row_days.isVisibleTo(self)
    self.time.setTime(QTime(3, 30))
    self.days.set_days([0, 3])
    self.keep.setValue(4)
    seen["next"] = self.next_label.text()
    self.show()
    pump(0.3)
    self.grab().save("/tmp/sc_backup_settings.png")
    self.hide()
    return QDialog.DialogCode.Accepted


BackupSettingsDialog.exec = bfill
bt.b_settings.click()
until(lambda: httpx.get(f"{base}/servers/鯖S/backup-settings", headers=H).json()["enabled"])
b = httpx.get(f"{base}/servers/鯖S/backup-settings", headers=H).json()
assert b["mode"] == "daily" and b["time"] == "03:30" and b["days"] == [0, 3] and b["keep"] == 4 and b["next_run"]
assert seen["next"].startswith("次回:")
w.grab().save("/tmp/sc_backup_tab.png")

w.quit_gui()
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
print("GUI SCHEDULE SMOKE OK")
