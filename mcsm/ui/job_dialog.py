"""時間がかかる処理(ジョブ)の進捗ダイアログ。閉じても処理はコアで続く。"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout

from . import theme
from .widgets import label

if TYPE_CHECKING:
    from .main_window import MainWindow


class JobDialog(QDialog):
    def __init__(
        self,
        ctl: MainWindow,
        title: str,
        job: dict,
        on_finish: Callable[[dict], None] | None = None,
        retry: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(ctl)
        self.ctl = ctl
        self.job_id = job["id"]
        self.on_finish = on_finish
        self.retry = retry
        self.finished_state: str | None = None
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        self.stage = label(job.get("stage", "準備中"), "H2")
        self.stage.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setStyleSheet(
            f"QProgressBar{{background:{theme.CARD}; border:1px solid {theme.LINE}; border-radius:8px; height:20px; text-align:center}}"
            f"QProgressBar::chunk{{background:{theme.ACCENT}; border-radius:7px}}"
        )
        self.msg = label("", "Muted")
        self.msg.setWordWrap(True)
        self.hint = label("この画面を閉じても、処理は裏で続きます。", "Muted")
        v.addWidget(self.stage)
        v.addWidget(self.bar)
        v.addWidget(self.msg)
        v.addWidget(self.hint)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = QPushButton("取り消す")
        self.cancel_btn.clicked.connect(self._cancel)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.clicked.connect(self.accept)
        self.retry_btn = QPushButton("もう一度")  # 失敗したときだけ出す(設計書 18-3)
        self.retry_btn.setObjectName("Primary")
        self.retry_btn.clicked.connect(self._retry)
        self.retry_btn.hide()
        row.addWidget(self.retry_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.close_btn)
        v.addLayout(row)
        ctl.watch_job(self.job_id, self.update_job)
        self.update_job(job)

    def update_job(self, job: dict) -> None:
        self.stage.setText(job.get("stage", ""))
        self.bar.setValue(int(job.get("percent", 0)))
        st = job.get("state")
        if st == "running" or self.finished_state:
            return
        self.finished_state = st
        self.cancel_btn.hide()
        self.hint.hide()
        if st == "error":
            self.stage.setText("失敗しました")
            self.msg.setText(job.get("message", ""))
            self.msg.setStyleSheet(f"color:{theme.DANGER}")
            if self.retry is not None:
                self.retry_btn.show()
        elif st == "cancelled":
            self.msg.setText("途中まで作ったファイルは片付けました。")
        if self.retry_btn.isHidden():
            self.close_btn.setObjectName("Primary")
            self.close_btn.setStyle(self.close_btn.style())
        if self.on_finish:
            self.on_finish(job)

    def _retry(self) -> None:
        fn = self.retry
        self.accept()
        if fn is not None:
            fn()  # 同じ内容でもう一度頼む(新しい進捗画面が開く)

    def _cancel(self) -> None:
        self.ctl.call("POST", f"/jobs/{self.job_id}/cancel", on=lambda _d: None, on_err=lambda _e: None)
        self.cancel_btn.setEnabled(False)
        self.stage.setText("取り消しています…")

    def done(self, r: int) -> None:
        self.ctl.unwatch_job(self.job_id, self.update_job)
        super().done(r)


def run_job(
    ctl: MainWindow,
    title: str,
    job: dict,
    on_finish: Callable[[dict], None] | None = None,
    retry: Callable[[], None] | None = None,
) -> JobDialog:
    dlg = JobDialog(ctl, title, job, on_finish, retry)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.show()
    return dlg
