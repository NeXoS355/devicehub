"""Philips Hue – Lampen, Szenen, Bildschirm- und Musik-Sync. Logik im Paket `huesync`
(liegt neben devicehub, mit eigenen Tests in tests/).

engine.py  Laden und Sync-Steuerung (ohne Oberfläche)
room.py    Raumleiste (welche Lampe welchen Bildteil liest)
module.py  Seiten in der App
"""


def __getattr__(name):
    if name == "HueModule":
        from .module import HueModule
        return HueModule
    raise AttributeError(name)
