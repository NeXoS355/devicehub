"""Monitore über DDC/CI (ddcutil): Helligkeit, Kontrast, Farbe, Eingang, Ton.

ddc.py     Anbindung an ddcutil (ohne Oberfläche)
module.py  Seiten in der App (lädt PyQt – daher erst bei Bedarf importiert)
"""


def __getattr__(name):
    if name == "MonitorModule":
        from .module import MonitorModule
        return MonitorModule
    raise AttributeError(name)
