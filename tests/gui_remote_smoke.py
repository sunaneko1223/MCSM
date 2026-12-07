"""API & Remote(AI連携・ローカルMCP)の画面試験。"""

import os
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_BACKUPS_ROOT"] = str(home / "backups")
os.environ["MCSM_FAKE_HOME"] = str(home / "user")  # AIアプリの設定ファイルの置き場所
d = home / "servers" / "鯖R"
d.mkdir(parents=True)
(d / "server.jar").write_bytes(b"x")

import httpx  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from mcsm import mcp_clients as mc  # noqa: E402
from mcsm.mcp_server import Core, Server  # noqa: E402
from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_REMOTE, MainWindow  # noqa: E402
from mcsm.ui.remote_page import AddClientDialog  # noqa: E402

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


info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
httpx.post(f"{base}/servers", headers=H, json={"name": "鯖R", "dir": str(d), "java_path": sys.executable})
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.8)

# ---- 最初は無効: 左のメニューに出ない ----
assert not w.rail["remote"].isVisible()
sp = w.settings_page
sp.show_section(2)
w.go_page(2)
pump(0.3)
assert not sp.sw_ai.isChecked()
sp.sw_ai.setChecked(True)  # アプリ設定で有効にする
until(lambda: w.rail["remote"].isVisible())
assert httpx.get(f"{base}/ai/config", headers=H).json()["enabled"] is True
w.grab().save("/tmp/r_settings.png")

# ---- 専用ページ: AI連携 ----
w.go_page(PAGE_REMOTE)
rp = w.remote_page
until(lambda: rp.perm_sw["read"].isChecked())
assert [k for k, s in rp.perm_sw.items() if s.isChecked()] == ["read", "power", "command", "backup"]
assert all(rp.cards[c.key].button.text() == "追加" for c in mc.CLIENTS)
assert rp.tab_btns[1].isEnabled() and not rp.tab_btns[2].isEnabled() and rp.tab_btns[4].isEnabled()
w.grab().save("/tmp/r_page_empty.png")

# + AIアプリを追加 → Codex を選んで追加
AddClientDialog.exec = lambda self: (self.group.buttons()[2].setChecked(True), QDialog.DialogCode.Accepted)[1]
rp.add_btn.click()
pump(0.2)
cfg = tomllib.loads(mc.codex_path().read_text(encoding="utf-8"))
assert cfg["mcp_servers"]["mcsm"]["args"][-1] == "codex"
assert rp.cards["codex"].button.text() == "外す"
shown = []
QMessageBox.exec = lambda self: shown.append(self.text()) or 0  # 入れ方の案内
rp.cards["claude-desktop"].button.click()  # カードの「追加」からも
pump(0.2)
assert mc.is_added("claude-desktop")
assert shown and "Install Extension" in shown[-1] and (home / "app" / "MCSM.mcpb").is_file()
rp.cards["claude-desktop"].ext_button.click()  # 拡張機能ファイルだけ作り直す
pump(0.2)
assert len(shown) == 2
w.grab().save("/tmp/r_page.png")
rp.cards["codex"].button.click()  # 外す(はい)
pump(0.2)
assert not mc.is_added("codex") and rp.cards["codex"].button.text() == "追加"

# 権限: 「消す操作」をオン
rp.perm_sw["danger"].setChecked(True)
until(lambda: httpx.get(f"{base}/ai/config", headers=H).json()["perms"]["danger"] is True)

# ---- AIが操作 → 記録に出る / 消す操作は画面で確認 ----
ai = Server("claude-desktop", core=Core())
ai.core.info = info
res = ai.call_tool("list_servers", {})
assert not res["isError"], res
result: dict = {}


def run_delete():
    result["r"] = ai.call_tool("delete_server", {"server": "鯖R"})


answer["warning"] = N  # 1回目は「いいえ」
th = threading.Thread(target=run_delete)
th.start()
until(lambda: "r" in result, 20)
th.join()
assert result["r"]["isError"] and "いいえ" in result["r"]["content"][0]["text"], result
assert any("AIの操作の確認" in a and "鯖R" in a for a in asked)
assert "鯖R" in w.servers

# 記録タブ
rp.tab_btns[4].click()
until(lambda: rp.log_table.rowCount() >= 2)
rows = [[rp.log_table.item(r, c).text() for c in range(6)] for r in range(rp.log_table.rowCount())]
assert rows[0][1] == "Claude Desktop" and rows[0][2] == "サーバー削除" and rows[0][3] == "鯖R" and rows[0][5] != "成功", rows
assert rows[1][2] == "サーバー一覧を見る" and rows[1][5] == "成功"
n = rp.log_table.rowCount()
ai.call_tool("get_server_status", {"server": "鯖R"})
until(lambda: rp.log_table.rowCount() == n + 1)  # 開いたまま、新しい記録が上に増える
assert rp.log_table.item(0, 2).text() == "状態を見る"
w.grab().save("/tmp/r_log.png")

# ---- 無効にすると、メニューから消えて設定画面に戻る ----
sp.sw_ai.setChecked(False)
until(lambda: not w.rail["remote"].isVisible())
assert w.stack.currentIndex() == 2
res = ai.call_tool("list_servers", {})
assert res["isError"] and "オフ" in res["content"][0]["text"]

w.quit_gui()
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True}, timeout=60)
print("GUI REMOTE SMOKE OK")
