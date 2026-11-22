"""Webcams über V4L2 (v4l2-ctl, ffmpeg für die Vorschau) – z. B. Logitech C920/C925e/C922/Brio.

Noch nicht an einer echten Webcam geprüft. Oculus-Rift-Sensoren sind ausgenommen (siehe devices/vr).

v4l2.py    Erkennung, Regler lesen/setzen (ohne Oberfläche)
module.py  Seiten in der App
"""


def __getattr__(name):
    if name == "CameraModule":
        from .module import CameraModule
        return CameraModule
    raise AttributeError(name)
