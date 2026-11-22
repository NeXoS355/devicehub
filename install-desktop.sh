#!/bin/sh
# Startmenü-Eintrag für Peripherie anlegen – mit dem Pfad dieses Ordners.
# Aufruf:  ./install-desktop.sh              nur Startmenü
#          ./install-desktop.sh --autostart  zusätzlich beim Anmelden im Tray starten
# Ein installierter Eintrag sorgt unter Wayland auch für das richtige Symbol in der Taskleiste.
set -e
dir=$(cd "$(dirname "$0")" && pwd)
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
sed "s|@APPDIR@|$dir|g" "$dir/desktop/peripherie.desktop.in" > "$apps/peripherie.desktop"
echo "Startmenü: $apps/peripherie.desktop"
if [ "$1" = "--autostart" ]; then
	auto="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
	mkdir -p "$auto"
	sed "s|@APPDIR@|$dir|g" "$dir/desktop/peripherie-autostart.desktop.in" > "$auto/peripherie.desktop"
	echo "Autostart: $auto/peripherie.desktop"
fi
