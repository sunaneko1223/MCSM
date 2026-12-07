"""スケジュールタブ(起動・停止・再起動・コマンドを決めた時間に)。

- 1つの予定に時間は1つ。曜日は1つ以上
- 停止・再起動: チャット通知(○分前から)・プレイヤーがいないときに実行
- 動かすのはコア(MCSMの画面を閉じていても動く)
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ..core import scheduler as sc
from .app_settings import SetPanel, SetRow, _lb
from .widgets import Switch

if TYPE_CHECKING:
    from .main_window import MainWindow

KIND_ORDER = ("start", "stop", "restart", "command")
NOTIFY_LABELS = {0: "しない", 1: "1分前から", 5: "5分前から", 10: "10分前から", 30: "30分前から"}


def fmt_when(ts: float | None, now: datetime | None = None) -> str:
    """今日 05:00 / 明日 05:00 / 12/08 05:00"""
    if not ts:
        return "—"
    now = now or datetime.now()
    d = datetime.fromtimestamp(float(ts))
    if d.date() == now.date():
        day = "今日"
    elif d.date() == (now + timedelta(days=1)).date():
        day = "明日"
    elif d.date() == (now - timedelta(days=1)).date():
        day = "昨日"
    else:
        day = f"{d.month}/{d.day:02d}"
    return f"{day} {d:%H:%M}"


class DayPicker(QWidget):
    """月〜日を1つずつ選ぶ。"""

    def __init__(self, days: list[int] | None = None) -> None:
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.btns: list[QPushButton] = []
        for i, n in enumerate(sc.DAY_NAMES):
            b = QPushButton(n)
            b.setObjectName("DaySeg")
            b.setCheckable(True)
            b.setChecked(days is None or i in days)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btns.append(b)
            h.addWidget(b)
        h.addStretch(1)

    def days(self) -> list[int]:
        return [i for i, b in enumerate(self.btns) if b.isChecked()]

    def set_days(self, days: list[int]) -> None:
        for i, b in enumerate(self.btns):
            b.setChecked(i in days)


def _fit(dlg: QDialog) -> None:
    """表示する行が変わったら、文字がつぶれないよう窓の高さを合わせる。"""
    dlg.layout().activate()
    dlg.resize(dlg.width(), dlg.sizeHint().height())


def time_edit(hhmm: str) -> QTimeEdit:
    te = QTimeEdit()
    te.setDisplayFormat("HH:mm")
    h, m = (int(x) for x in hhmm.split(":"))
    te.setTime(QTime(h, m))
    te.setFixedWidth(120)
    return te


class ScheduleDialog(QDialog):
    def __init__(self, parent: QWidget, task: dict | None = None) -> None:
        super().__init__(parent)
        t = task or {"kind": "restart", "time": "05:00", "days": list(range(7)), "notify_min": 5, "only_empty": False}
        self.task = t
        self.setWindowTitle("スケジュールを編集" if task else "スケジュールを追加")
        self.setMinimumWidth(600)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(14)
        v.addWidget(_lb(self.windowTitle(), "H2"))
        form = QGridLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        form.setColumnMinimumWidth(0, 90)
        form.addWidget(QLabel("やること"), 0, 0)
        kinds = QHBoxLayout()
        kinds.setSpacing(6)
        self.kind_group = QButtonGroup(self)
        self.kind_btns: dict[str, QPushButton] = {}
        for k in KIND_ORDER:
            b = QPushButton(sc.KINDS[k])
            b.setObjectName("KindSeg")
            b.setCheckable(True)
            b.setChecked(k == t["kind"])
            self.kind_group.addButton(b)
            self.kind_btns[k] = b
            kinds.addWidget(b)
        kinds.addStretch(1)
        form.addLayout(kinds, 0, 1)
        form.addWidget(QLabel("時間"), 1, 0)
        self.time = time_edit(t["time"])
        form.addWidget(self.time, 1, 1, Qt.AlignmentFlag.AlignLeft)
        form.addWidget(QLabel("曜日"), 2, 0)
        self.days = DayPicker(t["days"])
        form.addWidget(self.days, 2, 1)
        self.cmd_label = QLabel("内容")
        form.addWidget(self.cmd_label, 3, 0)
        self.cmd = QLineEdit(t.get("command", ""))
        self.cmd.setPlaceholderText("送るコマンド(先頭の / はいりません)")
        form.addWidget(self.cmd, 3, 1)
        v.addLayout(form)
        self.opt_head = _lb("オプション", "H2")
        v.addWidget(self.opt_head)
        self.notify = QComboBox()
        for n, lab in NOTIFY_LABELS.items():
            self.notify.addItem(lab, n)
        self.notify.setCurrentIndex(max(0, self.notify.findData(t.get("notify_min", 0))))
        self.notify.setFixedWidth(160)
        self.only_empty = Switch()
        self.only_empty.setChecked(bool(t.get("only_empty")))
        self.row_notify = SetRow("チャット通知", "", self.notify)
        self.row_empty = SetRow("プレイヤーがいないときに実行", "誰か参加しているときは、今回は実行しません。", self.only_empty)
        self.opt_panel = SetPanel([self.row_notify, self.row_empty])
        v.addWidget(self.opt_panel)
        v.addStretch(1)
        row = QHBoxLayout()
        self.next_label = _lb("", "Muted")
        row.addWidget(self.next_label)
        row.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("保存")
        self.ok.setObjectName("Primary")
        self.ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        v.addLayout(row)
        self.kind_group.buttonToggled.connect(lambda *_: self._sync())
        self.time.timeChanged.connect(lambda *_: self._sync())
        for b in self.days.btns:
            b.toggled.connect(lambda *_: self._sync())
        self._sync()

    def kind(self) -> str:
        return next(k for k, b in self.kind_btns.items() if b.isChecked())

    def _sync(self) -> None:
        k = self.kind()
        is_cmd = k == "command"
        self.cmd_label.setVisible(is_cmd)
        self.cmd.setVisible(is_cmd)
        opts = k in ("stop", "restart")
        self.opt_head.setVisible(opts)
        self.opt_panel.setVisible(opts)
        if opts:
            self.row_notify.desc.setText(f"{sc.KINDS[k]}する前に、チャットで知らせます(例: 5分前・1分前・10秒前)。")
        days = self.days.days()
        nxt = sc.next_run(self.time.time().toString("HH:mm"), days, datetime.now()) if days else None
        self.next_label.setText(f"次回: {fmt_when(nxt.timestamp())}" if nxt else "曜日を1つ以上選んでください")
        self.ok.setEnabled(bool(days))
        _fit(self)

    def value(self) -> dict:
        k = self.kind()
        d = {
            "kind": k,
            "time": self.time.time().toString("HH:mm"),
            "days": self.days.days(),
            "enabled": self.task.get("enabled", True),
        }
        if k == "command":
            d["command"] = self.cmd.text().strip()
        if k in ("stop", "restart"):
            d["notify_min"] = int(self.notify.currentData())
            d["only_empty"] = self.only_empty.isChecked()
        return d

    def _accept(self) -> None:
        try:
            sc.clean_task(self.value())
        except sc.ScheduleError as e:
            QMessageBox.warning(self, "スケジュール", str(e))
            return
        self.accept()


class ScheduleTab(QWidget):
    COLS = ("有効", "やること", "内容・オプション", "いつ", "次回", "前回")

    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.tasks: list[dict] = []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 16, 0, 0)
        v.setSpacing(12)
        head = QHBoxLayout()
        hv = QVBoxLayout()
        hv.setSpacing(2)
        hv.addWidget(_lb("スケジュール", "H2"))
        hv.addWidget(_lb("決めた時間に、起動・停止・再起動・コマンドを自動で行います。MCSMの画面を閉じていても動きます。", "Muted"))
        head.addLayout(hv, 1)
        self.add_btn = QPushButton("+ スケジュールを追加")
        self.add_btn.setObjectName("Primary")
        self.add_btn.clicked.connect(self._add)
        head.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignBottom)
        v.addLayout(head)
        t = self.table = QTableWidget(0, len(self.COLS))
        t.setHorizontalHeaderLabels(self.COLS)
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        t.verticalHeader().setDefaultSectionSize(48)
        t.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        t.customContextMenuRequested.connect(self._menu)
        t.cellDoubleClicked.connect(lambda r, _c: self._edit(self.tasks[r]))
        v.addWidget(t, 1)
        self.empty = _lb("まだスケジュールはありません。「+ スケジュールを追加」から作れます。", "Muted")
        v.addWidget(self.empty)
        self.empty_pad = QWidget()
        v.addWidget(self.empty_pad, 1)
        self.hint = _lb("右クリック: 編集 / 今すぐ実行 / 削除", "Muted")
        v.addWidget(self.hint)
        self._fill_rows([])

    def show_server(self, name: str | None) -> None:
        self.name = name
        if name:
            self.reload()

    def reload(self) -> None:
        name = self.name
        if name:
            self.ctl.call("GET", f"/servers/{name}/schedules", on=lambda d: self._fill(name, d), on_err=lambda _e: None)

    def _fill(self, name: str, d: dict) -> None:
        if name == self.name:
            self._fill_rows(d.get("tasks", []))

    def _fill_rows(self, tasks: list[dict]) -> None:
        self.tasks = tasks
        t = self.table
        for r in range(t.rowCount()):  # 前のスイッチを確実に消す(残像対策)
            old = t.cellWidget(r, 0)
            if old is not None:
                t.removeCellWidget(r, 0)
                old.hide()
                old.setParent(None)
                old.deleteLater()
        t.setRowCount(len(tasks))
        for r, task in enumerate(tasks):
            cell = QWidget()
            cell.setObjectName("SwitchCell")
            cell.setStyleSheet("#SwitchCell { background: transparent; }")
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(10, 0, 10, 0)
            s = Switch()
            s.setChecked(bool(task.get("enabled")))
            s.toggled.connect(lambda on, tk=task: self._toggle(tk, on))
            cl.addWidget(s)
            t.setCellWidget(r, 0, cell)
            last = "—"
            if task.get("last_run"):
                last = fmt_when(task["last_run"]) + (" ✓" if task.get("last_ok") else " ✕")
            nxt = fmt_when(task.get("next_run")) if task.get("enabled") else "(無効)"
            vals = (task.get("kind_label", ""), task.get("summary", ""), task.get("when", ""), nxt, last)
            for c, val in enumerate(vals, start=1):
                it = QTableWidgetItem(val)
                if c == 5 and task.get("last_result"):
                    it.setToolTip(task["last_result"])
                t.setItem(r, c, it)
        has = bool(tasks)
        t.setVisible(has)
        self.hint.setVisible(has)
        self.empty.setVisible(not has)
        self.empty_pad.setVisible(not has)

    # ---- 操作 ----
    def _add(self) -> None:
        if not self.name:
            return
        d = ScheduleDialog(self)
        if d.exec() == QDialog.DialogCode.Accepted:
            name = self.name
            self.ctl.call("POST", f"/servers/{name}/schedules", d.value(), on=lambda _r: self.reload(), on_err=self._err)

    def _edit(self, task: dict) -> None:
        d = ScheduleDialog(self, task)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.ctl.call("PUT", f"/servers/{self.name}/schedules/{task['id']}", d.value(), on=lambda _r: self.reload(), on_err=self._err)

    def _toggle(self, task: dict, on: bool) -> None:
        body = {k: task[k] for k in ("kind", "time", "days", "command", "notify_min", "only_empty")} | {"enabled": on}
        self.ctl.call("PUT", f"/servers/{self.name}/schedules/{task['id']}", body, on=lambda _r: self.reload(), on_err=self._err)

    def _run_now(self, task: dict) -> None:
        r = QMessageBox.question(
            self,
            "今すぐ実行",
            f"「{task.get('kind_label')}」を今すぐ実行しますか?(チャット通知は待たずに実行します)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.ctl.call(
                "POST",
                f"/servers/{self.name}/schedules/{task['id']}/run",
                on=lambda d: (self.ctl.toast(d.get("message", ""), 6000), self.reload()),
                on_err=self._err,
            )

    def _delete(self, task: dict) -> None:
        r = QMessageBox.question(
            self,
            "削除",
            f"このスケジュールを削除しますか?\n{task.get('kind_label')} ・ {task.get('when')}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.ctl.call("DELETE", f"/servers/{self.name}/schedules/{task['id']}", on=lambda _r: self.reload(), on_err=self._err)

    def _menu(self, pos) -> None:
        it = self.table.indexAt(pos)
        if not it.isValid() or it.row() >= len(self.tasks):
            return
        task = self.tasks[it.row()]
        self.table.selectRow(it.row())
        m = QMenu(self)
        m.addAction("編集…", lambda: self._edit(task))
        m.addAction("今すぐ実行", lambda: self._run_now(task))
        m.addSeparator()
        m.addAction("削除…", lambda: self._delete(task))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "スケジュール", str(getattr(e, "message", None) or e))
        self.reload()
