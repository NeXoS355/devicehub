"""Gestaltung: Farben, Schriften, Bewegung und Stylesheet.

Leitidee: Studio-Pult. Tinte-blaue Flächen, Signal-Amber nur für aktive Werte,
Rot für Mute und niedrigen Akku. Schrift: Barlow (DIN-artig, wie Gerätebeschriftungen).
"""

from __future__ import annotations

import configparser
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox, QScrollBar

# ---------------------------------------------------------------- Farben
INK = "#16222E"        # Fensterhintergrund
PANEL = "#1D2B39"      # Flächen
EDGE = "#2A3B4C"       # Kanten, Rillen
TEXT = "#E4E8EC"       # Text
MUTED = "#8494A5"      # Nebentext
AMBER = "#F0A43A"      # aktive Werte
RED = "#E5484D"        # Mute, niedriger Akku
GREEN = "#4CC38A"      # ausreichend, in Ordnung

# Kennfarben der Gerätetypen – nur für Symbol, Gerätemarkierung und Reiter-Unterstrich.
# Amber bleibt Werten und Reglern vorbehalten.
HUES = {"headset": "#6EC1C8", "keyboard": "#A493F2", "mouse": "#8FCB7A", "monitor": "#86A8E7",
        "controller": "#D98FC6",
        "camera": "#E3C06A", "vr": "#7FD3B0", "phone": "#9FB4C7",
        "light": "#FFB08A", "bluetooth": "#6FA8F5"}

FAMILY = "Barlow"
FAMILY_NUM = "Barlow Semi Condensed"
FONT_DIR = Path(__file__).resolve().parent / "fonts"


def load_fonts() -> None:
    for f in FONT_DIR.glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(f))


def anim_factor() -> float:
    """KDE-Animationsfaktor (0 = Animationen aus) respektieren."""
    try:
        cp = configparser.ConfigParser(strict=False, interpolation=None)
        cp.read(Path.home() / ".config" / "kdeglobals")
        return max(0.0, float(cp.get("KDE", "AnimationDurationFactor", fallback="1")))
    except (ValueError, configparser.Error):
        return 1.0


ANIM = 1.0  # wird in apply_theme gesetzt


def ms(base: int) -> int:
    """Dauer skalieren; bei schnellen KDE-Einstellungen nicht unter ein Mindestmaß,
    damit Bewegungen sichtbar bleiben – außer Animationen sind ganz aus."""
    if ANIM == 0:
        return 0
    return int(max(base * min(ANIM, 1.0), base * 0.45))


def font(size: float, weight: QFont.Weight = QFont.Weight.Normal, numeric: bool = False) -> QFont:
    f = QFont(FAMILY_NUM if numeric else FAMILY)
    f.setPixelSize(int(size))
    f.setWeight(weight)
    return f


STYLESHEET = f"""
* {{ font-family: "{FAMILY}"; font-size: 15px; color: {TEXT}; }}
QMainWindow, QWidget#page, QWidget#central {{ background: {INK}; }}
QWidget#sidebar {{ background: {PANEL}; border-right: 1px solid {EDGE}; }}
QLabel#deviceName {{ font-size: 28px; font-weight: 600; }}
QLabel#pageTitle {{ font-size: 22px; font-weight: 600; }}
QLabel#hint, QLabel[hint="true"] {{ color: {MUTED}; font-size: 13px; }}
QLabel#wordmark {{ font-size: 17px; font-weight: 600; color: {TEXT}; padding: 4px 18px 14px 18px; }}

QGroupBox {{
    background: {PANEL}; border: 1px solid {EDGE}; border-radius: 10px;
    margin-top: 30px; padding: 14px 16px 12px 16px;
}}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left; left: 4px; top: 4px;
    font-size: 16px; font-weight: 600; color: {TEXT};
}}
QGroupBox QLabel {{ background: transparent; }}

QPushButton {{
    background: transparent; border: 1px solid {EDGE}; border-radius: 8px;
    padding: 8px 16px; font-weight: 500;
}}
QPushButton:hover {{ border-color: {MUTED}; }}
QPushButton:pressed {{ background: {EDGE}; }}
QPushButton:focus {{ border-color: {AMBER}; }}
QPushButton:disabled {{ color: {MUTED}; border-color: {EDGE}; }}
QPushButton#primary {{ background: {AMBER}; color: {INK}; border: none; font-weight: 600; }}
QPushButton#primary:hover {{ background: #F5B65C; }}
QPushButton#primary:disabled {{ background: {EDGE}; color: {MUTED}; }}

QPushButton#micButton {{
    border-radius: 24px; padding: 12px 22px; font-weight: 600; font-size: 16px;
    border: 2px solid {EDGE};
}}
QPushButton#micButton[muted="true"] {{ background: {RED}; border-color: {RED}; color: white; }}
QPushButton#micButton[muted="false"] {{ border-color: {AMBER}; color: {AMBER}; }}
QPushButton#micButton:disabled {{ border-color: {EDGE}; color: {MUTED}; background: transparent; }}

QPushButton#navItem {{
    border: none; border-radius: 8px; text-align: left; padding: 10px 14px;
    color: {MUTED}; font-size: 15px; font-weight: 500; background: transparent;
}}
QPushButton#navItem:hover {{ color: {TEXT}; }}
QPushButton#navItem:checked {{ color: {TEXT}; }}
QPushButton#navItem:focus {{ border: 1px solid #3B4F63; }}
QPushButton#pageTab {{
    border: none; background: transparent; padding: 8px 12px; color: {MUTED};
    font-size: 15px; font-weight: 500; border-radius: 6px;
}}
QPushButton#pageTab:hover {{ color: {TEXT}; }}
QPushButton#pageTab:checked {{ color: {TEXT}; font-weight: 600; }}
QPushButton#pageTab:focus {{ border: 1px solid #3B4F63; }}
QLabel#sectionTitle {{ font-size: 18px; font-weight: 600; padding-top: 18px; }}
QLabel#navGroup {{ color: {MUTED}; font-size: 13px; font-weight: 600; padding: 14px 14px 4px 14px; }}
QLabel#batteryNote {{ color: {MUTED}; font-size: 13px; }}

QComboBox, QSpinBox {{
    background: {INK}; border: 1px solid {EDGE}; border-radius: 8px;
    padding: 6px 10px; min-height: 22px;
}}
QComboBox:focus, QSpinBox:focus {{ border-color: {AMBER}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {PANEL}; border: 1px solid {EDGE}; selection-background-color: {EDGE};
    outline: none; padding: 4px;
}}
QSpinBox::up-button, QSpinBox::down-button {{ width: 18px; border: none; }}

QSlider::groove:horizontal {{ height: 4px; background: {EDGE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {AMBER}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {TEXT}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px;
}}
QSlider::handle:horizontal:focus {{ background: {AMBER}; }}
QSlider::groove:vertical {{ width: 4px; background: {EDGE}; border-radius: 2px; }}
QSlider::handle:vertical {{
    background: {TEXT}; width: 18px; height: 10px; margin: 0 -7px; border-radius: 4px;
}}
QSlider::handle:vertical:focus {{ background: {AMBER}; }}
QSlider:disabled {{ }}
QSlider::sub-page:horizontal:disabled {{ background: {MUTED}; }}

QTextEdit {{
    background: {INK}; border: 1px solid {EDGE}; border-radius: 8px; padding: 8px;
    font-family: "{FAMILY_NUM}"; font-size: 13px;
}}
QStatusBar {{ background: {PANEL}; color: {MUTED}; border-top: 1px solid {EDGE}; }}
QStatusBar QLabel {{ color: {MUTED}; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {EDGE}; padding: 4px 8px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {EDGE}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QMenu {{ background: {PANEL}; border: 1px solid {EDGE}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {EDGE}; }}

QDialog {{ background: {INK}; }}
QLineEdit {{
    background: {INK}; border: 1px solid {EDGE}; border-radius: 8px; padding: 7px 10px;
}}
QLineEdit:focus {{ border-color: {AMBER}; }}
QRadioButton {{ spacing: 6px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 8px; border: 2px solid {MUTED}; }}
QRadioButton::indicator:checked {{ border-color: {AMBER}; background: {AMBER}; }}

QPushButton#segment {{ padding: 6px 14px; border-radius: 8px; min-width: 44px; }}
QPushButton#segment:checked {{ background: {EDGE}; border-color: {AMBER}; color: {TEXT}; }}

QLabel#keycap {{
    background: {INK}; border: 1px solid {EDGE}; border-bottom: 3px solid {EDGE};
    border-radius: 6px; min-width: 40px; min-height: 30px; font-weight: 600;
}}
QLabel[state="empty"] {{ color: {MUTED}; }}
QLabel[state="rec"] {{ color: {RED}; font-weight: 600; }}
QFrame#dpiStage {{ background: {INK}; border: 1px solid {EDGE}; border-radius: 10px; }}
QFrame#dpiStage[active="true"] {{ border-color: {AMBER}; }}
QFrame#dpiStage QLabel, QFrame#dpiStage QRadioButton {{ background: transparent; }}
QFrame#saveBar {{ background: {PANEL}; border: 1px solid {AMBER}; border-radius: 10px; }}
QFrame#saveBar QLabel {{ background: transparent; }}
QPushButton#colorButton {{ border: 1px solid {EDGE}; border-radius: 8px; padding: 8px 16px;
    font-family: "{FAMILY_NUM}"; min-width: 120px; text-align: left; }}
QLabel#macroView {{
    background: {INK}; border: 1px solid {EDGE}; border-radius: 8px; padding: 10px;
    font-family: "{FAMILY_NUM}";
}}
"""


class WheelGuard(QObject):
    """Mausrad über Reglern, Zahlenfeldern und Auswahllisten scrollt die Seite,
    statt den Wert zu ändern – sonst verstellt man beim Scrollen versehentlich Einstellungen."""

    GUARDED = (QAbstractSlider, QAbstractSpinBox, QComboBox)

    def eventFilter(self, obj, event) -> bool:
        if event.type() != QEvent.Type.Wheel or not isinstance(obj, self.GUARDED):
            return False
        if isinstance(obj, QScrollBar):
            return False  # Scrollbalken selbst normal scrollen lassen
        area = obj.parent()
        while area is not None and not isinstance(area, QAbstractScrollArea):
            area = area.parent()
        if area is not None:  # an die Seite weiterreichen
            QApplication.sendEvent(area.verticalScrollBar(), event)
        return True  # Wert nie per Mausrad ändern


_wheel_guard: WheelGuard | None = None


def apply_theme(app) -> None:
    global ANIM, _wheel_guard
    if _wheel_guard is None:
        _wheel_guard = WheelGuard(app)
        app.installEventFilter(_wheel_guard)
    ANIM = anim_factor()
    load_fonts()
    app.setFont(font(15))
    app.setStyleSheet(STYLESHEET)
