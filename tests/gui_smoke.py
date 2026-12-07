"""GUI(オフスクリーン)のスモークテスト。コアを別プロセスで起動して通しで操作する。"""
import os, sys, tempfile, time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home)
fake = Path(__file__).parent / "fake_server.py"
java = home / "java"
java.write_text(f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then exit 0; fi\nexec {sys.executable} {fake} normal\n')
java.chmod(0o755)
dirs = {}
for n, port in (("サバイバル鯖", 0), ("クリエ鯖", 25566), ("テスト鯖", 25567)):
    d = home / n; d.mkdir()
    (d / "server.jar").write_bytes(b"x"); (d / "eula.txt").write_text("eula=true")
    (d / "server.properties").write_text(f"server-port={port}\n")
    dirs[n] = d

from PySide6.QtWidgets import QApplication
from mcsm.ui import theme
from mcsm.ui.client import CoreClient, ensure_core
from mcsm.ui.main_window import MainWindow, PAGE_DETAIL, PAGE_LIST

app = QApplication([])
app.setStyle("Fusion"); app.setStyleSheet(theme.QSS)
def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents(); time.sleep(0.02)

info = ensure_core()
w = MainWindow(CoreClient(info)); w.resize(1280, 800); w.show(); pump(0.5)
import httpx
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
for n, d in dirs.items():
    assert httpx.post(f"{base}/servers", headers=H, json={"name": n, "dir": str(d), "java_path": str(java)}).status_code == 200
pump(1.0)
assert w.stack.currentIndex() == PAGE_DETAIL and w.detail_page.ph_box.isVisible()  # 最初はダッシュボード(何も開いていない)
w.grab().save("/tmp/ui_home.png")
w.go_page(PAGE_LIST); pump(0.2)
assert w.list_page.table.rowCount() == 3
w.grab().save("/tmp/ui_list.png")

w.open_server("サバイバル鯖"); pump(0.5)
assert w.stack.currentIndex() == PAGE_DETAIL and w.tabbar.count() == 1
dp = w.detail_page
assert dp.run_btn.isEnabled() and "起動" in dp.run_btn.text()
w.action("サバイバル鯖", "start"); pump(2.5)
assert w.servers["サバイバル鯖"]["state"] == "RUNNING", w.servers["サバイバル鯖"]
assert dp.run_btn.isEnabled() and "停止" in dp.run_btn.text() and dp.console.cmd.isEnabled()
w.open_server("クリエ鯖"); w.open_server("サバイバル鯖"); pump(0.5)
assert w.tabbar.count() == 2
pump(2.5)  # 統計の更新
w.grab().save("/tmp/ui_detail.png")
dp.tabs.setCurrentIndex(1); pump(0.2)
dp.console.cmd.setText("say こんにちは"); dp.console._send(); pump(1.0)
assert "echo say こんにちは" in dp.console.view.toPlainText()
# 絞り込み: 警告だけにすると INFO は消える
dp.console._on_level("WARN"); pump(0.1)
assert "echo" not in dp.console.view.toPlainText()
dp.console._on_level("ALL"); dp.console.search.setText("こんにちは"); pump(0.1)
assert dp.console.view.toPlainText().strip().endswith("echo say こんにちは")
dp.console.search.setText(""); pump(0.1)
w.grab().save("/tmp/ui_console.png")
# タブを閉じてもサーバーは止まらない
w._close_tab(w._tab_index("サバイバル鯖")); pump(0.5)
assert httpx.get(f"{base}/servers/サバイバル鯖", headers=H).json()["state"] == "RUNNING"
w.quit_gui(); pump(0.3)  # 画面だけ閉じる(コアは最後に止める)
assert httpx.get(f"{base}/servers/サバイバル鯖", headers=H).json()["state"] == "RUNNING"
print("GUIを閉じてもサーバーは稼働中 OK")
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=130)
print("GUI smoke OK")
