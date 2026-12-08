"""設定タブ(設計書 14-3・14-5・19-2)。ゲーム / サーバー情報 / 起動 / ポート の4つ。"""

from __future__ import annotations

import base64
import datetime as _dt
from typing import TYPE_CHECKING

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QTimer, Signal
from PySide6.QtGui import QDoubleValidator, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.creator import folder_name_problem
from ..core.javafind import probe
from . import theme
from .widgets import Switch, card, label

if TYPE_CHECKING:
    from .main_window import MainWindow

PORT_KEYS: set[str] = set()  # server.properties の項目はすべて「ゲーム」に出す
# 「その他」でまとめて出す組(親がオンのときだけ子を使う)
CHILDREN: dict[str, list[str]] = {
    "enable-rcon": ["broadcast-rcon-to-ops", "broadcast-console-to-ops"],
    "resource-pack": ["require-resource-pack", "resource-pack-prompt", "resource-pack-sha1", "resource-pack-id"],
    "enable-jmx-monitoring": [],
}

# JVM引数のプリセット(表示名, 引数)。最後は「カスタム」
AIKAR = (
    "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200 -XX:+UnlockExperimentalVMOptions "
    "-XX:+DisableExplicitGC -XX:+AlwaysPreTouch -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 "
    "-XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 -XX:G1HeapWastePercent=5 -XX:G1MixedGCCountTarget=4 "
    "-XX:InitiatingHeapOccupancyPercent=15 -XX:G1MixedGCLiveThresholdPercent=90 -XX:G1RSetUpdatingPauseTimePercent=5 "
    "-XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem -XX:MaxTenuringThreshold=1 "
    "-Dusing.aikars.flags=https://mcflags.emc.gs -Daikars.new.flags=true"
)
AIKAR_BIG = (  # 12GB以上向け(Aikar の案内どおり一部の値を変える)
    AIKAR.replace("G1NewSizePercent=30", "G1NewSizePercent=40")
    .replace("G1MaxNewSizePercent=40", "G1MaxNewSizePercent=50")
    .replace("G1HeapRegionSize=8M", "G1HeapRegionSize=16M")
    .replace("G1ReservePercent=20", "G1ReservePercent=15")
    .replace("InitiatingHeapOccupancyPercent=15", "InitiatingHeapOccupancyPercent=20")
)
G1_LIGHT = "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200"
# 互換のため残す(なし / Aikar / G1GC)
JVM_PRESETS: list[tuple[str, str]] = [
    ("なし(おすすめ・分からなければこれ)", ""),
    ("Aikar's flags(Paper向け・定番)", AIKAR),
    ("G1GC(軽め)", G1_LIGHT),
]
# 今の引数に「足す」もの(表示名, 引数, 説明)
JVM_ADDONS: list[tuple[str, str, str]] = [
    ("文字化け対策(UTF-8)", "-Dfile.encoding=UTF-8", "コンソールやログの日本語が化けるときに"),
    ("IPv4を優先", "-Djava.net.preferIPv4Stack=true", "LANの人がつながらないときに試す"),
]


def _ver_tuple(v: str) -> tuple[int, ...]:
    out = []
    for part in str(v).split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out)


def jvm_presets_for(info: dict, xmx_mb: int) -> list[tuple[str, str, str, bool]]:
    """サーバーの種類・バージョン・メモリに合うプリセット。(表示名, 引数, 説明, おすすめか)。"""
    t = str(info.get("type") or "").lower()
    ver = _ver_tuple(info.get("version") or "0")
    java = int(info.get("java_major") or 0) or (21 if ver >= (1, 20, 5) else 17 if ver >= (1, 18) else 8)
    big = xmx_mb >= 12 * 1024
    plugin_or_mod = t not in ("", "vanilla")
    out: list[tuple[str, str, str, bool]] = [("なし", "", "Javaの初期設定のまま。分からなければこれ", not plugin_or_mod)]
    if big:
        out.append(("Aikar's flags(12GB以上向け)", AIKAR_BIG, "メモリを12GB以上にしているとき向け", plugin_or_mod))
        out.append(("Aikar's flags", AIKAR, "Paperなどでよく使われる定番", False))
    else:
        out.append(("Aikar's flags", AIKAR, "Paperなどでよく使われる定番。動きのカクつきを減らす", plugin_or_mod))
    out.append(("G1GC(軽め)", G1_LIGHT, "Aikar's より控えめな設定", False))
    if java >= 21:
        z = "-XX:+UseZGC -XX:+ZGenerational" if java < 23 else "-XX:+UseZGC"
        out.append(("ZGC", z, f"Java {java}向け。メモリが多い(16GB以上)ときに止まりにくい", False))
    return out


def _parent_of(key: str, keys: set[str]) -> str | None:
    """「その他」の中で、この項目をまとめる親(例: rcon.port → enable-rcon)。"""
    if "." in key:
        head = key.split(".", 1)[0]
        for cand in (f"enable-{head}", head):
            if cand in keys and cand != key:
                return cand
    for parent, kids in CHILDREN.items():
        if key in kids and parent in keys:
            return parent
    for cand in keys:  # 「親の名前-○○」(例: resource-pack-prompt → resource-pack)
        if cand != key and key.startswith(cand + "-"):
            return cand
    return None


class _FieldFrame(QFrame):
    """入力欄の見た目の枠(中に枠なしの入力と、右端の小さな部品を並べる)。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("FieldFrame")
        self.h = QHBoxLayout(self)
        self.h.setContentsMargins(0, 0, 4, 0)
        self.h.setSpacing(0)


class MemInput(_FieldFrame):
    """メモリの入力: [数字 ……… [MB/GB▾]]。中では MB で持つ。"""

    valueChanged = Signal(int)

    def __init__(self, minimum_mb: int) -> None:
        super().__init__()
        self._min = minimum_mb
        self.edit = QLineEdit()
        self.edit.setObjectName("Bare")
        self.edit.setValidator(QDoubleValidator(0, 1_048_576, 1))
        self.unit = QComboBox()
        self.unit.setObjectName("Bare")
        self.unit.addItems(["MB", "GB"])
        self.unit.setFixedWidth(76)
        self.h.addWidget(self.edit, 1)
        self.h.addWidget(self.unit)
        self.setFixedWidth(240)  # 端まで伸ばさない(単位がすぐ横に来るように)
        self._last_unit = "MB"
        self.unit.currentIndexChanged.connect(self._unit_changed)
        self.edit.textChanged.connect(lambda _t: self.valueChanged.emit(self.value()))

    def _num(self) -> float:
        try:
            return float(self.edit.text().replace(",", ""))
        except ValueError:
            return 0.0

    @staticmethod
    def _mb_for(unit: str, v: float) -> int:
        return round(v * 1024) if unit == "GB" else round(v)

    def _unit_changed(self, _i: int) -> None:
        mb = self._mb_for(self._last_unit, self._num())
        self._last_unit = self.unit.currentText()
        self.set_value(mb, keep_unit=True)

    def value(self) -> int:
        return max(self._min, self._mb_for(self.unit.currentText(), self._num()))

    def set_value(self, mb: int, keep_unit: bool = False) -> None:
        if not keep_unit:
            gb = mb >= 1024 and mb % 512 == 0
            self.unit.blockSignals(True)
            self.unit.setCurrentText("GB" if gb else "MB")
            self.unit.blockSignals(False)
            self._last_unit = self.unit.currentText()
        if self.unit.currentText() == "GB":
            v = mb / 1024
            self.edit.setText(f"{v:g}")
        else:
            self.edit.setText(str(int(mb)))

    def setValue(self, mb: int) -> None:
        self.set_value(mb)


class ArgsInput(QWidget):
    """JVM引数の入力: [引数 ……………] [プリセット ▾]。▾ を押したときだけ、合うプリセットが開く。"""

    def __init__(self, presets) -> None:
        super().__init__()
        self._presets = presets  # () -> list[(表示名, 引数, 説明, おすすめ)]
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.btn = QToolButton()
        self.btn.setText("プリセット ▾")
        self.btn.setObjectName("PresetBtn")
        self.btn.setToolTip("このサーバーに合う引数から選ぶ")
        self.btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.btn)
        self.menu.setToolTipsVisible(True)
        self.menu.aboutToShow.connect(self._build_menu)
        self.btn.setMenu(self.menu)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("空のままでOK")
        h.addWidget(self.edit, 1)
        h.addWidget(self.btn)  # 入力欄のすぐ右

    def _build_menu(self) -> None:
        self.menu.clear()
        cur = " ".join(self.edit.text().split())
        self.menu.addSection("置き換える")
        for text, args, note, rec in self._presets():
            a = self.menu.addAction(("✓ " if args == cur else "    ") + text + ("(おすすめ)" if rec else ""))
            a.setToolTip(note + (f"\n{args}" if args else ""))
            a.triggered.connect(lambda _c=False, v=args: self._pick(v))
        self.menu.addSection("今の引数に足す")
        for text, arg, note in JVM_ADDONS:
            has = arg in cur.split()
            a = self.menu.addAction(("✓ " if has else "    ") + text)
            a.setToolTip(f"{note}\n{arg}")
            a.setEnabled(not has)
            a.triggered.connect(lambda _c=False, v=arg: self._add(v))

    def _pick(self, args: str) -> None:
        keep = [x for _t, x, _n in JVM_ADDONS if x in self.edit.text().split()]  # 足したものは残す
        self.edit.setText(" ".join([args] * bool(args) + keep))
        self.edit.setCursorPosition(0)  # 長い引数でも頭から見えるように

    def _add(self, arg: str) -> None:
        self.edit.setText((self.edit.text().strip() + " " + arg).strip())
        self.edit.setCursorPosition(0)


def _seg_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(True)
    b.setStyleSheet(
        "QPushButton{padding:6px 16px}"
        f"QPushButton:checked{{border-color:{theme.ACCENT};color:{theme.ACCENT};background:rgba(52,211,153,0.14)}}"
    )
    return b


class SettingsTab(QWidget):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.data: dict = {}
        self._widgets: dict[str, tuple[QWidget, str]] = {}  # key → (入力欄, 元の値)
        self._icon_png: bytes | None | str = "keep"  # "keep" / None(外す) / bytes

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 12, 0, 0)
        v.setSpacing(10)
        seg = QHBoxLayout()
        self._group = QButtonGroup(self)
        self.stack = QStackedWidget()
        for i, t in enumerate(("ゲーム", "サーバー情報", "起動", "ポート")):
            b = _seg_button(t)
            b.setChecked(i == 0)
            self._group.addButton(b, i)
            seg.addWidget(b)
        seg.addStretch(1)
        self._group.idClicked.connect(self.stack.setCurrentIndex)
        self._group.idClicked.connect(lambda i: i == 3 and self.data and self._fill_ports(fresh=True))  # 開くたびに今の内容で作り直す
        v.addLayout(seg)
        self.banner = label("", "Notice")
        self.banner.setWordWrap(True)
        self.banner.hide()
        v.addWidget(self.banner)
        v.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_game())
        self.stack.addWidget(self._build_info())
        self.stack.addWidget(self._build_launch())
        self.stack.addWidget(self._build_ports())

    # ================= ゲーム設定 =================
    def _build_game(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        # 検索と目次(設計書 18-2)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("設定を検索(例: 難易度、PvP、port)")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(280)
        self.search.textChanged.connect(self._apply_filter)
        top.addWidget(self.search)
        self.toc = QHBoxLayout()  # 目次ボタンはなくした(設計書 19-2)。グループの見出しは一覧の中に残す
        top.addStretch(1)
        self.game_status = label("", "Muted")
        self.revert_btn = QPushButton("元に戻す")
        self.revert_btn.clicked.connect(lambda: self.reload(force=True))
        self.save_btn = QPushButton("保存")
        self.save_btn.setObjectName("Primary")
        self.save_btn.clicked.connect(self._save_game)
        top.addWidget(self.game_status)
        top.addWidget(self.revert_btn)  # 検索欄と同じ高さの右端
        top.addWidget(self.save_btn)
        lay.addLayout(top)
        self.no_hit = label("見つかりませんでした", "Muted")
        self.no_hit.hide()
        lay.addWidget(self.no_hit)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.form_host = QWidget()
        self.form_lay = QVBoxLayout(self.form_host)
        self.form_lay.setContentsMargins(0, 0, 8, 0)
        self.form_lay.setSpacing(12)
        self.scroll.setWidget(self.form_host)
        lay.addWidget(self.scroll, 1)  # 下のボタンの行はなくして、その分下まで出す
        return w

    def _clear_form(self) -> None:
        while self.form_lay.count():
            it = self.form_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        while self.toc.count():
            it = self.toc.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._widgets.clear()
        self.p_clash = None
        self._rows: dict[str, dict] = {}  # key → 行の部品(検索・強調・初期値に戻す用)
        self._cards: dict[str, QWidget] = {}  # グループ名 → カード

    def _fill_game(self) -> None:
        self._clear_form()
        d = self.data
        if not d.get("exists"):
            if d.get("schema") == "pnx":
                text = "pnx.yml は、最初の起動で PowerNukkitX が作ります。一度起動してから、ここで変更してください。"
            else:
                text = (
                    f"まだ {d.get('config_file') or 'server.properties'} がありません(一度も起動していません)。保存すると新しく作ります。"
                )
            note = label(text, "Muted")
            note.setWordWrap(True)
            self.form_lay.addWidget(note)
            if d.get("schema") == "pnx":
                return
        for g in d["groups"]:
            items = [i for i in d["items"] if i["group"] == g and i["key"] not in PORT_KEYS]
            if not items:
                continue
            c, cl = card()
            cl.addWidget(label(g, "H2"))
            for it in items:
                wdg = self._make_input(it)
                self._widgets[it["key"]] = (wdg, str(it["value"]))
                row = self._make_row(it["key"], it["label"], wdg, it["desc"], it, g)
                if it["key"] == "server-port":  # ほかのサーバーと同じ番号なら注意
                    self.p_clash = label("", None)
                    self.p_clash.setWordWrap(True)
                    self.p_clash.setStyleSheet(f"color:{theme.WARN}; background:transparent")
                    self.p_clash.hide()
                    row.layout().itemAt(1).layout().insertWidget(1, self.p_clash)
                cl.addWidget(row)
            self._add_card(g, c)
        # その他(知らない項目もここ)。関係する項目は親の下にまとめる(例: enable-rcon → rcon.port)
        c, cl = card()
        cl.addWidget(label("その他", "H2"))
        hint = label("上にない項目です。名前の意味が分からない項目はそのままにしてください。", "Muted")
        hint.setWordWrap(True)
        cl.addWidget(hint)
        extra = [e for e in d["extra"] if e["key"] not in PORT_KEYS]
        keys = {e["key"] for e in extra}
        parents = {e["key"]: _parent_of(e["key"], keys) for e in extra}
        ordered: list[tuple[dict, int]] = []
        for e in sorted(extra, key=lambda e: e["key"]):
            if parents[e["key"]]:
                continue
            ordered.append((e, 0))
            ordered += [(k, 1) for k in sorted(extra, key=lambda e: e["key"]) if parents[k["key"]] == e["key"]]
        for e, depth in ordered:
            wdg = self._extra_input(e)
            self._widgets[e["key"]] = (wdg, e["value"])
            cl.addWidget(self._make_row(e["key"], e["key"], wdg, "", None, "その他", depth=depth))
        for e, _depth in ordered:  # 親がオフの間は子を触れないように
            par = parents[e["key"]]
            pw = self._widgets.get(par, (None,))[0] if par else None
            if isinstance(pw, QCheckBox):
                kid = self._rows[e["key"]]["row"]
                pw.toggled.connect(kid.setEnabled)
                kid.setEnabled(pw.isChecked())
        if not extra:
            cl.addWidget(label("(ありません)", "Muted"))
        self._add_card("その他", c)
        self._fill_ports()
        self._apply_filter(self.search.text())
        if getattr(self, "_filled_for", None) != self.name:
            # 別のサーバーを開いたときは先頭から見せる(途中までスクロールした状態で開かない)
            self._filled_for = self.name
            from PySide6.QtCore import QTimer

            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(0))
        self.form_lay.addStretch(1)
        self._update_dirty()

    def _add_card(self, group: str, c: QWidget) -> None:
        self._cards[group] = c
        self.form_lay.addWidget(c)

    def _make_row(self, key: str, title: str, wdg: QWidget, desc: str, item: dict | None, group: str, depth: int = 0) -> QWidget:
        """1項目の行: [名前 / その下に説明(変更の印)] [入力] [↺]。未保存の変更は左に緑の線(設計書 18-2)。"""
        row = QFrame()
        row.setObjectName("SetRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(8 + depth * 28, 6, 4, 6)
        left_w = QWidget()
        left_w.setFixedWidth(340 - depth * 28)
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        name = label(("↳ " if depth else "") + title)
        name.setToolTip(key)
        name.setWordWrap(True)
        badge = label("変更", None)
        badge.setStyleSheet(f"color:{theme.ACCENT}; font-size:8pt; font-weight:bold; background:transparent")
        badge.hide()
        left.addWidget(name)
        if desc:
            dl = label(desc, "Muted")
            dl.setWordWrap(True)
            dl.setStyleSheet("font-size:9pt")
            left.addWidget(dl)
        left.addWidget(badge)
        h.addWidget(left_w, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        box = QVBoxLayout()
        box.setSpacing(2)
        box.addWidget(wdg, 0, Qt.AlignmentFlag.AlignLeft if wdg.maximumWidth() < 10000 else Qt.AlignmentFlag(0))
        box.addStretch(1)
        h.addLayout(box, 1)
        reset = QToolButton()
        reset.setText("↺")
        reset.setAutoRaise(True)
        reset.setFixedWidth(28)
        sp = reset.sizePolicy()
        sp.setRetainSizeWhenHidden(True)  # 出たり消えたりしても並びがずれないように
        reset.setSizePolicy(sp)
        reset.hide()
        if item is not None:
            reset.setToolTip(f"初期値に戻す(初期値: {self._default_text(item)})")
            reset.clicked.connect(lambda _c=False, k=key: self._reset_to_default(k))
        h.addWidget(reset, 0, Qt.AlignmentFlag.AlignTop)
        hay = f"{title} {desc} {key}".casefold()
        self._rows[key] = {"row": row, "badge": badge, "reset": reset, "item": item, "group": group, "hay": hay}
        return row

    @staticmethod
    def _default_text(it: dict) -> str:
        d = str(it["default"])
        if it["kind"] == "bool":
            return "オン" if d == "true" else "オフ"
        if it["kind"] == "enum":
            return next((t for v, t in it["options"] if v == d), d)
        return d if d != "" else "(空)"

    def _reset_to_default(self, key: str) -> None:
        r = self._rows.get(key)
        if not r or r["item"] is None:
            return
        self._set_value(self._widgets[key][0], str(r["item"]["default"]))

    @staticmethod
    def _set_value(w: QWidget, value: str) -> None:
        if isinstance(w, QCheckBox):
            w.setChecked(value == "true")
        elif isinstance(w, QSpinBox):
            try:
                w.setValue(int(value))
            except ValueError:
                pass
        elif isinstance(w, QComboBox):
            i = w.findData(value)
            if i >= 0:
                w.setCurrentIndex(i)
        else:
            w.setText(value)

    def _apply_filter(self, text: str = "") -> None:
        q = text.strip().casefold()
        rows = getattr(self, "_rows", {})
        shown_groups: set[str] = set()
        for r in rows.values():
            hit = not q or all(part in r["hay"] for part in q.split())
            r["row"].setVisible(hit)
            if hit:
                shown_groups.add(r["group"])
        for g, c in getattr(self, "_cards", {}).items():
            c.setVisible(not q or g in shown_groups)
        self.no_hit.setVisible(bool(q) and not shown_groups)

    def _make_input(self, it: dict) -> QWidget:
        kind, value = it["kind"], str(it["value"])
        if kind == "bool":
            w = QCheckBox("オン")
            w.setChecked(value == "true")
            w.toggled.connect(self._update_dirty)
        elif kind == "int" and self._int_in_range(it, value):
            w = QSpinBox()
            w.setRange(it["min"] if it["min"] is not None else -2_000_000_000, it["max"] if it["max"] is not None else 2_000_000_000)
            w.setValue(int(value))
            w.setMaximumWidth(180)
            w.valueChanged.connect(self._update_dirty)
        elif kind == "int":
            # ファイルの値が範囲外・数字でない:勝手に丸めず、そのまま文字で見せる(保存時にコアが検査する)
            w = QLineEdit(value)
            w.setMaximumWidth(180)
            w.setToolTip(f"今の値は範囲外です({it['min']}〜{it['max']})")
            w.setStyleSheet(f"border-color:{theme.WARN}")
            w.textChanged.connect(self._update_dirty)
        elif kind == "enum":
            w = QComboBox()
            for val, text in it["options"]:
                w.addItem(text, val)
            idx = w.findData(value)
            if idx < 0:  # 選択肢にない値(手で書いたものなど)も消さずに出す
                w.addItem(f"{value}(そのまま)", value)
                idx = w.count() - 1
            w.setCurrentIndex(idx)
            w.setMaximumWidth(260)
            w.currentIndexChanged.connect(self._update_dirty)
        else:
            w = QLineEdit(value)
            if it.get("max_len"):
                w.setMaxLength(it["max_len"])
            w.textChanged.connect(self._update_dirty)
        return w

    def _extra_input(self, e: dict) -> QWidget:
        """「その他」の入力欄。true/false の項目はチェックにする。"""
        if e["value"] in ("true", "false"):
            w = QCheckBox("オン")
            w.setChecked(e["value"] == "true")
            w.toggled.connect(self._update_dirty)
            return w
        le = QLineEdit(e["value"])
        if "password" in e["key"]:
            le.setEchoMode(QLineEdit.EchoMode.Password)
        le.textChanged.connect(self._update_dirty)
        return le

    @staticmethod
    def _int_in_range(it: dict, value: str) -> bool:
        try:
            n = int(value)
        except ValueError:
            return False
        return (it["min"] is None or n >= it["min"]) and (it["max"] is None or n <= it["max"])

    @staticmethod
    def _value_of(w: QWidget) -> str:
        if isinstance(w, QCheckBox):
            return "true" if w.isChecked() else "false"
        if isinstance(w, QSpinBox):
            return str(w.value())
        if isinstance(w, QComboBox):
            return str(w.currentData())
        return w.text()

    def _changes(self) -> dict[str, str]:
        return {k: self._value_of(w) for k, (w, orig) in self._widgets.items() if self._value_of(w) != orig}

    def _update_dirty(self, *_a) -> None:
        for key, r in getattr(self, "_rows", {}).items():
            w, orig = self._widgets[key]
            val = self._value_of(w)
            changed = val != orig
            r["badge"].setVisible(changed)
            r["row"].setStyleSheet(
                f"QFrame#SetRow{{border-left:3px solid {theme.ACCENT}; background:rgba(52,211,153,0.06); border-radius:4px}}"
                if changed
                else "QFrame#SetRow{border-left:3px solid transparent}"
            )
            it = r["item"]
            r["reset"].setVisible(it is not None and val != str(it["default"]))
        n = len(self._changes())
        for b in (self.save_btn, self.revert_btn):
            b.setEnabled(n > 0)
        self.game_status.setText(f"{n}件の変更があります" if n else "")
        self._check_port_clash()

    def _save_game(self) -> None:
        name, changes = self.name, self._changes()
        if not name or not changes:
            return

        def ok(d: dict) -> None:
            self.ctl.toast("保存しました" + ("(再起動で反映されます)" if d.get("restart_needed") else ""), 5000)
            self.reload(force=True)

        def err(e: Exception) -> None:
            code = getattr(e, "code", "")
            if code == "conflict":
                r = QMessageBox.question(
                    self,
                    "設定ファイルが変更されています",
                    "画面を開いたあとに、設定ファイルが外で書き換えられました(サーバー自身やエディタなど)。\n"
                    "今の内容を読み込み直しますか?(画面での変更は失われます)",
                )
                if r == QMessageBox.StandardButton.Yes:
                    self.reload(force=True)
                return
            detail = getattr(e, "data", {}).get("detail") or {}
            if detail:
                labels = {i["key"]: i["label"] for i in self.data.get("items", [])}
                msg = "\n".join(f"・{labels.get(k, k)}: {v}" for k, v in detail.items())
                QMessageBox.warning(self, "入力に問題があります", msg)
            else:
                QMessageBox.warning(self, "保存できませんでした", getattr(e, "message", str(e)))

        self.ctl.call(
            "POST", f"/servers/{name}/properties", {"changes": changes, "fingerprint": self.data.get("fingerprint")}, on=ok, on_err=err
        )

    # ================= ポート(ポート開放) =================
    def _build_ports(self) -> QWidget:
        """ルーターのポート開放(設計書 19-2 ポート)。自動(UPnP)と手動の案内、外からの確認。"""
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QScrollArea.Shape.NoFrame)
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)
        sc.setWidget(host)
        outer.addWidget(sc, 1)

        # 上: アプリ設定と同じ「左に名前と説明、右に操作」の並び
        from .app_settings import SetPanel, SetRow

        def mono(text: str = "") -> QLabel:
            lb = label(text, None)
            lb.setStyleSheet("font-family:'JetBrains Mono',Consolas,monospace; font-weight:bold; background:transparent")
            lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            return lb

        def key(text: str) -> QLabel:
            lb = label(text, None)
            lb.setStyleSheet(f"color:{theme.MUTED}; font-weight:bold; background:transparent")
            return lb

        self.pf_upnp = Switch()
        self.pf_upnp.toggled.connect(self._set_upnp)
        fam = QWidget()
        fh = QHBoxLayout(fam)
        fh.setContentsMargins(0, 0, 0, 0)
        fh.setSpacing(8)
        self.pf_fam: dict[str, QPushButton] = {}
        for k, t in (("v4", "IPv4"), ("v6", "IPv6")):
            b = _seg_button(t)
            b.setCheckable(True)
            b.clicked.connect(self._set_families)
            fh.addWidget(b)
            self.pf_fam[k] = b
        # ルーター情報(ルーター名 / IPv4・IPv6 が使えるか)
        rw = QWidget()
        rg = QGridLayout(rw)
        rg.setContentsMargins(0, 0, 0, 0)
        rg.setHorizontalSpacing(12)
        rg.setVerticalSpacing(4)
        self.pf_router_av: dict[str, QLabel] = {}
        for i, (k, t) in enumerate((("v4", "IPv4"), ("v6", "IPv6"))):
            rg.addWidget(key(t), i, 0)
            v = label("—", None)
            rg.addWidget(v, i, 1)
            self.pf_router_av[k] = v
        self.pf_howto = QPushButton("IPv6 の設定のしかた")
        self.pf_howto.clicked.connect(self._ipv6_howto)
        self.pf_howto.hide()
        rg.addWidget(self.pf_howto, 1, 2)
        self.pf_check = QPushButton("接続テスト")
        self.pf_check.setObjectName("Primary")
        self.pf_check.setToolTip(
            "押したときだけ、外部の確認サービス(mcsrvstat.us)に、このPCのグローバルIPとポートへつないでもらって確かめます"
        )
        self.pf_check.clicked.connect(self._check_external)
        # 結果(IPv4 / IPv6 の アドレス:ポート と ✅/❌)
        resw = QWidget()
        resg = QGridLayout(resw)
        resg.setContentsMargins(0, 0, 0, 0)
        resg.setHorizontalSpacing(12)
        resg.setVerticalSpacing(4)
        self.pf_res: dict[str, tuple[QLabel, QLabel, QPushButton]] = {}
        for i, (k, t) in enumerate((("v4", "IPv4"), ("v6", "IPv6"))):
            addr = mono("—")
            mark = label("", None)
            cp = QPushButton("コピー")
            cp.setStyleSheet("padding:2px 10px; min-height:0")
            cp.clicked.connect(lambda _c=False, lb=addr, tt=t: self._copy_pf(tt, lb.text()))
            resg.addWidget(key(t), i, 0)
            resg.addWidget(addr, i, 1)
            resg.addWidget(mark, i, 2)
            resg.addWidget(cp, i, 3)
            self.pf_res[k] = (addr, mark, cp)
        fww = QWidget()
        fwh = QHBoxLayout(fww)
        fwh.setContentsMargins(0, 0, 0, 0)
        fwh.setSpacing(10)
        self.pf_fw_state = label("", None)
        self.pf_fw = QPushButton("自動にする(最初に1回準備)")
        self.pf_fw.setObjectName("Primary")
        self.pf_fw.setToolTip("起動・停止に合わせて、このサーバーの Java とポートだけを Windows で許可します")
        self.pf_fw.clicked.connect(self._enable_fw_auto)
        self.pf_fw_off = QPushButton("許可を外す")
        self.pf_fw_off.clicked.connect(self._remove_firewall)
        fwh.addWidget(self.pf_fw_state)
        fwh.addWidget(self.pf_fw)
        fwh.addWidget(self.pf_fw_off)
        self.pf_rows = {
            "auto": SetRow(
                "自動開放",
                "サーバーの状態によってポートも自動で切り替えます(起動中だけ開けて、止めたら閉じる)。",
                self.pf_upnp,
            ),
            "fam": SetRow("使用IP", "開けるもの・接続テスト・ダッシュボードの参加方法に使います。", fam),
            "router": SetRow("ルーター情報", "未確認", rw),
            "test": SetRow("接続テスト", "外部の確認サービスに、外からつないでもらって確かめます。", self.pf_check),
            "result": SetRow("結果", "", resw),
            "fw": SetRow(
                "Windows ファイアウォール",
                "自動開放がオンのとき、起動中だけこのサーバーの Java とポートを許可します(止めたら外す・ポートを変えたら作り直す)。",
                fww,
            ),
        }
        self.pf_panel = SetPanel(list(self.pf_rows.values()))
        lay.addWidget(self.pf_panel)
        self.pf_note = label("", "Muted")  # つながらなかったときの案内
        self.pf_note.setWordWrap(True)
        self.pf_note.hide()
        lay.addWidget(self.pf_note)
        self._router_asked = False

        # 開けるポートの一覧
        c, cl = card()
        top = QHBoxLayout()
        top.addWidget(label("使用ポート", "H2"))
        top.addStretch(1)
        add = QPushButton("+ ポートを追加")
        add.setToolTip("プラグインなどで使うポートを足せます。UPnP がオンなら、起動している間一緒に開けます")
        add.clicked.connect(self._add_port)
        top.addWidget(add)
        cl.addLayout(top)
        self.pf_list = QVBoxLayout()
        self.pf_list.setSpacing(6)
        cl.addLayout(self.pf_list)
        lay.addWidget(c)

        # Tailscale(ポートを開けられないとき)
        from .tailscale_ui import TailscaleServerCard

        self.ts_card = TailscaleServerCard(self.ctl)
        lay.addWidget(self.ts_card)

        # 手動で開放するとき
        c, cl = card()
        cl.addWidget(label("手動開放", "H2"))
        hint = label("ルーターの設定画面の「ポート転送」「ポートマッピング」などに、次の内容を入れてください。", "Muted")
        hint.setWordWrap(True)
        cl.addWidget(hint)
        self.pf_manual = QGridLayout()
        self.pf_manual.setHorizontalSpacing(24)
        self.pf_manual.setVerticalSpacing(6)
        cl.addLayout(self.pf_manual)
        lay.addWidget(c)
        lay.addStretch(1)
        self._ports: dict = {}
        return w

    def _fill_ports(self, fresh: bool = False) -> None:
        """コアから、開けるポート・UPnP・外からの確認の結果を読み直す(fresh: ファイアウォールも調べ直す)。"""
        name = self.name
        if not name:
            return

        def got(d: dict) -> None:
            if name == self.name:
                self._show_ports(d)

        self.ctl.call("GET", f"/servers/{name}/ports" + ("?fresh=true" if fresh else ""), on=got, on_err=lambda _e: None)
        self.ts_card.show_server(name)

    def _show_ports(self, d: dict) -> None:
        self._ports = d

        def clear(layout) -> None:
            while layout.count():
                it = layout.takeAt(0)
                old = it.widget()
                if old is not None:
                    old.hide()  # すぐ消す(deleteLater だけだと重なって見える)
                    old.setParent(None)
                    old.deleteLater()

        clear(self.pf_list)
        clear(self.pf_manual)
        upnp_on = bool(d.get("upnp"))
        running = bool(d.get("running"))
        self.pf_upnp.blockSignals(True)
        self.pf_upnp.setChecked(upnp_on)
        self.pf_upnp.blockSignals(False)
        fam = d.get("families") or ["v4", "v6"]
        for k, btn in self.pf_fam.items():
            btn.setChecked(k in fam)
        # ルーター情報
        r = d.get("router") or {}
        if not r.get("checked") and not self._router_asked:
            self._router_asked = True  # 初めて開いたときに1回だけ調べる
            self._ports_call("/router")
        rrow = self.pf_rows["router"]
        av = {}
        if r.get("found"):
            rrow.desc.setText(r.get("name") or "ルーター")
            av["v4"] = (True, "UPnP で開けられます")
            if not d.get("ipv6_pc"):
                av["v6"] = (False, "このPCに IPv6 のアドレスがありません")
            elif r.get("v6"):
                av["v6"] = (True, "UPnP で IPv6 の穴あけができます")
            else:
                av["v6"] = (False, "ルーターが UPnP での IPv6 の穴あけに対応していません(ルーターの設定画面で手動で許可できます)")
        else:
            rrow.desc.setText("確認しています…" if not r.get("checked") else (r.get("error") or "見つかりませんでした"))
            av = {k: (False, r.get("error", "")) for k in ("v4", "v6")} if r.get("checked") else {}
        errs = {"v4": d.get("error", ""), "v6": d.get("error6", "") if running and upnp_on else ""}
        for k, lb in self.pf_router_av.items():
            if k not in av:
                lb.setText("—")
                lb.setStyleSheet("background:transparent")
                continue
            ok, why = av[k]
            if ok and errs[k]:
                ok, why = False, errs[k]
            reach = ((d.get("external") or {}).get(k) or {}).get("ok")
            if ok:
                text, col = "自動で開けられます", theme.ACCENT
            elif reach:
                # 自動(UPnP)では開けられないが、ルーターの設定などで もともと開いていて、外から入れた
                text, col = "手動で開いています", theme.ACCENT
                why = "MCSM は自動では開けられませんが、ルーターの設定などで開いていて、接続テストで外から入れました。\n" + why
            else:
                text, col = "自動では開けられません", theme.WARN
            lb.setText(text)
            lb.setStyleSheet(f"color:{col}; font-weight:bold; background:transparent")
            lb.setToolTip(why)
        ports = d.get("ports") or []
        for p in ports:
            row = QFrame()
            row.setObjectName("PluginCard")
            h = QHBoxLayout(row)
            h.setContentsMargins(14, 8, 14, 8)
            h.setSpacing(16)
            name = label(p["name"], None)
            name.setObjectName("PluginName")
            name.setFixedWidth(240)
            num = label(f"{p['port']}", None)
            num.setStyleSheet("font-family:'JetBrains Mono',Consolas,monospace; font-weight:bold; background:transparent")
            num.setFixedWidth(80)
            pr = label(p["proto"], "Muted")
            pr.setFixedWidth(70)
            sv = p.get("status") or {}
            v4, v6 = sv.get("v4") == "open", sv.get("v6") == "open"
            if not upnp_on:
                t, col = "手動で開ける", theme.MUTED
            elif not running:
                t, col = "閉じています(停止中)", theme.MUTED
            elif v4 and v6:
                t, col = "● ルーターで開放(IPv4・IPv6)", theme.ACCENT
            elif v4 or v6:
                t, col = f"● ルーターで開放({'IPv4' if v4 else 'IPv6'})", theme.ACCENT
            elif "error" in (sv.get("v4"), sv.get("v6")):
                t, col = "● 開けられません", theme.DANGER
            else:
                t, col = "● 開けています…", theme.MUTED
            st = label(t, None)
            st.setStyleSheet(f"color:{col}; background:transparent; font-weight:bold")
            st.setFixedWidth(230)
            st.setToolTip("ルーターが開放を受け付けた、という意味です。外から本当に入れるかは「外から入れるか確認」で確かめます")
            h.addWidget(name)
            h.addWidget(num)
            h.addWidget(pr)
            h.addWidget(st)
            h.addWidget(label(p.get("source", ""), "Muted"), 1)
            if p.get("extra"):
                rm = QPushButton("外す")
                rm.clicked.connect(lambda _c=False, i=p["index"], n=p["name"]: self._remove_port(i, n))
                h.addWidget(rm)
            self.pf_list.addWidget(row)
        lan = getattr(self.ctl, "lan_ip", "") or "このPCのIP"
        rows = [("転送先(このPCのIP)", lan)] + [(f"ポート({p['name']})", f"{p['port']} / {p['proto']}") for p in ports]
        for i, (k, v) in enumerate(rows):
            kl = label(k, "Muted")
            vl = label(v, None)
            vl.setStyleSheet("font-family:'JetBrains Mono',Consolas,monospace; font-weight:bold; background:transparent")
            vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.pf_manual.addWidget(kl, i, 0)
            self.pf_manual.addWidget(vl, i, 1)
        self.pf_manual.setColumnStretch(2, 1)
        ext = d.get("external") or {}
        self.pf_check.setEnabled(running)
        self.pf_check.setToolTip("" if running else "サーバーを起動してから使えます(動いているサーバーにつないで確かめます)")
        when = _dt.datetime.fromtimestamp(ext["at"]).strftime("%m/%d %H:%M") if ext.get("at") else ""
        self.pf_rows["test"].desc.setText("外部の確認サービスに、外からつないでもらって確かめます。" + (f"(前回: {when})" if when else ""))
        pub = d.get("public") or {}
        fails = []
        for k, (addr, mark, cp) in self.pf_res.items():
            r_ = ext.get(k)
            shown = k in fam
            mark.setVisible(shown)
            cp.setVisible(shown)
            if not shown:  # 使用IP で外しているもの
                addr.setText("使わない(使用IP で外しています)")
                addr.setStyleSheet(f"color:{theme.MUTED}; background:transparent")
                continue
            addr.setStyleSheet("font-family:'JetBrains Mono',Consolas,monospace; font-weight:bold; background:transparent")
            if r_:
                ip = r_.get("ip") or ""
                addr.setText((f"[{ip}]:{ext['port']}" if k == "v6" else f"{ip}:{ext['port']}") if ip else "—")
                mark.setText("✅" if r_.get("ok") else "❌")
                mark.setToolTip(r_.get("error", "") or ("つながりました" if r_.get("ok") else "つながりませんでした"))
                if not r_.get("ok"):
                    fails.append(k)
            else:
                addr.setText(pub.get(k) or "—")
                mark.setText("")
                mark.setToolTip("まだ確かめていません")
            cp.setEnabled(addr.text() != "—")
        if fails:
            self.pf_note.setText(
                "つながらなかったときに考えられること: ① Windows ファイアウォールが許可されていない "
                "② 回線が「IPv4 over IPv6」(v6プラス・OCN バーチャルコネクト・transix・クロスパスなど)で、IPv4 は外から入れない"
                "(IPv6 で入ってもらう) ③ マンションの共有回線・CGNAT ④ ルーターのセキュリティ設定。"
                "※同じ家の Wi-Fi から試すと、開いていても入れないことがあります(スマホのモバイル回線で試してください)"
            )
        self.pf_note.setVisible(bool(fails))
        # IPv6 を自動で開けられない(UPnP 非対応)ときは、ルーターでの設定のしかたを出す
        v6_auto = bool(r.get("found") and r.get("v6"))
        self.pf_howto.setVisible(bool(r.get("checked")) and "v6" in fam and bool(d.get("ipv6_pc")) and not v6_auto)
        fw = d.get("firewall") or {}
        self.pf_rows["fw"].setVisible(bool(fw.get("supported")))
        state = fw.get("state", "none")
        label_ = fw.get("ports", "")
        if state == "mine" and fw.get("block"):
            text, col = "● ブロックのルールがあります", theme.DANGER
        elif state == "mine":
            text, col = f"● このサーバーだけ許可({label_})", theme.ACCENT
        elif state == "stale":
            text, col = "● ポートか Java が変わりました(作り直してください)", theme.WARN
        elif fw.get("broad"):
            text, col = "● Java 全体が許可されています(広すぎ)", theme.WARN
        else:
            text, col = "● 許可されていません", theme.MUTED
        self.pf_fw_state.setText(text)
        self.pf_fw_state.setStyleSheet(f"color:{col}; font-weight:bold; background:transparent")
        self.pf_fw_state.setToolTip(
            "\n".join(f"・{x['name']}" for x in fw.get("broad", []) + fw.get("block", []))
            and "この Java のほかのルール:\n" + "\n".join(f"・{x['name']}" for x in fw.get("broad", []) + fw.get("block", []))
        )
        if fw.get("auto"):
            if not upnp_on:
                text, col = "● 自動(自動開放がオフなので変えません)", theme.MUTED
            elif fw.get("block"):
                text, col = "● 自動(ブロックのルールがあります)", theme.DANGER
            else:
                text, col = f"● 自動(起動中だけ {label_} を許可)", theme.ACCENT
            self.pf_fw_state.setText(text)
            self.pf_fw_state.setStyleSheet(f"color:{col}; font-weight:bold; background:transparent")
        self.pf_fw.setVisible(not fw.get("auto") or bool(fw.get("broad")) or bool(fw.get("block")))
        self.pf_fw.setText(
            "広い許可を無効にする" if fw.get("auto") else ("自動にする" if fw.get("helper") else "自動にする(最初に1回準備)")
        )
        self.pf_fw_off.setVisible(not fw.get("auto") and state in ("mine", "stale"))  # 前に手動で作った許可

    def _ports_call(self, path: str, body=None, done=None, btn: QPushButton | None = None, busy: str = "", method: str = "POST") -> None:
        name = self.name
        if not name:
            return
        old = btn.text() if btn else ""
        if btn:
            btn.setEnabled(False)
            if busy:
                btn.setText(busy)

        def ok(d: dict) -> None:
            if btn:
                btn.setText(old)
                btn.setEnabled(True)
            if name != self.name:
                return
            if done:
                done(d)
            else:
                self._show_ports(d)

        def err(e) -> None:
            if btn:
                btn.setText(old)
                btn.setEnabled(True)
            self._err(e)
            self._fill_ports()

        self.ctl.call(method, f"/servers/{name}/ports{path}", body, on=ok, on_err=err)

    def _set_upnp(self, on: bool) -> None:
        self._ports_call("", {"upnp": on})

    def _set_families(self) -> None:
        fam = [k for k, b in self.pf_fam.items() if b.isChecked()]
        if not fam:  # 両方は外せない
            self.ctl.toast("IPv4 か IPv6 のどちらかは選んでください")
            self._fill_ports()
            return
        self._ports_call("", {"families": fam})

    def _copy_pf(self, kind: str, text: str) -> None:
        if text and text != "—":
            QApplication.clipboard().setText(text)
            self.ctl.toast(f"{kind} のアドレスをコピーしました")

    def _check_external(self) -> None:
        self._ports_call("/check", done=lambda _d: self._fill_ports(), btn=self.pf_check, busy="確認しています…")

    def _allow_firewall(self) -> None:
        """このサーバーだけ許可する。その Java の広い許可・ブロックがあれば、無効にするか聞く。"""
        fw = self._ports.get("firewall") or {}
        others = fw.get("broad", []) + fw.get("block", [])
        d = QDialog(self)
        d.setWindowTitle("Windows ファイアウォール")
        d.setFixedWidth(560)
        v = QVBoxLayout(d)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label("このサーバーだけ許可します", "H2"))
        t = label(
            f"「{self.name}」のプログラム({fw.get('java', '')})の、ポート {fw.get('ports', '')} だけを許可するルールを作ります。", None
        )
        t.setWordWrap(True)
        v.addWidget(t)
        cb = None
        if others:
            parts = []
            if fw.get("broad"):
                parts.append("どのポートでも通す広い許可")
            if fw.get("block"):
                parts.append("この Java を止めるブロック(許可より強いので、これがあると入れません)")
            warn = label(
                f"この Java には、{'と、'.join(parts)}があります(以前 Windows の「アクセスを許可しますか?」で作られたもの)。"
                "外すのがおすすめです(消さずに無効にするので、Windows の設定で戻せます)。",
                None,
            )
            warn.setWordWrap(True)
            warn.setStyleSheet(f"color:{theme.WARN}")
            v.addWidget(warn)
            names = "、".join(sorted({x["name"] for x in others}))
            cb = QCheckBox(f"これらのルール({names} など {len(others)}件)を無効にする")
            cb.setChecked(True)
            v.addWidget(cb)
        v.addWidget(label("Windows の確認(管理者)が1回出ます。", "Muted"))
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(d.reject)
        ok = QPushButton("許可する")
        ok.setObjectName("Primary")
        ok.clicked.connect(d.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)
        self._fw_dialog = d  # 試験用
        if not d.exec():
            return
        ids = [x["id"] for x in others] if cb is not None and cb.isChecked() else []
        self._ports_call("/firewall", {"disable": ids}, btn=self.pf_fw, busy="Windows の確認を待っています…")

    def _enable_fw_auto(self) -> None:
        """Windows ファイアウォールを自動にする。手伝い役がなければ最初に1回準備する(Windows の確認が出る)。"""
        fw = self._ports.get("firewall") or {}
        others = fw.get("broad", []) + fw.get("block", [])
        helper = bool(fw.get("helper"))
        if helper and not others:
            self._ports_call("/firewall/auto", {"disable": []}, btn=self.pf_fw, busy="設定しています…")
            return
        d = QDialog(self)
        d.setWindowTitle("Windows ファイアウォールを自動にする")
        d.setFixedWidth(580)
        v = QVBoxLayout(d)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label("Windows ファイアウォールを自動にする", "H2"))
        texts = ["サーバーの起動・停止に合わせて、MCSM が Windows ファイアウォールの許可を自動で付け外しします。"]
        if not helper:
            texts += [
                "Windows の設定を変えるには管理者の許可がいるので、最初に1回だけ「MCSM のルールを変えるための手伝い役」を"
                "Windows に登録します(Windows の確認が1回出ます)。そのあとは確認なしで動きます。",
                "手伝い役ができるのは、MCSM が作ったルール(グループ「MCSM」)を作る・消すことと、Java の受信ルールを無効にすることだけです。"
                "いらなくなったら アプリ設定 → 基本設定 から削除できます。",
            ]
        for t in texts:
            lb = label(t, None)
            lb.setWordWrap(True)
            v.addWidget(lb)
        cb = None
        if others:
            parts = []
            if fw.get("broad"):
                parts.append("どのポートでも通す広い許可")
            if fw.get("block"):
                parts.append("この Java を止めるブロック(許可より強いので、これがあると入れません)")
            warn = label(
                f"この Java には、{'と、'.join(parts)}があります(以前 Windows の「アクセスを許可しますか?」で作られたもの)。"
                "自動にするなら、無効にするのがおすすめです(消さずに無効にするので、Windows の設定で戻せます)。",
                None,
            )
            warn.setWordWrap(True)
            warn.setStyleSheet(f"color:{theme.WARN}")
            v.addWidget(warn)
            names = "、".join(sorted({x["name"] for x in others}))
            cb = QCheckBox(f"これらのルール({names} など {len(others)}件)を無効にする")
            cb.setChecked(True)
            v.addWidget(cb)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(d.reject)
        ok = QPushButton("自動にする" if helper else "準備して自動にする")
        ok.setObjectName("Primary")
        ok.clicked.connect(d.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)
        self._fw_dialog = d  # 試験用
        if not d.exec():
            return
        ids = [x["id"] for x in others] if cb is not None and cb.isChecked() else []
        busy = "設定しています…" if helper else "Windows の確認を待っています…"
        self._ports_call("/firewall/auto", {"disable": ids}, btn=self.pf_fw, busy=busy)

    def _remove_firewall(self) -> None:
        r = QMessageBox.question(
            self,
            "Windows ファイアウォール",
            f"「{self.name}」のために作った許可を外しますか?(外から入れなくなります。Windows の確認が出ます)",
        )
        if r == QMessageBox.StandardButton.Yes:
            self._ports_call("/firewall", btn=self.pf_fw_off, busy="Windows の確認を待っています…", method="DELETE")

    def _ipv6_howto(self) -> None:
        """ルーターで IPv6 を通す設定のしかた(MCSM は自動では変えられないので、やり方を出す)。"""
        d = self._ports
        ip6 = d.get("ipv6_addr") or "(このPCの IPv6 アドレス)"
        ports = d.get("ports") or []
        dlg = QDialog(self)
        dlg.setWindowTitle("IPv6 の設定のしかた")
        dlg.setFixedWidth(640)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(10)
        v.addWidget(label("IPv6 で外から入ってもらう設定", "H2"))
        intro = label(
            "このルーターは、MCSM から自動で IPv6 を開けられません(UPnP 非対応)。ルーターの設定画面で、次のどちらかを"
            "1回だけ設定してください。そのあとは、MCSM が Windows ファイアウォールで、このサーバーだけを通します。",
            None,
        )
        intro.setWordWrap(True)
        v.addWidget(intro)
        for head, body in (
            (
                "A. IPv6 をルーターで通す(かんたん)",
                "ルーターの設定画面で「IPv6 パケットフィルタ」「IPv6 ファイアウォール」「IPv6 セキュリティ」などを探して、"
                "外からの IPv6 を通す設定にします。守りは Windows ファイアウォールになります"
                "(下の「このサーバーだけ許可」をしておいてください)。",
            ),
            (
                "B. このポートだけルーターで通す(より安全)",
                "「フィルタエントリー(IPv6)」などに、次の例外を追加します。PC の IPv6 アドレスやポートが変わったら、直す必要があります。",
            ),
        ):
            v.addWidget(label(head, "RowTitle"))
            b = label(body, "Muted")
            b.setWordWrap(True)
            v.addWidget(b)
        g = QGridLayout()
        g.setHorizontalSpacing(20)
        g.setVerticalSpacing(6)
        rows = [("宛先 IPv6 アドレス", ip6)]
        rows += [(f"宛先ポート({p['name']})", f"{p['port']} / {p['proto']}") for p in ports]
        rows += [("方向", "外 → 内(受信)・許可")]
        for i, (k, val) in enumerate(rows):
            g.addWidget(label(k, "Muted"), i, 0)
            vl = label(val, None)
            vl.setStyleSheet("font-family:'JetBrains Mono',Consolas,monospace; font-weight:bold; background:transparent")
            vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            g.addWidget(vl, i, 1)
        cp = QPushButton("コピー")
        cp.setStyleSheet("padding:2px 10px; min-height:0")
        cp.clicked.connect(lambda: self._copy_pf("IPv6", ip6))
        g.addWidget(cp, 0, 2)
        g.setColumnStretch(3, 1)
        v.addLayout(g)
        v.addWidget(label("設定したら、「接続テスト」で確かめられます。", "Muted"))
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("閉じる")
        close.setObjectName("Primary")
        close.clicked.connect(dlg.accept)
        row.addWidget(close)
        v.addLayout(row)
        self._howto_dialog = dlg  # 試験用
        dlg.exec()

    def _remove_port(self, index: int, name: str) -> None:
        r = QMessageBox.question(self, "ポートを外す", f"「{name}」のポートを一覧から外しますか?(開いていれば閉じます)")
        if r == QMessageBox.StandardButton.Yes:
            self._ports_call("", {"remove": index})

    def _add_port(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("ポートを追加")
        d.setFixedWidth(460)
        v = QVBoxLayout(d)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label("ポートを追加", "H2"))
        note = label("プラグインなどで使うポートを足します。UPnP がオンなら、サーバーを起動している間一緒に開けます。", "Muted")
        note.setWordWrap(True)
        v.addWidget(note)
        f = QFormLayout()
        f.setSpacing(10)
        name = QLineEdit()
        name.setPlaceholderText("例: Simple Voice Chat")
        name.setMaxLength(40)
        port = QSpinBox()
        port.setRange(1, 65535)
        port.setValue(24454)
        proto = QComboBox()
        for t in self._ports.get("protos") or ["TCP", "UDP", "TCP/UDP"]:
            proto.addItem("TCP と UDP" if t == "TCP/UDP" else t, t)
        f.addRow("名前", name)
        f.addRow("ポート", port)
        f.addRow("種類", proto)
        v.addLayout(f)
        err = label("", None)
        err.setStyleSheet(f"color:{theme.DANGER}")
        err.hide()
        v.addWidget(err)
        r = QHBoxLayout()
        r.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(d.reject)
        ok = QPushButton("追加")
        ok.setObjectName("Primary")

        def accept() -> None:
            if not name.text().strip():
                err.setText("名前を入れてください")
                err.show()
                return
            d.accept()

        ok.clicked.connect(accept)
        r.addWidget(cancel)
        r.addWidget(ok)
        v.addLayout(r)
        self._port_dialog = d  # 試験用
        if d.exec():
            self._ports_call("", {"add": {"name": name.text().strip(), "port": port.value(), "proto": proto.currentData()}})

    def _check_port_clash(self) -> None:
        """ほかのサーバーと同じポートなら注意を出す。"""
        w = self._widgets.get("server-port", (None,))[0]
        if w is None or getattr(self, "p_clash", None) is None:
            return
        try:
            port = int(self._value_of(w))
        except ValueError:
            return
        others = [n for n, s in self.ctl.servers.items() if n != self.name and s.get("port") == port]
        self.p_clash.setText(f"「{'」「'.join(others)}」も同じポート {port} です。同時には起動できません。" if others else "")
        self.p_clash.setVisible(bool(others))

    # ================= サーバー情報 =================
    def _build_info(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        c, cl = card()
        form = QFormLayout()
        form.setSpacing(10)
        self.i_name = QLineEdit()
        self.i_name.textChanged.connect(self._info_check)
        self.i_name.editingFinished.connect(self._save_name)  # 保存ボタンはなし: 入力を終えたら保存
        self.i_name_note = label("名前を変えると、サーバーのフォルダ名も一緒に変わります(停止中のみ)。", "Muted")
        self.i_name_note.setWordWrap(True)
        nb = QVBoxLayout()
        nb.addWidget(self.i_name)
        nb.addWidget(self.i_name_note)
        self.i_desc = QLineEdit()
        self.i_desc.setMaxLength(200)
        self.i_desc.setPlaceholderText("例: 友達と遊ぶサバイバル鯖(MCSMの中だけのメモ)")
        self.i_desc.editingFinished.connect(self._save_desc)
        icon_row = QHBoxLayout()
        self.i_icon = QLabel()
        self.i_icon.setFixedSize(64, 64)
        self.i_icon.setStyleSheet(f"background:{theme.INSET}; border:1px solid {theme.LINE}; border-radius:8px")
        self.i_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pick = QPushButton("画像を選ぶ…")
        pick.clicked.connect(self._pick_icon)
        clear = QPushButton("外す")
        clear.clicked.connect(self._clear_icon)
        icon_row.addWidget(self.i_icon)
        icon_row.addWidget(pick)
        icon_row.addWidget(clear)
        icon_row.addStretch(1)
        ib = QVBoxLayout()
        ib.addLayout(icon_row)
        ib.addWidget(label("64×64 に縮めて server-icon.png として保存します。Minecraftのサーバー一覧にも表示されます。", "Muted"))
        form.addRow("サーバー名", nb)
        form.addRow("説明", self.i_desc)
        form.addRow("アイコン", ib)
        cl.addLayout(form)
        lay.addWidget(c)
        lay.addStretch(1)
        return w

    def _info_check(self, text: str) -> None:
        prob = folder_name_problem(text) if text.strip() != self.data.get("name") else None
        self.i_name_note.setText(prob or "名前を変えると、サーバーのフォルダ名も一緒に変わります(停止中のみ)。")
        self.i_name_note.setStyleSheet(f"color:{theme.WARN}" if prob else "")

    def _pick_icon(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "アイコンにする画像", "", "画像 (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        if not f:
            return
        img = QImage(f)
        if img.isNull():
            QMessageBox.information(self, "アイコン", "画像ファイルを選んでください。")
            return
        side = min(img.width(), img.height())  # 中央を正方形に切り抜いてから縮める
        img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
        img = img.scaled(64, 64, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        self.i_icon.setPixmap(QPixmap.fromImage(img))
        self._send_icon(bytes(ba.data()))

    def _clear_icon(self) -> None:
        self.i_icon.clear()
        self.i_icon.setText("なし")
        self._send_icon(None)

    def _send_icon(self, png: bytes | None) -> None:
        """アイコンはすぐ保存して、タブ・見出しにもすぐ反映する。"""
        name = self.name
        if not name:
            return
        payload = {"png_base64": base64.b64encode(png).decode() if png else None}

        def done(_d: dict) -> None:
            self.ctl.toast("アイコンを変えました" if png else "アイコンを外しました")
            self.ctl.call("GET", "/servers", on=self.ctl._got_servers)

        self.ctl.call("POST", f"/servers/{name}/icon", payload, on=done, on_err=self._err)

    def _save_name(self) -> None:
        name, new = self.name, self.i_name.text().strip()
        if not name or not self.data or new == name or not self.i_name.isEnabled():
            return
        prob = folder_name_problem(new)
        if prob:
            QMessageBox.information(self, "サーバー名", prob)
            self.i_name.setText(name)
            return
        self._save_info()

    def _save_desc(self) -> None:
        if self.name and self.data and self.i_desc.text() != self.data.get("description", ""):
            self._save_info()

    def _save_info(self) -> None:
        name = self.name
        if not name:
            return
        new_name = self.i_name.text().strip()
        body = {"description": self.i_desc.text()}
        if new_name != name:
            prob = folder_name_problem(new_name)
            if prob:
                QMessageBox.information(self, "サーバー名", prob)
                return
            body["name"] = new_name

        def after_info(d: dict) -> None:
            final = d["name"]
            if final != name:
                self.ctl.server_renamed(name, final)
            self._saved(final)

        self.ctl.call("POST", f"/servers/{name}/info", body, on=after_info, on_err=self._err)

    def _saved(self, name: str) -> None:
        """サーバー情報の自動保存のあと。ゲーム設定の書きかけを消さないよう、読み直しはしない。"""
        self.ctl.toast("保存しました")
        if self.data:
            self.data["name"] = name
            self.data["description"] = self.i_desc.text()

    def _load_icon(self, name: str) -> None:
        def got(d: dict) -> None:
            if name != self.name or self._icon_png != "keep":
                return
            if d.get("png_base64"):
                pm = QPixmap()
                pm.loadFromData(base64.b64decode(d["png_base64"]))
                self.i_icon.setPixmap(pm)
            else:
                self.i_icon.clear()
                self.i_icon.setText("なし")

        self.ctl.call("GET", f"/servers/{name}/icon", on=got, on_err=lambda _e: None)

    # ================= 起動設定 =================
    def _build_launch(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        c, cl = card()
        self.l_note = label("", "Muted")
        self.l_note.setWordWrap(True)
        cl.addWidget(self.l_note)
        form = QFormLayout()
        form.setSpacing(10)
        self.l_xms = MemInput(128)  # MB / GB を選べる
        self.l_xmx = MemInput(512)
        self.l_java = QComboBox()
        self.l_java.setEditable(False)
        jrow = QHBoxLayout()
        jrow.addWidget(self.l_java, 1)
        again = QPushButton("再検索")
        again.clicked.connect(self._find_java)
        manual = QPushButton("パスを指定…")
        manual.clicked.connect(self._java_manual)
        self.l_java_dl = QPushButton("ダウンロード…")
        self.l_java_dl.setToolTip("このサーバーに合う Java を Adoptium(Eclipse Temurin)からダウンロードして使います")
        self.l_java_dl.clicked.connect(self._download_java)
        jrow.addWidget(again)
        jrow.addWidget(manual)
        jrow.addWidget(self.l_java_dl)
        self.l_args_box = ArgsInput(self._jvm_presets)
        self.l_args = self.l_args_box.edit
        self.l_preset = self.l_args_box.btn
        self.l_prio = QComboBox()
        for key, text in (("normal", "通常(おすすめ)"), ("above_normal", "通常以上"), ("high", "高")):
            self.l_prio.addItem(text, key)
        self.l_prio_warn = label("同じPCでマイクラを遊ぶと、ゲームの方が重くなることがあります。", "Notice")
        self.l_prio_warn.setWordWrap(True)
        self.l_prio_warn.hide()
        self.l_prio.currentIndexChanged.connect(lambda _i: self.l_prio_warn.setVisible(self.l_prio.currentData() == "high"))
        for sig in (
            self.l_xms.valueChanged,
            self.l_xmx.valueChanged,
            self.l_java.currentIndexChanged,
            self.l_args.textChanged,
            self.l_prio.currentIndexChanged,
        ):
            sig.connect(self._launch_changed)
        self.launch_form = form
        self.l_jrow = jrow
        form.addRow("最小メモリ", self.l_xms)
        self.l_xmx_label = label("最大メモリ", None)
        form.addRow(self.l_xmx_label, self.l_xmx)
        form.addRow("Java", jrow)
        form.addRow("JVM引数", self.l_args_box)
        form.addRow("優先度", self.l_prio)
        form.addRow("", self.l_prio_warn)
        self.l_auto = QCheckBox("落ちたら自動で再起動する(10分に3回まで)")
        self.l_auto.toggled.connect(self._launch_changed)
        form.addRow("自動再起動", self.l_auto)
        self.l_autoupd = QCheckBox("新しいバージョンが出たら、だれも遊んでいないときに自動で入れる(6時間ごとに確かめます)")
        self.l_autoupd.toggled.connect(self._set_auto_update)
        self.l_autoupd_label = label("自動アップデート", None)
        form.addRow(self.l_autoupd_label, self.l_autoupd)
        self.l_autoupd.hide()
        self.l_autoupd_label.hide()
        cl.addLayout(form)
        lay.addWidget(c)
        lay.addStretch(1)
        # 保存ボタンはなし: 変えたら少し待って自動で保存する
        self._launch_timer = QTimer(self)
        self._launch_timer.setSingleShot(True)
        self._launch_timer.setInterval(800)
        self._launch_timer.timeout.connect(self._save_launch)
        self._filling = False
        return w

    def _jvm_presets(self) -> list[tuple[str, str, str, bool]]:
        info = (self.ctl.servers.get(self.name or "", {}) or {}).get("info") or {}
        return jvm_presets_for(info, self.l_xmx.value())

    def _launch_changed(self, *_a) -> None:
        if self._filling or not self.data or self.data.get("running"):
            return
        if self._launch_dirty():
            self._launch_timer.start()

    def _fill_autoupd(self, name: str, bds: bool) -> None:
        """統合版公式だけ: 自動アップデート。"""
        self.l_autoupd.setVisible(bds)
        self.l_autoupd_label.setVisible(bds)
        if not bds:
            return

        def got(d: dict) -> None:
            if name == self.name:
                self.l_autoupd.blockSignals(True)
                self.l_autoupd.setChecked(bool(d.get("auto")))
                self.l_autoupd.blockSignals(False)

        self.ctl.call("GET", f"/servers/{name}/bds-update", on=got, on_err=lambda _e: None)

    def _set_auto_update(self, on: bool) -> None:
        if not self.name:
            return
        self.ctl.call(
            "PUT",
            f"/servers/{self.name}/bds-update/auto",
            {"auto": on},
            on=lambda _d: self.ctl.toast("自動アップデートを" + ("オンにしました" if on else "オフにしました")),
        )

    def _fill_launch(self) -> None:
        self._filling = True
        self._launch_timer.stop()
        la = self.data["launch"]
        self.l_xms.setValue(la["xms_mb"])
        self.l_xmx.setValue(la["xmx_mb"])
        self.l_args.setText(" ".join(la["jvm_args"]))
        i = self.l_prio.findData(la.get("priority", "normal"))
        self.l_prio.setCurrentIndex(max(0, i))
        self.l_auto.setChecked(la.get("auto_restart", True))
        self.l_java.clear()
        self.l_java.addItem(la["java_path"], la["java_path"])
        running = self.data.get("running")
        for wdg in (self.l_xms, self.l_xmx, self.l_java, self.l_preset, self.l_args, self.l_prio, self.l_auto, self.l_java_dl):
            wdg.setEnabled(not running)
        self.l_java_dl.setVisible(not self.ctl.java_auto)  # 自動でダウンロードする設定ならボタンは出さない
        # 統合版公式はそのまま動く(メモリ・Java なし)。PocketMine は PHP(メモリの上限だけ)
        rt = (self.data.get("kind") or {}).get("runtime", "java")
        f = self.launch_form
        f.setRowVisible(self.l_xms, rt == "java")
        f.setRowVisible(self.l_xmx, rt != "native")
        f.setRowVisible(self.l_jrow, rt == "java")
        f.setRowVisible(self.l_args_box, rt == "java")
        self.l_xmx_label.setText("メモリの上限" if rt == "php" else "最大メモリ")
        self.l_note.setText(
            "起動設定は、サーバーを停止してから変更できます。" if running else "変更は自動で保存され、次の起動から使われます。"
        )
        self._filling = False

    def _find_java(self) -> None:
        s = self.ctl.servers.get(self.name or "", {})
        ver = (s.get("info") or {}).get("version")

        def got(d: dict) -> None:
            cur = self.l_java.itemData(0)
            self.l_java.clear()
            self.l_java.addItem(cur, cur)
            for i in sorted(d["installs"], key=lambda i: i["major"]):
                ok = not d.get("required") or i["major"] >= d["required"]
                self.l_java.addItem(f"Java {i['major']} ・ {i['path']}" + ("" if ok else "(バージョンが足りません)"), i["path"])
            need = f"(このサーバーには Java {d['required']} 以上が必要)" if d.get("required") else ""
            self.ctl.toast(f"Javaを {len(d['installs'])} 個見つけました{need}", 5000)

        self.ctl.call("GET", "/java" + (f"?version={ver}" if ver else ""), on=got, on_err=self._err)

    def _download_java(self) -> None:
        name = self.name
        if not name:
            return

        def on_job(job: dict) -> None:
            if job["state"] == "running":
                self.l_java_dl.setText(f"{job.get('percent', 0)}%")
                return
            self.ctl.unwatch_job(job["id"], on_job)
            self.l_java_dl.setText("ダウンロード…")
            self.l_java_dl.setEnabled(True)
            if job["state"] == "done":
                self.ctl.toast(f"{name}: {job.get('stage', '')}", 6000)
                if name == self.name:
                    self.reload(force=True)
            elif job["state"] == "error":
                QMessageBox.warning(self, "Java", f"ダウンロードできませんでした: {job.get('message', '')}")

        def started(d: dict) -> None:
            self.ctl.watch_job(d["job"]["id"], on_job)

        def err(e) -> None:
            self.l_java_dl.setText("ダウンロード…")
            self.l_java_dl.setEnabled(True)
            self._err(e)

        self.l_java_dl.setEnabled(False)
        self.ctl.call("POST", f"/servers/{name}/fix-java", {"start": False}, on=started, on_err=err)

    def _java_manual(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "java.exe を選択", "", "java (java.exe java);;すべて (*)")
        if not f:
            return
        j = probe(f)
        if j is None:
            QMessageBox.information(self, "Java", "選んだファイルはJavaとして動きませんでした。")
            return
        self.l_java.addItem(f"Java {j.major} ・ {j.path}", j.path)
        self.l_java.setCurrentIndex(self.l_java.count() - 1)

    def _save_launch(self) -> None:
        name = self.name
        if not name:
            return
        self._launch_timer.stop()
        if self.l_xms.value() > self.l_xmx.value():
            self.l_note.setText("最小メモリは最大メモリ以下にしてください(この状態では保存しません)。")
            self.l_note.setStyleSheet(f"color:{theme.WARN}")
            return
        self.l_note.setStyleSheet("")
        body = {
            "xms_mb": self.l_xms.value(),
            "xmx_mb": self.l_xmx.value(),
            "java_path": self.l_java.currentData(),
            "jvm_args": self.l_args.text().split(),
            "priority": self.l_prio.currentData(),
            "auto_restart": self.l_auto.isChecked(),
        }

        def ok(_d: dict) -> None:
            self.ctl.toast("起動設定を保存しました")
            if self.data and self.name == name:
                self.data["launch"].update(
                    xms_mb=body["xms_mb"],
                    xmx_mb=body["xmx_mb"],
                    java_path=body["java_path"],
                    jvm_args=body["jvm_args"],
                    priority=body["priority"],
                    auto_restart=body["auto_restart"],
                )

        self.ctl.call("POST", f"/servers/{name}/launch", body, on=ok, on_err=self._err)

    # ================= 未保存の変更 =================
    def _info_dirty(self) -> bool:
        return False  # サーバー情報は入力を終えたら保存する(未保存の状態は作らない)

    def _launch_dirty(self) -> bool:
        if not self.data or self.data.get("running"):
            return False
        la = self.data["launch"]
        return (
            self.l_xms.value() != la["xms_mb"]
            or self.l_xmx.value() != la["xmx_mb"]
            or self.l_java.currentData() != la["java_path"]
            or self.l_args.text().split() != la["jvm_args"]
            or self.l_prio.currentData() != la.get("priority", "normal")
            or self.l_auto.isChecked() != la.get("auto_restart", True)
        )

    def _update_other_dirty(self, *_a) -> None:
        pass  # サーバー情報・起動は自動で保存する

    def has_unsaved(self) -> bool:
        if self.data and self._launch_timer.isActive():  # 自動保存の待ち時間中なら、今すぐ保存
            self._save_launch()
        return bool(self.data) and bool(self._changes())

    def confirm_leave(self) -> bool:
        """別の画面へ移る前に呼ぶ。移ってよければ True。"""
        if not self.has_unsaved():
            return True
        box = QMessageBox(self)
        box.setWindowTitle("保存されていない変更")
        box.setText(f"「{self.name}」の設定に、保存していない変更があります。保存しますか?")
        b_save = box.addButton("保存する", QMessageBox.ButtonRole.AcceptRole)
        b_drop = box.addButton("保存しない", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_save:
            self._save_game()
            return True
        if clicked is b_drop:
            self._icon_png = "keep"
            self.reload(force=True)
            return True
        return False

    # ================= 共通 =================
    def apply_state(self, state: str) -> None:
        """サーバーの状態が変わったとき、操作できる項目を切り替える。"""
        if not self.data:
            return
        running = state in ("STARTING", "RUNNING", "STOPPING", "ORPHAN")
        if running == self.data.get("running"):
            return
        self.data["running"] = running
        self.i_name.setEnabled(not running)
        for wdg in (self.l_xms, self.l_xmx, self.l_java, self.l_preset, self.l_args, self.l_prio, self.l_auto, self.l_java_dl):
            wdg.setEnabled(not running)
        self.l_note.setText(
            "起動設定は、サーバーを停止してから変更できます。" if running else "変更は自動で保存され、次の起動から使われます。"
        )
        self._update_other_dirty()
        self.banner.setText("サーバーが動いています。ゲーム設定は保存できますが、反映は次の再起動からです。")
        self.banner.setVisible(running)
        self._fill_ports()  # 「外から入れるか確認」は動いているときだけ
        if not running:
            self.reload()  # 停止時にサーバーが書き換えた内容を読み直す

    def _err(self, e: Exception) -> None:
        QMessageBox.warning(self, "設定", getattr(e, "message", str(e)))

    def set_proxy(self, proxy: bool) -> None:
        """プロキシには server.properties がないので「ゲーム」を隠す。"""
        game = self._group.button(0)
        game.setVisible(not proxy)
        if proxy and self.stack.currentIndex() == 0:
            self._group.button(1).setChecked(True)
            self.stack.setCurrentIndex(1)
        elif not proxy and not game.isVisible():
            game.setVisible(True)

    def show_server(self, name: str | None) -> None:
        same = name == self.name and bool(self.data)
        if not same:
            self._icon_png = "keep"
        self.name = name
        if name and not (same and self._changes()):  # 書きかけの変更がある間は読み直さない(消えてしまうため)
            self.reload()

    def reload(self, force: bool = False) -> None:
        """読み直す。書きかけの変更があるときは、force でない限り画面の入力はそのまま残す。"""
        name = self.name
        if not name:
            return

        def got(d: dict) -> None:
            if name != self.name:
                return
            if not force and self.data and self._changes():
                return
            self.data = d
            self._fill_autoupd(name, (d.get("kind") or {}).get("key") == "bds")
            self._fill_game()
            self.i_name.setText(d["name"])
            self.i_name.setEnabled(not d["running"])
            self.i_desc.setText(d["description"])
            self._fill_launch()
            self._load_icon(name)
            self.banner.setText("サーバーが動いています。ゲーム設定は保存できますが、反映は次の再起動からです。")
            self.banner.setVisible(d["running"])
            self._update_other_dirty()

        self.ctl.call("GET", f"/servers/{name}/settings", on=got, on_err=self._err)
