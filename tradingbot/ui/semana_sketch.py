"""Vela semanal esquemática: el escenario más probable de la predicción semanal (skills/bias/semanal.py), dibujado.

Se abre desde el enlace «Ver vela» de la tarjeta de Bias. Muestra la semana anterior, la vela propuesta (apertura,
máximo, mínimo y cierre), las zonas donde la mitad de las semanas hace su máximo y su mínimo, los niveles de
referencia (máximos y mínimos de 4 semanas y NWOG) y el día en que se esperan los extremos.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout, QWidget

from . import theme

DAY_SHORT = ("Lun", "Mar", "Mié", "Jue", "Vie")


def _fmt(x: float) -> str:
    a = abs(x)
    return f"{x:.5f}" if a < 10 else f"{x:.3f}" if a < 100 else f"{x:.2f}"


class WeekSketch(QWidget):
    """Lienzo de la vela esquemática."""

    def __init__(self, fc, symbol: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.fc, self.symbol = fc, symbol
        self.setMinimumSize(760, 520)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt
        fc, k = self.fc, self.fc.sketch()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg, text, muted = QColor(theme.CHART_BG or "#0b0f17"), QColor(theme.TEXT or "#e6e9ef"), QColor(theme.MUTED or "#8a93a6")
        bull, bear = QColor(theme.BULL or "#26a69a"), QColor(theme.BEAR or "#ef5350")
        accent = QColor(theme.ACCENT or "#2979ff")
        p.fillRect(self.rect(), bg)
        W, H = self.width(), self.height()
        top, bottom, left, right = 56, 84, 18, 250
        hz, lz = fc.high_zone, fc.low_zone
        prices = [fc.pwh, fc.pwl, hz[0], hz[2], lz[0], lz[2], k.high, k.low, k.open]
        prices += [lv.price for lv in fc.levels if lz[2] - 0.3 * fc.mean_range <= lv.price <= hz[2] + 0.3 * fc.mean_range]
        hi, lo = max(prices), min(prices)
        pad = (hi - lo) * 0.06
        hi, lo = hi + pad, lo - pad

        def y(v: float) -> float:
            return top + (hi - v) / (hi - lo) * (H - top - bottom)

        plot_r = W - right
        # título
        p.setPen(text)
        p.setFont(QFont(p.font().family(), 13, QFont.Weight.Bold))
        p.drawText(QPointF(left, 24), f"Semana del {fc.week:%d/%m/%Y}{' · ' + self.symbol if self.symbol else ''} — "
                                      f"{k.scenario} ({k.probability:.0%})")
        p.setFont(QFont(p.font().family(), 9))
        p.setPen(muted)
        p.drawText(QPointF(left, 42), f"{fc.sides} · desde {'la apertura del domingo' if fc.week_open is not None else 'el cierre del viernes (sin abrir)'} "
                                      f"{_fmt(fc.anchor)} · esquema, no una orden")
        if fc.prev_text:
            p.drawText(QRectF(left, H - 52, W - 2 * left, 28), int(Qt.TextFlag.TextWordWrap), fc.prev_text)

        # zonas (la mitad de las semanas hace ahí su extremo)
        for zone, col, name in ((hz, bear, "Zona del máximo (50 % de las semanas)"), (lz, bull, "Zona del mínimo (50 % de las semanas)")):
            a, b = y(max(zone[0], zone[2])), y(min(zone[0], zone[2]))
            c = QColor(col)
            c.setAlpha(34)
            p.fillRect(QRectF(left, a, plot_r - left, b - a), c)
            c.setAlpha(150)
            p.setPen(QPen(c, 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(left, y(zone[1])), QPointF(plot_r, y(zone[1])))
            p.setPen(c)
            p.drawText(QPointF(left + 6, a + 13), name)

        # niveles de referencia: a la derecha, con nombre
        p.setFont(QFont(p.font().family(), 8))
        used: list[float] = []
        for lv in sorted(fc.levels, key=lambda lv: -lv.price):
            yy = y(lv.price)
            if not top - 4 <= yy <= H - bottom + 4:
                continue
            strong = lv.name in ("PWH", "PWL")
            col = QColor(text if strong else muted)
            col.setAlpha(220 if strong else 120)
            p.setPen(QPen(col, 1.4 if strong else 1, Qt.PenStyle.SolidLine if strong else Qt.PenStyle.DotLine))
            p.drawLine(QPointF(left, yy), QPointF(plot_r + 8, yy))
            ty = yy + 3
            while any(abs(ty - u) < 11 for u in used):
                ty += 11
            used.append(ty)
            p.setPen(col)
            p.drawText(QPointF(plot_r + 12, ty), f"{lv.name}  {_fmt(lv.price)}")

        # semana anterior (gris) y vela propuesta
        span = plot_r - left
        xs = [left + span * f for f in (0.18, 0.52)]
        self._candle(p, xs[0], fc.pwh, fc.pwl, fc.prev_open, fc.prev_close, y, muted, muted, 26, dim=True)
        p.setPen(muted)
        p.drawText(QPointF(xs[0] - 40, H - bottom + 18), "Semana anterior")
        up = k.close >= k.open
        col = bull if up else bear
        self._candle(p, xs[1], k.high, k.low, k.open, k.close, y, col, col, 34)
        p.setPen(text)
        p.setFont(QFont(p.font().family(), 9, QFont.Weight.Bold))
        p.drawText(QPointF(xs[1] - 46, H - bottom + 18), "Vela propuesta")

        # etiquetas de la vela propuesta: OHLC y días
        p.setFont(QFont(p.font().family(), 9))
        xl = xs[1] + 44
        for v, label in ((k.high, f"Máx. {_fmt(k.high)} · {DAY_SHORT[k.high_day]}{' · ' + k.high_level if k.high_level else ''}"),
                         (k.low, f"Mín. {_fmt(k.low)} · {DAY_SHORT[k.low_day]}{' · ' + k.low_level if k.low_level else ''}"),
                         (k.open, f"Apertura {_fmt(k.open)}"), (k.close, f"Cierre ≈ {_fmt(k.close)}")):
            p.setPen(accent if label.startswith(("Máx", "Mín")) else text)
            p.drawText(QPointF(xl, y(v) + 4), label)

        # línea de tiempo con el orden de los extremos
        first = "mín" if k.low_day < k.high_day or (k.low_day == k.high_day and up) else "máx"
        p.setPen(muted)
        p.drawText(QPointF(left, H - 10),
                   f"Lente: manipulación lun-mié ({'mínimo' if first == 'mín' else 'máximo'} el {DAY_SHORT[k.low_day if first == 'mín' else k.high_day]}) "
                   f"→ explosión / MMM {'alcista' if up else 'bajista'} en D1-H4 mié-vie ({'máximo' if first == 'mín' else 'mínimo'} el "
                   f"{DAY_SHORT[k.high_day if first == 'mín' else k.low_day]}) · la dirección no tiene ventaja estadística")
        p.end()

    @staticmethod
    def _candle(p: QPainter, x: float, h: float, l: float, o: float, c: float, y, line: QColor, fill: QColor, half: float,
                dim: bool = False) -> None:
        pen = QColor(line)
        body = QColor(fill)
        if dim:
            pen.setAlpha(140)
            body.setAlpha(60)
        p.setPen(QPen(pen, 2.4))
        p.drawLine(QPointF(x, y(h)), QPointF(x, y(l)))
        top, bot = y(max(o, c)), y(min(o, c))
        p.setBrush(body)
        p.drawRect(QRectF(x - half, top, 2 * half, max(bot - top, 2)))
        p.setBrush(Qt.BrushStyle.NoBrush)


class WeekSketchDialog(QDialog):
    def __init__(self, fc, symbol: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Vela semanal propuesta · {symbol}")
        lay = QVBoxLayout(self)
        self.sketch = WeekSketch(fc, symbol)
        lay.addWidget(self.sketch, 1)
        why = QLabel(fc.reason)
        why.setWordWrap(True)
        why.setObjectName("BiasDetail")
        why.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(why)
        self.resize(820, 700)
