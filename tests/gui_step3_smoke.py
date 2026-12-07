"""ステップ③の画面の通し試験(オフスクリーン)。"""
import os, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
fs = Path(__file__).parent / "fake_server.py"
java = home / "java"
java.write_text(f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "21.0.5"\' 1>&2; exit 0; fi\nexec {sys.executable} {fs} normal\n')
java.chmod(0o755)
d = home / "servers" / "テスト鯖"; d.mkdir(parents=True)
(d / "server.jar").write_bytes(b"x"); (d / "eula.txt").write_text("eula=true")
(d / "server.properties").write_text("#keep me\nserver-port=0\nmotd=hello\nmax-players=20\nfuture-option=abc\n")

from PySide6.QtWidgets import QApplication, QMessageBox, QInputDialog
from mcsm.ui import theme
from mcsm.ui.client import CoreClient, ensure_core
from mcsm.ui.main_window import MainWindow
import httpx

app = QApplication([]); app.setStyle("Fusion"); app.setStyleSheet(theme.QSS)
def until(cond, t=10):
    end = time.time() + t
    while time.time() < end:
        app.processEvents(); time.sleep(0.02)
        if cond(): return True
    raise AssertionError("timeout")
def pump(sec): 
    end=time.time()+sec
    while time.time()<end: app.processEvents(); time.sleep(0.02)

info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}; base = f"http://127.0.0.1:{info.port}/api/v1"
httpx.post(f"{base}/servers", headers=H, json={"name": "テスト鯖", "dir": str(d), "java_path": str(java)})
w = MainWindow(CoreClient(info)); w.resize(1280, 860); w.show(); pump(0.6)
w.open_server("テスト鯖"); pump(0.5)
dp = w.detail_page
assert [dp.tabs.tabText(i) for i in range(dp.tabs.count()) if dp.tabs.isTabVisible(i)] == ["ダッシュボード", "コンソール", "プレイヤー", "ワールド", "プラグイン", "バックアップ", "スケジュール", "設定"]

# ---- 設定タブ ----
st = dp.settings_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.schedule_tab))
until(lambda: "pvp" in st._widgets)
assert "future-option" in st._widgets  # 知らない項目も出る
st._widgets["pvp"][0].setChecked(False)
st._widgets["motd"][0].setText("日本語のMOTD")
assert st.save_btn.isEnabled() and st._changes() == {"pvp": "false", "motd": "日本語のMOTD"}, st._changes()  # 範囲外の port=0 を勝手に変えない
w.grab().save("/tmp/s3_settings.png")
st._save_game(); until(lambda: not st.save_btn.isEnabled())
text = (d / "server.properties").read_text()
assert text.startswith("#keep me") and "pvp=false" in text and "future-option=abc" in text and "\\u65e5" in text

# ---- 起動 → プレイヤー ----
w.action("テスト鯖", "start"); until(lambda: w.servers["テスト鯖"]["state"] == "RUNNING")
w.send_command("テスト鯖", "join Steve\njoin Alex")
pt = dp.players_tab
dp.tabs.setCurrentIndex(dp.tabs.indexOf(dp.players_tab))
until(lambda: pt.online.list.count() == 2)
assert pt._seg.button(0).text() == "Onlinelist (2)"
pump(2.5)
assert dp.st_players.value.text() == "2 / 20", dp.st_players.value.text()
pt._do("op", "Steve"); pump(1.0)
assert any("echo op Steve" in t for t, _ in w.logs_for("テスト鯖"))
w.grab().save("/tmp/s3_players.png")
# 稼働中は名前変更・削除ができない
until(lambda: not st.i_name.isEnabled())
assert not dp.act_delete.isEnabled() and not st.banner.isHidden()
w.action("テスト鯖", "stop"); until(lambda: w.servers["テスト鯖"]["state"] == "STOPPED")
until(lambda: pt.online.list.count() == 0)

# ---- 名前とフォルダの変更 ----
until(lambda: st.i_name.isEnabled())
st.i_name.setText("新しい鯖")
st._save_info()
until(lambda: w.current_server() == "新しい鯖", 10)
assert (home / "servers" / "新しい鯖" / "world").exists() or (home / "servers" / "新しい鯖").is_dir()
assert not d.exists() and w.tabbar.tabText(w.tabbar.currentIndex()) == "新しい鯖"
assert dp.name == "新しい鯖"

# ---- 削除(ごみ箱は使えない環境 → 完全削除の確認) ----
QInputDialog.getText = staticmethod(lambda *a, **k: ("新しい鯖", True))
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
w.delete_server("新しい鯖")
until(lambda: "新しい鯖" not in w.servers, 10)
assert not (home / "servers" / "新しい鯖").exists() and w.tabbar.count() == 0
w.grab().save("/tmp/s3_after_delete.png")
w.quit_gui(); pump(0.3)  # 画面だけ閉じる(コアは最後に止める)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
print("STEP3 GUI SMOKE OK")
