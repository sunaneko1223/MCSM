"""API & Remote > Android版: スマホのアプリの入手と使い方。アプリは Web版の入口を使うので、Web版がオンなら使える。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

RELEASES = "https://github.com/sunaneko1223/MCSM-Android/releases/latest"


def _lb(text: str, obj: str | None = None) -> QLabel:
    lb = QLabel(text)
    lb.setWordWrap(True)
    if obj:
        lb.setObjectName(obj)
    return lb


class AndroidTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        from .web_tab import qr_label

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        card = QFrame()
        card.setObjectName("ClientCard")
        h = QHBoxLayout(card)
        h.setContentsMargins(16, 14, 16, 14)
        h.setSpacing(18)
        h.addWidget(qr_label(RELEASES, 150))
        cv = QVBoxLayout()
        cv.setSpacing(6)
        cv.addWidget(_lb("Android アプリを入手", "RowTitle"))
        cv.addWidget(
            _lb(
                "スマホで QR を読むと、GitHub のダウンロードページが開きます。いちばん新しい APK を入れてください"
                "(初めてのときだけ「この提供元のアプリを許可」が要ります)。"
                "アプリの更新は、アプリの「アプリ設定 > アプリの更新」からできます。",
                "RowDesc",
            )
        )
        row = QHBoxLayout()
        op = QPushButton("ダウンロードページを開く")
        op.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES)))
        row.addWidget(op)
        row.addStretch(1)
        cv.addLayout(row)
        cv.addStretch(1)
        h.addLayout(cv, 1)
        v.addWidget(card)
        v.addWidget(_lb("つなぎ方", "H2"))
        steps = _lb(
            "1. この PC で「Web版」をオンにする(アプリは Web版の入口を使います)\n"
            "2. アプリで「QR を読む」→「Web版」タブのアドレスの QR か、招待リンクの QR を読む\n"
            "3. ログイン(またはアカウントを作る)→ この PC で「許可」\n"
            "家の外から使うときは、「Web版 > インターネットから使う」もオンにしてください。"
            "アカウント・役割・端末は「Web版」タブで管理します。",
            "Muted",
        )
        steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(steps)
        v.addStretch(1)
