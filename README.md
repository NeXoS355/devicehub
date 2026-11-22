# Peripherie

Eine App für Linux (KDE Plasma), die PC-Zubehör an einem Ort einstellt: Akkustände, Equalizer,
Makrotasten, DPI, Monitorhelligkeit, Hue-Lampen und mehr. Sie läuft im Tray und blendet Geräte aus,
die nicht angeschlossen sind.

| Bereich | Was geht | Getestet mit |
|---|---|---|
| Headset | Akku, Sidetone, ChatMix, Equalizer (Hardware und PipeWire) | SteelSeries Arctis Nova 7 |
| Tastatur | G-Tasten mit Makros und Programmen, Profile M1–M3 | Logitech G710+ |
| Maus | Profile, DPI-Stufen, Tasten, Beleuchtung | Logitech G502 Proteus Spectrum |
| Controller | Live-Test, Stick-Drift, Vibration, Akku, Lightbar | Xbox One S |
| Smartphone | Akku, Speicher, Ordner im Dateimanager; kabellos über KDE Connect | iPhone 17 |
| Webcam | Vorschau, Bildregler, Einstellungen merken | – (vorbereitet) |
| VR | Anschluss-Prüfung, Firmware, Seriennummern | Oculus Rift CV1 |
| Licht | Lampen, Szenen, Bildschirm- und Musik-Sync | Philips Hue Bridge |
| Monitore | Helligkeit, Kontrast, Farbe, Eingang (DDC/CI) | Samsung U28E590, LG UltraGear |

Wie gut welches Gerät unterstützt wird und was ungetestet ist, steht in [KOMPATIBILITAET.md](KOMPATIBILITAET.md).

## Starten

```sh
python3 peripherie.py            # Fenster öffnen
python3 peripherie.py --tray     # nur im Tray starten
./install-desktop.sh             # Eintrag im Startmenü anlegen
./install-desktop.sh --autostart # zusätzlich beim Anmelden im Tray starten
```

Mit `--test-device` nutzt das Headset ein Testgerät von HeadsetControl und eine eigene Einstellungsdatei.

## Voraussetzungen

Python 3.10+ und PyQt6. Alles andere braucht nur der jeweilige Bereich; fehlt etwas, zeigt die App
dort, was zu installieren ist.

```sh
sudo pacman -S python-pyqt6                         # immer
sudo pacman -S headsetcontrol                       # Headset
sudo pacman -S python-evdev                         # Tastatur, Controller
sudo pacman -S libratbag python-gobject             # Maus (python-gobject auch für KDE Connect und Hue-Sync)
sudo pacman -S ddcutil                              # Monitore
sudo pacman -S libimobiledevice usbmuxd kio-extras  # iPhone
sudo pacman -S android-tools kdeconnect             # Android, kabellos (KDE Connect)
sudo pacman -S v4l-utils ffmpeg                     # Webcam
sudo pacman -S gst-plugin-pipewire python-numpy     # Hue-Bildschirm-Sync (numpy optional)
```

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
| `~/.config/peripherie/settings.json` | Einstellungen aller Bereiche |
| `~/.config/peripherie/g710.json` | Belegung der G-Tasten |
| `~/.config/huesync/config.json` | Hue-Kopplung und Sync-Einstellungen (gemeinsam mit `huesync` im Terminal) |

## Aufbau

```
peripherie.py        Starter
devicehub/
  app.py             Fenster, Seitenleiste, Tray
  core/              Konfiguration, Prozesse, USB, Geräteangaben, PipeWire
  devices/<bereich>/ je Gerätetyp: Logik ohne Oberfläche + module.py mit den Seiten
  ui/                Gestaltung und gemeinsame Widgets
huesync/             Philips-Hue-Steuerung, auch im Terminal nutzbar (eigenes README)
tests/               Tests für huesync
udev/, desktop/      udev-Regeln und Vorlagen für den Startmenü-Eintrag
```

Ein neuer Gerätetyp ist ein Ordner unter `devicehub/devices/` mit einer Klasse, die von
`DeviceModule` erbt; die Schnittstelle ist in [`devices/base.py`](devicehub/devices/base.py)
beschrieben. Im Tray fragen die Module ihre Geräte nur so oft ab, wie es für Akku und Warnungen nötig ist.

## huesync im Terminal

```sh
python3 -m huesync tui           # Terminal-Oberfläche
python3 -m huesync light list    # Lampen und Gruppen
```

Mehr in [huesync/README.md](huesync/README.md).

## Tests

```sh
python3 -m venv --system-site-packages .venv && .venv/bin/pip install pytest numpy
.venv/bin/python -m pytest tests -q
```
