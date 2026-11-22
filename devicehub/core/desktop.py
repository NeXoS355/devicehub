"""Startmenü- und Autostart-Eintrag aus den Vorlagen in desktop/ erzeugen.

Die Einträge brauchen den absoluten Pfad dieses Ordners. Damit Umbenennen oder Verschieben
nichts kaputt macht, schreibt refresh() beim App-Start vorhandene Einträge neu, sobald sie
nicht mehr zum aktuellen Ort passen. Angelegt wird dabei nichts, was nicht schon da ist.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
TEMPLATES = APP_DIR / "desktop"
FILE_NAME = "devicehub.desktop"


def _targets() -> dict[str, Path]:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    conf = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return {
        "devicehub.desktop.in": data / "applications" / FILE_NAME,
        "devicehub-autostart.desktop.in": conf / "autostart" / FILE_NAME,
    }


def _render(template: str) -> str:
    return (TEMPLATES / template).read_text().replace("@APPDIR@", str(APP_DIR))


def install(autostart: bool = False) -> list[Path]:
    """Startmenü-Eintrag (und auf Wunsch Autostart) anlegen; gibt die geschriebenen Dateien zurück."""
    written = []
    for template, target in _targets().items():
        if "autostart" in template and not autostart:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_render(template))
        written.append(target)
    return written


def refresh() -> list[Path]:
    """Vorhandene Einträge auf den aktuellen Ordner umstellen; gibt die geänderten Dateien zurück."""
    changed = []
    for template, target in _targets().items():
        try:
            if not target.exists():
                continue
            text = _render(template)
            if target.read_text() != text:
                target.write_text(text)
                changed.append(target)
        except OSError:
            pass  # nicht lesbar/schreibbar: App trotzdem starten
    return changed
