"""Web版(PC側)の画面試験: アプリ設定でオン → API & Remote の Web版タブ(アドレス・QR)→ 招待リンク →
ブラウザ側のアカウント作成 → PC の許可ダイアログ(役割・サーバー)→ アカウントの編集・端末を外す・削除 → オフ。
"""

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
fw = home / "fw"  # 偽の Windows ファイアウォール: Python を止めるルールがある(「アクセスを許可」で断った)
fw.mkdir()
(fw / "status.json").write_text('{"mine": [], "other": {"id": "{blk}", "name": "python", "action": "Block", "ports": "Any"}}')
os.environ["MCSM_FIREWALL_FAKE"] = str(fw)
for n in ("鯖A", "鯖B"):
    d = home / "servers" / n
    d.mkdir(parents=True)
    (d / "server.jar").write_bytes(b"x")

import httpx  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui import web_tab as wt  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_REMOTE, PAGE_SETTINGS, MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
warned: list[str] = []
QMessageBox.warning = staticmethod(lambda _p, t, m, *a, **k: (warned.append(m), print("WARN", t, m))[0] and None)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(cond, sec=20, what=""):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if cond():
            return
    raise SystemExit(f"timeout: {what}")


info = ensure_core()
H = {"Authorization": f"Bearer {info.token}"}
base = f"http://127.0.0.1:{info.port}/api/v1"
for n in ("鯖A", "鯖B"):
    httpx.post(f"{base}/servers", json={"name": n, "dir": str(home / "servers" / n)}, headers=H)
httpx.put(f"{base}/web/config", json={"enabled": True, "port": 18795}, headers=H)  # 前からオン
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
until(lambda: len(w.servers) == 2, what="servers")
# 起動しただけで「許可しますか?」→ はい
until(lambda: (fw / "scripts.log").exists(), what="firewall asked at startup")
assert (fw / "scripts.log").read_text().count("New-NetFirewallRule") == 1  # 1回だけ
(fw / "scripts.log").unlink()
httpx.put(f"{base}/web/config", json={"enabled": False}, headers=H)
w.got_web_config(httpx.get(f"{base}/web/config", headers=H).json())
until(lambda: not w.rail["remote"].isVisible(), what="off")

# ---- アプリ設定で Web版をオン → メニューが出て、Web版タブ ----
w.go_page(PAGE_SETTINGS)
sp = w.settings_page
sp.sw_web.setChecked(True)
until(lambda: w.rail["remote"].isVisible(), what="rail")
cfg = httpx.get(f"{base}/web/config", headers=H).json()
assert cfg["enabled"] and cfg["running"], cfg
w.go_page(PAGE_REMOTE)
rp = w.remote_page
until(lambda: rp.stack.currentIndex() == 1, what="web tab")
wt_ = rp.web_tab
until(lambda: wt_.enabled.isChecked() and wt_.invite_btn.isEnabled(), what="web tab loaded")
# オンにした直後に「許可しますか?」→ はい → 同じ LAN だけ許可+止めるルールを無効に
until(lambda: (fw / "scripts.log").exists(), what="firewall script")
log = (fw / "scripts.log").read_text()
pump(1.0)
log = (fw / "scripts.log").read_text()
assert log.count("New-NetFirewallRule") == 1, log  # 2回聞かない
assert "MCSM - Web版 (TCP)" in log and "-LocalPort 18795" in log and "-RemoteAddress LocalSubnet" in log, log
assert "Disable-NetFirewallRule -Name '{blk}'" in log and os.path.realpath(sys.executable) in log, log
assert wt_.fw_row.isVisible() and "止めるルール" in wt_.fw_row.desc.text()
pump(0.3)
w.grab().save("/tmp/w_tab.png")

# ---- 招待リンク → ブラウザ側で作る → PC で許可(オペレーター・鯖A)----
shown = []
orig_show = QDialog.show
QDialog.show = lambda self: (shown.append(self), orig_show(self))[1]
wt_.invite_btn.click()
until(lambda: shown, what="invite dialog")
pump(0.3)
shown[-1].grab().save("/tmp/w_invite.png")
url = [c for c in shown[-1].findChildren(wt.QLineEdit)][0].text()
tok = url.rsplit("/", 1)[1]
shown[-1].accept()
web = httpx.Client(
    base_url="http://127.0.0.1:18795",
    headers={"X-MCSM": "1", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1"},
)
r = web.post("/web/api/auth/signup", json={"invite": tok, "name": "isikazu", "password": "password123"})
assert r.status_code == 200, r.text
code = r.json()["code"]
dlgs = []
orig_open = wt.WebApproveDialog.open
wt.WebApproveDialog.open = lambda self: (dlgs.append(self), orig_open(self))[1]
until(lambda: dlgs, what="approve dialog")
d = dlgs[-1]
pump(0.3)
d.grab().save("/tmp/w_approve.png")
assert any(code[:3] in lb.text() for lb in d.findChildren(wt.QLabel))
d.rs.role_btn["operator"].setChecked(True)
d.rs.pick.setChecked(True)
d.rs.boxes["鯖A"].setChecked(True)
d.accept()
until(lambda: web.get("/web/api/auth/status").json()["state"] == "ok", what="approved")
names = [s["name"] for s in web.get("/web/api/v1/servers").json()]
assert names == ["鯖A"], names
until(lambda: wt_.acc_lay.count() == 1 and wt_.dev_box.count() == 1, what="accounts shown")
pump(0.3)
w.grab().save("/tmp/w_accounts.png")

# ---- 新しい端末 → 拒否 ----
web2 = httpx.Client(base_url="http://127.0.0.1:18795", headers={"X-MCSM": "1"})
r = web2.post("/web/api/auth/login", json={"name": "isikazu", "password": "password123"})
assert r.json()["state"] == "pending", r.text
until(lambda: len(dlgs) == 2, what="device dialog")
assert dlgs[-1].rs is None
dlgs[-1].reject()
until(lambda: web2.get("/web/api/auth/status").json()["state"] != "pending", what="denied")
assert web2.get("/web/api/v1/servers").status_code == 401

# ---- 編集(管理者に)----
acc = httpx.get(f"{base}/web/overview", headers=H).json()["accounts"][0]
QDialog.exec = lambda self: (self.findChild(wt.RoleServersBox).role_btn["admin"].setChecked(True), QDialog.DialogCode.Accepted)[1]
wt_._edit(acc)
until(lambda: len(web.get("/web/api/v1/servers").json()) == 2, what="admin sees all")
# ---- 端末を外す → 入れない ----
dev = httpx.get(f"{base}/web/overview", headers=H).json()["devices"][0]
wt_._remove_device(dev)
until(lambda: web.get("/web/api/auth/status").json()["state"] != "ok", what="device removed")
# ---- 削除 → オフ ----
wt_._delete(acc)
until(lambda: not httpx.get(f"{base}/web/overview", headers=H).json()["accounts"], what="deleted")
wt_.enabled.setChecked(False)
until(lambda: not w.rail["remote"].isVisible(), what="rail hidden")
until(lambda: not httpx.get(f"{base}/web/config", headers=H).json()["running"], 10, "web stopped")
w.close()
httpx.post(f"{base}/core/shutdown", headers=H)
print("OK")
