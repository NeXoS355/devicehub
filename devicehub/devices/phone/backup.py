"""iPhone/iPad-Backup über idevicebackup2 (libimobiledevice) – ohne Oberfläche.

Das Backup liegt in <Zielordner>/<UDID>/ im selben Format wie bei Finder/iTunes. Ein vorhandenes
Backup wird aktualisiert (nur Änderungen werden übertragen). Verschlüsselung ist eine Einstellung
des Geräts: einmal eingeschaltet, sind alle weiteren Backups verschlüsselt – auch die von Finder/iTunes.
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ...core.system import run

TOOL = "idevicebackup2"
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)  # Zeitangaben des Geräts: Sekunden ab 2001
SAFETY = 1_000_000_000  # Reserve für Zwischendateien während des Backups (1 GB)


def default_dir() -> Path:
    return Path.home() / "Backups" / "Mobile"


@dataclass
class Status:
    """Letztes Backup eines Geräts im Zielordner."""
    exists: bool = False
    complete: bool = False
    date: datetime | None = None
    size: int = 0               # Byte, die das Backup im Ordner belegt
    encrypted: bool | None = None


def read_status(base: Path, udid: str) -> Status:
    """Status des Backups in base/udid (blockiert: summiert die Dateigrößen)."""
    d = base / udid
    if not d.is_dir():
        return Status()
    s = Status(exists=True, size=dir_size(d))
    try:
        st = plistlib.loads((d / "Status.plist").read_bytes())
        s.complete = st.get("SnapshotState") == "finished"
        if isinstance(st.get("Date"), datetime):
            s.date = st["Date"].replace(tzinfo=st["Date"].tzinfo or timezone.utc)
    except (OSError, plistlib.InvalidFileException, ValueError):
        pass
    try:
        s.encrypted = bool(plistlib.loads((d / "Manifest.plist").read_bytes()).get("IsEncrypted"))
    except (OSError, plistlib.InvalidFileException, ValueError):
        pass
    return s


def dir_size(d: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(d):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                continue
    return total


def free_space(path: Path) -> int:
    """Freier Platz am Zielort – existiert der Ordner noch nicht, zählt der nächste vorhandene darüber."""
    p = path
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


@dataclass
class Estimate:
    used: int        # auf dem Gerät belegt = Obergrenze für die Backup-Größe
    existing: int    # vorhandenes Backup im Zielordner (wird aktualisiert)
    need: int        # höchstens zusätzlich benötigt (inkl. Reserve)
    free: int        # frei am Zielort
    enough: bool


def estimate(used: int, existing: int, free: int) -> Estimate:
    """Platzbedarf: Das Backup wird höchstens so groß wie der belegte Gerätespeicher. Ein vorhandenes
    Backup wird ersetzt bzw. ergänzt, sein Platz zählt also mit. Dazu 1 GB Reserve für Zwischendateien."""
    need = max(0, used - existing) + SAFETY
    return Estimate(used, existing, need, free, free >= need)


TIGHT = 1.25  # unter 25 % Luft über dem Bedarf gilt der Platz als knapp


def space_level(e: Estimate) -> str:
    """ok (genug Luft) | tight (reicht knapp) | low (reicht womöglich nicht)."""
    if e.free < e.need:
        return "low"
    return "tight" if e.free < e.need * TIGHT else "ok"


def device_backup_info(udid: str) -> dict:
    """Backup-Einstellungen vom Gerät: Verschlüsselung, iCloud-Backup und dessen Datum."""
    code, out = run(["ideviceinfo", "-u", udid, "-q", "com.apple.mobile.backup"], timeout=8)
    if code != 0:
        return {}
    kv = dict(ln.split(": ", 1) for ln in out.splitlines() if ": " in ln and not ln.startswith(" "))
    info: dict = {"encrypt": kv.get("WillEncrypt") == "true", "cloud": kv.get("CloudBackupEnabled") == "true"}
    if kv.get("LastCloudBackupDate", "").replace(".", "", 1).isdigit():
        info["cloud_date"] = apple_time(float(kv["LastCloudBackupDate"]))
    return info


def apple_time(seconds: float) -> datetime:
    return APPLE_EPOCH + timedelta(seconds=seconds)


def set_encryption(udid: str, on: bool, password: str) -> tuple[bool, str]:
    """Verschlüsselung am Gerät ein-/ausschalten. Das Gerät fragt dabei seinen Code ab (bis 3 min Zeit).
    Das Passwort geht über die Umgebung an das Programm, nicht über die Kommandozeile (sonst in `ps` sichtbar)."""
    env = os.environ | {"BACKUP_PASSWORD": password}
    try:
        p = subprocess.run([TOOL, "-u", udid, "encryption", "on" if on else "off"], env=env,
                           capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return False, f"{TOOL} nicht gefunden"
    except subprocess.TimeoutExpired:
        return False, "Zeitüberschreitung – Code am Gerät nicht eingegeben?"
    out = (p.stdout + p.stderr).strip()
    ok = p.returncode == 0 and "error" not in out.lower()
    last = next((ln for ln in reversed(out.splitlines()) if ln.strip()), "")
    if not ok and ("password" in out.lower() or "-210" in out):
        return False, "Falsches Backup-Passwort."
    return ok, last


def backup_command(udid: str, base: Path) -> list[str]:
    """Programm und Argumente. idevicebackup2 leert seine Ausgabe nicht nach jeder Zeile; an einer Pipe
    (statt im Terminal) käme z. B. „Waiting for passcode“ erst Minuten später an. stdbuf schaltet auf
    zeilenweise Ausgabe um."""
    args = [TOOL, "-u", udid, "backup", str(base)]
    return (["stdbuf", "-oL", "-eL"] + args) if shutil.which("stdbuf") else args


def log_path() -> Path:
    """Vollständige Ausgabe des letzten Backup-Laufs – für die Fehlersuche."""
    return Path.home() / ".cache" / "devicehub" / "backup-last.log"


_DEVICE_ERR = re.compile(r"^ErrorCode (\d+): (.*)$", re.M)


# idevicebackup2 schreibt zwei Balken abwechselnd in dieselbe Zeile (mit \r):
#   „[===   ]  45% (1.2 MB/3.4 MB)“  je Datenblock – beginnt bei jedem Block wieder bei 0
#   „[===   ]  12% Finished“         Gesamtfortschritt, vom Gerät gemeldet
_OVERALL = re.compile(r"(\d{1,3}(?:\.\d+)?)%\s*Finished")


def parse_progress(text: str) -> float | None:
    """Letzter Gesamtfortschritt aus der Ausgabe von idevicebackup2; Block-Fortschritte zählen nicht."""
    hits = _OVERALL.findall(text)
    if not hits:
        return None
    v = float(hits[-1])
    return v if 0 <= v <= 100 else None


def result_text(code: int, out: str) -> tuple[bool, str]:
    """Erfolg und Klartext nach Ende von idevicebackup2."""
    if code == 0 and "Backup Successful" in out:
        return True, "Backup erfolgreich abgeschlossen."
    if "Backup Aborted" in out:
        return False, "Backup abgebrochen."
    low = out.lower()
    if "not enough" in low or "no space" in low or "enospc" in low:
        return False, "Backup fehlgeschlagen: Am Zielort ist nicht genug Platz."
    if "could not connect to lockdownd" in low or "no device found" in low:
        return False, "Backup fehlgeschlagen: Gerät nicht erreichbar – entsperren, Kabel prüfen."
    dev = _DEVICE_ERR.findall(out)
    if dev:  # Fehler, den das Gerät selbst meldet, mit seiner Beschreibung
        num, desc = dev[-1]
        txt = f"Backup fehlgeschlagen: Das Gerät meldet Fehler {num}" + (f" ({desc.strip()})" if desc.strip() not in
                                                                         ("", "(Unknown)") else "")
        if "Waiting for passcode" in out:
            txt += ". Es hatte nach dem Gerätecode gefragt – wurde er am Gerät eingegeben?"
        return False, txt + "."
    err = next((ln.strip() for ln in reversed(out.splitlines()) if "error" in ln.lower() or "failed" in ln.lower()), "")
    return False, f"Backup fehlgeschlagen{': ' + err if err else f' (Code {code})'}."
