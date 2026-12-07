"""ワールドタブ(設計書 15-2)。"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.creator import folder_name_problem
from .job_dialog import run_job
from .widgets import card

if TYPE_CHECKING:
    from .main_window import MainWindow


def fmt_size(n: int | None) -> str:
    if not n:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return "—"


def fmt_time(t: float | None) -> str:
    return _dt.datetime.fromtimestamp(t).strftime("%Y/%m/%d %H:%M") if t else "—"


class WorldsTab(QWidget):
    COLS = ("ワールド", "使用中", "容量", "最終更新", "フォルダ")

    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.data: dict = {}
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 14, 0, 0)
        v.setSpacing(10)
        # パネルの外・右上に [新規作成][削除][その他▾]
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        head.addStretch(1)
        v.addLayout(head)
        panel, pl = card()
        pl.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeader().setMinimumSectionSize(120)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        pl.addWidget(self.table, 1)
        v.addWidget(panel, 1)
        self.table.doubleClicked.connect(lambda _i: self.b_use.isEnabled() and self._use())
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        # 右上: 新規作成 / 削除 / その他(インポート・ダウンロード・リセット)。右クリックでも全部使える
        self.b_new = QPushButton("新規作成…")
        self.b_new.setObjectName("Primary")
        self.b_new.clicked.connect(self._new)
        self.b_delete = QPushButton("削除…")
        self.b_delete.setToolTip("使っていないワールドを消す(ごみ箱へ)")
        self.b_delete.setObjectName("Danger")
        self.b_delete.clicked.connect(self._delete)
        self.b_import = QAction("インポート…", self)
        self.b_import.setToolTip("zip やフォルダ(シングルのセーブデータなど)を取り込む")
        self.b_import.triggered.connect(self._import)
        self.b_export = QAction("ダウンロード(zip)…", self)
        self.b_export.triggered.connect(self._export)
        self.b_reset = QAction("リセット(作り直す)…", self)
        self.b_reset.triggered.connect(lambda: self._reset())
        self.b_use = QAction("このワールドを使う(次の起動から)", self)  # 右クリック・ダブルクリック
        self.b_use.triggered.connect(self._use)
        self.a_new = QAction("新規作成…", self)
        self.a_new.triggered.connect(self._new)
        self.a_delete = QAction("削除…", self)
        self.a_delete.triggered.connect(self._delete)
        self.b_more = QToolButton()
        self.b_more.setText("その他 ▾")
        self.b_more.setObjectName("MoreText")
        self.b_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more = QMenu(self.b_more)
        for a in (self.b_import, self.b_export, self.b_reset):
            more.addAction(a)
        self.b_more.setMenu(more)
        for wdg in (self.b_new, self.b_delete, self.b_more):
            head.addWidget(wdg)

    def show_server(self, name: str | None) -> None:
        self.name = name
        if name:
            self.reload()

    def reload(self) -> None:
        name = self.name
        if not name:
            return
        self.ctl.call("GET", f"/servers/{name}/worlds", on=lambda d: self._fill(name, d), on_err=self._err)

    def _fill(self, name: str, d: dict) -> None:
        if name != self.name:
            return
        self.data = d
        ws = d["worlds"]
        self.table.setRowCount(len(ws))
        for r, w in enumerate(ws):
            self.table.setItem(r, 0, QTableWidgetItem(w["name"]))
            self.table.setItem(r, 1, QTableWidgetItem("● 使用中" if w["active"] else ""))
            self.table.setItem(r, 2, QTableWidgetItem(fmt_size(w["size"]) if w["exists"] else "(まだ作られていません)"))
            self.table.setItem(r, 3, QTableWidgetItem(fmt_time(w["mtime"])))
            self.table.setItem(r, 4, QTableWidgetItem("、".join(w["parts"])))
        self.table.setToolTip(
            "サーバーが動いています。切り替え・作り直しは停止してから。書き出しは保存を一時停止して行います。"
            if d.get("running")
            else "使うワールドを切り替えると、次の起動からそのワールドで遊べます。"
        )
        self._update_buttons()

    def _menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        self.table.selectRow(idx.row())
        self._update_buttons()
        m = QMenu(self)
        m.addAction(self.b_use)
        m.addSeparator()
        for a in (self.a_new, self.b_import, self.b_export, self.b_reset, self.a_delete):
            m.addAction(a)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _selected(self) -> dict | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.data["worlds"][rows[0].row()]

    def _stopped(self) -> bool:
        s = self.ctl.servers.get(self.name or "", {})
        return s.get("state") in ("STOPPED", "CRASHED")

    def _update_buttons(self) -> None:
        w = self._selected()
        stopped = self._stopped()
        self.b_use.setEnabled(bool(w and w["exists"] and not w["active"] and stopped))
        self.b_export.setEnabled(bool(w and w["exists"]))
        self.b_reset.setEnabled(bool(w and w["exists"] and stopped))
        self.b_delete.setEnabled(bool(w and w["exists"] and not w["active"] and stopped))
        self.b_new.setEnabled(stopped)
        self.a_new.setEnabled(stopped)
        self.a_delete.setEnabled(self.b_delete.isEnabled())
        self.b_new.setToolTip("" if stopped else "サーバーを停止してから使えます")

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "ワールド", getattr(e, "message", str(e)))

    # ---- 操作 ----
    def _use(self) -> None:
        w = self._selected()
        if w:
            self.ctl.call(
                "POST",
                f"/servers/{self.name}/worlds/active",
                {"world": w["name"]},
                on=lambda _d: (self.ctl.toast(f"「{w['name']}」を使います(次の起動から)"), self.reload()),
                on_err=self._err,
            )

    def _new(self) -> None:
        name = self.name
        if not name:
            return
        new, ok = QInputDialog.getText(self, "ワールドの新規作成", "新しいワールドの名前(フォルダ名)", QLineEdit.EchoMode.Normal, "world2")
        new = new.strip()
        if not ok or not new:
            return
        prob = folder_name_problem(new)
        if prob:
            QMessageBox.information(self, "ワールドの新規作成", prob)
            return
        seed, ok = QInputDialog.getText(self, "シード値", "シード値(空ならランダム)")
        if not ok:
            return
        self.ctl.call(
            "POST",
            f"/servers/{name}/worlds/new",
            {"world": new, "seed": seed.strip()},
            on=lambda _d: (self.ctl.toast(f"次の起動で「{new}」を新しく作ります"), self.reload()),
            on_err=self._err,
        )

    def _delete(self) -> None:
        w, name = self._selected(), self.name
        if not w or not name:
            return
        r = QMessageBox.warning(
            self,
            "ワールドを削除",
            f"ワールド「{w['name']}」を削除します。\nフォルダはごみ箱に移すので、間違えたときは元に戻せます。\n\n削除しますか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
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
                        "POST", f"/servers/{name}/worlds/delete", {"world": w["name"], "permanent": True}, on=lambda _d: self.reload()
                    )
                return
            self._err(e)

        self.ctl.call("POST", f"/servers/{name}/worlds/delete", {"world": w["name"]}, on=lambda _d: self.reload(), on_err=err)

    def _import(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("ワールドを取り込む")
        box.setText("何から取り込みますか?")
        b_zip = box.addButton("zipファイル", QMessageBox.ButtonRole.AcceptRole)
        b_dir = box.addButton("フォルダ", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is b_zip:
            src, _ = QFileDialog.getOpenFileName(self, "ワールドのzip", "", "zip・mcworld (*.zip *.mcworld)")
        elif box.clickedButton() is b_dir:
            src = QFileDialog.getExistingDirectory(self, "ワールドのフォルダ(シングルのセーブデータなど)")
        else:
            return
        if not src:
            return
        default = Path(src).stem if src.lower().endswith((".zip", ".mcworld")) else Path(src).name
        new, ok = QInputDialog.getText(self, "ワールドの名前", "サーバーの中での名前(フォルダ名)", QLineEdit.EchoMode.Normal, default)
        new = new.strip()
        if not ok or not new:
            return
        prob = folder_name_problem(new)
        if prob:
            QMessageBox.information(self, "ワールドの名前", prob)
            return
        activate = False
        if self._stopped():
            activate = (
                QMessageBox.question(self, "ワールドを取り込む", "取り込んだら、このワールドを使うようにしますか?")
                == QMessageBox.StandardButton.Yes
            )
        name = self.name
        body = {"source": src, "name": new, "activate": activate}

        def go() -> None:
            self.ctl.call(
                "POST",
                f"/servers/{name}/worlds/import",
                body,
                on=lambda d: run_job(self.ctl, "ワールドの取り込み", d["job"], lambda _j: self.reload(), retry=go),
                on_err=self._err,
            )

        go()

    def _export(self) -> None:
        w = self._selected()
        if not w:
            return
        out, _ = QFileDialog.getSaveFileName(self, "書き出し先", str(Path.home() / f"{w['name']}.zip"), "zip (*.zip)")
        if not out:
            return
        if not out.lower().endswith(".zip"):
            out += ".zip"
        name = self.name
        body = {"world": w["name"], "out_path": out}

        def go() -> None:
            self.ctl.call(
                "POST",
                f"/servers/{name}/worlds/export",
                body,
                on=lambda d: run_job(self.ctl, "ワールドの書き出し", d["job"], retry=go),
                on_err=self._err,
            )

        go()

    def _reset(self, w: dict | None = None) -> None:
        w = w or self._selected()
        name = self.name
        if not w or not name:
            return
        r = QMessageBox.warning(
            self,
            "ワールドを作り直す",
            f"ワールド「{w['name']}」を消して、次の起動で新しく作ります。\n"
            "消す前に自動でバックアップを取るので、あとから戻せます。\n\n作り直しますか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r != QMessageBox.StandardButton.Yes:
            return
        seed, ok = QInputDialog.getText(self, "シード値", "新しいシード値(空ならランダム。今の設定のままにするならキャンセル)")
        body = {"world": w["name"], "confirm_name": name, "seed": seed.strip() if ok else None}
        self.ctl.call(
            "POST",
            f"/servers/{name}/worlds/reset",
            body,
            # もう一度:取り返しがつかない操作なので、確認からやり直す
            on=lambda d: run_job(self.ctl, "ワールドの作り直し", d["job"], lambda _j: self.reload(), retry=lambda: self._reset(w)),
            on_err=self._err,
        )
