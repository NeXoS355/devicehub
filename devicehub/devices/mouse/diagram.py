"""Schlichte Maus in zwei Ansichten mit eingezeichneten, nummerierten Tasten (Reiter „Tasten“).

  Oberseite    Haupttasten, Rad, Kipptasten, Tasten neben der linken Taste und hinter dem Rad
  Linke Seite  Daumentasten (vorn ist links), darunter die Daumenablage

Die Formen sind bewusst allgemein und passen so zu den meisten Gaming-Mäusen. Welche Taste wo liegt,
kommt je Modell aus layouts.py; Tasten ohne bekannte Lage stehen nur in der Liste. Liegt keine Taste
auf der Seite, entfällt die Seitenansicht.

Jede Taste erscheint in genau einer Ansicht und hat dort einen Marker mit ihrer Nummer, verbunden
durch eine Führungslinie: in der Draufsicht links/rechts daneben, in der Seitenansicht darunter.
Marker oder Taste anfahren hebt sie hervor, klicken öffnet die Belegung.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QTransform
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ...ui.theme import EDGE, INK, MUTED, PANEL, TEXT, font
from .layouts import Part

MARK_R = 11.0   # Radius der Nummern-Marker
GAP = 2 * MARK_R + 6
TITLE_H = 20    # Platz für die Überschrift einer Ansicht
TOP_H = 390     # Höhe der Draufsicht (ohne Überschrift)
SIDE_H = 170    # Höhe der Seitenansicht samt Markern darunter


TOP_ASPECT = 0.64   # Breite : Länge
SIDE_ASPECT = 2.3   # Länge : Höhe
SPLIT_Y = 0.43      # Draufsicht: Ende der Haupttasten


def top_path() -> QPainterPath:
    """Draufsicht in Einheitskoordinaten (0..1 × 0..1), vorne oben, Daumenablage links."""
    p = QPainterPath(QPointF(0.50, 0.02))
    p.cubicTo(0.72, 0.02, 0.86, 0.12, 0.88, 0.32)
    p.cubicTo(0.90, 0.52, 0.94, 0.74, 0.86, 0.88)
    p.cubicTo(0.79, 0.99, 0.62, 1.00, 0.50, 1.00)
    p.cubicTo(0.36, 1.00, 0.22, 0.98, 0.15, 0.90)
    p.cubicTo(0.02, 0.84, -0.02, 0.66, 0.04, 0.56)   # Daumenablage
    p.cubicTo(0.09, 0.48, 0.11, 0.42, 0.12, 0.32)
    p.cubicTo(0.14, 0.12, 0.28, 0.02, 0.50, 0.02)
    p.closeSubpath()
    return p


def side_path() -> QPainterPath:
    """Linke Seite in Einheitskoordinaten: vorne links, Buckel hinten, flache Unterseite."""
    p = QPainterPath(QPointF(0.03, 0.66))
    p.cubicTo(0.03, 0.40, 0.18, 0.20, 0.42, 0.12)
    p.cubicTo(0.62, 0.05, 0.85, 0.10, 0.95, 0.36)
    p.cubicTo(1.00, 0.52, 0.99, 0.74, 0.95, 0.94)
    p.lineTo(0.07, 0.94)
    p.cubicTo(0.04, 0.86, 0.03, 0.76, 0.03, 0.66)
    p.closeSubpath()
    return p


def spread(ys: list[float], gap: float, lo: float, hi: float) -> list[float]:
    """Marker möglichst auf Höhe ihrer Anker, aber mit Mindestabstand: Gruppen, die sich überlappen,
    um ihre mittlere Ankerhöhe zentrieren (Führungslinien bleiben so fast gerade und kreuzen nicht).
    Gilt ebenso für x (Seitenansicht)."""
    groups = [[y] for y in ys]  # je Gruppe die Anker; Lage = Mittelwert, Ausdehnung = (n-1)·gap

    def top(g):
        return min(max(sum(g) / len(g) - (len(g) - 1) * gap / 2, lo), max(lo, hi - (len(g) - 1) * gap))
    merged = True
    while merged:
        merged = False
        for k in range(len(groups) - 1):
            if top(groups[k]) + len(groups[k]) * gap > top(groups[k + 1]):
                groups[k:k + 2] = [groups[k] + groups[k + 1]]
                merged = True
                break
    return [top(g) + j * gap for g in groups for j in range(len(g))]


@dataclass
class Item:
    index: int
    part: Part
    shape: QPainterPath
    anchor: QPointF
    mark: QPointF = field(default_factory=QPointF)


class MouseDiagram(QWidget):
    hovered = pyqtSignal(int)   # -1 = keine
    clicked = pyqtSignal(int)

    def __init__(self, hue: str, parent=None) -> None:
        super().__init__(parent)
        self.hue = QColor(hue)
        self.parts: dict[int, Part] = {}
        self.assigned: dict[int, bool] = {}
        self.locked: set[int] = set()
        self.highlight = -1
        self.setMouseTracking(True)
        self.has_side = True
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._resize()
        self._hits: list[tuple[int, QPainterPath]] = []

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def _resize(self) -> None:
        h = TITLE_H + TOP_H + ((TITLE_H + SIDE_H + 12) if self.has_side else 0)
        self.setMinimumSize(330, h)
        self.setFixedHeight(h)

    # ------------------------------------------------------------ Daten
    def set_buttons(self, parts: dict[int, Part], count: int, assigned: dict[int, bool], locked: set[int]) -> None:
        """parts: Lage je Tastenindex (layouts.Layout.parts); nur Indizes < count werden gezeichnet."""
        self.parts = {i: p for i, p in parts.items() if i < count}
        self.assigned, self.locked = assigned, locked
        side = any(p.view == "side" for p in self.parts.values())
        if side != self.has_side:
            self.has_side = side
            self._resize()
        self.update()

    def set_highlight(self, i: int) -> None:
        if i != self.highlight:
            self.highlight = i
            self.update()

    # ------------------------------------------------------------ Geometrie
    def _top_frame(self) -> QRectF:
        area = QRectF(0, TITLE_H, self.width(), TOP_H)
        w = min(area.height() * TOP_ASPECT, area.width() - 4 * MARK_R - 70)
        h = w / TOP_ASPECT
        return QRectF(area.center().x() - w / 2, area.y() + (area.height() - h) / 2, w, h)

    def _side_frame(self) -> QRectF:
        y0 = TITLE_H + TOP_H + TITLE_H + 12
        h = SIDE_H - 2 * MARK_R - 24        # unten Platz für die Marker
        w = min(h * SIDE_ASPECT, self.width() - 40)
        h = w / SIDE_ASPECT
        return QRectF((self.width() - w) / 2, y0, w, h)

    @staticmethod
    def _map(f: QRectF, x: float, y: float) -> QPointF:
        return QPointF(f.x() + x * f.width(), f.y() + y * f.height())

    def _shape(self, part: Part, f: QRectF, body: QPainterPath) -> QPainterPath:
        def map_rect(x, y, w, h):
            return QRectF(f.x() + x * f.width(), f.y() + y * f.height(), w * f.width(), h * f.height())
        path = QPainterPath()
        if part.shape in ("body-left", "body-right"):
            x = 0 if part.shape == "body-left" else 0.5
            path.addRect(map_rect(x, 0, 0.5, SPLIT_Y))
            path = body.intersected(path)
            cut = QPainterPath()
            cut.addRoundedRect(map_rect(0.43, 0.10, 0.14, 0.31), 6, 6)  # Aussparung für Rad/Kipptasten
            return path.subtracted(cut)
        r = map_rect(*part.rect)
        if part.shape == "rect":
            path.addRoundedRect(r, r.width() / 2.2, r.width() / 2.2)
        elif part.shape == "pill":
            rad = min(r.width(), r.height()) / 2
            path.addRoundedRect(r, rad, rad)
        elif part.shape in ("tri-left", "tri-right"):
            tip, base = (r.left(), r.right()) if part.shape == "tri-left" else (r.right(), r.left())
            path.moveTo(tip, r.center().y())
            path.lineTo(base, r.top())
            path.lineTo(base, r.bottom())
            path.closeSubpath()
        return path

    def _layout(self):
        """(Gehäuse oben, Gehäuse Seite, Items mit Form, Anker und Markerposition)."""
        ft, fs = self._top_frame(), self._side_frame()
        top = QTransform().translate(ft.x(), ft.y()).scale(ft.width(), ft.height()).map(top_path())
        side = QTransform().translate(fs.x(), fs.y()).scale(fs.width(), fs.height()).map(side_path())
        items: list[Item] = []
        for i, part in sorted(self.parts.items()):
            f, body = (ft, top) if part.view == "top" else (fs, side)
            shape = self._shape(part, f, body)
            anchor = self._map(f, *part.anchor) if part.anchor else shape.boundingRect().center()
            items.append(Item(i, part, shape, anchor))
        # Draufsicht: Marker links/rechts, nach Höhe des Ankers verteilt
        for side_name, x in (("left", MARK_R + 2), ("right", self.width() - MARK_R - 2)):
            col = sorted((it for it in items if it.part.view == "top" and it.part.side == side_name),
                         key=lambda it: it.anchor.y())
            ys = spread([it.anchor.y() for it in col], GAP, ft.top() - 4, ft.bottom())
            for it, y in zip(col, ys):
                it.mark = QPointF(x, y)
        # Seitenansicht: Marker in einer Reihe darunter, nach x verteilt
        row = sorted((it for it in items if it.part.view == "side"), key=lambda it: it.anchor.x())
        xs = spread([it.anchor.x() for it in row], GAP, MARK_R + 2, self.width() - MARK_R - 2)
        for it, x in zip(row, xs):
            it.mark = QPointF(x, fs.bottom() + MARK_R + 14)
        return top, side, ft, fs, items

    # ------------------------------------------------------------ Zeichnen
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        top, side, ft, fs, items = self._layout()
        edge = QColor(EDGE).lighter(150)

        # Überschriften
        p.setPen(QColor(MUTED))
        p.setFont(font(10.5, QFont.Weight.Medium))
        p.drawText(QRectF(0, 0, self.width(), TITLE_H), Qt.AlignmentFlag.AlignCenter, "Oberseite")
        if self.has_side:
            p.drawText(QRectF(0, fs.top() - TITLE_H - 6, self.width(), TITLE_H), Qt.AlignmentFlag.AlignCenter,
                       "Linke Seite  ·  vorn ist links")

        # Draufsicht: Gehäuse und Trennlinien der Haupttasten
        p.setPen(QPen(edge, 1.6))
        p.setBrush(QColor(INK))
        p.drawPath(top)
        p.setPen(QPen(edge, 1.2))
        y_split = ft.y() + SPLIT_Y * ft.height()
        p.drawLine(self._map(ft, 0.5, 0.02), self._map(ft, 0.5, 0.10))
        p.drawLine(self._map(ft, 0.5, 0.41), QPointF(ft.center().x(), y_split))
        split = QPainterPath(self._map(ft, 0.12, SPLIT_Y + 0.02))
        split.quadTo(self._map(ft, 0.5, SPLIT_Y - 0.02), self._map(ft, 0.88, SPLIT_Y + 0.02))
        p.drawPath(split)

        if self.has_side:
            self._paint_side(p, fs, side, edge)

        self._hits = []
        for it in items:
            self._paint_item(p, it, edge)
        p.end()

    def _paint_side(self, p: QPainter, fs: QRectF, side: QPainterPath, edge: QColor) -> None:
        """Seitenansicht: Rad (ragt oben heraus), Gehäuse, Daumenablage, Gleitfüße."""
        p.setPen(QPen(edge, 1.4))
        p.setBrush(QColor(PANEL))
        p.drawEllipse(QRectF(self._map(fs, 0.16, 0.10), self._map(fs, 0.27, 0.36)))
        p.setPen(QPen(edge, 1.6))
        p.setBrush(QColor(INK))
        p.drawPath(side)
        p.setPen(QPen(edge, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        rest = QPainterPath(self._map(fs, 0.26, 0.94))
        rest.cubicTo(self._map(fs, 0.28, 0.74), self._map(fs, 0.70, 0.70), self._map(fs, 0.86, 0.80))
        p.drawPath(rest)
        p.setPen(QPen(edge, 3, cap=Qt.PenCapStyle.RoundCap))
        p.drawLine(self._map(fs, 0.14, 0.97), self._map(fs, 0.30, 0.97))
        p.drawLine(self._map(fs, 0.70, 0.97), self._map(fs, 0.88, 0.97))


    def _paint_item(self, p: QPainter, it: Item, edge: QColor) -> None:
        hl = it.index == self.highlight
        on = self.assigned.get(it.index, False)
        col = QColor(self.hue)
        # Taste
        if it.part.shape.startswith("body"):
            if hl:
                fill = QColor(col)
                fill.setAlpha(55)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawPath(it.shape)
        else:
            p.setPen(QPen(col if (hl or on) else edge, 1.4))
            p.setBrush(QColor(col) if hl else QColor(PANEL))
            p.drawPath(it.shape)
        # Führungslinie mit Knick
        line_col = QColor(col if hl else MUTED)
        line_col.setAlpha(255 if hl else 120)
        p.setPen(QPen(line_col, 1.1))
        m = it.mark
        if it.part.view == "side":  # Marker darunter: senkrecht nach oben, dann zum Anker
            start = QPointF(m.x(), m.y() - MARK_R)
            elbow = QPointF(m.x(), m.y() - MARK_R - 8)
        else:
            sign = 1 if it.part.side == "left" else -1
            start = QPointF(m.x() + sign * MARK_R, m.y())
            elbow = QPointF(m.x() + sign * (MARK_R + 14), m.y())
        p.drawPolyline([start, elbow, it.anchor])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(line_col)
        p.drawEllipse(it.anchor, 2.4, 2.4)
        # Marker
        if hl:
            p.setPen(QPen(col, 1.6))
            p.setBrush(col)
            txt = QColor(INK)
        elif on:
            p.setPen(QPen(col, 1.6))
            p.setBrush(QColor(INK))
            txt = QColor(TEXT)
        else:  # ohne Funktion
            p.setPen(QPen(edge, 1.4, Qt.PenStyle.DashLine))
            p.setBrush(QColor(INK))
            txt = QColor(MUTED)
        p.drawEllipse(m, MARK_R, MARK_R)
        p.setPen(txt)
        p.setFont(font(10, QFont.Weight.DemiBold, numeric=True))
        p.drawText(QRectF(m.x() - MARK_R, m.y() - MARK_R, 2 * MARK_R, 2 * MARK_R),
                   Qt.AlignmentFlag.AlignCenter, str(it.index + 1))
        hit = QPainterPath()
        hit.addEllipse(m, MARK_R + 3, MARK_R + 3)
        self._hits.append((it.index, hit.united(it.shape)))

    # ------------------------------------------------------------ Maus
    def _hit(self, pos) -> int:
        # kleine Tasten zuerst, sonst überdecken die großen Flächen der Haupttasten alles
        for i, path in sorted(self._hits, key=lambda h: h[1].boundingRect().width() * h[1].boundingRect().height()):
            if path.contains(QPointF(pos)):
                return i
        return -1

    def mouseMoveEvent(self, e) -> None:
        i = self._hit(e.position())
        clickable = i >= 0 and i not in self.locked
        self.setCursor(Qt.CursorShape.PointingHandCursor if clickable else Qt.CursorShape.ArrowCursor)
        if i != self.highlight:
            self.set_highlight(i)
            self.hovered.emit(i)

    def leaveEvent(self, _e) -> None:
        self.set_highlight(-1)
        self.hovered.emit(-1)

    def mouseReleaseEvent(self, e) -> None:
        i = self._hit(e.position())
        if e.button() == Qt.MouseButton.LeftButton and i >= 0 and i not in self.locked:
            self.clicked.emit(i)
