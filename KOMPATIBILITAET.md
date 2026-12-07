# Kompatibilitätsliste – DeviceHub

Stand: 22.11.2026 · ✅ am Gerät getestet · 🟡 sollte funktionieren, ungetestet · ❌ nicht unterstützt

## Übersicht

| Gerätetyp | Getestetes Gerät | USB-ID | Backend | Andere Modelle |
|---|---|---|---|---|
| Headset | SteelSeries Arctis Nova 7 | `1038:227e` | HeadsetControl 4.3.0 + PipeWire | 🟡 alle Headsets, die HeadsetControl kennt |
| Tastatur | Logitech G710+ | `046d:c24d` | eigenes HID-Protokoll (hidraw + evdev/uinput) | ❌ nur G710+ |
| Maus | Logitech G502 Proteus Spectrum | `046d:c332` | libratbag (ratbagd) + HID++ 2.0 | 🟡 libratbag-Mäuse, mit Einschränkungen |
| Controller | Xbox One S Controller (USB) | `045e:02ea` | evdev (Kernel-Treiber xpad / hid-playstation) | 🟡 PlayStation, andere Xbox-Modelle, generische Gamepads |
| Mobile | iPhone 17 (iOS 27.2.1), iPad (A16) (iPadOS 27.2.1) | `05ac:12a8` | libimobiledevice + usbmuxd / adb | 🟡 andere iPhones/iPads, Android-Telefone |
| Webcam | – (keine vorhanden) | – | V4L2 (v4l2-ctl, ffmpeg) | 🟡 UVC-Webcams, z. B. Logitech C920/C922/C925e/Brio |
| VR | Oculus Rift CV1 (Headset + 2 Sensoren) | `2833:0031`, `0211` | sysfs (nur lesend) | 🟡 Rift DK2 (erkannt, ungetestet) |
| Licht | Philips Hue Bridge (BSB002) mit 4 Lampen | – (Netzwerk) | `huesync` (CLIP v2, Entertainment-API) | 🟡 jede Hue Bridge der 2. Generation |
| Monitor | Samsung U28E590, LG UltraGear | – (I²C) | DDC/CI über ddcutil 3.x | 🟡 alle Monitore mit DDC/CI |
| Bluetooth | – (kein Adapter vorhanden) | – | sysfs + BlueZ (busctl) + Kernel-Log, nur lesend | 🟡 alle Adapter mit Linux-Treiber |

---

## Headset

- **Getestet:** SteelSeries Arctis Nova 7 (`1038:227e`) ✅
- **Weitere Modelle:** 🟡 Alle Headsets, die HeadsetControl unterstützt (SteelSeries, Logitech, Corsair, HyperX, Roccat u. a.;
  Liste: `headsetcontrol` README). Die App fragt die Funktionen des Geräts ab und **blendet nicht unterstützte aus**.
- **Benötigt:** `headsetcontrol`, PipeWire (`pw-cli`)

| Funktion | Capability | Arctis Nova 7 |
|---|---|---|
| Akkustand (Tray-Symbol) | `CAP_BATTERY_STATUS` | ✅ |
| Sidetone / Sidetone-Status | `CAP_SIDETONE`, `CAP_SIDETONE_STATUS` | ✅ |
| ChatMix | `CAP_CHATMIX_STATUS` | ✅ |
| Hardware-Equalizer + Presets | `CAP_EQUALIZER`, `CAP_EQUALIZER_PRESET` | ✅ |
| Automatisch ausschalten | `CAP_INACTIVE_TIME` | ✅ |
| Mikrofon-Lautstärke, Mute-LED-Helligkeit, Lautstärkebegrenzer | div. | ✅ |
| Bluetooth beim Einschalten / Anruflautstärke | `CAP_BT_WHEN_POWERED_ON`, `CAP_BT_CALL_VOLUME` | ✅ |
| Mute-Knopf auslesen | `CAP_MICROPHONE_MUTE_STATUS` | ❌ (Hinweis in der App) |
| Mikrofon angesteckt | `CAP_MICROPHONE_ATTACHMENT_STATUS` | ❌ |
| Beleuchtung, Sprachansagen, Benachrichtigungston, ANC | div. | ❌ |
| Software-EQ (10 Bänder, PipeWire filter-chain) | – | ✅ geräteunabhängig |

## Tastatur

- **Unterstützt:** nur **Logitech G710+** (`046d:c24d`) ✅ – Protokoll fest im Code (`devices/keyboard/g710.py`).
- **Funktionen:** G1–G6 belegen (Tasten, Makros, Programme; Modi einmal / halten / an-aus),
  Profile M1–M3 mit LED, Makroaufnahme über MR. Läuft als Benutzerdienst `devicehub-g710.service`.
- **Benötigt:** `python-evdev`, Zugriff auf `hidraw` und `/dev/uinput`
- Andere Tastaturen: ❌ (vorgesehen laut `devices/base.py`: z. B. über OpenRGB)

## Maus

- **Getestet:** Logitech G502 Proteus Spectrum (`046d:c332`) ✅
- **Weitere Modelle:** 🟡 Mäuse, die libratbag unterstützt (`ratbagctl list`). Einschränkungen:
  - Tastennamen und -lage (Grafik im Reiter „Tasten“) sind je Modell in `devices/mouse/layouts.py`
    hinterlegt, bisher nur für die G502. Bei anderen Mäusen zeigt die Grafik nur Links, Rechts, Rad und
    die zwei üblichen Daumentasten (als „meist …“); weitere Tasten stehen als „Taste 6, 7 …“ in der Liste.
  - Gerätename kommt von libratbag.
  - Live-Abfrage von Profil/DPI-Stufe (HID++ 2.0) nur bei Logitech-Mäusen mit Onboard-Profilen
    **und** passender udev-Regel – die mitgelieferte Regel gilt nur für `046d:c332`.
  - Nur die erste erkannte Maus wird angezeigt.
- **Funktionen:** Profile, DPI-Stufen, Abfragerate, Tastenbelegung/Makros, Beleuchtung
- **Benötigt:** `libratbag`, udev-Regel `udev/70-devicehub-logitech-g502.rules`

## Controller

- **Getestet:** Xbox One S Controller per USB (`045e:02ea`, Treiber `xpad`, Firmware 4.08) ✅ – Live-Test, Vibration
- **Vorbereitet, ungetestet:** 🟡
  - Weitere Xbox-Modelle (360, One, Series X|S, Elite 2) per USB (`xpad`) oder Bluetooth (`hid-microsoft`/`xpadneo`)
  - PlayStation: DualShock 4 (`054c:05c4`, `09cc`), DualSense (`0ce6`), DualSense Edge (`0df2`) über `hid-playstation`
  - Sonstige Gamepads, die der Kernel als Gamepad meldet (Beschriftung dann A/B/X/Y)

| Funktion | Xbox (USB) | Xbox (Bluetooth) | PlayStation |
|---|---|---|---|
| Live-Test: Tasten, Steuerkreuz, Sticks, Trigger (analog) | ✅ | 🟡 | 🟡 |
| Stick-Drift ablesen (Messwerte in %) | ✅ | 🟡 | 🟡 |
| Vibration testen (beide Motoren, Stärke) | ✅ | 🟡 | 🟡 |
| Akkustand (Seite + Tray-Tooltip) | ❌ (Kabel) | 🟡 wenn Treiber ihn meldet | 🟡 |
| Lightbar-Farbe (wird je Controller gemerkt) | – | – | 🟡 benötigt udev-Regel |
| Touchpad, Bewegungssensoren, Mikrofon | – | – | ❌ |
| Tasten umbelegen, Totzonen | ❌ | ❌ | ❌ |

- **Benötigt:** `python-evdev`; Lightbar: udev-Regel `udev/71-devicehub-playstation.rules`
- Eingaben werden nur gelesen, solange die Test-Seite offen ist. Spiele werden nicht beeinflusst.

## Mobile (iPhone, iPad, Android)

- **Getestet:** iPhone 17 per USB ✅ – Name, Modell, iOS-Version, Akku mit Ladezustand und Ladezyklen,
  Speicher, Seriennummern; Akku auch im Tray-Tooltip und in der Warnung bei niedrigem Akku
- **Vorbereitet, ungetestet:** 🟡
  - andere iPhones/iPads (Modellname für iPhone 8 bis 17, sonst der Gerätetyp wie „iPhone18,3“)
  - Android über adb: Modell, Android-Version, Akku mit Zustand und Temperatur, Speicher –
    nur mit eingeschaltetem USB-Debugging; ohne adb wird das Telefon nur erkannt
- **iPad (A16) per USB:** Erkennung, Modell, iPadOS-Version, Akku, Speicher ✅
- **Reiter „Backup“ (nur iPhone/iPad per USB):** Backup über `idevicebackup2` in einen wählbaren
  Ordner (Standard `~/Backups/Mobile`), Format wie Finder/iTunes, ein vorhandenes Backup wird aktualisiert.
  Vor dem Start: Platzbedarf (Obergrenze = belegter Gerätespeicher, abzüglich vorhandenem Backup, plus 1 GB
  Reserve) gegen freien Platz am Zielort, Warnung wenn es nicht reicht. Fortschritt, Abbrechen, Verschlüsselung
  ein/aus (Passwort wird nicht gespeichert), Anzeige des iCloud-Backups.
- **Reiter „Update“:** „Nach Update suchen“ fragt nur auf Knopfdruck api.ipsw.me nach der neuesten
  signierten Firmware (dieselbe Quelle wie `idevicerestore -l`). Voraussetzungen werden farbig angezeigt:
  idevicerestore vorhanden, neuere Version, Akku ≥ 50 % oder am Ladegerät, Backup (hier oder iCloud) jünger als
  24 h, Platz für Download + Entpacken (2 × IPSW + 1 GB in `~/.cache/devicehub/ipsw`). Gestartet wird
  `<Pfad>/idevicerestore -u <UDID> -l -C <Cache>` sichtbar im Terminal (der Reiter zeigt den gefundenen Pfad –
  auch selbst gebaute Programme im Suchpfad, z. B. `/usr/local/bin` – und genau dieser wird ausgeführt), nie mit `-e` (Löschen) und nie mit `-y`: ohne
  Rückfragen würde idevicerestore Warnungen überspringen und bei fehlendem Update-Image still auf Löschen
  umschalten. Im Terminal stellt es seine Rückfragen selbst.
- **Fehlende Programme:** Beide Reiter zeigen jeweils ihre an, der Knopf „Fehlende Programme installieren“ öffnet nach
  Rückfrage ein Terminal mit dem passenden Befehl (Arch: pacman/paru bzw. yay, Debian/Ubuntu: apt, Fedora: dnf).
  Arch: idevicerestore über das eigene `packaging/idevicerestore/PKGBUILD` (fester Commit, System-Bibliotheken),
  weil das AUR-Paket „idevicerestore“ den Stand von 2020 baut und „idevicerestore-git“ die System-Bibliotheken ersetzt.
- Anzeige und Update-Suche mit iPad (A16) getestet ✅; Backup-Lauf, Verschlüsselung, Installation und Update
  selbst noch ungetestet 🟡
- **Nicht von jedem iOS geliefert:** maximale Akku-Kapazität (beim iPhone 17 mit iOS 27 fehlt sie)
- **Kabellos (vorbereitet, ungetestet):** über KDE Connect im WLAN – Akku (auch im Tray), Datei senden,
  Klingeln lassen, Ping, bei Android „Dateien durchsuchen“. Hängt dasselbe Telefon zugleich an USB, wird es
  zu einem Eintrag zusammengeführt; ohne Kabel zeigt die App das zuletzt per USB gesehene Modell
- **Benötigt:** iPhone: `libimobiledevice`, `usbmuxd`, iPhone entsperrt und „Vertrauen“ bestätigt;
  Android: `android-tools` (adb), „USB-Debugging zulassen“ bestätigt

## Webcam

- **Getestet:** 🟡 keine echte Webcam vorhanden. Erkennung, Regler und Vorschau wurden nur testweise mit
  einem Rift-Sensor geprüft. In der App sind Rift-Sensoren ausgeschlossen.
- **Gedacht für:** UVC-Webcams (fast alle USB-Webcams), z. B. Logitech C920, C922, C925e, Brio
- **Funktionen:** Vorschau (nur auf Knopfdruck, nur solange die Seite offen ist), alle Regler der Kamera
  (Helligkeit, Belichtung, Weißabgleich, Fokus, Zoom, Netzfrequenz …), Standardwerte,
  Einstellungen merken und beim Anstecken automatisch wieder setzen (auch im Tray)
- **Benötigt:** `v4l-utils` (v4l2-ctl), `ffmpeg`

## VR

- **Getestet:** Oculus Rift CV1: Headset (`2833:0031`, Firmware 7.09), Kabel-Hub (`2031`/`3031`),
  zwei Sensoren (`0211`) ✅
- **Funktionen:** Anzeige aller Rift-Geräte mit Seriennummer und Firmware, Anschluss-Prüfung (Headset an
  USB 3, Sensoren an USB 3 und auf getrennten Controllern, Headset-Display über HDMI)
- **Bewusst nicht enthalten:** Kamerabild und Regler der Sensoren, Kalibrierung/Raum-Einrichtung –
  das übernimmt die VR-Software (Oculus-/Meta-App unter Windows, Monado/OpenHMD unter Linux)

## Licht (Philips Hue)

- **Getestet:** Hue Bridge BSB002 mit Hue color lamps und Hue Play ✅ – Lampen, Räume/Zonen, Szenen,
  Bridge-Angaben, Kopplung (Suche)
- **Funktionen:**
  - Lampen und Räume schalten, Helligkeit, Farbtemperatur; Szenen je Raum/Zone; „Alle aus“ (auch im Tray)
  - Bildschirm-Sync und Musik-Sync über die Entertainment-API, alle Einstellungen live; Raumleiste zeigt,
    welche Lampe welchen Bildteil liest; Musik-Intensität mit Hinweis ab der Grenze für Photosensitivität
  - Sync läuft im Tray weiter; beim Beenden werden die Lampen in Warmweiß/aus/letzte Farbe gesetzt
  - Einrichtung: Bridge im Heimnetz suchen und koppeln (Knopf an der Bridge)
- **Noch nicht in der App ausprobiert:** echter Sync-Start (übernimmt die Lampen, KDE fragt beim ersten
  Mal nach dem Bildschirm) – die zugrunde liegende Logik ist dieselbe wie in `huesync` und dort getestet
- **Aufbau:** Logik und Tests im Paket `huesync`, Einstellungen in `~/.config/huesync/config.json`.
  Die Bridge erlaubt nur einen Stream gleichzeitig – läuft z. B. eine Sync Box oder die Hue-App-Synchronisation,
  übernimmt der Sync von DeviceHub.

## Monitor

- **Getestet:** Samsung U28E590 ✅, LG UltraGear ✅ (gleichzeitig, je eigener I²C-Bus)
- **Weitere Modelle:** 🟡 jeder Monitor mit aktiviertem DDC/CI. Welche Regler angezeigt werden,
  hängt von den gemeldeten Capabilities ab.
- **Funktionen (VCP-Codes):** Helligkeit `0x10`, Kontrast `0x12`, Farbvoreinstellung `0x14`,
  RGB-Gain `0x16/0x18/0x1A`, Eingang `0x60`, Lautstärke `0x62`, Stumm `0x8D`
- **Benötigt:** `ddcutil` 3.x, Modul `i2c-dev`, Benutzer mit Zugriff auf `/dev/i2c-*`
- Nicht unterstützt: Laptop-Displays (kein DDC), meist auch USB-/Thunderbolt-Docks und manche KVM-Switches

---

*Neue Geräte prüfen:* `headsetcontrol -o json`, `ratbagctl list`, `ddcutil detect`, `evtest` (Controller), `v4l2-ctl --list-devices` (Webcam), `idevice_id -l` / `adb devices` (Mobile).

## Bluetooth

Nur lesend: koppeln, verbinden und ein-/ausschalten bleibt bei den Bluetooth-Einstellungen von KDE.
Mit Beispieldaten getestet (Intel, Realtek, MediaTek), noch nicht an echter Hardware.

Auf allen Distributionen mit systemd ≥ 240 und BlueZ gedacht (Arch, Ubuntu ab 22.04, Linux Mint ab 21):

- Einstellungen-Knopf je Desktop: KDE `systemsettings`, GNOME/Ubuntu `gnome-control-center`,
  Cinnamon/Xfce/MATE (Mint) `blueman-manager` bzw. `blueberry`; ohne passendes Programm kein Knopf.
- Kernel-Log: journald, sonst `dmesg`, sonst `/var/log/kern.log`. Auf Ubuntu/Mint braucht das die Gruppe
  `adm` (Standard für den ersten Benutzer), sonst steht unter „Info“ ein Hinweis; Firmware dann aus USB.
- Ältere BlueZ (5.64 in Ubuntu 22.04) melden Chiphersteller und Version nicht – dann `btmgmt info`
  (lesend, ohne root) und als Letztes die USB-Hersteller-ID.

| Funktion | Quelle | Stand |
|---|---|---|
| Verbundene / gekoppelte Geräte, Art, Profile | BlueZ `Device1` | 🟡 |
| Akkustand eines Geräts | BlueZ `Battery1` (nicht jedes Gerät meldet ihn) | 🟡 |
| Hersteller, Geräte-ID, Geräteversion | BlueZ `Modalias` (Device-ID-Profil) | 🟡 |
| Treiber, Hersteller-Hilfsmodul, USB-/PCI-ID, Funksperre | sysfs | 🟡 |
| Chiphersteller, Bluetooth-Version | BlueZ `Manufacturer`/`Version` (neuere BlueZ), sonst Realtek-Log | 🟡 |
| Firmware-Version und -Datei | Kernel-Log dieses Starts (`journalctl -k`) | 🟡 Intel, Realtek, MediaTek, Broadcom, Qualcomm |
