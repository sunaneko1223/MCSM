"""ステップ⑥-2の画面の通し試験(オフスクリーン)。ホイール・検索・目次・初期値に戻す・変更の強調・もう一度・所要時間。"""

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
d = home / "servers" / "鯖62"
(d / "world").mkdir(parents=True)
(d / "world" / "level.dat").write_bytes(b"L")
(d / "server.jar").write_bytes(b"x")
(d / "eula.txt").write_text("eula=true")
(d / "server.properties").write_text("server-port=0\nmax-players=30\ndifficulty=easy\npvp=true\nlevel-name=world\n")

import httpx  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QInputDialog, QSpinBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.job_dialog import JobDialog  # noqa: E402
from mcsm.ui.main_window import MainWindow  # noqa: E402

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


def wheel(w, dy=-120):
    ev = QWheelEvent(
        QPointF(5, 5),
        QPointF(w.mapToGlobal(QPoint(5, 5))),
        QPoint(0, 0),
        QPoint(0, dy),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(w, ev)
    pump(0.05)


def dialogs():
    return [x for x in app.topLevelWidgets() if isinstance(x, JobDialog) and x.isVisible()]


info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
r = httpx.post(f"{base}/servers", headers=H, json={"name": "鯖62", "dir": str(d), "java_path": sys.executable})
assert r.status_code < 300, r.text
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.6)
w.open_server("鯖62")
pump(0.5)
dp = w.detail_page
st = dp.settings_tab
dp.tabs.setCurrentIndex(dp.settings_index)
until(lambda: "max-players" in st._widgets)
pump(0.3)

# ---- ホイール: 値は変わらず、画面がスクロールする ----
sp = st._widgets["max-players"][0]
cb = st._widgets["difficulty"][0]
assert isinstance(sp, QSpinBox) and isinstance(cb, QComboBox)
bar = st.scroll.verticalScrollBar()
bar.setValue(0)
pump(0.1)
v0, i0 = sp.value(), cb.currentIndex()
sp.setFocus()
pump(0.05)
wheel(sp)
wheel(cb)
wheel(sp, 120)
wheel(sp)
wheel(sp)
assert sp.value() == v0 and cb.currentIndex() == i0, (sp.value(), cb.currentIndex())
assert bar.value() > 0, "ホイールで画面がスクロールしていない"
assert not st.has_unsaved()

# ---- 初期値に戻す・変更の強調 ----
rm = st._rows["max-players"]
assert rm["reset"].isVisibleTo(st) and "初期値: 20" in rm["reset"].toolTip()  # 30 は初期値(20)と違う
assert not st._rows["pvp"]["reset"].isVisibleTo(st)  # pvp=true は初期値どおり
assert not rm["badge"].isVisibleTo(st)
rm["reset"].click()
pump(0.05)
assert sp.value() == 20 and rm["badge"].isVisibleTo(st) and "border-left:3px solid" in rm["row"].styleSheet()
assert not rm["reset"].isVisibleTo(st)
assert st.game_status.text() == "1件の変更があります"
st._rows["difficulty"]["reset"].click()
pump(0.05)
assert cb.currentData() == "easy" or cb.currentData() == "easy"  # difficulty の初期値は easy
st.scroll.ensureWidgetVisible(rm["row"])
pump(0.1)
w.grab().save("/tmp/s62_changed.png")
st._save_game()
until(lambda: not st.has_unsaved())
pump(0.3)
assert "max-players=20" in (d / "server.properties").read_text()
assert not st._rows["max-players"]["badge"].isVisibleTo(st)

# ---- 検索・目次 ----
st.search.setText("pvp")
pump(0.05)
vis = [k for k, r in st._rows.items() if r["row"].isVisibleTo(st)]
assert vis == ["pvp"], vis
assert not st.no_hit.isVisibleTo(st)
st.search.setText("最大人数")
pump(0.05)
assert [k for k, r in st._rows.items() if r["row"].isVisibleTo(st)] == ["max-players"]
st.search.setText("ぜったいにない")
pump(0.05)
assert st.no_hit.isVisibleTo(st) and not any(c.isVisibleTo(st) for c in st._cards.values())
st.search.clear()
pump(0.1)
assert all(c.isVisibleTo(st) for c in st._cards.values())
assert st.toc.count() == 0 and list(st._cards) == ["基本", "ワールド", "参加と安全", "ネットワーク", "その他"]
assert [st._group.button(i).text() for i in range(4)] == ["ゲーム", "サーバー情報", "起動", "ポート"]
assert st._rows["server-port"]["group"] == "ネットワーク"
until(lambda: st._ports.get("ports"))
assert (st._ports["ports"][0]["port"], st._ports["ports"][0]["proto"]) == (
    int(st._value_of(st._widgets["server-port"][0])),
    "TCP",
)  # ポート開放の一覧
st.search.setText("難易度")
pump(0.1)
w.grab().save("/tmp/s62_search.png")
st.search.clear()

# ---- もう一度(失敗したときだけ) ----
wt = dp.worlds_tab
dp.tabs.setCurrentIndex(3)
until(lambda: wt.table.rowCount() == 1)
wt.table.selectRow(0)
bad = home / "ないフォルダ" / "x" / "world.zip"
(home / "ないフォルダ").write_text("ファイルなのでフォルダを作れない")
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(bad), ""))
wt._export()
until(lambda: dialogs() and dialogs()[-1].finished_state)
dlg = dialogs()[-1]
assert dlg.finished_state == "error" and dlg.retry_btn.isVisibleTo(dlg), dlg.msg.text()
w.grab().save("/tmp/s62_retry_main.png")
dlg.grab().save("/tmp/s62_retry.png")
(home / "ないフォルダ").unlink()
dlg.retry_btn.click()
until(lambda: dialogs() and dialogs()[-1] is not dlg and dialogs()[-1].finished_state)
assert dialogs()[-1].finished_state == "done" and not dialogs()[-1].retry_btn.isVisibleTo(dialogs()[-1])
assert bad.exists()
dialogs()[-1].accept()
pump(0.1)

# ---- バックアップの所要時間 ----
bt = dp.backups_tab
dp.tabs.setCurrentIndex(5)
QInputDialog.getText = staticmethod(lambda *a, **k: ("", True))
bt._create()
until(lambda: dialogs() and dialogs()[-1].finished_state == "done")
dialogs()[-1].accept()
until(lambda: bt.table.rowCount() == 1)
assert bt.table.horizontalHeaderItem(3).text() == "かかった時間"
assert bt.table.item(0, 3).text().endswith("秒") or bt.table.item(0, 3).text() == "1秒未満", bt.table.item(0, 3).text()

w.quit_gui()  # 画面だけ閉じる(コアは最後に止める)
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
print("GUI STEP6-2 SMOKE OK")
