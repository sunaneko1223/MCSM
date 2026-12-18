"""Tailscale(設計: 2026-12-07 の画面案)。

- TailscaleSection: API & Remote > Web版(「インターネットから使う」の下)
- TailscaleServerCard: サーバー > 設定 > ポート(UPnP の下)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from .app_settings import SetPanel, SetRow, _lb
from .widgets import Switch

if TYPE_CHECKING:
    from .main_window import MainWindow


def _status_text(d: dict) -> str:
    if not d.get("installed"):
        return "Tailscale が入っていません。入れてログインすると使えます(無料・アカウントが要ります)。"
    if not d.get("ready"):
        return "Tailscale にログインしていません。Tailscale のアプリからログインしてください。"
    return f"入っていて、ログインしています ・ この PC: {d.get('name', '')}({d.get('ipv4', '')})"


def _set(sw: Switch, on: bool) -> None:
    sw.blockSignals(True)
    sw.setChecked(on)
    sw.blockSignals(False)


class _Base(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.info: dict = {}

    def _warn(self, e) -> None:
        QMessageBox.warning(self, "Tailscale", getattr(e, "message", str(e)))

    def _status_bar(self, v: QVBoxLayout) -> None:
        self.st_row = SetRow("Tailscale", "", QWidget())
        bh = QHBoxLayout()
        self.get_btn = QPushButton("Tailscale を入手")
        self.get_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.info.get("download", "https://tailscale.com/download"))))
        self.retry_btn = QPushButton("もう一度確かめる")
        self.retry_btn.clicked.connect(self.load)
        bh.addWidget(self.get_btn)
        bh.addWidget(self.retry_btn)
        bh.addStretch(1)
        self.st_btns = QWidget()
        self.st_btns.setLayout(bh)

    def _show_status(self, d: dict) -> None:
        self.st_row.desc.setText(_status_text(d))
        self.st_row.desc.setVisible(True)
        self.st_btns.setVisible(not d.get("ready"))
        self.get_btn.setVisible(not d.get("installed"))

    def load(self) -> None:  # pragma: no cover - 上書きする
        raise NotImplementedError


class TailscaleSection(_Base):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__(ctl)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        self.on_state = None  # (Tailscale の中から, Funnel) が分かったら呼ぶ
        v.addWidget(_lb("ポートを開けられないときに。Tailscale は無料で使える外部サービスです(アカウントが要ります)。", "Muted"))
        self._status_bar(v)
        self.sw_tail = Switch()
        self.sw_tail.toggled.connect(self._set_tail)
        self.sw_funnel = Switch()
        self.sw_funnel.toggled.connect(self._set_funnel)
        self.row_tail = SetRow(
            "Tailscale から Web版に入れる",
            "自分のスマホにも Tailscale を入れて、同じアカウントでログインすると、家の外から使えます。"
            "ファイアウォールで Tailscale(100.64.0.0/10)からだけ許可します(Windows の確認が1回出ます)。",
            self.sw_tail,
        )
        self.row_funnel = SetRow(
            "だれでも開けるようにする(Funnel)",
            "開く人は Tailscale がいりません。証明書も Tailscale が用意します。"
            "初めてオンにするとき、Tailscale のページで「Funnel を許可」を押します(ブラウザが開きます)。",
            self.sw_funnel,
        )
        v.addWidget(SetPanel([self.st_row, self.row_tail, self.row_funnel]))
        v.addWidget(self.st_btns)
        # アドレス
        self.addr = QFrame()
        self.addr.setObjectName("ClientCard")
        self.addr_lay = QHBoxLayout(self.addr)
        self.addr_lay.setContentsMargins(16, 12, 16, 12)
        self.addr_lay.setSpacing(18)
        v.addWidget(self.addr)
        self.note = _lb("", "Muted")
        v.addWidget(self.note)

    def load(self) -> None:
        self.ctl.call("GET", "/web/tailscale", on=self._got, on_err=lambda _e: None)

    def _got(self, d: dict) -> None:
        self.info = d
        self._show_status(d)
        ready = bool(d.get("ready"))
        for row in (self.row_tail, self.row_funnel):
            row.setEnabled(ready)
        self.row_tail.setVisible(bool(d.get("fw_supported", True)))
        _set(self.sw_tail, bool(d.get("allowed")))
        _set(self.sw_funnel, bool(d.get("funnel")))
        if self.on_state:
            self.on_state(bool(d.get("allowed")), bool(d.get("funnel")))
        msg = d.get("error") or ""
        self.note.setText(msg)
        self.note.setVisible(bool(msg))
        while self.addr_lay.count():
            it = self.addr_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        urls = d.get("urls") or {}
        box = QWidget()
        box.setStyleSheet("background: transparent")
        bh = QHBoxLayout(box)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(18)
        main = urls.get("funnel") or (urls.get("tailnet") if d.get("allowed") else "")
        if main:
            from .web_tab import qr_label

            bh.addWidget(qr_label(main, 120))
        tv = QVBoxLayout()
        tv.setSpacing(6)
        tv.addWidget(_lb("アドレス", "RowTitle"))
        if urls.get("funnel"):
            tv.addWidget(_lb(f"だれでも(Funnel)\n{urls['funnel']}", None))
        if urls.get("tailnet") and d.get("allowed"):
            tv.addWidget(_lb(f"Tailscale の中\n{urls['tailnet']}", None))
        if not main:
            tv.addWidget(_lb("オンにすると、ここにアドレスが出ます。", "Muted"))
        else:
            tv.addWidget(_lb("招待リンクは Funnel のアドレスで作ります。Android アプリにもこのアドレスを覚えさせます。", "Muted"))
        tv.addStretch(1)
        bh.addLayout(tv, 1)
        self.addr_lay.addWidget(box)
        self.addr.setVisible(ready)

    def _set_tail(self, on: bool) -> None:
        self.sw_tail.setEnabled(False)
        self.ctl.call(
            "POST",
            "/web/tailscale/firewall",
            {"allow": on},
            on=lambda d: (self.sw_tail.setEnabled(True), self._got(d)),
            on_err=lambda e: (self.sw_tail.setEnabled(True), self._warn(e), self.load()),
        )

    def _set_funnel(self, on: bool) -> None:
        self.sw_funnel.setEnabled(False)
        self.note.setText("Tailscale に頼んでいます…")
        self.note.setVisible(True)

        def done(d: dict) -> None:
            self.sw_funnel.setEnabled(True)
            self._got(d)
            if d.get("enable_url"):
                r = QMessageBox.question(
                    self,
                    "Tailscale Funnel",
                    "この Tailscale では、まだ Funnel が許可されていません。\n"
                    "Tailscale のページを開くので「許可」を押して、そのあともう一度オンにしてください。\n\n今、開きますか?",
                )
                if r == QMessageBox.StandardButton.Yes:
                    QDesktopServices.openUrl(QUrl(d["enable_url"]))
                self.ctl.call("PUT", "/web/tailscale", {"funnel": False}, on=self._got)

        self.ctl.call(
            "PUT",
            "/web/tailscale",
            {"funnel": on},
            on=done,
            on_err=lambda e: (self.sw_funnel.setEnabled(True), self._warn(e), self.load()),
        )


class TailscaleServerCard(_Base):
    """サーバーの「ポート」: Tailscale から入れる。"""

    def __init__(self, ctl: MainWindow) -> None:
        super().__init__(ctl)
        self.name: str | None = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        v.addWidget(_lb("Tailscale でマイクラに入る", "H2"))
        self._status_bar(v)
        self.sw = Switch()
        self.sw.toggled.connect(self._set)
        self.row = SetRow("Tailscale から入れる", "", self.sw)
        v.addWidget(SetPanel([self.st_row, self.row]))
        v.addWidget(self.st_btns)
        self.addr_card = QFrame()
        self.addr_card.setObjectName("ClientCard")
        av = QVBoxLayout(self.addr_card)
        av.setContentsMargins(16, 12, 16, 12)
        av.setSpacing(6)
        av.addWidget(_lb("友達に教えるアドレス", "RowTitle"))
        ah = QHBoxLayout()
        self.addr = QLabel("")
        self.addr.setObjectName("RowTitle")
        ah.addWidget(self.addr, 1)
        cp = QPushButton("コピー")
        cp.clicked.connect(lambda: (QGuiApplication.clipboard().setText(self.addr.text()), self.ctl.toast("コピーしました")))
        ah.addWidget(cp)
        av.addLayout(ah)
        self.addr_ip = _lb("", "Muted")
        av.addWidget(self.addr_ip)
        v.addWidget(self.addr_card)
        steps = QFrame()
        steps.setObjectName("ClientCard")
        sv = QVBoxLayout(steps)
        sv.setContentsMargins(16, 12, 16, 12)
        sv.addWidget(_lb("友達の入り方", "RowTitle"))
        sv.addWidget(_lb("1. 友達に Tailscale を入れて、アカウントを作ってもらう", None))
        sv.addWidget(_lb("2. この PC を友達に共有する(Tailscale の管理ページで、この PC の「…」→「Share」)", None))
        share = QPushButton("共有のページを開く")
        share.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.info.get("admin", "https://login.tailscale.com/admin/machines"))))
        hb = QHBoxLayout()
        hb.addWidget(share)
        hb.addStretch(1)
        sv.addLayout(hb)
        sv.addWidget(_lb("3. 友達はマイクラで上のアドレスに入る", None))
        sv.addWidget(
            _lb("Switch・PS・Xbox は Tailscale を入れられないので、この方法では入れません。統合版でも PC・スマホなら入れます。", "Muted")
        )
        v.addWidget(steps)
        self.steps = steps

    def show_server(self, name: str | None) -> None:
        self.name = name
        if name:
            self.load()

    def load(self) -> None:
        name = self.name
        if not name:
            return
        self.ctl.call("GET", f"/servers/{name}/tailscale", on=lambda d: self._got(name, d), on_err=lambda _e: None)

    def _got(self, name: str, d: dict) -> None:
        if name != self.name:
            return
        self.info = d
        self._show_status(d)
        ready = bool(d.get("ready"))
        self.row.setEnabled(ready and bool(d.get("fw_supported", True)))
        self.row.desc.setText(f"このサーバーのポート({d.get('ports', '')})を、Tailscale からだけ許可します(Windows の確認が1回出ます)。")
        self.row.desc.setVisible(True)
        _set(self.sw, bool(d.get("allowed")))
        self.addr.setText(d.get("address", ""))
        self.addr_ip.setText(f"名前で入れないときは {d['address_ip']}" if d.get("address_ip") else "")
        self.addr_card.setVisible(ready)
        self.steps.setVisible(ready)

    def _set(self, on: bool) -> None:
        name = self.name
        if not name:
            return
        self.sw.setEnabled(False)
        self.ctl.call(
            "POST",
            f"/servers/{name}/tailscale",
            {"allow": on},
            on=lambda d: (self.sw.setEnabled(True), self._got(name, d)),
            on_err=lambda e: (self.sw.setEnabled(True), self._warn(e), QTimer.singleShot(0, self.load)),
        )
