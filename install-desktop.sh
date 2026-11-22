#!/bin/sh
# Startmenü-Eintrag für DeviceHub anlegen – mit dem Pfad dieses Ordners.
# Aufruf:  ./install-desktop.sh              nur Startmenü
#          ./install-desktop.sh --autostart  zusätzlich beim Anmelden im Tray starten
# Ein installierter Eintrag sorgt unter Wayland auch für das richtige Symbol in der Taskleiste.
set -e
dir=$(cd "$(dirname "$0")" && pwd)
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
sed "s|@APPDIR@|$dir|g" "$dir/desktop/devicehub.desktop.in" > "$apps/devicehub.desktop"
echo "Startmenü: $apps/devicehub.desktop"
if [ "$1" = "--autostart" ]; then
	auto="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
	mkdir -p "$auto"
	sed "s|@APPDIR@|$dir|g" "$dir/desktop/devicehub-autostart.desktop.in" > "$auto/devicehub.desktop"
	echo "Autostart: $auto/devicehub.desktop"
fi
