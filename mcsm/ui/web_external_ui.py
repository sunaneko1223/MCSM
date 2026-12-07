"""API & Remote > Web版 > インターネットから使う(PC側)。モックアップどおりの並び:
スイッチ・外向けのポート / アドレス(IPv6・IPv4・自分のドメイン)/ 証明書(自動・自分で用意)/ 外向けのアドレス(QR・テスト)/ Tailscale(今後)。
"""

from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .app_settings import SetPanel, SetRow
from .widgets import Switch

if TYPE_CHECKING:
    from .main_window import MainWindow

OK, WARN, BAD = theme.ACCENT, theme.WARN, theme.DANGER


def _lb(text: str = "", obj: str | None = None, color: str | None = None) -> QLabel:
    lb = QLabel(text)
    lb.setWordWrap(True)
    if obj:
        lb.setObjectName(obj)
    if color:
        lb.setStyleSheet(f"color:{color}")
    return lb


def _card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("ClientCard")
    v = QVBoxLayout(f)
    v.setContentsMargins(18, 14, 18, 14)
    v.setSpacing(10)
    return f, v


def _left(t: float | None) -> str:
    if not t:
        return ""
    s = t - time.time()
    if s <= 0:
        return "期限切れ"
    return f"あと{int(s // 86400)}日" if s >= 86400 else f"あと{int(s // 3600)}時間"


def _when(t: float | None) -> str:
    if not t:
        return "-"
    return time.strftime("%m/%d %H:%M", time.localtime(t))


class DropZone(QFrame):
    """証明書のファイルをドロップ / 選ぶ。"""

    def __init__(self, on_files) -> None:
        super().__init__()
        self.on_files = on_files
        self.setAcceptDrops(True)
        self.setObjectName("DropZone")
        self.setStyleSheet(
            f"QFrame#DropZone{{border:2px dashed {theme.BORDER};border-radius:10px;background:{theme.BG}}}"
            f'QFrame#DropZone[hover="true"]{{border-color:{theme.ACCENT}}}'
        )
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(6)
        v.addWidget(_lb("ここに証明書のファイルをドロップ"), 0, Qt.AlignmentFlag.AlignHCenter)
        b = QPushButton("ファイルを選ぶ")
        b.clicked.connect(self._choose)
        v.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        hint = _lb(".pfx / .p12(パスワードを聞きます)、または .pem(.crt)と .key の2つ", "RowDesc")
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        v.addWidget(hint)

    def _choose(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "証明書を選ぶ", "", "証明書 (*.pfx *.p12 *.pem *.crt *.cer *.key);;すべて (*)")
        if files:
            self.on_files(files)

    def _hover(self, on: bool) -> None:
        self.setProperty("hover", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hover(True)

    def dragLeaveEvent(self, _e) -> None:
        self._hover(False)

    def dropEvent(self, e) -> None:
        self._hover(False)
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            self.on_files(files)


class TermsDialog(QDialog):
    def __init__(self, parent: QWidget, url: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Let's Encrypt の利用規約")
        self.setMinimumWidth(520)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(10)
        v.addWidget(_lb("証明書(HTTPS の鍵マーク)は、非営利の Let's Encrypt から無料でもらいます", "H2"))
        v.addWidget(
            _lb(
                "MCSM がこの PC の IP アドレス(またはドメイン)の証明書を自動でもらい、更新します。アカウントの登録はいりません。"
                "もらうときに、Let's Encrypt が外からポート 80 にアクセスして確かめます。",
                "Muted",
            )
        )
        link = QLabel(f'<a href="{url}">Let\'s Encrypt の利用規約(Subscriber Agreement)を開く</a>')
        link.setOpenExternalLinks(True)
        v.addWidget(link)
        self.agree = QCheckBox("利用規約を読んで、同意します")
        v.addWidget(self.agree)
        row = QHBoxLayout()
        row.addStretch(1)
        no = QPushButton("キャンセル")
        no.clicked.connect(self.reject)
        self.ok = QPushButton("同意して使う")
        self.ok.setObjectName("Primary")
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self.accept)
        self.agree.toggled.connect(self.ok.setEnabled)
        row.addWidget(no)
        row.addWidget(self.ok)
        v.addLayout(row)


class ExternalSection(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.info: dict = {}
        self.fw_state = ""
        self.poll = QTimer(self)
        self.poll.setInterval(1500)
        self.poll.timeout.connect(self.load)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        v.addWidget(_lb("インターネットから使う", "H2"))
        # ---- スイッチ・ポート ----
        self.enabled = Switch()
        self.enabled.toggled.connect(self._toggle)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setMaximumWidth(110)
        self.port.editingFinished.connect(
            lambda: self._put({"port": self.port.value()}) if self.port.value() != self.info.get("port") else None
        )
        self.fw_btn = QPushButton("許可する")
        self.fw_btn.clicked.connect(self._fw_allow)
        self.fw_row = SetRow("Windows ファイアウォール(インターネット)", "", self.fw_btn)
        v.addWidget(
            SetPanel(
                [
                    SetRow(
                        "インターネットから使う",
                        "家の外のスマホ・友達からも、HTTPS(鍵マーク)で使えます。外部サービスのアカウントはいりません。",
                        self.enabled,
                    ),
                    SetRow("外向けのポート", "友達が入るときの番号(TCP)。MCSM がルーター(UPnP)とファイアウォールで開けます。", self.port),
                    self.fw_row,
                ]
            )
        )
        self.unavail = _lb("", color=WARN)
        self.unavail.setVisible(False)
        v.addWidget(self.unavail)
        self.body = QWidget()
        bv = QVBoxLayout(self.body)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(14)
        v.addWidget(self.body)
        # ---- アドレス ----
        card, cv = _card()
        cv.addWidget(_lb("アドレス", "RowTitle"))
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(8)
        self.fam: dict[str, tuple[QCheckBox, QLabel, QLabel]] = {}
        for i, (k, name) in enumerate((("v6", "IPv6"), ("v4", "IPv4"))):
            cb = QCheckBox(name)
            cb.toggled.connect(lambda on, key=k: self._put({key: on}))
            ip = _lb("")
            ip.setStyleSheet("font-family:Consolas,monospace")
            ip.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            st = _lb("")
            g.addWidget(cb, i, 0)
            g.addWidget(ip, i, 1)
            g.addWidget(st, i, 2)
            self.fam[k] = (cb, ip, st)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(2, 2)
        cv.addLayout(g)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(f"color:{theme.LINE}")
        cv.addWidget(line)
        dr = QHBoxLayout()
        dr.addWidget(_lb("自分のドメイン", "RowTitle"))
        self.domain = QLineEdit()
        self.domain.setPlaceholderText("mc.example.com(なくてもよい)")
        self.domain.editingFinished.connect(
            lambda: self._put({"domain": self.domain.text()}) if self.domain.text().strip().lower() != self.info.get("domain", "") else None
        )
        dr.addWidget(self.domain, 1)
        chk = QPushButton("確かめる")
        chk.clicked.connect(self._check_domain)
        dr.addWidget(chk)
        cv.addLayout(dr)
        self.domain_msg = _lb(
            "空なら IP アドレスを使います。入れると、そのドメインがこの PC を指しているか確かめてから使います。", "RowDesc"
        )
        cv.addWidget(self.domain_msg)
        bv.addWidget(card)
        # ---- 証明書 ----
        card, cv = _card()
        cv.addWidget(_lb("証明書", "RowTitle"))
        seg = QHBoxLayout()
        seg.setSpacing(8)
        self.mode_btn: dict[str, QPushButton] = {}
        for k, label in (("auto", "自動(Let's Encrypt・無料)"), ("manual", "自分で用意する")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, key=k: self._set_mode(key))
            seg.addWidget(b)
            self.mode_btn[k] = b
        seg.addStretch(1)
        cv.addLayout(seg)
        self.auto_box = QWidget()
        self.auto_box.setStyleSheet("background: transparent")
        ah = QHBoxLayout(self.auto_box)
        ah.setContentsMargins(0, 0, 0, 0)
        av = QVBoxLayout()
        self.cert_title = _lb("")
        self.cert_desc = _lb("", "RowDesc")
        av.addWidget(self.cert_title)
        av.addWidget(self.cert_desc)
        ah.addLayout(av, 1)
        self.renew_btn = QPushButton("今すぐ更新")
        self.renew_btn.clicked.connect(self._renew)
        ah.addWidget(self.renew_btn, 0, Qt.AlignmentFlag.AlignTop)
        cv.addWidget(self.auto_box)
        self.manual_box = QWidget()
        self.manual_box.setStyleSheet("QWidget#mbox{background: transparent}")
        self.manual_box.setObjectName("mbox")
        mv = QVBoxLayout(self.manual_box)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(8)
        self.drop = DropZone(self._upload)
        mv.addWidget(self.drop)
        mr = QHBoxLayout()
        self.manual_info = _lb("")
        mr.addWidget(self.manual_info, 1)
        self.remove_btn = QPushButton("外す")
        self.remove_btn.clicked.connect(self._remove_cert)
        mr.addWidget(self.remove_btn)
        mv.addLayout(mr)
        mv.addWidget(_lb("期限が30日を切ると、ここが黄色になります。自分で用意した証明書は、MCSM では更新しません。", "RowDesc"))
        cv.addWidget(self.manual_box)
        bv.addWidget(card)
        # ---- 外向けのアドレス ----
        card, cv = _card()
        row = QHBoxLayout()
        row.setSpacing(20)
        self.qr_box = QHBoxLayout()
        row.addLayout(self.qr_box)
        uv = QVBoxLayout()
        uv.setSpacing(8)
        uv.addWidget(_lb("外向けのアドレス", "RowTitle"))
        self.url_lay = QVBoxLayout()
        uv.addLayout(self.url_lay)
        self.url_hint = _lb("", "RowDesc")
        uv.addWidget(self.url_hint)
        tr = QHBoxLayout()
        self.test_btn = QPushButton("外から入れるかテスト")
        self.test_btn.setObjectName("Primary")
        self.test_btn.clicked.connect(self._renew)
        tr.addWidget(self.test_btn)
        self.test_msg = _lb("", "RowDesc")
        tr.addWidget(self.test_msg, 1)
        uv.addLayout(tr)
        uv.addStretch(1)
        row.addLayout(uv, 1)
        cv.addLayout(row)
        bv.addWidget(card)
        self.error = _lb("", color=BAD)
        bv.addWidget(self.error)
        # ---- Tailscale(今後)----
        ts = QFrame()
        ts.setStyleSheet(f"QFrame{{border:1px dashed {theme.BORDER};border-radius:12px}} QLabel{{border:0}}")
        th = QHBoxLayout(ts)
        th.setContentsMargins(18, 10, 18, 10)
        th.addWidget(_lb("ポートを開けられないとき", "RowTitle"))
        th.addWidget(_lb("Tailscale でつなぐ(外部サービス)", "RowDesc"), 1)
        soon = QLabel("今後追加")
        soon.setObjectName("Soon")
        th.addWidget(soon)
        v.addWidget(ts)

    # ---------------- 読み込み ----------------
    def load(self) -> None:
        self.ctl.call("GET", "/web/external", on=self._got, on_err=lambda _e: self.poll.stop())

    def _got(self, d: dict) -> None:
        self.info = d
        for w, val in ((self.enabled, d["enabled"]), (self.port, d["port"])):
            w.blockSignals(True)
            w.setChecked(bool(val)) if w is self.enabled else w.setValue(int(val))
            w.blockSignals(False)
        self.unavail.setVisible(bool(d.get("unavailable")))
        self.unavail.setText(d.get("error", "") if d.get("unavailable") else "")
        self.enabled.setEnabled(not d.get("unavailable"))
        if not self.domain.hasFocus():
            self.domain.setText(d.get("domain", ""))
        self.body.setVisible(bool(d["enabled"]))
        self.fw_row.setVisible(bool(d["enabled"]) and self.fw_state != "unsupported")
        ips, router, reached, fails = d.get("ips", {}), d.get("router", {}), d.get("reached", {}), d.get("failures", {})
        for k, (cb, ip, st) in self.fam.items():
            cb.blockSignals(True)
            cb.setChecked(bool(d[k]))
            cb.blockSignals(False)
            addr = ips.get(k, "")
            ip.setText(addr or "-")
            if not d[k]:
                text, color = "使わない", theme.MUTED
            elif not addr:
                text, color = "⚠ " + (ips.get(f"{k}_error") or "アドレスがありません"), WARN
            elif d.get("domain"):
                text, color = "", theme.MUTED
            elif reached.get(k) is True:
                text, color = "✓ 外から入れる", OK
            elif reached.get(k) is False:
                why = next((v for kk, v in fails.items() if (":" in kk) == (k == "v6")), "")
                text, color = "⚠ 外から届きませんでした" + (f"({why})" if why else ""), WARN
            elif router.get(f"{k}_error"):
                text, color = "⚠ " + router[f"{k}_error"], WARN
            else:
                text, color = "まだ確かめていません", theme.MUTED
            st.setText(text)
            st.setStyleSheet(f"color:{color}")
        # 証明書
        mode = d.get("mode", "auto")
        for k, b in self.mode_btn.items():
            b.setChecked(k == mode)
            b.setObjectName("Primary" if k == mode else "")
            b.style().unpolish(b)
            b.style().polish(b)
        self.auto_box.setVisible(mode == "auto")
        self.manual_box.setVisible(mode == "manual")
        cert = d.get("cert")
        busy = d.get("busy", "")
        if busy:
            self.cert_title.setText(busy)
            self.cert_title.setStyleSheet(f"color:{theme.TEXT}")
        elif cert and d.get("cert_ok") and mode == "auto":
            self.cert_title.setText(f"✓ 有効 ・ {_left(cert['not_after'])}")
            self.cert_title.setStyleSheet(f"color:{OK};font-weight:bold")
        elif d.get("last_error"):
            self.cert_title.setText("✕ 証明書をもらえませんでした")
            self.cert_title.setStyleSheet(f"color:{BAD};font-weight:bold")
        else:
            self.cert_title.setText("まだありません")
            self.cert_title.setStyleSheet(f"color:{theme.MUTED}")
        desc = []
        if d.get("renew_at"):
            desc.append(f"次の自動更新: {_when(d['renew_at'])}")
        desc.append("IP が変わったときも自動で取り直します。もらうときだけポート 80 を少し開けます。")
        self.cert_desc.setText(" ・ ".join(desc))
        self.renew_btn.setEnabled(not busy)
        self.test_btn.setEnabled(not busy)
        if cert and mode == "manual":
            names = "・".join(cert["names"]) or "(名前なし)"
            match = "アドレスと一致" if d.get("cert_ok") else "⚠ アドレスと一致しません"
            self.manual_info.setText(f"{names} ・ {time.strftime('%Y/%m/%d', time.localtime(cert['not_after']))} まで ・ {match}")
            soon_exp = cert["not_after"] - time.time() < 30 * 86400
            self.manual_info.setStyleSheet(f"color:{WARN if soon_exp or not d.get('cert_ok') else theme.TEXT}")
            self.remove_btn.setVisible(True)
        else:
            self.manual_info.setText("まだ入っていません")
            self.manual_info.setStyleSheet(f"color:{theme.MUTED}")
            self.remove_btn.setVisible(False)
        # 外向けのアドレス
        from .web_tab import qr_label

        for lay in (self.qr_box, self.url_lay):
            while lay.count():
                it = lay.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
        urls = d.get("urls") or []
        if urls:
            self.qr_box.addWidget(qr_label(urls[0] + "/", 132))
        for u in urls:
            r = QWidget()
            r.setStyleSheet("background: transparent")
            h = QHBoxLayout(r)
            h.setContentsMargins(0, 0, 0, 0)
            a = _lb(u)
            a.setStyleSheet(f"font-family:Consolas,monospace;color:{OK};font-weight:bold;font-size:11pt")
            a.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            h.addWidget(a, 1)
            cp = QPushButton("コピー")
            cp.clicked.connect(lambda _=False, x=u: (QGuiApplication.clipboard().setText(x), self.ctl.toast("コピーしました")))
            op = QPushButton("開く")
            op.clicked.connect(lambda _=False, x=u: QDesktopServices.openUrl(QUrl(x)))
            h.addWidget(cp)
            h.addWidget(op)
            self.url_lay.addWidget(r)
        if not urls:
            self.url_lay.addWidget(_lb("まだ使えません(証明書・アドレスがそろうと出ます)", "Muted"))
        self.url_hint.setText(
            "招待リンクと QR もこのアドレスで作られます。"
            + ("" if d.get("domain") else "自分のドメインを入れると、ドメインのアドレスになります。")
        )
        last = d.get("last_ok") or d.get("last_try")
        self.test_msg.setText(f"最後に確かめた時刻: {_when(last)}" if last else "")
        self.error.setText(d.get("error") or "")
        self.error.setVisible(bool(d.get("error")))
        if busy:
            self._watch(3)
        elif self.poll.isActive() and time.time() > getattr(self, "_poll_until", 0):
            self.poll.stop()

    # ---------------- 操作 ----------------
    def _err(self, e) -> None:
        QMessageBox.warning(self, "インターネットから使う", getattr(e, "message", str(e)))
        self.load()

    def _put(self, body: dict) -> None:
        self.ctl.call("PUT", "/web/external", body, on=self._after_put, on_err=self._err)

    def _after_put(self, d: dict) -> None:
        self._got(d)
        self._watch()  # 後ろで動き出す(入口の開け閉め・証明書)ので、しばらく見に行く

    def _watch(self, sec: float = 6) -> None:
        self._poll_until = max(getattr(self, "_poll_until", 0), time.time() + sec)
        if not self.poll.isActive():
            self.poll.start()

    def _toggle(self, on: bool) -> None:
        if on and self.info.get("mode", "auto") == "auto" and not self.info.get("agreed"):
            dlg = TermsDialog(self, self.info.get("terms_url", "https://letsencrypt.org/repository/"))
            if dlg.exec() != QDialog.DialogCode.Accepted:
                self.enabled.blockSignals(True)
                self.enabled.setChecked(False)
                self.enabled.blockSignals(False)
                return
            self._put({"enabled": True, "agreed": True})
        else:
            self._put({"enabled": on})
        if on:
            QTimer.singleShot(300, self.ask_firewall)

    def _set_mode(self, mode: str) -> None:
        if mode == "auto" and not self.info.get("agreed"):
            dlg = TermsDialog(self, self.info.get("terms_url", "https://letsencrypt.org/repository/"))
            if dlg.exec() != QDialog.DialogCode.Accepted:
                self._got(self.info)
                return
            self._put({"mode": "auto", "agreed": True})
            return
        self._put({"mode": mode})

    def _renew(self) -> None:
        self.ctl.call("POST", "/web/external/renew", {}, on=self._after_put, on_err=self._err)

    def _check_domain(self) -> None:
        dom = self.domain.text().strip()
        if not dom:
            self.domain_msg.setText("空なら IP アドレスを使います。")
            return
        self.domain_msg.setText("確かめています…")

        def got(r: dict) -> None:
            f = r["found"]
            if r["ok"]:
                fams = "・".join(x for x, ok in (("IPv6", r["v6_ok"]), ("IPv4", r["v4_ok"])) if ok)
                self.domain_msg.setText(f"✓ {r['domain']} はこの PC を指しています({fams})")
                self.domain_msg.setStyleSheet(f"color:{OK}")
            elif not f["v4"] and not f["v6"]:
                self.domain_msg.setText(f"⚠ {r['domain']} が見つかりません(DNS の設定を確認してください)")
                self.domain_msg.setStyleSheet(f"color:{WARN}")
            else:
                found = " / ".join(f["v6"] + f["v4"])
                mine = f"{r['ips'].get('v6') or '-'} / {r['ips'].get('v4') or '-'}"
                self.domain_msg.setText(f"⚠ {r['domain']} は別のアドレス({found})を指しています。この PC: {mine}")
                self.domain_msg.setStyleSheet(f"color:{WARN}")

        self.ctl.call("POST", "/web/external/domain", {"domain": dom}, on=got, on_err=self._err)

    def _upload(self, files: list[str]) -> None:
        try:
            datas = [(Path(f).suffix.lower(), Path(f).read_bytes()) for f in files]
        except OSError as e:
            QMessageBox.warning(self, "証明書", f"ファイルを読めませんでした({e})")
            return
        body: dict = {}
        pfx = next((b for s, b in datas if s in (".pfx", ".p12")), None)
        if pfx is not None:
            pw, ok = QInputDialog.getText(
                self, "証明書のパスワード", "この .pfx / .p12 のパスワード(なければ空のまま)", QLineEdit.EchoMode.Password
            )
            if not ok:
                return
            body = {"data_b64": base64.b64encode(pfx).decode(), "password": pw}
        else:
            blob = b"\n".join(b for _s, b in datas)
            if b"PRIVATE KEY-----" not in blob:
                k, _ = QFileDialog.getOpenFileName(self, "鍵(.key)を選ぶ", str(Path(files[0]).parent), "鍵 (*.key *.pem);;すべて (*)")
                if not k:
                    return
                blob += b"\n" + Path(k).read_bytes()
            body = {"data_b64": base64.b64encode(blob).decode()}
        self.ctl.call(
            "POST", "/web/external/cert", body, on=lambda d: (self._got(d), self.ctl.toast("証明書を入れました")), on_err=self._err
        )

    def _remove_cert(self) -> None:
        if (
            QMessageBox.question(self, "証明書を外す", "自分で用意した証明書を外します。インターネットからは使えなくなります。")
            == QMessageBox.StandardButton.Yes
        ):
            self.ctl.call("DELETE", "/web/external/cert", on=self._got, on_err=self._err)

    # ---- ファイアウォール(インターネット用)----
    def load_fw(self) -> None:
        self.ctl.call("GET", "/web/firewall?internet=true", on=self._got_fw, on_err=lambda _e: None)

    def _got_fw(self, st: dict) -> None:
        if not st.get("supported"):
            self.fw_state = "unsupported"
            self.fw_row.setVisible(False)
            return
        self.fw_state = st.get("state", "")
        self.fw_row.setVisible(bool(self.info.get("enabled")))
        if st.get("block"):
            msg, btn = "Web版を止めるルールがあります。「許可する」で直します。", "許可する"
        elif self.fw_state == "mine":
            msg, btn = f"インターネットから {st.get('ports', '')} に入れます。", "許可し直す"
        elif st.get("need_setup"):
            msg, btn = (
                "ポート 80(証明書)を Windows の HTTP の仕組み(IIS など)と共有する準備がまだです。「許可する」で一緒に行います。",
                "許可する",
            )
        elif self.fw_state == "stale":
            msg, btn = "ポートが変わりました。許可し直さないと、外からつながりません。", "許可し直す"
        else:
            msg, btn = "まだ許可していません。外からつなぐには許可が必要です。Windows の確認(管理者)が1回出ます。", "許可する"
        self.fw_row.desc.setText(msg)
        self.fw_row.desc.setVisible(True)
        self.fw_btn.setText(btn)
        self.fw_btn.setEnabled(True)

    def _fw_allow(self) -> None:
        self.fw_btn.setEnabled(False)
        self.ctl.call(
            "POST",
            "/web/firewall?internet=true",
            {},
            on=lambda st: (
                self._got_fw(st),
                st.get("need_setup")
                and QMessageBox.warning(
                    self,
                    "Windows ファイアウォール",
                    "ポート 80 を共有する準備(URL の予約)ができませんでした。もう一度「許可する」を押すか、"
                    "管理者の PowerShell で netsh http show urlacl の結果を見せてください。",
                ),
                self.ctl.toast("ファイアウォールで、インターネットからの Web版を許可しました"),
                self.info.get("enabled") and not self.info.get("cert_ok") and self.info.get("mode") == "auto" and self._renew(),
            ),
            on_err=self._err,
        )

    def ask_firewall(self) -> None:
        def got(st: dict) -> None:
            self._got_fw(st)
            if not st.get("supported") or (st.get("state") == "mine" and not st.get("block")):
                return
            r = QMessageBox.question(
                self,
                "Windows ファイアウォール",
                "インターネットからつなぐには、Windows ファイアウォールで Web版の外向けのポートを許可する必要があります"
                f"({st.get('ports', '')})。Windows の確認が1回出ます。\n\n今、許可しますか?",
            )
            if r == QMessageBox.StandardButton.Yes:
                self._fw_allow()

        self.ctl.call("GET", "/web/firewall?internet=true", on=got, on_err=lambda _e: None)
