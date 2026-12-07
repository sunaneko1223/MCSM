"""UI刷新(設計書 19章)の画面試験。サイドバー・メニューバー・起動停止ボタン・プレイヤー・ワールド・設定のスクロール。"""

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
fs = Path(__file__).parent / "fake_server.py"
java = home / "java"
java.write_text(
    f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "21.0.5"\' 1>&2; exit 0; fi\nexec {sys.executable} {fs} normal\n'
)
java.chmod(0o755)
d = home / "servers" / "鯖U"
(d / "world" / "region").mkdir(parents=True)
(d / "world" / "level.dat").write_bytes(b"L")
(d / "old" / "region").mkdir(parents=True)
(d / "old" / "level.dat").write_bytes(b"O")
(d / "server.jar").write_bytes(b"x")
(d / "eula.txt").write_text("eula=true")
(d / "server.properties").write_text("server-port=0\nlevel-name=world\n")

import httpx  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_DETAIL, PAGE_LIST, PAGE_SETTINGS, MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)
answers = {"text": [], "question": []}
QInputDialog.getText = staticmethod(lambda *a, **k: answers["text"].pop(0))
QMessageBox.question = staticmethod(lambda *a, **k: answers["question"].pop(0))
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)  # ごみ箱がない環境: 完全に削除してよい
Y = QMessageBox.StandardButton.Yes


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
# サーバーがないとき: ダッシュボードに案内
w = MainWindow(CoreClient(info))
w.resize(1280, 820)
w.show()
pump(0.8)
dp = w.detail_page
assert w.stack.currentIndex() == PAGE_DETAIL and dp.ph_box.isVisible()
assert "サーバーがありません" in dp.placeholder.text() and not dp.run_btn.isVisible()
assert [b.text() for b in (w.rail["detail"], w.rail["list"], w.rail["settings"])] == ["ダッシュボード", "サーバー一覧", "アプリ設定"]
assert [a.text() for a in w.menubar.actions()] == ["ファイル", "サーバー", "ヘルプ"]
w.grab().save("/tmp/u2_empty.png")
w.quit_gui()  # 画面だけ閉じる(コアは最後に止める)
pump(0.2)

r = httpx.post(f"{base}/servers", headers=H, json={"name": "鯖U", "dir": str(d), "java_path": str(java)})
assert r.status_code < 300, r.text
# サーバーがあるとき: 起動直後に最初のサーバーが開く
w = MainWindow(CoreClient(info))
w.resize(1600, 1000)
w.show()
pump(0.8)
dp = w.detail_page
until(lambda: w.current_server() == "鯖U")
assert dp.body.isVisible() and dp.run_btn.text() == "▶ 起動"
w.rail["list"].click()
pump(0.1)
assert w.stack.currentIndex() == PAGE_LIST
w.rail["settings"].click()
pump(0.1)
assert w.stack.currentIndex() == PAGE_SETTINGS
w.rail["detail"].click()
pump(0.1)

# ---- メニュー「サーバー」の有効/無効 ----
w._update_server_menu()
assert w.menu_actions["start"].isEnabled() and not w.menu_actions["stop"].isEnabled() and w.menu_actions["delete"].isEnabled()

# ---- ワールド: 新規作成・削除 ----
wt = dp.worlds_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.worlds_tab))
until(lambda: wt.table.rowCount() == 2)
names = [wt.table.item(i, 0).text() for i in range(2)]
wt.table.selectRow(names.index("world"))
assert not wt.b_delete.isEnabled()  # 使用中は消せない
wt.table.selectRow(names.index("old"))
assert wt.b_delete.isEnabled() and wt.b_new.isEnabled()
w.grab().save("/tmp/u2_worlds.png")
wt._delete()  # 確認は warning(この試験では「はい」)
until(lambda: not (d / "old").exists() or wt.table.rowCount() == 1)
answers["text"] += [("world2", True), ("12345", True)]
wt._new()
until(lambda: "level-name=world2" in (d / "server.properties").read_text())
assert "level-seed=12345" in (d / "server.properties").read_text()

# ---- 起動ボタンの切り替え ----
dp.run_btn.click()
until(lambda: w.servers["鯖U"]["state"] == "RUNNING")
until(lambda: dp.run_btn.text() == "■ 停止")
assert not wt.b_new.isEnabled()
w._update_server_menu()
assert w.menu_actions["stop"].isEnabled() and not w.menu_actions["delete"].isEnabled()
dp.tabs.setCurrentIndex(0)
pump(2.5)
w.grab().save("/tmp/u2_dash.png")
assert dp.head.isVisible() and dp.head_name.text() == dp.name and not dp.head_icon.pixmap().isNull()
assert [dp.mon_group.button(i).text() for i in range(3)] == ["メモリ", "CPU", "プレイヤー"]
assert w.tabbar.count() >= 1 and all(t.isVisible() for t in w.tabbar._tabs)

# ---- プレイヤー: 切り替えと入力欄 ----
pt = dp.players_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.players_tab))
pump(0.2)
assert pt.stack.currentIndex() == 0 and not pt.add_btn.isEnabled()  # Onlineでは追加しない
pt._seg.button(1).click()
pump(0.05)
assert pt.add_btn.isEnabled() and pt.add_btn.text() == "追加"
pt.add_input.setText("Steve")
pt._add_from_input()
until(lambda: any("op Steve" in t for t, _ in w.logs_for("鯖U")), 10)  # 稼働中はコマンドとして送る
assert pt.add_input.text() == ""
pt._seg.button(3).click()
pump(0.05)
assert pt.add_btn.isEnabled() and pt.stack.currentIndex() == 3
w.grab().save("/tmp/u2_players.png")

# ---- 停止 ----
dp.run_btn.click()
until(lambda: w.servers["鯖U"]["state"] == "STOPPED")
until(lambda: dp.run_btn.text() == "▶ 起動")

# ---- 設定: 別のサーバーを開いたら先頭から ----
st = dp.settings_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.schedule_tab))
until(lambda: "motd" in st._widgets)
pump(0.2)
bar = st.scroll.verticalScrollBar()
bar.setValue(bar.maximum())
pump(0.05)
st._filled_for = None  # 「別のサーバーを開いた」のと同じ状態にする
st.reload()
until(lambda: bar.value() == 0, 5)

# ---- バックアップ: 空のときの説明は上に寄る ----
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.backups_tab))
bt = dp.backups_tab
until(lambda: bt.empty.isVisible(), 10)
pump(0.2)
assert bt.empty.mapTo(bt, bt.empty.rect().topLeft()).y() < 120, bt.empty.mapTo(bt, bt.empty.rect().topLeft()).y()
w.grab().save("/tmp/u2_backups_empty.png")

# ---- サーバー一覧: 削除ボタン・フォルダを消したら「フォルダなし」 ----
import shutil  # noqa: E402

from PySide6.QtWidgets import QMessageBox, QPushButton  # noqa: E402

d2 = home / "servers" / "消える鯖"
d2.mkdir(parents=True)
(d2 / "server.jar").write_bytes(b"x")
httpx.post(f"{base}/servers", headers=H, json={"name": "消える鯖", "dir": str(d2), "java_path": str(java)})
w.go_page(PAGE_LIST)
lp = w.list_page
lp._set_view(1)
until(lambda: "消える鯖" in w.servers, 10)
pump(0.2)
dels = [lp.table.cellWidget(r, 5).findChildren(QPushButton)[-1] for r in range(lp.table.rowCount())]
assert len(dels) == 2 and all(b.text() == "削除" and b.isEnabled() for b in dels)
shutil.rmtree(d2)
until(lambda: w.servers["消える鯖"].get("missing"), 10)  # 一覧を見ている間に自動で反映
pump(0.2)
assert "start" not in w.servers["消える鯖"]["allowed_actions"]
w.grab().save("/tmp/u2_list_missing.png")
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
w.delete_from_list("消える鯖")
until(lambda: "消える鯖" not in w.servers, 10)
lp._set_view(0)
pump(0.3)
assert len([b for b in lp.grid_area.widget().findChildren(QPushButton) if b.text() == "削除" and b.isVisibleTo(lp)]) == 1
w.grab().save("/tmp/u2_grid.png")

w.quit_gui()  # 画面だけ閉じる(コアは最後に止める)
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
print("GUI UI2 SMOKE OK")
