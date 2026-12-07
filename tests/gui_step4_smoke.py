"""ステップ④の画面の通し試験(オフスクリーン)。ワールド・プラグイン・バックアップ・未保存の確認。"""

import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_BACKUPS_ROOT"] = str(home / "backups")
from test_step4 import FakeMarket  # noqa: E402

fm = FakeMarket()
os.environ["MCSM_MODRINTH_API"] = f"{fm.base}/modrinth"
os.environ["MCSM_HANGAR_API"] = f"{fm.base}/hangar"

fs = Path(__file__).parent / "fake_server.py"
java = home / "java"
java.write_text(
    f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "21.0.5"\' 1>&2; exit 0; fi\nexec {sys.executable} {fs} normal\n'
)
java.chmod(0o755)
d = home / "servers" / "鯖4"
(d / "world" / "region").mkdir(parents=True)
(d / "world" / "level.dat").write_bytes(b"L")
(d / "world" / "region" / "r.0.0.mca").write_bytes(b"R" * 5000)
(d / "server.jar").write_bytes(b"x")
(d / "eula.txt").write_text("eula=true")
(d / "server.properties").write_text("server-port=0\nlevel-name=world\nmotd=hi\n")
(d / ".manager").mkdir()
(d / ".manager" / "instance.json").write_text('{"type": "paper", "version": "1.21.4"}')
src_zip = home / "配布.zip"
with zipfile.ZipFile(src_zip, "w") as zf:
    zf.writestr("Map/level.dat", b"LV")
    zf.writestr("Map/region/r.0.0.mca", b"M")

import httpx  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import MainWindow  # noqa: E402

# ---- ダイアログは自動で答える ----
answers: dict[str, list] = {"text": [], "question": [], "warn": [], "save": [], "open": [], "dir": [], "exec_button": []}
QInputDialog.getText = staticmethod(lambda *a, **k: answers["text"].pop(0))
QMessageBox.question = staticmethod(lambda *a, **k: answers["question"].pop(0))
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(
    lambda *a, **k: answers["warn"].pop(0) if answers["warn"] else (print("WARN", a[1:3]) or QMessageBox.StandardButton.No)
)
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (answers["save"].pop(0), ""))
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (answers["open"].pop(0), ""))
_exec = QMessageBox.exec


def fake_exec(self):
    want = answers["exec_button"].pop(0)
    for b in self.buttons():
        if b.text() == want:
            self._clicked = b
            return 0
    raise AssertionError(f"button {want} not in {[b.text() for b in self.buttons()]}")


QMessageBox.exec = fake_exec
QMessageBox.clickedButton = lambda self: getattr(self, "_clicked", None)
Y = QMessageBox.StandardButton.Yes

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


def dialogs():
    from mcsm.ui.job_dialog import JobDialog

    return [x for x in app.topLevelWidgets() if isinstance(x, JobDialog) and x.isVisible()]


def finish_job():
    until(lambda: dialogs() and dialogs()[-1].finished_state)
    dlg = dialogs()[-1]
    st, msg = dlg.finished_state, dlg.msg.text()
    dlg.accept()
    pump(0.2)
    return st, msg


info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
r = httpx.post(f"{base}/servers", headers=H, json={"name": "鯖4", "dir": str(d), "java_path": str(java)})
assert r.status_code < 300, r.text
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.6)
w.open_server("鯖4")
pump(0.5)
dp = w.detail_page
assert all(dp.tabs.isTabEnabled(i) for i in range(dp.tabs.count()))

# ---- ワールド ----
wt = dp.worlds_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.worlds_tab))
until(lambda: wt.table.rowCount() == 1)
assert wt.table.item(0, 1).text() == "● 使用中" and "KB" in wt.table.item(0, 2).text()
answers["exec_button"].append("zipファイル")
answers["open"].append(str(src_zip))
answers["text"].append(("配布マップ", True))
answers["question"].append(Y)
wt._import()
st, msg = finish_job()
assert st == "done", msg
until(lambda: wt.table.rowCount() == 2)
assert "level-name=配布マップ" in (d / "server.properties").read_text(encoding="utf-8").replace(
    "\\u914d\\u5e03\\u30de\\u30c3\\u30d7", "配布マップ"
)
w.grab().save("/tmp/s4_worlds.png")
# 書き出し
wt.table.selectRow([wt.table.item(i, 0).text() for i in range(2)].index("world"))
out = home / "out" / "world.zip"
out.parent.mkdir()
answers["save"].append(str(out))
wt._export()
st, msg = finish_job()
assert st == "done", msg
assert "world/level.dat" in zipfile.ZipFile(out).namelist()
# 作り直し: 「いいえ」なら何もしない → 「はい」で実行
wt.table.selectRow([wt.table.item(i, 0).text() for i in range(2)].index("world"))
answers["warn"].append(QMessageBox.StandardButton.No)
wt._reset()
pump(0.3)
assert (d / "world").exists() and not dialogs()
answers["warn"].append(Y)
answers["text"].append(("", False))
wt._reset()
st, msg = finish_job()
assert st == "done", msg
assert not (d / "world").exists()

# ---- バックアップ ----
bt = dp.backups_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.backups_tab))
until(lambda: bt.table.rowCount() == 1)  # 作り直す前の自動バックアップ
assert bt.table.item(0, 1).text() and not bt.empty.isVisible()
answers["text"].append(("手動その1", True))
bt._create()
st, msg = finish_job()
assert st == "done", msg
until(lambda: bt.table.rowCount() == 2)
assert bt.table.item(0, 4).text() == "手動その1"
w.grab().save("/tmp/s4_backups.png")
# 作り直し前のバックアップから world を戻す
bt.table.selectRow(1)
answers["warn"].append(Y)
bt._restore()
st, msg = finish_job()
assert st == "done", msg
assert (d / "world" / "level.dat").read_bytes() == b"L"
until(lambda: bt.table.rowCount() == 3)  # 復元前
# メモ
bt.table.selectRow(0)
answers["text"].append(("メモ変更", True))
bt._edit_note()
until(lambda: bt.table.item(0, 4) and bt.table.item(0, 4).text() == "メモ変更")

# ---- プラグイン ----
pt = dp.plugins_tab
dp.tabs.setCurrentIndex(dp.plugins_index)
until(lambda: pt.items == [] and pt.inst_empty.isVisible())
assert pt.filter_kind.currentText() == "フィルター: すべて" and pt.sort_by.currentText() == "並び替え: 名前順"
pt.open_market()
pump(0.1)
assert pt.market.isVisible()
pt.query.setText("alpha")
pt._search(reset=True)
until(lambda: pt.res_list.count() == 1 and pt.results)
pt.res_list.setCurrentRow(0)
until(lambda: pt.d_install.isEnabled())
assert "2.0" in pt.d_ver.currentText() and "おすすめ" in pt.d_ver.currentText()
assert len(pt.dep_checks) >= 1 and pt.dep_checks[0][0].isChecked()  # 必須の前提はチェック済み
pump(0.3)
assert pt.dep_checks[0][0].isVisible()
pt.market.grab().save("/tmp/s4_market.png")
answers["question"].append(Y)
pt._install()
st, msg = finish_job()
assert st == "done", msg
until(lambda: len(pt.items) == 2)
assert {p["file"] for p in pt.items} == {"Alpha-2.0.jar", "LibCore.jar"}
# Hangar 検索
pt.source.setCurrentIndex(1)
pt.query.setText("")
pt._search(reset=True)
until(lambda: pt.results and pt.results[0]["source"] == "hangar")
pt.market.close()
pump(0.1)
# 入っているものの検索・フィルター・並び替え
pt.filter_q.setText("lib")
pump(0.05)
assert [p["file"] for p in pt.items] == ["LibCore.jar"]
pt.filter_q.clear()
pt.sort_by.setCurrentIndex(pt.sort_by.findData("file"))
pump(0.05)
assert [p["file"] for p in pt.items] == ["Alpha-2.0.jar", "LibCore.jar"]
# 無効化
sw = pt.cards["Alpha-2.0.jar"].switch
assert sw.isChecked() and sw.width() == 44  # 端が切れない大きさ
sw.click()  # カードのスイッチで無効にする
until(lambda: (d / "plugins" / "Alpha-2.0.jar.disabled").exists())
until(lambda: any(not p["enabled"] for p in pt.items))
pt.filter_kind.setCurrentIndex(pt.filter_kind.findData("off"))
pump(0.05)
assert [p["file"] for p in pt.items] == ["Alpha-2.0.jar.disabled"]
pt.filter_kind.setCurrentIndex(0)
pump(0.2)
_files = list(pt.cards)
assert _files == ["LibCore.jar", "Alpha-2.0.jar.disabled"], _files  # 上が有効、下が無効
assert dp.tabs.tabText(4) == "プラグイン"  # Paper はプラグイン
w.grab().save("/tmp/s4_plugins.png")

# ---- 設定の未保存 ----
stt = dp.settings_tab
dp.tabs.setCurrentIndex(dp.settings_index)
until(lambda: "motd" in stt._widgets)
stt.i_desc.setText("メモ")
stt.i_desc.editingFinished.emit()  # 入力を終えたら自動で保存(保存ボタンなし)
until(lambda: w.servers["鯖4"].get("description") == "メモ")
stt._widgets["motd"][0].setText("変更")
# キャンセル → 設定タブに残る
answers["exec_button"].append("キャンセル")
dp.tabs.setCurrentIndex(0)
pump(0.2)
assert dp.tabs.currentIndex() == dp.settings_index
# 保存する → 移れて、保存されている
answers["exec_button"].append("保存する")
dp.tabs.setCurrentIndex(0)
pump(1.0)
assert dp.tabs.currentIndex() == 0
until(lambda: "motd=変更" in (d / "server.properties").read_text(encoding="utf-8").replace("\\u5909\\u66f4", "変更"))
until(lambda: w.servers["鯖4"].get("description") == "メモ")
# 保存しない → 変更は消える
dp.tabs.setCurrentIndex(dp.settings_index)
pump(0.3)
stt._widgets["motd"][0].setText("捨てる")
answers["exec_button"].append("保存しない")
w.go_page(0)
pump(0.8)
assert w.stack.currentIndex() == 0
assert "捨てる" not in (d / "server.properties").read_text(encoding="utf-8")
w.go_page(1)
pump(0.5)
until(lambda: stt._widgets["motd"][0].text() == "変更")
assert not stt.has_unsaved()
assert not answers["exec_button"] and not answers["text"] and not answers["question"] and not answers["warn"], answers

w.quit_gui()  # 画面だけ閉じる(コアは最後に止める)
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
fm.close()
print("GUI STEP4 SMOKE OK")
