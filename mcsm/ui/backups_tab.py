"""バックアップタブ(設計書 15-4)。"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import scheduler as sc
from .app_settings import SetPanel, SetRow, _lb
from .job_dialog import run_job
from .widgets import Switch, label
from .worlds_tab import fmt_size, fmt_time

if TYPE_CHECKING:
    from .main_window import MainWindow


def fmt_duration(sec: float | None) -> str:
    """12.3 → 「12秒」、65 → 「1分05秒」。記録がなければ「—」。"""
    if sec is None:
        return "—"
    s = round(sec)
    if s < 1:
        return "1秒未満"
    return f"{s}秒" if s < 60 else f"{s // 60}分{s % 60:02d}秒"


class BackupsTab(QWidget):
    COLS = ("日時", "種類", "大きさ", "かかった時間", "メモ")

    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.items: list[dict] = []
        self.dir = ""
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 14, 0, 0)
        v.setSpacing(10)
        top = QHBoxLayout()
        self.b_now = QPushButton("+ バックアップを作成")
        self.b_now.setObjectName("Primary")
        self.b_now.clicked.connect(self._create)
        top.addStretch(1)
        top.addWidget(self.b_now)
        self.b_settings = QPushButton("設定")
        self.b_settings.setMinimumWidth(80)
        self.b_settings.clicked.connect(self._settings)
        top.addWidget(self.b_settings)  # 右端
        v.addLayout(top)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        v.addWidget(self.table, 1)
        self.empty = label("まだバックアップはありません。", "Muted")
        v.addWidget(self.empty)
        self.empty_pad = QWidget()  # 一覧がないとき、説明を上に寄せるための空き
        v.addWidget(self.empty_pad, 1)
        # 復元・メモ・削除・保存先は右クリックメニュー(設計書 19-2)
        self.b_restore = QAction("復元…", self)
        self.b_restore.triggered.connect(lambda: self._restore())
        self.b_note = QAction("メモを書く…", self)
        self.b_note.triggered.connect(self._edit_note)
        self.b_delete = QAction("削除…", self)
        self.b_delete.triggered.connect(self._delete)
        self.b_dir = QAction("保存先を開く", self)
        self.b_dir.triggered.connect(self._open_dir)

    def _menu(self, pos) -> None:
        m = QMenu(self)
        idx = self.table.indexAt(pos)
        if idx.isValid():
            self.table.selectRow(idx.row())
            self._update_buttons()
            for a in (self.b_restore, self.b_note, self.b_delete):
                m.addAction(a)
            m.addSeparator()
        m.addAction(self.b_dir)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def show_server(self, name: str | None) -> None:
        self.name = name
        if name:
            self.reload()

    def reload(self) -> None:
        name = self.name
        if name:
            self.ctl.call("GET", f"/servers/{name}/backups", on=lambda d: self._fill(name, d), on_err=self._err)

    def _fill(self, name: str, d: dict) -> None:
        if name != self.name:
            return
        self.items = d["backups"]
        self.dir = d["dir"]
        self.table.setRowCount(len(self.items))
        for r, b in enumerate(self.items):
            self.table.setItem(r, 0, QTableWidgetItem(fmt_time(b.get("created_at"))))
            self.table.setItem(r, 1, QTableWidgetItem(b.get("kind_label", "")))
            self.table.setItem(r, 2, QTableWidgetItem(fmt_size(b.get("size"))))
            self.table.setItem(r, 3, QTableWidgetItem(fmt_duration(b.get("duration_s"))))
            self.table.setItem(r, 4, QTableWidgetItem(b.get("note", "")))
        self.empty.setVisible(not self.items)
        self.empty_pad.setVisible(not self.items)
        self.table.setVisible(bool(self.items))
        running = self.ctl.servers.get(name, {}).get("state") == "RUNNING"
        self.table.setToolTip(
            "ワールド・設定・プラグインを丸ごと保存します(server.jar やログは入れません)。"
            + ("稼働中は保存を一時停止してから取ります。" if running else "")
        )
        self._update_buttons()

    def _selected(self) -> dict | None:
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows else None

    def _update_buttons(self) -> None:
        b = self._selected()
        stopped = self.ctl.servers.get(self.name or "", {}).get("state") in ("STOPPED", "CRASHED")
        self.b_restore.setEnabled(bool(b) and stopped)
        self.b_restore.setText("復元…" if stopped else "復元…(サーバーを停止してから)")
        self.b_note.setEnabled(bool(b))
        self.b_delete.setEnabled(bool(b))

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "バックアップ", getattr(e, "message", str(e)))

    def _create(self) -> None:
        note, ok = QInputDialog.getText(self, "今すぐバックアップ", "メモ(空でもOK)")
        if not ok:
            return
        name = self.name

        def go() -> None:
            self.ctl.call(
                "POST",
                f"/servers/{name}/backups",
                {"note": note.strip()},
                on=lambda d: run_job(self.ctl, "バックアップ", d["job"], lambda _j: self.reload(), retry=go),
                on_err=self._err,
            )

        go()

    def _restore(self, b: dict | None = None) -> None:
        b, name = b or self._selected(), self.name
        if not b or not name:
            return
        r = QMessageBox.warning(
            self,
            "バックアップから復元",
            f"{fmt_time(b.get('created_at'))} の状態に戻します。\n"
            "今の状態は「復元前」として自動でバックアップするので、あとから戻せます。\n\n復元しますか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r != QMessageBox.StandardButton.Yes:
            return
        self.ctl.call(
            "POST",
            f"/servers/{name}/backups/restore",
            {"backup_id": b["id"], "confirm_name": name},
            # もう一度:取り返しがつかない操作なので、確認からやり直す
            on=lambda d: run_job(self.ctl, "復元", d["job"], lambda _j: self.reload(), retry=lambda: self._restore(b)),
            on_err=self._err,
        )

    def _edit_note(self) -> None:
        b = self._selected()
        if not b:
            return
        note, ok = QInputDialog.getText(self, "メモ", "メモ", text=b.get("note", ""))
        if ok:
            self.ctl.call(
                "POST",
                f"/servers/{self.name}/backups/{b['id']}/note",
                {"note": note.strip()},
                on=lambda _d: self.reload(),
                on_err=self._err,
            )

    def _delete(self) -> None:
        b = self._selected()
        if not b:
            return
        r = QMessageBox.question(self, "バックアップを削除", f"{fmt_time(b.get('created_at'))} のバックアップを削除します(ごみ箱へ)。")
        if r != QMessageBox.StandardButton.Yes:
            return

        def err(e: Exception) -> None:
            if getattr(e, "code", "") == "no_trash":
                r2 = QMessageBox.warning(
                    self,
                    "ごみ箱に移せません",
                    "ごみ箱に移せませんでした。完全に削除しますか?(元に戻せません)",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if r2 == QMessageBox.StandardButton.Yes:
                    self.ctl.call(
                        "POST", f"/servers/{self.name}/backups/{b['id']}/delete", {"permanent": True}, on=lambda _d: self.reload()
                    )
                return
            self._err(e)

        self.ctl.call("POST", f"/servers/{self.name}/backups/{b['id']}/delete", {}, on=lambda _d: self.reload(), on_err=err)

    def _settings(self) -> None:
        name = self.name
        if not name:
            return

        def got(b: dict) -> None:
            d = BackupSettingsDialog(self, b)
            if d.exec() == QDialog.DialogCode.Accepted:
                self.ctl.call(
                    "POST",
                    f"/servers/{name}/backup-settings",
                    d.value(),
                    on=lambda _r: self.ctl.toast("バックアップの設定を保存しました", 4000),
                    on_err=self._err,
                )

        self.ctl.call("GET", f"/servers/{name}/backup-settings", on=got, on_err=self._err)

    def _open_dir(self) -> None:
        if not self.dir:
            return
        os.makedirs(self.dir, exist_ok=True)
        if os.name == "nt":
            os.startfile(self.dir)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", self.dir])
        else:
            subprocess.Popen(["xdg-open", self.dir])


class BackupSettingsDialog(QDialog):
    """自動バックアップの設定(間隔・止まっているとき・残す数・日数)。"""

    INTERVALS = [(f"{h}時間ごと", f"interval:{h}") for h in sc.BACKUP_HOURS] + [("毎日決まった時間", "daily:0")]

    def __init__(self, parent: QWidget, b: dict) -> None:
        from .schedule_tab import DayPicker, fmt_when, time_edit

        super().__init__(parent)
        self._fmt_when = fmt_when
        self.b = b
        self.setWindowTitle("バックアップの設定")
        self.setMinimumWidth(680)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(14)
        v.addWidget(_lb("バックアップの設定", "H2"))
        self.enabled = Switch()
        self.enabled.setChecked(bool(b.get("enabled")))
        self.freq = QComboBox()
        for lab, val in self.INTERVALS:
            self.freq.addItem(lab, val)
        cur = "daily:0" if b.get("mode") == "daily" else f"interval:{b.get('hours', 6)}"
        self.freq.setCurrentIndex(max(0, self.freq.findData(cur)))
        self.freq.setFixedWidth(200)
        self.time = time_edit(b.get("time", "03:00"))
        self.days = DayPicker(b.get("days", list(range(7))))
        self.skip = Switch()
        self.skip.setChecked(bool(b.get("skip_stopped", True)))
        self.keep = QSpinBox()
        self.keep.setRange(1, 999)
        self.keep.setValue(int(b.get("keep", 10)))
        self.keep.setSuffix(" 個")
        self.keep.setFixedWidth(110)
        self.max_days = QSpinBox()
        self.max_days.setRange(0, 3650)
        self.max_days.setSpecialValueText("決めない")
        self.max_days.setValue(int(b.get("max_days", 0)))
        self.max_days.setSuffix(" 日")
        self.max_days.setFixedWidth(110)
        self.row_time = SetRow("時間", "", self.time)
        self.row_days = SetRow("曜日", "", self.days)
        self.panel = SetPanel(
            [
                SetRow("自動バックアップ", "決めた間隔で、サーバーを止めずにバックアップを作ります。", self.enabled),
                SetRow("間隔", "「毎日決まった時間」なら、時間と曜日も選べます。", self.freq),
                self.row_time,
                self.row_days,
                SetRow("止まっているときはやらない", "サーバーが止まっている間は、中身が変わらないので作りません。", self.skip),
                SetRow("自動バックアップを残す数", "こえたら古い順にごみ箱へ。手動で作ったものは消しません。", self.keep),
                SetRow("古すぎるものを消す", "この日数より古い自動バックアップを消します。", self.max_days),
            ]
        )
        v.addWidget(self.panel)
        v.addStretch(1)
        row = QHBoxLayout()
        self.next_label = _lb("", "Muted")
        row.addWidget(self.next_label)
        row.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("保存")
        self.ok.setObjectName("Primary")
        self.ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        v.addLayout(row)
        self.freq.currentIndexChanged.connect(lambda *_: self._sync())
        self.enabled.toggled.connect(lambda *_: self._sync())
        self.time.timeChanged.connect(lambda *_: self._sync())
        for btn in self.days.btns:
            btn.toggled.connect(lambda *_: self._sync())
        self._sync()

    def _sync(self) -> None:
        import datetime as _d

        mode = self._mode()[0]
        daily = mode == "daily"
        for r, ln in ((self.row_time, 2), (self.row_days, 3)):
            r.setVisible(daily)
            if self.panel.lines[ln] is not None:
                self.panel.lines[ln].setVisible(daily)
        ok = not daily or bool(self.days.days())
        self.ok.setEnabled(ok)
        if not self.enabled.isChecked():
            self.next_label.setText("自動バックアップはオフです")
        elif not ok:
            self.next_label.setText("曜日を1つ以上選んでください")
        else:
            prev = dict(self.b)
            try:
                nb = sc.next_backup(sc.clean_backup(self.value(), prev), _d.datetime.now())
            except sc.ScheduleError:
                nb = None
            self.next_label.setText(f"次回: {self._fmt_when(nb.timestamp())}" if nb else "")
        from .schedule_tab import _fit

        _fit(self)

    def _mode(self) -> tuple[str, int]:
        mode, hours = str(self.freq.currentData()).split(":")
        return mode, int(hours)

    def value(self) -> dict:
        mode, hours = self._mode()
        d = {
            "enabled": self.enabled.isChecked(),
            "mode": mode,
            "skip_stopped": self.skip.isChecked(),
            "keep": self.keep.value(),
            "max_days": self.max_days.value(),
            "time": self.time.time().toString("HH:mm"),
            "days": self.days.days() or list(range(7)),
        }
        if mode == "interval":
            d["hours"] = hours
        return d
