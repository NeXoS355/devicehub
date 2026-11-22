"""Schnittstelle zwischen Fensterhülle und Gerätemodulen.

Ein neuer Gerätetyp (z. B. Maus über libratbag/ratbagctl, Tastatur über OpenRGB)
wird so ergänzt:

  1. Ordner devices/<typ>/ anlegen, Klasse von DeviceModule ableiten
  2. key, title, kind setzen (Kennfarbe in ui.theme.HUES);
     build_pages() liefert die Seiten (Reiter oben)
  3. optional: status_text(), battery(), tray_actions(), on_tray_middle_click(), shutdown(),
     set_background() – im Tray keine unnötigen Abfragen
  4. Klasse in devices/__init__.py in MODULES eintragen

Das Modul spricht nur über `host` mit dem Fenster (Meldungen, Tray, Seiten
ein-/ausblenden) und hat einen eigenen Konfigurationsabschnitt `self.cfg`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from PyQt6.QtCore import QObject
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QWidget

if TYPE_CHECKING:
    from ..core.config import Config


@dataclass
class BatteryState:
    device: str            # Anzeigename, z. B. „Arctis Nova 7 Gen 2“
    level: int | None      # 0–100 oder None (unbekannt / aus)
    charging: bool = False
    text: str = ""         # Klartext, z. B. „84 %“ oder „Headset ausgeschaltet“


class Host(Protocol):
    """Was die Fensterhülle den Modulen anbietet."""
    config: "Config"
    test_mode: bool

    def message(self, text: str, timeout_ms: int = 5000) -> None: ...
    def notify(self, text: str, warning: bool = False) -> None: ...
    def set_page_visible(self, page: QWidget, visible: bool) -> None: ...
    def battery_changed(self) -> None: ...
    def status_changed(self) -> None: ...


def missing_module(module: str, package: str) -> list[str]:
    """Für missing_requirements(): [] wenn das Python-Modul da ist, sonst der Installationshinweis."""
    import importlib.util
    return [] if importlib.util.find_spec(module) else [f"{package} (sudo pacman -S {package})"]


class DeviceModule(QObject):
    key: str = ""      # Name des Konfigurationsabschnitts
    title: str = ""    # Name in der Geräteleiste, z. B. „Headset“
    kind: str = ""     # Symbol: headset | keyboard | mouse (siehe ui.widgets.draw_device_icon)

    def __init__(self, host: Host) -> None:
        super().__init__()
        self.host = host
        self.cfg = host.config.section(self.key)

    @classmethod
    def missing_requirements(cls) -> list[str]:
        """Fehlende Programme (z. B. ['headsetcontrol']) – dann wird ein Hinweis gezeigt."""
        return []

    def build_pages(self) -> list[tuple[str, QWidget]]:
        """Seiten als (Titel, Widget); wird einmal beim Start aufgerufen."""
        raise NotImplementedError

    def start(self) -> None:
        """Nach dem Aufbau des Fensters: Erkennung und Abfragen starten."""

    def shutdown(self) -> None:
        """Beim Beenden: Prozesse stoppen, Änderungen zurücknehmen."""

    def on_window_shown(self) -> None:
        """Fenster wurde geöffnet – guter Zeitpunkt für eine Aktualisierung."""

    def set_background(self, background: bool) -> None:
        """Fenster versteckt/minimiert (True) oder wieder sichtbar (False).
        Im Hintergrund nur abfragen, was Tray und Hintergrundfunktionen brauchen (z. B. Akku)."""

    def available(self) -> bool:
        """Passendes Gerät angeschlossen? Sonst wird das Modul in der Seitenleiste ausgeblendet.
        Bei Änderungen host.status_changed() aufrufen."""
        return True

    def device_info(self) -> list:
        """Verbundene Geräte für den Reiter „Info“ (core.deviceinfo.Target): Angaben, die man
        selten braucht – USB-ID, Seriennummer, Treiber, Firmware."""
        return []

    def battery(self) -> BatteryState | None:
        """Akkustand für Tray-Symbol und Tooltip (None = Gerät hat keinen Akku)."""
        return None

    def status_text(self) -> str:
        """Zweite Zeile in der Geräteleiste, z. B. „Arctis Nova 7, 84 %“.
        Bei Änderungen host.status_changed() aufrufen."""
        return ""

    def tray_actions(self) -> list[QAction]:
        return []

    def on_tray_middle_click(self) -> bool:
        """True, wenn das Modul den Mittelklick aufs Tray-Symbol übernommen hat."""
        return False
