"""プレイヤータブ(設計書 14-4)。オンライン・OP・ホワイトリスト・BAN の4つの欄。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.players import IP_RE, valid_name
from . import theme

if TYPE_CHECKING:
    from .main_window import MainWindow


class _Panel:
    """リストだけ(設計書 19-2)。外す・BAN解除などは右クリックメニュー。"""

    def __init__(self, title: str, hint: str) -> None:
        self.list = QListWidget()
        self.list.setToolTip(hint)
        self.list.setStyleSheet(f"QListWidget{{background:{theme.INSET}; border:1px solid {theme.LINE}; border-radius:8px; padding:4px}}")
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.frame = self.list
        self.title = title

    def set_items(self, rows: list[tuple[str, str]]) -> None:
        """(表示, 値) の一覧。"""
        cur = self.current()
        self.list.clear()
        for text, value in rows:
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, value)
            self.list.addItem(it)
            if value == cur:
                self.list.setCurrentItem(it)

    def current(self) -> str | None:
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None


class PlayersTab(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.running = False
        self.style: str | None = "je"  # je / bds(統合版公式)/ txt(PocketMine・PowerNukkitX)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 14, 0, 0)
        outer.setSpacing(10)
        # Online / OP / White / Black の切り替え(設計書 19-2)
        # 見た目はフォルダのタブ: 選んだタブと下の一覧がつながる
        lists = QVBoxLayout()
        lists.setSpacing(0)
        seg = QHBoxLayout()
        seg.setSpacing(2)
        self._seg = QButtonGroup(self)
        self.stack = QStackedWidget()
        lists.addLayout(seg)
        lists.addWidget(self.stack, 1)
        outer.addLayout(lists, 1)

        self.online = _Panel("Onlinelist", "今入っている人。右クリックで OP・キック・BAN")
        self.online.list.customContextMenuRequested.connect(self._online_menu)
        self.ops = _Panel("OPlist", "OP(コマンドが使える人)。右クリックで外す")
        self.wl = _Panel("Whitelist", "ホワイトリストがオンのとき、入れる人。右クリックで外す")
        self.bans = _Panel("Blacklist", "BANした人(IPでのBANも)。右クリックでBAN解除・IPでBAN")
        for i, panel in enumerate((self.online, self.ops, self.wl, self.bans)):
            b = QPushButton(panel.title)
            b.setCheckable(True)
            b.setObjectName("ListTab")
            panel.list.setObjectName("TabbedList")
            b.setChecked(i == 0)
            self._seg.addButton(b, i)
            seg.addWidget(b)
            self.stack.addWidget(panel.frame)
        seg.addStretch(1)
        self._seg.idClicked.connect(self._switch)
        for panel, rm_act, rm_text in (
            (self.ops, "deop", "OPから外す"),
            (self.wl, "whitelist_remove", "ホワイトリストから外す"),
            (self.bans, "pardon", "BANを解除"),
        ):
            panel.list.customContextMenuRequested.connect(lambda pos, p=panel, a=rm_act, t=rm_text: self._list_menu(p, a, t, pos))

        # 下: 入力欄 + 追加(今の欄に追加する)
        self.add_row = QWidget()
        ar = QHBoxLayout(self.add_row)
        ar.setContentsMargins(0, 0, 0, 0)
        self.add_input = QLineEdit()
        self.add_input.setPlaceholderText("プレイヤー名(英数字と _ 、16文字まで)")
        self.add_input.returnPressed.connect(self._add_from_input)
        self.add_btn = QPushButton("追加")
        self.add_btn.setObjectName("Primary")
        self.add_btn.clicked.connect(self._add_from_input)
        ar.addWidget(self.add_input, 1)
        ar.addWidget(self.add_btn)
        outer.addWidget(self.add_row)
        self._switch(0)

    _ADD = {1: ("op", "OPにする"), 2: ("whitelist_add", "ホワイトリストに追加"), 3: ("ban", "BANする")}

    def _switch(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        can = idx in self._ADD
        self.add_input.setEnabled(can)
        self.add_btn.setEnabled(can)
        self.add_input.setPlaceholderText(self._name_hint() if can else "Onlinelist には追加できません(OPlist などに切り替えてください)")
        self.add_btn.setToolTip(self._ADD[idx][1] if can else "")

    def _be(self) -> bool:
        return self.style in ("bds", "txt")

    def _name_hint(self) -> str:
        return "Xbox のゲーマータグ(英数字・_・空白、16文字まで)" if self._be() else "プレイヤー名(英数字と _ 、16文字まで)"

    def _name_error(self) -> str:
        return "ゲーマータグは英数字・_・空白の16文字以内です。" if self._be() else "プレイヤー名は英数字と _ の16文字以内です。"

    def _apply_style(self, style: str | None) -> None:
        """統合版公式は「許可リスト」で BAN がない。PocketMine・PowerNukkitX はゲーマータグ。"""
        if style == self.style:
            return
        self.style = style
        bds = style == "bds"
        self._seg.button(2).setText("Allowlist" if bds else "Whitelist")
        self.wl.list.setToolTip(
            "許可リストがオンのとき、入れる人(名前だけで追加できます)。右クリックで外す"
            if bds
            else "ホワイトリストがオンのとき、入れる人。右クリックで外す"
        )
        self.ops.list.setToolTip(
            "OP(オペレーター)。統合版公式は、一度入ったことがある人だけOPにできます。右クリックで外す"
            if bds
            else "OP(コマンドが使える人)。右クリックで外す"
        )
        self._seg.button(3).setVisible(not bds)
        if bds and self.stack.currentIndex() == 3:
            self._seg.button(0).setChecked(True)
            self._switch(0)
        self._ADD = (
            {1: ("op", "OPにする"), 2: ("whitelist_add", "許可リストに追加")}
            if bds
            else {1: ("op", "OPにする"), 2: ("whitelist_add", "ホワイトリストに追加"), 3: ("ban", "BANする")}
        )
        self._switch(self.stack.currentIndex())

    def _list_menu(self, panel: _Panel, action: str, text: str, pos) -> None:
        menu = QMenu(self)
        it = panel.list.itemAt(pos)
        if it is not None:
            panel.list.setCurrentItem(it)
            menu.addAction(text, lambda: self._remove(panel, action))
        if panel is self.bans:
            menu.addAction("IPでBAN…", self._ban_ip)
        if not menu.isEmpty():
            menu.exec(panel.list.mapToGlobal(pos))

    def _add_from_input(self) -> None:
        idx = self.stack.currentIndex()
        if idx not in self._ADD:
            return
        action, title = self._ADD[idx]
        n = self.add_input.text().strip()
        if not n:
            return
        if not valid_name(n, self.style):
            QMessageBox.information(self, title, self._name_error())
            return
        reason = ""
        if action == "ban":
            r = self._ask_reason(title)
            if r is None:
                return
            reason = r
        self.add_input.clear()
        self._do(action, n, reason)

    # ---- 表示 ----
    def show_server(self, name: str | None) -> None:
        self.name = name
        if name:
            self.reload()

    def reload(self) -> None:
        if not self.name:
            return
        name = self.name
        self.ctl.call("GET", f"/servers/{name}/players", on=lambda d: self._fill(name, d), on_err=self._err)

    def _fill(self, name: str, d: dict) -> None:
        if name != self.name:
            return
        self.running = d["running"]
        self._apply_style(d.get("style", "je"))
        self.set_online(d["online"])
        self.ops.set_items([(i["name"], i["name"]) for i in d["ops"]])
        self.wl.set_items([(i["name"], i["name"]) for i in d["whitelist"]])
        rows = [(i["name"] + (f" ・ {i['reason']}" if i.get("reason") else ""), i["name"]) for i in d["bans"]]
        rows += [(f"IP {i['ip']}" + (f" ・ {i['reason']}" if i.get("reason") else ""), "ip:" + i["ip"]) for i in d["ipbans"]]
        self.bans.set_items(rows)
        running_tip = "稼働中なので、サーバーにコマンドとして送ります"
        stopped_tip = (
            "停止中なので、ファイルに直接書き込みます"
            if self._be()
            else "停止中なので、ファイルに直接書き込みます(名前はネットで確認します)"
        )
        self.add_row.setToolTip(running_tip if self.running else stopped_tip)

    def set_online(self, names: list[str]) -> None:
        self.online.set_items([(n, n) for n in names])
        b = self._seg.button(0)
        if b is not None:
            b.setText(f"Onlinelist ({len(names)})" if names else "Onlinelist")

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "プレイヤー", getattr(e, "message", str(e)))

    # ---- 操作 ----
    def _do(self, action: str, target: str, reason: str = "") -> None:
        name = self.name
        if not name:
            return

        def done(_d: dict) -> None:
            self.ctl.toast("サーバーに送りました" if self.running else "保存しました")
            # 稼働中はサーバーがファイルを書くまで少し待ってから読み直す
            from PySide6.QtCore import QTimer

            QTimer.singleShot(800 if self.running else 0, self.reload)

        self.ctl.call("POST", f"/servers/{name}/players", {"action": action, "target": target, "reason": reason}, on=done, on_err=self._err)

    def _ask_name(self, title: str) -> str | None:
        text, ok = QInputDialog.getText(self, title, self._name_hint(), QLineEdit.EchoMode.Normal)
        text = text.strip()
        if not ok or not text:
            return None
        if not valid_name(text, self.style):
            QMessageBox.information(self, title, self._name_error())
            return None
        return text

    def _ask_reason(self, title: str) -> str | None:
        text, ok = QInputDialog.getText(self, title, "理由(空でもOK)")
        return text.strip() if ok else None

    def _add(self, action: str) -> None:
        title = {"op": "OPを追加", "whitelist_add": "ホワイトリストに追加", "ban": "BANする"}[action]
        n = self._ask_name(title)
        if not n:
            return
        reason = ""
        if action == "ban":
            r = self._ask_reason(title)
            if r is None:
                return
            reason = r
        self._do(action, n, reason)

    def _remove(self, panel: _Panel, action: str) -> None:
        v = panel.current()
        if not v:
            QMessageBox.information(self, "プレイヤー", "一覧から選んでください。")
            return
        if v.startswith("ip:"):
            self._do("pardon_ip", v[3:])
        else:
            self._do(action, v)

    def _ban_ip(self) -> None:
        text, ok = QInputDialog.getText(self, "IPでBAN", "IPアドレス")
        text = text.strip()
        if not ok or not text:
            return
        if not IP_RE.match(text):
            QMessageBox.information(self, "IPでBAN", "IPアドレスが正しくありません。")
            return
        r = self._ask_reason("IPでBAN")
        if r is not None:
            self._do("ban_ip", text, r)

    def _online_menu(self, pos) -> None:
        it = self.online.list.itemAt(pos)
        if it is None:
            return
        self.open_player_menu(it.data(Qt.ItemDataRole.UserRole), self.online.list.mapToGlobal(pos))

    def open_player_menu(self, n: str, global_pos) -> None:
        """オンラインの人の右クリックメニュー(コンソールの右のリストからも使う)。"""
        is_op = any(self.ops.list.item(i).data(Qt.ItemDataRole.UserRole).lower() == n.lower() for i in range(self.ops.list.count()))
        menu = QMenu(self)
        menu.addAction(f"{n}")
        menu.actions()[0].setEnabled(False)
        menu.addSeparator()
        if is_op:
            menu.addAction("OPを外す", lambda: self._do("deop", n))
        else:
            menu.addAction("OPにする", lambda: self._do("op", n))
        menu.addAction("キック…", lambda: self._kick(n))
        if self.style != "bds":  # 統合版公式には BAN がない
            menu.addAction("BAN…", lambda: self._ban(n))
        menu.exec(global_pos)

    def _kick(self, n: str) -> None:
        r = self._ask_reason(f"{n} をキック")
        if r is not None:
            self._do("kick", n, r)

    def _ban(self, n: str) -> None:
        r = self._ask_reason(f"{n} をBAN")
        if r is None:
            return
        ok = QMessageBox.question(
            self,
            "BANの確認",
            f"「{n}」をBANします。解除するまでこのサーバーに入れなくなります。よろしいですか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ok == QMessageBox.StandardButton.Yes:
            self._do("ban", n, r)
