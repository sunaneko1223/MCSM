"""画面の部品(カード・状態の札・コンソール・取り込みダイアログ)。"""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QObject, QRectF, QSettings, QSize, Qt, QTranslator, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QTextCharFormat, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme

HISTORY_MAX = 200
CONSOLE_MAX_LINES = 5000
STATE_LABELS = {
    "STOPPED": "停止中",
    "STARTING": "起動中",
    "RUNNING": "稼働中",
    "STOPPING": "停止処理中",
    "CRASHED": "異常終了",
    "ORPHAN": "管理外で稼働中",
}


def card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(8)
    return f, lay


def label(text: str = "", obj: str | None = None) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    return lb


def wrap_label(text: str = "", obj: str | None = None, color: str | None = None) -> QLabel:
    """折り返して表示するラベル。"""
    lb = QLabel(text)
    lb.setWordWrap(True)
    if obj:
        lb.setObjectName(obj)
    if color:
        lb.setStyleSheet(f"color:{color}")
    return lb


class Fold(QFrame):
    """見出しを押すと開け閉めできる枠。開いているかは覚えておく(fold/<key>)。"""

    opened = Signal(bool)

    def __init__(self, title: str, key: str, default_open: bool = False, right: QWidget | None = None) -> None:
        super().__init__()
        self.setObjectName("Fold")
        self._key = f"fold/{key}"
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 10, 16, 10)
        v.setSpacing(8)
        head = QHBoxLayout()
        self._btn = QToolButton()
        self._btn.setObjectName("FoldHead")
        self._btn.setText(title)
        self._btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn.clicked.connect(lambda: self.set_open(not self.is_open()))
        head.addWidget(self._btn)
        head.addStretch(1)
        if right is not None:
            head.addWidget(right)
        v.addLayout(head)
        self._wrap = QWidget()
        self.body = QVBoxLayout(self._wrap)
        self.body.setContentsMargins(0, 4, 0, 4)
        self.body.setSpacing(8)
        v.addWidget(self._wrap)
        on = QSettings("MCSM", "MCSM").value(self._key, default_open)
        self._show(on in (True, "true", "1", 1))

    def title(self) -> str:
        return self._btn.text()

    def set_title(self, title: str) -> None:
        self._btn.setText(title)

    def is_open(self) -> bool:
        return not self._wrap.isHidden()

    def _show(self, on: bool) -> None:
        self._wrap.setVisible(on)
        self._btn.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)

    def set_open(self, on: bool) -> None:
        if on == self.is_open():
            return
        self._show(on)
        QSettings("MCSM", "MCSM").setValue(self._key, on)
        self.opened.emit(on)


class StatePill(QLabel):
    def set_state(self, state: str) -> None:
        self.setText(STATE_LABELS.get(state, state))
        self.setStyleSheet(theme.pill_style(state))


class Switch(QAbstractButton):
    """オン/オフのスイッチ(丸いつまみが左右に動く)。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(44, 24)

    def sizeHint(self):
        return QSize(44, 24)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        track = QColor(theme.ACCENT if on else theme.BORDER)
        if not self.isEnabled():
            track.setAlpha(110)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(1, 1, 42, 22), 11, 11)  # 端が切れないよう1px内側に描く
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(24 if on else 4, 4, 16, 16))


class StatCell(QWidget):
    """ダッシュボードの1行に並べる小さな数値(設計書 19-2)。StatCard と同じ使い方。"""

    def __init__(self, title: str) -> None:
        super().__init__()
        h = QVBoxLayout(self)
        h.setContentsMargins(18, 0, 14, 0)
        h.setSpacing(6)
        t = label(title, "Muted")
        self.value = label("—", None)
        self.value.setStyleSheet("font-size:18pt; font-weight:bold; background:transparent")
        self.sub = label("", "Muted")
        h.addWidget(t)
        h.addWidget(self.value)
        h.addWidget(self.sub)

    def set(self, value: str, sub: str = "") -> None:
        self.value.setText(value)
        self.sub.setText(sub)


class StatCard(QFrame):
    """「CPU 12%」のような数字のカード。"""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(2)
        lay.addWidget(label(title, "Muted"))
        self.value = label("—", "Big")
        self.sub = label("", "Muted")
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set(self, value: str, sub: str = "") -> None:
        self.value.setText(value)
        self.sub.setText(sub)


class CommandEdit(QLineEdit):
    """Enterで送信、↑↓で履歴(200件)。"""

    def __init__(self) -> None:
        super().__init__()
        self.history: deque[str] = deque(maxlen=HISTORY_MAX)
        self._pos = 0

    def remember(self, text: str) -> None:
        if text and (not self.history or self.history[-1] != text):
            self.history.append(text)
        self._pos = len(self.history)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() == Qt.Key.Key_Up and self.history:
            self._pos = max(0, self._pos - 1)
            self.setText(self.history[self._pos])
        elif e.key() == Qt.Key.Key_Down and self.history:
            self._pos = min(len(self.history), self._pos + 1)
            self.setText(self.history[self._pos] if self._pos < len(self.history) else "")
        else:
            super().keyPressEvent(e)


class ConsoleView(QWidget):
    """検索・レベル絞り込み・ログ表示・コマンド入力。ログ本体は持ち主(MainWindow)が渡す。"""

    send = Signal(str)

    FILTERS = (("ALL", "すべて"), ("INFO", "情報"), ("WARN", "警告"), ("ERROR", "エラー"))

    def __init__(self) -> None:
        super().__init__()
        self._lines: deque[tuple[str, str]] = deque(maxlen=CONSOLE_MAX_LINES)
        self._level = "ALL"
        self._query = ""
        self._auto = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(10)

        bar = QHBoxLayout()
        self._bar = bar
        self.search = QLineEdit()
        self.search.setPlaceholderText("ログを検索")
        self.search.addAction(theme.icon("search", size=32), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._on_query)
        bar.addWidget(self.search, 1)
        # [検索欄][表示タイプ][操作](設計書 19-2)
        self.level_box = QComboBox()
        for key, text in self.FILTERS:
            self.level_box.addItem(f"表示: {text}", key)
        self.level_box.setToolTip("表示するログの種類")
        self.level_box.currentIndexChanged.connect(lambda _i: self._on_level(self.level_box.currentData()))
        bar.addWidget(self.level_box)
        self.ops = QToolButton()
        self.ops.setText("操作 ▾")
        self.ops.setAccessibleName("操作")
        self.ops.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ops.setStyleSheet("QToolButton{padding:7px 14px} QToolButton::menu-indicator{image:none}")
        m = QMenu(self.ops)
        m.addAction("コピー(表示中のログ)", self.copy_shown)
        m.addAction("クリア(表示を消す)", self.clear_view)
        self.ops.setMenu(m)
        bar.addWidget(self.ops)
        lay.addLayout(bar)

        self.prev_banner = label("", "Muted")
        self.prev_banner.setStyleSheet(
            f"background:rgba(96,165,250,0.12); border:1px solid {theme.MCSM_COLOR}; border-left:4px solid {theme.MCSM_COLOR};"
            f" border-radius:8px; padding:8px 12px; color:{theme.MCSM_COLOR}; font-weight:bold"
        )
        self.prev_banner.hide()
        lay.addWidget(self.prev_banner)

        self.view = QPlainTextEdit()
        self.view.setObjectName("Console")
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(CONSOLE_MAX_LINES)
        self.view.verticalScrollBar().valueChanged.connect(self._on_scroll)
        lay.addWidget(self.view, 1)
        # 下: □オートスクロール の行と [入力欄][送信] の行
        self.autoscroll = QCheckBox("オートスクロール")
        self.autoscroll.setChecked(True)
        self.autoscroll.setToolTip("オフにすると、新しいログが来ても画面が動きません")
        self.autoscroll.toggled.connect(lambda on: on and self.go_latest())
        auto_row = QHBoxLayout()  # 送信ボタンの真上(右寄せ)
        auto_row.addStretch(1)
        auto_row.addWidget(self.autoscroll)
        lay.addLayout(auto_row)
        row = QHBoxLayout()
        self.cmd = CommandEdit()
        self.cmd.setPlaceholderText("コマンドを入力(Enterで送信・↑↓で履歴)  例: say こんにちは")
        self.cmd.returnPressed.connect(self._send)
        self.send_btn = QPushButton("送信")
        self.send_btn.setObjectName("Primary")
        self.send_btn.clicked.connect(self._send)
        row.addWidget(self.cmd, 1)
        row.addWidget(self.send_btn)
        lay.addLayout(row)

    def add_tool(self, w: QWidget) -> None:
        """検索欄の並び(右端)に部品を足す。"""
        self._bar.addWidget(w)

    def set_previous(self, text: str) -> None:
        """停止中に「前回の起動のログです」を出す。空なら隠す。"""
        self.prev_banner.setText(text)  # 青い帯は出さない(19-2 の修正)。文字だけ持っておく
        self.prev_banner.setVisible(False)

    # ---- 入力 ----
    def set_input_enabled(self, on: bool) -> None:
        self.cmd.setEnabled(on)
        self.send_btn.setEnabled(on)
        self.cmd.setPlaceholderText(
            "コマンドを入力(Enterで送信・↑↓で履歴)  例: say こんにちは" if on else "稼働中のときだけコマンドを送れます"
        )

    def _send(self) -> None:
        text = self.cmd.text()
        if not text.strip() or not self.cmd.isEnabled():
            return
        self.cmd.remember(text)
        self.cmd.clear()
        self.send.emit(text)

    # ---- 表示 ----
    def set_lines(self, lines: deque[tuple[str, str]]) -> None:
        """表示するサーバーを切り替えたとき。持ち主のバッファをそのまま参照する。"""
        self._lines = lines
        self._render()

    def append(self, batch: list[tuple[str, str]]) -> None:
        for text, level in batch:
            if self._match(text, level):
                self._insert(text, level)
        if self._auto and self.autoscroll.isChecked():
            self.go_latest()

    def _match(self, text: str, level: str) -> bool:
        if self._level != "ALL":
            if self._level == "ERROR":
                if level not in ("ERROR", "FATAL"):
                    return False
            elif level != self._level:
                return False
        return not self._query or self._query in text.lower()

    def _insert(self, text: str, level: str) -> None:
        fmt = QTextCharFormat()
        if level in theme.LEVEL_COLORS:
            fmt.setForeground(QColor(theme.LEVEL_COLORS[level]))
        cur = self.view.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        cur.insertText(text + "\n", fmt)

    def _render(self) -> None:
        self.view.clear()
        for text, level in self._lines:
            if self._match(text, level):
                self._insert(text, level)
        if self.autoscroll.isChecked():
            self.go_latest()

    def _on_level(self, level: str) -> None:
        self._level = level
        self._render()

    def _on_query(self, q: str) -> None:
        self._query = q.strip().lower()
        self._render()

    def _on_scroll(self, value: int) -> None:
        sb = self.view.verticalScrollBar()
        at_end = value >= sb.maximum() - 2
        self._auto = at_end  # 上の方を読んでいる間は流さない。一番下に戻すと再開

    def copy_shown(self) -> None:
        QApplication.clipboard().setText(self.view.toPlainText())

    def clear_view(self) -> None:
        """表示を消す(ログのファイルやサーバーには何もしない)。"""
        self._lines.clear()
        self.view.clear()

    def go_latest(self) -> None:
        self._auto = True
        sb = self.view.verticalScrollBar()
        sb.setValue(sb.maximum())


_NO_WHEEL_TYPES = (QComboBox, QAbstractSpinBox)


class _NoWheel(QObject):
    """選択肢・数字の欄はホイールで値を変えない。ホイールはスクロールに回す(設計書 18-1)。"""

    def eventFilter(self, obj, ev) -> bool:
        # すべての出来事がここを通るので、いちばん軽い比べ方で先にふるい落とす
        # ev.type() は呼ぶたびに Python の列挙型を作って遅いので、型で見る
        if not isinstance(ev, QWheelEvent) or not isinstance(obj, _NO_WHEEL_TYPES):
            return False
        p = obj.parentWidget()
        while p is not None and not isinstance(p, QAbstractScrollArea):
            p = p.parentWidget()
        if p is not None:
            QApplication.sendEvent(p.verticalScrollBar(), ev)
        return True  # 値は変えない


_JP_BUTTONS = {
    "&Yes": "はい",
    "&No": "いいえ",
    "OK": "OK",
    "Cancel": "キャンセル",
    "Save": "保存",
    "Discard": "保存しない",
    "Close": "閉じる",
    "Abort": "中止",
    "Retry": "再試行",
    "Ignore": "無視",
}


class _JpButtons(QTranslator):
    """確認の窓(QMessageBox)のボタンを日本語にする。

    以前はアプリ全体の event filter で窓が出るたびに書き換えていたが、それだと
    すべての出来事(描画・マウスの動き)が Python を通って重くなるので、翻訳の仕組みで渡す。
    """

    def translate(self, context, source, disambiguation=None, n=-1):
        if context == "QPlatformTheme":
            return _JP_BUTTONS.get(source)
        return None

    def isEmpty(self) -> bool:
        return False


def install_jp_buttons(app) -> None:
    if getattr(app, "_mcsm_jp_buttons", None) is None:
        t = _JpButtons(app)
        app.installTranslator(t)
        app._mcsm_jp_buttons = t  # 消されないように持っておく


def install_no_wheel(app: QApplication) -> None:
    """アプリ全体に1回だけ入れる。"""
    if getattr(app, "_mcsm_no_wheel", None) is None:
        f = _NoWheel(app)
        app.installEventFilter(f)
        app._mcsm_no_wheel = f


def gb(mb: float) -> str:
    """1228 → "1.2"、4096 → "4"(GB単位の数字だけ)。"""
    return f"{mb / 1024:.1f}".rstrip("0").rstrip(".")


def mem_pair(used_mb: float, total_mb: float | None) -> str:
    """「1.2 / 4 GB」。1GB未満は「350 MB / 4 GB」(小さい値が 0 に見えないように)。"""
    if not total_mb:
        return f"{gb(used_mb)} GB" if used_mb >= 1024 else f"{used_mb:.0f} MB"
    if used_mb < 1024:
        return f"{used_mb:.0f} MB / {gb(total_mb)} GB"
    return f"{gb(used_mb)} / {gb(total_mb)} GB"


class ResourcePanel(QFrame):
    """コンソールの右側のリソース欄(設計書 16-1)。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        self.setMinimumWidth(200)
        self.setMaximumWidth(360)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(6)
        v.addWidget(label("このサーバー", "H2"))
        self.s_cpu, self.s_cpu_bar = self._row(v, "CPU")
        self.s_mem, self.s_mem_bar = self._row(v, "RAM")
        v.addSpacing(8)
        v.addWidget(label("PC全体", "H2"))
        self.p_cpu, self.p_cpu_bar = self._row(v, "CPU")
        self.p_mem, self.p_mem_bar = self._row(v, "RAM")
        v.addSpacing(8)
        self.on_title = label("オンライン", "H2")
        v.addWidget(self.on_title)
        self.on_list = label("—", "Muted")
        self.on_list.setWordWrap(True)
        self.on_list.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        v.addWidget(self.on_list)
        v.addStretch(1)

    @staticmethod
    def _row(v: QVBoxLayout, name: str) -> tuple[QLabel, QProgressBar]:
        h = QHBoxLayout()
        h.addWidget(label(name, "Muted"))
        h.addStretch(1)
        val = label("—", None)
        val.setStyleSheet("font-weight:bold; background:transparent")
        h.addWidget(val)
        v.addLayout(h)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        bar.setStyleSheet(
            f"QProgressBar{{background:{theme.BG}; border:none; border-radius:3px}}"
            f"QProgressBar::chunk{{background:{theme.ACCENT}; border-radius:3px}}"
        )
        v.addWidget(bar)
        return val, bar

    def update_values(self, s: dict | None, system: dict | None) -> None:
        running = bool(s) and s.get("state") in ("STARTING", "RUNNING", "STOPPING", "ORPHAN")
        cpu, mem, xmx = (s or {}).get("cpu"), (s or {}).get("mem_mb"), (s or {}).get("xmx_mb")
        if running and cpu is not None:
            self.s_cpu.setText(f"{cpu:.0f}%")
            self.s_cpu_bar.setValue(min(100, int(cpu)))
        else:
            self.s_cpu.setText("—")
            self.s_cpu_bar.setValue(0)
        if running and mem is not None:
            self.s_mem.setText(mem_pair(mem, xmx))
            self.s_mem_bar.setValue(min(100, int(100 * mem / xmx)) if xmx else 0)  # Javaはヒープ以外も使うので100%で止める
        else:
            self.s_mem.setText("—")
            self.s_mem_bar.setValue(0)
        if system:
            self.p_cpu.setText(f"{system['cpu']:.0f}%")
            self.p_cpu_bar.setValue(min(100, int(system["cpu"])))
            self.p_mem.setText(mem_pair(system["mem_used_mb"], system["mem_total_mb"]))
            self.p_mem_bar.setValue(min(100, int(100 * system["mem_used_mb"] / max(1, system["mem_total_mb"]))))
        online = (s or {}).get("online") or []
        self.on_title.setText(f"オンライン({len(online)}人)" if running else "オンライン")
        self.on_list.setText("\n".join(online) if online else ("いません" if running else "—"))


class ImportServerDialog(QDialog):
    """既存のサーバーフォルダを取り込む(登録する)。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("既存のサーバーを取り込む")
        self.setMinimumWidth(520)
        form = QFormLayout(self)
        form.setSpacing(10)
        self.name = QLineEdit()
        self.dir = QLineEdit()
        browse = QPushButton("選択…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.dir, 1)
        row.addWidget(browse)
        self.java = QLineEdit("java")
        self.java.setToolTip("Javaの実行ファイル。PATHが通っていれば「java」のままでOK")
        self.xms = QSpinBox()
        self.xms.setRange(128, 1_048_576)
        self.xms.setValue(1024)
        self.xms.setSuffix(" MB")
        self.xmx = QSpinBox()
        self.xmx.setRange(128, 1_048_576)
        self.xmx.setValue(2048)
        self.xmx.setSuffix(" MB")
        form.addRow("サーバー名", self.name)
        form.addRow("サーバーのフォルダ", row)
        form.addRow("Javaのパス", self.java)
        form.addRow("最小メモリ", self.xms)
        form.addRow("最大メモリ", self.xmx)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("取り込む")
        ok.setObjectName("Primary")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "サーバーのフォルダを選択")
        if d:
            self.dir.setText(d)
            if not self.name.text().strip():
                from pathlib import Path

                self.name.setText(Path(d).name)

    def values(self) -> dict:
        return {
            "name": self.name.text().strip(),
            "dir": self.dir.text().strip(),
            "java_path": self.java.text().strip() or "java",
            "xms_mb": self.xms.value(),
            "xmx_mb": self.xmx.value(),
        }


class _ServerTab(QFrame):
    clicked = Signal()
    close_clicked = Signal()

    def __init__(self, text: str) -> None:
        super().__init__()
        self.setObjectName("ServerTab")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 6, 6, 6)
        h.setSpacing(8)
        self.icon = QLabel()
        self.icon.setFixedSize(32, 32)
        self.icon.setScaledContents(True)
        self.name = QLabel(text)
        self.name.setObjectName("ServerTabName")
        self.dot = QLabel()
        self.dot.setFixedSize(12, 12)
        self.close_btn = QToolButton()
        self.close_btn.setObjectName("TabClose")
        self.close_btn.setText("×")
        self.close_btn.setToolTip("タブを閉じる(サーバーは止まりません)")
        self.close_btn.setAccessibleName(f"{text} のタブを閉じる")
        self.close_btn.clicked.connect(self.close_clicked)
        for wdg in (self.icon, self.name, self.dot, self.close_btn):
            h.addWidget(wdg)
        self.data = None

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        elif e.button() == Qt.MouseButton.MiddleButton:
            self.close_clicked.emit()

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)


class ServerTabs(QWidget):
    """サーバーのタブ(アイコン + 名前 + 状態の点 + ×)。QTabBar と同じ使い方ができる。"""

    currentChanged = Signal(int)
    tabCloseRequested = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._tabs: list[_ServerTab] = []
        self._cur = -1
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        self._lay.addStretch(1)

    def count(self) -> int:
        return len(self._tabs)

    def currentIndex(self) -> int:
        return self._cur

    def addTab(self, text: str) -> int:
        t = _ServerTab(text)
        t.clicked.connect(lambda t=t: self.setCurrentIndex(self._tabs.index(t)))
        t.close_clicked.connect(lambda t=t: self.tabCloseRequested.emit(self._tabs.index(t)))
        self._lay.insertWidget(len(self._tabs), t)
        t.show()  # 親が表示済みでも確実に出す
        self._tabs.append(t)
        t.set_selected(False)
        return len(self._tabs) - 1

    def setCurrentIndex(self, i: int) -> None:
        if not (-1 <= i < len(self._tabs)) or i == self._cur:
            return
        self._cur = i
        for j, t in enumerate(self._tabs):
            t.set_selected(j == i)
        self.currentChanged.emit(i)

    def removeTab(self, i: int) -> None:
        if not (0 <= i < len(self._tabs)):
            return
        t = self._tabs.pop(i)
        t.setParent(None)
        t.deleteLater()
        if not self._tabs:
            self._cur = -1
            self.currentChanged.emit(-1)
        elif i < self._cur:
            self._cur -= 1
        elif i == self._cur:
            self._cur = -1
            self.setCurrentIndex(min(i, len(self._tabs) - 1))

    def tabData(self, i: int):
        return self._tabs[i].data if 0 <= i < len(self._tabs) else None

    def setTabData(self, i: int, d) -> None:
        self._tabs[i].data = d

    def tabText(self, i: int) -> str:
        return self._tabs[i].name.text()

    def setTabText(self, i: int, text: str) -> None:
        self._tabs[i].name.setText(text)

    def setTabToolTip(self, i: int, text: str) -> None:
        self._tabs[i].setToolTip(text)

    def setTabIcon(self, i: int, icon) -> None:
        """状態の点。"""
        self._tabs[i].dot.setPixmap(icon.pixmap(12, 12))

    def setTabPixmap(self, i: int, pm) -> None:
        """サーバーアイコン。"""
        self._tabs[i].icon.setPixmap(pm)
