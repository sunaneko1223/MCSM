"""API & Remote > Discord(設計: 2026-12-07 の画面案)。

- つなぎ方: Bot / Webhook だけ
- サーバーごとのチャンネル(通知・チャット・コンソール)と通知する内容
- 操作できる人: Discord のメンバー・ロール(アカウントとつなぐのはアカウントタブ)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl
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
from .widgets import Fold, Switch

if TYPE_CHECKING:
    from .main_window import MainWindow

PORTAL = "https://discord.com/developers/applications"
HOWTO = (
    "1. Discord の開発者ページ(下のボタン)で「New Application」→ 名前を付けて作る\n"
    "2. 左の「Bot」→「Reset Token」でトークンを作り、コピーする\n"
    "3. 同じページの「Message Content Intent」をオンにする(チャットとコンソールのチャンネルに要ります)\n"
    "4. 同じページの「Server Members Intent」もオンにする(操作できる人を一覧から選ぶのに要ります。オフでも ID を貼れば足せます)\n"
    "5. MCSM にトークンを貼って「保存して確かめる」\n"
    "6. 「Bot を Discord サーバーに招待」で、使う Discord サーバーに入れる\n"
    "トークンはパスワードと同じです。人に見せないでください。"
)
STATE_TEXT = {"off": "止まっています", "connecting": "つないでいます…", "ready": "つながっています", "error": "つながっていません"}


def _btn(text: str, obj: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if obj:
        b.setObjectName(obj)
    return b


def _plain(text: str, obj: str | None = None) -> QLabel:
    """Discord の名前など、人が決めた文を出すラベル。HTML として読ませない。"""
    lb = _lb(text, obj)
    lb.setTextFormat(Qt.TextFormat.PlainText)
    return lb


def _clear(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.deleteLater()
        elif it.layout() is not None:
            _clear(it.layout())


def valid_user_id(text: str) -> bool:
    """Discord のユーザー ID(数字 17〜20 桁)。"""
    return text.isascii() and text.isdigit() and 17 <= len(text) <= 20


class RoleDialog(QDialog):
    """Discord のロール・メンバーと、その人ができること・対象のサーバー。
    メンバーの一覧が取れないときは、ユーザー ID を貼ってもらう。"""

    def __init__(
        self, parent: QWidget, choices: list[dict], servers: list[str], cur: dict | None = None, member: bool = False, note: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("メンバー" if member else "ロール")
        self.setMinimumWidth(480)
        self.member = member
        cur = cur or {"view": True, "power": False, "cmd": False, "servers": "*"}
        at = "" if member else "@"
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(10)
        v.addWidget(_lb("Discord のメンバー" if member else "Discord のロール", "H2"))
        self.combo = QComboBox()
        self.choices = choices
        for r in choices:
            self.combo.addItem(f"{at}{r['name']}({r['guild']})" if r.get("guild") else f"{at}{r['name']}", r["id"])
        self.paste: QLineEdit | None = None
        if cur.get("id"):
            i = self.combo.findData(cur["id"])
            if i < 0:
                self.combo.addItem(f"{at}{cur.get('name') or cur['id']}", cur["id"])
                i = self.combo.count() - 1
            self.combo.setCurrentIndex(i)
            self.combo.setEnabled(False)
            v.addWidget(self.combo)
        elif member and not choices:
            v.addWidget(_lb(note or "一覧から足せる人がいません。ユーザー ID を貼ってください。", "Muted"))
            self.paste = QLineEdit()
            self.paste.setPlaceholderText("ユーザー ID(開発者モードで名前を右クリック →「ユーザー ID をコピー」)")
            self.paste_name = QLineEdit()
            self.paste_name.setPlaceholderText("呼び名(なくてもかまいません)")
            v.addWidget(self.paste)
            v.addWidget(self.paste_name)
        else:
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
        self.msg = _lb("", "Muted")
        v.addWidget(self.msg)
        row = QHBoxLayout()
        row.addStretch(1)
        c = _btn("キャンセル")
        c.clicked.connect(self.reject)
        ok = _btn("保存", "Primary")
        ok.clicked.connect(self._ok)
        ok.setEnabled(self.paste is not None or self.combo.count() > 0)
        row.addWidget(c)
        row.addWidget(ok)
        v.addLayout(row)

    def _ok(self) -> None:
        if self.paste is not None and not valid_user_id(self.paste.text().strip()):
            self.msg.setText("ユーザー ID は数字だけ(17〜20 桁)です")
            return
        self.accept()

    def value(self) -> dict:
        if self.paste is not None:
            rid = self.paste.text().strip()
            r = {"name": self.paste_name.text().strip()[:64] or rid, "guild": ""}
        else:
            rid = self.combo.currentData()
            r = next((x for x in self.choices if x["id"] == rid), {"name": self.combo.currentText().lstrip("@"), "guild": ""})
        out = {
            "id": rid,
            "name": r["name"],
            "view": self.view.isChecked() or self.power.isChecked() or self.cmd.isChecked(),
            "power": self.power.isChecked(),
            "cmd": self.cmd.isChecked(),
            "servers": "*" if self.all.isChecked() else [s for s, cb in self.boxes.items() if cb.isChecked()],
        }
        if not self.member:
            out["guild"] = r.get("guild", "")
        return out


class DiscordTab(QScrollArea):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.info: dict = {}
        self.catalog: dict = {"channels": [], "roles": []}
        self.guild: dict = {"members": []}
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(14)
        v.addWidget(self._basic_fold())
        v.addWidget(self._bot_fold())
        v.addWidget(self._server_fold())
        v.addWidget(self._who_fold())
        v.addStretch(1)
        self.setWidget(body)

    # ---------------- 枠 ----------------
    def _basic_fold(self) -> Fold:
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
        f = Fold("1. 基本設定", "discord/basic", default_open=True)
        f.body.addWidget(
            SetPanel(
                [
                    SetRow("Discord 連携を使う", "サーバーの通知・チャット・操作を Discord のチャンネルでできます。", self.enabled),
                    SetRow("つなぎ方", "", seg),
                    self.state_row,
                ]
            )
        )
        self.mode_desc = _lb("", "Muted")
        f.body.addWidget(self.mode_desc)
        return f

    def _bot_fold(self) -> Fold:
        howto = _btn("Bot の作り方")
        howto.clicked.connect(self._howto)
        self.bot_fold = Fold("2. Bot", "discord/bot", default_open=True, right=howto)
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
        self.bot_fold.body.addLayout(tr)
        return self.bot_fold

    def _server_fold(self) -> Fold:
        self.reload_btn = _btn("チャンネルを読み直す")
        self.reload_btn.clicked.connect(self._load_catalog)
        self.srv_fold = Fold("3. サーバーごとの設定", "discord/servers", default_open=True, right=self.reload_btn)
        self.ch_desc = _lb("", "Muted")
        self.srv_fold.body.addWidget(self.ch_desc)
        self.srv_lay = QVBoxLayout()
        self.srv_lay.setSpacing(10)
        self.srv_fold.body.addLayout(self.srv_lay)
        return self.srv_fold

    def _who_fold(self) -> Fold:
        self.who_fold = Fold("4. Discord で操作できる人", "discord/who", default_open=True)
        b = self.who_fold.body
        b.addWidget(
            _lb(
                "メンバーかロールで決めます。両方に当てはまるときは、強いほうの権限になります。"
                "MCSM のアカウントとつなぐ設定は「アカウント」タブにあります。",
                "Muted",
            )
        )
        self.member_lay = QVBoxLayout()
        self.role_lay = QVBoxLayout()
        for title, btn_text, fn, lay in (
            ("メンバー", "+ メンバーを追加", self._add_member, self.member_lay),
            ("ロール", "+ ロールを足す", lambda: self._edit_perm("roles", None), self.role_lay),
        ):
            h = QHBoxLayout()
            h.addWidget(_lb(title, "RowTitle"))
            h.addStretch(1)
            add = _btn(btn_text)
            add.clicked.connect(fn)
            h.addWidget(add)
            b.addLayout(h)
            lay.setSpacing(6)
            b.addLayout(lay)
        return self.who_fold

    # ---------------- 読み込み ----------------
    def load(self) -> None:
        self.ctl.call("GET", "/discord", on=self._got, on_err=lambda _e: None)

    def _load_catalog(self) -> None:
        self.ctl.call("GET", "/discord/catalog", on=self._got_catalog, on_err=lambda _e: None)

    def _got_catalog(self, d: dict) -> None:
        self.catalog = d
        self._render_servers()

    def _state_text(self, d: dict) -> str:
        if not d.get("enabled"):
            return "オフ"
        bot = d.get("mode") == "bot"
        st = d.get("status", {})
        if st.get("state") == "ready":
            if not bot:
                txt = "✅ 使えます(Webhook の URL を貼ったサーバーに送ります)"
            else:
                txt = f"✅ つながっています({st.get('bot', '')})" + (
                    f" ・ 参加している Discord サーバー: {', '.join(st['guilds'])}"
                    if st.get("guilds")
                    else " ・ まだどの Discord サーバーにも入っていません"
                )
        elif st.get("state") == "connecting":
            txt = "つないでいます…"
        else:
            txt = "❌ " + STATE_TEXT.get(st.get("state", "off"), "")
        if st.get("error"):
            txt += f": {st['error']}"
        if st.get("warning"):
            txt += f"。{st['warning']}"
        return txt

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
        self.state_row.desc.setTextFormat(Qt.TextFormat.PlainText)
        self.state_row.desc.setText(self._state_text(d))
        self.state_row.desc.setVisible(True)
        self.token.setPlaceholderText(
            f"保存済み({d['token_hint']})。替えるときは新しいトークンを貼る" if d.get("has_token") else "Bot のトークンを貼る"
        )
        self.invite.setEnabled(bool(d.get("invite_url")))
        self.bot_fold.setVisible(bot)
        self.who_fold.setVisible(bot)
        # Webhook のときは「2. Bot」がないので、見えている枠だけで番号を振り直す
        self.srv_fold.set_title(f"{3 if bot else 2}. サーバーごとの設定")
        self.reload_btn.setVisible(bot)
        self._render_who()
        if bot and (first or not self.catalog.get("channels")):
            self._load_catalog()
        self._render_servers()
        if d.get("status", {}).get("state") == "connecting":  # つながるまで見に行く
            from PySide6.QtCore import QTimer

            QTimer.singleShot(1500, self.load)

    # ---------------- 変える ----------------
    def _put(self, body: dict, ok_msg: str = "") -> None:
        def done(d: dict) -> None:
            self._got(d)
            if ok_msg:
                self.ctl.toast(ok_msg)

        self.ctl.call("PUT", "/discord", body, on=done, on_err=lambda e: (self._warn(e), self.load()))

    def _warn(self, e) -> None:
        QMessageBox.warning(self, "Discord 連携", getattr(e, "message", str(e)))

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

    # ---- サーバーごと ----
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

    def _render_servers(self) -> None:
        _clear(self.srv_lay)
        d = self.info
        bot = d.get("mode") == "bot"
        if bot and not self.catalog.get("channels"):
            self.ch_desc.setText("Bot がつながって Discord サーバーに入ると、チャンネルを選べます。")
        elif bot:
            self.ch_desc.setText("使わないところは「なし」のまま。")
        else:
            self.ch_desc.setText("Discord のチャンネルの設定 › 連携サービス › ウェブフック で作った URL を貼ります。")
        servers = d.get("servers", {})
        if not servers:
            self.srv_lay.addWidget(_lb("まだサーバーがありません。", "Muted"))
        for name, s in servers.items():
            self.srv_lay.addWidget(self._server_card(name, s, bot, d.get("kinds", {}).get(name) == "bds"))

    def _server_card(self, name: str, s: dict, bot: bool, bds: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("ClientCard")
        v = QVBoxLayout(f)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(_plain(f"{name}(統合版)" if bds else name, "RowTitle"))
        top.addStretch(1)
        test = _btn("テスト")
        ready = self.info.get("enabled") and self.info.get("status", {}).get("state") == "ready"
        test.setEnabled(bool(ready))
        test.setToolTip("通知のチャンネルにテストの通知を送ります" if ready else "Discord につながってから押せます")
        test.clicked.connect(
            lambda _c=False, n=name: self.ctl.call(
                "POST", "/discord/test", {"server": n}, on=lambda _d: self.ctl.toast("テストの通知を送りました"), on_err=self._warn
            )
        )
        top.addWidget(test)
        v.addLayout(top)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        rows = (("notify", "通知"), ("chat", "チャット"), ("console", "コンソール")) if bot else (
            ("notify_hook", "通知の Webhook URL"),
            ("chat_hook", "チャットの Webhook URL"),
        )
        for r, (key, label) in enumerate(rows):
            g.addWidget(_lb(label, "Muted"), r, 0)
            if bot:
                w = self._channel_combo(s.get(key, ""))
                w.currentIndexChanged.connect(lambda _i, n=name, k=key, x=w: self._set_server(n, {k: x.currentData()}))
            else:
                w = QLineEdit(s.get(key, ""))
                w.setPlaceholderText("https://discord.com/api/webhooks/…")
                if bds and key == "chat_hook":
                    w.setPlaceholderText("統合版では使えません")
                    w.setEnabled(bool(w.text()))
                w.editingFinished.connect(lambda n=name, k=key, x=w: self._set_server(n, {k: x.text().strip()}))
            g.addWidget(w, r, 1)
        g.setColumnStretch(1, 1)
        v.addLayout(g)
        v.addWidget(_lb("通知する内容", "Muted"))
        ev = QGridLayout()
        ev.setContentsMargins(0, 0, 0, 0)
        boxes: dict[str, QCheckBox] = {}
        chosen = set(s.get("events", []))
        for i, (k, label) in enumerate(self.info.get("events", {}).items()):
            cb = QCheckBox(label)
            cb.setChecked(k in chosen)
            boxes[k] = cb
            ev.addWidget(cb, i // 4, i % 4)
        for cb in boxes.values():
            cb.toggled.connect(lambda _on, n=name: self._set_server(n, {"events": [k for k, x in boxes.items() if x.isChecked()]}))
        v.addLayout(ev)
        if bds:
            v.addWidget(
                _lb(
                    "統合版(BDS)はチャットをログに出さないので、マイクラ → Discord のチャットは届きません(Discord → マイクラ はできます)。"
                    if bot
                    else "統合版(BDS)はチャットをログに出さないので、チャットは使えません(通知は使えます)。",
                    "Muted",
                )
            )
        return f

    def _set_server(self, name: str, change: dict) -> None:
        cur = dict(self.info.get("servers", {}).get(name, {}))
        if all(cur.get(k) == v for k, v in change.items()):
            return
        cur.update(change)
        self._put({"servers": {name: cur}})

    # ---- 操作できる人 ----
    def _render_who(self) -> None:
        for kind, lay in (("members", self.member_lay), ("roles", self.role_lay)):
            _clear(lay)
            items = self.info.get(kind, [])
            if not items:
                lay.addWidget(_lb("まだありません。", "Muted"))
            for i, r in enumerate(items):
                lay.addWidget(self._perm_card(kind, i, r))

    def _perm_card(self, kind: str, i: int, r: dict) -> QFrame:
        f = QFrame()
        f.setObjectName("ClientCard")
        h = QHBoxLayout(f)
        h.setContentsMargins(14, 8, 14, 8)
        h.addWidget(_plain(("@" if kind == "roles" else "") + r["name"], "RowTitle"))
        can = [t for k, t in (("view", "見る"), ("power", "起動・停止"), ("cmd", "コマンド")) if r.get(k)]
        sv = "すべてのサーバー" if r["servers"] == "*" else ("、".join(r["servers"]) or "サーバーなし")
        h.addWidget(_plain(f"{'・'.join(can) or 'なし'} ・ {sv}", "Muted"), 1)
        ed = _btn("変える")
        ed.clicked.connect(lambda _c=False: self._edit_perm(kind, i))
        h.addWidget(ed)
        rm = _btn("外す")
        rm.clicked.connect(lambda _c=False: self._put({kind: [x for j, x in enumerate(self.info[kind]) if j != i]}))
        h.addWidget(rm)
        return f

    def _add_member(self) -> None:
        def got(d: dict) -> None:
            self.guild = d
            self._edit_perm("members", None)

        self.ctl.call("GET", "/discord/guild-members", on=got, on_err=self._warn)

    def _edit_perm(self, kind: str, idx: int | None) -> None:
        items = list(self.info.get(kind, []))
        cur = items[idx] if idx is not None else None
        have = {r["id"] for r in items}
        member = kind == "members"
        source = self.guild.get("members", []) if member else self.catalog.get("roles", [])
        pick = [r for r in source if r["id"] not in have or (cur and r["id"] == cur["id"])]
        if not member and cur is None and not pick:
            QMessageBox.information(
                self, "ロール", "選べるロールがありません。Bot を Discord サーバーに入れてから「チャンネルを読み直す」を押してください。"
            )
            return
        dlg = RoleDialog(self, pick, list(self.info.get("servers", {})), cur, member=member, note=self.guild.get("error", ""))
        if dlg.exec():
            val = dlg.value()
            if idx is None:
                items = [x for x in items if x["id"] != val["id"]] + [val]
            else:
                items[idx] = val
            self._put({kind: items})
