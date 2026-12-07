"""iPhone/iPad-Update über USB mit idevicerestore – Prüfung und Befehl, ohne Oberfläche.

Neueste Version: dieselbe Quelle, die idevicerestore mit -l nutzt (api.ipsw.me: von Apple noch
signierte Firmware je Gerätetyp). Abgefragt wird nur auf Knopfdruck.

Das Update selbst läuft im Terminal und OHNE -y: idevicerestore stellt dann seine Rückfragen selbst
(Versionsauswahl, Warnungen). Mit -y oder ohne Terminal würde es Warnungen überspringen und könnte,
wenn die Firmware kein Update-Image hat, stillschweigend auf „Löschen“ umschalten. -e (Löschen) wird
nie übergeben.
"""

from __future__ import annotations

import json
import shlex
import shutil
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .backup import SAFETY, free_space

API = "https://api.ipsw.me/v4/device/{}?type=ipsw"
BACKUP_MAX_AGE = timedelta(hours=24)
MIN_BATTERY = 50


def cache_dir() -> Path:
    return Path.home() / ".cache" / "devicehub" / "ipsw"


@dataclass
class Firmware:
    version: str
    build: str
    size: int     # Byte (IPSW-Datei)
    url: str


def parse_firmwares(data: dict, product_type: str) -> list[Firmware]:
    """Signierte Firmware-Versionen aus der Antwort, neueste zuerst."""
    if data.get("identifier") != product_type:
        raise ValueError("Antwort passt nicht zum Gerätetyp")
    fws = [Firmware(f["version"], f.get("buildid", ""), int(f.get("filesize") or 0), f.get("url", ""))
           for f in data.get("firmwares", []) if f.get("signed")]
    return sorted(fws, key=lambda f: version_key(f.version), reverse=True)


def latest(product_type: str, timeout: float = 15) -> Firmware | None:
    """Neueste signierte Firmware (blockiert, Netzwerk). Wirft OSError/ValueError bei Problemen."""
    req = urllib.request.Request(API.format(product_type), headers={"User-Agent": "DeviceHub"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        fws = parse_firmwares(json.load(r), product_type)
    return fws[0] if fws else None


def version_key(v: str) -> tuple[int, ...]:
    out = []
    for part in v.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    while out and out[-1] == 0:
        out.pop()
    return tuple(out)


def newer(available: str, installed: str) -> bool:
    return version_key(available) > version_key(installed)


def space_need(fw: Firmware) -> int:
    """IPSW-Download plus das daraus entpackte Dateisystem (beides im Cache) plus Reserve."""
    return 2 * fw.size + SAFETY


def cache_size() -> int:
    d = cache_dir()
    return sum(p.stat().st_size for p in d.rglob("*") if p.is_file()) if d.is_dir() else 0


def clear_cache() -> None:
    shutil.rmtree(cache_dir(), ignore_errors=True)


@dataclass
class Check:
    ok: bool
    text: str


def checks(*, has_tool: bool, fw: Firmware | None, installed: str, battery: int | None, charging: bool,
           backup_date: datetime | None, cloud_date: datetime | None, now: datetime | None = None) -> list[Check]:
    """Voraussetzungen fürs Update; gestartet wird nur, wenn alle erfüllt sind."""
    now = now or datetime.now(timezone.utc)
    out = [Check(has_tool, "idevicerestore installiert" if has_tool else "idevicerestore fehlt")]
    if fw is None:
        out.append(Check(False, "Noch nicht nach Updates gesucht"))
    elif not newer(fw.version, installed):
        out.append(Check(False, f"Neueste Version {fw.version} ist bereits installiert"))
    else:
        out.append(Check(True, f"Neue Version {fw.version} verfügbar"))
    bat_ok = battery is not None and (battery >= MIN_BATTERY or charging)
    out.append(Check(bat_ok, f"Akku {battery} %{' (lädt)' if charging else ''}" if battery is not None
                     else "Akkustand unbekannt"))
    if not bat_ok and battery is not None:
        out[-1].text += f" – mindestens {MIN_BATTERY} % oder am Ladegerät"
    recent = [d for d in (backup_date, cloud_date) if d and now - d <= BACKUP_MAX_AGE]
    out.append(Check(bool(recent), "Backup aus den letzten 24 Stunden vorhanden" if recent
                     else "Kein Backup aus den letzten 24 Stunden (hier oder in iCloud)"))
    if fw is not None and newer(fw.version, installed):
        free = free_space(cache_dir())
        need = space_need(fw)
        out.append(Check(free >= need, f"Platz für Download und Entpacken: {need / 1e9:.1f} GB nötig, "
                                       f"{free / 1e9:.1f} GB frei".replace(".", ",")))
    return out


def tool_path() -> str | None:
    """Vollständiger Pfad des idevicerestore, das DeviceHub benutzt (erstes im Suchpfad), sonst None."""
    p = shutil.which("idevicerestore")
    return str(Path(p).resolve()) if p else None


def command(udid: str, exe: str) -> str:
    """Shell-Befehl fürs Terminal: Update (kein -e), interaktiv (kein -y), neueste signierte Firmware.
    exe ist der angezeigte, geprüfte Pfad – so läuft genau dieses Programm und kein anderes gleichnamiges."""
    c = shlex.quote(str(cache_dir()))
    return f"mkdir -p {c} && {shlex.quote(exe)} -u {shlex.quote(udid)} -l -C {c}"
