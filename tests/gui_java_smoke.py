"""Java のダウンロードの画面試験(作成画面のボタン・自動・アプリ設定・起動時に Java がないとき)。"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from tests.fake_sources import FakeSources
from tests.test_javadl import JFake

fake = FakeSources()
jf = JFake()
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_MOJANG_MANIFEST"] = f"{fake.base}/mojang/manifest.json"
os.environ["MCSM_PAPER_API"] = f"{fake.base}/paper"
os.environ["MCSM_ADOPTIUM_API"] = jf.base
# PCに Java がない状態にする(java の入っていない PATH)
bindir = home / "bin"
bindir.mkdir()
for tool in ("sh", "env"):
    p = shutil.which(tool)
    if p:
        os.symlink(p, bindir / tool)
os.environ["PATH"] = str(bindir)
os.environ.pop("JAVA_HOME", None)

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import PAGE_SETTINGS, MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(theme.QSS)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(cond, t=15):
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


def to_confirm(name: str):
    w.open_create()
    pump(0.3)
    wz = w.wizard
    wz.resize(900, 720)
    wz._choose_mode("beginner")
    pump(0.2)
    next(b for b in wz.type_group.buttons() if b.key == "paper").setChecked(True)
    wz._next()
    wz.s_name.setText(name)
    wz._next()
    until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None)
    wz.l_ver.setCurrentIndex(wz.l_ver.findData("1.21.11"))
    wz._next()
    return wz


# ---- 1. ボタンでダウンロード(はじめは自動 OFF) ----
wz = to_confirm("鯖1")
until(lambda: wz.java_dl.isVisible())
assert wz.java_dl_btn.text().startswith("Java 21 をダウンロードする") and wz.java_pick_btn.isVisible()
wz.eula.setChecked(True)
wz.grab().save("/tmp/jv_missing.png")
wz.java_dl_btn.click()
assert not wz.next_btn.isEnabled()  # ダウンロード中は作成できない
until(lambda: wz.c_java.text().startswith("✓"))
assert wz.next_btn.isEnabled() and wz.l_java.currentData()["major"] == 21
assert "/java/21/bin/java" in wz.l_java.currentData()["path"]
pump(0.4)
wz.grab().save("/tmp/jv_done.png")
wz.reject()
pump(0.3)
print("ボタンでダウンロード OK")

# ---- 2. アプリ設定 → Java(自動 ON・一覧) ----
w.go_page(PAGE_SETTINGS)
sp = w.settings_page
sp.show_section(1)
until(lambda: sp.java_list.count() > 0)
assert not sp.sw_java_auto.isChecked()  # はじめは OFF
sp.sw_java_auto.setChecked(True)
until(lambda: w.java_auto)
pump(0.3)
w.grab().save("/tmp/jv_settings.png")
print("アプリ設定 OK")

# ---- 3. 自動 ON: Java 21 を消してから作成画面 → ボタンなしで始まる ----
sp.java_combo.setCurrentIndex(sp.java_combo.findData(17))
sp.java_dl_btn.click()
until(lambda: sp.java_status.text() and "しています" not in sp.java_status.text())
print("ST", sp.java_status.text())
until(lambda: sp.java_list.count() >= 2)
QMessageBox.question = lambda *a, **k: QMessageBox.StandardButton.Yes
sp._delete_java(21)
until(lambda: sp.java_list.count() == 1)
wz = to_confirm("鯖2")
until(lambda: wz.java_prog.isVisible() or wz.c_java.text().startswith("✓"))
assert not wz.java_dl.isVisible()
until(lambda: wz.c_java.text().startswith("✓"))
wz.eula.setChecked(True)
wz._next()
until(lambda: wz.p_stage.text() == "作成しました!", 20)
wz._next()
until(lambda: w.detail_page.name == "鯖2")
print("自動ダウンロード OK")

# ---- 4. 自動 OFF で起動したら Java がない → ダイアログ → ダウンロードして起動 ----
sp.sw_java_auto.setChecked(False)
until(lambda: not w.java_auto)
pump(0.3)
st = w.detail_page.settings_tab
assert not st.l_java_dl.isHidden() or not st.data  # 自動 OFF ならボタンを出す
shutil.rmtree(home / "java" / "21")  # 使っていた Java が消えた
seen = []


def mb_exec(self):
    seen.append(self.text())
    self.grab().save("/tmp/jv_start_dialog.png") if self.isVisible() else None
    self._c = next(b for b in self.buttons() if b.text() == "ダウンロードして起動")
    return 0


QMessageBox.exec = mb_exec
QMessageBox.clickedButton = lambda self: getattr(self, "_c", None)
w.action("鯖2", "start")
until(lambda: seen and "起動できません" in seen[0])
until(lambda: w.servers["鯖2"]["state"] in ("STARTING", "RUNNING", "CRASHED"), 30)
assert w.servers["鯖2"]["java_path"].endswith("21/bin/java")
print("起動時に Java がない OK")

w.quit_gui()
pump(0.3)
import httpx  # noqa: E402

httpx.post(
    f"http://127.0.0.1:{info.port}/api/v1/core/shutdown", headers={"Authorization": f"Bearer {info.token}"}, json={"stop_servers": True}
)
print("GUI JAVA SMOKE OK")
