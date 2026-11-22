"""Philips Hue – Lampen, Szenen, Bildschirm- und Musik-Sync. Logik im Paket `huesync`
(liegt neben devicehub, auch im Terminal nutzbar: python3 -m huesync tui).

engine.py  Laden und Sync-Steuerung (ohne Oberfläche)
room.py    Raumleiste (welche Lampe welchen Bildteil liest)
module.py  Seiten in der App
"""


def __getattr__(name):
    if name == "HueModule":
        from .module import HueModule
        return HueModule
    raise AttributeError(name)
