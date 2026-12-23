"""アプリ設定(左に項目、右に中身)。

項目: 基本設定 / Java / API & Remote / カスタマイズ / アプリについて。
各行は「名前と説明」が左、「スイッチ・ボタン」が右。変えた時点ですぐ保存する。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..version import __version__
from . import theme
from .widgets import Switch
from .widgets import wrap_label as _lb

if TYPE_CHECKING:
    from .main_window import MainWindow

SECTIONS = ("基本設定", "Java", "API & Remote", "カスタマイズ", "アプリについて")
JAVA_LABELS = {
    25: "Java 25(最新・Velocity 4.0 など)",
    21: "Java 21(1.20.5〜のおすすめ)",
    17: "Java 17(1.17〜1.20.4)",
    8: "Java 8(1.16.5 まで)",
}

# インストーラー版だけに入る(packaging/third_party.py がビルドのときに作る)
PARTS_LICENSES = Path(__file__).parents[2] / "THIRD_PARTY_LICENSES.txt"

# 種類を選ぶ画面で使っているロゴの持ち主(アプリについて → 一覧を見る)
LOGO_OWNERS = (
    ("Bukkit / CraftBukkit", "Bukkit / SpigotMC"),
    ("Spigot", "SpigotMC"),
    ("Paper", "PaperMC"),
    ("Purpur", "PurpurMC"),
    ("Forge", "MinecraftForge"),
    ("NeoForge", "NeoForged"),
    ("Fabric", "FabricMC"),
    ("Legacy Fabric", "Legacy Fabric"),
    ("Quilt", "QuiltMC"),
    ("Velocity", "PaperMC"),
    ("BungeeCord", "SpigotMC"),
    ("Mohist", "MohistMC"),
    ("Arclight", "IzzelAliz / Arclight"),
    ("PocketMine-MP", "PocketMine-MP(pmmp)"),
    ("PowerNukkitX", "PowerNukkitX"),
    ("WaterdogPE", "WaterdogPE"),
)


class SetRow(QWidget):
    """1行分。検索で名前と説明を見る。"""

    def __init__(self, title: str, desc: str = "", control: QWidget | None = None, soon: bool = False) -> None:
        super().__init__()
        self.text = f"{title} {desc}".lower()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 14, 0, 14)
        h.setSpacing(16)
        v = QVBoxLayout()
        v.setSpacing(4)
        t = QHBoxLayout()
        t.setSpacing(8)
        self.title = _lb(title, "RowTitle")
        self.title.setWordWrap(False)
        t.addWidget(self.title)
        if soon:
            s = QLabel("今後追加")
            s.setObjectName("Soon")
            t.addWidget(s)
        t.addStretch(1)
        v.addLayout(t)
        self.desc = _lb(desc, "RowDesc")
        v.addWidget(self.desc)
        h.addLayout(v, 1)
        # 窓(この行)に入れてから表示を決める。入れる前に表示すると、親のない「MCSM」の小さな窓として一瞬出てしまう
        self.desc.setVisible(bool(desc))
        if control is not None:
            h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)


class SetPanel(QFrame):
    """行を線で区切って並べる枠。"""

    def __init__(self, rows: list[SetRow], top: QWidget | None = None) -> None:
        super().__init__()
        self.setObjectName("SetPanel")
        self.rows = rows
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18 if top else 4, 20, 4)
        v.setSpacing(0)
        if top is not None:
            v.addWidget(top)
            v.addSpacing(10)
        self.lines: list[QFrame] = []
        for i, r in enumerate(rows):
            if i or top is not None:
                ln = QFrame()
                ln.setObjectName("SetLine")
                ln.setFixedHeight(1)
                v.addWidget(ln)
                self.lines.append(ln)
            else:
                self.lines.append(None)  # type: ignore[arg-type]
            v.addWidget(r)
        self.top = top

    def filter(self, q: str) -> int:
        """q を含む行だけ出す。出した行の数を返す。"""
        n = 0
        first = True
        for r, ln in zip(self.rows, self.lines, strict=True):
            show = (not q or q in r.text) and getattr(r, "available", True)
            r.setVisible(show)
            if ln is not None:
                ln.setVisible(show and (not first or self.top is not None))
            if show:
                n += 1
                first = False
        if self.top is not None:
            self.top.setVisible(not q)
        return n


class AppSettingsPage(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        st = QSettings("MCSM", "MCSM")
        ph = QHBoxLayout(self)
        ph.setContentsMargins(28, 24, 28, 24)
        ph.setSpacing(24)

        # ---- 左: 見出し・検索・項目 ----
        left = QWidget()
        left.setFixedWidth(230)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        t = QLabel("設定")
        t.setStyleSheet("font-size:20pt; font-weight:bold")
        lv.addWidget(t)
        lv.addSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍  設定を検索")
        self.search.setFixedHeight(36)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lv.addWidget(self.search)
        lv.addSpacing(6)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_btns: list[QPushButton] = []
        for i, s in enumerate(SECTIONS):
            b = QPushButton(s.replace("&", "&&"))  # & は1つだと下線の印になる
            b.setObjectName("SetNav")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.nav.addButton(b, i)
            self.nav_btns.append(b)
            lv.addWidget(b)
        lv.addStretch(1)
        ph.addWidget(left)
        vl = QFrame()
        vl.setObjectName("VLine")
        vl.setFixedWidth(1)
        ph.addWidget(vl)

        # ---- 右: 中身(項目ごと) ----
        self.panels: list[SetPanel] = [self._basic(st), self._java(), self._remote(), self._custom(), self._about()]
        self.heads: list[QLabel] = []
        self.sections: list[QWidget] = []
        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(0, 0, 4, 0)
        bv.setSpacing(12)
        for name, p in zip(SECTIONS, self.panels, strict=True):
            sec = QWidget()
            sv = QVBoxLayout(sec)
            sv.setContentsMargins(0, 6, 0, 6)
            sv.setSpacing(12)
            h = QLabel(name)
            h.setStyleSheet("font-size:14pt; font-weight:bold")
            sv.addWidget(h)
            sv.addWidget(p)
            if name == "Java":
                sv.addWidget(self.java_status)
                sv.addWidget(_lb("このPCの Java", "RowTitle"))
                sv.addWidget(self.java_box)
            if name == "API & Remote":
                sv.addWidget(_lb("どれかを有効にすると、左のメニューに「API & Remote」が出ます。細かい設定はそちらで行います。", "Muted"))
            self.heads.append(h)
            self.sections.append(sec)
            bv.addWidget(sec)
        self.no_hit = _lb("見つかりませんでした。", "Muted")
        bv.addWidget(self.no_hit)
        bv.addStretch(1)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setWidget(body)
        ph.addWidget(sa, 1)
        self.nav.idClicked.connect(self.show_section)
        self.show_section(0)

    # ================= 基本設定 =================
    def _basic(self, st: QSettings) -> SetPanel:
        from .. import autostart

        self.sw_tray = Switch()
        self.sw_tray.setChecked(st.value("ui/close_to_tray", True, type=bool))
        self.sw_tray.toggled.connect(self.ctl.set_tray_enabled)
        self.sw_login = Switch()
        self.sw_login.setEnabled(autostart.supported())
        if autostart.supported():
            try:
                self.sw_login.setChecked(autostart.is_enabled())
            except OSError:
                pass
        else:
            self.sw_login.setToolTip("Windowsだけで使えます")

        def set_login(on: bool) -> None:
            try:
                autostart.set_enabled(on)
                self.ctl.toast("PC起動時にMCSMを起動するようにしました" if on else "PC起動時の起動をやめました")
            except OSError as e:
                QMessageBox.warning(self, "PC起動時の起動", f"設定できませんでした({e})")
                self.sw_login.blockSignals(True)
                self.sw_login.setChecked(not on)
                self.sw_login.blockSignals(False)

        self.sw_login.toggled.connect(set_login)
        self.fw_helper_btn = QPushButton("削除")
        self.fw_helper_btn.clicked.connect(self._remove_fw_helper)
        self.fw_helper_row = SetRow(
            "Windows ファイアウォールの手伝い役",
            "準備済み ・ MCSM のルール(グループ「MCSM」)を、確認なしで作る・消すためのものです。削除すると、自動の許可は止まります。",
            self.fw_helper_btn,
        )
        self.fw_helper_row.available = False  # 準備したときだけ出す
        self.fw_helper_row.hide()
        return SetPanel(
            [
                SetRow("システムトレイを有効化", "画面を閉じてもシステムトレイから操作ができます。", self.sw_tray),
                SetRow("PC起動時にMCSMを起動する", "システムトレイ上で起動します。", self.sw_login),
                self.fw_helper_row,
            ]
        )

    # ================= Java =================
    def _java(self) -> SetPanel:
        self.sw_java_auto = Switch()  # はじめは OFF(コアの java.json に保存)
        self.sw_java_auto.toggled.connect(self._set_java_auto)
        self.java_combo = QComboBox()
        for m, t in JAVA_LABELS.items():
            self.java_combo.addItem(t, m)
        self.java_combo.setCurrentIndex(self.java_combo.findData(21))
        self.java_dl_btn = QPushButton("ダウンロード")
        self.java_dl_btn.setObjectName("Primary")
        self.java_dl_btn.clicked.connect(lambda: self._java_job("POST", "/java/download", {"major": self.java_combo.currentData()}))
        dl = QWidget()
        dh = QHBoxLayout(dl)
        dh.setContentsMargins(0, 0, 0, 0)
        dh.setSpacing(8)
        dh.addWidget(self.java_combo)
        dh.addWidget(self.java_dl_btn)
        self.java_upd_btn = QPushButton("更新を確認")
        self.java_upd_btn.clicked.connect(lambda: self._java_job("POST", "/java/update", None))
        self.java_status = _lb("", "Muted")
        self.java_status.hide()
        self.java_box = QFrame()
        self.java_box.setObjectName("Card")
        self.java_list = QVBoxLayout(self.java_box)
        self.java_list.setContentsMargins(18, 14, 18, 14)
        self.java_list.setSpacing(12)
        self._java_job_id = ""
        return SetPanel(
            [
                SetRow(
                    "自動でダウンロードする",
                    "サーバーに合う Java がないとき、聞かずにダウンロードします(作成・起動のとき)。",
                    self.sw_java_auto,
                ),
                SetRow("Java をダウンロード", "Adoptium(Eclipse Temurin・無料)から取ります。PCに入っている Java には触れません。", dl),
                SetRow("更新", "MCSM が入れた Java を新しくします(使っているサーバーが止まっているときだけ)。", self.java_upd_btn),
            ]
        )

    def reload_java(self) -> None:
        self.ctl.call("GET", "/java/installs", on=self._fill_java, on_err=lambda _e: None)

    def _fill_java(self, d: dict) -> None:
        self.sw_java_auto.blockSignals(True)
        self.sw_java_auto.setChecked(bool(d.get("auto_download")))
        self.sw_java_auto.blockSignals(False)
        self.ctl.set_java_auto(d)
        self.java_combo.setToolTip(f"置き場所: {d.get('root', '')}")
        while self.java_list.count():
            wd = self.java_list.takeAt(0).widget()
            if wd is not None:
                wd.hide()
                wd.setParent(None)
                wd.deleteLater()

        def item(title: str, sub: str, btn: QPushButton | None) -> None:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            v = QVBoxLayout()
            v.setSpacing(2)
            v.addWidget(_lb(title, "RowTitle"))
            v.addWidget(_lb(sub, "RowDesc"))
            h.addLayout(v, 1)
            if btn is not None:
                h.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self.java_list.addWidget(w)

        for i in d.get("managed", []):
            used = i.get("used_by") or []
            b = QPushButton("削除")
            b.setObjectName("Danger")
            if used:
                b.setEnabled(False)
                b.setToolTip("使っているサーバーがあるので消せません")
            b.clicked.connect(lambda _c=False, m=i["major"]: self._delete_java(m))
            who = f"使っているサーバー: {'、'.join(used)}" if used else "使っているサーバーはありません"
            item(
                f"Java {i['major']}  ・  {i.get('vendor', '')} {i.get('version', '')}",
                f"MCSM が入れたもの ・ {i.get('size', 0) / 1024**2:.0f} MB ・ {who}",
                b,
            )
        for j in d.get("others", []):
            item(f"Java {j['major']}", f"PCに入っていたもの(MCSM では消しません) ・ {j['path']}", None)
        if not d.get("managed") and not d.get("others"):
            self.java_list.addWidget(_lb("Java が見つかりませんでした。上の「ダウンロード」から入れられます。", "Muted"))

    def _set_java_auto(self, on: bool) -> None:
        def ok(d: dict) -> None:
            self.ctl.set_java_auto(d)
            self.ctl.toast("Java がないときは自動でダウンロードします" if on else "Java のダウンロードは毎回ボタンで行います")

        def err(e) -> None:
            self.sw_java_auto.blockSignals(True)
            self.sw_java_auto.setChecked(not on)
            self.sw_java_auto.blockSignals(False)
            self.ctl._show_error(e)

        self.ctl.call("PUT", "/java/config", {"auto_download": on}, on=ok, on_err=err)

    def _java_job(self, method: str, path: str, body) -> None:
        def started(d: dict) -> None:
            job = d["job"]
            self._java_job_id = job["id"]
            self.ctl.watch_job(job["id"], self._on_java_job)
            self._on_java_job(job)

        self.java_dl_btn.setEnabled(False)
        self.java_upd_btn.setEnabled(False)

        def err(e) -> None:
            self.java_dl_btn.setEnabled(True)
            self.java_upd_btn.setEnabled(True)
            self.ctl._show_error(e)

        self.ctl.call(method, path, body, on=started, on_err=err)

    def _on_java_job(self, job: dict) -> None:
        self.java_status.show()
        if job["state"] == "running":
            self.java_status.setText(f"{job.get('stage', '')}({job.get('percent', 0)}%)")
            return
        self.ctl.unwatch_job(job["id"], self._on_java_job)
        self.java_dl_btn.setEnabled(True)
        self.java_upd_btn.setEnabled(True)
        if job["state"] == "done":
            self.java_status.setText("✓ " + job.get("stage", ""))
        elif job["state"] == "cancelled":
            self.java_status.setText("取り消しました")
        else:
            self.java_status.setText(f"失敗しました: {job.get('message', '')}")
        self.reload_java()

    def _delete_java(self, major: int) -> None:
        r = QMessageBox.question(
            self,
            "Java の削除",
            f"MCSM が入れた Java {major} を削除します。元に戻せません(また必要になったらダウンロードできます)。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.ctl.call("DELETE", f"/java/{major}", on=lambda _d: self.reload_java())

    # ================= API & Remote =================
    def _remote(self) -> SetPanel:
        self.sw_ai = Switch()
        self.sw_ai.toggled.connect(self.ctl.set_ai_enabled)
        self.android_btn = QPushButton("アプリの入手")
        self.android_btn.clicked.connect(self.ctl.open_android)
        self.sw_web = Switch()
        self.sw_web.toggled.connect(self.ctl.set_web_enabled)
        self.sw_discord = Switch()
        self.sw_discord.toggled.connect(self.ctl.set_discord_enabled)

        return SetPanel(
            [
                SetRow(
                    "AI連携(ローカルMCP)",
                    "Claude・Codex・ChatGPT(デスクトップ版)からサーバーを操作できるようにします。",
                    self.sw_ai,
                ),
                SetRow("Web版", "同じ Wi-Fi のスマホ・PC のブラウザからサーバーを操作します。", self.sw_web),
                SetRow(
                    "Android版",
                    "スマホのアプリからサーバーを操作します。Web版の入口を使うので、Web版をオンにすると使えます。",
                    self.android_btn,
                ),
                SetRow("Discord連携", "Discord に通知を送ったり、Discord からサーバーの起動・停止やチャットをします。", self.sw_discord),
            ]
        )

    def set_web_enabled(self, on: bool) -> None:
        self.sw_web.blockSignals(True)
        self.sw_web.setChecked(on)
        self.sw_web.blockSignals(False)

    def set_discord_enabled(self, on: bool) -> None:
        self.sw_discord.blockSignals(True)
        self.sw_discord.setChecked(on)
        self.sw_discord.blockSignals(False)

    def set_ai_enabled(self, on: bool) -> None:
        self.sw_ai.blockSignals(True)
        self.sw_ai.setChecked(on)
        self.sw_ai.blockSignals(False)

    # ================= カスタマイズ =================
    def _custom(self) -> SetPanel:
        """テーマ・アクセントカラー・背景画像・フォント・文字の大きさ(PC版だけ)。変えるとすぐ反映する。"""
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QSlider

        from . import appearance as ap

        self.look = ap.load()

        self.c_theme = QComboBox()
        for k, label in ap.THEMES:
            self.c_theme.addItem(label, k)
        self.c_theme.setFixedWidth(200)
        self.c_theme.currentIndexChanged.connect(lambda _i: self._look_set(theme=self.c_theme.currentData()))

        sw = QWidget()
        sh = QHBoxLayout(sw)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(8)
        self.c_swatches: dict[str, QPushButton] = {}
        for name, hexv in ap.ACCENTS:
            b = QPushButton()
            b.setFixedSize(28, 28)
            b.setToolTip(name)
            b.setAccessibleName(name)
            b.clicked.connect(lambda _c=False, h=hexv: self._look_set(accent=h))
            self.c_swatches[hexv] = b
            sh.addWidget(b)
        self.c_custom = QPushButton("自由な色…")
        self.c_custom.clicked.connect(self._pick_color)
        sh.addWidget(self.c_custom)

        imgw = QWidget()
        ih = QHBoxLayout(imgw)
        ih.setContentsMargins(0, 0, 0, 0)
        ih.setSpacing(8)
        pick = QPushButton("画像を選ぶ…")
        pick.clicked.connect(self._pick_bg)
        self.c_bg_off = QPushButton("外す")
        self.c_bg_off.clicked.connect(lambda: self._look_set(background=""))
        ih.addWidget(pick)
        ih.addWidget(self.c_bg_off)

        def slider(lo: int, hi: int, key: str) -> QSlider:
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(lo, hi)
            sl.setFixedWidth(200)
            sl.setValue(int(self.look[key]))
            sl.sliderReleased.connect(lambda: self._look_set(**{key: sl.value()}))
            sl.valueChanged.connect(lambda v: (not sl.isSliderDown()) and self._look_set(**{key: v}))  # キーで動かしたとき
            return sl

        self.c_dim = slider(0, 90, "dim")
        self.c_blur = slider(0, 20, "blur")
        self.r_dim = SetRow("暗さ", "文字が読めるように、画像の上に画面の色を重ねる濃さ。", self.c_dim)
        self.r_blur = SetRow("ぼかし", "画像をぼかして、文字を読みやすくします。", self.c_blur)

        self.c_font = QComboBox()
        self.c_font.setFixedWidth(200)
        self.c_font.addItem("既定(Yu Gothic UI)", "")
        try:
            fams = QFontDatabase.families(QFontDatabase.WritingSystem.Japanese)
        except Exception:
            fams = []
        for f in fams:
            if not f.startswith("@"):
                self.c_font.addItem(f, f)
        self.c_font.currentIndexChanged.connect(lambda _i: self._look_set(font=self.c_font.currentData()))

        self.c_size = QComboBox()
        self.c_size.setFixedWidth(200)
        for k, label, _s in ap.SIZES:
            self.c_size.addItem(label, k)
        self.c_size.currentIndexChanged.connect(lambda _i: self._look_set(size=self.c_size.currentData()))

        reset = QPushButton("元に戻す")
        reset.clicked.connect(lambda: self._look_set(**ap.DEFAULT))
        self.r_reopen = QPushButton("画面を開き直す")
        self.r_reopen.clicked.connect(self.ctl.reopen_gui)
        self.reopen_row = SetRow(
            "すべてに反映する",
            "変えた見た目はすぐ反映しますが、一部(グラフ・アイコンなど)は画面を開き直すと変わります。コアとサーバーはそのまま動きます。",
            self.r_reopen,
        )
        self.reopen_row.hide()
        panel = SetPanel(
            [
                SetRow("テーマ", "画面の色合いを変えます。", self.c_theme),
                SetRow("アクセントカラー", "ボタンや選択中の色を変えます。ライトのときは、文字が読める濃さに自動で調整します。", sw),
                SetRow("背景画像", "画面全体の後ろに好きな画像を表示します。", imgw),
                self.r_dim,
                self.r_blur,
                SetRow("フォント", "画面の文字の種類を変えます(PC に入っている日本語のフォント)。", self.c_font),
                SetRow("文字の大きさ", "画面の文字の大きさを変えます。", self.c_size),
                SetRow("元に戻す", "カスタマイズを最初の状態に戻します。", reset),
                self.reopen_row,
            ]
        )
        self._look_show()
        return panel

    def _look_show(self) -> None:
        """今の設定を画面の部品に出す(信号は止めて)。"""
        c = self.look
        for w, val in ((self.c_theme, c["theme"]), (self.c_font, c["font"]), (self.c_size, c["size"])):
            w.blockSignals(True)
            i = w.findData(val)
            if i < 0 and w is self.c_font and val:
                w.addItem(val, val)
                i = w.count() - 1
            w.setCurrentIndex(max(i, 0))
            w.blockSignals(False)
        for w, key in ((self.c_dim, "dim"), (self.c_blur, "blur")):
            w.blockSignals(True)
            w.setValue(int(c[key]))
            w.blockSignals(False)
        cur = (c["accent"] or "").lower()
        for hexv, b in self.c_swatches.items():
            ring = f"border:3px solid {theme.TEXT};" if hexv == cur else "border:3px solid transparent;"
            b.setStyleSheet(f"QPushButton{{background:{hexv}; border-radius:14px; {ring} padding:0; min-width:0;}}")
        custom = cur not in self.c_swatches
        self.c_custom.setStyleSheet(f"border:2px solid {cur};" if custom else "")
        has_bg = bool(c["background"])
        self.c_bg_off.setEnabled(has_bg)
        for r in (self.r_dim, self.r_blur):  # 検索(filter)でも出さないように
            r.available = has_bg
            r.setVisible(has_bg)

    def _look_set(self, **change) -> None:
        from . import appearance as ap

        if all(self.look.get(k) == v for k, v in change.items()):
            return
        self.look.update(change)
        ap.save(self.look)
        if set(change) <= {"dim", "blur"}:  # 背景の暗さ・ぼかしだけ: 見た目全体(重い)は作り直さない
            self.ctl.bg.set_image(self.look.get("background") or "", self.look["dim"], self.look["blur"])
        else:
            self.ctl.apply_appearance(self.look)
        self._look_show()
        if set(change) & {"theme", "accent", "font", "size", "background"}:
            self.reopen_row.available = True
            self.reopen_row.show()

    def _pick_color(self) -> None:
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog

        c = QColorDialog.getColor(QColor(self.look.get("accent") or theme.DARK_ACCENT), self, "アクセントカラー")
        if c.isValid():
            self._look_set(accent=c.name())

    def _pick_bg(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        from . import appearance as ap

        f, _ = QFileDialog.getOpenFileName(self, "背景画像", "", "画像 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not f:
            return
        try:
            self._look_set(background=ap.copy_background(f))
        except OSError as e:
            QMessageBox.warning(self, "背景画像", f"画像を使えませんでした: {e}")

    # ================= アプリについて =================
    def _about(self) -> SetPanel:
        top = QWidget()
        th = QHBoxLayout(top)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(14)
        ic = QLabel()
        ic.setPixmap(theme.app_icon().pixmap(56, 56))
        th.addWidget(ic)
        tv = QVBoxLayout()
        tv.setSpacing(2)
        n = QLabel("MCSM")
        n.setStyleSheet("font-size:18pt; font-weight:bold")
        tv.addWidget(n)
        tv.addWidget(_lb("Minecraftサーバー管理ソフト", "RowDesc"))
        th.addLayout(tv)
        th.addStretch(1)
        logos = QPushButton("一覧を見る")
        logos.setMinimumWidth(96)
        logos.clicked.connect(self._show_logos)
        parts = QPushButton("開く")
        parts.setMinimumWidth(96)
        parts.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(PARTS_LICENSES))))
        parts_row = SetRow("使っている部品のライセンス", "MCSM に入っている部品の一覧と、それぞれのライセンスです。", parts)
        return SetPanel(
            [
                SetRow("バージョン", __version__),
                self._update_row(),
                SetRow("ライセンス", "MIT ライセンス(無料のオープンソース)"),
                *([parts_row] if PARTS_LICENSES.is_file() else []),
                SetRow("サーバーソフトのロゴ", "各ロゴの権利は各プロジェクトにあります。", logos),
                SetRow("非公式アプリ", "Mojang Studios・Microsoft とは関係ありません。"),
            ],
            top=top,
        )

    # ---- MCSM そのもののアップデート ----
    def _update_row(self) -> SetRow:
        self.upd_btn = QPushButton("確認する")
        self.upd_btn.setMinimumWidth(96)
        self.upd_btn.clicked.connect(lambda: self.ctl.check_app_update(force=True, quiet=False))
        self.upd_row = SetRow("アップデート", "新しいバージョンがあるかを確かめます。", self.upd_btn)
        return self.upd_row

    def set_app_update(self, d: dict) -> None:
        """メイン画面が確かめた結果を出す。"""
        if d.get("available"):
            self.upd_row.desc.setText(f"新しいバージョン {d['latest']} があります(今は {d['current']})。")
            self.upd_btn.setText("アップデートする" if d.get("installer") else "ダウンロードのページ")
            self.upd_btn.setObjectName("Primary")
        else:
            self.upd_row.desc.setText(f"最新です({d.get('current', __version__)})。")
            self.upd_btn.setText("確認する")
            self.upd_btn.setObjectName("")
        self.upd_btn.style().unpolish(self.upd_btn)
        self.upd_btn.style().polish(self.upd_btn)
        self.upd_row.desc.setVisible(True)

    def _show_logos(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("サーバーソフトのロゴ")
        v = QVBoxLayout(d)
        v.setContentsMargins(20, 18, 20, 14)
        v.setSpacing(10)
        v.addWidget(
            _lb(
                "サーバーの種類を選ぶ画面で、そのソフトを指すためだけに使っています(MCSMのロゴとしては使いません)。"
                "ロゴはそれぞれの持ち主のものです。持ち主から希望があれば外します。",
                "Muted",
            )
        )
        rows = "".join(
            f"<tr><td style='padding:3px 18px 3px 0'><b>{k}</b></td><td style='padding:3px 0'>{o}</td></tr>" for k, o in LOGO_OWNERS
        )
        v.addWidget(QLabel(f"<table>{rows}</table>"))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("閉じる")
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        d.setMinimumWidth(460)
        d.exec()

    # ================= 切り替え・検索 =================
    def reload_fw_helper(self) -> None:
        def got(d: dict) -> None:
            self.fw_helper_row.available = bool(d.get("supported") and d.get("installed"))
            self._filter(self.search.text())

        self.ctl.call("GET", "/firewall/helper", on=got, on_err=lambda _e: None)

    def _remove_fw_helper(self) -> None:
        r = QMessageBox.question(
            self,
            "Windows ファイアウォールの手伝い役",
            "手伝い役を削除しますか?\nMCSM が作った Windows ファイアウォールのルールもすべて消えるので、外から入れなくなります"
            "(Windows の確認が出ます)。",
        )
        if r != QMessageBox.StandardButton.Yes:
            return
        self.fw_helper_btn.setEnabled(False)

        def done(_d: dict) -> None:
            self.fw_helper_btn.setEnabled(True)
            self.ctl.toast("手伝い役を削除しました")
            self.reload_fw_helper()

        def err(e) -> None:
            self.fw_helper_btn.setEnabled(True)
            self.ctl._show_error(e)

        self.ctl.call("DELETE", "/firewall/helper", on=done, on_err=err)

    def show_section(self, i: int) -> None:
        self._current = i
        if SECTIONS[i] == "基本設定":
            self.reload_fw_helper()
        if SECTIONS[i] == "Java":
            self.reload_java()
        self.search.blockSignals(True)
        self.search.clear()  # 項目を押したら検索はやめる
        self.search.blockSignals(False)
        self._filter("")

    def _filter(self, text: str) -> None:
        """検索中は、当てはまる行をすべての項目から出す。空なら選んでいる項目だけ。"""
        q = text.strip().lower()
        cur = getattr(self, "_current", 0)
        hits = 0
        for i, (sec, p) in enumerate(zip(self.sections, self.panels, strict=True)):
            n = p.filter(q)
            hits += n
            sec.setVisible(n > 0 if q else i == cur)
        self.no_hit.setVisible(bool(q) and hits == 0)
        # 検索中はどの項目も選んでいない見た目にする
        self.nav.setExclusive(not q)
        for i, b in enumerate(self.nav_btns):
            b.setChecked(not q and i == cur)
