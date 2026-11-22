"""DeviceHub – Verwaltung von PC-Zubehör (Headset, Tastatur, Maus, Controller, Licht …).

Aufbau:
  core/     geräteunabhängige Helfer (Prozesse, Konfiguration, PipeWire, USB, Firmware)
  ui/       Theme und wiederverwendbare Widgets
  devices/  ein Modul pro Gerätetyp; jedes liefert eigene Seiten für die Seitenleiste
  app.py    Fensterhülle: Seitenleiste, Tray, Statusleiste
"""

APP_NAME = "DeviceHub"
