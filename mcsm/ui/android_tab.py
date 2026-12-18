"""API & Remote > Android版: スマホのアプリの入手・つなぎ方・できること。
アプリは Web版の入口を使うので、Web版(LAN)がオンなら使える。
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .theme import WARN
from .widgets import Fold
from .widgets import wrap_label as _lb

if TYPE_CHECKING:
    from .main_window import MainWindow

RELEASES = "https://github.com/sunaneko1223/MCSM-Android/releases/latest"
LATEST_API = "https://api.github.com/repos/sunaneko1223/MCSM-Android/releases/latest"
APK_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}\.apk$")


def apk_name(release: dict) -> str:
    """GitHub の releases/latest の返事から APK のファイル名。取れなければ「最新版」。"""
    assets = release.get("assets") if isinstance(release, dict) else None
    if isinstance(assets, list):
        for a in assets:
            name = a.get("name", "") if isinstance(a, dict) else ""
            if APK_RE.match(name):
                return name
    return "最新版"


class AndroidTab(QScrollArea):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        from .web_tab import qr_label

        self.ctl = ctl
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(14)
        # 1. 入手
        get = Fold("Android アプリを入手", "android/get", default_open=True)
        card = QFrame()
        card.setObjectName("ClientCard")
        h = QHBoxLayout(card)
        h.setContentsMargins(16, 14, 16, 14)
        h.setSpacing(18)
        h.addWidget(qr_label(RELEASES, 150))
        cv = QVBoxLayout()
        cv.setSpacing(6)
        self.apk = _lb("最新版", "RowTitle")
        cv.addWidget(self.apk)
        cv.addWidget(
            _lb(
                "スマホで QR を読むと、GitHub のダウンロードページが開きます。APK を入れてください"
                "(初めてのときだけ「この提供元のアプリを許可」が要ります)。"
                "そのあとの更新は、アプリの「アプリ設定 > アプリの更新」からできます。",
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
        get.body.addWidget(card)
        v.addWidget(get)
        # 2. つなぎ方
        how = Fold("つなぎ方", "android/how", default_open=True)
        self.off_note = QFrame()
        nh = QHBoxLayout(self.off_note)
        nh.setContentsMargins(0, 0, 0, 0)
        nh.addWidget(_lb("Web版の入口がすべてオフなので、アプリからつなげません。", color=WARN), 1)
        go = QPushButton("Web版の設定へ")
        go.clicked.connect(lambda: self.ctl.remote_page.show_tab(1))
        nh.addWidget(go)
        self.off_note.setVisible(False)
        how.body.addWidget(self.off_note)
        steps = _lb(
            "1. Web版タブで LAN をオンにする(家の外から使うなら、インターネットか Tailscale も)\n"
            "2. アプリで「QR を読む」→ Web版タブの QR か、招待リンクの QR を読む\n"
            "3. アカウントを作る(ログインする)→ この PC で許可する",
            "Muted",
        )
        steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        how.body.addWidget(steps)
        v.addWidget(how)
        # 3. できること
        can = Fold("Android版でできること", "android/can", default_open=True)
        can.body.addWidget(
            _lb(
                "・通知(常駐・15分ごとの確認)\n・いくつもの PC の切り替え\n"
                "・スマホのファイルを送る・ワールドを持ち帰る\n・アプリの中で更新",
                "Muted",
            )
        )
        v.addWidget(can)
        v.addStretch(1)
        self.setWidget(body)
        self._net = QNetworkAccessManager(self)
        self._asked = False

    def load(self) -> None:
        self.ctl.call("GET", "/web/config", on=lambda d: self.off_note.setVisible(not d.get("enabled")), on_err=lambda _e: None)
        if self._asked:  # GitHub に聞くのは最初の1回だけ
            return
        self._asked = True
        req = QNetworkRequest(QUrl(LATEST_API))
        req.setRawHeader(b"User-Agent", b"MCSM")
        req.setRawHeader(b"Accept", b"application/vnd.github+json")
        reply = self._net.get(req)
        reply.finished.connect(lambda: self._got_release(reply))

    def _got_release(self, reply: QNetworkReply) -> None:
        try:
            if reply.error() == QNetworkReply.NetworkError.NoError:
                self.apk.setText(apk_name(json.loads(bytes(reply.readAll().data()) or b"{}")))
        except ValueError:
            pass  # 取れないときは「最新版」のまま
        finally:
            reply.deleteLater()
