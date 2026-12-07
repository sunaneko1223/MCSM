"""新しいサーバーの種類の画面試験(Spigot のビルド・ミラーにないとき・BungeeCord・Fabric)。"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from tests.fake_sources import FakeSources
from tests.test_server_types import Fake

fake = FakeSources()
fk = Fake()
home = Path(tempfile.mkdtemp())
os.environ["MCSM_HOME"] = str(home / "app")
os.environ["MCSM_SERVERS_ROOT"] = str(home / "servers")
os.environ["MCSM_MOJANG_MANIFEST"] = f"{fake.base}/mojang/manifest.json"
os.environ["MCSM_PAPER_API"] = f"{fake.base}/paper"
os.environ["MCSM_PURPUR_API"] = f"{fk.base}/purpur"
os.environ["MCSM_FABRIC_META"] = f"{fk.base}/fabric"
os.environ["MCSM_LEGACY_FABRIC_META"] = f"{fk.base}/legacy"
os.environ["MCSM_SPIGOT_HUB"] = f"{fk.base}/hub"
os.environ["MCSM_GETBUKKIT"] = f"{fk.base}/getbukkit"
bindir = home / "bin"
bindir.mkdir()
fs = Path(__file__).parent / "fake_server.py"
(bindir / "java").write_text(
    f"""#!{sys.executable}
import os, sys, pathlib, time
a = sys.argv[1:]
if "-version" in a:
    print('openjdk version "21.0.5"', file=sys.stderr); sys.exit(0)
if "server" in a and "-loader" in a:  # Fabric のインストーラー
    print("Installing Fabric Loader", a[a.index("-loader") + 1], flush=True)
    pathlib.Path("fabric-server-launch.jar").write_bytes(b"launch"); pathlib.Path("server.jar").write_bytes(b"v")
    sys.exit(0)
if "--rev" in a:  # BuildTools
    rev = a[a.index("--rev") + 1]; what = a[a.index("--compile") + 1]; out = pathlib.Path(a[a.index("--output-dir") + 1])
    for ln in ["Loading BuildTools version: git-BuildTools-x-191", "*** Could not find PortableGit installation, downloading. ***",
               "Pulling updates for Bukkit", "Compiling Bukkit", "[INFO] Building Spigot",
               "Success! Everything compiled successfully. Copying final .jar files now."]:
        print(ln, flush=True); time.sleep(0.15)
    (out / f"{{what}}-{{rev}}.jar").write_bytes(b"built")
    sys.exit(0)
os.execv(sys.executable, [sys.executable, {str(fs)!r}, "normal"])
"""
)
(bindir / "java").chmod(0o755)
os.environ["PATH"] = f"{bindir}:{os.environ['PATH']}"
os.environ.pop("JAVA_HOME", None)

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from mcsm.ui import create_wizard as cw  # noqa: E402
from mcsm.ui import theme  # noqa: E402
from mcsm.ui.client import CoreClient, ensure_core  # noqa: E402
from mcsm.ui.main_window import MainWindow  # noqa: E402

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

choice = {"value": "build", "shot": "/tmp/ty_prepare.png"}


def prep_exec(self):
    self._pick(choice["value"])
    self.show()
    pump(0.2)
    if choice["shot"]:
        self.grab().save(choice["shot"])
    self.hide()
    return QDialog.DialogCode.Accepted


cw.PrepareDialog.exec = prep_exec
mb = {"click": "ビルドする", "seen": []}


def mb_exec(self):
    mb["seen"].append(self.windowTitle())
    self._clicked = next(b for b in self.buttons() if b.text() == mb["click"])
    return 0


QMessageBox.exec = mb_exec
QMessageBox.clickedButton = lambda self: getattr(self, "_clicked", None)


def make(kind: str, name: str, version: str | None = None, proxy: bool = False) -> "cw.CreateWizard":
    w.open_create()
    pump(0.3)
    wz = w.wizard
    wz.resize(900, 720)
    wz._choose_mode("beginner")
    pump(0.2)
    btn = next(b for b in wz.type_group.buttons() if b.key == kind)
    assert btn.isEnabled(), kind
    btn.setChecked(True)
    wz._next()
    assert wz.stack.currentIndex() == cw.P_SERVER
    if proxy:  # プロキシは名前とアイコンだけ
        assert not wz.s_motd.isVisibleTo(wz) and not wz.s_players.isVisibleTo(wz)
    else:
        assert wz.s_motd.isVisibleTo(wz)
    wz.s_name.setText(name)
    wz._next()
    until(lambda: wz.l_ver.count() > 0 and wz.l_ver.itemData(0) is not None)
    assert wz.l_port.isVisibleTo(wz) != proxy and wz.proxy_note.isVisibleTo(wz) == proxy
    if version:
        wz.l_ver.setCurrentIndex(wz.l_ver.findData(version))
    wz._next()
    until(lambda: wz.l_java.count() > 0)
    wz.eula.setChecked(True)
    return wz


# ---- 1. Spigot: ビルドする ----
wz = make("spigot", "ビルド鯖", "1.21.11")
assert wz.prepare == "build"
labels = [wz.summary.itemAt(i, wz.summary.ItemRole.FieldRole).widget().text() for i in range(wz.summary.rowCount())]
assert any("BuildTools" in t for t in labels), labels
wz._next()
until(lambda: wz.stack.currentIndex() == cw.P_PROGRESS)
until(lambda: wz.build_view.isVisible() and wz.build_view.console.blockCount() > 3, 20)
assert "ビルドしています" in wz.heading.text() and wz.cancel_btn.text() == "ビルドを取り消す"
wz.grab().save("/tmp/ty_build_running.png")
until(lambda: wz.p_stage.text() == "作成しました!", 30)
text = wz.build_view.console.toPlainText()
assert "BuildTools.jar を公式" in text and "Compiling Bukkit" in text, text
assert all(lb.text().startswith("✓") for lb in wz.build_view.step_labels)
wz.grab().save("/tmp/ty_build_done.png")
wz._next()
until(lambda: w.detail_page.name == "ビルド鯖")
assert (home / "servers" / "ビルド鯖" / "server.jar").read_bytes() == b"built"
print("Spigot ビルド OK")

# ---- 2. CraftBukkit: ミラーにない → ビルドする ----
choice.update(value="mirror", shot="")
wz = make("craftbukkit", "ミラー鯖", "1.21.11")
assert wz.prepare == "mirror"
wz._next()
until(lambda: "ミラーサイトにこのバージョンがありません" in mb["seen"], 20)
assert wz.prepare == "build"
until(lambda: wz.p_stage.text() == "作成しました!", 30)
wz._next()
until(lambda: w.detail_page.name == "ミラー鯖")
print("ミラーにない → ビルド OK")

# ---- 3. BungeeCord(プロキシ) ----
wz = make("bungeecord", "プロキシ", proxy=True)
assert wz.l_mem.value() == 512
wz._next()
until(lambda: wz.p_stage.text() == "作成しました!", 20)
wz._next()
until(lambda: w.detail_page.name == "プロキシ")
pump(0.4)
dp = w.detail_page
assert not dp.tabs.isTabVisible(dp.tabs.indexOf(dp.players_tab)) and not dp.tabs.isTabVisible(dp.tabs.indexOf(dp.worlds_tab))
dp.tabs.setCurrentWidget(dp.settings_tab)
pump(0.3)
assert not dp.settings_tab._group.button(0).isVisible() and dp.settings_tab.stack.currentIndex() == 1
assert w.servers["プロキシ"]["port"] == 25577
w.grab().save("/tmp/ty_proxy.png")
print("BungeeCord OK")

# ---- 4. Fabric(Mod) ----
wz = make("fabric", "Mod鯖", "1.21.11")
wz._next()
until(lambda: wz.p_stage.text() == "作成しました!", 20)
wz._next()
until(lambda: w.detail_page.name == "Mod鯖")
pump(0.4)
assert dp.tabs.tabText(dp.plugins_index) == "Mod" and dp.tabs.isTabVisible(dp.tabs.indexOf(dp.worlds_tab))
assert w.servers["Mod鯖"]["info"]["loader"] == "0.18.4"
print("Fabric OK")

w.quit_gui()
pump(0.3)
import httpx  # noqa: E402

httpx.post(
    f"http://127.0.0.1:{info.port}/api/v1/core/shutdown", headers={"Authorization": f"Bearer {info.token}"}, json={"stop_servers": True}
)
print("GUI TYPES SMOKE OK")
