"""Mobile – iPhone/iPad (libimobiledevice + usbmuxd) und Android (adb) in einer Kategorie.

Erkennung immer über USB (sysfs). Details nur, wenn das passende Werkzeug da ist und das
Telefon dem PC vertraut (iPhone: „Vertrauen“, Android: USB-Debugging erlaubt).

phones.py  Erkennung über USB, gemeinsamer Datentyp
ios.py     iPhone/iPad über libimobiledevice
android.py Android über adb
backup.py  iPhone/iPad-Backup über idevicebackup2
backup_view.py  Reiter „Backup“ und „Update“ (gemeinsamer Zustand)
update.py  iPhone/iPad-Update: Versionssuche, Voraussetzungen, idevicerestore-Befehl
update_view.py  Bereich „Software-Update“ (Start im Terminal)
deps.py    fehlende Programme und Installationsbefehl je System
module.py  Seiten in der App
"""


def __getattr__(name):
    if name == "PhoneModule":
        from .module import PhoneModule
        return PhoneModule
    raise AttributeError(name)
