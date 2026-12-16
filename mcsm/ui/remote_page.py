"""API & Remote の専用ページ(有効/無効はアプリ設定、細かい設定はここ)。

タブ: AI連携 / Web版 / Android版 / Discord / アカウント
- AI連携: 追加したAIアプリ・AIにできること・操作ログ(開け閉めできるパネル)
- Discord: つなぎ方(Bot / Webhook)・サーバーごとのチャンネル・操作できる人
- アカウント: Web版とアプリのアカウント・端末・BAN
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import mcp_clients as mc
from ..core.ai import PERMS
from . import theme
from .app_settings import SetPanel, SetRow, _lb
from .widgets import Fold, StatePill, Switch

if TYPE_CHECKING:
    from .main_window import MainWindow

TABS = ("AI連携", "Web版", "Android版", "Discord", "アカウント")
PERM_DESC = {
    "read": "一覧・状態・プレイヤー・過去ログ・設定の値・モニター・ポート・Java・プラグインやワールドや予定の一覧・プラグインの検索。",
    "power": "",
    "command": "/say や /whitelist add など。",
    "settings": "server.properties。",
    "backup": "",
    "players": "止まっているサーバーはファイルに書きます。",
    "addons": "Modrinth・Hangar・Poggit から探して入れる、有効/無効。反映は再起動から。",
    "worlds": "使うワールドを替える・新しいワールドにする(今のワールドは残ります)。",
    "schedule": "決まった時間の起動・停止・再起動・コマンド。",
    "create": "利用規約への同意は、MCSMの画面で利用者が「はい」を押したときだけ。Java がなければ作りません。",
    "danger": "オンでも、実行の前にMCSMの画面で確認します。",
}
CLIENT_COLORS = {"claude-desktop": "#d97757", "claude-code": "#d97757", "codex": "#10a37f"}


def client_badge(key: str, size: int = 40) -> QLabel:
    lb = QLabel("C" if key.startswith("claude") else "G")
    lb.setFixedSize(size, size)
    lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lb.setStyleSheet(
        f"background:{CLIENT_COLORS.get(key, '#555')}; color:white; border-radius:8px; font-weight:bold; font-size:{size // 3}pt"
    )
    return lb


class AddClientDialog(QDialog):
    """どのAIアプリに追加するかを選ぶ。"""

    def __init__(self, parent: QWidget, added: set[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("AIアプリを追加")
        self.setMinimumWidth(540)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(_lb("AIアプリを追加", "H2"))
        v.addWidget(_lb("追加するアプリを選んでください。MCSMがそのアプリの設定ファイルに書き足します(元の設定は残します)。", "Muted"))
        self.group = QButtonGroup(self)
        self.frames: dict[str, QFrame] = {}
        first = None
        for c in mc.CLIENTS:
            f = QFrame()
            f.setObjectName("Pick")
            h = QHBoxLayout(f)
            h.setContentsMargins(14, 10, 14, 10)
            rb = QRadioButton()
            rb.setProperty("key", c.key)
            self.group.addButton(rb)
            h.addWidget(rb)
            tv = QVBoxLayout()
            tv.setSpacing(1)
            t = QLabel(c.title + ("(追加済み)" if c.key in added else ""))
            t.setObjectName("RowTitle")
            tv.addWidget(t)
            tv.addWidget(_lb(c.sub, "RowDesc"))
            h.addLayout(tv, 1)
            f.mousePressEvent = lambda _e, b=rb: b.setChecked(True)
            self.frames[c.key] = f
            v.addWidget(f)
            if first is None and c.key not in added:
                first = rb
        self.group.buttonToggled.connect(self._mark)
        (first or self.group.buttons()[0]).setChecked(True)
        self.ck_bak = QCheckBox("書き足す前に、今の設定ファイルを .bak として残す")
        self.ck_bak.setChecked(True)
        v.addWidget(self.ck_bak)
        v.addWidget(_lb("※ ChatGPTのWeb版はPCの中のMCPを使えないため、対象外です。追加したあとは、AIアプリを再起動してください。", "Muted"))
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("追加")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)
        self._mark()

    def _mark(self, *_a) -> None:
        k = self.key()
        for key, f in self.frames.items():
            f.setProperty("sel", key == k)
            f.style().unpolish(f)
            f.style().polish(f)

    def key(self) -> str:
        b = self.group.checkedButton()
        return str(b.property("key")) if b else ""


class RemotePage(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.cfg: dict = {"enabled": False, "perms": {}}
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(14)
        v.addWidget(_lb("API & Remote", "Title"))
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.tab_group = QButtonGroup(self)
        self.tab_btns: list[QPushButton] = []
        for i, t in enumerate(TABS):
            b = QPushButton(t)
            b.setObjectName("SubTab")
            b.setCheckable(True)
            b.setEnabled(True)
            if not b.isEnabled():
                b.setToolTip("今後追加します")
            self.tab_group.addButton(b, i)
            self.tab_btns.append(b)
            tabs.addWidget(b)
        tabs.addStretch(1)
        v.addLayout(tabs)
        self.stack = QStackedWidget()
        self.ai_tab = self._build_ai()
        from .web_tab import WebTab

        self.web_tab = WebTab(ctl)
        from .android_tab import AndroidTab

        self.android_tab = AndroidTab(ctl)
        from .discord_tab import DiscordTab

        self.discord_tab = DiscordTab(ctl)
        self.account_tab = QWidget()  # アカウントタブ(あとで作る)
        for w in (self.ai_tab, self.web_tab, self.android_tab, self.discord_tab, self.account_tab):
            self.stack.addWidget(w)
        v.addWidget(self.stack, 1)
        self.tab_group.idClicked.connect(self.show_tab)
        self.show_tab(0)

    def show_tab(self, i: int) -> None:
        self.tab_btns[i].setChecked(True)
        self.stack.setCurrentIndex(i)
        if i == 0:
            self.refresh_clients()
            self.load_config()
            if self.log_fold.is_open():
                self.load_log()
        elif i == 1:
            self.web_tab.load()
        elif i == 2:
            self.android_tab.load()
        elif i == 3:
            self.discord_tab.load()
        elif i == 4 and hasattr(self.account_tab, "load"):
            self.account_tab.load()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.show_tab(self.stack.currentIndex())

    # ================= AI連携 =================
    def _build_ai(self) -> QWidget:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(14)
        self.add_btn = QPushButton("+ AIを追加")
        self.add_btn.setObjectName("Primary")
        self.add_btn.clicked.connect(self._add)
        clients = Fold("AIと連携", "ai/clients", default_open=True, right=self.add_btn)
        note = "MCSMをローカルMCPサーバーとして、AIアプリに追加します。PCの中だけで動き、外には公開しません。"
        clients.body.addWidget(_lb(note, "Muted"))
        self.cards_lay = QVBoxLayout()
        self.cards_lay.setSpacing(10)
        clients.body.addLayout(self.cards_lay)
        self.clients_empty = _lb("まだありません。[+ AIを追加] から足せます。", "Muted")
        clients.body.addWidget(self.clients_empty)
        v.addWidget(clients)
        perms = Fold("設定", "ai/perms")
        perms.body.addWidget(_lb("AIにできること", "H2"))
        self.perm_sw: dict[str, Switch] = {}
        rows = []
        for k, (name, _default) in PERMS.items():
            s = Switch()
            s.toggled.connect(lambda on, key=k: self._set_perm(key, on))
            self.perm_sw[k] = s
            rows.append(SetRow(name, PERM_DESC.get(k, ""), s))
        perms.body.addWidget(SetPanel(rows))
        v.addWidget(perms)
        self.log_fold = Fold("操作ログ", "ai/log")
        self.log_fold.body.addWidget(self._build_log())
        self.log_fold.opened.connect(lambda on: on and self.load_log())
        v.addWidget(self.log_fold)
        v.addStretch(1)
        sa.setWidget(body)
        return sa

    def _client_card(self, c: mc.Client, added: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("ClientCard")
        h = QHBoxLayout(f)
        h.setContentsMargins(16, 12, 16, 12)
        h.setSpacing(14)
        h.addWidget(client_badge(c.key))
        v = QVBoxLayout()
        v.setSpacing(2)
        t = QHBoxLayout()
        t.setSpacing(8)
        n = QLabel(c.title)
        n.setObjectName("RowTitle")
        t.addWidget(n)
        p = StatePill()
        p.set_state("RUNNING" if added else "STOPPED")
        p.setText("追加済み" if added else "未追加")
        t.addWidget(p)
        t.addStretch(1)
        v.addLayout(t)
        v.addWidget(_lb(c.sub, "RowDesc"))
        w = _lb(mc.where_text(c.key), "RowDesc")
        w.setStyleSheet("font-size:8.5pt")
        v.addWidget(w)
        h.addLayout(v, 1)
        b = QPushButton("外す" if added else "追加")
        b.setMinimumWidth(80)
        if added:
            b.clicked.connect(lambda _=False, k=c.key: self._remove(k))
        else:
            b.setObjectName("Primary")
            b.clicked.connect(lambda _=False, k=c.key: self._do_add(k, True))
        if c.key == "claude-desktop":
            ext = QPushButton("拡張機能ファイル")
            ext.setToolTip("Claude Desktop に入れる .mcpb ファイルを作ります")
            ext.clicked.connect(self._mcpb)
            h.addWidget(ext)
            f.ext_button = ext  # type: ignore[attr-defined]
        h.addWidget(b)
        f.button = b  # type: ignore[attr-defined]
        return f

    def refresh_clients(self) -> None:
        while self.cards_lay.count():
            it = self.cards_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.cards: dict[str, QFrame] = {}
        for c in mc.CLIENTS:
            if not mc.is_added(c.key):  # 追加したものだけ並べる(追加は [+ AIを追加] から)
                continue
            card = self._client_card(c, True)
            self.cards[c.key] = card
            self.cards_lay.addWidget(card)
            card.show()
        self.clients_empty.setVisible(not self.cards)

    def _add(self) -> None:
        added = {c.key for c in mc.CLIENTS if mc.is_added(c.key)}
        d = AddClientDialog(self, added)
        if d.exec() != QDialog.DialogCode.Accepted or not d.key():
            return
        self._do_add(d.key(), d.ck_bak.isChecked())

    def _do_add(self, key: str, backup: bool) -> None:
        title = mc.BY_KEY[key].title
        try:
            where = mc.add(key, backup)
        except (mc.ClientError, OSError) as e:
            QMessageBox.warning(self, "追加できませんでした", f"{title} に追加できませんでした。\n{e}")
            return
        self.refresh_clients()
        if not self.cfg.get("enabled"):
            self.ctl.set_ai_enabled(True)  # 追加したのに使えない、とならないよう有効にする
        if key == "claude-desktop":
            # 今の Claude Desktop は設定ファイルを読まないことがあるので、拡張機能ファイルで入れてもらう
            self._mcpb()
            return
        self.ctl.toast(f"{title} に追加しました({where})。{title} を再起動してください", 7000)

    def _mcpb(self) -> None:
        """Claude Desktop 用の拡張機能ファイル(.mcpb)を作り、入れ方を案内する。"""
        from ..core.paths import app_data_dir

        try:
            path = mc.make_mcpb(app_data_dir() / "MCSM.mcpb")
        except OSError as e:
            QMessageBox.warning(self, "作れませんでした", f"拡張機能ファイルを作れませんでした。\n{e}")
            return
        box = QMessageBox(self)
        box.setWindowTitle("Claude Desktop に入れる")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            "Claude Desktop 用の拡張機能ファイルを作りました。\n\n"
            "1. Claude Desktop の「設定 → デスクトップアプリ → 拡張機能(管理)」を開く\n"
            "2.「詳細設定」→「Extension Developer」の「Install Extension…」を押す\n"
            f"3. 次のファイルを選んで入れる\n   {path}\n\n"
            "MCSMのフォルダを移したときは、もう一度作って入れ直してください。"
        )
        open_btn = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            reveal(path)
        self.ctl.toast(f"拡張機能ファイルを作りました: {path}", 7000)

    def _remove(self, key: str) -> None:
        title = mc.BY_KEY[key].title
        r = QMessageBox.question(
            self,
            "外す",
            f"{title} の設定から MCSM を外します。ほかの設定はそのまま残します。\n外しますか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r != QMessageBox.StandardButton.Yes:
            return
        try:
            mc.remove(key)
        except (mc.ClientError, OSError) as e:
            QMessageBox.warning(self, "外せませんでした", f"{title} から外せませんでした。\n{e}")
            return
        self.refresh_clients()
        self.ctl.toast(f"{title} から外しました。{title} を再起動すると反映されます", 6000)

    def load_config(self) -> None:
        self.ctl.call("GET", "/ai/config", on=self.set_config, on_err=lambda _e: None)

    def set_config(self, cfg: dict) -> None:
        self.cfg = cfg
        for k, s in self.perm_sw.items():
            s.blockSignals(True)
            s.setChecked(bool(cfg.get("perms", {}).get(k)))
            s.blockSignals(False)

    def _set_perm(self, key: str, on: bool) -> None:
        self.ctl.call("POST", "/ai/config", {"perms": {key: on}}, on=self.set_config)

    # ================= 操作ログ =================
    COLS = ("日時", "アプリ", "操作", "サーバー", "内容", "結果")

    def _build_log(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        v.addWidget(_lb("AIがいつ・どのアプリから・何をしたかの一覧です(新しい順)。断った操作も残ります。", "Muted"))
        self.log_table = QTableWidget(0, len(self.COLS))
        self.log_table.setHorizontalHeaderLabels(self.COLS)
        self.log_table.verticalHeader().hide()
        self.log_table.setShowGrid(False)
        self.log_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.log_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        hh = self.log_table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.log_table.verticalHeader().setDefaultSectionSize(36)
        self.log_table.setMinimumHeight(360)
        v.addWidget(self.log_table, 1)
        self.log_empty = _lb("まだ記録はありません。", "Muted")
        v.addWidget(self.log_empty)
        self.log_items: list[dict] = []
        self._set_log([])
        return w

    def load_log(self) -> None:
        self.ctl.call("GET", "/ai/activity?limit=1000", on=lambda d: self._set_log(d.get("items", [])), on_err=lambda _e: None)

    def add_entry(self, e: dict) -> None:
        self._set_log([e, *self.log_items][:1000])

    def _set_log(self, items: list[dict]) -> None:
        self.log_items = items
        t = self.log_table
        t.setRowCount(len(items))
        for r, e in enumerate(items):
            when = time.strftime("%Y/%m/%d %H:%M:%S", time.localtime(float(e.get("time") or 0)))
            detail = e.get("detail", "")
            vals = (when, e.get("client", ""), e.get("label") or e.get("tool", ""), e.get("server", ""), detail)
            for c, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if c == 4:
                    it.setToolTip(f"{detail}\n{e.get('message', '')}".strip())
                t.setItem(r, c, it)
            ok = bool(e.get("ok"))
            res = QTableWidgetItem("成功" if ok else "失敗・断った")
            res.setForeground(theme_color(ok))
            res.setToolTip(e.get("message", ""))
            t.setItem(r, 5, res)
        t.setVisible(bool(items))
        self.log_empty.setVisible(not items)


def reveal(path) -> None:
    """エクスプローラーでファイルを選んだ状態で開く。"""
    import os
    import subprocess
    import sys

    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])


def theme_color(ok: bool):
    from PySide6.QtGui import QColor

    return QColor(theme.ACCENT if ok else theme.DANGER)
