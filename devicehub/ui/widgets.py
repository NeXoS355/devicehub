"""Wiederverwendbare Widgets: Batterie, ChatMix-Balken, Kippschalter, Seitenleiste
und Layout-Helfer. Geräteunabhängig – nutzbar für Headsets, Mäuse, Tastaturen."""

from __future__ import annotations

import math

from PyQt6.QtCore import (
    QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, QVariantAnimation,
    pyqtProperty, pyqtSignal,
)
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea,
    QSlider, QVBoxLayout, QWidget,
)

from pathlib import Path

from . import theme
from .theme import AMBER, EDGE, INK, MUTED, RED, TEXT, font

LOW_BATTERY = 15


# ---------------------------------------------------------------- Batterie
def draw_battery(p: QPainter, rect: QRectF, level: int | None, charging: bool,
                 fill: float, text_px: int, show_percent: bool = True) -> None:
    """Liegende Batterie mit Pluspol; Füllung = fill (0–1), Prozentwert in der Mitte."""
    nub_w = max(3.0, rect.width() * 0.05)
    body = QRectF(rect.left(), rect.top(), rect.width() - nub_w - 1, rect.height())
    stroke = max(2.0, rect.height() * 0.045)
    known = level is not None
    outline = QColor(TEXT if known else MUTED)
    radius = rect.height() * 0.2

    # Pluspol
    nub = QRectF(body.right() + 1, body.center().y() - body.height() * 0.2, nub_w, body.height() * 0.4)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(outline)
    p.drawRoundedRect(nub, nub_w * 0.4, nub_w * 0.4)

    # Gehäuse
    half = stroke / 2
    p.setPen(QPen(outline, stroke, Qt.PenStyle.SolidLine if known else Qt.PenStyle.DashLine))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(body.adjusted(half, half, -half, -half), radius, radius)

    # Füllung
    pad = stroke * 1.9
    inner = body.adjusted(pad, pad, -pad, -pad)
    fill_rect = QRectF(inner.left(), inner.top(), inner.width() * max(0.0, min(1.0, fill)), inner.height())
    low = known and level <= LOW_BATTERY and not charging
    if known and fill > 0:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(RED if low else AMBER))
        p.drawRoundedRect(fill_rect, radius * 0.55, radius * 0.55)

    # Prozentwert – über der Füllung dunkel, sonst hell, damit er immer lesbar ist
    if known:
        txt = f"{level} %" if show_percent else str(level)
        if charging:
            txt = "⚡ " + txt
    else:
        txt = "–"
    p.setFont(font(text_px, QFont.Weight.DemiBold, numeric=True))
    align = Qt.AlignmentFlag.AlignCenter
    p.setPen(QColor(TEXT if known else MUTED))
    p.drawText(body, align, txt)
    if known and fill > 0:
        p.save()
        p.setClipRect(fill_rect)
        p.setPen(QColor("white") if low else QColor(INK))
        p.drawText(body, align, txt)
        p.restore()


ICON_PATH = Path(__file__).resolve().parent / "icon.svg"


def app_icon() -> QIcon:
    """Programmsymbol für Fenster und Tray (ui/icon.svg)."""
    return QIcon(str(ICON_PATH))


class BatteryGauge(QWidget):
    """Batterie-Anzeige mit Prozentwert; die Füllung gleitet bei Änderungen nach."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.level: int | None = None
        self.charging = False
        self._fill = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_fill", float(v)), self.update()))
        self.setFixedSize(176, 72)
        self.setAccessibleName("Akkustand")

    def setLevel(self, level: int | None, charging: bool = False) -> None:
        self.level, self.charging = level, charging
        self.setAccessibleDescription("unbekannt" if level is None else f"{level} %")
        goal = 0.0 if level is None else level / 100
        self._anim.stop()
        dur = theme.ms(600)
        if dur == 0 or not self.isVisible():
            self._fill = goal
            self.update()
            return
        self._anim.setStartValue(self._fill)
        self._anim.setEndValue(goal)
        self._anim.setDuration(dur)
        self._anim.start()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_battery(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), self.level, self.charging,
                     self._fill, 26)
        p.end()


# ---------------------------------------------------------------- ChatMix
class BalanceMeter(QWidget):
    """Waagrechte Anzeige für ein Balance-Rad (0 = links, 128 = rechts)."""

    def __init__(self, left: str = "Chat", right: str = "Spiel", parent=None) -> None:
        super().__init__(parent)
        self.left, self.right = left, right
        self._pos = 64.0
        self._known = False
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_pos", float(v)), self.update()))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setMinimumHeight(44)
        self.setAccessibleName(f"Balance {left} / {right}")

    def sizeHint(self) -> QSize:
        return QSize(360, 44)

    def setValue(self, v: int | None) -> None:
        if v is None:
            self._known = False
            self.update()
            return
        self._known = True
        self._anim.stop()
        dur = theme.ms(320)
        if dur == 0:
            self._pos = float(v)
            self.update()
            return
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(float(v))
        self._anim.setDuration(dur)
        self._anim.start()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        lw = 52
        p.setFont(font(13, QFont.Weight.Medium))
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(0, 0, lw, h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.left)
        p.drawText(QRectF(w - lw, 0, lw, h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   self.right)
        x0, x1, y = lw + 8, w - lw - 8, h / 2
        p.setPen(QPen(QColor(EDGE), 4, cap=Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x0, y), QPointF(x1, y))
        mid = (x0 + x1) / 2
        p.setPen(QPen(QColor(MUTED), 1.5))
        p.drawLine(QPointF(mid, y - 9), QPointF(mid, y + 9))
        if self._known:
            x = x0 + (x1 - x0) * self._pos / 128
            p.setPen(QPen(QColor(AMBER), 4, cap=Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(mid, y), QPointF(x, y))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(AMBER))
            p.drawEllipse(QPointF(x, y), 8, 8)
        p.end()


# ---------------------------------------------------------------- Kippschalter
class ToggleSwitch(QCheckBox):
    """Kippschalter mit gleitendem Knopf; verhält sich wie QCheckBox."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._knob = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(font(15))

    def getKnob(self) -> float:
        return self._knob

    def setKnob(self, v: float) -> None:
        self._knob = v
        self.update()

    knob = pyqtProperty(float, getKnob, setKnob)

    def setChecked(self, on: bool) -> None:  # ohne Animation, solange unsichtbar
        super().setChecked(on)
        if not self.isVisible():
            self._anim.stop()
            self._knob = 1.0 if on else 0.0

    def _animate(self, on: bool) -> None:
        self._anim.stop()
        dur = theme.ms(180)
        if dur == 0 or not self.isVisible():
            self.setKnob(1.0 if on else 0.0)
            return
        self._anim.setDuration(dur)
        self._anim.setStartValue(self._knob)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(44 + 10 + fm.horizontalAdvance(self.text()) + 4, max(28, fm.height() + 6))

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        track = QRectF(0, (h - 22) / 2, 40, 22)
        off, on = QColor(EDGE), QColor(AMBER)
        t = self._knob
        col = QColor(int(off.red() + (on.red() - off.red()) * t),
                     int(off.green() + (on.green() - off.green()) * t),
                     int(off.blue() + (on.blue() - off.blue()) * t))
        if not self.isEnabled():
            col.setAlphaF(0.45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(track, 11, 11)
        if self.hasFocus():
            p.setPen(QPen(QColor(AMBER), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(track.adjusted(-3, -3, 3, 3), 14, 14)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(INK) if t > 0.5 else QColor(TEXT))
        kx = track.left() + 3 + t * (track.width() - 22)
        p.drawEllipse(QRectF(kx, track.top() + 3, 16, 16))
        if self.text():
            p.setPen(QColor(TEXT if self.isEnabled() else MUTED))
            p.setFont(self.font())
            p.drawText(QRectF(track.right() + 10, 0, self.width() - track.right() - 10, h),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text())
        p.end()


# ---------------------------------------------------------------- Gerätesymbole
def draw_device_icon(p: QPainter, r: QRectF, kind: str, color: QColor) -> None:
    """Schlichte Liniensymbole für Gerätetypen (headset, keyboard, mouse)."""
    s = min(r.width(), r.height())
    x0, y0 = r.center().x() - s / 2, r.center().y() - s / 2
    pen = QPen(color, max(1.6, s * 0.075), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    p.save()
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    def R(x, y, w, h):  # Koordinaten in Anteilen der Symbolgröße
        return QRectF(x0 + x * s, y0 + y * s, w * s, h * s)

    if kind == "headset":
        p.drawArc(R(0.14, 0.10, 0.72, 0.80), 20 * 16, 140 * 16)          # Bügel
        p.drawRoundedRect(R(0.10, 0.48, 0.18, 0.30), 0.06 * s, 0.06 * s)  # Ohrmuschel links
        p.drawRoundedRect(R(0.72, 0.48, 0.18, 0.30), 0.06 * s, 0.06 * s)  # Ohrmuschel rechts
        p.drawArc(R(0.18, 0.56, 0.44, 0.34), 200 * 16, 90 * 16)           # Mikrofonarm
    elif kind == "keyboard":
        p.drawRoundedRect(R(0.04, 0.24, 0.92, 0.54), 0.08 * s, 0.08 * s)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for row, y in enumerate((0.36, 0.50)):
            for i in range(6 - row):
                p.drawRoundedRect(R(0.15 + i * 0.13 + row * 0.065, y, 0.07, 0.07), 1, 1)
        p.drawRoundedRect(R(0.28, 0.63, 0.44, 0.06), 1, 1)               # Leertaste
    elif kind == "mouse":
        p.drawRoundedRect(R(0.26, 0.10, 0.48, 0.80), 0.24 * s, 0.24 * s)
        p.drawLine(QPointF(x0 + 0.50 * s, y0 + 0.12 * s), QPointF(x0 + 0.50 * s, y0 + 0.40 * s))
        p.drawLine(QPointF(x0 + 0.28 * s, y0 + 0.40 * s), QPointF(x0 + 0.72 * s, y0 + 0.40 * s))
    elif kind == "monitor":
        p.drawRoundedRect(R(0.06, 0.14, 0.88, 0.56), 0.06 * s, 0.06 * s)   # Bildschirm
        p.drawLine(QPointF(x0 + 0.50 * s, y0 + 0.70 * s), QPointF(x0 + 0.50 * s, y0 + 0.84 * s))
        p.drawLine(QPointF(x0 + 0.30 * s, y0 + 0.86 * s), QPointF(x0 + 0.70 * s, y0 + 0.86 * s))
    elif kind == "controller":
        p.drawRoundedRect(R(0.06, 0.28, 0.88, 0.46), 0.20 * s, 0.20 * s)  # Gehäuse
        p.drawLine(QPointF(x0 + 0.20 * s, y0 + 0.51 * s), QPointF(x0 + 0.36 * s, y0 + 0.51 * s))  # Kreuz
        p.drawLine(QPointF(x0 + 0.28 * s, y0 + 0.43 * s), QPointF(x0 + 0.28 * s, y0 + 0.59 * s))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for cx, cy in ((0.68, 0.44), (0.76, 0.54)):                       # Tasten
            p.drawEllipse(QPointF(x0 + cx * s, y0 + cy * s), 0.045 * s, 0.045 * s)
    elif kind == "camera":
        p.drawEllipse(R(0.22, 0.10, 0.56, 0.56))                         # Gehäuse
        p.drawEllipse(R(0.39, 0.27, 0.22, 0.22))                         # Linse
        p.drawLine(QPointF(x0 + 0.50 * s, y0 + 0.66 * s), QPointF(x0 + 0.50 * s, y0 + 0.82 * s))
        p.drawLine(QPointF(x0 + 0.30 * s, y0 + 0.86 * s), QPointF(x0 + 0.70 * s, y0 + 0.86 * s))
    elif kind == "light":
        p.drawEllipse(R(0.26, 0.08, 0.48, 0.48))                         # Glaskolben
        p.drawLine(QPointF(x0 + 0.38 * s, y0 + 0.62 * s), QPointF(x0 + 0.38 * s, y0 + 0.72 * s))
        p.drawLine(QPointF(x0 + 0.62 * s, y0 + 0.62 * s), QPointF(x0 + 0.62 * s, y0 + 0.72 * s))
        p.drawLine(QPointF(x0 + 0.38 * s, y0 + 0.74 * s), QPointF(x0 + 0.62 * s, y0 + 0.74 * s))  # Sockel
        p.drawLine(QPointF(x0 + 0.42 * s, y0 + 0.84 * s), QPointF(x0 + 0.58 * s, y0 + 0.84 * s))
    elif kind == "phone":
        p.drawRoundedRect(R(0.30, 0.08, 0.40, 0.84), 0.09 * s, 0.09 * s)  # Gehäuse
        p.drawLine(QPointF(x0 + 0.44 * s, y0 + 0.80 * s), QPointF(x0 + 0.56 * s, y0 + 0.80 * s))
    elif kind == "vr":
        p.drawRoundedRect(R(0.06, 0.30, 0.88, 0.40), 0.14 * s, 0.14 * s)  # Brille
        p.drawEllipse(R(0.18, 0.40, 0.20, 0.20))                         # Linsen
        p.drawEllipse(R(0.62, 0.40, 0.20, 0.20))
        p.drawArc(R(0.42, 0.56, 0.16, 0.16), 0, 180 * 16)                 # Nasenaussparung
    elif kind == "bluetooth":
        pts = [(0.30, 0.32), (0.68, 0.66), (0.50, 0.84), (0.50, 0.16), (0.68, 0.34), (0.30, 0.68)]  # Rune
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            p.drawLine(QPointF(x0 + ax * s, y0 + ay * s), QPointF(x0 + bx * s, y0 + by * s))
    elif kind == "settings":
        c = QPointF(x0 + 0.5 * s, y0 + 0.5 * s)
        p.drawEllipse(c, 0.27 * s, 0.27 * s)                              # Zahnrad
        p.drawEllipse(c, 0.10 * s, 0.10 * s)
        for k in range(8):
            a = math.radians(k * 45)
            p.drawLine(QPointF(c.x() + 0.29 * s * math.cos(a), c.y() + 0.29 * s * math.sin(a)),
                       QPointF(c.x() + 0.40 * s * math.cos(a), c.y() + 0.40 * s * math.sin(a)))
    else:
        p.drawRoundedRect(R(0.15, 0.15, 0.7, 0.7), 0.12 * s, 0.12 * s)
    p.restore()


# ---------------------------------------------------------------- Gerätekachel
class DeviceTile(QPushButton):
    """Eintrag in der Geräteleiste: Symbol in Kennfarbe, Name, Statuszeile."""

    def __init__(self, kind: str, title: str, hue: str, parent=None) -> None:
        super().__init__(parent)
        self.kind, self.title_text, self.hue = kind, title, QColor(hue)
        self.footer = False
        self.status = ""
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedHeight(64)
        self.setObjectName("deviceTile")
        self.setAccessibleName(title)

    def setStatus(self, text: str) -> None:
        self.status = text
        self.setAccessibleDescription(text)
        self.setToolTip(f"{self.title_text}\n{text}" if text else self.title_text)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        on = self.isChecked()
        if self.hasFocus():
            p.setPen(QPen(QColor("#3B4F63"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        icon_col = QColor(self.hue) if on else QColor(self.hue).darker(135)
        draw_device_icon(p, QRectF(14, (r.height() - 30) / 2, 30, 30), self.kind, icon_col)
        tx = 56
        fm_w = r.width() - tx - 8
        p.setPen(QColor(TEXT if on else "#B9C3CE"))
        p.setFont(font(15, QFont.Weight.DemiBold))
        p.drawText(QRectF(tx, 12, fm_w, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self.title_text)
        p.setPen(QColor(MUTED))
        p.setFont(font(13))
        status = p.fontMetrics().elidedText(self.status, Qt.TextElideMode.ElideRight, int(fm_w))
        p.drawText(QRectF(tx, 33, fm_w, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, status)
        p.end()


class DeviceNav(QWidget):
    """Geräteleiste links: ein Eintrag pro Gerät, gleitende Markierung in Kennfarbe."""

    currentChanged = pyqtSignal(int)

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(232)
        self.tiles: list[DeviceTile] = []
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(10, 18, 10, 14)
        self._lay.setSpacing(4)
        mark = QLabel(title)
        mark.setObjectName("wordmark")
        self._lay.addWidget(mark)
        self._stretch = QWidget()  # Abstand zwischen Geräten und Fußeinträgen
        self._lay.addWidget(self._stretch, 1)
        self._current = 0
        self._user_chose = False  # bis zum ersten Klick: immer den obersten sichtbaren Eintrag wählen
        self._ind_y = -1.0
        self._ind_anim = QVariantAnimation(self)
        self._ind_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._ind_anim.valueChanged.connect(lambda v: (setattr(self, "_ind_y", float(v)), self.update()))

    def addDevice(self, kind: str, title: str, hue: str, footer: bool = False) -> DeviceTile:
        """footer: fester Eintrag unten (z. B. Einstellungen) – zählt nicht als Gerät und wird nie
        automatisch gewählt."""
        tile = DeviceTile(kind, title, hue)
        tile.footer = footer
        idx = len(self.tiles)
        tile.clicked.connect(lambda _=False, i=idx: (setattr(self, "_user_chose", True), self.setCurrentIndex(i)))
        if footer:
            self._lay.addWidget(tile)
        else:
            self._lay.insertWidget(self._lay.indexOf(self._stretch), tile)
        self.tiles.append(tile)
        if idx == 0:
            tile.setChecked(True)
        return tile

    def currentIndex(self) -> int:
        return self._current

    def setTileVisible(self, i: int, visible: bool) -> None:
        """Eintrag ein-/ausblenden; ist der gewählte betroffen, springt die Auswahl weiter.
        Sind alle ausgeblendet, wird currentChanged(-1) gesendet."""
        tile = self.tiles[i]
        if tile.isHidden() != visible:  # schon so
            return
        tile.setVisible(visible)
        if self.tiles[self._current].isHidden() or self._ind_y < 0 or (visible and not self._user_chose):
            nxt = next((j for j, t in enumerate(self.tiles) if not t.isHidden() and not t.footer), None)
            self._ind_y = -1.0  # Markierung springt ohne Animation
            if nxt is None:
                self.update()
                self.currentChanged.emit(-1)
            else:
                self.setCurrentIndex(nxt)
            return
        QTimer.singleShot(0, lambda: self._place(False))  # Einträge darüber haben sich verschoben

    def hasVisibleTiles(self) -> bool:
        return any(not t.isHidden() and not t.footer for t in self.tiles)

    def setCurrentIndex(self, i: int) -> None:
        if not 0 <= i < len(self.tiles) or self.tiles[i].isHidden():
            return
        self._current = i
        self.tiles[i].setChecked(True)
        self._place(animate=True)
        self.currentChanged.emit(i)

    def _place(self, animate: bool) -> None:
        if not self.tiles or self.tiles[self._current].isHidden():
            self._ind_y = -1.0
            self.update()
            return
        target = float(self.tiles[self._current].geometry().top())
        self._ind_anim.stop()
        dur = theme.ms(260)
        if not animate or dur == 0 or self._ind_y < 0:
            self._ind_y = target
            self.update()
            return
        self._ind_anim.setStartValue(self._ind_y)
        self._ind_anim.setEndValue(target)
        self._ind_anim.setDuration(dur)
        self._ind_anim.start()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        QTimer.singleShot(0, lambda: self._place(False))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self._place(False))

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if not self.tiles or self._ind_y < 0 or self.tiles[self._current].isHidden():
            return
        tile = self.tiles[self._current]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(10, self._ind_y, self.width() - 20, tile.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(EDGE))
        p.drawRoundedRect(r, 10, 10)
        p.setBrush(tile.hue)
        p.drawRoundedRect(QRectF(r.left(), r.top() + 14, 3, r.height() - 28), 1.5, 1.5)
        p.end()


# ---------------------------------------------------------------- Seitenreiter
class PageTabs(QWidget):
    """Reiter für die Seiten eines Geräts; Unterstrich in Kennfarbe gleitet zum aktiven Reiter."""

    currentChanged = pyqtSignal(int)

    def __init__(self, hue: str, parent=None) -> None:
        super().__init__(parent)
        self.hue = QColor(hue)
        self.buttons: list[QPushButton] = []
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(28, 14, 28, 0)
        self._lay.setSpacing(4)
        self._lay.addStretch(1)
        self._current = 0
        self._x, self._w = -1.0, 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setFixedHeight(56)

    def addTab(self, text: str) -> int:
        idx = len(self.buttons)
        b = QPushButton(text)
        b.setObjectName("pageTab")
        b.setCheckable(True)
        b.setAutoExclusive(True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        b.clicked.connect(lambda _=False, i=idx: self.setCurrentIndex(i))
        self._lay.insertWidget(self._lay.count() - 1, b)
        self.buttons.append(b)
        if idx == 0:
            b.setChecked(True)
        return idx

    def count(self) -> int:
        return len(self.buttons)

    def isTabVisible(self, i: int) -> bool:
        return not self.buttons[i].isHidden()

    def setTabVisible(self, i: int, visible: bool) -> None:
        self.buttons[i].setVisible(visible)
        if not visible and self._current == i:
            self.setCurrentIndex(next((j for j, b in enumerate(self.buttons) if not b.isHidden()), 0))
        QTimer.singleShot(0, lambda: self._place(False))

    def currentIndex(self) -> int:
        return self._current

    def setCurrentIndex(self, i: int) -> None:
        if not 0 <= i < len(self.buttons):
            return
        self._current = i
        self.buttons[i].setChecked(True)
        self._place(True)
        self.currentChanged.emit(i)

    def _on_anim(self, v) -> None:
        self._x, self._w = v.x(), v.y()
        self.update()

    def _place(self, animate: bool) -> None:
        if not self.buttons:
            return
        g = self.buttons[self._current].geometry()
        tx, tw = float(g.left() + 12), float(g.width() - 24)
        self._anim.stop()
        dur = theme.ms(240)
        if not animate or dur == 0 or self._x < 0:
            self._x, self._w = tx, tw
            self.update()
            return
        self._anim.setStartValue(QPointF(self._x, self._w))
        self._anim.setEndValue(QPointF(tx, tw))
        self._anim.setDuration(dur)
        self._anim.start()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        QTimer.singleShot(0, lambda: self._place(False))

    def showEvent(self, e) -> None:
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self._place(False))

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self.height() - 1
        p.setPen(QPen(QColor(EDGE), 1))
        p.drawLine(QPointF(28, y), QPointF(self.width() - 28, y))
        if self._x >= 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.hue)
            p.drawRoundedRect(QRectF(self._x, y - 2.5, self._w, 3), 1.5, 1.5)
        p.end()


# ---------------------------------------------------------------- Layout-Helfer
def page(title: str | None = None) -> tuple[QWidget, QVBoxLayout]:
    """Seite mit einheitlichen Rändern; scrollt, wenn das Fenster klein ist."""
    inner = QWidget()
    inner.setObjectName("page")
    v = QVBoxLayout(inner)
    v.setContentsMargins(28, 24, 28, 24)
    v.setSpacing(14)
    if title:
        t = QLabel(title)
        t.setObjectName("pageTitle")
        v.addWidget(t)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(inner)
    scroll.setObjectName("page")
    return scroll, v


def form_layout(parent: QWidget) -> QFormLayout:
    f = QFormLayout(parent)
    f.setHorizontalSpacing(20)
    f.setVerticalSpacing(10)
    f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
    return f


def labeled_slider(lo: int, hi: int, value: int, suffix: str = "") -> tuple[QWidget, QSlider]:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(lo, hi)
    s.setValue(value)
    lbl = QLabel(f"{value}{suffix}")
    lbl.setMinimumWidth(72)
    lbl.setFont(font(15, numeric=True))
    lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    s.valueChanged.connect(lambda v: lbl.setText(f"{v}{suffix}"))
    lay.addWidget(s, 1)
    lay.addWidget(lbl)
    return w, s


def hbox(*widgets, stretch_first: bool = True, stretch_end: bool = False) -> QWidget:
    """Widgets nebeneinander; das erste füllt die Breite (stretch_first) oder alle bleiben links (stretch_end)."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for i, x in enumerate(widgets):
        lay.addWidget(x, 1 if (i == 0 and stretch_first) else 0)
    if stretch_end:
        lay.addStretch()
    return w


def clear_layout(lay: QLayout) -> None:
    """Alle Einträge entfernen – Widgets werden gelöscht, verschachtelte Layouts mitgeleert."""
    while lay.count():
        item = lay.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def hint(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("hint")
    lbl.setWordWrap(True)
    return lbl


def repolish(w: QWidget) -> None:
    """Stylesheet neu anwenden, nachdem sich eine Property geändert hat."""
    w.style().unpolish(w)
    w.style().polish(w)


__all__ = [
    "BalanceMeter", "BatteryGauge", "DeviceNav", "DeviceTile", "LOW_BATTERY", "PageTabs", "ToggleSwitch",
    "app_icon", "clear_layout", "draw_battery", "draw_device_icon", "form_layout", "hbox", "hint",
    "labeled_slider", "page", "repolish",
]
