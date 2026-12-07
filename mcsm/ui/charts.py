"""モニターの折れ線グラフ(QPainter で描く。外部ライブラリなし)。"""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from . import theme


def _nice_max(v: float) -> float:
    """目盛りがきりのよい数になる上限。"""
    if v <= 0:
        return 1.0
    for m in (1, 2, 2.5, 5, 10):
        for e in range(-1, 7):
            n = m * 10**e
            if n >= v:
                return float(n)
    return float(v)


def _hhmm(t: float, span: float) -> str:
    lt = time.localtime(t)
    return time.strftime("%H:%M:%S" if span <= 15 * 60 else "%H:%M", lt)


class LineChart(QWidget):
    """時刻と値の折れ線。上限(例: メモリの最大)を点線で出せる。カーソルを置くとその時刻の値。"""

    PAD_L, PAD_R, PAD_T, PAD_B = 56, 16, 14, 26

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(180)
        self.points: list[tuple[float, float | None]] = []  # (時刻, 値)。None は止まっていた間
        self.t0 = 0.0
        self.t1 = 1.0
        self.y_max: float | None = None  # 固定の上限(CPU 100% など)
        self.limit: float | None = None  # 点線(メモリの最大・TPS 20 など)
        self.limit_label = ""
        self.unit = ""
        self.fmt = lambda v: f"{v:.0f}"
        self.color = QColor(theme.ACCENT)
        self.empty_text = "まだ記録がありません"
        self._hover: QPointF | None = None

    def set_data(
        self,
        points: list[tuple[float, float | None]],
        t0: float,
        t1: float,
        *,
        y_max: float | None = None,
        limit: float | None = None,
        limit_label: str = "",
        unit: str = "",
        fmt=None,
        color: str | None = None,
        empty_text: str = "まだ記録がありません",
    ) -> None:
        self.points = points
        self.t0, self.t1 = t0, max(t1, t0 + 1)
        self.y_max, self.limit, self.limit_label, self.unit = y_max, limit, limit_label, unit
        self.fmt = fmt or (lambda v: f"{v:.0f}")
        self.color = QColor(color or theme.ACCENT)
        self.empty_text = empty_text
        self.update()

    # ---- 座標 ----
    def _top(self) -> float:
        vals = [v for _t, v in self.points if v is not None]
        if self.y_max is not None:
            return self.y_max
        hi = max([*vals, self.limit or 0, 1])
        return _nice_max(hi * 1.1)

    def _plot(self) -> QRectF:
        return QRectF(self.PAD_L, self.PAD_T, self.width() - self.PAD_L - self.PAD_R, self.height() - self.PAD_T - self.PAD_B)

    def _xy(self, r: QRectF, t: float, v: float, top: float) -> QPointF:
        x = r.left() + (t - self.t0) / (self.t1 - self.t0) * r.width()
        y = r.bottom() - min(v, top) / top * r.height()
        return QPointF(x, y)

    # ---- 描く ----
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot()
        top = self._top()
        muted = QColor(theme.MUTED)
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        # 横の目盛り(4本)
        for i in range(5):
            y = r.bottom() - r.height() * i / 4
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(muted)
            right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            p.drawText(QRectF(0, y - 9, self.PAD_L - 8, 18), right, self.fmt(top * i / 4))
        # 時刻(5つ)
        span = self.t1 - self.t0
        for i in range(5):
            t = self.t0 + span * i / 4
            x = r.left() + r.width() * i / 4
            al = Qt.AlignmentFlag.AlignLeft if i == 0 else Qt.AlignmentFlag.AlignRight if i == 4 else Qt.AlignmentFlag.AlignHCenter
            box = QRectF(x - (0 if i == 0 else 60 if i == 4 else 30), r.bottom() + 6, 60, 16)
            p.drawText(box, al | Qt.AlignmentFlag.AlignTop, _hhmm(t, span))
        # 上限の点線
        if self.limit:
            y = self._xy(r, self.t0, self.limit, top).y()
            pen = QPen(QColor(theme.WARN), 1, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            if self.limit_label:
                p.drawText(QRectF(r.right() - 220, y - 18, 216, 16), Qt.AlignmentFlag.AlignRight, self.limit_label)
        # 線(止まっていた間で途切れさせる)
        segs: list[list[QPointF]] = [[]]
        for t, v in self.points:
            if v is None:
                if segs[-1]:
                    segs.append([])
                continue
            segs[-1].append(self._xy(r, t, v, top))
        segs = [s for s in segs if s]
        if not segs:
            p.setPen(muted)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.empty_text)
            return
        for s in segs:
            if len(s) == 1:  # 1点だけ(記録が始まったばかり)は点で出す
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self.color)
                p.drawEllipse(s[0], 3.5, 3.5)
                continue
            path = QPainterPath(s[0])
            for pt in s[1:]:
                path.lineTo(pt)
            fill = QPainterPath(path)
            fill.lineTo(QPointF(s[-1].x(), r.bottom()))
            fill.lineTo(QPointF(s[0].x(), r.bottom()))
            fill.closeSubpath()
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            c1 = QColor(self.color)
            c1.setAlpha(70)
            c2 = QColor(self.color)
            c2.setAlpha(0)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.fillPath(fill, g)
            p.setPen(QPen(self.color, 2))
            p.drawPath(path)
        # カーソルの位置の値
        if self._hover is not None and r.contains(self._hover):
            t = self.t0 + (self._hover.x() - r.left()) / r.width() * span
            near = min(self.points, key=lambda tv: abs(tv[0] - t))
            if near[1] is not None:
                pt = self._xy(r, near[0], near[1], top)
                p.setPen(QPen(muted, 1, Qt.PenStyle.DotLine))
                p.drawLine(QPointF(pt.x(), r.top()), QPointF(pt.x(), r.bottom()))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self.color)
                p.drawEllipse(pt, 4, 4)
                text = f"{_hhmm(near[0], 0)}  {self.fmt(near[1])}{self.unit}"
                w = p.fontMetrics().horizontalAdvance(text) + 16
                bx = min(max(pt.x() - w / 2, r.left()), r.right() - w)
                box = QRectF(bx, r.top() + 2, w, 22)
                p.setBrush(QColor(theme.CARD))
                p.setPen(QPen(QColor(theme.LINE), 1))
                p.drawRoundedRect(box, 6, 6)
                p.setPen(QColor(theme.TEXT))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def mouseMoveEvent(self, e) -> None:
        self._hover = e.position()
        self.update()

    def leaveEvent(self, _e) -> None:
        self._hover = None
        self.update()
