"""プラグイン/Mod タブ(設計書 15-3)。入っているもの / 探して入れる。"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .job_dialog import run_job
from .widgets import Switch, card, label
from .worlds_tab import fmt_size

if TYPE_CHECKING:
    from .main_window import MainWindow


LOADER_LABELS = {"forge": "Forge", "neoforge": "NeoForge", "fabric": "Fabric"}
SOURCE_LABELS = {"modrinth": "Modrinth", "hangar": "Hangar", "poggit": "Poggit(保管庫)"}


class PluginsTab(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.items: list[dict] = []
        self.results: list[dict] = []
        self.offset = 0
        self.current: dict | None = None
        self.rel_data: dict = {}
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 12, 0, 0)
        v.setSpacing(10)
        self.items_all: list[dict] = []
        self.which = "plugins"  # ハイブリッド(Mohist・Arclight)は プラグイン / Mod を切り替える
        # 上: [プラグイン][Mod](ハイブリッドだけ)と Plugin/Modを追加(設計書 19-2)
        top = QHBoxLayout()
        from .settings_tab import _seg_button

        self.hy_seg = QWidget()
        hs = QHBoxLayout(self.hy_seg)
        hs.setContentsMargins(0, 0, 0, 0)
        hs.setSpacing(6)
        self.hy_btns: dict[str, QPushButton] = {}
        for key, text in (("plugins", "プラグイン(plugins)"), ("mods", "Mod(mods)")):
            b = _seg_button(text)
            b.setCheckable(True)
            b.setChecked(key == "plugins")
            b.clicked.connect(lambda _c=False, k=key: self.set_which(k))
            hs.addWidget(b)
            self.hy_btns[key] = b
        self.hy_seg.hide()
        top.addWidget(self.hy_seg)
        self.add_btn = QToolButton()
        self.add_btn.setText("+ Plugin/Modを追加")
        self.add_btn.setObjectName("AddBtn")
        self.add_btn.setStyleSheet(
            f"QToolButton#AddBtn{{background:{theme.ACCENT}; color:#06210f; font-weight:bold;"
            " border:none; border-radius:8px; padding:8px 16px}"
            "QToolButton#AddBtn::menu-indicator{image:none}"
        )
        self.add_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        add_menu = QMenu(self.add_btn)
        self.market_act = add_menu.addAction("探して入れる(Modrinth・Hangar)…", self.open_market)
        add_menu.addAction("ファイルから追加…", self._add_file)
        self.add_btn.setMenu(add_menu)
        top.addStretch(1)
        top.addWidget(self.add_btn)  # フィルター・並び替えの真上(右寄せ)
        v.addLayout(top)
        self.notice = label("", "Notice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        v.addWidget(self.notice)
        # 検索・フィルター・並び替え(入っているものに対して)
        tools = QHBoxLayout()
        self.filter_q = QLineEdit()
        self.filter_q.setPlaceholderText("Plugin/Modを検索")
        self.filter_q.setClearButtonEnabled(True)
        self.filter_q.textChanged.connect(self._apply_view)
        self.filter_kind = QComboBox()
        for t, k in (("すべて", "all"), ("有効だけ", "on"), ("無効だけ", "off")):
            self.filter_kind.addItem(f"フィルター: {t}", k)
        self.filter_kind.currentIndexChanged.connect(self._apply_view)
        self.sort_by = QComboBox()
        for t, k in (("名前順", "name"), ("ファイル名順", "file"), ("大きい順", "size")):
            self.sort_by.addItem(f"並び替え: {t}", k)
        self.sort_by.currentIndexChanged.connect(self._apply_view)
        tools.addWidget(self.filter_q, 1)
        tools.addWidget(self.filter_kind)
        tools.addWidget(self.sort_by)
        v.addLayout(tools)
        self.inst_empty = label("プラグインは入っていません。", "Muted")  # 検索欄のすぐ下
        v.addWidget(self.inst_empty)
        v.addWidget(self._build_installed(), 1)
        # 探して入れる画面は「追加」から開くダイアログ
        self.market = QDialog(self)
        self.market.setWindowTitle("Plugin/Modを探して入れる")
        self.market.resize(980, 640)
        mv = QVBoxLayout(self.market)
        mv.addWidget(self._build_search())

    # ================= 入っているもの =================
    def _build_installed(self) -> QWidget:
        """入っているもの: 見出し [有効|名前|バージョン|説明] とカードの一覧(上が有効、下が無効)。"""
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        self.list_head = QWidget()
        hh = QHBoxLayout(self.list_head)
        hh.setContentsMargins(*self._CARD_MARGINS)
        hh.setSpacing(self._CARD_SPACING)
        for text, width in (("有効", self._W_SWITCH), ("名前", self._W_NAME), ("バージョン", self._W_VER), ("説明", 0)):
            lb = label(text, "Muted")
            if width:
                lb.setFixedWidth(width)
            hh.addWidget(lb, 0 if width else 1)
        v.addWidget(self.list_head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea{background:transparent}")
        inner = QWidget()
        inner.setObjectName("PluginCards")
        inner.setStyleSheet("#PluginCards{background:transparent}")
        self.cards_lay = QVBoxLayout(inner)
        self.cards_lay.setContentsMargins(0, 0, 0, 0)
        self.cards_lay.setSpacing(6)
        self.cards_lay.addStretch(1)
        self.scroll.setWidget(inner)
        inner.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        inner.customContextMenuRequested.connect(lambda pos, i=inner: self._menu(None, i.mapToGlobal(pos)))
        v.addWidget(self.scroll, 1)
        self.cards: dict[str, QFrame] = {}
        self._selected_file: str | None = None
        return w

    # カードと見出しで同じ幅を使う(列がそろうように)
    _CARD_MARGINS = (14, 0, 14, 0)
    _CARD_SPACING = 16
    _W_SWITCH, _W_NAME, _W_VER = 48, 220, 110

    def _card(self, p: dict) -> QFrame:
        c = QFrame()
        c.setObjectName("PluginCard")
        c.setProperty("selected", False)
        c.setProperty("off", not p["enabled"])
        c.setMinimumHeight(56)
        h = QHBoxLayout(c)
        h.setContentsMargins(14, 8, 14, 8)
        h.setSpacing(self._CARD_SPACING)
        box = QWidget()
        box.setObjectName("SwitchBox")
        box.setFixedWidth(self._W_SWITCH)
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        sw = Switch()
        sw.setChecked(bool(p["enabled"]))
        sw.setToolTip("オンで有効、オフで無効(再起動で反映)")
        sw.setAccessibleName(f"{p['name'] or p['file']} を有効にする")
        sw.toggled.connect(lambda on, f=p["file"]: self._set_enabled(f, on))
        bl.addWidget(sw)
        bl.addStretch(1)
        c.switch = sw
        name = label(p["name"] or "(情報を読めません)", None)
        name.setObjectName("PluginName")
        name.setFixedWidth(self._W_NAME)
        name.setToolTip(f"{p['file']}  ({fmt_size(p['size'])})" + (f"\n作者: {', '.join(p['authors'])}" if p.get("authors") else ""))
        ver = label(p["version"] or "—", "Muted")
        ver.setFixedWidth(self._W_VER)
        desc_text = (p.get("description") or "").replace("\n", " ").strip() or "(説明はありません)"
        desc = label(desc_text, "Muted")
        desc.setToolTip(desc_text)
        desc.setMinimumWidth(80)
        desc.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # 長い説明は右で切る
        for wdg, st in ((box, 0), (name, 0), (ver, 0), (desc, 1)):
            h.addWidget(wdg, st)
        c.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        c.customContextMenuRequested.connect(lambda pos, f=p["file"], cc=c: self._menu(f, cc.mapToGlobal(pos)))
        c.mousePressEvent = lambda _e, f=p["file"]: self._select(f)
        return c

    def _section(self, text: str, on: bool) -> QLabel:
        lb = label(text, None)
        color = theme.ACCENT if on else theme.MUTED
        lb.setStyleSheet(f"color:{color}; font-weight:bold; background:transparent; padding:6px 4px 0 4px")
        return lb

    def _select(self, file: str | None) -> None:
        self._selected_file = file
        for f, c in self.cards.items():
            c.setProperty("selected", f == file)
            c.style().unpolish(c)
            c.style().polish(c)

    def _menu(self, file: str | None, gpos) -> None:
        """右クリック: 削除・フォルダ・再読み込み(有効/無効はカードのスイッチ)。"""
        m = QMenu(self)
        if file:
            self._select(file)
            m.addAction("削除…", self._delete)
            m.addSeparator()
        m.addAction(f"{self.folder_name} フォルダを開く", self._open_folder)
        m.addAction("再読み込み", self.reload)
        m.exec(gpos)

    def show_server(self, name: str | None) -> None:
        if name != self.name:
            if self.which != "plugins":  # 別のサーバー: プラグイン側から
                self.which = "plugins"
                for k, b in self.hy_btns.items():
                    b.setChecked(k == "plugins")
                self.set_kind("plugin")
            self.results, self.current = [], None
            self.res_list.clear() if hasattr(self, "res_list") else None
        self.name = name
        if name:
            self.reload()

    def _w(self, sep: str = "?") -> str:
        """ハイブリッドの Mod 側のときだけ付ける。"""
        return f"{sep}which=mods" if self.which == "mods" else ""

    def _wb(self, body: dict) -> dict:
        return {**body, "which": "mods"} if self.which == "mods" else body

    def set_which(self, which: str) -> None:
        for k, b in self.hy_btns.items():
            b.setChecked(k == which)
        if which == self.which:
            return
        self.which = which
        self.set_kind("mod" if which == "mods" else "plugin")
        self.results, self.current = [], None
        self.res_list.clear()
        self.reload()

    def reload(self) -> None:
        name = self.name
        if name:
            self.ctl.call("GET", f"/servers/{name}/plugins{self._w()}", on=lambda d: self._fill(name, d), on_err=self._err)

    def _fill(self, name: str, d: dict) -> None:
        if name != self.name:
            return
        self.items_all = d["plugins"]
        vanilla = d.get("vanilla")
        self.hy_seg.setVisible(bool(d.get("hybrid")))
        if not d.get("hybrid") and self.which != "plugins":
            self.which = "plugins"
        self.notice.setVisible(bool(vanilla) or not d.get("mc_version"))
        if vanilla:
            self.notice.setText("Vanilla はプラグインを使えません(Paper なら使えます)。")
        elif not d.get("mc_version"):
            self.notice.setText("このサーバーのバージョンが分からないため、検索ではバージョンで絞り込めません(取り込んだサーバーなど)。")
        self.add_btn.setEnabled(not vanilla)
        # 検索先: Java版は Modrinth(Hangar は Paper・Velocity・BungeeCord 用だけ)、PocketMine は Poggit の保管庫
        srcs = list(d.get("sources", ["modrinth"]))
        if "modrinth" in srcs and d.get("hangar", True):
            srcs.append("hangar")
        if [self.source.itemData(i) for i in range(self.source.count())] != srcs:
            self.source.blockSignals(True)
            self.source.clear()
            for k in srcs:
                self.source.addItem(SOURCE_LABELS[k], k)
            self.source.blockSignals(False)
            self.results, self.current = [], None
            self.res_list.clear()
        self.market_act.setVisible(bool(srcs))
        self.market_act.setText(
            "探して入れる(Poggit の保管庫)…"
            if srcs == ["poggit"]
            else f"探して入れる(Modrinth・{LOADER_LABELS.get(d.get('mod_loader'), '')})…"
            if self.which == "mods"
            else "探して入れる(Modrinth・Hangar)…"
        )
        poggit = srcs == ["poggit"]
        self.poggit_note.setVisible(poggit)
        self.sort.setItemText(1, "名前順" if poggit else "新しい順")
        self._apply_view()
        for wdg in (self.search_btn, self.query):
            wdg.setEnabled(not vanilla)

    def _apply_view(self, *_a) -> None:
        """検索・フィルター・並び替えをかけて表に出す。"""
        q = self.filter_q.text().strip().casefold()
        kind = self.filter_kind.currentData()
        rows = [
            p
            for p in self.items_all
            if (kind == "all" or (kind == "on") == bool(p["enabled"]))
            and (not q or q in f"{p['name'] or ''} {p['file']} {' '.join(p['authors'] or [])}".casefold())
        ]
        key = self.sort_by.currentData()
        if key == "size":
            rows.sort(key=lambda p: -(p.get("size") or 0))
        elif key == "file":
            rows.sort(key=lambda p: p["file"].casefold())
        else:
            rows.sort(key=lambda p: (p["name"] or p["file"]).casefold())
        on = [p for p in rows if p["enabled"]]
        off = [p for p in rows if not p["enabled"]]
        self.items = on + off  # 上が有効、下が無効
        while self.cards_lay.count() > 1:  # 最後の伸びしろ以外を消す
            it = self.cards_lay.takeAt(0)
            old = it.widget()
            if old is not None:
                old.hide()  # すぐ消す(deleteLater だけだと一瞬残る)
                old.setParent(None)
                old.deleteLater()
        self.cards = {}
        pos = 0
        for title, group, is_on in (("有効", on, True), ("無効", off, False)):
            if not group:
                continue
            self.cards_lay.insertWidget(pos, self._section(f"{title}({len(group)})", is_on))
            pos += 1
            for p in group:
                c = self._card(p)
                self.cards[p["file"]] = c
                self.cards_lay.insertWidget(pos, c)
                pos += 1
        if self._selected_file not in self.cards:
            self._selected_file = None
        self._select(self._selected_file)
        filtered = bool(q) or kind != "all"
        self.inst_empty.setText(f"条件に合う{self.word}はありません。" if filtered and self.items_all else f"{self.word}は入っていません。")
        self.inst_empty.setVisible(not self.items)
        self.list_head.setVisible(bool(self.items))
        self.scroll.setVisible(bool(self.items))
        self._update_buttons()

    def _update_buttons(self) -> None:
        pass  # ボタンは右クリックメニューに移した

    def open_market(self) -> None:
        self.market.show()
        self.market.raise_()

    def _sel(self) -> dict | None:
        return next((p for p in self.items if p["file"] == self._selected_file), None)

    # ---- プラグインサーバーか Mod サーバーか(設計書 19-2) ----
    word = "プラグイン"
    folder_name = "plugins"

    @staticmethod
    def kind_of(s: dict | None) -> str | None:
        """ "plugin" / "mod" / None(Vanilla などで使えない)。"""
        if not s:
            return None
        t = str((s.get("info") or {}).get("type") or "").lower()
        if t in ("vanilla", "bds"):  # 統合版公式のアドオンは今後対応
            return None
        if t in ("fabric", "legacy_fabric", "forge", "neoforge", "quilt"):
            return "mod"
        if t:
            return "plugin"
        from pathlib import Path

        d = Path(s.get("dir") or ".")  # 取り込んだサーバーなど: フォルダで見分ける
        if (d / "mods").is_dir() and not (d / "plugins").is_dir():
            return "mod"
        return "plugin"

    def set_kind(self, kind: str | None) -> None:
        if kind != "mod" and self.which == "mods":
            kind = "mod"
        self.word = "Mod" if kind == "mod" else "プラグイン"
        self.folder_name = "mods" if kind == "mod" else "plugins"
        self.add_btn.setText(f"+ {self.word}を追加")
        self.filter_q.setPlaceholderText(f"{self.word}を検索")
        self.market.setWindowTitle(f"{self.word}を探して入れる")

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "プラグイン", getattr(e, "message", str(e)))

    def _restart_note(self) -> str:
        return "(再起動で反映されます)" if self.ctl.servers.get(self.name or "", {}).get("state") == "RUNNING" else ""

    def _set_enabled(self, file: str, on: bool) -> None:
        p = next((x for x in self.items_all if x["file"] == file), None)
        if p is None or bool(p["enabled"]) == on:
            return
        self.ctl.call(
            "POST",
            f"/servers/{self.name}/plugins/toggle",
            self._wb({"file": file, "enabled": on}),
            on=lambda _d: (self.ctl.toast(("有効" if on else "無効") + "にしました" + self._restart_note()), self.reload()),
            on_err=lambda e: (self._err(e), self.reload()),
        )

    def _toggle(self) -> None:
        p = self._sel()
        if not p:
            return
        self.ctl.call(
            "POST",
            f"/servers/{self.name}/plugins/toggle",
            self._wb({"file": p["file"], "enabled": not p["enabled"]}),
            on=lambda _d: (self.ctl.toast(("有効" if not p["enabled"] else "無効") + "にしました" + self._restart_note()), self.reload()),
            on_err=self._err,
        )

    def _delete(self) -> None:
        p = self._sel()
        if not p:
            return
        if (
            QMessageBox.question(self, "プラグインを削除", f"{p['file']} を削除します(ごみ箱へ)。設定フォルダは残ります。")
            != QMessageBox.StandardButton.Yes
        ):
            return

        def err(e: Exception) -> None:
            if getattr(e, "code", "") == "no_trash":
                if (
                    QMessageBox.warning(
                        self,
                        "ごみ箱に移せません",
                        "完全に削除しますか?(元に戻せません)",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    == QMessageBox.StandardButton.Yes
                ):
                    self.ctl.call(
                        "POST",
                        f"/servers/{self.name}/plugins/delete",
                        self._wb({"file": p["file"], "permanent": True}),
                        on=lambda _d: self.reload(),
                    )
                return
            self._err(e)

        self.ctl.call(
            "POST", f"/servers/{self.name}/plugins/delete", self._wb({"file": p["file"]}), on=lambda _d: self.reload(), on_err=err
        )

    def _add_file(self) -> None:
        ext = (
            ".jar"
            if self.which == "mods"
            else ((self.ctl.servers.get(self.name or "", {}) or {}).get("kind") or {}).get("addon_ext") or ".jar"
        )
        f, _ = QFileDialog.getOpenFileName(self, f"{self.word}の{ext[1:]}", "", f"{ext[1:]} (*{ext})")
        if not f:
            return

        def ok(d: dict) -> None:
            if d.get("warning"):
                QMessageBox.information(self, "プラグイン", d["warning"])
            self.ctl.toast("追加しました" + self._restart_note())
            self.reload()

        self.ctl.call("POST", f"/servers/{self.name}/plugins/add", self._wb({"path": f}), on=ok, on_err=self._err)

    def _open_folder(self) -> None:
        s = self.ctl.servers.get(self.name or "")
        if not s:
            return
        path = os.path.join(s["dir"], self.folder_name)
        os.makedirs(path, exist_ok=True)
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    # ================= 探して入れる =================
    def _build_search(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        self.poggit_note = label(
            "Poggit は今は GitHub の保管庫(poggit/release-archive)だけになっていて、新しい更新はありません。"
            "このサーバーの PocketMine で動くバージョンだけを出し、Git のハッシュで確かめてから入れます。",
            "Notice",
        )
        self.poggit_note.setWordWrap(True)
        self.poggit_note.hide()
        v.addWidget(self.poggit_note)
        bar = QHBoxLayout()
        self.source = QComboBox()
        self.source.addItem("Modrinth", "modrinth")
        self.source.addItem("Hangar", "hangar")
        self.sort = QComboBox()
        self.sort.addItem("人気順", "downloads")
        self.sort.addItem("新しい順", "newest")
        self.query = QLineEdit()
        self.query.setPlaceholderText("プラグインを検索(空なら人気のもの)")
        self.query.returnPressed.connect(lambda: self._search(reset=True))
        self.search_btn = QPushButton("検索")
        self.search_btn.setObjectName("Primary")
        self.search_btn.clicked.connect(lambda: self._search(reset=True))
        bar.addWidget(self.source)
        bar.addWidget(self.query, 1)
        bar.addWidget(self.sort)
        bar.addWidget(self.search_btn)
        v.addLayout(bar)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.res_list = QListWidget()
        self.res_list.setStyleSheet(
            f"QListWidget{{background:{theme.INSET}; border:1px solid {theme.LINE}; border-radius:8px}} QListWidget::item{{padding:8px}}"
        )
        self.res_list.currentRowChanged.connect(self._pick)
        lv.addWidget(self.res_list, 1)
        self.more = QPushButton("もっと見る")
        self.more.clicked.connect(lambda: self._search(reset=False))
        self.more.hide()
        lv.addWidget(self.more)
        split.addWidget(left)
        det, dl = card()
        self.d_title = label("左の一覧から選んでください", "H2")
        self.d_title.setWordWrap(True)
        self.d_desc = label("", "Muted")
        self.d_desc.setWordWrap(True)
        dl.addWidget(self.d_title)
        dl.addWidget(self.d_desc)
        dl.addWidget(label("入れるバージョン", "Muted"))
        self.d_ver = QComboBox()
        self.d_ver.currentIndexChanged.connect(self._ver_changed)
        dl.addWidget(self.d_ver)
        self.d_note = label("", "Muted")
        self.d_note.setWordWrap(True)
        dl.addWidget(self.d_note)
        self.d_deps_box = QVBoxLayout()
        dl.addLayout(self.d_deps_box)
        dl.addStretch(1)
        row = QHBoxLayout()
        self.d_page = QPushButton("配布ページを開く")
        self.d_page.clicked.connect(lambda: self.current and QDesktopServices.openUrl(QUrl(self.current["page_url"])))
        self.d_install = QPushButton("入れる")
        self.d_install.setObjectName("Primary")
        self.d_install.clicked.connect(self._install)
        row.addWidget(self.d_page)
        row.addStretch(1)
        row.addWidget(self.d_install)
        dl.addLayout(row)
        self.d_install.setEnabled(False)
        self.d_page.setEnabled(False)
        split.addWidget(det)
        split.setSizes([420, 520])
        v.addWidget(split, 1)
        return w

    def _search(self, reset: bool) -> None:
        if not self.name:
            return
        if reset:
            self.offset = 0
            self.results = []
            self.res_list.clear()
        src, q, sort = self.source.currentData(), self.query.text().strip(), self.sort.currentData()
        self.search_btn.setEnabled(False)
        name = self.name

        def got(d: dict) -> None:
            self.search_btn.setEnabled(True)
            if name != self.name:
                return
            for r in d["results"]:
                self.results.append(r)
                dl = f"{r['downloads']:,}"
                it = QListWidgetItem(
                    f"{r['title']}{' (導入済み)' if r.get('installed') else ''}\n{r['author']} ・ {dl} DL\n{r['description'][:90]}"
                )
                self.res_list.addItem(it)
            self.offset += len(d["results"])
            self.more.setVisible(len(d["results"]) >= 20)
            if not self.results:
                self.res_list.addItem("見つかりませんでした(このサーバーのバージョンに対応したものだけを出しています)")

        def err(e: Exception) -> None:
            self.search_btn.setEnabled(True)
            self._err(e)

        self.ctl.call(
            "GET",
            f"/servers/{name}/market/search?source={src}&q={QUrl.toPercentEncoding(q).data().decode()}&sort={sort}&offset={self.offset}{self._w('&')}",
            on=got,
            on_err=err,
        )

    def _pick(self, row: int) -> None:
        if row < 0 or row >= len(self.results):
            return
        p = self.results[row]
        self.current = p
        self.d_title.setText(p["title"])
        self.d_desc.setText(p["description"])
        self.d_page.setEnabled(True)
        self.d_install.setEnabled(False)
        self.d_ver.clear()
        self.d_ver.addItem("バージョンを調べています…")
        self._clear_deps()
        name = self.name

        def got(d: dict) -> None:
            if self.current is not p or name != self.name:
                return
            self.rel_data = d
            self.d_ver.clear()
            if not d["releases"]:
                self.d_ver.addItem("対応するバージョンがありません")
                self.d_note.setText(f"このサーバーのバージョン({d.get('mc_version') or '不明'})に対応したバージョンがありません。")
                return
            best = d["best"]
            for i, r in enumerate(d["releases"]):
                tag = "" if r["stable"] else "(開発版)"
                rec = "(おすすめ)" if best and r["version"] == best["version"] else ""
                self.d_ver.addItem(f"{r['version']}{tag}{rec}", i)
            if best:
                self.d_ver.setCurrentIndex([r["version"] for r in d["releases"]].index(best["version"]))
            self._ver_changed()

        self.ctl.call(
            "GET", f"/servers/{name}/market/releases?source={p['source']}&project_id={p['id']}{self._w('&')}", on=got, on_err=self._err
        )

    def _clear_deps(self) -> None:
        while self.d_deps_box.count():
            it = self.d_deps_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.dep_checks: list[tuple[QCheckBox, dict]] = []

    def _ver_changed(self, *_a) -> None:
        idx = self.d_ver.currentData()
        if idx is None or not self.rel_data.get("releases"):
            return
        r = self.rel_data["releases"][idx]
        self._clear_deps()
        if not r["installable"]:
            self.d_note.setText(
                "このバージョンはファイルが外部サイトにあるため、自動では入れられません。「配布ページを開く」から入れてください。"
            )
            self.d_install.setEnabled(False)
            return
        self.d_note.setText(f"ファイル: {r['filename']}" + ("" if r["stable"] else "\n開発版です。不安定な場合があります。"))
        self.d_install.setEnabled(True)
        deps = [d for d in r["dependencies"] if d.get("id")]
        if deps:
            self.d_deps_box.addWidget(label("前提プラグイン(一緒に入れる)", "Muted"))
        for d in deps:
            cb = QCheckBox(f"{d['title']}" + ("(必須)" if d["required"] else "(任意)"))
            cb.setChecked(d["required"])
            if d["source"] == "hangar":
                cb.setChecked(False)
                cb.setEnabled(False)
                cb.setText(f"{d['title']}" + ("(必須・手動で入れてください)" if d["required"] else "(任意)"))
            self.d_deps_box.addWidget(cb)
            self.dep_checks.append((cb, d))

    def _install(self) -> None:
        p = self.current
        idx = self.d_ver.currentData()
        if not p or idx is None:
            return
        r = self.rel_data["releases"][idx]
        targets = [{"source": p["source"], "id": p["id"], "title": p["title"], "version": r["version"]}]
        for cb, d in getattr(self, "dep_checks", []):
            if cb.isChecked() and cb.isEnabled():
                targets.append({"source": d["source"], "id": d["id"], "title": d["title"]})
        names = "\n".join("・" + (t["title"] or t["id"]) for t in targets)
        if QMessageBox.question(self, "プラグインを入れる", f"次のプラグインを入れます。\n{names}") != QMessageBox.StandardButton.Yes:
            return
        name = self.name

        def go() -> None:
            self.ctl.call(
                "POST",
                f"/servers/{name}/market/install",
                self._wb({"targets": targets}),
                on=lambda d: run_job(self.ctl, "プラグインの導入", d["job"], lambda _j: self.reload(), retry=go),
                on_err=self._err,
            )

        go()
