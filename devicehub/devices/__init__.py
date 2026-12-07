"""Verfügbare Gerätemodule – Reihenfolge = Reihenfolge in der Seitenleiste.

Neue Gerätetypen in modules() eintragen. Importe erst dort, damit z. B. der
Tastatur-Dienst dieses Paket nutzen kann, ohne die Oberfläche zu laden.
"""


def modules() -> list:
    from .bluetooth import BluetoothModule
    from .camera import CameraModule
    from .controller import ControllerModule
    from .headset import HeadsetModule
    from .hue import HueModule
    from .keyboard import KeyboardModule
    from .monitor import MonitorModule
    from .mouse import MouseModule
    from .phone import PhoneModule
    from .vr import VRModule
    return [HeadsetModule, KeyboardModule, MouseModule, ControllerModule, PhoneModule, CameraModule, VRModule, HueModule, MonitorModule,
            BluetoothModule]
