"""Live-Abfrage von Logitech-Mäusen über HID++ 2.0 – nur lesende Anfragen.

ratbagd liest die Maus nur beim Start aus und bemerkt nicht, wenn an der Maus
DPI-Stufe oder Profil gewechselt werden. Diese Werte fragen wir direkt ab.

Benötigt Zugriff auf das hidraw-Gerät (udev-Regel udev/70-peripherie-logitech-g502.rules).
Am Gerät geprüft (G502 Proteus Spectrum): Profil, DPI-Stufe und Sensor-DPI stimmen
mit dem Zustand der Maus überein.
"""

from __future__ import annotations

import os
import select
import threading
import time
from pathlib import Path

LOGITECH = 0x046D
SWID = 0x0A                    # Kennung unserer Anfragen (ratbagd nutzt eine andere)
FEATURE_ROOT = 0x0000
FEATURE_ADJUSTABLE_DPI = 0x2201
FEATURE_ONBOARD_PROFILES = 0x8100
# Funktionen von 0x8100 (wie in libratbag hidpp20.c)
OP_GET_MODE, OP_GET_CURRENT_PROFILE, OP_GET_CURRENT_DPI_INDEX = 0x2, 0x4, 0xB


def find_hidpp_hidraw(vid: int, pid: int) -> str | None:
    """hidraw-Gerät mit HID++-Reports (0x10/0x11) für diese USB-ID."""
    for d in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            ue = (d / "device" / "uevent").read_text()
            if f"HID_ID=0003:0000{vid:04X}:0000{pid:04X}" not in ue:
                continue
            desc = (d / "device" / "report_descriptor").read_bytes()
        except OSError:
            continue
        if b"\x85\x11" in desc and b"\x06\x00\xff" in desc:  # Report-ID 0x11, Vendor-Seite
            return f"/dev/{d.name}"
    return None


class HidppLive:
    def __init__(self, path: str) -> None:
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.lock = threading.Lock()
        self.idx_profiles = self._feature_index(FEATURE_ONBOARD_PROFILES)
        self.idx_dpi = self._feature_index(FEATURE_ADJUSTABLE_DPI)

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass

    def _request(self, feat_idx: int, func: int, params: bytes = b"", timeout: float = 0.5) -> bytes | None:
        msg = bytes([0x11, 0xFF, feat_idx, (func << 4) | SWID]) + params
        with self.lock:
            # alte Nachrichten verwerfen (hidraw verteilt Antworten an alle Leser)
            while select.select([self.fd], [], [], 0)[0]:
                os.read(self.fd, 32)
            os.write(self.fd, msg.ljust(20, b"\0"))
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if not select.select([self.fd], [], [], 0.05)[0]:
                    continue
                r = os.read(self.fd, 32)
                if len(r) < 5 or r[0] not in (0x10, 0x11) or r[1] != 0xFF:
                    continue
                if r[2] == feat_idx and r[3] == ((func << 4) | SWID):
                    return r[4:]
                if r[2] == 0xFF and r[3] == feat_idx and (r[4] & 0x0F) == SWID:
                    return None  # Fehlerantwort der Maus
        return None

    def _feature_index(self, feature: int) -> int | None:
        r = self._request(0x00, 0, bytes([feature >> 8, feature & 0xFF]))
        return r[0] if r and r[0] else None

    def state(self) -> dict:
        """{'onboard': bool, 'profile': Index ab 0 | None, 'dpi_index': int | None, 'dpi': int | None}"""
        out = {"onboard": None, "profile": None, "dpi_index": None, "dpi": None}
        if self.idx_profiles is not None:
            r = self._request(self.idx_profiles, OP_GET_MODE)
            out["onboard"] = bool(r) and r[0] == 1
            r = self._request(self.idx_profiles, OP_GET_CURRENT_PROFILE)
            if r:
                addr = (r[0] << 8) | r[1]
                # Benutzerprofile liegen ab Adresse 0x0001; 0x01xx wären fest eingebaute (ROM)
                out["profile"] = addr - 1 if 1 <= addr <= 0xFF else None
            r = self._request(self.idx_profiles, OP_GET_CURRENT_DPI_INDEX)
            if r:
                out["dpi_index"] = r[0]
        if self.idx_dpi is not None:
            r = self._request(self.idx_dpi, 2, b"\x00")  # getSensorDpi(Sensor 0)
            if r:
                out["dpi"] = (r[1] << 8) | r[2]
        return out
