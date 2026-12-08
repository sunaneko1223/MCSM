"""API & Remote > Discord(設計: 2026-12-07 の画面案)。

- つなぎ方: Bot / Webhook だけ
- サーバーごとのチャンネル(通知・チャット・コンソール)と通知する内容
- 操作できる人: Discord のロール / Web版のアカウントとつなぐ(/mcsm link のコード)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .app_settings import SetPanel, SetRow, _lb
from .widgets import Switch

if TYPE_CHECKING:
    from .main_window import MainWindow

PORTAL = "https://discord.com/developers/applications"
HOWTO = (
    "1. Discord の開発者ページ(下のボタン)で「New Application」→ 名前を付けて作る\n"
    "2. 左の「Bot」→「Reset Token」でトークンを作り、コピーする\n"
    "3. 同じページの「Message Content Intent」をオンにする(チャットとコンソールのチャンネルに要ります)\n"
    "4. MCSM にトークンを貼って「保存して確かめる」\n"
    "5. 「Bot を Discord サーバーに招待」で、使う Discord サーバーに入れる\n"
    "トークンはパスワードと同じです。人に見せないでください。"
)
STATE_TEXT = {"off": "止まっています", "connecting": "つないでいます…", "ready": "つながっています", "error": "つながっていません"}


def _btn(text: str, obj: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if obj:
        b.setObjectName(obj)
    return b


class EventsDialog(QDialog):
    def __init__(self, parent: QWidget, server: str, events: dict, chosen: list[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("通知する内容")
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.addWidget(_lb(f"{server} の通知する内容", "H2"))
        self.boxes: dict[str, QCheckBox] = {}
        for k, label in events.items():
            cb = QCheckBox(label)
            cb.setChecked(k in chosen)
            self.boxes[k] = cb
            v.addWidget(cb)
        row = QHBoxLayout()
        row.addStretch(1)
        c = _btn("キャンセル")
        c.clicked.connect(self.reject)
        ok = _btn("保存", "Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(c)
        row.addWidget(ok)
        v.addLayout(row)

    def value(self) -> list[str]:
        return [k for k, cb in self.boxes.items() if cb.isChecked()]


class RoleDialog(QDialog):
    """Discord のロールと、そのロールの人ができること・対象のサーバー。"""

    def __init__(self, parent: QWidget, roles: list[dict], servers: list[str], cur: dict | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ロール")
        self.setMinimumWidth(480)
        cur = cur or {"view": True, "power": False, "cmd": False, "servers": "*"}
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(10)
        v.addWidget(_lb("Discord のロール", "H2"))
        self.combo = QComboBox()
        self.roles = roles
        for r in roles:
            self.combo.addItem(f"@{r['name']}({r['guild']})", r["id"])
        if cur.get("id"):
            i = self.combo.findData(cur["id"])
            if i < 0:
                self.combo.addItem(f"@{cur.get('name', cur['id'])}", cur["id"])
                i = self.combo.count() - 1
            self.combo.setCurrentIndex(i)
            self.combo.setEnabled(False)
        v.addWidget(self.combo)
        v.addWidget(_lb("できること", "Muted"))
        self.view = QCheckBox("見る(状況・プレイヤー)")
        self.power = QCheckBox("起動・停止・再起動")
        self.cmd = QCheckBox("コマンド・コンソールのチャンネル")
        for cb, k in ((self.view, "view"), (self.power, "power"), (self.cmd, "cmd")):
            cb.setChecked(bool(cur.get(k)))
            v.addWidget(cb)
        v.addWidget(_lb("対象のサーバー", "Muted"))
        self.all = QRadioButton("すべてのサーバー(あとで作ったものも)")
        self.pick = QRadioButton("選んだサーバーだけ")
        g = QButtonGroup(self)
        g.addButton(self.all)
        g.addButton(self.pick)
        (self.all if cur.get("servers") == "*" else self.pick).setChecked(True)
        v.addWidget(self.all)
        v.addWidget(self.pick)
        hb = QHBoxLayout()
        hb.setContentsMargins(26, 0, 0, 0)
        self.boxes: dict[str, QCheckBox] = {}
        for s in servers:
            cb = QCheckBox(s)
            cb.setChecked(isinstance(cur.get("servers"), list) and s in cur["servers"])
            self.boxes[s] = cb
            hb.addWidget(cb)
        hb.addStretch(1)
        v.addLayout(hb)
        row = QHBoxLayout()
        row.addStretch(1)
        c = _btn("キャンセル")
        c.clicked.connect(self.reject)
        ok = _btn("保存", "Primary")
        ok.clicked.connect(self.accept)
        ok.setEnabled(self.combo.count() > 0)
        row.addWidget(c)
        row.addWidget(ok)
        v.addLayout(row)

    def value(self) -> dict:
        rid = self.combo.currentData()
        r = next((x for x in self.roles if x["id"] == rid), {"name": self.combo.currentText().lstrip("@"), "guild": ""})
        return {
            "id": rid,
            "name": r["name"],
            "guild": r.get("guild", ""),
            "view": self.view.isChecked() or self.power.isChecked() or self.cmd.isChecked(),
            "power": self.power.isChecked(),
            "cmd": self.cmd.isChecked(),
            "servers": "*" if self.all.isChecked() else [s for s, cb in self.boxes.items() if cb.isChecked()],
        }


class DiscordTab(QScrollArea):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.info: dict = {}
        self.catalog: dict = {"channels": [], "roles": []}
        self.accounts: list[dict] = []
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(14)

        self.enabled = Switch()
        self.enabled.toggled.connect(lambda on: self._put({"enabled": on}))
        seg = QWidget()
        sh = QHBoxLayout(seg)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(0)
        self.mode_group = QButtonGroup(self)
        self.mode_btn: dict[str, QPushButton] = {}
        for key, label in (("bot", "Bot"), ("webhook", "Webhook だけ")):
            b = _btn(label, "SubTab")
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, k=key: self._put({"mode": k}))
            self.mode_group.addButton(b)
            self.mode_btn[key] = b
            sh.addWidget(b)
        self.state_row = SetRow("状態", "", QWidget())
        v.addWidget(
            SetPanel(
                [
                    SetRow("Discord 連携を使う", "サーバーの通知・チャット・操作を Discord のチャンネルでできます。", self.enabled),
                    SetRow("つなぎ方", "", seg),
                    self.state_row,
                ]
            )
        )
        self.mode_desc = self.panel_desc(v)

        # Bot のトークン
        self.bot_box = QFrame()
        self.bot_box.setObjectName("ClientCard")
        bv = QVBoxLayout(self.bot_box)
        bv.setContentsMargins(16, 14, 16, 14)
        bv.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(_lb("Bot", "RowTitle"))
        top.addStretch(1)
        howto = _btn("Bot の作り方")
        howto.clicked.connect(self._howto)
        top.addWidget(howto)
        bv.addLayout(top)
        tr = QHBoxLayout()
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Bot のトークンを貼る")
        tr.addWidget(self.token, 1)
        save = _btn("保存して確かめる")
        save.clicked.connect(self._save_token)
        tr.addWidget(save)
        self.invite = _btn("Bot を Discord サーバーに招待", "Primary")
        self.invite.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.info.get("invite_url", ""))))
        tr.addWidget(self.invite)
        bv.addLayout(tr)
        v.addWidget(self.bot_box)

        # サーバーごとのチャンネル
        hd = QHBoxLayout()
        hd.addWidget(_lb("サーバーごとのチャンネル", "H2"))
        hd.addStretch(1)
        reload_btn = self.reload_btn = _btn("チャンネルを読み直す")
        reload_btn.clicked.connect(self._load_catalog)
        hd.addWidget(reload_btn)
        v.addLayout(hd)
        self.ch_desc = _lb("", "Muted")
        v.addWidget(self.ch_desc)
        self.ch_box = QWidget()
        self.ch_grid = QGridLayout(self.ch_box)
        self.ch_grid.setContentsMargins(0, 0, 0, 0)
        self.ch_grid.setHorizontalSpacing(10)
        self.ch_grid.setVerticalSpacing(8)
        v.addWidget(self.ch_box)

        # 操作できる人
        self.who_box = QWidget()
        wv = QVBoxLayout(self.who_box)
        wv.setContentsMargins(0, 0, 0, 0)
        wv.setSpacing(10)
        wv.addWidget(_lb("Discord から操作できる人", "H2"))
        wv.addWidget(
            _lb(
                "ロールで決めるか、Web版のアカウントとつないで同じ役割を使います。両方に当てはまるときは、強いほうの権限になります。",
                "Muted",
            )
        )
        rh = QHBoxLayout()
        rh.addWidget(_lb("ロールで決める", "RowTitle"))
        rh.addStretch(1)
        add_role = _btn("+ ロールを足す")
        add_role.clicked.connect(lambda: self._edit_role(None))
        rh.addWidget(add_role)
        wv.addLayout(rh)
        self.role_lay = QVBoxLayout()
        self.role_lay.setSpacing(6)
        wv.addLayout(self.role_lay)
        wv.addSpacing(6)
        wv.addWidget(_lb("Web版のアカウントとつなぐ", "RowTitle"))
        wv.addWidget(
            _lb(
                "Discord で /mcsm link → 出てきたコードと、つなぐアカウントを選んで「つなぐ」。そのアカウントの役割で操作できます。",
                "Muted",
            )
        )
        self.link_lay = QVBoxLayout()
        self.link_lay.setSpacing(6)
        wv.addLayout(self.link_lay)
        lr = QHBoxLayout()
        self.code = QLineEdit()
        self.code.setPlaceholderText("つなぐコード(例: 7K2-Q9M)")
        self.code.setMaximumWidth(220)
        lr.addWidget(self.code)
        self.acc_combo = QComboBox()
        self.acc_combo.setMinimumWidth(200)
        lr.addWidget(self.acc_combo)
        link_btn = _btn("つなぐ")
        link_btn.clicked.connect(self._link)
        lr.addWidget(link_btn)
        lr.addStretch(1)
        wv.addLayout(lr)
        v.addWidget(self.who_box)
        v.addStretch(1)
        self.setWidget(body)

    @staticmethod
    def panel_desc(v: QVBoxLayout) -> QLabel:
        lb = _lb("", "Muted")
        v.addWidget(lb)
        return lb

    # ---------------- 読み込み ----------------
    def load(self) -> None:
        self.ctl.call("GET", "/discord", on=self._got, on_err=lambda _e: None)
        self.ctl.call("GET", "/web/overview", on=self._got_accounts, on_err=lambda _e: None)

    def _load_catalog(self) -> None:
        self.ctl.call("GET", "/discord/catalog", on=self._got_catalog, on_err=lambda _e: None)

    def _got_catalog(self, d: dict) -> None:
        self.catalog = d
        self._render_channels()

    def _got_accounts(self, d: dict) -> None:
        self.accounts = d.get("accounts", [])
        self.acc_combo.clear()
        for a in self.accounts:
            self.acc_combo.addItem(f"{a['name']}({a['role_label']})", a["id"])
        if not self.accounts:
            self.acc_combo.addItem("(Web版のアカウントがありません)", "")

    def _got(self, d: dict) -> None:
        first = not self.info
        self.info = d
        self.ctl.got_discord_config(d)
        self.enabled.blockSignals(True)
        self.enabled.setChecked(bool(d.get("enabled")))
        self.enabled.blockSignals(False)
        bot = d.get("mode") == "bot"
        self.mode_btn[d.get("mode", "bot")].setChecked(True)
        self.mode_desc.setText(
            "Bot: 通知・チャット(両方向)・スラッシュコマンド(/mcsm)・コンソールのチャンネルが使えます。Bot は自分で作ります(無料)。"
            if bot
            else "Webhook だけ: 通知と、マイクラ → Discord のチャットだけ送れます。Discord からの操作・コンソールは使えません。"
        )
        st = d.get("status", {})
        txt = STATE_TEXT.get(st.get("state", "off"), "")
        if st.get("state") == "ready" and bot:
            txt += f": {st.get('bot', '')}" + (
                f" ・ 参加している Discord サーバー: {', '.join(st['guilds'])}"
                if st.get("guilds")
                else " ・ まだどの Discord サーバーにも入っていません"
            )
        if not bot and st.get("state") == "ready":
            txt = "使えます(Webhook の URL を貼ったサーバーに送ります)"
        if st.get("error"):
            txt += f": {st['error']}"
        if st.get("warning"):
            txt += f"。{st['warning']}"
        if not d.get("enabled"):
            txt = "オフ"
        self.state_row.desc.setText(txt)
        self.state_row.desc.setVisible(True)
        self.bot_box.setVisible(bot)
        self.token.setPlaceholderText(
            f"保存済み({d['token_hint']})。替えるときは新しいトークンを貼る" if d.get("has_token") else "Bot のトークンを貼る"
        )
        self.invite.setEnabled(bool(d.get("invite_url")))
        self.who_box.setVisible(bot)
        self.reload_btn.setVisible(bot)
        self._render_roles()
        self._render_links()
        if bot and (first or not self.catalog.get("channels")):
            self._load_catalog()
        self._render_channels()
        if st.get("state") == "connecting":  # つながるまで見に行く
            from PySide6.QtCore import QTimer

            QTimer.singleShot(1500, self.load)

    # ---------------- 変える ----------------
    def _put(self, body: dict, ok_msg: str = "") -> None:
        def done(d: dict) -> None:
            self._got(d)
            if ok_msg:
                self.ctl.toast(ok_msg)

        self.ctl.call(
            "PUT",
            "/discord",
            body,
            on=done,
            on_err=lambda e: (QMessageBox.warning(self, "Discord 連携", getattr(e, "message", str(e))), self.load()),
        )

    def _howto(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Bot の作り方")
        box.setText(HOWTO)
        op = box.addButton("開発者ページを開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is op:
            QDesktopServices.openUrl(QUrl(PORTAL))

    def _save_token(self) -> None:
        t = self.token.text().strip()
        if not t:
            return
        self.token.clear()
        self._put({"token": t, "enabled": True}, "トークンを保存しました。次は「Bot を Discord サーバーに招待」です")

    # ---- チャンネル ----
    def _channel_combo(self, cur: str) -> QComboBox:
        cb = QComboBox()
        cb.addItem("なし", "")
        for c in self.catalog.get("channels", []):
            cb.addItem(f"#{c['name']}({c['guild']})", c["id"])
        if cur:
            i = cb.findData(cur)
            if i < 0:
                cb.addItem(f"(見えないチャンネル {cur})", cur)
                i = cb.count() - 1
            cb.setCurrentIndex(i)
        return cb

    def _render_channels(self) -> None:
        while self.ch_grid.count():
            it = self.ch_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        d = self.info
        bot = d.get("mode") == "bot"
        heads = (
            ["サーバー", "通知", "チャット", "コンソール", "通知する内容", ""]
            if bot
            else ["サーバー", "通知の Webhook URL", "チャットの Webhook URL", "通知する内容", ""]
        )
        for c, h in enumerate(heads):
            self.ch_grid.addWidget(_lb(h, "Muted"), 0, c)
        if bot and not self.catalog.get("channels"):
            self.ch_desc.setText("Bot がつながって Discord サーバーに入ると、チャンネルを選べます。")
        elif bot:
            self.ch_desc.setText("使わないところは「なし」のまま。")
        else:
            self.ch_desc.setText("Discord のチャンネルの設定 › 連携サービス › ウェブフック で作った URL を貼ります。")
        events = d.get("events", {})
        kinds = d.get("kinds", {})
        any_bds = False
        for r, (name, s) in enumerate(d.get("servers", {}).items(), start=1):
            bds = kinds.get(name) == "bds"
            any_bds = any_bds or bds
            self.ch_grid.addWidget(_lb(f"{name}\n(統合版)" if bds else name, "RowTitle"), r, 0)
            col = 1
            if bot:
                for key in ("notify", "chat", "console"):
                    cb = self._channel_combo(s.get(key, ""))
                    if bds and key == "chat":
                        cb.setToolTip("統合版はチャットをログに出さないので、Discord → マイクラ の一方向だけです")
                    cb.currentIndexChanged.connect(lambda _i, n=name, k=key, w=cb: self._set_server(n, {k: w.currentData()}))
                    self.ch_grid.addWidget(cb, r, col)
                    col += 1
            else:
                for key in ("notify_hook", "chat_hook"):
                    le = QLineEdit(s.get(key, ""))
                    le.setPlaceholderText("https://discord.com/api/webhooks/…")
                    if bds and key == "chat_hook":
                        le.setPlaceholderText("統合版では使えません")
                        le.setEnabled(bool(le.text()))
                    le.editingFinished.connect(lambda n=name, k=key, w=le: self._set_server(n, {k: w.text().strip()}))
                    self.ch_grid.addWidget(le, r, col)
                    col += 1
            labels = [events.get(e, e) for e in s.get("events", [])]
            ev = _btn("・".join(labels) or "なし")
            ev.clicked.connect(lambda _c=False, n=name: self._edit_events(n))
            self.ch_grid.addWidget(ev, r, col)
            test = _btn("テスト")
            test.setToolTip("通知のチャンネルにテストの通知を送ります")
            test.clicked.connect(
                lambda _c=False, n=name: self.ctl.call(
                    "POST",
                    "/discord/test",
                    {"server": n},
                    on=lambda _d: self.ctl.toast("テストの通知を送りました"),
                    on_err=self._warn,
                )
            )
            self.ch_grid.addWidget(test, r, col + 1)
        self._bds_note(any_bds, bot)

    def _warn(self, e) -> None:
        QMessageBox.warning(self, "Discord 連携", getattr(e, "message", str(e)))

    def _bds_note(self, any_bds: bool, bot: bool) -> None:
        if any_bds:
            self.ch_desc.setText(
                self.ch_desc.text()
                + (
                    "\n統合版(BDS)はチャットをログに出さないので、マイクラ → Discord のチャットは届きません"
                    "(Discord → マイクラ はできます)。"
                    if bot
                    else "\n統合版(BDS)はチャットをログに出さないので、チャットは使えません(通知は使えます)。"
                )
            )

    def _set_server(self, name: str, change: dict) -> None:
        cur = dict(self.info.get("servers", {}).get(name, {}))
        if all(cur.get(k) == v for k, v in change.items()):
            return
        cur.update(change)
        self._put({"servers": {name: cur}})

    def _edit_events(self, name: str) -> None:
        cur = self.info.get("servers", {}).get(name, {}).get("events", [])
        dlg = EventsDialog(self, name, self.info.get("events", {}), cur)
        if dlg.exec():
            self._set_server(name, {"events": dlg.value()})

    # ---- ロール ----
    def _render_roles(self) -> None:
        while self.role_lay.count():
            it = self.role_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        roles = self.info.get("roles", [])
        if not roles:
            self.role_lay.addWidget(_lb("まだありません。", "Muted"))
        for i, r in enumerate(roles):
            f = QFrame()
            f.setObjectName("ClientCard")
            h = QHBoxLayout(f)
            h.setContentsMargins(14, 8, 14, 8)
            name = QLabel(f"@{r['name']}")
            name.setObjectName("RowTitle")
            h.addWidget(name)
            can = [t for k, t in (("view", "見る"), ("power", "起動・停止"), ("cmd", "コマンド")) if r.get(k)]
            sv = "すべてのサーバー" if r["servers"] == "*" else ("、".join(r["servers"]) or "サーバーなし")
            h.addWidget(_lb(f"{'・'.join(can) or 'なし'} ・ {sv}", "Muted"), 1)
            ed = _btn("変える")
            ed.clicked.connect(lambda _c=False, idx=i: self._edit_role(idx))
            h.addWidget(ed)
            rm = _btn("外す")
            rm.clicked.connect(lambda _c=False, idx=i: self._save_roles([x for j, x in enumerate(self.info["roles"]) if j != idx]))
            h.addWidget(rm)
            self.role_lay.addWidget(f)

    def _edit_role(self, idx: int | None) -> None:
        roles = list(self.info.get("roles", []))
        cur = roles[idx] if idx is not None else None
        have = {r["id"] for r in roles}
        pick = [r for r in self.catalog.get("roles", []) if r["id"] not in have or (cur and r["id"] == cur["id"])]
        if cur is None and not pick:
            QMessageBox.information(
                self, "ロール", "選べるロールがありません。Bot を Discord サーバーに入れてから「チャンネルを読み直す」を押してください。"
            )
            return
        dlg = RoleDialog(self, pick, list(self.info.get("servers", {})), cur)
        if dlg.exec():
            val = dlg.value()
            if idx is None:
                roles.append(val)
            else:
                roles[idx] = val
            self._save_roles(roles)

    def _save_roles(self, roles: list[dict]) -> None:
        self._put({"roles": roles})

    # ---- アカウントとつなぐ ----
    def _render_links(self) -> None:
        while self.link_lay.count():
            it = self.link_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for x in self.info.get("links", []):
            f = QFrame()
            f.setObjectName("ClientCard")
            h = QHBoxLayout(f)
            h.setContentsMargins(14, 8, 14, 8)
            t = QLabel(f"{x['discord_name']}  →  MCSM: {x['account_name']}")
            t.setObjectName("RowTitle")
            h.addWidget(t, 1)
            rm = _btn("外す")
            rm.clicked.connect(lambda _c=False, i=x["discord_id"]: self.ctl.call("DELETE", f"/discord/links/{i}", on=self._got))
            h.addWidget(rm)
            self.link_lay.addWidget(f)

    def _link(self) -> None:
        code, acc = self.code.text().strip(), self.acc_combo.currentData()
        if not code or not acc:
            return

        def done(x: dict) -> None:
            self.code.clear()
            self.ctl.toast(f"{x['discord_name']} を {x['account_name']} とつなぎました")
            self.load()

        self.ctl.call(
            "POST",
            "/discord/links",
            {"code": code, "account": acc},
            on=done,
            on_err=lambda e: QMessageBox.warning(self, "Discord 連携", getattr(e, "message", str(e))),
        )
