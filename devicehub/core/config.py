"""Einstellungen als JSON; jeder Gerätetyp bekommt einen eigenen Abschnitt."""

from __future__ import annotations

import json
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "peripherie"
_OLD_DIR = Path.home() / ".config" / "headset-manager"  # Name bis Nov. 2026


def migrate_config_dir() -> None:
    """Einstellungen aus dem alten Ordner übernehmen (einmalig, beim Start)."""
    if _OLD_DIR.is_dir() and not CONFIG_DIR.exists():
        try:
            _OLD_DIR.rename(CONFIG_DIR)
        except OSError:
            pass


migrate_config_dir()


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
