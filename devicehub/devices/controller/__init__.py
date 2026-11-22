"""Gamepads über evdev – Xbox (xpad, hid-microsoft, xpadneo), PlayStation (hid-playstation), andere.

gamepad.py Erkennung, Belegung, Akku, Vibration, Lightbar (ohne Oberfläche)
view.py    Live-Ansicht der Tasten und Sticks
module.py  Seiten in der App (lädt PyQt – daher erst bei Bedarf importiert)
"""


def __getattr__(name):
    if name == "ControllerModule":
        from .module import ControllerModule
        return ControllerModule
    raise AttributeError(name)
