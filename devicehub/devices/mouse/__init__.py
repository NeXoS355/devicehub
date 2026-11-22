"""Mäuse über libratbag/ratbagd – getestet mit Logitech G502 Proteus Spectrum.

ratbag.py  D-Bus-Anbindung an ratbagd (ohne Oberfläche)
editor.py  Dialog zum Belegen einer Maustaste
module.py  Seiten in der App (lädt PyQt – daher erst bei Bedarf importiert)
"""


def __getattr__(name):
    if name == "MouseModule":
        from .module import MouseModule
        return MouseModule
    raise AttributeError(name)
