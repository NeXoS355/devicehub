"""Programme für Backup und Update von iPhone/iPad: prüfen und Installationsbefehl je nach System.

Installiert wird nie still im Hintergrund, sondern sichtbar im Terminal (core.terminal), damit man
Befehl, Paketauswahl und Passwortabfrage selbst sieht.

idevicerestore auf Arch: Das AUR-Paket „idevicerestore“ baut die Version 1.0.0 von 2020, die neue
Geräte/Systeme nicht kennt; „idevicerestore-git“ ersetzt nebenbei libimobiledevice & Co. durch
Git-Stände. Deshalb liegt in packaging/idevicerestore ein eigenes PKGBUILD, das einen festen,
geprüften Commit gegen die System-Bibliotheken baut (dazu libirecovery 1.4.0 aus dem AUR).
"""

from __future__ import annotations

import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

from ...core.system import os_family  # noqa: F401  (auch für Tests/Aufrufer hier)

PKGBUILD_DIR = Path(__file__).resolve().parents[3] / "packaging" / "idevicerestore"


@dataclass(frozen=True)
class Tool:
    binary: str
    purpose: str


TOOLS = [Tool("idevicebackup2", "Backup"), Tool("usbmuxd", "Verbindung"), Tool("idevicerestore", "Update")]

# Paketnamen je Paketverwaltung
APT = {"idevicebackup2": "libimobiledevice-utils", "usbmuxd": "usbmuxd", "idevicerestore": "idevicerestore"}
DNF = {"idevicebackup2": "libimobiledevice-utils", "usbmuxd": "usbmuxd", "idevicerestore": "idevicerestore"}
PACMAN = {"idevicebackup2": "libimobiledevice", "usbmuxd": "usbmuxd"}  # idevicerestore: eigenes PKGBUILD


def missing() -> list[Tool]:
    return [t for t in TOOLS if not shutil.which(t.binary)]


def missing_text(tools: list[Tool]) -> str:
    return ", ".join(f"{t.binary} ({t.purpose})" for t in tools)


def aur_helper() -> str | None:
    return next((h for h in ("paru", "yay") if shutil.which(h)), None)


def source(tool: Tool, family: str | None = None, helper: str | None = "auto") -> str:
    """Woher das Programm käme, als Klartext – z. B. „Arch-Paketquelle (pacman)“."""
    family = family or os_family()
    if family == "debian":
        return f"Paketquelle der Distribution (apt, Paket {APT[tool.binary]})"
    if family == "fedora":
        return f"Paketquelle der Distribution (dnf, Paket {DNF[tool.binary]})"
    if family != "arch":
        return "unbekannt – bitte über die Paketverwaltung des Systems installieren"
    if tool.binary in PACMAN:
        return f"Arch-Paketquelle (pacman, Paket {PACMAN[tool.binary]})"
    helper = aur_helper() if helper == "auto" else helper
    via = f"über {helper}" if helper else "mit makepkg"
    return ("selbst gebaut aus packaging/idevicerestore/PKGBUILD (Quellcode von GitHub, libimobiledevice), "
            f"dazu libirecovery aus dem AUR ({via})")


def install_command(tools: list[Tool], family: str | None = None, helper: str | None = "auto") -> str | None:
    """Shell-Befehl, der die fehlenden Programme installiert, oder None, wenn das System unbekannt ist."""
    if not tools:
        return None
    family = family or os_family()
    names = [t.binary for t in tools]
    if family == "debian":
        return "sudo apt install " + " ".join(dict.fromkeys(APT[n] for n in names))
    if family == "fedora":
        return "sudo dnf install " + " ".join(dict.fromkeys(DNF[n] for n in names))
    if family != "arch":
        return None
    helper = aur_helper() if helper == "auto" else helper
    repo = list(dict.fromkeys(PACMAN[n] for n in names if n in PACMAN))
    steps = []
    if "idevicerestore" in names:
        if helper:
            steps.append(f"{helper} -S --needed " + " ".join([*repo, "libirecovery"]))
        else:
            steps.append("sudo pacman -S --needed " + " ".join([*repo, "base-devel", "git"]))
            steps.append('d=$(mktemp -d) && git clone https://aur.archlinux.org/libirecovery.git "$d/libirecovery" '
                         '&& (cd "$d/libirecovery" && makepkg -si --needed)')
        steps.append(f'd=$(mktemp -d) && cp {shlex.quote(str(PKGBUILD_DIR / "PKGBUILD"))} "$d" '
                     '&& (cd "$d" && makepkg -si)')
    elif repo:
        steps.append("sudo pacman -S --needed " + " ".join(repo))
    return " && ".join(steps)
