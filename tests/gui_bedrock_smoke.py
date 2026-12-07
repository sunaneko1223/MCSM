"""統合版の画面の通しテスト(偽の配布元・偽の統合版公式サーバー)。

作成ウィザード(Bedrock・番号入力・PocketMine の PHP・Java がないときの作成)→ 起動 → 詳細画面(設定・プレイヤー・プラグイン)。
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from tests.test_bedrock import BFake, PFake, _mcaddon

fake = BFake()
pfake = PFake()
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_BACKUPS_ROOT"] = str(home / "backups")
os.environ["MCSM_BDS_LINKS"] = f"{fake.base}/links"
os.environ["MCSM_BDS_BIN"] = f"{fake.base}/bds"
os.environ["MCSM_GITHUB_API"] = f"{fake.base}/gh"
os.environ["MCSM_POGGIT_TREE"] = f"{pfake.base}/tree"
os.environ["MCSM_POGGIT_RAW"] = f"{pfake.base}/raw"
# Java が見つからない状態(java の入っていない PATH)
bindir = home / "bin"
bindir.mkdir(parents=True)
for tool in ("sh", "env"):
    t = shutil.which(tool)
    if t:
        os.symlink(t, bindir / tool)
os.environ["PATH"] = str(bindir)
os.environ.pop("JAVA_HOME", None)

import httpx  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog  # noqa: E402

import mcsm.ui.create_wizard as cw  # noqa: E402
from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_DETAIL, MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(cond, sec=30, what=""):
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
w = MainWindow(CoreClient(info))
w.resize(1280, 860)
w.show()
pump(0.5)


def open_wizard(server_type):
    w.open_create()
    pump(0.3)
    wz = w.wizard
    wz._choose_mode("advanced")
    wz.ed_group.button(1).click()
    pump(0.1)
    next(b for b in wz.type_group.buttons() if b.key == server_type).setChecked(True)
    wz._next()
    return wz


# ---- 1. Bedrock(公式): 番号で古いバージョンを指定して作る ----
wz = open_wizard("bds")
wz.s_name.setText("統合版")
wz._next()
until(lambda: wz.l_ver.count() > 1 and wz.l_ver.itemData(0) is not None, what="BDS versions")
assert wz.l_ver.currentData() == "1.26.66.1" and wz.l_ver.itemData(wz.l_ver.count() - 1) == cw.CUSTOM_VERSION
assert wz.l_port.value() == 19132 and wz.l_port6.value() == 19133
assert not wz.launch_form.isRowVisible(wz.l_mem) and wz.launch_form.isRowVisible(wz.l_port6)
assert wz.l_snap.text() == "プレビュー版も表示" and not wz.java_box.isVisible()
QInputDialog.getText = staticmethod(lambda *a, **k: ("1.21.50.07", True))
wz.l_ver.setCurrentIndex(wz.l_ver.count() - 1)
pump(0.1)
assert wz.version == "1.21.50.07", wz.version
wz._next()
pump(0.3)
assert wz.eula_card.isVisible() and "プライバシーポリシー" in wz.eula_title.text() and not wz.java_card.isVisible()
assert not wz.next_btn.isEnabled()
wz.eula.setChecked(True)
assert wz.next_btn.isEnabled()
wz.grab().save("/tmp/be_confirm.png")
wz._next()
until(lambda: "統合版" in w.servers, 30, "BDS created")
s = w.servers["統合版"]
assert s["kind"]["runtime"] == "native" and s["port"] == 19132 and s["info"]["version"] == "1.21.50.07"
wz.close()
pump(0.2)
print("Bedrock 作成 OK")

# ---- 2. 起動・停止(偽の bedrock_server)----
r = httpx.post(f"{base}/servers/統合版/start", headers=H)
assert r.status_code == 200, r.text
until(lambda: w.servers["統合版"]["state"] == "RUNNING", 20, "BDS running")
httpx.post(f"{base}/servers/統合版/command", headers=H, json={"text": "join"})
until(lambda: w.servers["統合版"]["online"] == ["Steve BE"], 10, "BDS join")
w.open_server("統合版")
w.go_page(PAGE_DETAIL)
pump(0.6)
dp = w.detail_page
assert not dp.tabs.isTabVisible(dp.plugins_index)
dp.tabs.setCurrentIndex(dp.settings_index)
until(lambda: dp.settings_tab.data.get("schema") == "bds", 10, "settings")
keys = {i["key"] for i in dp.settings_tab.data["items"]}
assert {"server-name", "allow-list", "server-portv6"} <= keys
dp.tabs.setCurrentWidget(dp.players_tab)
until(lambda: dp.players_tab.style == "bds", 10, "players")
pt = dp.players_tab
assert pt._seg.button(2).text() == "Allowlist" and not pt._seg.button(3).isVisible()
w.grab().save("/tmp/be_players.png")
# ---- Addon タブ(リソースパック・ビヘイビアーパック)----
assert dp.tabs.isTabVisible(dp.addon_index) and dp.tabs.tabText(dp.addon_index) == "Addon"
dp.tabs.setCurrentIndex(dp.addon_index)
at = dp.addon_tab
until(lambda: "resource" in at.packs, 10, "packs")
assert at.add_btn.text() == "+リソースパックを追加" and at.seg_btns["resource"].isChecked() and at.req_row.isVisible()
at.add_path(str(_mcaddon(home)))
until(lambda: len(at.items_all) == 1 and at.items_all[0]["enabled"], 10, "pack added")
assert at.cards and "Fancy Furniture" in [p["name"] for p in at.items_all]
at.set_pack_kind("behavior")
assert at.items_all[0]["warn"] and at.notice.isVisible()
assert at.add_btn.text() == "+ビヘイビアーパックを追加" and not at.req_row.isVisible()
at.set_pack_kind("resource")
at.required.setChecked(True)
until(
    lambda: "texturepack-required=true" in (home / "servers" / "統合版" / "server.properties").read_text(encoding="utf-8"), 10, "required"
)
at.set_pack_kind("resource")
at._set_enabled(at.items_all[0]["file"], False)
until(lambda: at.items_all and not at.items_all[0]["enabled"], 10, "pack disabled")
pump(0.3)
w.grab().save("/tmp/be_addon.png")
print("Addon タブ OK")
httpx.post(f"{base}/servers/統合版/stop", headers=H)
until(lambda: w.servers["統合版"]["state"] == "STOPPED", 20, "BDS stopped")
print("Bedrock 起動・詳細 OK")

# ---- 3. PocketMine: PHP を一緒に入れる ----
wz = open_wizard("pocketmine")
wz.s_name.setText("PM鯖")
wz._next()
until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None, what="PMMP versions")
until(lambda: wz.l_php.count() and "8.2" in wz.l_php.currentText(), 10, "php")
assert wz.launch_form.isRowVisible(wz.l_php) and wz.launch_form.isRowVisible(wz.l_mem)
assert wz.l_port.value() == 19134, wz.l_port.value()  # 統合版の 19132・19133 は使用中
wz._next()
pump(0.3)
assert wz.java_title.text() == "PHP" and not wz.eula_card.isVisible() and wz.next_btn.isEnabled()
wz._next()
until(lambda: "PM鯖" in w.servers, 30, "PMMP created")
assert w.servers["PM鯖"]["kind"]["addon_ext"] == ".phar"
wz.close()
pump(0.2)
# ---- PocketMine のプラグイン: Poggit の保管庫から探す ----
w.open_server("PM鯖")
w.go_page(PAGE_DETAIL)
dp.tabs.setCurrentIndex(dp.plugins_index)
pt = dp.plugins_tab
until(lambda: pt.source.count() == 1 and pt.source.itemData(0) == "poggit", 10, "poggit source")
assert not dp.tabs.isTabVisible(dp.addon_index) and pt.market_act.isVisible() is not None and "Poggit" in pt.market_act.text()
pt.open_market()
pt.query.setText("economy")
pt._search(reset=True)
until(lambda: pt.res_list.count() >= 2, 15, "poggit results")
assert pt.poggit_note.isVisible()
pt.market.grab().save("/tmp/be_poggit.png")
pt.market.hide()
print("Poggit 検索 OK")
print("PocketMine 作成 OK")

# ---- 4. PowerNukkitX: Java がないまま「作成」→ 止めて聞く ----
wz = open_wizard("powernukkitx")
wz.s_name.setText("PNX鯖")
wz._next()
until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None, what="PNX versions")
wz._next()
until(lambda: "見つかりませんでした" in wz.c_java.text(), 15, "java missing")
assert wz.eula_card.isVisible() and "ライセンス" in wz.eula_title.text()
wz.eula.setChecked(True)
asked = []
wz._ask_java_before_create = lambda: asked.append(1) or False
wz._next()
pump(0.5)
assert asked and wz.job_id is None and "PNX鯖" not in w.servers and wz.stack.currentIndex() == cw.P_CONFIRM
wz.close()
print("作成時の Java チェック OK")

w.quit_gui()
pump(0.3)
httpx.post(f"{base}/core/shutdown", headers=H, json={"stop_servers": True})
fake.httpd.shutdown()
pfake.httpd.shutdown()
print("GUI BEDROCK SMOKE OK")
