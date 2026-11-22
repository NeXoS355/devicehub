"""VR-Systeme – derzeit Oculus Rift CV1 (Headset, Hub, Sensoren): Anzeige und Anschluss-Prüfung.

Die Sensoren sind technisch UVC-Kameras, werden hier aber bewusst nicht als Webcam
behandelt (keine Vorschau, keine Regler) – Kalibrierung und Tracking macht die VR-Software.

rift.py    Erkennung und Prüfungen (ohne Oberfläche)
module.py  Seiten in der App
"""


def __getattr__(name):
    if name == "VRModule":
        from .module import VRModule
        return VRModule
    raise AttributeError(name)
