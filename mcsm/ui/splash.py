"""起動中の小さな窓(何%まで進んだかを出す)。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from . import theme


class Splash(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("MCSM")
        self.setFixedSize(420, 170)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        box = QFrame()
        box.setObjectName("Splash")
        box.setStyleSheet(f"QFrame#Splash{{background:{theme.CARD}; border:1px solid {theme.LINE}; border-radius:14px}}")
        outer.addWidget(box)
        v = QVBoxLayout(box)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        top = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(theme.app_icon().pixmap(40, 40))
        title = QLabel("MCSM")
        title.setStyleSheet("font-size:20px; font-weight:bold; background:transparent")
        top.addWidget(icon)
        top.addWidget(title)
        top.addStretch(1)
        v.addLayout(top)
        self.stage = QLabel("起動しています")
        self.stage.setStyleSheet(f"color:{theme.MUTED}; background:transparent")
        v.addWidget(self.stage)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFormat("%p%")
        self.bar.setStyleSheet(
            f"QProgressBar{{background:{theme.BG}; border:1px solid {theme.LINE}; border-radius:8px; height:18px; text-align:center}}"
            f"QProgressBar::chunk{{background:{theme.ACCENT}; border-radius:7px}}"
        )
        v.addWidget(self.bar)
        self._value = 0

    def step(self, percent: int, text: str | None = None) -> None:
        """進み具合を出す。戻ることはない。"""
        self._value = max(self._value, min(100, int(percent)))
        self.bar.setValue(self._value)
        if text:
            self.stage.setText(text)
        QApplication.processEvents()

    def center(self) -> None:
        scr = QApplication.primaryScreen()
        if scr:
            g = scr.availableGeometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)
