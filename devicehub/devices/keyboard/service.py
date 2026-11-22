"""systemd-Benutzerdienst für den G710-Dienst einrichten und steuern."""

from __future__ import annotations

import sys
from pathlib import Path

from ...core.system import run

UNIT = "devicehub-g710.service"
OLD_UNIT = "g710d.service"  # früherer Einzel-Dienst (~/.local/bin/g710d.py)
UNIT_DIR = Path.home() / ".config" / "systemd" / "user"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def unit_text() -> str:
    return f"""[Unit]
Description=G- und M-Tasten der Logitech G710+ (devicehub)
After=graphical-session.target

[Service]
WorkingDirectory={PROJECT_ROOT}
ExecStart={sys.executable} -m devicehub.devices.keyboard.daemon
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
"""


def _ctl(*args: str) -> tuple[int, str]:
    return run(["systemctl", "--user", *args], timeout=15)


def status() -> dict:
    def state(unit, what):
        return _ctl(what, unit)[1].strip()
    return {
        "installed": (UNIT_DIR / UNIT).exists(),
        "active": state(UNIT, "is-active") == "active",
        "enabled": state(UNIT, "is-enabled") == "enabled",
        "old_active": state(OLD_UNIT, "is-active") == "active",
        "old_enabled": state(OLD_UNIT, "is-enabled") == "enabled",
    }


def install() -> tuple[bool, str]:
    """Dienst anlegen, alten g710d abschalten, neuen aktivieren und starten."""
    try:
        UNIT_DIR.mkdir(parents=True, exist_ok=True)
        (UNIT_DIR / UNIT).write_text(unit_text())
    except OSError as e:
        return False, f"Dienstdatei nicht schreibbar: {e}"
    _ctl("daemon-reload")
    _ctl("disable", "--now", OLD_UNIT)  # gibt es ihn nicht, passiert nichts
    code, out = _ctl("enable", "--now", UNIT)
    return code == 0, out


def refresh() -> bool:
    """Eingerichteten Dienst auf den aktuellen Ordner umstellen, falls die App verschoben wurde."""
    path = UNIT_DIR / UNIT
    try:
        if not path.exists() or path.read_text() == unit_text():
            return False
        path.write_text(unit_text())
    except OSError:
        return False
    _ctl("daemon-reload")
    if _ctl("is-enabled", UNIT)[1].strip() == "enabled":
        _ctl("restart", UNIT)
    return True


def start() -> tuple[int, str]:
    return _ctl("start", UNIT)


def stop() -> tuple[int, str]:
    return _ctl("stop", UNIT)


def restart() -> tuple[int, str]:
    return _ctl("restart", UNIT)


def set_autostart(on: bool) -> tuple[int, str]:
    return _ctl("enable" if on else "disable", UNIT)


def recent_log(lines: int = 12) -> str:
    return run(["journalctl", "--user", "-u", UNIT, "-n", str(lines), "--no-pager", "-o", "cat"], timeout=10)[1]
