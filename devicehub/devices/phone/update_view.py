"""Bereich „Software-Update“ im Reiter „Update“: Suche, Voraussetzungen, Start im Terminal."""

from __future__ import annotations

import html

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton

from ...core import terminal
from ...core.system import background
from ...ui.theme import GREEN, RED
from ...ui.widgets import form_layout, hint
from . import update as up
from .phones import fmt_bytes


class UpdateBox:
    def __init__(self, page) -> None:
        self.page = page          # BackupPage: Gerät, Backup-Status, Host
        self.fw: up.Firmware | None = None
        self.fw_for = ""          # UDID, für das self.fw gilt
        self.searching = False
        self.cache = 0
        self.box = self._build()

    def _build(self) -> QGroupBox:
        box = QGroupBox("Software-Update")
        f = form_layout(box)
        self.lbl_os = QLabel()
        f.addRow("Installiert", self.lbl_os)
        self.lbl_tool = QLabel()
        self.lbl_tool.setWordWrap(True)
        self.lbl_tool.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        f.addRow("Programm", self.lbl_tool)
        self.lbl_avail = QLabel()
        self.lbl_avail.setWordWrap(True)
        self.btn_search = QPushButton("Nach Update suchen")
        self.btn_search.clicked.connect(self.search)
        row = QHBoxLayout()
        row.addWidget(self.lbl_avail, 1)
        row.addWidget(self.btn_search)
        f.addRow("Verfügbar", row)
        # Ein Label mit farbigen Zeilen: einzelne Labels je Zeile überlappten beim Neuaufbau und Umbruch
        self.lbl_checks = QLabel()
        self.lbl_checks.setWordWrap(True)
        self.lbl_checks.setTextFormat(Qt.TextFormat.RichText)
        f.addRow("Voraussetzungen", self.lbl_checks)
        self.lbl_cache = QLabel()
        self.btn_cache = QPushButton("Löschen")
        self.btn_cache.clicked.connect(self.clear_cache)
        rc = QHBoxLayout()
        rc.addWidget(self.lbl_cache, 1)
        rc.addWidget(self.btn_cache)
        f.addRow("Firmware-Cache", rc)
        self.row_cache = rc
        self.btn_start = QPushButton("Update im Terminal starten")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.start)
        b = QHBoxLayout()
        b.addStretch()
        b.addWidget(self.btn_start)
        f.addRow(b)
        self.lbl_hint = hint()
        f.addRow(self.lbl_hint)
        self.form = f
        return box

    # ================================================== Anzeige
    def render(self) -> None:
        pg = self.page
        p = pg.phone
        word = pg.word()
        if self.fw_for != pg.udid:
            self.fw, self.fw_for = None, pg.udid
        installed = p.os.split()[-1] if p and p.os else ""
        self.lbl_os.setText(p.os if p and p.os else "–")
        self.btn_search.setEnabled(bool(p and p.product_type) and not self.searching)
        if self.searching:
            self.lbl_avail.setText("suche …")
        elif self.fw is None:
            self.lbl_avail.setText("–")
        elif up.newer(self.fw.version, installed):
            self.lbl_avail.setText(f"{self.fw.version} ({self.fw.build}) · Download {fmt_bytes(self.fw.size)}")
        else:
            self.lbl_avail.setText(f"{self.fw.version} – aktuell")

        st = pg.status
        exe = up.tool_path()
        self.lbl_tool.setText(exe or "idevicerestore nicht gefunden")
        cks = up.checks(has_tool=exe is not None, fw=self.fw, installed=installed,
                        battery=p.battery if p else None, charging=bool(p and p.charging),
                        backup_date=st.date if st and st.complete else None, cloud_date=pg.dev.get("cloud_date"))
        current = self.fw is not None and not up.newer(self.fw.version, installed)
        shown = [up.Check(True, f"Das {word} ist auf dem neuesten Stand")] if current else cks
        self.lbl_checks.setText("<br>".join(
            f'<span style="color:{GREEN if c.ok else RED}">{"✔" if c.ok else "✖"} {html.escape(c.text)}</span>'
            for c in shown))
        self.btn_start.setEnabled(bool(p and pg.udid) and all(c.ok for c in cks) and pg.proc is None)
        self.form.setRowVisible(self.row_cache, self.cache > 0)
        self.lbl_cache.setText(f"{fmt_bytes(self.cache)} in {up.cache_dir()}")
        self.lbl_hint.setText(
            f"Das Update läuft in einem eigenen Terminalfenster über idevicerestore (per USB, Daten bleiben "
            f"erhalten). Einfacher und ohne Zusatzprogramm geht es am {word} selbst: Einstellungen › Allgemein › "
            "Softwareupdate.")

    def refresh_cache(self) -> None:
        def done(n):
            self.cache = n
            self.render()
        background(up.cache_size, done)

    # ================================================== Aktionen
    def search(self) -> None:
        p = self.page.phone
        if not p or not p.product_type or self.searching:
            return
        self.searching = True
        udid, ptype = self.page.udid, p.product_type
        self.render()

        def work():
            try:
                return up.latest(ptype), ""
            except (OSError, ValueError) as ex:
                return None, str(ex)

        def done(res):
            self.searching = False
            fw, err = res
            if err:
                self.page.mod.host.message(f"✖ Update-Suche fehlgeschlagen: {err}", 8000)
            elif fw is None:
                self.page.mod.host.message("Keine signierte Firmware gefunden.", 8000)
            if udid == self.page.udid:
                self.fw, self.fw_for = fw, udid
            self.render()
        background(work, done)

    def clear_cache(self) -> None:
        up.clear_cache()
        self.refresh_cache()

    def start(self) -> None:
        pg = self.page
        p, fw, udid = pg.phone, self.fw, pg.udid
        if not p or not fw or not udid:
            return
        word = pg.word()
        exe = up.tool_path()
        if exe is None:
            return
        cmd = up.command(udid, exe)
        if terminal.find() is None:
            QMessageBox.warning(pg.widget.window(), "Update", "Kein Terminalprogramm gefunden (z. B. konsole).")
            return
        text = (
            f"Das Update von {p.os} auf {fw.version} läuft gleich in einem eigenen Terminalfenster.\n\n"
            f"Befehl:\n{cmd}\n\n"
            "So geht es weiter:\n"
            f"1. Im Terminal erscheint eine Liste der signierten Versionen. Die Nummer vor {fw.version} "
            "eintippen und Enter drücken.\n"
            f"2. Die Firmware wird geladen ({fmt_bytes(fw.size)}), danach startet das {word} neu und wird "
            "aktualisiert. Das dauert meist 20–40 Minuten.\n"
            f"3. Währenddessen das {word} angeschlossen lassen und das Terminal nicht schließen. "
            "DeviceHub darf geschlossen werden.\n\n"
            "⚠ Erscheint eine WARNING mit „Type YES“ (Löschen oder Downgrade), NICHT YES tippen, sondern "
            "Strg+C drücken. Beim normalen Update kommt diese Frage nicht.")
        box = QMessageBox(QMessageBox.Icon.Warning, "Update im Terminal", text, parent=pg.widget.window())
        ok = box.addButton("Terminal öffnen", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not ok:
            return
        if terminal.run(cmd, f"{word}-Update auf {fw.version}"):
            pg.mod.host.message("Update läuft im Terminal", 8000)
        else:
            pg.mod.host.message("✖ Terminal ließ sich nicht starten", 8000)
