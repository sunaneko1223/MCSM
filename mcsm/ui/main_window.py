"""メイン画面(案E)。上バー(ロゴ・ツール・サーバータブ)+左アイコン列+ページ。

状態の持ち主はコア。この画面はコアから受け取った内容を表示し、操作を依頼するだけ。
"""

from __future__ import annotations

import itertools
import os
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..core.logparse import parse_line
from . import theme
from .app_settings import AppSettingsPage
from .client import ApiError, CoreClient, CoreUnavailable
from .pages import RUNNING_LIKE, ServerDetailPage, ServerListPage
from .remote_page import RemotePage
from .widgets import CONSOLE_MAX_LINES, ImportServerDialog, ServerTabs, install_jp_buttons, install_no_wheel

PAGE_LIST, PAGE_DETAIL, PAGE_SETTINGS, PAGE_REMOTE = 0, 1, 2, 3


def detect_lan_ip() -> str:
    """このPCのLAN内アドレス(実際の通信はしない)。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class BackgroundWidget(QWidget):
    """窓の中の後ろ: 背景画像(ぼかし)の上に、画面の色を「暗さ」の濃さで重ねる。画像がないときは何もしない。"""

    def __init__(self) -> None:
        super().__init__()
        self._pix = None
        self._dim = 0.55
        self._src: tuple = ()

    def set_image(self, path: str, dim: int, blur: int) -> None:
        from PySide6.QtGui import QImage, QPixmap

        self._dim = max(0, min(90, int(dim))) / 100
        key = (path, int(blur))
        if not path:
            self._pix, self._src = None, ()
        elif key != self._src:
            img = QImage(path)
            if img.isNull():
                self._pix, self._src = None, ()
            else:
                if img.width() > 1920:
                    img = img.scaledToWidth(1920, Qt.TransformationMode.SmoothTransformation)
                self._pix, self._src = QPixmap.fromImage(_blurred(img, int(blur))), key
        self.update()

    def paintEvent(self, e) -> None:
        from PySide6.QtGui import QColor, QPainter

        if self._pix is None:
            return super().paintEvent(e)
        # 窓の大きさ・暗さが変わったときだけ作り直して、あとは描き写すだけ(子の部品が描き直すたびに呼ばれるので)
        r = self.rect()
        key = (r.width(), r.height(), self._dim, theme.BG, self._src)
        if getattr(self, "_cache_key", None) != key:
            from PySide6.QtGui import QPixmap

            pm = self._pix.scaled(r.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            out = QPixmap(r.size())
            q = QPainter(out)
            q.drawPixmap((r.width() - pm.width()) // 2, (r.height() - pm.height()) // 2, pm)
            c = QColor(theme.BG)
            c.setAlphaF(self._dim)
            q.fillRect(out.rect(), c)
            q.end()
            self._cache, self._cache_key = out, key
        p = QPainter(self)
        p.drawPixmap(e.rect(), self._cache, e.rect())
        p.end()


def _perf_log(msg: str) -> None:
    """重さを調べるための記録(logs/perf.log)。失敗しても何もしない。"""
    try:
        from ..crashlog import _log_dir

        p = _log_dir() / "perf.log"
        if p.exists() and p.stat().st_size > 200_000:
            p.unlink()
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _blurred(img, radius: int):
    """QGraphicsBlurEffect で1回だけぼかした画像を作る。"""
    if radius <= 0:
        return img
    from PySide6.QtGui import QImage, QPainter, QPixmap
    from PySide6.QtWidgets import QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene

    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(QPixmap.fromImage(img))
    eff = QGraphicsBlurEffect()
    eff.setBlurRadius(radius * 2)
    eff.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(eff)
    scene.addItem(item)
    out = QImage(img.size(), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(0)
    p = QPainter(out)
    scene.render(p, out.rect(), item.boundingRect())
    p.end()
    return out


class MainWindow(QMainWindow):
    def __init__(self, client: CoreClient) -> None:
        super().__init__()
        self.setWindowTitle("MCSM")
        self.setWindowIcon(theme.app_icon())
        self.resize(1280, 800)
        self.setMinimumSize(980, 620)
        self.client = client
        self.lan_ip = detect_lan_ip()
        self._tok = itertools.count(1)
        self._pending: dict[int, tuple] = {}
        self.servers: dict[str, dict] = {}
        self._logs: dict[str, deque[tuple[str, str]]] = {}
        self._log_buf: dict[str, list[tuple[str, str]]] = {}
        self._console_stale = False  # 別の画面にいる間に、開いているサーバーのログが届いた
        self._loaded_console: set[str] = set()
        self.wizard = None
        self._job_watchers: dict[str, list] = {}
        self.java_auto = False  # Java を自動でダウンロードする(アプリ設定 → Java)
        self.system: dict | None = None  # PC全体のCPU・メモリ(2秒ごと)
        self.prev_log_time: dict[str, float] = {}  # latest.log から読んだ前回ログの時刻

        root = BackgroundWidget()  # カスタマイズの背景画像を描く
        self.bg = root
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self._build_tabbar()
        # 左: サイドバー(上から下まで) / 右: 左上にメニューバー、その下に中身(設計書 19-1)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        menu_row = QWidget()
        menu_row.setObjectName("MenuRow")
        menu_row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        menu_row.setStyleSheet(f"#MenuRow{{background:{theme.PANEL}}}")
        mr = QHBoxLayout(menu_row)
        mr.setContentsMargins(8, 4, 8, 0)
        self.menubar = QMenuBar()
        self._build_menubar()
        mr.addWidget(self.menubar)
        mr.addStretch(1)
        right.addWidget(menu_row)
        self.stack = QStackedWidget()
        self.list_page = ServerListPage(self)
        self.detail_page = ServerDetailPage(self)
        self.settings_page = AppSettingsPage(self)
        self.remote_page = RemotePage(self)
        for p in (self.list_page, self.detail_page, self.settings_page, self.remote_page):
            self.stack.addWidget(p)
        right.addWidget(self.stack, 1)
        body.addLayout(right, 1)
        v.addLayout(body, 1)
        self.statusBar().setStyleSheet(f"color:{theme.MUTED}; background:{theme.PANEL};")
        self.go_page(PAGE_DETAIL)  # 最初はダッシュボード(サーバーがなければ案内を出す)

        client.result.connect(self._on_result)
        client.event.connect(self._on_event)
        client.connection_lost.connect(lambda: self.toast("コアに接続できません。再接続しています…", 4000))
        self._flush = QTimer(self)  # ログは約50msごとにまとめて描画(大量ログでもフリーズしない)
        self._flush.timeout.connect(self._flush_logs)
        self._flush.start(50)
        self._poll = QTimer(self)  # 稼働中は2秒ごとにCPU・メモリを取り直す
        self._poll.timeout.connect(self._poll_stats)
        self._poll.start(2000)
        self._really_quit = False
        self._first_open_done = False
        self._list_dirty = False  # 一覧を見ていない間に変わったら、次に開いたとき作り直す
        self._poll_n = 0
        self._pix_cache: dict[str, tuple] = {}
        install_no_wheel(QApplication.instance())  # 選択肢・数字の欄はホイールで変えない(設計書 18-1)
        install_jp_buttons(QApplication.instance())  # 確認の「Yes/No」を「はい/いいえ」に
        self._build_tray()
        self.call("GET", "/servers", on=self._got_servers)
        client.start_events()

    # ================= システムトレイ(設計書 17-3) =================
    def _build_tray(self) -> None:
        self.tray: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(theme.app_icon(), self)
        menu = QMenu(self)
        a_open = QAction("MCSMを開く", menu)
        a_open.triggered.connect(self.show_window)
        menu.addAction(a_open)
        menu.addSeparator()
        self.tray_info = QAction("動いているサーバー: 0", menu)
        self.tray_info.setEnabled(False)
        menu.addAction(self.tray_info)
        menu.addSeparator()
        a_quit = QAction("MCSMを終了(サーバーは動き続けます)", menu)
        a_quit.triggered.connect(self.quit_gui)
        menu.addAction(a_quit)
        a_core = QAction("コアごと終了…", menu)
        a_core.triggered.connect(lambda: (self.show_window(), self.shutdown_core()))
        menu.addAction(a_core)
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        tray.setToolTip("MCSM")
        tray.setVisible(self.tray_enabled())  # アプリ設定の「システムトレイを有効化」
        self.tray = tray
        self._tray_menu = menu
        QApplication.instance().setQuitOnLastWindowClosed(False)

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _update_tray(self) -> None:
        if not self.tray:
            return
        n = sum(1 for s in self.servers.values() if s["state"] in ("STARTING", "RUNNING", "STOPPING"))
        self.tray_info.setText(f"動いているサーバー: {n}")
        self.tray.setToolTip(f"MCSM ・ 動いているサーバー {n}")

    def notify(self, title: str, text: str, warn: bool = True) -> None:
        """大事な知らせ。窓が見えていなくても届くよう、トレイからも出す。"""
        self.toast(f"{title}: {text}", 8000)
        if self.tray and self.tray.isVisible() and (not self.isVisible() or not self.isActiveWindow()):
            icon = QSystemTrayIcon.MessageIcon.Warning if warn else QSystemTrayIcon.MessageIcon.Information
            self.tray.showMessage(title, text, icon, 8000)

    @staticmethod
    def tray_enabled() -> bool:
        """システムトレイを使うか(オフなら「×」でサーバーもコアもすべて閉じる)。"""
        return QSettings("MCSM", "MCSM").value("ui/close_to_tray", True, type=bool)

    def set_tray_enabled(self, on: bool) -> None:
        QSettings("MCSM", "MCSM").setValue("ui/close_to_tray", on)
        if self.tray:
            self.tray.setVisible(on)

    def quit_gui(self) -> None:
        """画面だけ終了する(コアとサーバーは動き続ける)。"""
        if self.isVisible() and not self.detail_page.confirm_leave():
            return
        self._really_quit = True
        self._cleanup()
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    def _cleanup(self) -> None:
        self._poll.stop()
        self._flush.stop()
        self.client.close()

    # ================= 画面の骨組み =================
    def _build_tabbar(self) -> None:
        """開いているサーバーのタブ(置き場所はサーバーの画面の一番上。設計書 19-1)。"""
        self.tabbar = ServerTabs()  # サーバーアイコン + 名前 + 状態の点 + ×
        self.tabbar.tabCloseRequested.connect(self._close_tab)
        self.tabbar.currentChanged.connect(self._tab_changed)

    def _build_menubar(self) -> None:
        """ファイル / サーバー / ヘルプ(設計書 19-1)。"""
        mb = self.menubar
        f = mb.addMenu("ファイル")
        f.addAction("サーバーを作成…", self.open_create)
        f.addAction("既存のサーバーを取り込む…", self.import_server)
        f.addAction("サーバーのフォルダを開く", lambda: self.open_folder(self.current_server()))
        f.addSeparator()
        f.addAction("アプリ設定", lambda: self.go_page(PAGE_SETTINGS))
        f.addSeparator()
        f.addAction("画面を閉じる(サーバーは動き続けます)", self.quit_gui)
        f.addAction("コアごと終了…", self.shutdown_core)
        sm = mb.addMenu("サーバー")
        self.menu_actions = {
            "start": sm.addAction("起動", lambda: self.action(self.current_server(), "start")),
            "stop": sm.addAction("停止", lambda: self.action(self.current_server(), "stop")),
            "restart": sm.addAction("再起動", lambda: self.action(self.current_server(), "restart")),
        }
        sm.addSeparator()
        self.menu_actions["kill"] = sm.addAction("強制終了…", lambda: self.kill(self.current_server()))
        sm.addSeparator()
        self.menu_actions["remove"] = sm.addAction("登録を解除(ファイルは残す)…", lambda: self.remove_server(self.current_server()))
        self.menu_actions["delete"] = sm.addAction("サーバーを削除(フォルダごと)…", lambda: self.delete_server(self.current_server()))
        sm.aboutToShow.connect(self._update_server_menu)
        h = mb.addMenu("ヘルプ")
        h.addAction("ログのフォルダを開く", self._open_log_dir)
        h.addAction("MCSMについて", self._about)

    # ================= API & Remote(AI連携) =================
    def _got_ai_config(self, cfg: dict) -> None:
        """AI連携の有効/無効をメニューと設定画面に反映する(Web版などは今後)。"""
        on = bool(cfg.get("enabled"))
        self._remote_on = {**getattr(self, "_remote_on", {}), "ai": on}
        self.settings_page.set_ai_enabled(on)
        self.remote_page.set_config(cfg)
        self._update_remote_rail()

    def _update_remote_rail(self) -> None:
        """AI連携・Web版・Discord 連携のどれかが有効なら、左のメニューに「API & Remote」を出す。"""
        on = any(getattr(self, "_remote_on", {}).values())
        self.rail["remote"].setVisible(on)
        if not on and self.stack.currentIndex() == PAGE_REMOTE:
            self.go_page(PAGE_SETTINGS)

    def got_web_config(self, cfg: dict) -> None:
        on = bool(cfg.get("enabled"))
        if on and cfg.get("running") and not getattr(self, "_web_fw_asked", False):
            # 前からオンだった(起動しただけ)ときも、まだ許可していなければ1回だけ聞く
            self._web_fw_asked = True
            QTimer.singleShot(500, self.remote_page.web_tab.ask_firewall)
        self._remote_on = {**getattr(self, "_remote_on", {}), "web": on}
        self.settings_page.set_web_enabled(on)
        self._update_remote_rail()

    def open_android(self) -> None:
        """アプリ設定の「アプリの入手」: API & Remote の Android版タブへ(Web版がオフならオンにするか聞く)。"""

        def go(_cfg=None) -> None:
            self.rail["remote"].setVisible(True)
            self.go_page(PAGE_REMOTE)
            self.remote_page.show_tab(2)

        if getattr(self, "_remote_on", {}).get("web"):
            go()
            return
        r = QMessageBox.question(self, "Android版", "Android のアプリは Web版の入口を使います。Web版をオンにしますか?")
        if r != QMessageBox.StandardButton.Yes:
            return

        def done(cfg: dict) -> None:
            self.got_web_config(cfg)
            go()
            if cfg.get("error"):
                QMessageBox.warning(self, "Web版", cfg["error"])

        self.call("PUT", "/web/config", {"enabled": True}, on=done, on_err=lambda e: QMessageBox.warning(self, "Web版", str(e)))

    def set_web_enabled(self, on: bool) -> None:
        def done(cfg: dict) -> None:
            if on:
                self._web_fw_asked = False  # オンにし直したら、もう一度確かめる
            self.got_web_config(cfg)
            if on and not self._remote_on.get("ai"):
                self.remote_page.show_tab(1)
            if on and cfg.get("running") and not self._web_fw_asked:
                self._web_fw_asked = True
                self.remote_page.web_tab.ask_firewall()
            if cfg.get("error"):
                QMessageBox.warning(self, "Web版", cfg["error"])

        self.call(
            "PUT",
            "/web/config",
            {"enabled": on},
            on=done,
            on_err=lambda e: (QMessageBox.warning(self, "Web版", str(e)), self.settings_page.set_web_enabled(not on)),
        )

    # ---- カスタマイズ ----
    def apply_appearance(self, cfg: dict) -> None:
        from . import appearance

        app = QApplication.instance()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # 全部の部品を塗り直すので少し待つ
        # 塗り直しの間は部品ごとに何万回も出来事が起きるので、ホイールの見張りを一時的に外す
        nw = getattr(app, "_mcsm_no_wheel", None)
        if nw is not None:
            app.removeEventFilter(nw)
        t0 = time.perf_counter()
        try:
            appearance.apply(app, cfg, window=self)
        finally:
            if nw is not None:
                app.installEventFilter(nw)
            QApplication.restoreOverrideCursor()
        _perf_log(f"見た目の塗り直し {time.perf_counter() - t0:.2f}秒 (部品 {len(app.allWidgets())} 個)")
        self.bg.set_image(cfg.get("background") or "", cfg.get("dim", 55), cfg.get("blur", 6))

    def reopen_gui(self) -> None:
        """画面だけ開き直す(コアとサーバーはそのまま)。カスタマイズを全部の部品に効かせるため。"""
        import subprocess

        from ..frozen import gui_command

        srv = getattr(self, "_gui_server", None)
        if srv is not None:
            srv.close()  # 新しい画面が「もう開いている」と思わないように
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(gui_command(), creationflags=flags, close_fds=True)
        self.quit_gui()

    # ---- MCSM そのもののアップデート ----
    def check_app_update(self, force: bool = False, quiet: bool = True) -> None:
        """起動したときと6時間ごとに確かめる。新しいバージョンがあれば1回だけ知らせる。"""

        def got(d: dict) -> None:
            self._app_update = d
            self.settings_page.set_app_update(d)
            if d.get("available"):
                if not quiet:
                    self.app_update()
                elif getattr(self, "_app_update_told", "") != d["latest"]:
                    self._app_update_told = d["latest"]
                    self.notify("MCSM", f"新しいバージョン {d['latest']} があります。アプリ設定 › MCSMについて からアップデートできます。")
            elif not quiet:
                QMessageBox.information(self, "アップデート", f"最新です({d.get('current')})。")

        def err(e) -> None:
            if not quiet:
                QMessageBox.warning(self, "アップデート", getattr(e, "message", str(e)))

        self.call("GET", "/app/update" + ("?force=true" if force else ""), on=got, on_err=err)

    def app_update(self) -> None:
        d = getattr(self, "_app_update", {}) or {}
        if not d.get("available"):
            self.check_app_update(force=True, quiet=False)
            return
        if not d.get("installer"):  # MCSM.bat 版: ページを開くだけ
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl(d.get("page", "https://github.com/sunaneko1223/MCSM/releases/latest")))
            return
        running = self._running()
        notes = (d.get("notes") or "").split("\n---")[0].strip()
        if len(notes) > 600:
            notes = notes[:600] + "…"
        msg = (
            f"MCSM {d['latest']} にアップデートします。\n\n"
            + (f"更新内容:\n{notes}\n\n" if notes else "")
            + "ダウンロードしたあと、"
            + ("動いているサーバーを止めて、" if running else "")
            + "MCSM をいったん終了して入れ替えます。終わると自動で起動し直します。"
        )
        if QMessageBox.question(self, "アップデート", msg) != QMessageBox.StandardButton.Yes:
            return
        from .job_dialog import run_job

        def downloaded(job: dict) -> None:
            res = job.get("result") or {}
            if job.get("state") != "done" or not res.get("command"):
                return
            self._run_installer(res["command"], running, res.get("sha256", ""), int(res.get("size") or 0))

        self.call(
            "POST",
            "/app/update/download",
            {},
            on=lambda r: run_job(self, "MCSM のアップデート", r["job"], downloaded),
            on_err=lambda e: QMessageBox.warning(self, "アップデート", getattr(e, "message", str(e))),
        )

    def _run_installer(self, command: list[str], stop: bool, sha256: str = "", size: int = 0) -> None:
        import subprocess
        from pathlib import Path

        from ..core import selfupdate

        # 動かす直前にもう一度確かめる(ダウンロードしてから差し替えられていないか)
        try:
            if not sha256:
                raise selfupdate.UpdateError("インストーラーを確かめる情報がありません")
            selfupdate.check_file(Path(command[0]), size, sha256)
        except (selfupdate.UpdateError, OSError) as e:
            QMessageBox.warning(self, "アップデート", str(e))
            return

        def go(_d=None) -> None:
            flags = 0
            if os.name == "nt":
                flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(command, creationflags=flags, close_fds=True)
            self._really_quit = True
            self._cleanup()
            if self.tray:
                self.tray.hide()
            self.close()
            QApplication.quit()

        self.call(
            "POST",
            "/core/shutdown",
            {"stop_servers": stop},
            on=go,
            on_err=lambda e: QMessageBox.warning(self, "アップデート", "MCSM を終了できませんでした: " + getattr(e, "message", str(e))),
        )

    def got_discord_config(self, cfg: dict) -> None:
        on = bool(cfg.get("enabled"))
        self._remote_on = {**getattr(self, "_remote_on", {}), "discord": on}
        self.settings_page.set_discord_enabled(on)
        self._update_remote_rail()

    def set_discord_enabled(self, on: bool) -> None:
        def done(cfg: dict) -> None:
            self.got_discord_config(cfg)
            if on:
                self.go_page(PAGE_REMOTE)
                self.remote_page.show_tab(3)

        self.call(
            "PUT",
            "/discord",
            {"enabled": on},
            on=done,
            on_err=lambda e: (QMessageBox.warning(self, "Discord 連携", str(e)), self.settings_page.set_discord_enabled(not on)),
        )

    def set_ai_enabled(self, on: bool) -> None:
        self.call("POST", "/ai/config", {"enabled": on}, on=self._got_ai_config)

    def _web_pending(self, p: dict) -> None:
        """Web版: 新しいアカウント・端末。確認コードを見比べて、許可するか聞く。"""
        from .web_tab import WebApproveDialog

        self.show_window()
        dlg = WebApproveDialog(self, p)
        self._web_dialogs = getattr(self, "_web_dialogs", [])
        self._web_dialogs.append(dlg)

        def done(code: int) -> None:
            ok = code == 1
            self.call(
                "POST",
                f"/web/pending/{p['id']}",
                {"approve": ok},  # 役割なし = 見るだけ・サーバー 0 台(権限の画面を閉じてもそのまま)
                on=lambda _d: (self.toast("許可しました" if ok else "拒否しました"), self._after_approve(p) if ok else None),
                on_err=lambda _e: self.toast("許可の時間が過ぎていました(5分)。もう一度ログインしてもらってください", 6000),
            )
            self._web_dialogs.remove(dlg)

        dlg.finished.connect(done)
        dlg.open()

    def _after_approve(self, p: dict) -> None:
        """新しいアカウントを許可したら、続けて役割とサーバーを聞く。"""
        from .web_tab import ask_role

        if p.get("kind") == "account" and p.get("account"):
            from .web_tab import where_text

            who = " ・ ".join(x for x in (p.get("label"), where_text(p.get("ip", ""))) if x)
            title = f"{p.get('name', '')} の権限" + (f"({who})" if who else "")
            got = ask_role(self, title, list(self.servers), p.get("role", "viewer"), p.get("servers", []))
            if got is not None:
                role, servers = got
                body = {"role": role, "servers": servers}
                done = lambda _d: (self.toast("権限を決めました"), self.remote_page.account_tab.load())
                self.call("PUT", f"/web/accounts/{p['account']}", body, on=done)
        self.remote_page.account_tab.load()

    def _ai_confirm(self, ev: dict) -> None:
        """AIが消す操作をしようとしている。はい/いいえ を聞いてコアに返す。"""
        self.show_window()
        who = ev.get("client") or "AI"
        r = QMessageBox.warning(
            self,
            f"AIの操作の確認({who})",
            f"{who} が次の操作をしようとしています。\n\n{ev.get('title', '')}\n{ev.get('text', '')}\n\n実行してよいですか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        ok = r == QMessageBox.StandardButton.Yes
        self.call("POST", f"/ai/confirm/{ev['id']}", {"approved": ok}, on_err=lambda _e: self.toast("確認の時間が過ぎていました", 5000))

    def _update_server_menu(self) -> None:
        s = self.servers.get(self.current_server() or "")
        allowed = set(s["allowed_actions"]) if s else set()
        for k, a in self.menu_actions.items():
            if k in ("remove", "delete"):
                a.setEnabled(bool(s) and s["state"] in ("STOPPED", "CRASHED"))
            else:
                a.setEnabled(k in allowed)

    def _open_log_dir(self) -> None:
        from ..core.paths import app_data_dir

        d = app_data_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        self._open_path(str(d))

    def _open_path(self, path: str) -> None:
        import os
        import subprocess
        import sys

        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    def _about(self) -> None:
        from ..version import __version__

        QMessageBox.about(self, "MCSMについて", f"MCSM {__version__}\nMinecraftサーバー管理ソフト(MITライセンス)")

    def _build_sidebar(self) -> QWidget:
        """文字付きのサイドバー(設計書 19-1)。"""
        bar = QWidget()
        bar.setObjectName("Sidebar")
        bar.setFixedWidth(200)
        v = QVBoxLayout(bar)
        v.setContentsMargins(12, 14, 12, 14)
        v.setSpacing(4)
        top = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(theme.app_icon().pixmap(30, 30))
        logo.setStyleSheet("background:transparent")
        name = QLabel("MCSM")
        name.setStyleSheet("font-size:14pt; font-weight:bold; background:transparent")
        top.addWidget(logo)
        top.addWidget(name)
        top.addStretch(1)
        v.addLayout(top)
        v.addSpacing(14)
        self.rail_group = QButtonGroup(self)
        self.rail_group.setExclusive(True)
        self.rail = {}

        def mk(key: str, text: str, page: int) -> QPushButton:
            b = QPushButton(text)
            b.setObjectName("NavBtn")
            b.setCheckable(True)
            b.setAccessibleName(text)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.rail_group.addButton(b)
            b.clicked.connect(lambda: self.go_page(page))
            self.rail[key] = b
            return b

        v.addWidget(mk("detail", "ダッシュボード", PAGE_DETAIL))
        v.addWidget(mk("list", "サーバー一覧", PAGE_LIST))
        v.addWidget(mk("remote", "API && Remote", PAGE_REMOTE))  # & は1つだと下線の印になる
        self.rail["remote"].setVisible(False)  # アプリ設定でどれかを有効にしたときだけ出す
        v.addWidget(mk("settings", "アプリ設定", PAGE_SETTINGS))
        v.addStretch(1)
        return bar

    def go_page(self, page: int) -> None:
        if (
            self.stack.currentIndex() == PAGE_DETAIL
            and page != PAGE_DETAIL
            and hasattr(self, "detail_page")
            and not self.detail_page.confirm_leave()
        ):
            self.rail["detail"].setChecked(True)
            return
        self.stack.setCurrentIndex(page)
        if page == PAGE_DETAIL and self._console_stale and self.detail_page.name:
            self._console_stale = False
            self.detail_page.console.set_lines(self.logs_for(self.detail_page.name))
        key = {PAGE_LIST: "list", PAGE_DETAIL: "detail", PAGE_SETTINGS: "settings", PAGE_REMOTE: "remote"}[page]
        self.rail[key].setChecked(True)
        if page == PAGE_LIST and hasattr(self, "servers"):
            if self._list_dirty:
                self._list_dirty = False
                self.list_page.refresh()
            self.call("GET", "/servers", on=self._got_servers_if_changed, on_err=lambda _e: None)

    def toast(self, text: str, ms: int = 2500) -> None:
        self.statusBar().showMessage(text, ms)

    # ================= サーバータブ =================
    def current_server(self) -> str | None:
        i = self.tabbar.currentIndex()
        return self.tabbar.tabData(i) if i >= 0 else None

    def _tab_index(self, name: str) -> int:
        for i in range(self.tabbar.count()):
            if self.tabbar.tabData(i) == name:
                return i
        return -1

    def open_server(self, name: str) -> None:
        i = self._tab_index(name)
        if i < 0:
            i = self.tabbar.addTab(name)
            self.tabbar.setTabData(i, name)
            self._update_tab(name)
        self.tabbar.setCurrentIndex(i)
        self.detail_page.show_server(name)
        self._ensure_console(name)
        self.go_page(PAGE_DETAIL)

    def _update_tab(self, name: str) -> None:
        i = self._tab_index(name)
        s = self.servers.get(name)
        if i < 0 or not s:
            return
        fg, _bg = theme.STATE_STYLE.get(s["state"], (theme.TEXT, ""))
        self.tabbar.setTabIcon(i, self._dot_icon(fg))
        self.tabbar.setTabPixmap(i, self.server_pixmap(name))
        self.tabbar.setTabToolTip(i, f"{name}({s['state_label']})")

    def server_pixmap(self, name: str):
        """サーバーフォルダの server-icon.png。無ければMCSMのアイコン。"""
        from pathlib import Path

        from PySide6.QtGui import QPixmap

        d = (self.servers.get(name) or {}).get("dir")
        p = Path(d) / "server-icon.png" if d else None
        try:
            key = (str(p), p.stat().st_mtime_ns) if p else None
        except OSError:
            key = None
        hit = self._pix_cache.get(name)
        if hit and hit[0] == key:
            return hit[1]  # 同じ画像なら読み直さない(2秒ごとに呼ばれる)
        pm = QPixmap(str(p)) if key else QPixmap()
        if pm.isNull():
            pm = QPixmap(str(theme.ASSETS / "icon.png"))
        pm = pm.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._pix_cache[name] = (key, pm)
        return pm

    def _dot_icon(self, color: str):
        from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

        pm = QPixmap(12, 12)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(2, 2, 8, 8)
        p.end()
        return QIcon(pm)

    def _close_tab(self, i: int) -> None:
        self.tabbar.removeTab(i)  # タブを閉じるだけ。サーバーは止めない
        if self.tabbar.count() == 0:
            self.detail_page.show_server(None)

    def _tab_changed(self, i: int) -> None:
        name = self.tabbar.tabData(i) if i >= 0 else None
        prev = self.detail_page.name
        if prev and name != prev and prev in self.servers and not getattr(self, "_tab_guard", False):
            if not self.detail_page.confirm_leave():
                j = self._tab_index(prev)
                self._tab_guard = True
                self.tabbar.setCurrentIndex(j)
                self._tab_guard = False
                return
        self.detail_page.show_server(name)
        if name:
            self._ensure_console(name)
            if self.stack.currentIndex() != PAGE_DETAIL:
                self.go_page(PAGE_DETAIL)

    # ================= 通信 =================
    def call(self, method: str, path: str, body=None, on=None, on_err=None) -> None:
        t = next(self._tok)
        self._pending[t] = (on, on_err)
        self.client.request(t, method, path, body)

    def _on_result(self, token, data, err) -> None:
        on, on_err = self._pending.pop(token, (None, None))
        if err is not None:
            (on_err or self._show_error)(err)
        elif on:
            on(data)

    def _show_error(self, err: Exception) -> None:
        if isinstance(err, ApiError) and err.code == "start_refused":
            lines = [p["message"] for p in err.data.get("problems", []) if p.get("fatal", True)]
            QMessageBox.warning(self, "起動できません", "\n".join(lines) or err.message)
        elif isinstance(err, CoreUnavailable):
            self.toast("コアに接続できません。再接続しています…", 4000)
        else:
            QMessageBox.warning(self, "エラー", getattr(err, "message", str(err)))

    def logs_for(self, name: str) -> deque[tuple[str, str]]:
        return self._logs.setdefault(name, deque(maxlen=CONSOLE_MAX_LINES))

    def _ensure_console(self, name: str) -> None:
        """初めて開くサーバーは、コアから過去のログを取ってくる。"""
        if name in self._loaded_console:
            return
        self._loaded_console.add(name)

        def got(d: dict) -> None:
            buf = self.logs_for(name)
            pending = list(buf)
            buf.clear()
            for t in d["lines"]:
                buf.append((t, parse_line(t).level.value))
            if d.get("from_file") and d.get("stopped_at"):
                self.prev_log_time[name] = d["stopped_at"]
            buf.extend(pending)
            if self.detail_page.name == name:
                self.detail_page.show_server(name)

        self.call("GET", f"/servers/{name}/console?lines=5000", on=got)

    def _got_servers(self, items: list[dict]) -> None:
        self.servers = {s["name"]: s for s in items}
        self._list_dirty = False  # 下で作り直す
        for i in reversed(range(self.tabbar.count())):  # 消えたサーバーのタブを閉じる
            if self.tabbar.tabData(i) not in self.servers:
                self.tabbar.removeTab(i)
        for n in self.servers:
            self._update_tab(n)
        self.list_page.refresh()
        if not self._first_open_done:
            # 起動直後の1回だけ: ダッシュボードに何か出るよう、最初のサーバーを開いておく
            self._first_open_done = True
            if self.servers and self.tabbar.count() == 0:
                self.open_server(next(iter(self.servers)))
        self.detail_page.show_server(self.current_server())
        self._update_tray()

    _LIST_KEYS = ("name", "dir", "missing", "state", "port", "description", "has_icon", "xmx_mb", "last_exit_code")

    def _list_key(self, s: dict | None) -> tuple:
        return tuple((s or {}).get(k) for k in self._LIST_KEYS)

    def _got_servers_if_changed(self, items: list[dict]) -> None:
        if [self._list_key(s) for s in items] != [self._list_key(s) for s in self.servers.values()]:
            self._got_servers(items)
            return
        for s in items:  # 並びや状態は同じ: メモリの数字だけ書き換える
            old = self.servers.get(s["name"])
            self.servers[s["name"]] = s
            if old is not None and old.get("mem_mb") != s.get("mem_mb"):
                self.list_page.update_mem(s)

    def _got_one(self, s: dict) -> None:
        old = self.servers.get(s["name"])
        self.servers[s["name"]] = s
        self._update_tab(s["name"])
        self._update_tray()
        if self._list_key(old) != self._list_key(s):
            if self.stack.currentIndex() == PAGE_LIST:
                self.list_page.refresh()
            else:
                self._list_dirty = True
        elif old is not None and old.get("mem_mb") != s.get("mem_mb"):
            self.list_page.update_mem(s)
        if self.detail_page.name == s["name"]:
            self.detail_page.refresh()

    def _on_event(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "hello":
            self._got_servers(ev["servers"])
            self.call("GET", "/ai/config", on=self._got_ai_config, on_err=lambda _e: None)
            self.call("GET", "/web/config", on=self.got_web_config, on_err=lambda _e: None)
            self.call("GET", "/discord", on=self.got_discord_config, on_err=lambda _e: None)
            QTimer.singleShot(8000, self.check_app_update)  # 起動してしばらくしてから(起動を遅くしない)
            self._upd_timer = QTimer(self)
            self._upd_timer.setInterval(6 * 3600 * 1000)
            self._upd_timer.timeout.connect(self.check_app_update)
            self._upd_timer.start()
            self.call("GET", "/java/config", on=self.set_java_auto, on_err=lambda _e: None)
        elif t == "update":
            if ev.get("state") == "available":
                self.notify("アップデート", f"{ev.get('server')}: 新しいバージョン {ev.get('latest')} があります")
            elif ev.get("state") == "failed":
                self.notify("アップデート", f"{ev.get('server')} をアップデートできませんでした: {ev.get('message', '')}")
            if ev.get("server") == self.detail_page.name:
                self.detail_page.load_update()
        elif t == "web_pending":
            QTimer.singleShot(0, lambda e=ev: self._web_pending(e["pending"]))
        elif t == "ai_confirm":
            self.notify("AIの操作の確認", f"{ev.get('client') or 'AI'}: {ev.get('title', '')}")
            QTimer.singleShot(0, lambda e=ev: self._ai_confirm(e))
        elif t == "schedules":
            dp = self.detail_page
            if ev.get("server") == dp.name:
                dp.schedule_tab.reload()
                dp.backups_tab.reload()  # 自動バックアップで増えた・片付けた分
        elif t == "ports":
            st = self.detail_page.settings_tab
            if ev.get("server") == st.name and st.data:
                st._fill_ports()
        elif t == "ai_activity":
            self.remote_page.add_entry(ev["entry"])
        elif t == "servers":
            self.call("GET", "/servers", on=self._got_servers)
        elif t == "state":
            name = ev["server"]
            self.call("GET", f"/servers/{name}", on=self._got_one)
            if name == self.detail_page.name:
                if ev["new"] == "CRASHED":
                    code = ev.get("info", {}).get("exit_code")
                    self.detail_page.set_notice(
                        f"サーバーが予期せず終了しました(終了コード {code})。コンソールの最後のログを確認してください。"
                    )
                elif ev["new"] in ("STARTING", "STOPPED"):
                    self.detail_page.set_notice("")
            if ev["new"] == "CRASHED":
                self.notify(name, "サーバーが予期せず終了しました")
        elif t == "job":
            job = ev["job"]
            for fn in list(self._job_watchers.get(job["id"], [])):
                fn(job)
            if job.get("kind", "create") != "create":
                # 進捗画面を閉じていた場合だけ、結果を知らせる
                if job["id"] not in self._job_watchers and job["state"] in ("done", "error"):
                    head = f"{job['name']}: " + (
                        job.get("stage", "") if job["state"] == "done" else "失敗しました " + job.get("message", "")
                    )
                    self.toast(head, 7000)
                return
            if self.wizard is not None:
                self.wizard.on_job(job)
            if job["state"] == "done":
                self.toast(f"「{job['name']}」を作成しました", 6000)
            elif job["state"] == "error" and self.wizard is None:
                self.toast(f"「{job['name']}」の作成に失敗しました: {job.get('message', '')}", 8000)
        elif t == "players":
            name = ev["server"]
            if name in self.servers:
                self.servers[name]["online"] = ev["online"]
            if name == self.detail_page.name:
                self.detail_page.players_tab.set_online(ev["online"])
                self.detail_page.refresh_stats()
        elif t == "log":
            self._log_buf.setdefault(ev["server"], []).append((ev["text"], ev["level"]))
        elif t == "warn":
            if ev.get("code") in ("auto_restart_gave_up", "auto_restart_failed"):
                self.notify(ev["server"], ev["message"])
            if ev["server"] == self.detail_page.name:
                self.detail_page.set_notice(ev["message"])
            else:
                self.toast(f"{ev['server']}: {ev['message']}", 6000)

    def _flush_logs(self) -> None:
        if not self._log_buf:
            return
        bufs, self._log_buf = self._log_buf, {}
        for name, batch in bufs.items():
            self.logs_for(name).extend(batch)
            if name == self.detail_page.name:
                if self.stack.currentIndex() == PAGE_DETAIL:
                    self.detail_page.append_logs(batch)
                else:
                    self._console_stale = True  # 戻ったときに描き直す

    def _poll_stats(self) -> None:
        if not self.isVisible() or self.isMinimized():
            return  # トレイにしまっている・最小化している間は取りに行かない(状態の変化はお知らせで届く)
        page = self.stack.currentIndex()
        if page == PAGE_LIST:
            # 一覧の /servers に CPU・メモリも入っているので1回で足りる。フォルダを消した・アイコンを変えたなども反映する
            self.call("GET", "/servers", on=self._got_servers_if_changed, on_err=lambda _e: None)
        elif page == PAGE_DETAIL:
            self.call("GET", "/system", on=self._got_system, on_err=lambda _e: None)
            self._poll_n += 1
            if self._poll_n % 5 == 0:  # ほかのサーバーの状態も、お知らせを取りこぼしたとき用に10秒ごとに確かめる
                self.call("GET", "/servers", on=self._got_servers_if_changed, on_err=lambda _e: None)
            name = self.detail_page.name
            if name and (self.servers.get(name) or {}).get("state") in RUNNING_LIKE:
                self.call("GET", f"/servers/{name}", on=self._got_one, on_err=lambda _e: None)
            elif name:
                self.detail_page.refresh_stats()

    def _got_system(self, d: dict) -> None:
        self.system = d
        if self.detail_page.name:
            self.detail_page.refresh_stats()

    # ================= 操作 =================
    def action(self, name: str | None, key: str) -> None:
        if not name:
            return

        def done(d: dict) -> None:
            warns = [w["message"] for w in d.get("warnings", [])]
            if warns:
                self.detail_page.set_notice(" / ".join(warns))

        def err(e) -> None:
            probs = getattr(e, "data", {}).get("problems", []) if isinstance(e, ApiError) else []
            if key in ("start", "restart") and any(p.get("code") == "no_java" for p in probs):
                self._no_java(name)
            else:
                self._show_error(e)

        self.call("POST", f"/servers/{name}/{key}", on=done, on_err=err)

    def set_java_auto(self, cfg: dict) -> None:
        self.java_auto = bool(cfg.get("auto_download"))
        st = self.detail_page.settings_tab
        if st.data:
            st.l_java_dl.setVisible(not self.java_auto)

    def _no_java(self, name: str) -> None:
        """起動しようとしたら Java がない: ダウンロードして起動するか、自分で選ぶか。"""
        box = QMessageBox(self)
        box.setWindowTitle("Java がありません")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"「{name}」を起動できません")
        box.setInformativeText(
            "このサーバーに合う Java が見つかりませんでした。\n"
            "Adoptium(Eclipse Temurin・無料)からダウンロードして、そのまま起動しますか?\n"
            "(PCに入っている Java には触れません)"
        )
        dl = box.addButton("ダウンロードして起動", QMessageBox.ButtonRole.AcceptRole)
        pick = box.addButton("Java を選ぶ…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(dl)
        box.exec()
        if box.clickedButton() is dl:
            self.call(
                "POST",
                f"/servers/{name}/fix-java",
                {"start": True},
                on=lambda _d: self.toast(f"{name}: Java をダウンロードしています…", 5000),
            )
        elif box.clickedButton() is pick:
            self.open_server(name)
            dp = self.detail_page
            dp.tabs.setCurrentWidget(dp.settings_tab)
            dp.settings_tab._group.button(2).click()  # 起動

    def kill(self, name: str | None) -> None:
        if not name:
            return
        r = QMessageBox.warning(
            self,
            "強制終了の確認",
            f"「{name}」を強制終了します。\nワールドが壊れる可能性があります。本当によろしいですか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.call(
                "POST", f"/servers/{name}/kill", {"confirm": True}, on=lambda _d: self.call("GET", f"/servers/{name}", on=self._got_one)
            )

    def send_command(self, name: str | None, text: str) -> None:
        if name:
            self.call("POST", f"/servers/{name}/command", {"text": text})

    def watch_job(self, job_id: str, fn) -> None:
        self._job_watchers.setdefault(job_id, []).append(fn)

    def unwatch_job(self, job_id: str, fn) -> None:
        lst = self._job_watchers.get(job_id, [])
        if fn in lst:
            lst.remove(fn)
        if not lst:
            self._job_watchers.pop(job_id, None)

    def open_create(self) -> None:
        from .create_wizard import CreateWizard

        if self.wizard is not None:
            self.wizard.raise_()
            self.wizard.activateWindow()
            return
        self.wizard = CreateWizard(self)
        self.wizard.finished.connect(self._wizard_closed)
        self.wizard.show()

    def _wizard_closed(self, result: int) -> None:
        w, self.wizard = self.wizard, None
        if w is not None and result == QDialog.DialogCode.Accepted and w.created_name:
            name = w.created_name

            def opened(s: dict) -> None:
                self._got_one(s)
                self.open_server(name)

            self.call("GET", f"/servers/{name}", on=opened, on_err=lambda _e: None)
        if w is not None:
            w.deleteLater()

    def import_server(self) -> None:
        dlg = ImportServerDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        if not v["name"] or not v["dir"]:
            QMessageBox.information(self, "入力不足", "サーバー名とフォルダを入力してください。")
            return
        if not Path(v["dir"]).is_dir():
            QMessageBox.information(self, "フォルダがありません", "指定したフォルダが見つかりません。")
            return

        def done(d: dict) -> None:
            self._got_one(d["server"])
            warns = [w["message"] for w in d.get("warnings", [])]
            self.toast("取り込みました" + ("(" + " / ".join(warns) + ")" if warns else ""), 5000)
            self.open_server(d["server"]["name"])

        self.call("POST", "/servers", v, on=done)

    def delete_from_list(self, name: str) -> None:
        """サーバー一覧の「削除」。フォルダが無くなっていれば一覧から外すだけ。"""
        s = self.servers.get(name, {})
        if not s.get("missing"):
            self.delete_server(name)
            return
        r = QMessageBox.question(
            self,
            "一覧から外す",
            f"「{name}」のフォルダが見つかりません。\n{s.get('dir', '')}\n\n一覧から外しますか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.call("DELETE", f"/servers/{name}", on=lambda _d: self._forget(name))

    def remove_server(self, name: str | None) -> None:
        if not name:
            return
        r = QMessageBox.question(
            self,
            "登録を解除",
            f"「{name}」の登録を解除します。\nサーバーのフォルダやワールドは削除されません(一覧から外すだけです)。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r == QMessageBox.StandardButton.Yes:
            self.call("DELETE", f"/servers/{name}", on=lambda _d: self._forget(name))

    def server_renamed(self, old: str, new: str) -> None:
        """名前(とフォルダ名)が変わった。タブ・ログ・表示を新しい名前に付け替える。"""
        if old in self._logs:
            self._logs[new] = self._logs.pop(old)
        if old in self._loaded_console:
            self._loaded_console.discard(old)
            self._loaded_console.add(new)
        i = self._tab_index(old)
        if i >= 0:
            self.tabbar.setTabText(i, new)
            self.tabbar.setTabData(i, new)
        if old in self.servers:
            self.servers[new] = {**self.servers.pop(old), "name": new}
        if self.detail_page.name == old:
            self.detail_page.show_server(new)
        self.call("GET", "/servers", on=self._got_servers)

    def delete_server(self, name: str | None) -> None:
        if not name:
            return
        s = self.servers.get(name, {})
        r = QMessageBox.warning(
            self,
            "サーバーを削除",
            f"「{name}」をフォルダごと削除します。\n"
            f"フォルダ: {s.get('dir', '')}\n\n"
            "ワールドも含めて消えます。フォルダはごみ箱に移すので、間違えたときは元に戻せます。\n\n削除しますか?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if r != QMessageBox.StandardButton.Yes:
            return

        def done(d: dict) -> None:
            self._forget(name)
            self.toast("ごみ箱に移しました" if d.get("trashed") else "削除しました", 5000)

        def err(e: Exception) -> None:
            if getattr(e, "code", "") == "no_trash":
                r = QMessageBox.warning(
                    self,
                    "ごみ箱に移せません",
                    "この場所ではごみ箱が使えませんでした。\n完全に削除すると元に戻せません。完全に削除しますか?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if r == QMessageBox.StandardButton.Yes:
                    self.call("POST", f"/servers/{name}/delete", {"confirm_name": name, "permanent": True}, on=done)
                return
            self._show_error(e)

        self.call("POST", f"/servers/{name}/delete", {"confirm_name": name}, on=done, on_err=err)

    def _forget(self, name: str) -> None:
        i = self._tab_index(name)
        if i >= 0:
            self.tabbar.removeTab(i)
        self._logs.pop(name, None)
        self._loaded_console.discard(name)
        self.call("GET", "/servers", on=self._got_servers)
        if self.tabbar.count() == 0:
            self.go_page(PAGE_LIST)

    def open_folder(self, name: str | None) -> None:
        s = self.servers.get(name or "")
        if not s:
            self.toast("サーバーを開いてから使ってください")
            return
        path = s["dir"]
        if not Path(path).is_dir():
            self.toast("フォルダが見つかりません")
            return
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    def _running(self) -> bool:
        return any(s["state"] in ("STARTING", "RUNNING", "STOPPING") for s in self.servers.values())

    def shutdown_core(self, title: str = "コアを終了") -> None:
        """コアごと終了する。稼働中のサーバーがあれば、止めてよいか聞く。"""
        stop = False
        if self._running():
            box = QMessageBox(self)
            box.setWindowTitle(title)
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("稼働中のサーバーがあります。サーバーを停止して終了しますか？")
            b_stop = box.addButton("サーバーを停止して終了", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not b_stop:
                return
            stop = True

        def done(_d=None) -> None:
            self._really_quit = True
            self._cleanup()
            if self.tray:
                self.tray.hide()
            self.close()
            QApplication.quit()

        # コアに届かなくても画面は閉じる(コアがもう止まっているときなど)
        self.call("POST", "/core/shutdown", {"stop_servers": stop}, on=done, on_err=lambda _e: done())

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not getattr(self, "_native_icon_done", False):
            self._native_icon_done = True
            theme.set_native_icon(self)  # タスクバーにMCSMのアイコンを出す

    def closeEvent(self, e) -> None:
        if self._really_quit:
            super().closeEvent(e)
            return
        if self.tray and self.tray_enabled():
            # 「×」はトレイにしまうだけ(コアもサーバーも動き続ける)
            e.ignore()
            self.hide()
            st = QSettings("MCSM", "MCSM")
            if not st.value("ui/tray_hint_shown", False, type=bool):
                st.setValue("ui/tray_hint_shown", True)
                hint = "トレイにしまいました。アイコンから開けます(サーバーは動き続けます)。"
                self.tray.showMessage("MCSM", hint, theme.app_icon(), 6000)
            return
        # トレイを使わないときは、閉じたら操作できなくなるので、コアもサーバーもすべて閉じる
        e.ignore()
        if not self.detail_page.confirm_leave():
            return
        self.shutdown_core("MCSMを終了")
