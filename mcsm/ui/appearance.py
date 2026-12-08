"""見た目の設定(アプリ設定 › カスタマイズ。PC版だけ)。%APPDATA%\\MCSM\\appearance.json に置く。

テーマ(ダーク / ライト / Windows に合わせる)・アクセントカラー・背景画像(暗さ・ぼかし)・フォント・文字の大きさ。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..core.paths import app_data_dir
from . import theme

DEFAULT = {"theme": "dark", "accent": theme.DARK_ACCENT, "background": "", "dim": 55, "blur": 6, "font": "", "size": "normal"}
THEMES = (("dark", "ダーク"), ("light", "ライト"), ("system", "Windows に合わせる"))
ACCENTS = (
    ("グリーン", "#34d399"),
    ("ブルー", "#60a5fa"),
    ("パープル", "#a78bfa"),
    ("ピンク", "#f472b6"),
    ("オレンジ", "#fb923c"),
    ("イエロー", "#facc15"),
    ("シアン", "#22d3ee"),
)
SIZES = (("small", "小", 0.9), ("normal", "標準", 1.0), ("large", "大", 1.12), ("xlarge", "特大", 1.25))


def path() -> Path:
    return app_data_dir() / "appearance.json"


def load() -> dict:
    cfg = dict(DEFAULT)
    try:
        d = json.loads(path().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            cfg.update({k: d[k] for k in DEFAULT if k in d})
    except (OSError, ValueError):
        pass
    if cfg["background"] and not Path(cfg["background"]).is_file():
        cfg["background"] = ""
    return cfg


def save(cfg: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({k: cfg.get(k, v) for k, v in DEFAULT.items()}, ensure_ascii=False, indent=1), encoding="utf-8")


def copy_background(src: str) -> str:
    """選んだ画像を設定フォルダに写す(元の画像を動かしても消えないように)。"""
    s = Path(src)
    dest = app_data_dir() / f"background{s.suffix.lower()}"
    for old in app_data_dir().glob("background.*"):
        if old != dest:
            old.unlink(missing_ok=True)
    shutil.copyfile(s, dest)
    return str(dest)


def mode_of(cfg: dict) -> str:
    """dark / light(「Windows に合わせる」は今の Windows の設定)。"""
    if cfg.get("theme") != "system":
        return "light" if cfg.get("theme") == "light" else "dark"
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        return "light" if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light else "dark"
    except Exception:
        return "dark"


def scale_of(cfg: dict) -> float:
    return next((s for k, _l, s in SIZES if k == cfg.get("size")), 1.0)


def apply(app, cfg: dict, window=None) -> None:
    """アプリ全体の見た目を変える(すぐ反映)。

    起動のときはアプリ全体(app)に QSS を入れる。動いている間に変えるときは window を渡す:
    アプリ全体に入れ直すと、すべての部品と内部の仕組みを作り直すので Windows ではとても重い
    (数秒止まる)。窓とその中の部品だけに入れれば数分の1で済む。親のない窓(トレイのメニューなど)
    にも同じものを入れる。
    """
    q = theme.apply(mode_of(cfg), cfg.get("accent") or theme.DARK_ACCENT, cfg.get("font") or "", scale_of(cfg), bool(cfg.get("background")))
    if window is None:
        if app is not None and app.styleSheet() != q:  # 同じなら塗り直さない
            app.setStyleSheet(q)
        return
    targets = [window]
    if app is not None:
        targets += [w for w in app.topLevelWidgets() if w is not window and w.parentWidget() is None]
    for w in targets:
        cur = w.styleSheet() or (app.styleSheet() if app is not None else "")
        if cur != q:
            w.setStyleSheet(q)
