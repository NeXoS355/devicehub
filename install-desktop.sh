#!/bin/sh
# Startmenü-Eintrag für DeviceHub anlegen – mit dem Pfad dieses Ordners.
# Aufruf:  ./install-desktop.sh              nur Startmenü
#          ./install-desktop.sh --autostart  zusätzlich beim Anmelden im Tray starten
# Ein installierter Eintrag sorgt unter Wayland auch für das richtige Symbol in der Taskleiste.
# Wird der Ordner später verschoben, stellt die App die Einträge beim nächsten Start selbst um.
exec python3 "$(dirname "$0")/start.py" --install-desktop "$@"
