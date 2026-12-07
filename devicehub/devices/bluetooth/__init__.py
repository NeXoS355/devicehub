"""Bluetooth – Adapter des PCs und verbundene bzw. gekoppelte Geräte, nur lesend.

Koppeln, Verbinden und Ein-/Ausschalten bleiben bei den Bluetooth-Einstellungen von KDE;
die App zeigt, was gerade verbunden ist, und im Reiter „Info“ Treiber, Chip und Firmware.

bluez.py   Erkennung über sysfs, BlueZ (busctl) und Kernel-Log (ohne Oberfläche)
module.py  Seiten in der App
"""


def __getattr__(name):
    if name == "BluetoothModule":
        from .module import BluetoothModule
        return BluetoothModule
    raise AttributeError(name)
