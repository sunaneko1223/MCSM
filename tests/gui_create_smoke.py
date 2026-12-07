"""作成ウィザードの通し試験(オフスクリーン)。偽ダウンロード元+偽Javaで、おまかせ作成→起動まで。"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from tests.fake_sources import FakeSources

fake = FakeSources()
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_MOJANG_MANIFEST"] = f"{fake.base}/mojang/manifest.json"
os.environ["MCSM_PAPER_API"] = f"{fake.base}/paper"
bindir = home / "bin"
bindir.mkdir()
fs = Path(__file__).parent / "fake_server.py"
(bindir / "java").write_text(
    f'#!/bin/sh\nif [ "$1" = "-version" ] || [ "$2" = "-version" ]; then echo \'openjdk version "21.0.5"\' 1>&2; exit 0; fi\nexec {sys.executable} {fs} normal\n'
)
(bindir / "java").chmod(0o755)
os.environ["PATH"] = f"{bindir}:{os.environ['PATH']}"
os.environ.pop("JAVA_HOME", None)

from PySide6.QtWidgets import QApplication

from mcsm.ui import create_wizard as cw
from mcsm.ui import theme
from mcsm.ui.client import CoreClient, ensure_core
from mcsm.ui.main_window import PAGE_DETAIL, MainWindow

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(cond, t=10):
    end = time.time() + t
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if cond():
            return True
    raise AssertionError("timeout")


info = ensure_core()
w = MainWindow(CoreClient(info))
w.resize(1280, 800)
w.show()
pump(0.5)
w.open_create()
pump(0.3)
wz = w.wizard
assert wz is not None
wz.resize(860, 680)
wz.grab().save("/tmp/wz_mode.png")
# ---- 初心者向け: Paper(Plugin)
wz._choose_mode("beginner")
assert wz.stack.currentIndex() == cw.P_TYPE
pump(0.2)
keys = [b.key for b in wz.type_group.buttons()]
assert keys[:3] == ["vanilla", "craftbukkit", "spigot"] and "bukkit" not in keys and "arclight" in keys, keys
assert "liteloader" not in keys and not any(k.startswith("tpl_") for k in keys)  # LiteLoader・テンプレートは外した
assert wz.type_group.checkedButton().key == "paper" and wz.next_btn.isEnabled()
pump(0.3)
wz.grab().save("/tmp/wz_type.png")
from PySide6.QtWidgets import QScrollArea  # noqa: E402

_sc = wz.stack.widget(cw.P_TYPE).findChild(QScrollArea)
_sc.verticalScrollBar().setValue(_sc.verticalScrollBar().maximum())
pump(0.2)
wz.grab().save("/tmp/wz_type_bottom.png")
_sc.verticalScrollBar().setValue(0)
wz.ed_group.button(1).click()  # 統合版: 4種類とも選べる
assert sorted(b.key for b in wz.type_group.buttons() if b.isEnabled()) == ["bds", "pocketmine", "powernukkitx", "waterdogpe"]
pump(0.3)
wz.grab().save("/tmp/wz_type_be.png")
wz.ed_group.button(0).click()
pump(0.2)
[b for b in wz.type_group.buttons() if b.key == "paper"][0].setChecked(True)
wz._next()
assert wz.stack.currentIndex() == cw.P_SERVER
wz.s_name.setText("CON")
wz._next()
assert wz.stack.currentIndex() == cw.P_SERVER and wz.error.isVisible()  # 使えない名前で止まる
wz.s_name.setText("おまかせ 鯖")
wz.s_motd.setText("みんなのサーバー")
wz.s_players.setValue(10)
wz.grab().save("/tmp/wz_server.png")
wz._next()
assert wz.stack.currentIndex() == cw.P_LAUNCH and not wz.java_box.isVisible() and not wz.l_args.isVisible()  # 初心者はJava・引数なし
until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None)
assert wz.l_ver.itemData(0) == "26.1.2", wz.l_ver.itemData(0)
assert wz.l_mem.value() == 3072  # 10人なら 3GB
wz.l_ver.setCurrentIndex(wz.l_ver.findData("1.21.11"))  # Paper 26.1.2 は安定版なし
wz.grab().save("/tmp/wz_launch.png")
wz._next()
assert wz.stack.currentIndex() == cw.P_CONFIRM
until(lambda: wz.l_java.count() > 0)
assert not wz.next_btn.isEnabled()  # EULA未同意では作成できない
wz.eula.setChecked(True)
assert wz.next_btn.isEnabled()
wz.grab().save("/tmp/wz_confirm.png")
wz._next()
until(lambda: wz.stack.currentIndex() == cw.P_PROGRESS)
until(lambda: wz.p_stage.text() == "作成しました!", 15)
wz.grab().save("/tmp/wz_done.png")
wz._next()  # 閉じる → サーバーを開く
until(lambda: w.stack.currentIndex() == PAGE_DETAIL and w.detail_page.name == "おまかせ 鯖")
d = home / "servers" / "おまかせ 鯖"
assert (d / "server.jar").exists() and "eula=true" in (d / "eula.txt").read_text()
from mcsm.core.creator import escape_properties  # noqa: E402

assert "motd=" + escape_properties("みんなのサーバー") in (d / "server.properties").read_text(encoding="utf-8")
assert w.servers["おまかせ 鯖"]["java_path"].endswith("java")
w.action("おまかせ 鯖", "start")
until(lambda: w.servers["おまかせ 鯖"]["state"] == "RUNNING", 10)
pump(0.5)
w.grab().save("/tmp/ui_created_running.png")
print("作成→起動 OK")

# 2台目: 上級者向け・Paper・JVM引数あり、失敗(チェックサム不一致)の後始末も確認
w.open_create()
pump(0.2)
wz = w.wizard
wz.resize(860, 680)
wz._choose_mode("advanced")
pump(0.2)  # Paper(偽元の 1.21.4 はチェックサムが合わない)
[b for b in wz.type_group.buttons() if b.key == "paper"][0].setChecked(True)
wz._next()
wz.s_name.setText("壊れ鯖")
wz._next()
assert wz.java_box.isVisible() and wz.l_args.isVisible() and wz.l_snap.isVisible()
until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None)
wz.l_ver.setCurrentIndex(wz.l_ver.findData("1.21.4"))  # 偽元ではチェックサムが合わない版
until(lambda: wz.l_java.count() > 0)
wz.l_args._build_menu()
[a for a in wz.l_args.menu.actions() if "G1GC" in a.text()][0].trigger()
assert wz.l_args.edit.text().startswith("-XX:+UseG1GC")
wz.grab().save("/tmp/wz_launch_adv.png")
wz._next()
wz.eula.setChecked(True)
wz.grab().save("/tmp/wz_confirm_adv.png")
wz._next()
until(lambda: wz.p_stage.text() == "作成に失敗しました", 20)
assert "チェックサム" in wz.p_msg.text()
assert not (home / "servers" / "壊れ鯖").exists()
assert not list((home / "servers").glob(".*.creating"))
wz.grab().save("/tmp/wz_failed.png")
wz._next()
pump(0.3)
print("失敗時の後始末 OK")

# サーバー一覧: グリッド / リスト
from mcsm.ui.main_window import PAGE_LIST  # noqa: E402

w.go_page(PAGE_LIST) if hasattr(w, "go_page") else w.stack.setCurrentIndex(PAGE_LIST)
lp = w.list_page
lp.view_group.button(0).click()
pump(0.4)
assert lp.grid_area.isVisible() and not lp.table.isVisible() and lp.grid.count() == 1
w.grab().save("/tmp/list_grid.png")
lp.view_group.button(1).click()
pump(0.3)
assert lp.table.isVisible() and not lp.grid_area.isVisible()
w.grab().save("/tmp/list_list.png")

import httpx

H = {"Authorization": f"Bearer {info.token}"}
w.quit_gui()  # 画面だけ閉じる(コアは最後に止める)
pump(0.3)
httpx.post(f"http://127.0.0.1:{info.port}/api/v1/core/shutdown", headers=H, json={"stop_servers": True}, timeout=130)
fake.close()
print("WIZARD SMOKE OK")
