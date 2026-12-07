"""Befehle sichtbar in einem eigenen Terminalfenster ausführen.

Für alles, was Passwörter abfragt (sudo, AUR-Helfer) oder bei dem man jede Rückfrage selbst sehen und
beantworten soll (Firmware-Update). Das Fenster läuft unabhängig von DeviceHub weiter und bleibt am
Ende offen, bis man Enter drückt.
"""

from __future__ import annotations

import shlex
import shutil

from PyQt6.QtCore import QProcess

# Terminal → Argumente vor dem auszuführenden Programm (bevorzugte zuerst)
TERMINALS = [
    ("konsole", ["--hide-menubar", "-e"]),
    ("gnome-terminal", ["--"]),
    ("kgx", ["--"]),
    ("xfce4-terminal", ["-x"]),
    ("kitty", []),
    ("alacritty", ["-e"]),
    ("foot", []),
    ("wezterm", ["start", "--"]),
    ("x-terminal-emulator", ["-e"]),
    ("xterm", ["-e"]),
]


def find() -> str | None:
    """Name des ersten vorhandenen Terminals oder None."""
    return next((t for t, _ in TERMINALS if shutil.which(t)), None)


def script(cmd: str, title: str = "") -> str:
    """Shell-Skript: Titel und Befehl anzeigen, ausführen, Ergebnis melden, auf Enter warten."""
    head = f"echo {shlex.quote('== ' + title + ' ==')}; " if title else ""
    return (f"{head}echo {shlex.quote('$ ' + cmd)}; echo; {cmd}; rc=$?; echo; "
            "if [ $rc -eq 0 ]; then echo 'Fertig.'; else echo \"Beendet mit Fehlercode $rc.\"; fi; "
            "read -rp 'Enter drücken, um das Fenster zu schließen … ' _")


def argv(cmd: str, title: str = "") -> list[str] | None:
    """Vollständige Kommandozeile fürs Terminal (für Tests getrennt), None ohne Terminal."""
    t = find()
    if t is None:
        return None
    pre = dict(TERMINALS)[t]
    return [t, *pre, "bash", "-c", script(cmd, title)]


def run(cmd: str, title: str = "") -> bool:
    """cmd (Shell-Befehl) in einem neuen Terminalfenster starten. False, wenn kein Terminal gefunden wurde."""
    a = argv(cmd, title)
    if a is None:
        return False
    ok, _pid = QProcess.startDetached(a[0], a[1:])
    return ok
