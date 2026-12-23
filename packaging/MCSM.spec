# PyInstaller の設定: MCSM.exe(画面・コア)と mcsm-mcp.exe(AIアプリ用)を1つのフォルダに入れる。
# 使い方: pyinstaller --noconfirm packaging/MCSM.spec   → dist/MCSM/
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path[:0] = [ROOT, SPECPATH]  # mcsm を入れていなくても、部品と画像などを集められるように
import third_party  # noqa: E402(packaging/third_party.py)

ICON = os.path.join(ROOT, "mcsm", "ui", "assets", "icon.ico")

hidden = (
    collect_submodules("mcsm")
    + collect_submodules("uvicorn")
    + collect_submodules("discord")
    + ["websockets.legacy.server", "websockets.asyncio.server"]
)
datas = collect_data_files("mcsm", includes=["web/*", "ui/assets/*", "ui/assets/logos/*"])
excludes = ["tkinter", "pytest", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick3D"]

gui = Analysis(
    [os.path.join(ROOT, "mcsm", "launcher.py")],
    pathex=[ROOT],
    hiddenimports=hidden,
    datas=datas,
    excludes=excludes,
    noarchive=False,
)
mcp = Analysis(
    [os.path.join(ROOT, "mcsm", "mcp_entry.py")],
    pathex=[ROOT],
    hiddenimports=collect_submodules("mcsm"),
    datas=datas,
    excludes=excludes + ["PySide6"],
    noarchive=False,
)

# 実際に入る部品から、ライセンスの一覧を作って入れる
LICENSES = os.path.join(workpath, "THIRD_PARTY_LICENSES.txt")
with open(LICENSES, "w", encoding="utf-8") as f:
    f.write(third_party.build([x[0] for a in (gui, mcp) for x in a.pure + a.binaries]))
gui.datas.append(("THIRD_PARTY_LICENSES.txt", LICENSES, "DATA"))

gui_exe = EXE(
    PYZ(gui.pure),
    gui.scripts,
    [],
    exclude_binaries=True,
    name="MCSM",
    icon=ICON,
    console=False,
    version=os.path.join(SPECPATH, "version_info.txt") if os.path.exists(os.path.join(SPECPATH, "version_info.txt")) else None,
)
mcp_exe = EXE(
    PYZ(mcp.pure),
    mcp.scripts,
    [],
    exclude_binaries=True,
    name="mcsm-mcp",
    icon=ICON,
    console=True,
)
COLLECT(
    gui_exe,
    gui.binaries,
    gui.datas,
    mcp_exe,
    mcp.binaries,
    mcp.datas,
    name="MCSM",
)
