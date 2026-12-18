"""API & Remote > Web版(PC側): 入口(LAN・インターネット・Tailscale)のオン/オフとアドレス・QR。
アカウントと端末はアカウントタブ(account_tab.py)。招待のダイアログ・権限の欄はここに置いて、そちらから使う。
新しいアカウント・端末の許可は WebApproveDialog(MainWindow が出す)。
"""

from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .app_settings import SetPanel, SetRow
from .widgets import Fold, Switch
from .widgets import wrap_label as _lb

if TYPE_CHECKING:
    from .main_window import MainWindow

ROLES = (("admin", "管理者", "すべての操作(サーバーの作成・削除・設定も)"),
         ("operator", "オペレーター", "起動・停止・コマンド・プレイヤー管理・バックアップ"),
         ("viewer", "見るだけ", "状態・コンソール・プレイヤー・モニターを見るだけ"))  # fmt: skip
ROLE_COLOR = {"admin": "#60a5fa", "operator": "#8b5cf6", "viewer": "#64748b"}


def is_internet_ip(ip: str) -> bool:
    """画面の目安(IP BAN のチェックを出すか)。最後に決めるのはコア。"""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    tailnet = a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10")
    return not (a.is_private or a.is_loopback or a.is_link_local or tailnet)


def where_text(ip: str) -> str:
    """場所の表示。アドレスのあとに 家の中 / 家の外 を付ける。"""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip  # IP でなければ(空・ホスト名など)ラベルを付けない
    a = getattr(a, "ipv4_mapped", None) or a
    if a.is_unspecified or a.is_multicast:
        return ip  # 決めつけない
    if a.is_loopback:
        label = "この PC"
    elif a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"):
        label = "Tailscale"
    elif a.is_private or a.is_link_local:
        label = "家の中"
    elif a.is_global:
        label = "家の外"
    else:
        return ip
    return f"{ip}({label})"


def qr_label(text: str, px: int = 150) -> QLabel:
    """QR コード(segno が無ければアドレスの文字だけ)。"""
    lb = QLabel()
    try:
        import segno

        m = segno.make(text, error="m").matrix
    except Exception:
        lb.setText("(QR を作れませんでした)")
        return lb
    n, b = len(m), 4
    cell = max(2, px // (n + 2 * b))
    img = QImage((n + 2 * b) * cell, (n + 2 * b) * cell, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    for y, row in enumerate(m):
        for x, v in enumerate(row):
            if v:
                p.fillRect((x + b) * cell, (y + b) * cell, cell, cell, QColor("black"))
    p.end()
    lb.setPixmap(QPixmap.fromImage(img))
    lb.setToolTip(text)
    return lb


class RoleServersBox(QWidget):
    """役割(ラジオ)とサーバー(すべて / 選んだもの)。許可・編集で使う。"""

    def __init__(self, servers: list[str], role: str = "viewer", chosen=None) -> None:
        super().__init__()
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(16)
        g.addWidget(_lb("役割", "Muted"), 0, 0, Qt.AlignmentFlag.AlignTop)
        rv = QVBoxLayout()
        self.roles = QButtonGroup(self)
        self.role_btn: dict[str, QRadioButton] = {}
        for key, label, desc in ROLES:
            rb = QRadioButton(f"{label} — {desc}")
            rb.setChecked(key == role)
            rb.toggled.connect(self._sync)
            self.roles.addButton(rb)
            self.role_btn[key] = rb
            rv.addWidget(rb)
        g.addLayout(rv, 0, 1)
        g.addWidget(_lb("サーバー", "Muted"), 1, 0, Qt.AlignmentFlag.AlignTop)
        sv = QVBoxLayout()
        self.all = QRadioButton("すべてのサーバー(あとで作ったものも)")
        self.pick = QRadioButton("選んだサーバーだけ")
        grp = QButtonGroup(self)
        grp.addButton(self.all)
        grp.addButton(self.pick)
        (self.all if chosen == "*" else self.pick).setChecked(True)
        sv.addWidget(self.all)
        sv.addWidget(self.pick)
        hb = QHBoxLayout()
        hb.setContentsMargins(26, 0, 0, 0)
        self.boxes: dict[str, QCheckBox] = {}
        for s in servers:
            cb = QCheckBox(s)
            cb.setChecked(isinstance(chosen, list) and s in chosen)
            self.boxes[s] = cb
            hb.addWidget(cb)
        hb.addStretch(1)
        sv.addLayout(hb)
        g.addLayout(sv, 1, 1)
        self.pick.toggled.connect(self._sync)
        self._sync()

    def _sync(self, *_a) -> None:
        admin = self.role_btn["admin"].isChecked()
        self.all.setEnabled(not admin)
        self.pick.setEnabled(not admin)
        if admin:
            self.all.setChecked(True)
        for cb in self.boxes.values():
            cb.setEnabled(self.pick.isChecked() and not admin)

    def value(self) -> tuple[str, list[str] | str]:
        role = next(k for k, b in self.role_btn.items() if b.isChecked())
        if role == "admin" or self.all.isChecked():
            return role, "*"
        return role, [s for s, cb in self.boxes.items() if cb.isChecked()]


def ask_role(parent: QWidget, title: str, servers: list[str], role: str = "viewer", chosen=None) -> tuple[str, list[str] | str] | None:
    """役割とサーバーを選ぶダイアログ。閉じたら None。"""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setMinimumWidth(600)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(24, 20, 24, 20)
    head = QLabel(title)
    head.setObjectName("H2")
    head.setTextFormat(Qt.TextFormat.PlainText)
    v.addWidget(head)
    box = RoleServersBox(servers, role, chosen if chosen is not None else [])
    v.addWidget(box)
    r = QHBoxLayout()
    r.addStretch(1)
    c = QPushButton("キャンセル")
    c.clicked.connect(dlg.reject)
    ok = QPushButton("保存")
    ok.setObjectName("Primary")
    ok.clicked.connect(dlg.accept)
    r.addWidget(c)
    r.addWidget(ok)
    v.addLayout(r)
    return box.value() if dlg.exec() == QDialog.DialogCode.Accepted else None


class WebApproveDialog(QDialog):
    """新しいアカウント・端末の許可(確認コードを見比べてもらう)。権限は許可のあとで別に聞く。"""

    def __init__(self, parent: QWidget, p: dict) -> None:
        super().__init__(parent)
        account = p.get("kind") == "account"
        self.setWindowTitle("新しいアカウント" if account else "新しい端末")
        self.setMinimumWidth(600)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(10)
        v.addWidget(_lb("新しいアカウントを許可しますか？" if account else "新しい端末からのログインを許可しますか？", "H2"))
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        code = str(p.get("code", ""))
        for i, (k, val) in enumerate(
            (("名前" if account else "アカウント", p.get("name", "")), ("端末", p.get("label", "")), ("場所", where_text(p.get("ip", ""))),
             ("確認コード", f"{code[:3]} {code[3:]}"))
        ):  # fmt: skip
            g.addWidget(_lb(k, "Muted"), i, 0)
            x = _lb(str(val))
            x.setTextFormat(Qt.TextFormat.PlainText)
            if k == "確認コード":
                x.setStyleSheet("font-size:18pt;font-weight:bold;letter-spacing:4px")
            g.addWidget(x, i, 1)
        v.addLayout(g)
        v.addWidget(
            _lb(
                "相手の画面にも同じ確認コードが出ています。同じなら許可してください。心当たりがなければ拒否してください。"
                + ("許可すると、次に役割とサーバーを選べます。" if account else ""),
                "Muted",
            )
        )
        row = QHBoxLayout()
        row.addStretch(1)
        no = QPushButton("拒否")
        no.clicked.connect(self.reject)
        ok = QPushButton("許可")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(no)
        row.addWidget(ok)
        v.addLayout(row)


class WebTab(QScrollArea):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.info: dict = {}
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(14)
        self.enabled = Switch()
        self.enabled.toggled.connect(self._set_enabled)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setMaximumWidth(110)
        self.port.editingFinished.connect(self._set_port)
        self.fw_btn = QPushButton("許可する")
        self.fw_btn.clicked.connect(self._fw_allow)
        self.fw_row = SetRow("Windows ファイアウォール", "確かめています…", self.fw_btn)
        self.fw_state = ""
        from .tailscale_ui import TailscaleSection
        from .web_external_ui import ExternalSection

        self.external = ExternalSection(ctl)
        self.external.on_state = self._ext_state
        self.tailscale = TailscaleSection(ctl)
        self.tailscale.on_state = self._ts_state
        self.ts_sw = Switch()  # Tailscale の中から・Funnel のどちらかがオン
        self.ts_sw.toggled.connect(self._set_ts)
        # 1. 基本設定: 3つの入口のオン/オフ
        basic = Fold("基本設定", "web/basic", default_open=True)
        self.row_ext = SetRow("インターネット", "家の外のスマホ・友達からも、HTTPS(鍵マーク)で使えます。", self.external.enabled)
        self.row_ts = SetRow("Tailscale", "ポートを開けられないときに。Tailscale(無料・アカウントが要ります)を通して使います。", self.ts_sw)
        basic.body.addWidget(
            SetPanel(
                [
                    SetRow("LAN", "同じ Wi-Fi のスマホ・PC のブラウザやアプリから MCSM を使えます。", self.enabled),
                    self.row_ext,
                    self.row_ts,
                ]
            )
        )
        self.lan_note = _lb("インターネットと Tailscale は、LAN をオンにすると使えます。", "Muted")
        basic.body.addWidget(self.lan_note)
        v.addWidget(basic)
        # 2. LAN
        self.lan_fold = Fold("LAN", "web/lan", default_open=True)
        self.lan_fold.body.addWidget(SetPanel([SetRow("ポート", "Web版の入口(TCP)。", self.port), self.fw_row]))
        self.addr_card = QFrame()
        self.addr_card.setObjectName("ClientCard")
        self.addr_lay = QHBoxLayout(self.addr_card)
        self.addr_lay.setContentsMargins(16, 12, 16, 12)
        self.addr_lay.setSpacing(18)
        self.lan_fold.body.addWidget(self.addr_card)
        v.addWidget(self.lan_fold)
        # 3. インターネット(HTTPS)
        self.ext_fold = Fold("インターネット", "web/internet")
        self.ext_fold.body.addWidget(self.external)
        self.ext_fold.setVisible(False)  # オンだと分かってから出す
        v.addWidget(self.ext_fold)
        # 4. Tailscale
        self.ts_fold = Fold("Tailscale", "web/tailscale")
        self.ts_fold.body.addWidget(self.tailscale)
        self.ts_fold.setVisible(False)
        v.addWidget(self.ts_fold)
        v.addStretch(1)
        self.setWidget(body)

    # ---- 読み込み ----
    def load(self) -> None:
        self.ctl.call("GET", "/web/config", on=self._got_config)
        self.ctl.call("GET", "/web/firewall", on=self._got_fw, on_err=lambda _e: None)
        self.external.load()
        self.external.load_fw()
        self.tailscale.load()

    # ---- ファイアウォール(スマホからつながらない原因のいちばん多いもの)----
    def _got_fw(self, st: dict) -> None:
        self.fw_state = st.get("state", "")
        self.fw_row.setVisible(bool(st.get("supported")))
        if st.get("block"):
            msg = (
                "Web版を止めるルールがあります(「アクセスを許可しますか?」で許可しなかったときに作られます)。"
                "スマホからつながりません。「許可する」で直します。"
            )
            self.fw_btn.setText("許可する")
        elif self.fw_state == "mine":
            msg = f"同じ Wi-Fi・LAN の中から {st.get('ports', '')} に入れます。"
            self.fw_btn.setText("許可し直す")
        elif self.fw_state == "stale":
            msg = "ポートが変わりました。許可し直さないと、スマホからつながりません。"
            self.fw_btn.setText("許可し直す")
        else:
            msg = "まだ許可していません。スマホなど別の端末からつなぐには許可が必要です(この PC のブラウザは許可なしで使えます)。"
            self.fw_btn.setText("許可する")
        self.fw_row.desc.setText(msg + "\n許可するのは同じ Wi-Fi・LAN の中からだけ。Windows の確認(管理者)が1回出ます。")
        self.fw_row.desc.setVisible(True)
        self.fw_btn.setEnabled(True)

    def _fw_allow(self) -> None:
        self.fw_btn.setEnabled(False)
        self.fw_row.desc.setText("Windows の確認に「はい」を押してください…")
        self.ctl.call(
            "POST",
            "/web/firewall",
            {},
            on=lambda st: (self._got_fw(st), self.ctl.toast("ファイアウォールで Web版を許可しました")),
            on_err=lambda e: (QMessageBox.warning(self, "Windows ファイアウォール", getattr(e, "message", str(e))), self.load()),
        )

    def ask_firewall(self) -> None:
        """オンにした直後・起動したとき: まだ許可していなければ聞く(同時に2つ出さない)。"""
        if getattr(self, "_asking", False):
            return
        self._asking = True

        def got(st: dict) -> None:
            self._got_fw(st)
            if not st.get("supported") or (st.get("state") == "mine" and not st.get("block")):
                self._asking = False
                return
            r = QMessageBox.question(
                self,
                "Windows ファイアウォール",
                "スマホなど別の端末からつなぐには、Windows ファイアウォールで Web版を許可する必要があります。\n"
                "同じ Wi-Fi・LAN の中からだけ許可します(Windows の確認が1回出ます)。\n\n今、許可しますか?",
            )
            self._asking = False
            if r == QMessageBox.StandardButton.Yes:
                self._fw_allow()

        def err(_e) -> None:
            self._asking = False

        self.ctl.call("GET", "/web/firewall", on=got, on_err=err)

    def _got_config(self, d: dict) -> None:
        self.info = d
        self.ctl.got_web_config(d)
        for w, val in ((self.enabled, d.get("enabled")), (self.port, d.get("port", 8790))):
            w.blockSignals(True)
            w.setChecked(bool(val)) if w is self.enabled else w.setValue(int(val))
            w.blockSignals(False)
        while self.addr_lay.count():  # 中身は1つの入れ物ごと作り直す
            it = self.addr_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        box = QWidget()
        box.setStyleSheet("background: transparent")
        self.addr_lay.addWidget(box)
        inner = QHBoxLayout(box)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(18)
        addrs = d.get("addresses") or []
        on = bool(d.get("running"))
        lan = bool(d.get("enabled"))
        self.lan_fold.setVisible(lan)
        self.lan_note.setVisible(not lan)
        for row in (self.row_ext, self.row_ts):
            row.setEnabled(lan)  # LAN を切ると、インターネットと Tailscale も止まる
        if on and addrs:
            inner.addWidget(qr_label(addrs[0] + "/"))
        cv = QVBoxLayout()
        cv.setSpacing(6)
        cv.addWidget(_lb("Web版のアドレス", "RowTitle"))
        if on:
            a = _lb(addrs[0] if addrs else "")
            a.setStyleSheet("font-size:15pt;font-weight:bold;color:#34d399")
            a.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cv.addWidget(a)
            if len(addrs) > 1:
                cv.addWidget(_lb("ほかのアドレス: " + "  ".join(addrs[1:]), "RowDesc"))
            cv.addWidget(
                _lb(
                    "同じ Wi-Fi のスマホで QR を読むか、ブラウザにこのアドレスを入れてください。\n"
                    "初めての端末でログインすると、この PC に「許可しますか？」が出ます。",
                    "RowDesc",
                )
            )
            r = QHBoxLayout()
            cp = QPushButton("コピー")
            cp.clicked.connect(lambda: (QGuiApplication.clipboard().setText(addrs[0]), self.ctl.toast("コピーしました")))
            op = QPushButton("ブラウザで開く")
            from PySide6.QtCore import QUrl

            op.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(addrs[0])))
            r.addWidget(cp)
            r.addWidget(op)
            r.addStretch(1)
            cv.addLayout(r)
        else:
            msg = d.get("error") or "Web版はオフです。上のスイッチでオンにすると、アドレスと QR が出ます。"
            cv.addWidget(_lb(msg, "RowDesc"))
        cv.addStretch(1)
        inner.addLayout(cv, 1)

    # ---- インターネット・Tailscale のオン/オフ ----
    def _ext_state(self, on: bool) -> None:
        self.ext_fold.setVisible(on)

    def _ts_state(self, tail: bool, funnel: bool) -> None:
        self.ts_sw.blockSignals(True)
        self.ts_sw.setChecked(tail or funnel)
        self.ts_sw.blockSignals(False)
        self.ts_fold.setVisible(tail or funnel or self.ts_sw.isChecked())

    def _set_ts(self, on: bool) -> None:
        self.ts_fold.setVisible(on)
        if on:
            self.ts_fold.set_open(True)
            self.tailscale.sw_tail.setChecked(True)  # まずは「Tailscale の中から」
        else:
            for sw in (self.tailscale.sw_funnel, self.tailscale.sw_tail):
                sw.setChecked(False)

    # ---- 操作 ----
    def _set_enabled(self, on: bool) -> None:
        self.ctl.call(
            "PUT",
            "/web/config",
            {"enabled": on},
            on=lambda d: (self._got_config(d), on and d.get("running") and self.ask_firewall()),
            on_err=self._err,
        )

    def _set_port(self) -> None:
        if self.port.value() != int(self.info.get("port", 0) or 0):
            self.ctl.call(
                "PUT", "/web/config", {"port": self.port.value()}, on=lambda d: (self._got_config(d), self.ask_firewall()), on_err=self._err
            )

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "Web版", getattr(e, "message", str(e)))
        self.load()



def _ago(t: float) -> str:
    import time

    s = time.time() - (t or 0)
    return "今" if s < 90 else f"{int(s // 60)}分前" if s < 3600 else f"{int(s // 3600)}時間前" if s < 86400 else f"{int(s // 86400)}日前"
