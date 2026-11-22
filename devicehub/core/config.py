"""Einstellungen als JSON; jeder Gerätetyp bekommt einen eigenen Abschnitt."""

from __future__ import annotations

import json
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "devicehub"
# Frühere Namen der App, neuester zuerst: „Peripherie“ (bis Nov. 2026), davor „headset-manager“
_OLD_DIRS = [Path.home() / ".config" / "peripherie", Path.home() / ".config" / "headset-manager"]


def migrate_config_dir() -> None:
    """Einstellungen aus dem Ordner eines früheren App-Namens übernehmen (einmalig, beim Start).
    Gibt es den neuen Ordner schon, wird nichts angefasst – nie Daten überschreiben."""
    if CONFIG_DIR.exists():
        return
    old = next((d for d in _OLD_DIRS if d.is_dir()), None)
    if old is not None:
        try:
            old.rename(CONFIG_DIR)
        except OSError:
            pass


class Section(dict):
    """Abschnitt der Konfiguration (z. B. „headset“); speichert über die Wurzel."""

    def __init__(self, root: "Config", data: dict) -> None:
        super().__init__(data)
        self._root = root

    def set(self, key: str, value) -> None:
        self[key] = value
        self.save()

    def save(self) -> None:
        self._root.save()


class Config:
    def __init__(self, filename: str = "settings.json") -> None:
        self.path = CONFIG_DIR / filename
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.sections: dict[str, Section] = {}
        self._migrate()

    def _migrate(self) -> None:
        """Alte flache Datei (nur Headset) in den Abschnitt „headset“ verschieben."""
        if self.data and "headset" not in self.data and "_version" not in self.data:
            self.data = {"headset": self.data}
        self.data["_version"] = 2

    def section(self, name: str) -> Section:
        if name not in self.sections:
            self.sections[name] = Section(self, self.data.get(name, {}))
        return self.sections[name]

    def save(self) -> None:
        for name, sec in self.sections.items():
            self.data[name] = dict(sec)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        tmp.replace(self.path)
