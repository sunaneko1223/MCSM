"""見た目(ダーク基調+緑のアクセント)。色は画面デザイン案(案E)に合わせる。"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ASSETS = Path(__file__).parent / "assets"

BG = "#0f1115"
PANEL = "#15181e"
CARD = "#1b1f27"
LINE = "#262b35"
BORDER = "#3a4150"
TEXT = "#e6e8ec"
MUTED = "#aab3c2"  # 補助の文字(暗すぎると読みにくいので少し明るめ)
ACCENT = "#34d399"
WARN = "#fbbf24"
DANGER = "#f87171"

STATE_STYLE = {
    # 状態: (文字色, 背景色)
    "STOPPED": ("#b4bcc8", "#2a2f3a"),
    "STARTING": (WARN, "rgba(251,191,36,0.14)"),
    "RUNNING": (ACCENT, "rgba(52,211,153,0.14)"),
    "STOPPING": (WARN, "rgba(251,191,36,0.14)"),
    "CRASHED": (DANGER, "rgba(248,113,113,0.14)"),
    "ORPHAN": (WARN, "rgba(251,191,36,0.14)"),
}
MCSM_COLOR = "#60a5fa"  # MCSM自身のメッセージ(サーバーのログと見分ける)
LEVEL_COLORS = {"WARN": WARN, "ERROR": DANGER, "FATAL": DANGER, "MCSM": MCSM_COLOR}

_BASE_QSS = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-family: "Yu Gothic UI", "Meiryo UI", "Noto Sans JP", sans-serif; font-size: 10pt; }}
QToolTip {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 8px; }}
#TopBar, #TopTools, #Rail, #Sidebar {{ background: {PANEL}; }}
#Sidebar {{ border-right: 1px solid {LINE}; }}
QPushButton#NavBtn {{ background: transparent; border: none; border-radius: 8px; text-align: left; padding: 9px 12px;
    color: {MUTED}; font-size: 10.5pt; }}
QPushButton#NavBtn:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#NavBtn:checked {{ background: #232934; color: {TEXT}; font-weight: bold; border-left: 3px solid {ACCENT}; }}
QMenuBar {{ background: {PANEL}; color: {TEXT}; padding: 2px 6px; }}
QMenuBar::item {{ background: transparent; padding: 5px 12px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: {CARD}; }}
QPushButton#RunBtn {{ min-width: 96px; font-weight: bold; }}

QPushButton#Danger {{ color: {DANGER}; border-color: rgba(248,113,113,0.45); }}
QPushButton#Danger:hover {{ background: rgba(248,113,113,0.12); }}
QPushButton#Danger:disabled {{ color: #6b7280; border-color: {LINE}; }}
#TopBar {{ border-bottom: 1px solid {LINE}; }}
#TopTools {{ border-right: 1px solid {LINE}; }}
#Rail {{ border-right: 1px solid {LINE}; }}
QToolButton#RailBtn {{ background: transparent; border: none; border-radius: 10px; }}
QToolButton#RailBtn:hover {{ background: {CARD}; }}
QToolButton#RailBtn:checked {{ background: #243040; }}
QToolButton#ToolBtn {{ background: transparent; border: none; border-radius: 8px; }}
QToolButton#ToolBtn:hover {{ background: {CARD}; }}
QToolButton#ToolBtn:disabled {{ background: transparent; }}

QPushButton {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 8px 18px; min-height: 22px; }}
QPushButton:hover {{ border-color: #5a6372; }}
QPushButton:disabled {{ color: #6b7280; background: #1a1d23; border-color: {LINE}; }}
QPushButton#Primary {{ background: {ACCENT}; color: #06210f; border: none; font-weight: bold; }}
QPushButton#Primary:hover {{ background: #4ee39a; }}
QPushButton#Primary:disabled {{ background: #23272f; color: #6b7280; }}
QPushButton#Link {{ background: transparent; border: none; color: {ACCENT}; padding: 2px 4px; min-height: 0; }}
QToolButton#More {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; font-size: 14pt; }}
QToolButton#More::menu-indicator {{ image: none; }}
QToolButton#MoreText {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 14px; }}
QToolButton#MoreText:hover {{ background: #232833; }}
QToolButton#MoreText::menu-indicator {{ image: none; }}

QFrame#ServerTab {{ background: transparent; border: none; border-top-left-radius: 8px; border-top-right-radius: 8px;
    margin-bottom: 4px; }}
QFrame#ServerTab:hover {{ background: #20262f; }}
QFrame#ServerTab[selected="true"] {{ background: {BG}; margin-bottom: 0; padding-bottom: 4px; }}
QLabel#ServerTabName {{ font-size: 12pt; font-weight: bold; color: {MUTED}; background: transparent; }}
QFrame#ServerTab[selected="true"] QLabel#ServerTabName {{ color: #ffffff; }}
QToolButton#TabClose {{ background: transparent; border: none; color: {MUTED}; font-size: 13pt; padding: 0 6px; border-radius: 4px; }}
QToolButton#TabClose:hover {{ background: #2f3542; color: #ffffff; }}
QTabBar#ServerTabs {{ background: transparent; }}
QTabBar#ServerTabs::tab {{ background: transparent; color: {MUTED}; padding: 8px 14px; margin-right: 2px;
    border: 1px solid transparent; border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QTabBar#ServerTabs::tab:selected {{ background: {BG}; color: #ffffff; border-color: {LINE}; border-bottom-color: {BG}; }}
QTabBar#ServerTabs::tab:hover:!selected {{ color: {TEXT}; }}
QTabBar#ServerTabs::close-button {{ image: url({ASSETS.as_posix()}/close.svg); subcontrol-position: right; margin-left: 6px;
    width: 14px; height: 14px; border-radius: 4px; }}
QTabBar#ServerTabs::close-button:hover {{ image: url({ASSETS.as_posix()}/close-hover.svg); background: #2f3542; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {LINE}; top: -1px; }}
QTabWidget::tab-bar {{ left: 0px; }}
QTabWidget > QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 10px 16px; border: none;
    border-bottom: 2px solid transparent; }}
QTabWidget > QTabBar::tab:selected {{ color: #ffffff; border-bottom: 2px solid {ACCENT}; }}
QTabWidget > QTabBar::tab:disabled {{ color: #4b5260; }}

QFrame#Card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#SetPanel {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#Fold {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#Fold QWidget {{ background: transparent; }}
QFrame#Fold QPushButton {{ background: {CARD}; }}
QFrame#Fold QPushButton#Primary {{ background: {ACCENT}; color: #06210f; }}
QFrame#Fold QPushButton#Primary:hover {{ background: #4ee39a; }}
QToolButton#FoldHead {{ border: none; font-size: 15px; font-weight: 600; padding: 4px 0; }}
QFrame#SetPanel QWidget {{ background: transparent; }}
QFrame#SetPanel QPushButton {{ background: {CARD}; }}
QFrame#SetPanel QPushButton#Primary {{ background: {ACCENT}; color: #06210f; }}
QFrame#SetPanel QPushButton#Primary:hover {{ background: #4ee39a; }}
QFrame#SetPanel QPushButton#Primary:disabled {{ background: #23272f; color: #6b7280; }}
QFrame#SetLine, QFrame#VLine {{ background: {LINE}; border: none; }}
QLabel#RowTitle {{ font-size: 11pt; font-weight: bold; }}
QLabel#RowDesc {{ color: {MUTED}; }}
QFrame#SetPanel QLabel#Soon {{ color: {MUTED}; background: {LINE}; border-radius: 6px; padding: 2px 8px; font-size: 8.5pt; }}
QPushButton#SetNav {{ background: transparent; border: none; border-radius: 8px; text-align: left; padding: 10px 14px;
    color: {MUTED}; font-size: 10.5pt; }}
QPushButton#SubTab {{ background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
    padding: 8px 16px; color: {MUTED}; }}
QPushButton#SubTab:checked {{ color: {TEXT}; font-weight: bold; border-bottom: 2px solid {ACCENT}; }}
QPushButton#SubTab:disabled {{ color: #5b6270; }}
QFrame#ClientCard {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#ClientCard QLabel {{ background: transparent; }}
QFrame#Pick {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#Pick[sel="true"] {{ border: 2px solid {ACCENT}; }}
QFrame#Pick QLabel, QFrame#Pick QRadioButton {{ background: transparent; }}
QPushButton#DaySeg {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 0; padding: 6px 0; min-width: 40px; }}
QPushButton#DaySeg:checked {{ background: rgba(52,211,153,0.16); color: {ACCENT}; border-color: {ACCENT}; font-weight: bold; }}
QPushButton#KindSeg {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 8px; padding: 8px 14px; }}
QPushButton#KindSeg:checked {{ background: rgba(52,211,153,0.16); color: {ACCENT}; border-color: {ACCENT}; font-weight: bold; }}
QPushButton#SetNav:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#SetNav:checked {{ background: rgba(52,211,153,0.10); color: {ACCENT}; font-weight: bold;
    border-left: 3px solid {ACCENT}; }}
QFrame#Card QLabel, QFrame#Card QWidget {{ background: transparent; }}
QFrame#Card QPushButton {{ background: {CARD}; }}
QFrame#Card QPushButton#Primary {{ background: {ACCENT}; color: #06210f; }}
QFrame#Card QPushButton#Primary:hover {{ background: #4ee39a; }}
QFrame#Card QPushButton#Primary:disabled {{ background: #23272f; color: #6b7280; }}
QFrame#PluginCard {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#PluginCard:hover {{ border-color: {BORDER}; }}
QFrame#PluginCard[selected="true"] {{ border-color: {ACCENT}; }}
QFrame#PluginCard QLabel, QFrame#PluginCard QWidget#SwitchBox {{ background: transparent; border: none; }}
QLabel#PluginName {{ font-weight: bold; background: transparent; }}
QFrame#PluginCard[off="true"] QLabel#PluginName {{ color: {MUTED}; }}
QPushButton#TypeCard {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; text-align: left; }}
QPushButton#TypeCard:hover {{ border-color: {BORDER}; }}
QPushButton#TypeCard:checked {{ border: 2px solid {ACCENT}; background: rgba(52,211,153,0.08); }}
QPushButton#TypeCard:disabled {{ background: {PANEL}; }}
QPushButton#ModeCard {{ text-align: left; padding: 16px 18px; font-size: 11pt; }}
QFrame#TabBody {{ background: {CARD}; border: 1px solid {LINE}; border-top-left-radius: 0; border-top-right-radius: 8px;
    border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }}
QFrame#ServerCard QLabel, QFrame#TabBody QLabel {{ background: transparent; }}
QFrame#ServerCard {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#ServerCard:hover {{ border-color: {ACCENT}; }}
QPushButton#ViewSeg {{ padding: 6px 12px; min-width: 20px; font-size: 13pt; border-radius: 0; }}
QPushButton#ViewSeg[pos="left"] {{ border-top-left-radius: 8px; border-bottom-left-radius: 8px; }}
QPushButton#ViewSeg[pos="right"] {{ border-top-right-radius: 8px; border-bottom-right-radius: 8px; border-left: none; }}
QPushButton#ViewSeg:checked {{ color: {ACCENT}; border-color: {ACCENT}; background: rgba(52,211,153,0.14); }}
QPushButton#ListTab {{ background: {PANEL}; color: {MUTED}; border: 1px solid {LINE}; border-bottom: none;
    border-top-left-radius: 8px; border-top-right-radius: 8px; border-bottom-left-radius: 0; border-bottom-right-radius: 0;
    padding: 8px 20px; min-height: 0; }}
QPushButton#ListTab:hover:!checked {{ color: {TEXT}; background: {CARD}; }}
QPushButton#ListTab:checked {{ background: {CARD}; color: #ffffff; font-weight: bold; border-top: 2px solid {ACCENT}; }}
QListWidget#TabbedList {{ background: {CARD}; border: 1px solid {LINE}; border-top-left-radius: 0; border-top-right-radius: 8px;
    border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; padding: 6px; }}
QListWidget::item:selected {{ background: rgba(52,211,153,0.16); color: #e5e7eb; border-left: 3px solid {ACCENT}; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Title {{ font-size: 18pt; font-weight: bold; }}
QLabel#H2 {{ font-size: 11pt; font-weight: bold; }}
QLabel#Big {{ font-size: 18pt; font-weight: bold; }}
QLabel#Notice {{ color: {WARN}; background: rgba(251,191,36,0.10); border-radius: 8px; padding: 8px 12px; }}

QLineEdit {{ background: #13161c; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 10px; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit:disabled {{ color: #6b7280; border-color: {LINE}; }}
QSpinBox {{ background: #13161c; border: 1px solid {BORDER}; border-radius: 8px; padding: 5px 8px; }}

QPlainTextEdit#Console, QPlainTextEdit#MiniLog {{ background: #0b0d11; color: #d6dbe3;
    border: 1px solid {LINE}; border-radius: 10px; padding: 6px;
    font-family: "Cascadia Mono", Consolas, "JetBrains Mono", "MS Gothic", monospace; font-size: 10pt; }}

QTableWidget {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; gridline-color: transparent;
    selection-background-color: #243040; }}
QTableWidget::item {{ border-top: 1px solid {LINE}; padding: 6px; }}
QHeaderView::section {{ background: {CARD}; color: {MUTED}; border: none; padding: 10px 8px; font-size: 9pt; }}

QRadioButton, QCheckBox {{ spacing: 8px; background: transparent; }}
QRadioButton::indicator, QCheckBox::indicator {{ width: 16px; height: 16px; border: 2px solid #5a6372; background: #13161c; }}
QRadioButton::indicator {{ border-radius: 10px; }}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator:checked {{ border-color: {ACCENT};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 {ACCENT}, stop:0.5 {ACCENT}, stop:0.56 #13161c, stop:1 #13161c); }}
QCheckBox::indicator:checked {{ border-color: {ACCENT}; background: {ACCENT}; }}
QRadioButton::indicator:hover, QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QToolButton#PresetBtn {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 7px 14px; font-weight: bold; }}
QToolButton#PresetBtn:hover {{ border-color: {ACCENT}; }}
QToolButton#PresetBtn::menu-indicator {{ image: none; width: 0; }}
QFrame#FieldFrame {{ background: #13161c; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#FieldFrame QLineEdit#Bare {{ border: none; background: transparent; }}
QFrame#FieldFrame QComboBox#Bare {{ border: none; border-left: 1px solid {LINE}; border-radius: 0; background: transparent; }}
QFrame#FieldFrame QToolButton#Bare {{ border: none; border-left: 1px solid {LINE}; background: transparent; color: {MUTED};
    padding: 4px 12px; font-size: 12pt; }}
QFrame#FieldFrame QToolButton#Bare::menu-indicator {{ image: none; width: 0; }}
QComboBox {{ background: #13161c; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 10px; }}
QComboBox:disabled {{ color: #6b7280; border-color: {LINE}; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER}; selection-background-color: #243040; }}
QMenu {{ background: {CARD}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 8px 24px 8px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: #243040; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: #2f3542; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: #2f3542; border-radius: 5px; }}
QMessageBox QPushButton {{ min-width: 80px; }}
QSlider::groove:horizontal {{ background: {LINE}; height: 4px; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
"""

QSS = _BASE_QSS  # 見た目の設定(カスタマイズ)は apply() で作り直す

# ---- カスタマイズ(テーマ・アクセントカラー・背景画像・フォント・文字の大きさ)----
DARK_ACCENT = "#34d399"
INSET = "#13161c"  # 一覧などの、カードより一段暗い下地
# ライトのときの置きかえ(ダークの色 → ライトの色)。コンソールは見やすいのでダークのまま
_LIGHT = {
    "#0f1115": "#f4f5f7", "#15181e": "#eceef2", "#1b1f27": "#ffffff", "#262b35": "#e1e4ea", "#3a4150": "#c9ced8",
    "#e6e8ec": "#1b1e25", "#aab3c2": "#5b6270", "#13161c": "#eef0f3", "#2f3542": "#c3c8d1", "#243040": "#dde5f0",
    "#23272f": "#e9ecf1", "#232934": "#e3e7ee", "#232833": "#e6e9ef", "#20262f": "#eceff3", "#1a1d23": "#f6f7f9",
    "#6b7280": "#8b93a1", "#5a6372": "#a7aeba", "#4b5260": "#b6bcc7", "#5b6270": "#a7aeba", "#ffffff": "#111318",
    "#e5e7eb": "#111318", "#fbbf24": "#b45309", "#f87171": "#dc2626", "#b4bcc8": "#4b5260", "#2a2f3a": "#e6e9ef",
    "#3a414d": "#c9ced8",
}  # fmt: skip
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_PT = re.compile(r"(\d+(?:\.\d+)?)pt")
_DARK_CONST = {}


def _rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _lum(h: str) -> float:
    def ch(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = _rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(h: str, other: str, t: float) -> str:
    a, b = _rgb(h), _rgb(other)
    r, g, b2 = (round(x + (y - x) * t) for x, y in zip(a, b, strict=True))
    return f"#{r:02x}{g:02x}{b2:02x}"


def accent_for(accent: str, light: bool) -> str:
    """ライトのときは、白の上で文字が読める濃さ(4.5:1)まで暗くする。ダークは暗い下地で読める明るさに。"""
    a = accent.lower()
    if light:
        for _ in range(20):
            if contrast(a, "#ffffff") >= 4.5:
                break
            a = _mix(a, "#000000", 0.08)
        return a
    for _ in range(20):
        if contrast(a, "#0f1115") >= 4.5:
            break
        a = _mix(a, "#ffffff", 0.08)
    return a


def apply(mode: str = "dark", accent: str = DARK_ACCENT, font: str = "", scale: float = 1.0, background: bool = False) -> str:
    """見た目を作り直す。色の定数(BG など)も変えるので、これから作る部品にも効く。QSS を返す。"""
    global QSS, BG, PANEL, CARD, LINE, BORDER, TEXT, MUTED, ACCENT, WARN, DANGER, INSET, LEVEL_COLORS
    light = mode == "light"
    if not _DARK_CONST:
        _DARK_CONST.update(
            BG=BG, PANEL=PANEL, CARD=CARD, LINE=LINE, BORDER=BORDER, TEXT=TEXT, MUTED=MUTED, WARN=WARN, DANGER=DANGER, INSET=INSET
        )
    acc = accent_for(accent or DARK_ACCENT, light)
    hover = "#4ee39a" if acc == DARK_ACCENT else _mix(acc, "#ffffff" if not light else "#000000", 0.18)
    on_acc = "#ffffff" if light else ("#06210f" if contrast(acc, "#06210f") >= 4.5 else "#000000")
    table = dict(_LIGHT) if light else {}
    table.update({"#34d399": acc, "#4ee39a": hover, "#06210f": on_acc})

    def sub(m: re.Match) -> str:
        return table.get(m.group(0).lower(), m.group(0))

    r, g, b = _rgb(acc)
    q = _HEX.sub(sub, _BASE_QSS).replace("rgba(52,211,153", f"rgba({r},{g},{b}")
    if font:
        q = q.replace('font-family: "Yu Gothic UI", "Meiryo UI"', f'font-family: "{font}", "Yu Gothic UI", "Meiryo UI"', 1)
    if abs(scale - 1.0) > 0.01:
        q = _PT.sub(lambda m: f"{round(float(m.group(1)) * scale, 1)}pt", q)
    for k, v in _DARK_CONST.items():
        globals()[k] = table.get(v.lower(), v)
    ACCENT = acc
    LEVEL_COLORS = {"WARN": WARN, "ERROR": DANGER, "FATAL": DANGER, "MCSM": MCSM_COLOR}
    STATE_STYLE.update(
        {
            "STOPPED": (table.get("#b4bcc8", "#b4bcc8"), table.get("#2a2f3a", "#2a2f3a")),
            "STARTING": (WARN, "rgba(251,191,36,0.14)"),
            "RUNNING": (ACCENT, f"rgba({r},{g},{b},0.14)"),
            "STOPPING": (WARN, "rgba(251,191,36,0.14)"),
            "CRASHED": (DANGER, "rgba(248,113,113,0.14)"),
            "ORPHAN": (WARN, "rgba(251,191,36,0.14)"),
        }
    )
    if background:  # 画面全体の後ろに画像: 窓の中の下地を透かして、カードなどは少し透ける色に
        base = BG
        pr, pg, pb = _rgb(PANEL)
        cr, cg, cb = _rgb(CARD)
        q += (
            f"\nQMainWindow QWidget {{ background: transparent; }}"
            f"\n#TopBar, #TopTools, #Rail, #Sidebar, QMenuBar {{ background: rgba({pr},{pg},{pb},0.78); }}"
            f"\nQFrame#Card, QFrame#SetPanel, QFrame#ClientCard {{ background: rgba({cr},{cg},{cb},0.86); }}"
            f"\nQLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QListWidget, QTreeWidget, QTableWidget {{ background: {CARD}; }}"
            f"\nQDialog, QMessageBox, QMenu, QToolTip, QComboBox QAbstractItemView {{ background: {base}; }}"
        )
    QSS = q
    return q


# アイコン(線で描くSVG。色は呼び出し時に指定)
SVG = {
    "list": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/>'
    '<rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "server": '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/>'
    '<path d="M7 7.5h.01M7 16.5h.01"/>',
    "java": '<path d="M5 10h12v5a5 5 0 0 1-5 5h-2a5 5 0 0 1-5-5z"/><path d="M17 11h2a2 2 0 0 1 0 4h-2M9 3v4M13 3v4"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1'
    'M4.9 19.1L7 17M17 7l2.1-2.1"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "import": '<path d="M12 3v12M7 10l5 5 5-5M4 19h16"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4-4"/>',
}


def _pixmap(name: str, color: str, size: int) -> QPixmap:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{SVG[name]}</svg>'
    )
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def icon(name: str, color: str = MUTED, active: str = ACCENT, size: int = 40) -> QIcon:
    """通常は灰色、選択中(checked)は緑、無効は暗い灰色のアイコン。"""
    ic = QIcon()
    ic.addPixmap(_pixmap(name, color, size), QIcon.Mode.Normal, QIcon.State.Off)
    ic.addPixmap(_pixmap(name, active, size), QIcon.Mode.Normal, QIcon.State.On)
    ic.addPixmap(_pixmap(name, "#4b5260", size), QIcon.Mode.Disabled, QIcon.State.Off)
    return ic


def app_icon() -> QIcon:
    """MCSMのアイコン。.ico は 16〜256px が入っているので、タスクバーの大きさでもきれいに出る。"""
    ic = QIcon(str(ASSETS / "icon.ico"))
    if ic.isNull() or not ic.availableSizes():
        ic = QIcon(str(ASSETS / "icon.png"))
    return ic


def set_native_icon(win) -> None:
    """Windows: タスクバー・Alt+Tab のアイコンを .ico から直接設定する(Qtの設定だけでは出ないことがあるため)。"""
    import os

    if os.name != "nt":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        hwnd = ctypes.c_void_p(int(win.winId()))
        path = str(ASSETS / "icon.ico")
        for kind, metric in ((1, 11), (0, 49)):  # ICON_BIG=SM_CXICON, ICON_SMALL=SM_CXSMICON
            size = user32.GetSystemMetrics(metric)
            h = user32.LoadImageW(None, path, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if h:
                user32.SendMessageW(hwnd, 0x80, ctypes.c_void_p(kind), ctypes.c_void_p(h))  # WM_SETICON
    except (AttributeError, OSError, ValueError):
        pass


def pill_style(state: str) -> str:
    fg, bg = STATE_STYLE.get(state, (TEXT, CARD))
    return f"color:{fg}; background:{bg}; border-radius:11px; padding:3px 12px; font-weight:bold;"
