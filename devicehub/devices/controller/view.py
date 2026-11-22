"""Live-Ansicht eines Controllers: Sticks, Trigger, Tasten – schematisch, je nach Familie angeordnet."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ...ui.theme import AMBER, EDGE, INK, MUTED, PANEL, TEXT, font

# Positionen (Anteile der Zeichenfläche) – Xbox: linker Stick oben, PlayStation: Steuerkreuz oben
LAYOUTS = {
    "xbox": {"lstick": (0.29, 0.42), "dpad": (0.39, 0.64), "rstick": (0.61, 0.64), "face": (0.71, 0.42)},
    "playstation": {"dpad": (0.29, 0.42), "lstick": (0.39, 0.66), "rstick": (0.61, 0.66), "face": (0.71, 0.42)},
}
LAYOUTS["generic"] = LAYOUTS["xbox"]
ACTIVE = 0.12  # ab dieser Auslenkung gilt ein Stick als bewegt


class PadView(QWidget):
    visibilityChanged = pyqtSignal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.family = "generic"
        self.labels: dict[str, str] = {}
        self.connected = False
        self.pressed: set[str] = set()
        self.lstick = self.rstick = (0.0, 0.0)
        self.lt = self.rt = 0.0
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setAccessibleName("Controller-Ansicht")

    def sizeHint(self) -> QSize:
        return QSize(640, 340)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.visibilityChanged.emit(True)

    def hideEvent(self, ev) -> None:
        super().hideEvent(ev)
        self.visibilityChanged.emit(False)

    def set_pad(self, family: str | None, labels: dict[str, str] | None) -> None:
        self.connected = family is not None
        self.family = family or "generic"
        self.labels = labels or {}
        if not self.connected:
            self.pressed, self.lstick, self.rstick, self.lt, self.rt = set(), (0, 0), (0, 0), 0.0, 0.0
        self.update()

    def set_state(self, pressed: set[str], lstick, rstick, lt: float, rt: float) -> None:
        self.pressed, self.lstick, self.rstick, self.lt, self.rt = pressed, lstick, rstick, lt, rt
        self.update()

    # ---------------------------------------------------- Zeichnen
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        rw = min(w, h * 1.9)
        rh = rw / 1.9
        r = QRectF((w - rw) / 2, (h - rh) / 2, rw, rh)
        X = lambda f: r.x() + f * r.width()  # noqa: E731
        Y = lambda f: r.y() + f * r.height()  # noqa: E731
        u = r.width()  # Grundmaß
        on = self.connected
        line = QColor(MUTED if not on else EDGE)

        # Gehäuse: Mittelteil + zwei Griffe
        body = QPainterPath()
        body.addRoundedRect(QRectF(X(0.17), Y(0.22), X(0.83) - X(0.17), Y(0.70) - Y(0.22)), 0.07 * u, 0.07 * u)
        for gx in (0.11, 0.63):
            grip = QPainterPath()
            grip.addEllipse(QRectF(X(gx), Y(0.30), 0.26 * u, Y(0.98) - Y(0.30)))
            body = body.united(grip)
        p.setPen(QPen(line, max(1.5, u * 0.004)))
        p.setBrush(QColor(PANEL))
        p.drawPath(body)

        lay = LAYOUTS.get(self.family, LAYOUTS["generic"])
        # Schulter und Trigger
        for side, (bx, trig, val) in {"l": (0.17, "lt", self.lt), "r": (0.65, "rt", self.rt)}.items():
            bump = "lb" if side == "l" else "rb"
            tr = QRectF(X(bx), Y(0.02), 0.18 * u, Y(0.10) - Y(0.02))
            self._bar(p, tr, val, self.labels.get(trig, trig.upper()), on, u)
            br = QRectF(X(bx), Y(0.13), 0.18 * u, Y(0.19) - Y(0.13))
            self._pill(p, br, self.labels.get(bump, bump.upper()), bump in self.pressed, on, u)

        self._stick(p, QPointF(X(lay["lstick"][0]), Y(lay["lstick"][1])), self.lstick, "ls", on, u)
        self._stick(p, QPointF(X(lay["rstick"][0]), Y(lay["rstick"][1])), self.rstick, "rs", on, u)
        self._dpad(p, QPointF(X(lay["dpad"][0]), Y(lay["dpad"][1])), on, u)
        self._face(p, QPointF(X(lay["face"][0]), Y(lay["face"][1])), on, u)

        # Mitteltasten
        for role, cx, cy in (("select", 0.435, 0.40), ("start", 0.565, 0.40), ("mode", 0.50, 0.29)):
            c = QPointF(X(cx), Y(cy))
            rad = 0.022 * u if role == "mode" else 0.015 * u
            self._dot(p, c, rad, role in self.pressed, on, u)
            p.setFont(font(max(8.0, u * 0.017)))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(c.x() - 0.06 * u, c.y() + rad + 2, 0.12 * u, 0.03 * u),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.labels.get(role, ""))

        if not on:
            p.setFont(font(max(11.0, u * 0.026), QFont.Weight.DemiBold))
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(X(0.2), Y(0.46), X(0.8) - X(0.2), 0.06 * u), Qt.AlignmentFlag.AlignCenter,
                       "Kein Controller verbunden")
        p.end()

    def _fill(self, active: bool, on: bool) -> tuple[QColor, QColor]:
        """(Füllung, Kante)"""
        if active and on:
            return QColor(AMBER), QColor(AMBER)
        return QColor(INK), QColor(MUTED if on else EDGE)

    def _dot(self, p: QPainter, c: QPointF, rad: float, active: bool, on: bool, u: float) -> None:
        fill, edge = self._fill(active, on)
        p.setPen(QPen(edge, max(1.2, u * 0.003)))
        p.setBrush(fill)
        p.drawEllipse(c, rad, rad)

    def _pill(self, p: QPainter, rect: QRectF, text: str, active: bool, on: bool, u: float) -> None:
        fill, edge = self._fill(active, on)
        p.setPen(QPen(edge, max(1.2, u * 0.003)))
        p.setBrush(fill)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setFont(font(max(8.0, u * 0.018), QFont.Weight.DemiBold))
        p.setPen(QColor(INK if (active and on) else MUTED))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _bar(self, p: QPainter, rect: QRectF, val: float, text: str, on: bool, u: float) -> None:
        rad = rect.height() * 0.3
        p.setPen(QPen(QColor(MUTED if on else EDGE), max(1.2, u * 0.003)))
        p.setBrush(QColor(INK))
        p.drawRoundedRect(rect, rad, rad)
        if on and val > 0.01:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(AMBER))
            p.drawRoundedRect(QRectF(rect.x(), rect.y(), rect.width() * val, rect.height()), rad, rad)
        p.setFont(font(max(8.0, u * 0.018), QFont.Weight.DemiBold, numeric=True))
        p.setPen(QColor(TEXT if on else MUTED))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{text}  {round(val * 100)} %" if on else text)

    def _stick(self, p: QPainter, c: QPointF, xy, role: str, on: bool, u: float) -> None:
        outer = 0.062 * u
        clicked = role in self.pressed
        _, edge = self._fill(clicked, on)
        p.setPen(QPen(edge, max(1.5, u * (0.006 if clicked else 0.004))))
        p.setBrush(QColor(INK))
        p.drawEllipse(c, outer, outer)
        # Fadenkreuz
        p.setPen(QPen(QColor(EDGE), 1))
        p.drawLine(QPointF(c.x() - outer, c.y()), QPointF(c.x() + outer, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - outer), QPointF(c.x(), c.y() + outer))
        x, y = xy
        moved = on and (x * x + y * y) ** 0.5 > ACTIVE
        knob = QPointF(c.x() + x * outer * 0.72, c.y() + y * outer * 0.72)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(AMBER if (moved or (clicked and on)) else (TEXT if on else EDGE)))
        p.drawEllipse(knob, 0.022 * u, 0.022 * u)
        p.setFont(font(max(8.0, u * 0.016)))
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(c.x() - outer, c.y() + outer + 2, 2 * outer, 0.03 * u),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.labels.get(role, ""))

    def _dpad(self, p: QPainter, c: QPointF, on: bool, u: float) -> None:
        s, off = 0.032 * u, 0.036 * u
        for role, dx, dy in (("up", 0, -1), ("down", 0, 1), ("left", -1, 0), ("right", 1, 0)):
            fill, edge = self._fill(role in self.pressed, on)
            p.setPen(QPen(edge, max(1.2, u * 0.003)))
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(c.x() + dx * off - s / 2, c.y() + dy * off - s / 2, s, s), s * 0.2, s * 0.2)

    def _face(self, p: QPainter, c: QPointF, on: bool, u: float) -> None:
        rad, off = 0.024 * u, 0.046 * u
        for role, dx, dy in (("north", 0, -1), ("south", 0, 1), ("west", -1, 0), ("east", 1, 0)):
            active = role in self.pressed
            bc = QPointF(c.x() + dx * off, c.y() + dy * off)
            self._dot(p, bc, rad, active, on, u)
            p.setFont(font(max(9.0, u * 0.022), QFont.Weight.Bold))
            p.setPen(QColor(INK if (active and on) else (TEXT if on else MUTED)))
            p.drawText(QRectF(bc.x() - rad, bc.y() - rad, 2 * rad, 2 * rad), Qt.AlignmentFlag.AlignCenter,
                       self.labels.get(role, ""))
