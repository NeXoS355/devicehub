"""Prozesse starten, Arbeit im Hintergrund ausführen, USB-Infos lesen."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QObject, pyqtSignal


def run(cmd: list[str], timeout: float = 8.0) -> tuple[int, str]:
    """Befehl ausführen; liefert (Exitcode, stdout+stderr)."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except FileNotFoundError:
        return 127, f"{cmd[0]} nicht gefunden"
    except subprocess.TimeoutExpired:
        return 124, "Zeitüberschreitung"


def err_line(out: str, code: int) -> str:
    return out.splitlines()[-1] if out else str(code)


class _Dispatcher(QObject):
    call = pyqtSignal(object)


_dispatcher: _Dispatcher | None = None


def init_dispatcher() -> None:
    """Einmal im GUI-Thread aufrufen (beim Programmstart)."""
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
        _dispatcher.call.connect(lambda fn: fn())


def gui(fn: Callable[[], None]) -> None:
    """Funktion im GUI-Thread ausführen (aus beliebigem Thread aufrufbar)."""
    assert _dispatcher is not None, "init_dispatcher() fehlt"
    _dispatcher.call.emit(fn)


def background(work: Callable[[], object], done: Callable[[object], None] | None = None) -> None:
    """work() im Hintergrund ausführen, danach done(Ergebnis) im GUI-Thread."""
    def runner():
        result = work()
        if done is not None:
            gui(lambda: done(result))
    threading.Thread(target=runner, daemon=True).start()


def dir_signature(path: str, pattern: str = "*") -> frozenset[str]:
    """Billiger Vergleichswert für An- und Abstecken: die Namen der Einträge in einem sysfs-Ordner,
    z. B. dir_signature("/sys/bus/usb/devices"). Ändert sich der Wert, lohnt eine genaue Suche."""
    return frozenset(p.name for p in Path(path).glob(pattern))


def usb_devices(vid: str | None = None) -> list[dict]:
    """Alle USB-Geräte (optional nur eines Herstellers) mit Angaben aus /sys – je Gerät einzeln,
    auch wenn mehrere dieselbe USB-ID haben (z. B. zwei gleiche Sensoren)."""
    out = []
    for d in sorted(Path("/sys/bus/usb/devices").glob("[0-9]*-*")):
        if ":" in d.name:
            continue  # Schnittstellen, keine Geräte
        try:
            v = (d / "idVendor").read_text().strip()
            if vid and v != vid.lower().removeprefix("0x"):
                continue
            bcd = (d / "bcdDevice").read_text().strip()
            rd = lambda n: (d / n).read_text().strip() if (d / n).exists() else ""  # noqa: E731
            out.append({"path": d.name, "dir": d, "vid": v, "pid": rd("idProduct"), "product": rd("product"),
                        "bcd": bcd, "fw": f"{int(bcd[:2], 16)}.{bcd[2:]}", "serial": rd("serial") or "–",
                        "speed": int(rd("speed") or 0), "bus": int(rd("busnum") or 0)})
        except (OSError, ValueError):
            continue
    return out


def usb_speed_text(mbit: int) -> str:
    return {1: "USB 1.0", 12: "USB 1.1 (12 Mbit/s)", 480: "USB 2.0 (480 Mbit/s)", 5000: "USB 3 (5 Gbit/s)",
            10000: "USB 3.1 (10 Gbit/s)", 20000: "USB 3.2 (20 Gbit/s)"}.get(mbit, f"{mbit} Mbit/s")


def usb_info(vid: str, pid: str) -> dict:
    """Firmware-Revision, Port und Seriennummer eines USB-Geräts aus /sys."""
    vid, pid = vid.lower().removeprefix("0x"), pid.lower().removeprefix("0x")
    for d in Path("/sys/bus/usb/devices").glob("*"):
        try:
            if (d / "idVendor").read_text().strip() == vid and \
               (d / "idProduct").read_text().strip() == pid:
                bcd = (d / "bcdDevice").read_text().strip()
                return {
                    "path": d.name,
                    "bcd": bcd,
                    "fw": f"{int(bcd[:2], 16)}.{bcd[2:]}",
                    "serial": (d / "serial").read_text().strip() if (d / "serial").exists() else "–",
                }
        except (OSError, ValueError):
            continue
    return {}


def os_family(os_release: str | None = None) -> str:
    """arch | debian | fedora | unknown – aus /etc/os-release (ID und ID_LIKE)."""
    if os_release is None:
        try:
            os_release = Path("/etc/os-release").read_text()
        except OSError:
            return "unknown"
    ids: set[str] = set()
    for line in os_release.splitlines():
        if line.startswith(("ID=", "ID_LIKE=")):
            ids |= set(line.split("=", 1)[1].strip().strip('"').split())
    for fam, names in (("arch", {"arch"}), ("debian", {"debian", "ubuntu"}), ("fedora", {"fedora", "rhel"})):
        if ids & names:
            return fam
    return "unknown"
