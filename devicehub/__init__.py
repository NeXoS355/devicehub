"""devicehub („Peripherie“) – Verwaltung von Peripheriegeräten (Headset, Tastatur, Maus).

Aufbau:
  core/     geräteunabhängige Helfer (Prozesse, Konfiguration, PipeWire, USB, Firmware)
  ui/       Theme und wiederverwendbare Widgets
  devices/  ein Modul pro Gerätetyp; jedes liefert eigene Seiten für die Seitenleiste
  app.py    Fensterhülle: Seitenleiste, Tray, Statusleiste
"""

APP_NAME = "Peripherie"
