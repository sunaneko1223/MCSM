"""サーバー作成ウィザード(設計書 13-2・19-3)。

初心者向け / 上級者向け のどちらも 4 ステップ:
  1. サーバーを選択(Java版 / 統合版 → Official / Plugin / Mod / Proxy)
  2. サーバー設定(名前・説明(MOTD)・最大人数・アイコン)
  3. 起動に必要なもの(バージョン・メモリ・ポート。上級者は Java・JVM引数も)
  4. 確認と EULA の同意
実際の作成はコアのジョブで行う。この画面は入力と進捗表示だけ。
"""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import servertypes
from ..core.creator import folder_name_problem
from ..core.javafind import probe
from . import theme
from .settings_tab import ArgsInput, MemInput, jvm_presets_for
from .widgets import card, label

if TYPE_CHECKING:
    from .main_window import MainWindow

P_MODE, P_TYPE, P_SERVER, P_LAUNCH, P_CONFIRM, P_PROGRESS = range(6)
STEPS = ("サーバーを選択", "サーバー設定", "起動の設定", "確認")
EULA_URL = "https://aka.ms/MinecraftEULA"

# エディション(Java版・統合版)ごとに、見出しとボタンを上から順に並べる。(キー, 表示名, 説明, 今使えるか)
Item = tuple[str, str, str, bool]
CATALOG: dict[str, list[tuple[str, str, list[Item]]]] = {
    "je": [
        ("Official", "Mojang公式のサーバー。そのままのMinecraft", [("vanilla", "Vanilla", "Mojang公式のサーバー", True)]),
        (
            "Plugin",
            "プラグインで機能を足せるサーバー",
            [
                ("craftbukkit", "CraftBukkit", "プラグインの元祖(Bukkit)を動かすサーバー", True),
                ("spigot", "Spigot", "CraftBukkitを軽くしたもの", True),
                ("paper", "Paper", "軽くて速い定番。プラグインが使える(おすすめ)", True),
                ("purpur", "Purpur", "Paperに細かい設定を増やしたもの", True),
            ],
        ),
        (
            "Mod",
            "Modを入れて遊べるサーバー(参加する人にも同じModが必要です)",
            [
                ("forge", "Forge", "昔からある定番のModローダー", True),
                ("neoforge", "NeoForge", "Forgeから分かれた新しいModローダー", True),
                ("fabric", "Fabric", "軽くて新しいバージョンに早く対応するModローダー", True),
                ("legacy_fabric", "Legacy Fabric", "古いバージョン(1.13以前)用のFabric", True),
                ("quilt", "Quilt", "Fabricから分かれたModローダー", True),
            ],
        ),
        (
            "Proxy",
            "複数のサーバーを1つにつなぐもの(単体では遊べません)",
            [
                ("velocity", "Velocity", "新しくて速いプロキシ(おすすめ)", True),
                ("bungeecord", "BungeeCord", "昔からある定番のプロキシ", True),
            ],
        ),
        (
            "Plugin+Mod",
            "プラグインとModを両方使えるサーバー",
            [
                ("mohist", "Mohist", "Forge+Bukkitのプラグイン(更新は止まっています)", True),
                ("arclight", "Arclight", "Forge / NeoForge / Fabric+Bukkitのプラグイン", True),
            ],
        ),
    ],
    "be": [
        ("Official", "Mojang公式の統合版サーバー", [("bds", "Bedrock", "Mojang公式の統合版サーバー(Bedrock Dedicated Server)", True)]),
        (
            "Plugin",
            "統合版でプラグインが使えるサーバー",
            [
                ("pocketmine", "PocketMine-MP", "PHP製。2026年7月から更新が止まっています", True),
                ("powernukkitx", "PowerNukkitX", "Java製の統合版サーバー", True),
            ],
        ),
        ("Proxy", "統合版のサーバーを1つにつなぐもの", [("waterdogpe", "WaterdogPE", "統合版用のプロキシ", True)]),
    ],
}
# 種類のアイコン(各プロジェクトのロゴは使わず、MCSMで作った色と文字のアイコン)
SECTION_COLORS = {
    "Official": "#34d399",
    "Plugin": "#60a5fa",
    "Mod": "#f59e0b",
    "Proxy": "#a78bfa",
    "Plugin+Mod": "#2dd4bf",
    "Template(Paper)": "#f472b6",
}
ICON_TEXT = {
    "vanilla": "MC", "bds": "BE", "bukkit": "Bk", "craftbukkit": "CB", "spigot": "Sp", "paper": "Pa", "purpur": "Pu",
    "other_plugin": "…", "forge": "Fo", "neoforge": "NF", "fabric": "Fa", "legacy_fabric": "LF", "quilt": "Qu",
    "liteloader": "LL", "velocity": "Ve", "bungeecord": "Bc", "mohist": "Mo", "arclight": "Ar", "tpl_crossplay": "JB",
    "tpl_multiversion": "MV", "pocketmine": "PM", "powernukkitx": "PN", "waterdogpe": "WD",
}  # fmt: skip
TYPE_SECTION = {k: h for ed in CATALOG.values() for h, _d, items in ed for k, _t, _x, _ok in items}


# 公式に使ってよいと書かれているロゴ(assets/logos/NOTICE.md)。色・形は変えず、縮小だけする
LOGOS = {"paper": "paper.svg", "velocity": "velocity.svg"}
LOGO_CROP = {"velocity": (30, 150, 440, 200)}  # 500×500 のうち、マークのある帯だけ


PIXEL_LOGOS = {"fabric", "legacy_fabric", "neoforge", "bukkit", "craftbukkit", "bds", "pocketmine", "arclight", "waterdogpe"}


def bundled_logo(key: str) -> Path | None:
    """アプリに同梱したロゴ(assets/logos/<種類>.svg など)。"""
    d = Path(__file__).parent / "assets" / "logos"
    for name in [LOGOS.get(key, "")] + [f"{key}{ext}" for ext in (".svg", ".png", ".webp", ".jpg")]:
        if name and (d / name).is_file():
            return d / name
    return None


def user_logo(key: str) -> Path | None:
    """自分で入れたロゴ。%APPDATA%\\MCSM\\logos\\<種類>.svg / .png があれば使う(自分のPCの中だけ)。"""
    from ..core.paths import app_data_dir

    d = app_data_dir() / "logos"
    for ext in (".svg", ".png", ".webp", ".jpg"):
        f = d / f"{key}{ext}"
        if f.is_file():
            return f
    return None


def type_icon(key: str, size: int = 28) -> QPixmap:
    """種類のアイコン。公式ロゴがあればそれを、なければ見出しの色の角丸の四角に短い文字。"""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QFont, QPainter

    ratio = 2  # 高解像度の画面でもにじまないよう、2倍で描いて縮める
    pm = QPixmap(size * ratio, size * ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    user = user_logo(key) or (bundled_logo(key) if key not in LOGOS else None)
    if user is not None:  # 自分で入れたロゴ(%APPDATA%\\MCSM\\logos)か、同梱のロゴ(assets/logos)
        img = QImage(str(user)) if user.suffix.lower() != ".svg" else None
        r = size * ratio
        p.setBrush(QColor("#2a3240"))
        p.drawRoundedRect(0, 0, r, r, r * 0.24, r * 0.24)
        pad = r * 0.12
        box = QRectF(pad, pad, r - 2 * pad, r - 2 * pad)
        if img is None:
            from PySide6.QtSvg import QSvgRenderer

            svg = QSvgRenderer(str(user))
            vb = svg.viewBoxF()
            sc = min(box.width() / vb.width(), box.height() / vb.height())
            w, h = vb.width() * sc, vb.height() * sc
            svg.render(p, QRectF((r - w) / 2, (r - h) / 2, w, h))
        elif not img.isNull():
            # ドット絵はくっきり(最近傍)、それ以外はなめらかに縮める
            mode = Qt.TransformationMode.FastTransformation if key in PIXEL_LOGOS else Qt.TransformationMode.SmoothTransformation
            corner = img.pixelColor(0, 0).alpha() + img.pixelColor(img.width() - 1, img.height() - 1).alpha()
            if corner > 400 and abs(img.width() - img.height()) <= img.width() // 10:
                # 背景まで描かれた正方形のロゴは、角丸の四角いっぱいに描く
                from PySide6.QtGui import QPainterPath

                clip = QPainterPath()
                clip.addRoundedRect(QRectF(0, 0, r, r), r * 0.24, r * 0.24)
                p.setClipPath(clip)
                p.drawImage(QRectF(0, 0, r, r), img.scaled(r, r, Qt.AspectRatioMode.IgnoreAspectRatio, mode))
            else:
                img = img.scaled(int(box.width()), int(box.height()), Qt.AspectRatioMode.KeepAspectRatio, mode)
                p.drawImage(int((r - img.width()) / 2), int((r - img.height()) / 2), img)
        p.end()
        pm.setDevicePixelRatio(ratio)
        return pm
    logo = Path(__file__).parent / "assets" / "logos" / LOGOS.get(key, "")
    if key in LOGOS and logo.is_file():
        from PySide6.QtSvg import QSvgRenderer

        r = size * ratio
        p.setBrush(QColor("#2a3240"))  # 白いロゴも見えるよう、暗い下地に置く
        p.drawRoundedRect(0, 0, r, r, r * 0.24, r * 0.24)
        svg = QSvgRenderer(str(logo))
        if key in LOGO_CROP:  # まわりの余白だけ切る(どちらのロゴも許可されている)
            svg.setViewBox(QRectF(*LOGO_CROP[key]))
        vb = svg.viewBoxF()
        pad = r * 0.14
        scale = min((r - 2 * pad) / vb.width(), (r - 2 * pad) / vb.height())  # 縦横の比は変えない
        w, h = vb.width() * scale, vb.height() * scale
        svg.render(p, QRectF((r - w) / 2, (r - h) / 2, w, h))
        p.end()
        pm.setDevicePixelRatio(ratio)
        return pm
    p.setBrush(QColor(SECTION_COLORS.get(TYPE_SECTION.get(key, ""), "#94a3b8")))
    r = size * ratio
    p.drawRoundedRect(0, 0, r, r, r * 0.24, r * 0.24)
    f = QFont()
    f.setBold(True)
    f.setPixelSize(int(r * 0.42))
    p.setFont(f)
    p.setPen(QColor("#0f1115"))
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, ICON_TEXT.get(key, key[:2].title()))
    p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


TYPE_LABELS = {k: t for ed in CATALOG.values() for _h, _d, items in ed for k, t, _x, _ok in items}
TYPE_DESC = {k: d for ed in CATALOG.values() for _h, _x, items in ed for k, _t, d, _ok in items}


def suggest_memory(players: int, server_type: str) -> int:
    """人数と種類から、はじめのメモリ(MB)を決める。"""
    if server_type in ("velocity", "bungeecord"):
        return 512  # プロキシはワールドを持たないので軽い
    base = 2048 if players <= 5 else 3072 if players <= 10 else 4096 if players <= 20 else 6144
    return base + (1024 if server_type in ("fabric", "legacy_fabric", "forge", "neoforge", "quilt") else 0)


class _Icon(QWidget):
    """アイコン。押せないボタンの中でも灰色にせず、少し薄くして色を残す。"""

    def __init__(self, pm: QPixmap, dim: bool) -> None:
        super().__init__()
        self.pm, self.dim = pm, dim
        self.setFixedSize(28, 28)

    def paintEvent(self, _e) -> None:
        from PySide6.QtGui import QPainter

        p = QPainter(self)
        p.setOpacity(0.55 if self.dim else 1.0)
        p.drawPixmap(0, 0, self.pm)


BUILD_TYPES = ("spigot", "craftbukkit", "bukkit")  # 公式の jar がないもの(ビルドかミラー)
PROXY_TYPES = ("velocity", "bungeecord", "waterdogpe")
BDS_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")
CUSTOM_VERSION = "__custom__"  # 統合版公式: 「バージョン番号を入力…」
BDS_TERMS_URL = "https://www.minecraft.net/eula"
BDS_PRIVACY_URL = "https://go.microsoft.com/fwlink/?LinkId=521839"
PNX_LICENSE_URL = "https://github.com/PowerNukkitX/PowerNukkitX/blob/master/LICENSE"
PREPARE_LABELS = {"build": "サーバーをビルドする(BuildTools)", "mirror": "ミラーサイト(getbukkit.org)からダウンロード"}


class _Choice(QFrame):
    """選べるカード(枠をクリックで選ぶ)。"""

    def __init__(self, title: str, badge: str, lines: list[str]) -> None:
        super().__init__()
        self.setObjectName("Pick")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(6)
        h = QHBoxLayout()
        t = label(title, "RowTitle")
        h.addWidget(t)
        if badge:
            b = QLabel(badge)
            b.setStyleSheet(f"background:rgba(52,211,153,0.16); color:{theme.ACCENT}; border-radius:6px; padding:2px 8px; font-size:8.5pt")
            h.addWidget(b)
        h.addStretch(1)
        v.addLayout(h)
        for ln in lines:
            lb = label(ln, "RowDesc")
            lb.setWordWrap(True)
            v.addWidget(lb)
        self.on_click = lambda: None

    def mousePressEvent(self, e) -> None:
        self.on_click()

    def set_selected(self, on: bool) -> None:
        self.setProperty("sel", on)
        self.style().unpolish(self)
        self.style().polish(self)


class PrepareDialog(QDialog):
    """Spigot・CraftBukkit を選んだとき: ビルドするか、ミラーサイトからダウンロードするか。"""

    def __init__(self, parent: QWidget, name: str, current: str = "build") -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{name} の用意のしかた")
        self.setFixedWidth(640)
        self._choice = current if current in PREPARE_LABELS else "build"
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label(f"{name} の用意のしかた", "H2"))
        v.addWidget(label(f"{name} は公式から jar が配られていないため、どちらかの方法で用意します。", "Muted"))
        self.cards = {
            "build": _Choice(
                "サーバーをビルドする",
                "公式・おすすめ",
                [
                    "SpigotMC 公式の BuildTools で、このPCでサーバーを作ります。",
                    "どのバージョンでも作れます。数分〜十数分かかります。",
                ],
            ),
            "mirror": _Choice(
                "ミラーサイトからダウンロードする",
                "",
                [
                    "getbukkit.org(公式ではない配布サイト)から取得します。すぐ終わります。",
                    "新しいバージョンがないことや、中身を確かめられないことがあります。",
                ],
            ),
        }
        for k, c in self.cards.items():
            c.on_click = lambda key=k: self._pick(key)
            v.addWidget(c)
        v.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("キャンセル")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("これにする")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)
        self._pick(self._choice)
        v.activate()
        self.resize(self.width(), self.sizeHint().height())

    def _pick(self, key: str) -> None:
        self._choice = key
        for k, c in self.cards.items():
            c.set_selected(k == key)

    def choice(self) -> str:
        return self._choice


class BuildView(QWidget):
    """BuildTools のビルド画面(コンソール風)。段階・経過時間・出力をそのまま流す。"""

    STEP_NAMES = ("BuildTools を取得", "Git を用意", "ソースを取得", "ビルド", "仕上げ")

    def __init__(self) -> None:
        super().__init__()
        from PySide6.QtCore import QElapsedTimer, QTimer
        from PySide6.QtWidgets import QPlainTextEdit

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.elapsed = label("", "Muted")
        v.addWidget(self.elapsed)
        steps = QHBoxLayout()
        steps.setSpacing(6)
        self.step_labels: list[QLabel] = []
        for i, n in enumerate(self.STEP_NAMES):
            lb = QLabel(n)
            self.step_labels.append(lb)
            steps.addWidget(lb)
            if i < len(self.STEP_NAMES) - 1:
                steps.addWidget(label("›", "Muted"))
        steps.addStretch(1)
        v.addLayout(steps)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)  # どれくらいかかるか分からないので、動いている印だけ
        self.bar.setFixedHeight(6)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(
            f"QProgressBar{{background:{theme.CARD}; border:none; border-radius:3px}}"
            f"QProgressBar::chunk{{background:{theme.ACCENT}; border-radius:3px}}"
        )
        v.addWidget(self.bar)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(5000)
        self.console.setStyleSheet(
            f"QPlainTextEdit{{background:#0b0d11; color:#c9d1d9; border:1px solid {theme.LINE}; border-radius:10px;"
            "font-family:Consolas,'Cascadia Mono',monospace; font-size:9.5pt; padding:8px}"
        )
        v.addWidget(self.console, 1)
        v.addWidget(label("ビルドは BuildTools(SpigotMC 公式)が行います。出力はそのまま表示しています。", "Muted"))
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._step = -1
        self._done = False

    def _tick(self) -> None:
        s = self._clock.elapsed() // 1000
        tail = "" if self._done else " ・ この画面を閉じても、ビルドは裏で続きます"
        self.elapsed.setText(f"経過 {s // 60}:{s % 60:02d}{tail}")

    def show_job(self, job: dict, _name: str, _version: str) -> None:
        if not self.isVisible() and not self._clock.isValid():
            self._clock.start()
            self._timer.start(1000)
            self._tick()
        self.show()
        lines = job.get("lines") or []
        if lines:
            sb = self.console.verticalScrollBar()
            at_end = sb.value() >= sb.maximum() - 4
            for ln in lines:
                self.console.appendPlainText(ln)
            if at_end:
                sb.setValue(sb.maximum())
        step = int(job.get("step", -1))
        if step != self._step:
            self._step = step
            for i, lb in enumerate(self.step_labels):
                done, now = i < step, i == step
                mark = "✓ " if done else "● " if now else "○ "
                lb.setText(mark + self.STEP_NAMES[i])
                color = theme.ACCENT if done else theme.TEXT if now else theme.MUTED
                lb.setStyleSheet(f"color:{color}; font-weight:{'bold' if now else 'normal'}")

    def finish(self, state: str) -> None:
        if not self._clock.isValid():
            return
        self._done = True
        self._timer.stop()
        self._tick()
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if state == "done" else 0)
        if state == "done":
            for i, lb in enumerate(self.step_labels):
                lb.setText("✓ " + self.STEP_NAMES[i])
                lb.setStyleSheet(f"color:{theme.ACCENT}")


class _TypeCard(QPushButton):
    """種類のボタン(1行)。使えないものは「今後対応」。説明はマウスを乗せると出る。"""

    def __init__(self, key: str, title: str, desc: str, ok: bool) -> None:
        super().__init__()
        self.key = key
        self.setCheckable(True)
        self.setObjectName("TypeCard")
        self.setEnabled(ok)
        self.setFixedHeight(48)
        self.setToolTip(desc + ("" if ok else "\n(今後対応)"))
        self.setStyleSheet("QPushButton#TypeCard{min-height:44px; max-height:44px; padding:0}")  # QSSの高さが優先されるため
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(10)
        ic = _Icon(
            type_icon(key), dim=not ok and key not in LOGOS and user_logo(key) is None
        )  # 公式ロゴは薄くしない(透明度の変更は禁止されている)
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        h.addWidget(ic)
        t = label(title, None)
        t.setStyleSheet("font-weight:bold; background:transparent")
        h.addWidget(t)
        h.addStretch(1)
        if not ok:
            soon = label("今後対応", None)
            soon.setStyleSheet(
                f"color:{theme.MUTED}; border:1px solid {theme.LINE}; border-radius:8px; padding:0 6px;"
                " font-size:8pt; background:transparent"
            )
            soon.setFixedHeight(20)
            h.addWidget(soon, 0, Qt.AlignmentFlag.AlignVCenter)
        for w in self.findChildren(QLabel):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class CreateWizard(QDialog):
    def __init__(self, ctl: MainWindow) -> None:
        super().__init__(ctl)
        self.ctl = ctl
        self.setWindowTitle("サーバーを作成")
        self.setMinimumSize(820, 640)
        self.mode = "beginner"
        self.edition = "je"
        self.server_type = "paper"
        self.prepare = ""  # Spigot・CraftBukkit: build(ビルド)/ mirror(ミラーサイト)
        self.version: str | None = None
        self.job_id: str | None = None
        self.created_name: str | None = None
        self.defaults = {"servers_root": "", "port": 25565}
        self._icon_png: bytes | None = None
        self.arc_loader = ""  # Arclight のローダー
        self._java_required: int | None = None
        self._java_job = ""  # ダウンロード中の Java のジョブ
        self._java_auto = False
        self._java_major = 21
        self._java_size = 0
        self._java_url = "https://adoptium.net/temurin/releases/"
        self._mem_touched = False
        self._port_edition = ""  # ポート欄の初期値を入れたエディション(Java版 25565 / 統合版 19132)
        self._create_after_java = False  # 「ダウンロードして作成」: Java を用意したら続けて作成する
        self._php = "8.2"

        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        self.heading = label("サーバーを作成", "Title")
        v.addWidget(self.heading)
        self.steps = QHBoxLayout()
        self.steps.setSpacing(6)
        self.step_labels: list[QLabel] = []
        for i, t in enumerate(STEPS):
            lb = label(f"{i + 1}. {t}", None)
            self.step_labels.append(lb)
            self.steps.addWidget(lb)
            if i < len(STEPS) - 1:
                self.steps.addWidget(label("―", "Muted"))
        self.steps.addStretch(1)
        self.steps_box = QWidget()
        self.steps_box.setLayout(self.steps)
        v.addWidget(self.steps_box)
        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)
        for build in (self._p_mode, self._p_type, self._p_server, self._p_launch, self._p_confirm, self._p_progress):
            self.stack.addWidget(build())

        self.error = label("", "Notice")
        self.error.setWordWrap(True)
        self.error.hide()
        v.addWidget(self.error)
        nav = QHBoxLayout()
        self.back_btn = QPushButton("戻る")
        self.back_btn.clicked.connect(self._back)
        self.cancel_btn = QPushButton("キャンセル")
        self.cancel_btn.clicked.connect(self._cancel)
        self.next_btn = QPushButton("次へ")
        self.next_btn.setObjectName("Primary")
        self.next_btn.clicked.connect(self._next)
        nav.addWidget(self.back_btn)
        nav.addStretch(1)
        nav.addWidget(self.cancel_btn)
        nav.addWidget(self.next_btn)
        v.addLayout(nav)

        ctl.call("GET", "/create/defaults", on=self._got_defaults, on_err=lambda _e: None)
        self._go(P_MODE)

    # ================= ページ =================
    def _p_mode(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(label("作り方を選んでください。", "Muted"))
        for key, title, desc in (
            ("beginner", "初心者向け", "初めての初心者でも簡単に追加できます。"),
            ("advanced", "上級者向け", "サーバーを細かく設定できます。"),
        ):
            b = QPushButton(f"{title}\n{desc}")
            b.setObjectName("ModeCard")
            b.setMinimumHeight(84)
            b.clicked.connect(lambda _=False, k=key: self._choose_mode(k))
            lay.addWidget(b)
        lay.addStretch(1)
        return w

    def _p_type(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(0)
        tabs = QHBoxLayout()
        tabs.setSpacing(2)
        self.ed_group = QButtonGroup(self)
        for i, (key, text) in enumerate((("je", "Java版"), ("be", "統合版"))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName("ListTab")
            b.setProperty("key", key)
            b.setChecked(i == 0)
            self.ed_group.addButton(b, i)
            tabs.addWidget(b)
        tabs.addStretch(1)
        lay.addLayout(tabs)
        body = QFrame()
        body.setObjectName("TabBody")
        outer = QVBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setStyleSheet("QScrollArea{background:transparent}")
        host = QWidget()
        host.setObjectName("TypeHost")
        host.setStyleSheet("#TypeHost{background:transparent}")
        self.type_lay = QVBoxLayout(host)
        self.type_lay.setContentsMargins(18, 14, 18, 14)
        self.type_lay.setSpacing(6)
        sc.setWidget(host)
        outer.addWidget(sc, 1)
        lay.addWidget(body, 1)
        self.type_desc = label("", "Muted")
        self.type_desc.setWordWrap(True)
        lay.addSpacing(8)
        lay.addWidget(self.type_desc)
        self.type_group = QButtonGroup(self)
        self.type_group.setExclusive(True)
        self.ed_group.idClicked.connect(lambda i: self._set_edition(("je", "be")[i]))
        return w

    def _p_server(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        form.setSpacing(12)
        self.s_name = QLineEdit()
        self.s_name.setPlaceholderText("例: サバイバル鯖")
        self.s_name.textChanged.connect(self._name_changed)
        self.s_motd = QLineEdit()
        self.s_motd.setPlaceholderText("サーバー一覧で名前の下に出る文(空なら「名前 (MCSM)」)")
        self.s_players = QSpinBox()
        self.s_players.setRange(1, 1000)
        self.s_players.setValue(10)
        self.s_players.setMaximumWidth(160)
        self.s_players.valueChanged.connect(self._players_changed)
        icon_row = QHBoxLayout()
        self.s_icon = QLabel("なし")
        self.s_icon.setFixedSize(64, 64)
        self.s_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.s_icon.setStyleSheet(f"border:1px dashed {theme.LINE}; border-radius:8px; color:{theme.MUTED}")
        self.s_icon.setScaledContents(True)
        pick = QPushButton("画像を選ぶ…")
        pick.clicked.connect(self._pick_icon)
        clear = QPushButton("外す")
        clear.clicked.connect(self._clear_icon)
        icon_row.addWidget(self.s_icon)
        icon_row.addWidget(pick)
        icon_row.addWidget(clear)
        icon_row.addStretch(1)
        self.server_form = form
        form.addRow("サーバー名", self.s_name)
        form.addRow("説明(MOTD)", self.s_motd)
        form.addRow("最大人数", self.s_players)
        form.addRow("アイコン", icon_row)
        lay.addLayout(form)
        self.name_note = label("", "Muted")
        lay.addWidget(self.name_note)
        lay.addStretch(1)
        return w

    def _p_launch(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        form.setSpacing(12)
        ver_row = QHBoxLayout()
        self.l_ver = QComboBox()
        self.l_ver.setMinimumWidth(240)
        self.l_ver.currentIndexChanged.connect(self._version_changed)
        self.l_snap = QCheckBox("開発版も表示")
        self.l_snap.toggled.connect(lambda _c: self._load_versions())
        ver_row.addWidget(self.l_ver)
        ver_row.addWidget(self.l_snap)
        ver_row.addStretch(1)
        self.l_mem = MemInput(512)
        self.l_mem.valueChanged.connect(lambda _v: setattr(self, "_mem_touched", True))
        self.l_port = QSpinBox()
        self.l_port.setRange(1, 65535)
        self.l_port.setMaximumWidth(160)
        self.l_java = QComboBox()
        java_row = QHBoxLayout()
        java_row.addWidget(self.l_java, 1)
        again = QPushButton("再検索")
        again.clicked.connect(self._check_java)
        manual = QPushButton("パスを指定…")
        manual.clicked.connect(self._java_manual)
        java_row.addWidget(again)
        java_row.addWidget(manual)
        self.l_args = ArgsInput(lambda: jvm_presets_for({"type": self.server_type, "version": self.version or ""}, self.l_mem.value()))
        self.launch_form = form
        form.addRow("バージョン", ver_row)
        # Arclight だけ: どのローダーの上で動かすか(バージョンごとに使えるものが違う)
        self.l_loader = QComboBox()
        self.l_loader.setMaximumWidth(240)
        self.l_loader.currentIndexChanged.connect(lambda _i: setattr(self, "arc_loader", self.l_loader.currentData() or ""))
        form.addRow("ローダー", self.l_loader)
        form.setRowVisible(self.l_loader, False)
        form.addRow("メモリ", self.l_mem)
        self.port_label = label("ポート", None)
        form.addRow(self.port_label, self.l_port)
        # 統合版公式・PocketMine: IPv6 は別のポートで待ち受ける
        self.l_port6 = QSpinBox()
        self.l_port6.setRange(1, 65535)
        self.l_port6.setMaximumWidth(160)
        self.l_port6.setValue(19133)
        self.l_port.valueChanged.connect(lambda v: self._kind().props in ("bds", "pmmp") and self.l_port6.setValue(min(65535, v + 1)))
        form.addRow("IPv6 ポート", self.l_port6)
        form.setRowVisible(self.l_port6, False)
        # PocketMine: PHP(公式のものを作成のときに入れる)
        self.l_php = QComboBox()
        self.l_php.setMinimumWidth(360)
        form.addRow("PHP", self.l_php)
        form.setRowVisible(self.l_php, False)
        self.java_row_label = label("Java", None)
        self.java_box = QWidget()
        self.java_box.setLayout(java_row)
        form.addRow(self.java_row_label, self.java_box)
        self.args_row_label = label("JVM引数", None)
        form.addRow(self.args_row_label, self.l_args)
        lay.addLayout(form)
        self.java_status = label("", "Muted")
        self.java_status.setWordWrap(True)
        lay.addWidget(self.java_status)
        self.mem_note = label("", "Muted")
        lay.addWidget(self.mem_note)
        self.proxy_note = label(
            "プロキシのポートは、最初の起動でできる設定ファイル(velocity.toml / config.yml)で変えられます(初期値 25577)。", "Muted"
        )
        self.proxy_note.setWordWrap(True)
        lay.addWidget(self.proxy_note)
        self.be_note = label("", "Muted")
        self.be_note.setWordWrap(True)
        lay.addWidget(self.be_note)
        lay.addStretch(1)
        return w

    def _p_confirm(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)
        sc, sl = card()
        sl.addWidget(label("作成する内容", "H2"))
        self.summary = QFormLayout()
        self.summary.setSpacing(6)
        sl.addLayout(self.summary)
        lay.addWidget(sc)
        jc, jl = card()
        self.java_card = jc
        self.java_title = label("Java", "H2")
        jl.addWidget(self.java_title)
        self.c_java = label("", None)
        self.c_java.setWordWrap(True)
        jl.addWidget(self.c_java)
        # Java がないとき: ダウンロード(Adoptium)か、自分で選ぶ。自動ダウンロードが ON ならボタンは出さずにすぐ始める
        self.java_dl = QWidget()
        dh = QHBoxLayout(self.java_dl)
        dh.setContentsMargins(0, 0, 0, 0)
        dh.setSpacing(8)
        self.java_dl_btn = QPushButton("Java をダウンロードする")
        self.java_dl_btn.setObjectName("Primary")
        self.java_dl_btn.clicked.connect(self._download_java)
        self.java_pick_btn = QPushButton("自分で選ぶ…")
        self.java_pick_btn.clicked.connect(self._java_manual)
        dh.addWidget(self.java_dl_btn)
        dh.addWidget(self.java_pick_btn)
        dh.addStretch(1)
        jl.addWidget(self.java_dl)
        self.java_prog = QWidget()
        pv = QVBoxLayout(self.java_prog)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(8)
        self.java_bar = QProgressBar()
        self.java_bar.setRange(0, 100)
        self.java_bar.setTextVisible(False)
        self.java_bar.setFixedHeight(8)
        self.java_bar.setStyleSheet(
            f"QProgressBar{{background:{theme.LINE}; border:none; border-radius:4px}}"
            f"QProgressBar::chunk{{background:{theme.ACCENT}; border-radius:4px}}"
        )
        pv.addWidget(self.java_bar)
        ph = QHBoxLayout()
        self.java_prog_text = label("", "Muted")
        ph.addWidget(self.java_prog_text, 1)
        self.java_cancel_btn = QPushButton("取り消す")
        self.java_cancel_btn.clicked.connect(self._cancel_java)
        ph.addWidget(self.java_cancel_btn)
        pv.addLayout(ph)
        jl.addWidget(self.java_prog)
        self.java_note = label("", "Muted")
        self.java_note.setWordWrap(True)
        jl.addWidget(self.java_note)
        self.java_dl.hide()
        self.java_prog.hide()
        self.java_note.hide()
        lay.addWidget(jc)
        ec, el = card()
        self.eula_card = ec
        self.eula_title = label("Minecraft EULA(利用規約)", "H2")
        el.addWidget(self.eula_title)
        self.eula_desc = label("サーバーを動かすには、Mojangの EULA への同意が必要です。", None)
        self.eula_desc.setWordWrap(True)
        el.addWidget(self.eula_desc)
        row = QHBoxLayout()
        self.eula = QCheckBox("EULAを読んで、同意します")
        self.eula.toggled.connect(lambda _c: self._update_nav())
        self.open_eula = QPushButton("EULAを開く")
        self.open_eula.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.open_eula.toolTip())))
        self.open_privacy = QPushButton("プライバシーポリシーを開く")
        self.open_privacy.setToolTip(BDS_PRIVACY_URL)
        self.open_privacy.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(BDS_PRIVACY_URL)))
        row.addWidget(self.eula)
        row.addStretch(1)
        row.addWidget(self.open_eula)
        row.addWidget(self.open_privacy)
        el.addLayout(row)
        self.eula_note = label("", "Muted")
        self.eula_note.setWordWrap(True)
        el.addWidget(self.eula_note)
        lay.addWidget(ec)
        lay.addStretch(1)
        return w

    def _p_progress(self) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        self.build_view = BuildView()
        self.build_view.hide()
        outer.addWidget(self.build_view, 1)
        self.p_center = QWidget()
        outer.addWidget(self.p_center, 1)
        lay = QVBoxLayout(self.p_center)
        lay.addStretch(1)
        self.p_stage = label("準備中…", "H2")
        self.p_stage.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.p_bar = QProgressBar()
        self.p_bar.setRange(0, 100)
        self.p_bar.setTextVisible(True)
        self.p_bar.setStyleSheet(
            f"QProgressBar{{background:{theme.CARD}; border:1px solid {theme.LINE}; border-radius:8px; height:22px; text-align:center}}"
            f"QProgressBar::chunk{{background:{theme.ACCENT}; border-radius:7px}}"
        )
        self.p_msg = label("", "Muted")
        self.p_msg.setWordWrap(True)
        self.p_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.p_stage)
        lay.addWidget(self.p_bar)
        lay.addWidget(self.p_msg)
        self.p_bg = label("この画面を閉じても、作成は裏で続きます。", "Muted")
        lay.addWidget(self.p_bg, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        return w

    # ================= 動き =================
    def _go(self, page: int) -> None:
        self.stack.setCurrentIndex(page)
        self.error.hide()
        mode = "初心者向け" if self.mode == "beginner" else "上級者向け"
        titles = {
            P_MODE: "サーバーを作成",
            P_TYPE: f"{mode}:サーバーを選択",
            P_SERVER: f"{mode}:サーバー設定",
            P_LAUNCH: f"{mode}:起動の設定",
            P_CONFIRM: f"{mode}:確認",
            P_PROGRESS: "作成しています",
        }
        self.heading.setText(titles[page])
        self.steps_box.setVisible(page in (P_TYPE, P_SERVER, P_LAUNCH, P_CONFIRM))
        for i, lb in enumerate(self.step_labels):
            cur = i == page - P_TYPE
            done = i < page - P_TYPE
            color = theme.ACCENT if cur else (theme.TEXT if done else theme.MUTED)
            lb.setStyleSheet(f"color:{color}; font-weight:{'bold' if cur else 'normal'}; background:transparent")
        if page == P_TYPE:
            self._render_types()
        if page == P_LAUNCH:
            adv = self.mode == "advanced"
            k = self._kind()
            java = k.runtime == "java"
            for wdg in (self.java_row_label, self.java_box, self.args_row_label, self.l_args):
                wdg.setVisible(adv and java)
            self.java_status.setVisible(java)
            self.l_snap.setVisible(adv and self.server_type not in ("bungeecord", "waterdogpe"))
            self.l_snap.setText("プレビュー版も表示" if self.server_type == "bds" else "開発版も表示")
            if self._port_edition != k.edition:  # Java版と統合版で、ポートの初期値が違う
                self._port_edition = k.edition
                key = "port_be" if k.edition == "be" else "port"
                self.l_port.setValue(int(self.defaults.get(key, 19132 if k.edition == "be" else 25565)))
            two = k.props in ("bds", "pmmp")
            self.launch_form.setRowVisible(self.l_port, not self._proxy())
            self.launch_form.setRowVisible(self.l_port6, two and not self._proxy())
            self.port_label.setText("IPv4 ポート" if two else "ポート")
            if two:
                self.l_port6.setValue(min(65535, self.l_port.value() + 1))
            self.launch_form.setRowVisible(self.l_mem, k.runtime != "native")
            self.mem_note.setVisible(k.runtime != "native")
            self.launch_form.setRowVisible(self.l_php, k.runtime == "php")
            self.proxy_note.setVisible(self._proxy())
            self.proxy_note.setText(
                "WaterdogPE のポートは、最初の起動でできる config.yml で変えられます(初期値 19132)。"
                if self.server_type == "waterdogpe"
                else "プロキシのポートは、最初の起動でできる設定ファイル(velocity.toml / config.yml)で変えられます(初期値 25577)。"
            )
            note = ""
            if k.edition == "be" and not self._proxy():
                note = {
                    "native": "統合版は UDP を使います(Java版の 25565 とは別です)。メモリの上限はなく、Java も使いません。",
                    "php": "統合版は UDP を使います。PocketMine は PHP で動くので、Java はいりません。",
                }.get(k.runtime, "統合版は UDP を使います。")
            self.be_note.setText(note)
            self.be_note.setVisible(bool(note))
            if not self._mem_touched:
                self.l_mem.set_value(suggest_memory(self.s_players.value(), self.server_type))
                self._mem_touched = False
            self.mem_note.setText(
                "PocketMine はメモリの上限を pocketmine.yml で決めます(ここで決めた値を、2回目の起動から書き込みます)。"
                if k.runtime == "php"
                else f"最大人数 {self.s_players.value()}人 に合わせたメモリです。PCのメモリの半分くらいまでにしてください。"
            )
            if self.l_ver.count() == 0 or self.l_ver.property("for") != self.server_type:
                self._load_versions()
        if page == P_SERVER:
            # プロキシは MOTD・最大人数を自分の設定ファイルで決めるので、名前とアイコンだけ
            self.server_form.setRowVisible(self.s_motd, not self._proxy())
            self.server_form.setRowVisible(self.s_players, not self._proxy())
            self.s_motd.setPlaceholderText(
                "サーバー一覧に出る名前(空なら「名前 (MCSM)」)"
                if self._kind().edition == "be"
                else "サーバー一覧で名前の下に出る文(空なら「名前 (MCSM)」)"
            )
        if page == P_CONFIRM:
            self._fill_summary()
            self._fill_agreement()
            k = self._kind()
            self.java_card.setVisible(k.runtime != "native")
            self.java_title.setText("PHP" if k.runtime == "php" else "Java")
            if k.runtime == "php":
                self.java_dl.hide()
                self.java_prog.hide()
                self.java_note.hide()
                self.c_java.setStyleSheet("")
                self.c_java.setText(
                    f"PocketMine 公式の PHP {self._php}(Windows 用)を、作成のときに一緒に入れます(チェックサム確認あり)。"
                    "サーバーのフォルダの bin\\php に置くので、PCには何もインストールされません。"
                )
            elif k.runtime == "java":
                if self.mode == "beginner" or self.l_java.count() == 0:
                    self._check_java()
                else:
                    self._show_java_choice()
        self._update_nav()

    def _proxy(self) -> bool:
        return self.server_type in PROXY_TYPES

    def _kind(self) -> servertypes.Kind:
        return servertypes.get(self.server_type)

    def _fill_agreement(self) -> None:
        """同意の欄: Java版は EULA、統合版公式は利用規約とプライバシーポリシー、PowerNukkitX はライセンス。ほかは出さない。"""
        t = self.server_type
        k = self._kind()
        self.open_privacy.setVisible(t == "bds")
        self.eula_note.setVisible(t == "bds")
        if t == "bds":
            self.eula_title.setText("Minecraft 利用規約とプライバシーポリシー")
            self.eula_desc.setText(
                "公式サーバーをダウンロードするには、Minecraft の利用規約(EULA)とプライバシーポリシーへの同意が必要です。"
            )
            self.eula.setText("利用規約とプライバシーポリシーを読んで、同意します")
            self.open_eula.setText("利用規約を開く")
            self.open_eula.setToolTip(BDS_TERMS_URL)
            self.eula_note.setText(
                "ダウンロード元: minecraft.net(公式)。公式のチェックサムがないため、ZIPが壊れていないことと"
                " bedrock_server.exe が入っていることを確かめてから展開します。"
            )
            self.eula_card.show()
        elif t == "powernukkitx":
            self.eula_title.setText("PowerNukkitX のライセンス")
            self.eula_desc.setText(
                "PowerNukkitX は最初の起動でライセンス(LGPL-3.0)への同意を求めます。ここで同意すると、その画面は出ません。"
            )
            self.eula.setText("ライセンスを読んで、同意します")
            self.open_eula.setText("ライセンスを開く")
            self.open_eula.setToolTip(PNX_LICENSE_URL)
            self.eula_card.show()
        elif k.needs_eula:
            self.eula_title.setText("Minecraft EULA(利用規約)")
            self.eula_desc.setText("サーバーを動かすには、Mojangの EULA への同意が必要です。")
            self.eula.setText("EULAを読んで、同意します")
            self.open_eula.setText("EULAを開く")
            self.open_eula.setToolTip(EULA_URL)
            self.eula_card.show()
        else:
            self.eula_card.hide()

    def _update_nav(self) -> None:
        p = self.stack.currentIndex()
        self.back_btn.setVisible(p not in (P_MODE, P_PROGRESS))
        self.next_btn.setVisible(p != P_MODE)
        self.next_btn.setText({P_CONFIRM: "作成", P_PROGRESS: "閉じる"}.get(p, "次へ"))
        if p == P_CONFIRM:
            need = self.eula_card.isVisibleTo(self)
            self.next_btn.setEnabled((self.eula.isChecked() or not need) and not self._java_job)  # Java のダウンロード中は作成しない
        elif p == P_TYPE:
            self.next_btn.setEnabled(self.type_group.checkedButton() is not None)
        else:
            self.next_btn.setEnabled(True)
        self.cancel_btn.setText("作成を取り消す" if p == P_PROGRESS else "キャンセル")
        self.cancel_btn.setVisible(not (p == P_PROGRESS and self.job_id is None))

    def _show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.show()

    def _err(self, e: Exception) -> None:
        self._show_error(getattr(e, "message", str(e)))
        self.next_btn.setEnabled(True)

    def _choose_mode(self, mode: str) -> None:
        self.mode = mode
        self._go(P_TYPE)

    def _back(self) -> None:
        p = self.stack.currentIndex()
        if p in (P_TYPE, P_SERVER, P_LAUNCH, P_CONFIRM):
            self._go(P_MODE if p == P_TYPE else p - 1)

    def _next(self) -> None:
        p = self.stack.currentIndex()
        if p == P_TYPE:
            b = self.type_group.checkedButton()
            if b is None:
                return
            prepare = ""
            if b.key in BUILD_TYPES:
                d = PrepareDialog(self, TYPE_LABELS.get(b.key, b.key), self.prepare or "build")
                if d.exec() != QDialog.DialogCode.Accepted:
                    return
                prepare = d.choice()
            if b.key != self.server_type:
                self.l_ver.clear()
            self.server_type = b.key
            self.prepare = prepare
            self._go(P_SERVER)
        elif p == P_SERVER:
            prob = folder_name_problem(self.s_name.text())
            if prob:
                self._show_error(prob)
                return
            self._go(P_LAUNCH)
        elif p == P_LAUNCH:
            if not self.l_ver.currentData():
                self._show_error("バージョンを選んでください(一覧の読み込みに失敗した場合は、少し待ってから戻って選び直してください)。")
                return
            self.version = self.l_ver.currentData()
            self._go(P_CONFIRM)
        elif p == P_CONFIRM:
            self._create()
        elif p == P_PROGRESS:
            self.accept()

    # ---- 1. サーバーを選択 ----
    def _set_edition(self, ed: str) -> None:
        self.edition = ed
        self._render_types()

    def _render_types(self) -> None:
        """見出しごとに、3つずつ並べる(Official / Plugin / Mod / Proxy / Plugin+Mod / Template)。"""
        while self.type_lay.count():
            it = self.type_lay.takeAt(0)
            old = it.widget()
            if old is not None:
                for b in old.findChildren(_TypeCard):
                    self.type_group.removeButton(b)
                old.hide()
                old.setParent(None)
                old.deleteLater()
        for i, (key, _t) in enumerate((("je", ""), ("be", ""))):
            self.ed_group.button(i).setChecked(key == self.edition)
        for head, desc, items in CATALOG[self.edition]:
            sec = QWidget()
            sec.setObjectName("TypeSec")
            sec.setStyleSheet("#TypeSec{background:transparent}")
            sl = QVBoxLayout(sec)
            sl.setContentsMargins(0, 8, 0, 6)
            sl.setSpacing(6)
            hl = QHBoxLayout()
            ht = label(head, "H2")
            hl.addWidget(ht)
            hd = label(desc, "Muted")
            hl.addWidget(hd)
            hl.addStretch(1)
            sl.addLayout(hl)
            g = QGridLayout()
            g.setSpacing(8)
            for n, (key, title, tip, ok) in enumerate(items):
                c = _TypeCard(key, title, tip, ok)
                c.setChecked(ok and key == self.server_type)
                c.toggled.connect(self._type_toggled)
                self.type_group.addButton(c)
                g.addWidget(c, n // 3, n % 3)
            for col in range(3):
                g.setColumnStretch(col, 1)
            sl.addLayout(g)
            self.type_lay.addWidget(sec)
            sec.show()
        self.type_lay.addStretch(1)
        self._type_toggled()

    def _type_toggled(self, *_a) -> None:
        b = self.type_group.checkedButton()
        self.type_desc.setText(f"選択中: {TYPE_LABELS.get(b.key, b.key)} ― {TYPE_DESC.get(b.key, '')}" if b else "種類を選んでください。")
        self._update_nav()

    # ---- 2. サーバー設定 ----
    def _got_defaults(self, d: dict) -> None:
        self.defaults = d
        self.l_port.setValue(int(d.get("port_be" if self._port_edition == "be" else "port", 25565)))

    def _name_changed(self, text: str) -> None:
        prob = folder_name_problem(text) if text else None
        root = self.defaults.get("servers_root") or ""
        name = text.strip()
        self.name_note.setText(prob or (f"保存場所: {Path(root) / name}" if name and root else ""))
        self.error.hide()

    def _players_changed(self, _v: int) -> None:
        self._mem_touched = False  # 人数を変えたら、メモリのおすすめを出し直す

    def _pick_icon(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "アイコンにする画像", "", "画像 (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        if not f:
            return
        img = QImage(f)
        if img.isNull():
            self._show_error("画像ファイルを選んでください。")
            return
        side = min(img.width(), img.height())
        img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
        img = img.scaled(64, 64, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        self._icon_png = bytes(ba.data())
        self.s_icon.setPixmap(QPixmap.fromImage(img))

    def _clear_icon(self) -> None:
        self._icon_png = None
        self.s_icon.clear()
        self.s_icon.setText("なし")

    # ---- 3. 起動 ----
    def _load_versions(self) -> None:
        combo = self.l_ver
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("読み込み中…", None)
        combo.setEnabled(False)
        combo.blockSignals(False)
        combo.setProperty("for", self.server_type)
        snaps = self.l_snap.isChecked() and self.mode == "advanced"
        st = self.server_type

        def got(d: dict) -> None:
            if st != self.server_type:
                return
            combo.blockSignals(True)
            combo.clear()
            dev = "(プレビュー版)" if st == "bds" else "(開発版)"
            newest = next((v["id"] for v in d["versions"] if v["stable"]), None)  # 統合版: いちばん新しい正式版
            for n, v in enumerate(d["versions"]):
                if v["id"] == "latest":
                    text = "最新(いつも新しいビルド)"
                elif st == "bds" and v["id"] == newest:
                    text = v["id"] + "(最新)"
                else:
                    text = v["id"] + ("" if v["stable"] else dev)
                combo.addItem(text, v["id"])
                if st == "bds" and v["id"] == newest:
                    combo.setCurrentIndex(n)
            if st == "bds":
                combo.addItem("バージョン番号を入力…", CUSTOM_VERSION)  # 古いバージョン(参加する人のマイクラに合わせる)
            combo.setEnabled(True)
            combo.blockSignals(False)
            self._version_changed()

        def err(e: Exception) -> None:
            combo.clear()
            combo.addItem("読み込めませんでした", None)
            self._show_error(getattr(e, "message", str(e)))

        self.ctl.call("GET", f"/catalog/{st}?snapshots={'true' if snaps else 'false'}", on=got, on_err=err)

    def _version_changed(self, *_a) -> None:
        if self.l_ver.currentData() == CUSTOM_VERSION:
            self._ask_version()
            return
        self.version = self.l_ver.currentData()
        self._load_loaders()
        k = self._kind()
        if k.runtime == "php" and self.version:
            self._load_php()
        if k.runtime == "java" and self.mode == "advanced" and self.version and self.stack.currentIndex() == P_LAUNCH:
            self._check_java()

    def _ask_version(self) -> None:
        """統合版公式: 一覧にない(古い)バージョンを番号で入れる。番号は参加する人のマイクラと同じにする。"""
        combo = self.l_ver
        text, ok = QInputDialog.getText(
            self,
            "バージョン番号を入力",
            "使うバージョンの番号(例: 1.21.50.07)。\n参加する人のマイクラと同じバージョンにしてください"
            "(マイクラのタイトル画面の右下に出ています)。",
        )
        text = text.strip()
        combo.blockSignals(True)
        if ok and BDS_VERSION_RE.match(text):
            idx = combo.findData(text)
            if idx < 0:
                combo.insertItem(combo.count() - 1, f"{text}(番号で指定)", text)
                idx = combo.count() - 2
            combo.setCurrentIndex(idx)
        else:
            combo.setCurrentIndex(max(0, combo.findData(self.version)) if self.version else 0)
            if ok:
                self._show_error("バージョンは「1.21.50.07」のように、数字と点で入れてください。")
        combo.blockSignals(False)
        self.version = combo.currentData() if combo.currentData() != CUSTOM_VERSION else None

    def _load_php(self) -> None:
        ver = self.version

        def got(d: dict) -> None:
            if ver == self.version:
                self._php = str(d.get("php") or "8.2")
                self.l_php.clear()
                self.l_php.addItem(f"PHP {self._php}(PocketMine 公式・作成時に自動で入れます)")

        self.l_php.clear()
        self.l_php.addItem(f"PHP {self._php}(PocketMine 公式・作成時に自動で入れます)")
        self.ctl.call("GET", f"/pocketmine/{ver}/php", on=got, on_err=lambda _e: None)

    def _load_loaders(self) -> None:
        """Arclight: そのバージョンで使えるローダーを並べる(NeoForge → Forge → Fabric の順)。"""
        arc = self.server_type == "arclight"
        self.launch_form.setRowVisible(self.l_loader, arc)
        if not arc or not self.version:
            self.arc_loader = ""
            return
        ver = self.version
        self.l_loader.clear()
        self.l_loader.addItem("読み込み中…", None)
        self.l_loader.setEnabled(False)

        def got(d: dict) -> None:
            if ver != self.version:
                return
            self.l_loader.clear()
            for ld in d.get("loaders", []):
                self.l_loader.addItem({"neoforge": "NeoForge", "forge": "Forge", "fabric": "Fabric"}.get(ld, ld), ld)
            if not d.get("loaders"):
                self.l_loader.addItem("このバージョンは安定版がありません", None)
            self.l_loader.setEnabled(bool(d.get("loaders")))
            self.arc_loader = self.l_loader.currentData() or ""

        self.ctl.call("GET", f"/arclight/{ver}/loaders", on=got, on_err=self._err)

    def _check_java(self) -> None:
        if not self.version:
            return
        ver = self.version
        self.java_status.setText("Javaを探しています…")
        self.c_java.setText("Javaを探しています…")
        if not self._java_job:
            self.java_dl.hide()
            self.java_note.hide()

        def got(d: dict) -> None:
            if ver != self.version:
                return
            self._java_required = d.get("required")
            self._java_url = d.get("download_url") or self._java_url
            self._java_auto = bool(d.get("auto_download"))
            self._java_major = int(d.get("download_major") or 21)
            self._java_size = int(d.get("download_size") or 0)
            self.l_java.clear()
            ok = [
                i
                for i in d["installs"]
                if (not d.get("required") or i["major"] >= d["required"]) and (not d.get("max") or i["major"] <= d["max"])
            ]
            for i in sorted(ok, key=lambda i: i["major"]):
                self.l_java.addItem(f"Java {i['major']} ・ {i['path']}", i)
            if d.get("chosen"):
                idx = self.l_java.findData(d["chosen"])
                if idx >= 0:
                    self.l_java.setCurrentIndex(idx)
            need = f"Java {d['required']} 以上" if d.get("required") else "Java"
            if d.get("max"):
                need = f"Java {d['max']}" if d.get("required") == d["max"] else f"Java {d.get('required') or ''}〜{d['max']}"
            self.java_status.setText(f"このバージョンには {need} が必要です。")
            self._show_java_choice(need)

        self.ctl.call("GET", f"/java?version={ver}&type={self.server_type}", on=got, on_err=self._err)

    def _show_java_choice(self, need: str = "Java") -> None:
        if self._java_job:
            return  # ダウンロード中はそのまま
        j = self.l_java.currentData() if self.l_java.count() else None
        if j:
            if not self.c_java.text().startswith("✓"):
                self.c_java.setText(f"Java {j['major']} を使います({j['path']})。")
            self.c_java.setStyleSheet(f"color:{theme.ACCENT}")
            self.java_dl.hide()
            return
        self.c_java.setText(f"このバージョンには {need} が必要ですが、PCに見つかりませんでした。")
        self.c_java.setStyleSheet(f"color:{theme.WARN}")
        if self._java_auto and self.stack.currentIndex() == P_CONFIRM:
            self._download_java()  # 自動でダウンロードする設定(アプリ設定 → Java)
            return
        size = f"(約{round(self._java_size / 1024**2)}MB)" if self._java_size >= 1024**2 else ""
        self.java_dl_btn.setText(f"Java {self._java_major} をダウンロードする{size}")
        self.java_dl.show()
        self.java_note.setText(
            f"Adoptium(Eclipse Temurin・無料)から取り、MCSM の java フォルダ(…\\java\\{self._java_major})に置きます。"
            "PCに入っている Java やほかのアプリには影響しません。"
        )
        self.java_note.show()

    # ---- Java のダウンロード ----
    def _download_java(self) -> None:
        if self._java_job:
            return
        major = self._java_major

        def started(d: dict) -> None:
            job = d["job"]
            self._java_job = job["id"]
            self.ctl.watch_job(job["id"], self._on_java_job)
            self._on_java_job(job)

        self.java_dl.hide()
        self.c_java.setText(f"Java {major} をダウンロードしています…")
        self.c_java.setStyleSheet("")
        self.java_bar.setValue(0)
        self.java_prog_text.setText("準備しています…")
        self.java_prog.show()
        self.java_note.setText("ダウンロードが終わるまで「作成」は押せません(取り消すと、Javaなしで作成できます)。")
        self.java_note.show()
        self._java_job = "starting"
        self._update_nav()

        def err(e) -> None:
            self._java_job = ""
            self.java_prog.hide()
            self._update_nav()
            self._show_java_choice()
            self._show_error(getattr(e, "message", str(e)))

        self.ctl.call("POST", "/java/download", {"major": major}, on=started, on_err=err)

    def _on_java_job(self, job: dict) -> None:
        if job["state"] == "running":
            self.java_bar.setValue(int(job.get("percent") or 0))
            st = job.get("stage", "")
            self.java_prog_text.setText(st.split("しています ")[-1] if "MB" in st else st)
            return
        self.ctl.unwatch_job(job["id"], self._on_java_job)
        self._java_job = ""
        self.java_prog.hide()
        self.java_cancel_btn.setEnabled(True)
        r = job.get("result") or {}
        if job["state"] == "done" and r.get("path"):
            item = {"path": r["path"], "major": r["major"]}
            idx = self.l_java.findData(item)
            if idx < 0:
                self.l_java.addItem(f"Java {r['major']} ・ {r['path']}", item)
                idx = self.l_java.count() - 1
            self.l_java.setCurrentIndex(idx)
            self.c_java.setText(f"✓ Java {r['major']} を用意しました。これを使います。")
            self.c_java.setStyleSheet(f"color:{theme.ACCENT}")
            self.java_note.setText(f"Eclipse Temurin {r.get('version', '')} ・ チェックサムを確認済み\n{r['path']}")
            self.java_note.show()
            if self._create_after_java and self.stack.currentIndex() == P_CONFIRM:
                self._create_after_java = False
                self._update_nav()
                self._create()  # 「ダウンロードして作成」: そのまま作成を続ける
                return
        else:
            self._java_auto = False  # 失敗・取り消しのあとはボタンで選んでもらう
            self._create_after_java = False
            self._show_java_choice()
            if job["state"] == "error":
                self._show_error(f"Java をダウンロードできませんでした: {job.get('message', '')}")
        self._update_nav()

    def _cancel_java(self) -> None:
        if self._java_job and self._java_job != "starting":
            self.java_cancel_btn.setEnabled(False)
            self.java_prog_text.setText("取り消しています…")
            self.ctl.call("POST", f"/jobs/{self._java_job}/cancel", on=lambda _d: None, on_err=lambda _e: None)

    def done(self, r: int) -> None:
        if self._java_job and self._java_job != "starting":
            self.ctl.unwatch_job(self._java_job, self._on_java_job)  # ダウンロードは裏で続く
        super().done(r)

    def _java_manual(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "java.exe を選択", "", "java (java.exe java);;すべて (*)")
        if not f:
            return
        j = probe(f)
        if j is None:
            self._show_error("選んだファイルはJavaとして動きませんでした。")
            return
        if self._java_required and j.major < self._java_required:
            self._show_error(f"このJavaは {j.major} です。Java {self._java_required} 以上を選んでください。")
            return
        self.l_java.addItem(f"Java {j.major} ・ {j.path}", {"path": j.path, "major": j.major})
        self.l_java.setCurrentIndex(self.l_java.count() - 1)
        self.c_java.setText("")
        self.java_note.hide()
        self._show_java_choice()

    # ---- 4. 確認 ----
    def _fill_summary(self) -> None:
        while self.summary.rowCount():
            self.summary.removeRow(0)
        mem = self.l_mem.value()
        rows = [
            ("種類", f"{'Java版' if self.edition == 'je' else '統合版'} ・ {TYPE_LABELS.get(self.server_type, self.server_type)}"),
            ("バージョン", "最新" if self.version == "latest" else str(self.version)),
            ("サーバー名", self.s_name.text().strip()),
        ]
        if self.prepare:
            rows.append(("用意のしかた", PREPARE_LABELS[self.prepare]))
        if self.server_type == "arclight" and self.arc_loader:
            rows.append(("ローダー", self.l_loader.currentText()))
        if not self._proxy():
            rows += [
                ("説明(MOTD)", self.s_motd.text().strip() or f"{self.s_name.text().strip()} (MCSM)"),
                ("最大人数", f"{self.s_players.value()}人"),
            ]
        k = self._kind()
        if k.runtime != "native":
            rows.append(("メモリ", f"{mem / 1024:g} GB" if mem % 512 == 0 and mem >= 1024 else f"{mem} MB"))
        if self._proxy():
            port = f"{k.default_port}(設定ファイルで変更)"
        elif k.props in ("bds", "pmmp"):
            port = f"{self.l_port.value()}(IPv6 {self.l_port6.value()})・UDP"
        else:
            port = str(self.l_port.value()) + ("・UDP" if k.protocol == "UDP" else "")
        rows.append(("ポート", port))
        if self.mode == "advanced" and k.runtime == "java":
            rows.append(("JVM引数", self.l_args.edit.text().strip() or "なし"))
        for k, val in rows:
            vl = label(val, None)
            vl.setWordWrap(True)
            self.summary.addRow(label(k, "Muted"), vl)

    # ---- 作成 ----
    def _create(self) -> None:
        k = self._kind()
        java = self.l_java.currentData() if self.l_java.count() and k.runtime == "java" else None
        if k.runtime == "java" and not java and not self._java_job:
            # 合う Java がないまま作ると起動できない → 作成を止めて、ダウンロードしてもらう
            if not self._ask_java_before_create():
                return
            java = self.l_java.currentData() if self.l_java.count() else None
            if not java:
                return
        mem = self.l_mem.value()
        body = {
            "name": self.s_name.text().strip(),
            "server_type": self.server_type,
            "version": self.version,
            "dir": None,
            "port": self.l_port.value(),
            "xms_mb": min(1024, mem),
            "xmx_mb": mem,
            "max_players": self.s_players.value(),
            "java_path": java["path"] if java else None,
            "java_major": java["major"] if java else None,
            "eula": self.eula.isChecked() or not self.eula_card.isVisibleTo(self),
            "port_v6": self.l_port6.value() if k.props in ("bds", "pmmp") else None,
            "motd": self.s_motd.text().strip(),
            "jvm_args": self.l_args.edit.text().split() if self.mode == "advanced" and k.runtime == "java" else [],
            "prepare": self.arc_loader if self.server_type == "arclight" else self.prepare,
        }
        self.next_btn.setEnabled(False)

        def started(d: dict) -> None:
            self.job_id = d["job"]["id"]
            self.created_name = body["name"]
            self._go(P_PROGRESS)
            self.on_job(d["job"])

        def failed(e: Exception) -> None:
            self.next_btn.setEnabled(True)
            msg = getattr(e, "message", str(e))
            code = getattr(e, "code", "")
            if code == "dir_exists":
                from PySide6.QtWidgets import QMessageBox

                box = QMessageBox(self)
                box.setWindowTitle("フォルダがすでにあります")
                box.setText("保存先のフォルダがすでにあります。\n\nどうしますか?")
                b_import = box.addButton("そのフォルダを取り込む", QMessageBox.ButtonRole.AcceptRole)
                box.addButton("別の名前にする", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                if box.clickedButton() is b_import:
                    self._import_existing(body)
                    return
                self._go(P_SERVER)
                self._show_error("別の名前にしてください。")
                return
            if code in ("bad_name", "dup_name", "dup_dir", "long_path"):
                self._go(P_SERVER)
            elif code in ("dup_port", "bad_port", "invalid"):
                self._go(P_LAUNCH)
            self._show_error(msg)

        self.ctl.call("POST", "/servers/create", body, on=started, on_err=failed)

    def _ask_java_before_create(self) -> bool:
        """作成を押したのに Java がない。ダウンロード(終わったら作成を続ける)か、自分で選ぶ。選べたら True。"""
        need = f"Java {self._java_required} 以上" if self._java_required else "Java"
        box = QMessageBox(self)
        box.setWindowTitle("Java がありません")
        box.setText("このままでは作成できません")
        size = f"(約{round(self._java_size / 1024**2)}MB)" if self._java_size >= 1024**2 else ""
        box.setInformativeText(
            f"このサーバー({TYPE_LABELS.get(self.server_type, self.server_type)})には {need} が必要ですが、PCに見つかりませんでした。\n"
            f"Java {self._java_major} をダウンロードしてから、そのまま作成を続けます。{size}"
        )
        b_dl = box.addButton("ダウンロードして作成", QMessageBox.ButtonRole.AcceptRole)
        b_pick = box.addButton("Java を選ぶ…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("戻る", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_dl)
        box.exec()
        if box.clickedButton() is b_dl:
            self._create_after_java = True
            self._download_java()
            return False
        if box.clickedButton() is b_pick:
            self._java_manual()
            return bool(self.l_java.count() and self.l_java.currentData())
        return False

    def _import_existing(self, body: dict) -> None:
        """作成をやめて、すでにあるフォルダをそのまま登録する。"""
        data = {
            "name": body["name"],
            "dir": body["dir"] or str(Path(self.defaults.get("servers_root") or "") / body["name"]),
            "java_path": body["java_path"] or "java",
            "xms_mb": body["xms_mb"],
            "xmx_mb": body["xmx_mb"],
        }

        def done(d: dict) -> None:
            self.created_name = d["server"]["name"]
            self.ctl.toast("既存のフォルダを取り込みました", 5000)
            self.accept()

        self.ctl.call("POST", "/servers", data, on=done, on_err=self._err)

    def on_job(self, job: dict) -> None:
        """メイン画面から、ジョブの進み具合が届く。"""
        if job.get("id") != self.job_id:
            return
        self.p_stage.setText(job["stage"])
        self.p_bar.setValue(int(job["percent"]))
        if job.get("build"):
            self.build_view.show_job(job, TYPE_LABELS.get(self.server_type, self.server_type), self.version or "")
            self.p_center.hide()
            self.heading.setText(f"{TYPE_LABELS.get(self.server_type, '')} {self.version} をビルドしています")
            if job["state"] == "running":
                self.cancel_btn.setText("ビルドを取り消す")
                self.cancel_btn.setObjectName("Danger")
                self.cancel_btn.style().unpolish(self.cancel_btn)
                self.cancel_btn.style().polish(self.cancel_btn)
                self.next_btn.setText("閉じる(裏で続ける)")
        state = job["state"]
        if state == "running":
            return
        self.build_view.finish(state)
        self.job_id = None if state != "done" else self.job_id
        self.p_bg.hide()
        self.heading.setText({"done": "完了", "error": "失敗", "cancelled": "取り消し"}.get(state, self.heading.text()))
        if state == "done":
            if self._icon_png and self.created_name:  # アイコンは作成のあとに保存する
                payload = {"png_base64": base64.b64encode(self._icon_png).decode()}
                self.ctl.call("POST", f"/servers/{self.created_name}/icon", payload, on=lambda _d: None, on_err=lambda _e: None)
            self.p_stage.setText("作成しました!")
            self.p_msg.setText("「閉じる」を押すと、サーバーの画面を開きます。続けて「起動」を押せば遊べます。")
            self.cancel_btn.hide()
            self.next_btn.setText("閉じる")
        elif state == "error" and job.get("code") == "mirror_missing":
            self.p_stage.setText("ミラーサイトにこのバージョンがありません")
            self.p_msg.setText(job.get("message", ""))
            self.cancel_btn.hide()
            self.next_btn.setText("閉じる")
            self.next_btn.setEnabled(True)
            self._mirror_missing()
            return
        elif state == "error":
            self.p_stage.setText("作成に失敗しました")
            self.p_msg.setText(job.get("message", ""))
            self.p_msg.setStyleSheet(f"color:{theme.DANGER}")
            self.cancel_btn.hide()
            self.next_btn.setText("閉じる")
        elif state == "cancelled":
            self.p_stage.setText("取り消しました")
            self.p_msg.setText("途中まで作ったファイルは片付けました。")
            self.cancel_btn.hide()
        self.next_btn.setEnabled(True)

    def _mirror_missing(self) -> None:
        """ミラーサイトにないとき: バージョンを選び直すか、ビルドするか。"""
        name = TYPE_LABELS.get(self.server_type, self.server_type)
        box = QMessageBox(self)
        box.setWindowTitle("ミラーサイトにこのバージョンがありません")
        box.setText(
            f"getbukkit.org から {name} {self.version} の jar を取得できませんでした。\nビルドすれば作れます(数分〜十数分かかります)。"
        )
        again = box.addButton("バージョンを選び直す", QMessageBox.ButtonRole.RejectRole)
        build = box.addButton("ビルドする", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(build)
        box.exec()
        self.heading.setText("サーバーを作成")
        self.p_msg.setStyleSheet("")
        self.p_msg.setText("")
        self.p_bg.show()
        self.cancel_btn.show()
        if box.clickedButton() is build:
            self.prepare = "build"
            self._go(P_CONFIRM)
            self._create()
        elif box.clickedButton() is again:
            self._go(P_LAUNCH)
        else:
            self._go(P_CONFIRM)

    def _cancel(self) -> None:
        if self.stack.currentIndex() == P_PROGRESS and self.job_id:
            self.ctl.call("POST", f"/jobs/{self.job_id}/cancel", on=lambda _d: None, on_err=lambda _e: None)
            self.cancel_btn.setEnabled(False)
            self.p_stage.setText("取り消しています…")
            return
        self.reject()
