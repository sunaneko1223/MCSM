"""統合版公式(Bedrock)の Addon タブ: リソースパックとビヘイビアーパック。

並び(ユーザー指定):
    [リソースパック][ビヘイビアーパック]
                                 [+リソースパック/ビヘイビアーパック を追加]
    リソースパックを強制する | [スイッチ]   ← リソースパックのときだけ
    (追加ボタンの名前も、開いているほうに合わせる)
    [検索] | [フィルター] [並び替え]
    (一覧: プラグインと同じカード)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QButtonGroup, QFileDialog, QHBoxLayout, QMessageBox, QToolButton, QWidget

from .plugins_tab import PluginsTab
from .settings_tab import _seg_button
from .widgets import Switch, label

if TYPE_CHECKING:
    from .main_window import MainWindow

KINDS = (("resource", "リソースパック", "resource_packs"), ("behavior", "ビヘイビアーパック", "behavior_packs"))


class AddonTab(PluginsTab):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__(ctl)
        self.pack_kind = "resource"
        self.packs: dict = {}
        v = self.layout()
        # [リソースパック][ビヘイビアーパック]
        seg = QWidget()
        sh = QHBoxLayout(seg)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(6)
        self.seg_group = QButtonGroup(seg)
        self.seg_btns = {}
        for key, text, _folder in KINDS:
            b = _seg_button(text)
            b.setCheckable(True)
            b.setChecked(key == self.pack_kind)
            b.clicked.connect(lambda _c=False, k=key: self.set_pack_kind(k))
            self.seg_group.addButton(b)
            self.seg_btns[key] = b
            sh.addWidget(b)
        sh.addStretch(1)
        v.insertWidget(0, seg)
        # 追加ボタン: メニューではなく、押すとファイルを選ぶ
        self.add_btn.setMenu(None)
        self.add_btn.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        self.add_btn.clicked.connect(self._add_file)
        # リソースパックを強制する | [スイッチ]
        req = QWidget()
        self.req_row = req
        rh = QHBoxLayout(req)
        rh.setContentsMargins(0, 0, 0, 0)
        t = label("リソースパックを強制する", None)
        t.setStyleSheet("font-weight:bold")
        t.setToolTip("オンにすると、入る人はリソースパックのダウンロードを断れません(server.properties の texturepack-required)")
        self.required = Switch()
        self.required.setAccessibleName("リソースパックを強制する")
        self.required.toggled.connect(self._set_required)
        rh.addWidget(t)
        rh.addStretch(1)
        rh.addWidget(self.required)
        v.insertWidget(2, req)
        self.set_pack_kind("resource")

    # ---- 表示 ----
    def set_kind(self, kind) -> None:  # プラグインタブ用のもの(使わない)
        pass

    def set_pack_kind(self, key: str) -> None:
        self.pack_kind = key
        text, folder = next((t, f) for k, t, f in KINDS if k == key)
        self.word = text
        self.folder_name = folder
        self.seg_btns[key].setChecked(True)
        self.filter_q.setPlaceholderText(f"{text}を検索")
        # 開いているほうに合わせる: 追加ボタンの名前、「強制する」はリソースパックのときだけ
        self.add_btn.setText(f"+{text}を追加")
        self.req_row.setVisible(key == "resource")
        self._show()

    def _is_bds(self) -> bool:
        s = self.ctl.servers.get(self.name or "") or {}
        return str((s.get("info") or {}).get("type") or "").lower() == "bds"

    def reload(self) -> None:
        name = self.name
        if name and self._is_bds():  # 統合版公式のときだけ(ほかのサーバーではタブを隠している)
            self.ctl.call("GET", f"/servers/{name}/packs", on=lambda d: self._got(name, d), on_err=self._err)

    def _got(self, name: str, d: dict) -> None:
        if name != self.name:
            return
        self.packs = d
        self.required.blockSignals(True)
        self.required.setChecked(bool(d.get("required")))
        self.required.blockSignals(False)
        self._show()

    def _show(self) -> None:
        self.items_all = list(self.packs.get(self.pack_kind) or [])
        warn = any(p.get("warn") for p in self.items_all)
        self.notice.setVisible(warn)
        if warn:
            self.notice.setText(
                "⚠ の付いたパックは、ワールドの実験的機能(ベータ API など)がオンでないと動きません。"
                "サーバーでは切り替えられないので、PCのマイクラでワールドを作るときにオンにして、そのワールドを取り込んでください。"
            )
        self._apply_view()

    # ---- 操作 ----
    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "Addon", getattr(e, "message", str(e)))

    def _set_required(self, on: bool) -> None:
        self.ctl.call(
            "PUT",
            f"/servers/{self.name}/packs/required",
            {"required": on},
            on=lambda _d: self.ctl.toast(("リソースパックを強制します" if on else "リソースパックを強制しません") + self._restart_note()),
            on_err=lambda e: (self._err(e), self.reload()),
        )

    def _set_enabled(self, file: str, on: bool) -> None:
        p = next((x for x in self.items_all if x["file"] == file), None)
        if p is None or bool(p["enabled"]) == on:
            return
        self.ctl.call(
            "POST",
            f"/servers/{self.name}/packs/toggle",
            {"kind": self.pack_kind, "folder": file, "enabled": on},
            on=lambda _d: (self.ctl.toast(("有効" if on else "無効") + "にしました" + self._restart_note()), self.reload()),
            on_err=lambda e: (self._err(e), self.reload()),
        )

    def _delete(self) -> None:
        p = self._sel()
        if not p:
            return
        if QMessageBox.question(self, f"{self.word}を削除", f"{p['name']} を削除します(ごみ箱へ)。") != QMessageBox.StandardButton.Yes:
            return
        body = {"kind": self.pack_kind, "folder": p["file"]}

        def err(e: Exception) -> None:
            if getattr(e, "code", "") == "no_trash":
                if (
                    QMessageBox.warning(
                        self,
                        "ごみ箱に移せません",
                        "完全に削除しますか?(元に戻せません)",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    )
                    == QMessageBox.StandardButton.Yes
                ):
                    self.ctl.call("POST", f"/servers/{self.name}/packs/delete", {**body, "permanent": True}, on=lambda _d: self.reload())
                return
            self._err(e)

        self.ctl.call("POST", f"/servers/{self.name}/packs/delete", body, on=lambda _d: self.reload(), on_err=err)

    def _add_file(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, f"{self.word}のファイル", "", "アドオン (*.mcpack *.mcaddon *.zip)")
        if f:
            self.add_path(f)

    def add_path(self, path: str) -> None:
        def ok(d: dict) -> None:
            added = d.get("added") or []
            names = "、".join(a["name"] + ("(更新)" if a.get("updated") else "") for a in added)
            self.ctl.toast(f"{len(added)}個入れました: {names}" + self._restart_note())
            kinds = {a["kind"] for a in added}
            if kinds and self.pack_kind not in kinds:
                self.set_pack_kind(next(iter(kinds)))
            self.reload()

        self.ctl.call("POST", f"/servers/{self.name}/packs/add", {"path": path}, on=ok, on_err=self._err)
