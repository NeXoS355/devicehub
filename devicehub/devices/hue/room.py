"""Raumleiste: das Bild in Zonen, gefärbt wie gerade gestreamt, und darunter je Lampe,
welchen Teil davon sie liest – die Abbildung wird gezeigt, nicht beschrieben (wie in der TUI).

Die Lage der Markierungen und die Schattierung kommen aus huesync.zones – dieselbe
Rechnung, die auch den Stream bestimmt.
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from huesync import zones

from ...ui.theme import EDGE, INK, MUTED, PANEL, TEXT, font


def _rgb8(c) -> QColor:
    return QColor(*(max(0, min(255, int(v))) for v in c[:3]))


def _rgb16(c) -> QColor:
    return QColor(*(max(0, min(255, int(v) >> 8)) for v in c[:3]))


class RoomStrip(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.positions: dict[int, tuple[float, float]] = {}
        self.names: dict[int, str] = {}
        self.mapping = None
        self.grid: list = []
        self.colors: dict[int, tuple] = {}
        self.streaming = False
        self.music_only = False
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Raumleiste: welche Lampe welchen Bildteil liest")

    def sizeHint(self) -> QSize:
        rows = self.mapping.rows if self.mapping else 1
        strip = 56 if rows == 1 else 44 + 18 * rows
        return QSize(640, strip + 14 + 52 * max(1, len(self.positions)))

    def set_layout(self, positions, names, mapping) -> None:
        self.positions, self.names, self.mapping = dict(positions), dict(names), mapping
        self.setMinimumHeight(self.sizeHint().height())
        self.update()

    def set_live(self, live, streaming: bool, music_only: bool) -> None:
        self.grid = list(live.grid) if live.cols else []
        self.colors = dict(zip(live.channels, live.colors))
        self.streaming, self.music_only = streaming, music_only
        self.update()

    # ---------------------------------------------------- Zeichnen
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        m = self.mapping
        if m is None or not self.positions:
            p.setPen(QColor(MUTED))
            p.setFont(font(13))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Kein Entertainment-Bereich mit Lampen")
            p.end()
            return
        w = self.width()
        strip = QRectF(0, 0, w, 56 if m.rows == 1 else 44 + 18 * m.rows)
        cell_w, cell_h = strip.width() / m.cols, strip.height() / m.rows

        # Bild in Zonen: gestreamte Zonenfarben, sonst leere Fächer (auf die runden Ecken zugeschnitten)
        clip = QPainterPath()
        clip.addRoundedRect(strip.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        p.save()
        p.setClipPath(clip)
        for r in range(m.rows):
            for c in range(m.cols):
                cell = QRectF(strip.x() + c * cell_w, strip.y() + r * cell_h, cell_w, cell_h)
                i = r * m.cols + c
                if self.grid and i < len(self.grid):
                    p.fillRect(cell, _rgb8(self.grid[i]))
                else:
                    p.fillRect(cell, QColor(INK))
                p.setPen(QPen(QColor(PANEL), 1))
                p.drawRect(cell)
        p.restore()
        p.setPen(QPen(QColor(EDGE), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(strip.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        if self.music_only:
            p.setPen(QColor(MUTED))
            p.setFont(font(13))
            p.drawText(strip, Qt.AlignmentFlag.AlignCenter, "Musik ohne Bildschirm: Warmweiß, Helligkeit aus der Musik")

        # Je Lampe: Abtastpunkt im Bild, Gewichtung über die Spalten, Farbe, Name
        centers = zones.sample_centers(self.positions, m.spread)
        weights = zones.channel_weights(self.positions, m.cols, m.rows, blend=m.blend, mode=m.mode,
                                        flip_y=m.flip_y, spread=m.spread)
        y = strip.bottom() + 14
        row_h = 52
        for ch in sorted(self.positions):
            cx, cy = centers[ch]
            px = strip.x() + (cx + 1) / 2 * strip.width()
            py = strip.y() + ((-cy if m.flip_y else cy) + 1) / 2 * strip.height() if m.rows > 1 else strip.center().y()
            sent = self.colors.get(ch)
            swatch = _rgb16(sent) if sent else QColor(EDGE)

            # Gewichtung je Spalte (über die Zeilen summiert) – dicht, wo die Lampe am meisten liest
            wts = weights.get(ch, [])
            col_w = [sum(wts[r * m.cols + c] for r in range(m.rows) if r * m.cols + c < len(wts))
                     for c in range(m.cols)]
            top = max(col_w) or 1.0
            bar = QRectF(strip.x(), y + 26, strip.width(), 8)
            for c, wv in enumerate(col_w):
                a = wv / top
                if a > 0.02:
                    col = QColor(TEXT)
                    col.setAlphaF(0.12 + 0.6 * a)
                    p.fillRect(QRectF(bar.x() + c * cell_w + 1, bar.y(), cell_w - 2, bar.height()), col)

            # Verbindung Bild → Lampe und Abtastpunkt
            p.setPen(QPen(QColor(MUTED), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(px, py), QPointF(px, y + 4))
            p.setPen(QPen(QColor(INK), 2))
            p.setBrush(QColor(TEXT))
            p.drawEllipse(QPointF(px, py), 5, 5)

            # Farbfeld der Lampe (was gerade gesendet wird) mit Namen
            sw = QRectF(min(max(px - 9, 0), w - 18), y, 18, 18)
            p.setPen(QPen(QColor(EDGE), 1))
            p.setBrush(swatch)
            p.drawRoundedRect(sw, 4, 4)
            p.setPen(QColor(TEXT))
            p.setFont(font(13, QFont.Weight.DemiBold))
            name = self.names.get(ch, f"Kanal {ch}")
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(name)
            tx = sw.right() + 8 if sw.right() + 8 + tw < w else sw.left() - 8 - tw
            p.drawText(QPointF(tx, sw.center().y() + fm.ascent() / 2 - 2), name)
            y += row_h
        p.end()
