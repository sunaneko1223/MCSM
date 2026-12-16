"""ページ(サーバー一覧・サーバー詳細・アプリ設定)。データの持ち主は MainWindow(ctl)。"""

from __future__ import annotations

import datetime as _dt
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import ConsoleView, StatCell, StatePill, card, label, mem_pair

if TYPE_CHECKING:
    from .main_window import MainWindow

RUNNING_LIKE = ("STARTING", "RUNNING", "STOPPING", "ORPHAN")


def fmt_uptime(started_at: float | None) -> str:
    if not started_at:
        return "—"
    s = max(0, int(time.time() - started_at))
    h, m = divmod(s // 60, 60)
    return f"{h}時間{m}分" if h else f"{m}分{s % 60}秒"


def fmt_mem(mb: int | None) -> str:
    if mb is None:
        return "—"
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb} MB"


# ---------------- サーバー一覧 ----------------
class ServerListPage(QWidget):
    COLS = ("状態", "名前", "ポート", "メモリ", "説明・フォルダ", "操作")

    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self._infos: dict[str, QLabel] = {}  # カード表示のメモリの欄(書き換え用)
        self.ctl = ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(label("サーバー一覧", "Title"))
        self.summary = label("", "Muted")
        titles.addWidget(self.summary)
        head.addLayout(titles, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("名前で検索")
        self.search.setFixedWidth(220)
        self.search.addAction(theme.icon("search", size=32), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(lambda _t: self.refresh())
        head.addWidget(self.search)
        imp = QPushButton("インポート")
        imp.setToolTip("すでにあるサーバーのフォルダを登録します")
        imp.clicked.connect(ctl.import_server)
        head.addWidget(imp)
        create = QPushButton("+ サーバーを作成")
        create.setObjectName("Primary")
        create.clicked.connect(ctl.open_create)
        head.addWidget(create)
        # 表示の切り替え(グリッド / リスト)。前回の選び方を覚えておく
        self.view_group = QButtonGroup(self)
        seg = QHBoxLayout()
        seg.setSpacing(0)
        for i, (text, tip) in enumerate((("▦", "グリッドで表示"), ("☰", "リストで表示"))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName("ViewSeg")
            b.setProperty("pos", "left" if i == 0 else "right")
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            self.view_group.addButton(b, i)
            seg.addWidget(b)
        head.addLayout(seg)
        lay.addLayout(head)
        self.view = QSettings("MCSM", "MCSM").value("ui/server_view", "list", type=str)
        self.view_group.button(0 if self.view == "grid" else 1).setChecked(True)
        self.view_group.idClicked.connect(self._set_view)

        self.grid_area = QScrollArea()
        self.grid_area.setWidgetResizable(True)
        self.grid_area.setFrameShape(QFrame.Shape.NoFrame)
        gh = QWidget()
        gh.setObjectName("GridHost")
        gh.setStyleSheet("#GridHost{background:transparent}")
        self.grid = QGridLayout(gh)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.grid_area.setWidget(gh)
        lay.addWidget(self.grid_area, 1)

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 160)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 280)
        self.table.verticalHeader().setDefaultSectionSize(56)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._open_row(r))
        lay.addWidget(self.table, 1)
        self.empty = label(
            "まだサーバーがありません。「+ サーバーを作成」から作るか、「インポート」で既存のサーバーを登録してください。", "Muted"
        )
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.empty)

    def _set_view(self, i: int) -> None:
        self.view = "grid" if i == 0 else "list"
        QSettings("MCSM", "MCSM").setValue("ui/server_view", self.view)
        self.refresh()

    def _run_button(self, s: dict) -> QPushButton:
        allowed = set(s["allowed_actions"])
        if "start" in allowed or s.get("missing"):
            b = QPushButton("起動")
            b.setObjectName("Primary")
            b.setEnabled("start" in allowed)
            b.clicked.connect(lambda _=False, n=s["name"]: self.ctl.action(n, "start"))
        else:
            b = QPushButton("停止")
            b.setEnabled("stop" in allowed)
            b.clicked.connect(lambda _=False, n=s["name"]: self.ctl.action(n, "stop"))
        if s.get("missing"):
            b.setToolTip("サーバーのフォルダが見つかりません")
        return b

    def _del_button(self, s: dict) -> QPushButton:
        b = QPushButton("削除")
        b.setObjectName("Danger")
        if s.get("missing"):
            b.setToolTip("フォルダが見つからないので、一覧から外します")
        else:
            b.setEnabled(s["state"] in ("STOPPED", "CRASHED"))
            b.setToolTip("サーバーをフォルダごと削除します(止まっているときだけ)")
        b.clicked.connect(lambda _=False, n=s["name"]: self.ctl.delete_from_list(n))
        return b

    def _pill(self, s: dict) -> StatePill:
        pill = StatePill()
        pill.set_state(s["state"])
        if s.get("missing"):
            pill.setText("フォルダなし")
            pill.setStyleSheet(theme.pill_style("CRASHED"))
            pill.setToolTip(f"フォルダが見つかりません: {s['dir']}")
        return pill

    def _grid_card(self, s: dict) -> QFrame:
        c = QFrame()
        c.setObjectName("ServerCard")
        c.setFixedSize(300, 190)
        v = QVBoxLayout(c)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        top = QHBoxLayout()
        icon = QLabel()
        icon.setFixedSize(48, 48)
        icon.setScaledContents(True)
        icon.setPixmap(self.ctl.server_pixmap(s["name"]))
        top.addWidget(icon)
        names = QVBoxLayout()
        names.setSpacing(2)
        nm = label(s["name"], None)
        nm.setStyleSheet("font-weight:bold; font-size:12pt; background:transparent")
        names.addWidget(nm)
        names.addWidget(self._pill(s), 0, Qt.AlignmentFlag.AlignLeft)
        top.addLayout(names, 1)
        v.addLayout(top)
        info = label(f"ポート {s.get('port') or '—'} ・ メモリ {fmt_mem(s.get('mem_mb'))}", "Muted")
        self._infos[s["name"]] = info
        v.addWidget(info)
        d = label(s.get("description") or s["dir"], "Muted")
        d.setToolTip(s["dir"])
        d.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        v.addWidget(d)
        v.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self._run_button(s))
        o = QPushButton("開く")
        o.clicked.connect(lambda _=False, n=s["name"]: self.ctl.open_server(n))
        row.addWidget(o)
        row.addWidget(self._del_button(s))
        v.addLayout(row)
        c.mouseDoubleClickEvent = lambda _e, n=s["name"]: self.ctl.open_server(n)
        for lb in c.findChildren(QLabel):
            lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        return c

    def _open_row(self, row: int) -> None:
        it = self.table.item(row, 1)
        if it:
            self.ctl.open_server(it.text())

    def refresh(self) -> None:
        servers = list(self.ctl.servers.values())
        running = sum(1 for s in servers if s["state"] == "RUNNING")
        self.summary.setText(f"{len(servers)}台 ・ 稼働中 {running}台")
        q = self.search.text().strip().lower()
        shown = [s for s in servers if q in s["name"].lower()]
        self._infos = {}
        while self.grid.count():
            it = self.grid.takeAt(0)
            old = it.widget()
            if old is not None:
                old.hide()
                old.setParent(None)
                old.deleteLater()
        if self.view == "grid":
            cols = max(1, (self.grid_area.viewport().width() + 14) // (300 + 14))
            for i, s in enumerate(shown):
                card_w = self._grid_card(s)
                self.grid.addWidget(card_w, i // cols, i % cols)
                card_w.show()
        self.table.setRowCount(len(shown))
        for r, s in enumerate(shown):
            pill = self._pill(s)
            w = QWidget()
            w.setObjectName("Cell")
            w.setStyleSheet("#Cell{background:transparent}")
            hl = QHBoxLayout(w)
            hl.setContentsMargins(8, 0, 8, 0)
            hl.addWidget(pill)
            hl.addStretch(1)
            self.table.setCellWidget(r, 0, w)
            name = QTableWidgetItem(s["name"])
            if s["state"] == "CRASHED" and s.get("last_exit_code") is not None:
                name.setToolTip(f"予期せず終了しました(終了コード {s['last_exit_code']})")
            self.table.setItem(r, 1, name)
            self.table.setItem(r, 2, QTableWidgetItem(str(s.get("port") or "—")))
            self.table.setItem(r, 3, QTableWidgetItem(fmt_mem(s.get("mem_mb"))))
            d = QTableWidgetItem(s.get("description") or s["dir"])
            d.setToolTip(s["dir"])
            if not s.get("description"):
                d.setForeground(Qt.GlobalColor.gray)
            self.table.setItem(r, 4, d)
            ops = QWidget()
            ops.setObjectName("Cell")
            ops.setStyleSheet("#Cell{background:transparent}")
            ol = QHBoxLayout(ops)
            ol.setContentsMargins(4, 0, 8, 0)
            b = self._run_button(s)
            o = QPushButton("開く")
            o.clicked.connect(lambda _=False, n=s["name"]: self.ctl.open_server(n))
            ol.addWidget(b)
            ol.addWidget(o)
            ol.addWidget(self._del_button(s))
            self.table.setCellWidget(r, 5, ops)
        self.table.setVisible(bool(servers) and self.view == "list")
        self.grid_area.setVisible(bool(servers) and self.view == "grid")
        self.empty.setVisible(not servers)

    def update_mem(self, s: dict) -> None:
        """メモリの数字だけを書き換える(2秒ごとに一覧を全部作り直すと重いので)。"""
        text = fmt_mem(s.get("mem_mb"))
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 1)
            if it is not None and it.text() == s["name"]:
                self.table.setItem(r, 3, QTableWidgetItem(text))
        info = self._infos.get(s["name"])
        if info is not None:
            info.setText(f"ポート {s.get('port') or '—'} ・ メモリ {text}")

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.view == "grid":
            self.refresh()


class OnlineSidePanel(QFrame):
    """コンソールの右のプレイヤーリスト(設計書 19-2)。右クリックで OP・キック・BAN。"""

    def __init__(self, page: ServerDetailPage) -> None:
        super().__init__()
        self.page = page
        self.setObjectName("Card")
        self.setMinimumWidth(180)
        self.setMaximumWidth(320)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 12, 12, 12)
        self.title = label("プレイヤーリスト", "H2")
        self.setToolTip("名前を右クリックで OP・キック・BAN")
        v.addWidget(self.title)
        self.list = QListWidget()
        self.list.setStyleSheet("QListWidget{background:transparent; border:none} QListWidget::item{padding:6px 4px}")
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        v.addWidget(self.list, 1)
        self.empty = label("", "Muted")
        self.empty.setWordWrap(True)
        v.addWidget(self.empty)
        self._names: list[str] = []

    def set_names(self, names: list[str], running: bool) -> None:
        self.title.setText(f"プレイヤーリスト({len(names)}人)" if running else "プレイヤーリスト")
        if names != self._names:
            self._names = list(names)
            self.list.clear()
            self.list.addItems(names)
        self.empty.setText("" if names else ("まだ誰もいません" if running else "サーバーは止まっています"))

    def _menu(self, pos) -> None:
        it = self.list.itemAt(pos)
        if it is not None:
            self.page.players_tab.open_player_menu(it.text(), self.list.mapToGlobal(pos))


# ---------------- サーバー詳細 ----------------
class ServerDetailPage(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # 一番上: サーバータブ(設計書 19-1)。その下に [アイコン][サーバー名] ……… [起動/停止][…]
        tabrow = QWidget()
        tabrow.setObjectName("TabRow")
        tabrow.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        tabrow.setStyleSheet(f"#TabRow{{background:{theme.PANEL}}}")
        tr = QHBoxLayout(tabrow)
        tr.setContentsMargins(12, 8, 12, 0)  # 下は0: 選んだタブが下の画面とつながる
        tr.setSpacing(8)
        tr.addWidget(self.ctl.tabbar, 1)
        self.run_btn = QPushButton("起動")
        self.run_btn.setObjectName("RunBtn")
        self.run_btn.clicked.connect(self._run_clicked)
        self.more = QToolButton()
        self.more.setObjectName("More")
        self.more.setText("…")
        self.more.setToolTip("その他の操作(再起動・強制終了など)")
        self.more.setAccessibleName("その他の操作")
        self.more.setFixedSize(40, 36)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.more)
        self.act_restart = menu.addAction("再起動", lambda: self.ctl.action(self.name, "restart"))
        self.act_kill = menu.addAction("強制終了…", lambda: self.ctl.kill(self.name))
        menu.addSeparator()
        menu.addAction("フォルダを開く", lambda: self.ctl.open_folder(self.name))
        menu.addSeparator()
        self.act_remove = menu.addAction("登録を解除(ファイルは残す)…", lambda: self.ctl.remove_server(self.name))
        self.act_delete = menu.addAction("サーバーを削除(フォルダごと)…", lambda: self.ctl.delete_server(self.name))
        self.more.setMenu(menu)
        outer.addWidget(tabrow)

        self.head = QWidget()
        hd = QHBoxLayout(self.head)
        hd.setContentsMargins(24, 12, 24, 0)
        hd.setSpacing(12)
        self.head_icon = QLabel()
        self.head_icon.setFixedSize(48, 48)
        self.head_icon.setScaledContents(True)
        self.head_name = label("", None)
        self.head_name.setStyleSheet("font-size:18pt; font-weight:bold; background:transparent")
        self.head_state = label("", "Muted")
        hd.addWidget(self.head_icon)
        hd.addWidget(self.head_name)
        hd.addWidget(self.head_state)
        hd.addStretch(1)
        hd.addWidget(self.run_btn)
        hd.addWidget(self.more)
        outer.addWidget(self.head)

        self.placeholder = label("サーバーがありません。サーバー一覧から作成してください。", None)
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setStyleSheet(
            f"background:{theme.CARD}; border:1px solid {theme.MCSM_COLOR}; border-radius:10px; padding:22px 30px; color:{theme.TEXT}"
        )
        ph = QHBoxLayout()
        ph.addStretch(1)
        ph.addWidget(self.placeholder)
        ph.addStretch(1)
        self.ph_box = QWidget()
        pv = QVBoxLayout(self.ph_box)
        pv.addStretch(1)
        pv.addLayout(ph)
        pv.addStretch(1)
        outer.addWidget(self.ph_box, 1)

        self.body = QWidget()
        outer.addWidget(self.body, 1)
        lay = QVBoxLayout(self.body)
        lay.setContentsMargins(24, 12, 24, 18)
        lay.setSpacing(10)

        self.notice = label("", "Notice")
        self.notice.setWordWrap(True)
        self.notice.hide()
        lay.addWidget(self.notice)
        # 統合版公式: 新しいバージョンのお知らせ
        self.upd_box = QFrame()
        self.upd_box.setObjectName("ClientCard")
        uh = QHBoxLayout(self.upd_box)
        uh.setContentsMargins(16, 10, 16, 10)
        uv = QVBoxLayout()
        uv.setSpacing(2)
        self.upd_title = label("", "RowTitle")
        self.upd_desc = label(
            "統合版は、クライアントとサーバーのバージョンが違うと入れません。"
            "スマホ・Switch などが自動で更新されたら、サーバーも合わせてください。",
            "Muted",
        )
        self.upd_desc.setWordWrap(True)
        uv.addWidget(self.upd_title)
        uv.addWidget(self.upd_desc)
        uh.addLayout(uv, 1)
        later = QPushButton("あとで")
        later.clicked.connect(self._upd_later)
        uh.addWidget(later)
        self.upd_btn = QPushButton("アップデートする")
        self.upd_btn.setObjectName("Primary")
        self.upd_btn.clicked.connect(self._upd_run)
        uh.addWidget(self.upd_btn)
        self.upd_box.hide()
        self._upd: dict = {}
        self._upd_skip: set[tuple[str, str]] = set()
        lay.addWidget(self.upd_box)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_overview(), "ダッシュボード")
        self.console = ConsoleView()
        self.console.send.connect(lambda t: self.ctl.send_command(self.name, t))
        self.side_players = OnlineSidePanel(self)  # 画面には出さない(プレイヤー欄はなくした)。人数の管理にだけ使う
        self.side_players.hide()
        self.tabs.addTab(self.console, "コンソール")
        from .backups_tab import BackupsTab
        from .players_tab import PlayersTab
        from .plugins_tab import PluginsTab
        from .settings_tab import SettingsTab
        from .worlds_tab import WorldsTab

        self.players_tab = PlayersTab(self.ctl)
        self.tabs.addTab(self.players_tab, "プレイヤー")
        self.worlds_tab = WorldsTab(self.ctl)
        self.tabs.addTab(self.worlds_tab, "ワールド")
        self.plugins_tab = PluginsTab(self.ctl)
        self.plugins_index = self.tabs.addTab(self.plugins_tab, "プラグイン")
        from .addon_tab import AddonTab

        self.addon_tab = AddonTab(self.ctl)
        self.addon_index = self.tabs.addTab(self.addon_tab, "Addon")
        self.tabs.setTabVisible(self.addon_index, False)
        self.backups_tab = BackupsTab(self.ctl)
        self.tabs.addTab(self.backups_tab, "バックアップ")
        from .schedule_tab import ScheduleTab

        self.schedule_tab = ScheduleTab(self.ctl)
        self.tabs.addTab(self.schedule_tab, "スケジュール")
        self.settings_tab = SettingsTab(self.ctl)
        self.settings_index = self.tabs.addTab(self.settings_tab, "設定")
        self._prev_tab = 0
        self._guard = False
        self.tabs.currentChanged.connect(self._tab_switch)
        self.show_server(None)

    def _run_clicked(self) -> None:
        s = self.ctl.servers.get(self.name or "")
        if not s:
            return
        allowed = set(s["allowed_actions"])
        self.ctl.action(self.name, "start" if "start" in allowed else "stop")

    def _tab_switch(self, idx: int) -> None:
        """設定タブから離れるとき、未保存の変更があれば確認する。"""
        if self._guard:
            return
        if self._prev_tab == self.settings_index and idx != self.settings_index and not self.settings_tab.confirm_leave():
            self._guard = True
            self.tabs.setCurrentIndex(self.settings_index)
            self._guard = False
            return
        self._prev_tab = idx
        w = self.tabs.widget(idx)
        if w in (self.worlds_tab, self.backups_tab, self.plugins_tab, self.addon_tab, self.schedule_tab) and self.name:
            w.reload()  # 開くたびに最新に

    def confirm_leave(self) -> bool:
        return self.settings_tab.confirm_leave() if self.name else True

    def _build_overview(self) -> QWidget:
        """ダッシュボード: [CPU | メモリ | 稼働時間 | 参加方法(IP)](2段分の高さ) → モニター(メモリ / CPU / プレイヤー)。"""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        strip, sl = card()
        sl.setContentsMargins(4, 18, 12, 18)
        row = QHBoxLayout()
        row.setSpacing(0)
        self.st_cpu = StatCell("CPU")
        self.st_mem = StatCell("メモリ")
        self.st_up = StatCell("稼働時間")
        self.st_players = StatCell("プレイヤー人数")  # 画面には出さない(人数はモニターの「プレイヤー」とコンソールで見る)
        ip = QWidget()
        il = QVBoxLayout(ip)
        il.setContentsMargins(18, 0, 0, 0)
        il.setSpacing(6)
        il.addWidget(label("参加方法(IP)", "Muted"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        self.conn: dict[str, QLabel] = {}
        tips = {
            "LAN": "同じネットワーク(家のWi-Fiなど)の人向け",
            "IPv4": "外のネットワークの人向け。ポートが開いているとき(設定 → ポート)だけ出ます",
            "IPv6": "外のネットワークの人向け(IPv6が使える回線同士)。ポートが開いているとき(設定 → ポート)だけ出ます",
        }
        for r, kind in enumerate(("LAN", "IPv4", "IPv6")):
            k = label(kind, None)
            k.setStyleSheet(f"color:{theme.MUTED}; font-weight:bold; background:transparent")
            k.setToolTip(tips[kind])
            v = label("—", None)
            v.setStyleSheet("font-family:'JetBrains Mono',Consolas,monospace; font-size:12pt; font-weight:bold; background:transparent")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setToolTip(tips[kind])
            b = QPushButton("コピー")
            b.setStyleSheet("padding:2px 10px; min-height:0")
            b.clicked.connect(lambda _c=False, lbl=v, kd=kind: self._copy_addr(kd, lbl.text()))
            grid.addWidget(k, r, 0)
            grid.addWidget(v, r, 1)
            grid.addWidget(b, r, 2)
            self.conn[kind] = v
        grid.setColumnStretch(3, 1)
        il.addLayout(grid)
        self.conn_lan = self.conn["LAN"]
        for k, c in enumerate((self.st_cpu, self.st_mem, self.st_up, ip)):
            if k:
                sep = QFrame()
                sep.setFixedWidth(1)
                sep.setStyleSheet(f"background:{theme.LINE}")
                row.addWidget(sep)
            row.addWidget(c, 2 if c is ip else 1)
        sl.addLayout(row)
        lay.addWidget(strip)

        mon, ml = card()
        head = QHBoxLayout()
        head.addWidget(label("モニター", "H2"))
        head.addSpacing(12)
        from .settings_tab import _seg_button

        self.mon_group = QButtonGroup(self)
        self.mon_group.setExclusive(True)
        for k, t in enumerate(self.MON_KINDS):
            b = _seg_button(t)
            self.mon_group.addButton(b, k)
            head.addWidget(b)
        self.mon_group.button(0).setChecked(True)
        head.addStretch(1)
        self.mon_range_group = QButtonGroup(self)
        self.mon_range_group.setExclusive(True)
        for k, (key, t) in enumerate(self.MON_RANGES):
            b = _seg_button(t)
            b.setProperty("range", key)
            self.mon_range_group.addButton(b, k)
            head.addWidget(b)
        self.mon_range_group.button(1).setChecked(True)  # 1時間
        ml.addLayout(head)
        cur = QHBoxLayout()
        cur.setSpacing(10)
        self.mon_now = QLabel("—")
        self.mon_now.setStyleSheet("font-size:20pt; font-weight:bold; background:transparent")
        cur.addWidget(self.mon_now)
        self.mon_sub = label("", "Muted")
        cur.addWidget(self.mon_sub, 1)
        ml.addLayout(cur)
        from .charts import LineChart

        self.chart = LineChart()
        ml.addWidget(self.chart, 1)
        self._mon_data: dict | None = None
        self._mon_at = 0.0
        self._mon_for = ""
        self.mon_group.idClicked.connect(lambda _k: self._mon_draw())
        self.mon_range_group.idClicked.connect(lambda _k: self._mon_fetch(force=True))
        lay.addWidget(mon, 1)
        return w

    MON_KINDS = ("メモリ", "CPU", "プレイヤー", "TPS")
    MON_RANGES = (("600", "10分"), ("3600", "1時間"), ("86400", "24時間"), ("start", "起動してから"))
    RANGE_WORDS = {"600": "この10分", "3600": "この1時間", "86400": "この24時間", "start": "起動してから"}

    def _mon_range(self) -> str:
        return self.mon_range_group.checkedButton().property("range")

    def _mon_fetch(self, force: bool = False) -> None:
        name = self.name
        if not name:
            return
        if not force and name == self._mon_for and time.monotonic() - self._mon_at < 10:
            return
        self._mon_at = time.monotonic()
        rng = self._mon_range()

        def got(d: dict) -> None:
            if name != self.name or rng != self._mon_range():
                return
            self._mon_for = name
            self._mon_data = d
            self._mon_draw()

        self.ctl.call("GET", f"/servers/{name}/metrics?range={rng}", on=got, on_err=lambda _e: None)

    def _mon_draw(self) -> None:
        d = self._mon_data
        if not d:
            return
        k = self.mon_group.checkedId()
        pts = d.get("points") or []
        summ = (d.get("summary") or {}) if d.get("summary") else {}
        words = self.RANGE_WORDS[self._mon_range()]
        empty = "サーバーが止まっています" if self._mon_range() == "start" and not d.get("running") else "まだ記録がありません"
        col = {0: 2, 1: 1, 2: 3, 3: 4}[k]
        series = [(p[0], p[col]) for p in pts]
        sm = summ.get(("mem_mb", "cpu", "players", "tps")[k])
        if k == 0:  # メモリ(GB)
            xmx = d.get("xmx_mb") or 0
            need = max([xmx, *(v for _t, v in series if v is not None)]) / 1024
            top = max(4, 4 * -(-need // 4)) * 1024

            def gb(v: float) -> str:
                return f"{v / 1024:.1f}".rstrip("0").rstrip(".")

            self.chart.set_data(
                series,
                d["t0"],
                d["t1"],
                y_max=top,
                limit=xmx or None,
                limit_label=f"最大 {gb(xmx)} GB(-Xmx)",
                unit=" GB",
                fmt=gb,
                empty_text=empty,
            )

            def mb(v: float) -> str:  # 1GB 未満は MB で出す
                return fmt_mem(round(v)).replace(".0 GB", " GB")

            self.mon_now.setText(mb(sm["now"]) if sm else "—")
            self.mon_sub.setText(f"/ 最大 {mb(xmx)} ・ 平均 {mb(sm['avg'])} ・ いちばん多い {mb(sm['max'])}({words})" if sm else "")
        elif k == 1:  # CPU(PC全体に対する%)
            self.chart.set_data(series, d["t0"], d["t1"], y_max=100, unit="%", color="#f59e0b", empty_text=empty)
            self.mon_now.setText(f"{sm['now']:.0f}%" if sm else "—")
            self.mon_sub.setText(f"PC全体に対して ・ 平均 {sm['avg']:.0f}% ・ いちばん高い {sm['max']:.0f}%({words})" if sm else "")
        elif k == 2:  # プレイヤー
            hi = max([5, *(v for _t, v in series if v is not None)])
            self.chart.set_data(series, d["t0"], d["t1"], y_max=4 * -(-hi // 4), unit="人", color="#a78bfa", empty_text=empty)
            self.mon_now.setText(f"{sm['now']:.0f}人" if sm else "—")
            self.mon_sub.setText(f"平均 {sm['avg']:.1f}人 ・ いちばん多い {sm['max']:.0f}人({words})" if sm else "")
        else:  # TPS
            if not d.get("tps_supported"):
                empty = "このサーバーでは TPS を取れません(プロキシ、1.20.2 以前の Vanilla・Fabric など)"
                series = []
            self.chart.set_data(
                series,
                d["t0"],
                d["t1"],
                y_max=20,
                limit=20,
                limit_label="20(正常)",
                fmt=lambda v: f"{v:.0f}",
                color="#60a5fa",
                empty_text=empty,
            )
            self.mon_now.setText(f"{sm['now']:.1f}" if sm and series else "—")
            self.mon_sub.setText(
                f"TPS ・ 平均 {sm['avg']:.1f} ・ いちばん低い {sm['min']:.1f}({words}) ・ 20 が正常" if sm and series else ""
            )

    # ---- 表示 ----
    # ---- 統合版公式のアップデート ----
    def load_update(self, force: bool = False) -> None:
        name = self.name
        s = self.ctl.servers.get(name or "") or {}
        if (s.get("kind") or {}).get("key") != "bds":
            self.upd_box.hide()
            return

        def got(d: dict) -> None:
            if name != self.name:
                return
            self._upd = d
            show = bool(d.get("available")) and (name, d.get("latest")) not in self._upd_skip
            self.upd_box.setVisible(show)
            self.upd_title.setText(f"新しいバージョンがあります: {d.get('latest')}(今は {d.get('current')})")
            self.upd_btn.setEnabled(not d.get("updating"))
            self.upd_btn.setText("アップデートしています…" if d.get("updating") else "アップデートする")

        self.ctl.call(
            "GET", f"/servers/{name}/bds-update" + ("?force=true" if force else ""), on=got, on_err=lambda _e: self.upd_box.hide()
        )

    def _upd_later(self) -> None:
        self._upd_skip.add((self.name, self._upd.get("latest")))
        self.upd_box.hide()

    def _upd_run(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        from .job_dialog import run_job

        name, d = self.name, self._upd
        n = int(d.get("online") or 0)
        q = (
            f"{n} 人が遊んでいます。止めて {d.get('latest')} にアップデートしてもいいですか?"
            if n
            else f"{d.get('latest')} にアップデートします。先にバックアップを作り、"
            + ("サーバーを止めて入れ替えてから、起動し直します。" if d.get("running") else "入れ替えます。")
        )
        if QMessageBox.question(self, "アップデート", q) != QMessageBox.StandardButton.Yes:
            return

        def go() -> None:
            self.ctl.call(
                "POST",
                f"/servers/{name}/bds-update",
                {"force": bool(n)},
                on=lambda r: run_job(self.ctl, "アップデート", r["job"], lambda _j: self.load_update(), retry=go),
                on_err=lambda e: QMessageBox.warning(self, "アップデート", getattr(e, "message", str(e))),
            )

        go()

    def show_server(self, name: str | None) -> None:
        self.name = name
        has = name is not None and name in self.ctl.servers
        self.body.setVisible(has)
        self.ph_box.setVisible(not has)
        self.head.setVisible(has)
        self.placeholder.setText(
            "サーバーがありません。\nサーバー一覧から作成してください。"
            if not self.ctl.servers
            else "サーバーが開かれていません。\nサーバー一覧からサーバーを開いてください。"
        )
        if has:
            self.notice.hide()
            self.console.set_lines(self.ctl.logs_for(name))
            if name != self._mon_for:
                self._mon_data = None
                self.chart.set_data([], time.time() - 600, time.time(), empty_text="読み込んでいます…")
                self.mon_now.setText("—")
                self.mon_sub.setText("")
                self._mon_fetch(force=True)
            self.refresh()
        self.load_update()
        proxy = bool(has and (self.ctl.servers[name].get("kind") or {}).get("proxy"))
        for t in (
            self.players_tab,
            self.worlds_tab,
            self.plugins_tab,
            self.addon_tab,
            self.backups_tab,
            self.schedule_tab,
            self.settings_tab,
        ):
            # プロキシにはワールドもプレイヤーの管理(OP・ホワイトリストなど)もない
            no_use = proxy and t in (self.players_tab, self.worlds_tab)
            t.show_server(name if has and not no_use else None)

    def refresh(self) -> None:
        s = self.ctl.servers.get(self.name or "")
        if not s:
            self.show_server(None)
            return
        proxy = bool((s.get("kind") or {}).get("proxy"))
        for t in (self.players_tab, self.worlds_tab):
            i = self.tabs.indexOf(t)
            self.tabs.setTabVisible(i, not proxy)
            if proxy and self.tabs.currentIndex() == i:
                self.tabs.setCurrentIndex(0)
        self.settings_tab.set_proxy(proxy)
        kind = self.plugins_tab.kind_of(s)  # プラグイン/Modのサーバーだけタブを出す(表記も分ける)
        self.tabs.setTabVisible(self.plugins_index, kind is not None)
        hybrid = str((s.get("info") or {}).get("type") or "") in ("mohist", "arclight")
        self.tabs.setTabText(self.plugins_index, "プラグイン・Mod" if hybrid else "Mod" if kind == "mod" else "プラグイン")
        if kind is None and self.tabs.currentIndex() == self.plugins_index:
            self.tabs.setCurrentIndex(0)
        if kind != getattr(self, "_plugin_kind", "?"):
            self._plugin_kind = kind
            self.plugins_tab.set_kind(kind)
        is_bds = str((s.get("info") or {}).get("type") or "").lower() == "bds"  # 統合版公式はアドオン
        self.tabs.setTabVisible(self.addon_index, is_bds)
        if not is_bds and self.tabs.currentIndex() == self.addon_index:
            self.tabs.setCurrentIndex(0)
        self.head_name.setText(s["name"])
        self.head_icon.setPixmap(self.ctl.server_pixmap(s["name"]))
        self.head_state.setText(s.get("state_label", ""))
        port = s.get("port") or 25565
        self.conn_lan.setText(f"{self.ctl.lan_ip}:{port}")
        pub = s.get("public") or {}
        for kind, key in (("IPv4", "v4"), ("IPv6", "v6")):
            self.conn[kind].setText(pub.get(key) or "—")
        allowed = set(s["allowed_actions"])
        self._set_run_button(s["state"], allowed)
        self.act_restart.setEnabled("restart" in allowed)
        self.act_kill.setEnabled("kill" in allowed)
        self.act_remove.setEnabled(s["state"] in ("STOPPED", "CRASHED"))
        self.act_delete.setEnabled(s["state"] in ("STOPPED", "CRASHED"))
        self.settings_tab.apply_state(s["state"])
        self.worlds_tab._update_buttons()
        self.backups_tab._update_buttons()
        self.console.set_input_enabled("send_command" in allowed)
        self.refresh_stats()

    def _set_run_button(self, state: str, allowed: set[str]) -> None:
        """起動/停止の切り替えボタン。押せないときは、今何をしているかを出す。"""
        b = self.run_btn
        if "start" in allowed:
            text, primary, on = "▶ 起動", True, True
        elif "stop" in allowed:
            text, primary, on = "■ 停止", False, True
        else:
            text = {"STARTING": "起動中…", "STOPPING": "停止中…", "ORPHAN": "管理外"}.get(state, "—")
            primary, on = False, False
        b.setText(text)
        b.setEnabled(on)
        b.setAccessibleName(text)
        if (b.objectName() == "Primary") != primary:
            b.setObjectName("Primary" if primary else "RunBtn")
            b.setStyle(b.style())

    def refresh_stats(self) -> None:
        s = self.ctl.servers.get(self.name or "")
        if not s:
            return
        if self.tabs.currentIndex() == 0:
            self._mon_fetch()  # モニター(10秒ごと)
        cpu = s.get("cpu")
        sysu = self.ctl.system
        self.st_cpu.set("—" if cpu is None else f"{cpu:.0f}%", f"PC全体 {sysu['cpu']:.0f}%" if sysu else "")
        mem, xmx = s.get("mem_mb"), s.get("xmx_mb")
        self.st_mem.set(
            "—" if mem is None else mem_pair(mem, xmx),
            f"PC全体 {mem_pair(sysu['mem_used_mb'], sysu['mem_total_mb'])}" if sysu else "",
        )
        self.side_players.set_names(s.get("online") or [], s["state"] == "RUNNING")
        stopped = s["state"] in ("STOPPED", "CRASHED")
        when = s.get("stopped_at") or self.ctl.prev_log_time.get(s["name"])
        has_logs = bool(self.ctl.logs_for(s["name"]))
        self.console.set_previous(
            (
                "■ 停止中 ・ 下は前回の起動のログです"
                + (f"(停止: {_dt.datetime.fromtimestamp(when).strftime('%m/%d %H:%M')})" if when else "")
            )
            if stopped and has_logs
            else ""
        )
        self.st_up.set(fmt_uptime(s.get("started_at")), "")
        online = s.get("online") or []
        running = s["state"] == "RUNNING"
        self.st_players.set(f"{len(online)} / {s.get('max_players') or '—'}" if running else "—", "、".join(online[:3]) if online else "")

    def set_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def append_logs(self, batch: list[tuple[str, str]]) -> None:
        self.console.append(batch)

    def _copy_addr(self, kind: str = "LAN", text: str | None = None) -> None:
        text = text if text is not None else self.conn_lan.text()
        if not text or text == "—":
            return
        QApplication.clipboard().setText(text)
        self.ctl.toast(f"{kind} のアドレスをコピーしました")
