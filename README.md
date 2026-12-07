# DeviceHub

Eine App für Linux (KDE Plasma), die PC-Zubehör an einem Ort einstellt: Akkustände, Equalizer,
Makrotasten, DPI, Monitorhelligkeit, Hue-Lampen und mehr. Sie läuft im Tray und blendet Geräte aus,
die nicht angeschlossen sind.

| Bereich | Was geht | Getestet mit |
|---|---|---|
| Headset | Akku, Sidetone, ChatMix, Equalizer (Hardware und PipeWire) | SteelSeries Arctis Nova 7 |
| Tastatur | G-Tasten mit Makros und Programmen, Profile M1–M3 | Logitech G710+ |
| Maus | Profile, DPI-Stufen, Tasten, Beleuchtung | Logitech G502 Proteus Spectrum |
| Controller | Live-Test, Stick-Drift, Vibration, Akku, Lightbar | Xbox One S |
| Mobile | Akku, Speicher, Ordner im Dateimanager, iPhone/iPad-Backup und -Update; kabellos über KDE Connect | iPhone 17, iPad (A16) |
| Webcam | Vorschau, Bildregler, Einstellungen merken | – (vorbereitet) |
| VR | Anschluss-Prüfung, Firmware, Seriennummern | Oculus Rift CV1 |
| Licht | Lampen, Szenen, Bildschirm- und Musik-Sync | Philips Hue Bridge |
| Monitore | Helligkeit, Kontrast, Farbe, Eingang (DDC/CI) | Samsung U28E590, LG UltraGear |
| Bluetooth | Verbundene und gekoppelte Geräte mit Akku und Profilen; Treiber, Chip und Firmware des Adapters | – (ungetestet, kein Adapter vorhanden) |

Wie gut welches Gerät unterstützt wird und was ungetestet ist, steht in [KOMPATIBILITAET.md](KOMPATIBILITAET.md).

## Starten

```sh
python3 start.py            # Fenster öffnen
python3 start.py --tray     # nur im Tray starten
./install-desktop.sh             # Eintrag im Startmenü anlegen
./install-desktop.sh --autostart # zusätzlich beim Anmelden im Tray starten
```

Mit `--test-device` nutzt das Headset ein Testgerät von HeadsetControl und eine eigene Einstellungsdatei.

## Voraussetzungen

Immer: Python 3.10+ und PyQt6 (`sudo pacman -S python-pyqt6` bzw. `sudo apt install python3-pyqt6`).

Alles andere braucht nur das jeweilige Modul. Unter **Einstellungen** (unten in der Seitenleiste)
lassen sich Module ein- und ausschalten; abgeschaltete lädt die App gar nicht. Ohne eigene Wahl ist ein
Modul an, sobald seine notwendigen Programme installiert sind. Dieselbe Seite listet je Modul, was
notwendig und was optional ist, mit dem Installationsbefehl für das eigene System (apt, dnf oder pacman
– zum Kopieren oder direkt im Terminal ausführen). Die Tabelle hier ist die Kurzfassung.

| Modul | Pflicht | Optional | Arch (pacman) | Ubuntu/Mint (apt) |
|---|---|---|---|---|
| Headset | headsetcontrol | PipeWire (Software-EQ) | `headsetcontrol` | `headsetcontrol`¹ |
| Tastatur, Controller | python-evdev | – | `python-evdev` | `python3-evdev` |
| Maus | libratbag, python-gobject | – | `libratbag python-gobject` | `ratbagd python3-gi` |
| Mobile | – | iPhone/iPad, Android, KDE Connect | `libimobiledevice usbmuxd kio-extras android-tools kdeconnect` | `libimobiledevice-utils usbmuxd kio-extras adb kdeconnect` |
| Webcam | v4l-utils, ffmpeg | – | `v4l-utils ffmpeg` | `v4l-utils ffmpeg` |
| VR | – | – | – | – |
| Licht (Hue) | – | Bildschirm-Sync, numpy | `gst-plugin-pipewire python-gobject python-numpy` | `gstreamer1.0-pipewire python3-gi python3-numpy` |
| Monitore | ddcutil | – | `ddcutil` | `ddcutil` |
| Bluetooth | BlueZ (Dienst läuft) | – | `bluez` + `sudo systemctl enable --now bluetooth` | vorinstalliert |

¹ nicht in allen Paketquellen – sonst von [GitHub](https://github.com/Sapd/HeadsetControl).
iPhone/iPad-Update braucht zusätzlich idevicerestore: Knopf „Fehlende Programme installieren“ im
Reiter „Update“ (Arch: libirecovery aus dem AUR + `packaging/idevicerestore/PKGBUILD`).

Für zwei Geräte gibt es udev-Regeln in [`udev/`](udev/): die Live-Abfrage der G502 und die Lightbar
von PlayStation-Controllern. Einrichten:

```sh
sudo cp udev/*.rules /etc/udev/rules.d/ && sudo udevadm control --reload
```

Die G-Tasten der Tastatur führt ein eigener Benutzerdienst aus, damit sie auch bei geschlossenem
Fenster funktionieren. Er lässt sich in der App unter Tastatur → Dienst einrichten.

## Einstellungen

| Datei | Inhalt |
|---|---|
| `~/.config/devicehub/settings.json` | Einstellungen aller Bereiche, Abschnitt `app.modules`: ein-/ausgeschaltete Module |
| `~/.config/devicehub/g710.json` | Belegung der G-Tasten |
| `~/.config/huesync/config.json` | Hue-Kopplung und Sync-Einstellungen |

## Aufbau

```
start.py             Starter
devicehub/
  app.py             Fenster, Seitenleiste, Tray
  core/              Konfiguration, Prozesse, USB, Geräteangaben, PipeWire
  devices/<bereich>/ je Gerätetyp: Logik ohne Oberfläche + module.py mit den Seiten
  ui/                Gestaltung und gemeinsame Widgets
huesync/             Philips-Hue-Logik ohne Oberfläche (technische Details im eigenen README)
tests/               Tests für huesync
udev/, desktop/      udev-Regeln und Vorlagen für den Startmenü-Eintrag
```

Ein neuer Gerätetyp ist ein Ordner unter `devicehub/devices/` mit einer Klasse, die von
`DeviceModule` erbt; die Schnittstelle ist in [`devices/base.py`](devicehub/devices/base.py)
beschrieben. Dazu kommt ein Eintrag in `REGISTRY` in
[`devices/__init__.py`](devicehub/devices/__init__.py): Name, Symbol, Kurzbeschreibung und was das
Modul braucht – daraus entstehen Einstellungsseite und Standard-Auswahl, ohne das Modul zu laden. Im Tray fragen die Module ihre Geräte nur so oft ab, wie es für Akku und Warnungen nötig ist.

## Tests

```sh
python3 -m unittest discover -s tests
```

Die Tests decken die Hue-Logik ab (Zonen, Protokoll, Musik-Analyse samt Photosensitivitäts-Grenze),
außerdem Backup/Update fürs iPhone und das Auslesen von BlueZ und Kernel-Log für Bluetooth.
Sie brauchen nur Python; mit `python-numpy` laufen zusätzlich die Vergleiche gegen numpy.
