"""Tastaturen – derzeit Logitech G710+ (G1–G6, M1–M3, MR).

g710.py    Protokoll, Belegungen, Zustand (ohne Oberfläche)
daemon.py  Hintergrunddienst, der die Tasten ausführt
service.py systemd-Benutzerdienst einrichten/steuern
module.py  Seiten in der App (lädt PyQt – daher erst bei Bedarf importiert)
"""


def __getattr__(name):
    if name == "KeyboardModule":
        from .module import KeyboardModule
        return KeyboardModule
    raise AttributeError(name)
