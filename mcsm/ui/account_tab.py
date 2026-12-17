"""API & Remote > アカウント: Web版とアプリのアカウント・端末・Discord のつながり・BAN。
オーナー(PC の持ち主)は1人だけで、消す・BAN・役割の変更はできない(コアでも断る)。
BAN・解除・オーナーの操作はこの PC の画面からだけ。
"""

from __future__ import annotations

import ipaddress
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .web_tab import ROLE_COLOR, RoleServersBox, ask_role, qr_label
from .widgets import Fold
from .widgets import wrap_label as _lb

if TYPE_CHECKING:
    from .main_window import MainWindow


def _plain(text: str, obj: str | None = None) -> QLabel:
    """人が決めた名前(アカウント・Discord・端末)を出すラベル。HTML として読ませない。"""
    lb = _lb(text, obj)
    lb.setTextFormat(Qt.TextFormat.PlainText)
    return lb


def _ago(t: float) -> str:
    s = time.time() - (t or 0)
    return "今" if s < 90 else f"{int(s // 60)}分前" if s < 3600 else f"{int(s // 3600)}時間前" if s < 86400 else f"{int(s // 86400)}日前"


def is_internet_ip(ip: str) -> bool:
    """画面の目安(IP BAN のチェックを出すか)。最後に決めるのはコア。"""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    tailnet = a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10")
    return not (a.is_private or a.is_loopback or a.is_link_local or tailnet)


def _clear(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.deleteLater()
        elif it.layout() is not None:
            _clear(it.layout())


def _yes(parent: QWidget, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text) == QMessageBox.StandardButton.Yes


class AccountTab(QScrollArea):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.overview: dict = {"accounts": [], "bans": []}
        self.links: list[dict] = []
        self.discord_on = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(14)
        self.add_btn = QPushButton("+ アカウントを追加")
        self.add_btn.setObjectName("Primary")
        self.add_btn.clicked.connect(self._add)
        acc = Fold("アカウント", "acc/list", default_open=True, right=self.add_btn)
        acc.body.addWidget(
            _lb("Web版と Android アプリは同じアカウントで使えます。新しい端末でログインすると、この PC に許可の画面が出ます。", "Muted")
        )
        self.acc_lay = QVBoxLayout()
        self.acc_lay.setSpacing(10)
        acc.body.addLayout(self.acc_lay)
        v.addWidget(acc)
        bans = Fold("BAN リスト", "acc/bans")
        bans.body.addWidget(
            _lb("BAN した人はこの PC につなげません(ほかの人の PC には関係しません)。解除しても、アカウントは戻りません。", "Muted")
        )
        self.ban_lay = QVBoxLayout()
        self.ban_lay.setSpacing(8)
        bans.body.addLayout(self.ban_lay)
        v.addWidget(bans)
        v.addStretch(1)
        self.setWidget(body)

    # ---- 読み込み ----
    def load(self) -> None:
        self.ctl.call("GET", "/web/overview", on=self._got, on_err=lambda _e: None)
        self.ctl.call("GET", "/discord", on=self._got_discord, on_err=lambda _e: None)

    def _got_discord(self, d: dict) -> None:
        self.links = d.get("links", [])
        self.discord_on = bool(d.get("enabled")) and d.get("mode") == "bot"
        self._render()

    def _got(self, d: dict) -> None:
        self.overview = d
        self._render()

    def _owner(self) -> dict | None:
        return next((a for a in self.overview.get("accounts", []) if a.get("owner")), None)

    def _render(self) -> None:
        _clear(self.acc_lay)
        _clear(self.ban_lay)
        accounts = self.overview.get("accounts", [])
        self.add_btn.setText("+ アカウントを追加" if self._owner() else "自分のアカウントを作る")
        if not accounts:
            self.acc_lay.addWidget(
                _lb("まだアカウントがありません。まず「自分のアカウントを作る」から、この PC の持ち主のアカウントを作れます。", "Muted")
            )
        for a in sorted(accounts, key=lambda x: not x.get("owner")):
            self.acc_lay.addWidget(self._card(a))
        bans = self.overview.get("bans", [])
        if not bans:
            self.ban_lay.addWidget(_lb("ありません。", "Muted"))
        for b in bans:
            self.ban_lay.addWidget(self._ban_row(b))

    def _card(self, a: dict) -> QFrame:
        f = QFrame()
        f.setObjectName("ClientCard")
        h = QHBoxLayout(f)
        h.setContentsMargins(16, 12, 16, 12)
        h.setSpacing(14)
        badge = QLabel("👑" if a.get("owner") else a["name"][:1].upper())
        badge.setTextFormat(Qt.TextFormat.PlainText)
        badge.setFixedSize(40, 40)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(f"background:{ROLE_COLOR[a['role']]};color:white;border-radius:8px;font-weight:bold;font-size:14pt")
        h.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(4)
        t = QHBoxLayout()
        t.setSpacing(8)
        t.addWidget(_plain(a["name"], "RowTitle"))
        t.addWidget(_lb("[オーナー]" if a.get("owner") else f"[{a['role_label']}]", "RowDesc"))
        t.addStretch(1)
        v.addLayout(t)
        sv = "すべて" if a["servers"] == "*" else ("・".join(a["servers"]) or "なし")
        v.addWidget(_plain(f"サーバー: {sv}", "RowDesc"))
        for dv in a.get("device_list", []):
            v.addLayout(self._device_row(dv))
        if self.discord_on:
            v.addLayout(self._discord_row(a))
        h.addLayout(v, 1)
        h.addLayout(self._buttons(a))
        return f

    def _device_row(self, dv: dict) -> QHBoxLayout:
        r = QHBoxLayout()
        icon = "📱" if dv["label"].startswith("MCSMアプリ") else "🌐"
        state = "" if dv.get("session", True) else "ログアウト中 ・ "
        r.addWidget(_plain(f"{icon} {dv['label']} ・ {state}{_ago(dv['last_seen'])} ・ {dv['ip']}", "RowDesc"), 1)
        out = QPushButton("ログアウト")
        out.setToolTip("この端末を外します。次に使うときは、ログインと PC の許可がもう一度要ります。")
        out.clicked.connect(lambda _=False, x=dv: self._remove_device(x))
        r.addWidget(out)
        return r

    def _discord_row(self, a: dict) -> QHBoxLayout:
        r = QHBoxLayout()
        link = next((x for x in self.links if x.get("account") == a["id"]), None)
        if link:
            r.addWidget(_plain(f"Discord: @{link['discord_name']}", "RowDesc"), 1)
            b = QPushButton("外す")
            b.clicked.connect(
                lambda _=False, i=link["discord_id"]: self.ctl.call("DELETE", f"/discord/links/{i}", on=lambda _d: self.load())
            )
        else:
            r.addWidget(_lb("Discord: 未接続", "RowDesc"), 1)
            b = QPushButton("つなぐ")
            b.clicked.connect(lambda _=False, x=a: self._link_discord(x))
        r.addWidget(b)
        return r

    def _buttons(self, a: dict) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(6)

        def btn(text: str, fn) -> None:
            b = QPushButton(text)
            b.clicked.connect(lambda _=False: fn(a))
            col.addWidget(b)

        if a.get("owner"):
            btn("パスワードを変える", self._password)
        else:
            btn("編集", self._edit)
            btn("削除", self._delete)
            btn("BAN", self._ban)
            if a["role"] == "admin" and self._owner() is None:
                btn("オーナーにする", self._make_owner)
        col.addStretch(1)
        return col

    def _ban_row(self, b: dict) -> QFrame:
        f = QFrame()
        f.setObjectName("ClientCard")
        h = QHBoxLayout(f)
        h.setContentsMargins(14, 8, 14, 8)
        when = time.strftime("%Y/%m/%d", time.localtime(float(b.get("at") or 0)))
        extra = [f"端末 {b.get('device_count', 0)}台"]
        if b.get("ips"):
            extra.append("IP: " + "・".join(b["ips"]))
        if b.get("discord"):
            extra.append(f"Discord {len(b['discord'])}人")
        h.addWidget(_plain(f"{b['name']}  ({when}) ・ " + " ・ ".join(extra), "RowTitle"), 1)
        un = QPushButton("解除")
        un.clicked.connect(lambda _=False: self._unban(b))
        h.addWidget(un)
        return f

    # ---- 操作 ----
    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "アカウント", getattr(e, "message", str(e)))
        self.load()

    def _done(self, msg: str = ""):
        return lambda _d: ((self.ctl.toast(msg) if msg else None), self.load())

    def _add(self) -> None:
        if self._owner() is None:
            self._create_owner()
        else:
            dlg = InviteDialog(self, list(self.ctl.servers))
            if dlg.exec() == QDialog.DialogCode.Accepted:
                body = dlg.values()
                self.invite_hours = dict((h, label) for label, h in HOURS)[body["hours"]]
                self.ctl.call("POST", "/web/invites", body, on=self._show_invite, on_err=self._err)

    def _pw_dialog(self, title: str, with_name: bool) -> tuple[str, str] | None:
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.setMinimumWidth(440)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(24, 20, 24, 20)
        v.addWidget(_plain(title, "H2"))
        form = QFormLayout()
        name = QLineEdit()
        name.setPlaceholderText("英数字と _ の3〜16文字")
        pw, pw2 = QLineEdit(), QLineEdit()
        for x in (pw, pw2):
            x.setEchoMode(QLineEdit.EchoMode.Password)
        pw.setPlaceholderText("8文字以上")
        if with_name:
            form.addRow("名前", name)
        form.addRow("パスワード", pw)
        form.addRow("もう一度", pw2)
        v.addLayout(form)
        msg = _lb("", "Muted")
        v.addWidget(msg)

        def check() -> None:
            if pw.text() != pw2.text():
                msg.setText("パスワードが合っていません")
                return
            dlg.accept()

        v.addLayout(_ok_cancel(dlg, "保存", check))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return name.text().strip(), pw.text()

    def _create_owner(self) -> None:
        got = self._pw_dialog("自分のアカウントを作る", with_name=True)
        if got:
            body = {"name": got[0], "password": got[1]}
            self.ctl.call("POST", "/web/owner", body, on=self._done("オーナーのアカウントを作りました"), on_err=self._err)

    def _password(self, a: dict) -> None:
        got = self._pw_dialog(f"{a['name']} のパスワードを変える", with_name=False)
        if got:
            self.ctl.call(
                "PUT",
                f"/web/accounts/{a['id']}/password",
                {"password": got[1]},
                on=self._done("パスワードを変えました。すべての端末でログインし直してください"),
                on_err=self._err,
            )

    def _make_owner(self, a: dict) -> None:
        if _yes(self, "オーナーにする", f"{a['name']} をこの PC のオーナーにします。オーナーは消したり BAN したりできなくなります。"):
            self.ctl.call("POST", f"/web/owner/{a['id']}", {}, on=self._done(), on_err=self._err)

    def _edit(self, a: dict) -> None:
        got = ask_role(self, f"{a['name']} を編集", list(self.ctl.servers), a["role"], a["servers"])
        if got:
            role, servers = got
            self.ctl.call("PUT", f"/web/accounts/{a['id']}", {"role": role, "servers": servers}, on=self._done(), on_err=self._err)

    def _delete(self, a: dict) -> None:
        msg = f"{a['name']} を削除します。この人のすべての端末からも入れなくなります(また招待すれば作り直せます)。"
        if _yes(self, "アカウントを削除", msg):
            self.ctl.call("DELETE", f"/web/accounts/{a['id']}", on=self._done(), on_err=self._err)

    def _ban(self, a: dict) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("BAN")
        dlg.setMinimumWidth(480)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(24, 20, 24, 20)
        v.addWidget(_plain(f"{a['name']} を BAN します", "H2"))
        v.addWidget(
            _lb(
                "・アカウントを消し、すべての端末からログアウトさせます\n"
                "・解除するまで、この人の端末では招待リンクもアカウント作りも使えません\n"
                "・Discord でつないでいれば、Discord での操作もできなくなります\n"
                "・ほかの人の PC につないでいる分には関係しません",
                "Muted",
            )
        )
        ips = sorted({d["ip"] for d in a.get("device_list", []) if is_internet_ip(d["ip"])})
        ck = QCheckBox("IP も BAN する(" + "・".join(ips) + ")") if ips else None
        if ck:
            ck.setToolTip("MCSM の Web版とアプリだけ止めます。マインクラフトには入れます。")
            v.addWidget(ck)
        v.addLayout(_ok_cancel(dlg, "BAN する", dlg.accept))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.ctl.call(
                "POST",
                f"/web/accounts/{a['id']}/ban",
                {"ip": bool(ck and ck.isChecked())},
                on=self._done(f"{a['name']} を BAN しました"),
                on_err=self._err,
            )

    def _unban(self, b: dict) -> None:
        if _yes(self, "BAN を解除", f"{b['name']} の BAN を解除します。アカウントは戻りません。"):
            self.ctl.call("DELETE", f"/web/bans/{b['id']}", on=self._done(), on_err=self._err)

    def _remove_device(self, d: dict) -> None:
        if _yes(self, "ログアウト", f"{d['label']} を外します。この端末はもう一度ログインと許可が必要になります。"):
            self.ctl.call("DELETE", f"/web/devices/{d['id']}", on=self._done(), on_err=self._err)

    def _link_discord(self, a: dict) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Discord とつなぐ")
        v = QVBoxLayout(dlg)
        v.setContentsMargins(24, 20, 24, 20)
        v.addWidget(_plain(f"Discord で /mcsm link を使うと出るコードを入れてください。{a['name']} とつなぎます。", "Muted"))
        code = QLineEdit()
        code.setPlaceholderText("ABC-123")
        v.addWidget(code)
        v.addLayout(_ok_cancel(dlg, "つなぐ", dlg.accept))
        if dlg.exec() == QDialog.DialogCode.Accepted and code.text().strip():
            body = {"code": code.text().strip(), "account": a["id"]}
            self.ctl.call("POST", "/discord/links", body, on=self._done("Discord とつなぎました"), on_err=self._err)

    def _show_invite(self, d: dict) -> None:
        url = (d.get("urls") or [""])[0]
        dlg = QDialog(self)
        dlg.setWindowTitle("招待リンク")
        dlg.setMinimumWidth(560)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        v.addWidget(_lb("招待リンク", "H2"))
        h = QHBoxLayout()
        h.addWidget(qr_label(url, 170))
        iv = QVBoxLayout()
        link = QLineEdit(url)
        link.setReadOnly(True)
        iv.addWidget(link)
        where = (
            "・家の外からも開けます(インターネット用のアドレス)"
            if d.get("internet")
            else "・同じ Wi-Fi の中からだけ開けます(スマホのモバイルデータ・ゲスト用 Wi-Fi ではつながりません)"
        )
        iv.addWidget(
            _lb(
                "相手に送るか、QR を読んでもらってください(ブラウザでもアプリでも開けます)。"
                "名前とパスワードを決めたあと、この PC で許可すると使えるようになります。\n"
                f"・{getattr(self, 'invite_hours', '24時間')}・1人だけ使えます\n" + where,
                "RowDesc",
            )
        )
        cp = QPushButton("リンクをコピー")
        cp.clicked.connect(lambda: (QGuiApplication.clipboard().setText(url), self.ctl.toast("コピーしました")))
        sv = QPushButton("QR を保存")
        sv.clicked.connect(lambda: self._save_qr(url))
        iv.addWidget(cp)
        iv.addWidget(sv)
        iv.addStretch(1)
        h.addLayout(iv, 1)
        v.addLayout(h)
        r = QHBoxLayout()
        r.addStretch(1)
        c = QPushButton("閉じる")
        c.clicked.connect(dlg.accept)
        r.addWidget(c)
        v.addLayout(r)
        self.invite_dialog = dlg
        dlg.show()

    def _save_qr(self, url: str) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "QR を保存", "mcsm-invite.png", "PNG (*.png)")
        pm = qr_label(url, 400).pixmap()
        if path and pm is not None and not pm.isNull():
            pm.save(path, "PNG")
            self.ctl.toast("保存しました")


HOURS = (("1時間", 1), ("24時間", 24), ("7日", 168))


class InviteDialog(QDialog):
    """招待を作る前に、役割・サーバー・期限を選ぶ。"""

    def __init__(self, parent, servers: list[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("招待を作る")
        self.setMinimumWidth(600)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        v.addWidget(_lb("招待を作る", "H2"))
        self.box = RoleServersBox(servers, "operator", [])
        v.addWidget(self.box)
        row = QHBoxLayout()
        row.addWidget(_lb("期限", "Muted"))
        self.hours = QComboBox()
        for label, h in HOURS:
            self.hours.addItem(label, h)
        self.hours.setCurrentIndex(1)
        row.addWidget(self.hours)
        row.addStretch(1)
        v.addLayout(row)
        v.addLayout(_ok_cancel(self, "作る", self.accept))

    def values(self) -> dict:
        role, servers = self.box.value()
        return {"role": role, "servers": servers, "hours": self.hours.currentData()}


def _ok_cancel(dlg: QDialog, ok_text: str, on_ok) -> QHBoxLayout:
    r = QHBoxLayout()
    r.addStretch(1)
    c = QPushButton("キャンセル")
    c.clicked.connect(dlg.reject)
    ok = QPushButton(ok_text)
    ok.setObjectName("Primary")
    ok.clicked.connect(on_ok)
    r.addWidget(c)
    r.addWidget(ok)
    return r
