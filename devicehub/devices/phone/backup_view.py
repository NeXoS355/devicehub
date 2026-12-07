"""Reiter „Backup“ und „Update“ für iPhone/iPad: fehlende Programme, Backup auf diesem PC, Verschlüsselung, Update.

Beide Reiter teilen sich Gerät, Backup-Status und Geräte-Einstellungen (das Update setzt ein frisches Backup voraus)."""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, Qt, QTimer
from PyQt6.QtWidgets import (
    QFileDialog, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from ...core import terminal
from ...core.system import background
from ...ui.theme import AMBER, EDGE, GREEN, INK, RED
from ...ui.widgets import ToggleSwitch, form_layout, hint, page
from . import backup as bk
from . import deps
from .phones import Phone, fmt_bytes
from .update_view import UpdateBox


def fmt_date(d: datetime | None) -> str:
    return d.astimezone().strftime("%d.%m.%Y, %H:%M") if d else "–"


def device_word(p: Phone) -> str:
    """„iPhone“, „iPad“ oder „iPod“ – für Hinweistexte."""
    prod = p.usb.get("product", "") if p.usb else ""
    return next((w for w in ("iPad", "iPod") if prod.startswith(w) or p.model.startswith(w)), "iPhone")


class BackupPage(QObject):
    def __init__(self, module) -> None:
        super().__init__(module)
        self.mod = module
        self.cfg = module.cfg
        self.phone: Phone | None = None
        self.udid = ""
        self.status: bk.Status | None = None
        self.dev: dict = {}
        self.loading = False
        self.proc: QProcess | None = None
        self.out = ""
        self.missing: list[deps.Tool] = deps.missing()
        self.deps_rows: list[tuple[QGroupBox, QLabel, set[str]]] = []
        self.state_labels: list[QLabel] = []
        self.widget = self._build()
        self.update_widget = self._build_update()
        # Nach einer Installation im Terminal ohne Neustart weitermachen: solange etwas fehlt, nachsehen
        self.deps_timer = QTimer(self, interval=5000, timeout=self.check_deps)
        self.deps_timer.start()
        self.upd.refresh_cache()

    # ================================================== Aufbau
    def _head(self, v, wanted: set[str], purpose: str) -> None:
        """Kopf eines Reiters: fehlende Programme (nur die für diesen Reiter) und Gerätezustand."""
        box = QGroupBox("Fehlende Programme")
        fd = QVBoxLayout(box)
        lbl = QLabel()
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: {AMBER};")
        lbl.setTextFormat(Qt.TextFormat.RichText)
        btn = QPushButton("Fehlende Programme installieren")
        btn.clicked.connect(lambda: self.install_deps(wanted, purpose))
        fd.addWidget(lbl)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn)
        fd.addLayout(row)
        v.addWidget(box)
        self.deps_rows.append((box, lbl, wanted))
        state = hint()
        v.addWidget(state)
        self.state_labels.append(state)

    def _build_update(self) -> QWidget:
        w, v = page()
        self._head(v, {"idevicerestore", "usbmuxd"}, "Update")
        self.upd = UpdateBox(self)
        v.addWidget(self.upd.box)
        v.addStretch()
        return w

    def _build(self) -> QWidget:
        w, v = page()
        self._head(v, {"idevicebackup2", "usbmuxd"}, "Backup")

        self.box = QGroupBox("Backup auf diesem PC")
        f = form_layout(self.box)
        self.lbl_dir = QLabel()
        self.lbl_dir.setWordWrap(True)
        b_dir = QPushButton("Ändern …")
        b_dir.clicked.connect(self.choose_dir)
        row = QHBoxLayout()
        row.addWidget(self.lbl_dir, 1)
        row.addWidget(b_dir)
        f.addRow("Zielordner", row)
        self.lbl_last = QLabel()
        f.addRow("Letztes Backup", self.lbl_last)
        self.bar_space = QProgressBar()
        self.bar_space.setRange(0, 1000)
        self.bar_space.setTextVisible(False)
        self.bar_space.setFixedHeight(12)
        self.lbl_space = QLabel()
        self.lbl_space.setWordWrap(True)
        space = QVBoxLayout()
        space.setSpacing(6)
        space.addWidget(self.bar_space)
        space.addWidget(self.lbl_space)
        f.addRow("Speicherplatz", space)
        self.sw_enc = ToggleSwitch("Backups verschlüsseln")
        self.sw_enc.clicked.connect(self.toggle_encryption)
        f.addRow("Verschlüsselung", self.sw_enc)
        self.lbl_enc = hint()
        f.addRow("", self.lbl_enc)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(12)
        self.bar.setStyleSheet(f"QProgressBar {{ background: {INK}; border: 1px solid {EDGE}; border-radius: 6px; }}"
                               f"QProgressBar::chunk {{ background: {AMBER}; border-radius: 5px; }}")
        self.lbl_run = QLabel()
        self.lbl_run.setWordWrap(True)
        f.addRow("", self.bar)
        f.addRow("", self.lbl_run)
        self.btn_start = QPushButton("Backup erstellen")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.start_backup)
        self.btn_cancel = QPushButton("Abbrechen")
        self.btn_cancel.clicked.connect(self.cancel_backup)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_start)
        f.addRow(btns)
        f.addRow(hint("Gesichert werden Einstellungen, Nachrichten, Fotos, App-Daten und Startbildschirm – "
                      "die Apps selbst lädt das Gerät beim Wiederherstellen neu aus dem App Store. Sind "
                      "„iCloud-Fotos“ an, liegen die Fotos in iCloud und fehlen im Backup. Passwörter, "
                      "Health- und WLAN-Daten sichert das Gerät nur in verschlüsselten Backups. Ein vorhandenes "
                      "Backup im Zielordner wird aktualisiert, nicht doppelt angelegt."))
        self.form = f
        v.addWidget(self.box)

        self.box_cloud = QGroupBox("iCloud-Backup")
        self.lbl_cloud = QLabel()
        self.lbl_cloud.setWordWrap(True)
        fc = form_layout(self.box_cloud)
        fc.addRow(self.lbl_cloud)
        v.addWidget(self.box_cloud)

        v.addStretch()
        self.set_running(False)
        return w

    # ================================================== Zustand
    @property
    def base(self) -> Path:
        return Path(self.cfg.get("backup_dir") or bk.default_dir()).expanduser()

    def word(self) -> str:
        return device_word(self.phone) if self.phone else "iPhone"

    def missing_binaries(self) -> set[str]:
        return {t.binary for t in self.missing}

    def check_deps(self) -> None:
        if not self.missing:
            self.deps_timer.stop()
            return
        now = deps.missing()
        if now != self.missing:
            self.missing = now
            self.render()

    def install_deps(self, wanted: set[str], purpose: str) -> None:
        tools = [t for t in self.missing if t.binary in wanted]
        cmd = deps.install_command(tools)
        parent = self.widget.window()
        if cmd is None:
            QMessageBox.information(parent, "Fehlende Programme",
                                    f"Für dieses System kenne ich den Installationsbefehl nicht. Bitte installieren: "
                                    f"{deps.missing_text(tools)}.")
            return
        if terminal.find() is None:
            QMessageBox.information(parent, "Fehlende Programme",
                                    f"Kein Terminalprogramm gefunden. Bitte selbst ausführen:\n\n{cmd}")
            return
        box = QMessageBox(QMessageBox.Icon.Information, "Fehlende Programme installieren",
                          "Gleich öffnet sich ein Terminalfenster und führt diesen Befehl aus:\n\n"
                          f"{cmd}\n\nDort werden das Passwort und die Paketauswahl abgefragt. Danach erkennt "
                          "DeviceHub die neuen Programme von selbst.", parent=parent)
        ok = box.addButton("Terminal öffnen", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is ok:
            terminal.run(cmd, f"DeviceHub: Programme für {purpose} installieren")
            self.deps_timer.start()

    def set_phone(self, p: Phone | None) -> None:
        """Vom Modul nach jeder Anzeige-Aktualisierung aufgerufen."""
        self.phone = p
        udid = p.udid if p and p.ready else ""
        if udid != self.udid:
            self.udid = udid
            self.status, self.dev = None, {}
            if udid:
                self.refresh()
        self.render()

    def refresh(self) -> None:
        """Backup-Status, Platz und Geräte-Einstellungen im Hintergrund neu lesen."""
        if not self.udid or self.loading:
            return
        self.loading = True
        udid, base = self.udid, self.base

        def work():
            return bk.read_status(base, udid), bk.device_backup_info(udid)

        def done(res):
            self.loading = False
            if udid == self.udid:
                self.status, self.dev = res
                self.render()
        background(work, done)

    def estimate(self) -> bk.Estimate | None:
        p = self.phone
        if not p or not p.storage:
            return None
        total, free = p.storage
        existing = self.status.size if self.status else 0
        return bk.estimate(total - free, existing, bk.free_space(self.base))

    def render(self) -> None:
        p = self.phone
        missing = bool(self.missing_binaries() & {"idevicebackup2", "usbmuxd"})  # fürs Backup nötig
        word = self.word()
        for box, lbl, wanted in self.deps_rows:
            tools = [t for t in self.missing if t.binary in wanted]
            lbl.setText("<br>".join(f"<b>{t.binary}</b> ({t.purpose}) – Quelle: {html.escape(deps.source(t))}"
                                    for t in tools))
            box.setVisible(bool(tools))
        ready = bool(p and p.ready and p.udid)
        for lbl in self.state_labels:
            lbl.setText("" if ready else (p.state if p and p.state else f"Lese Daten vom {word} …"))
            lbl.setVisible(not ready)

        self.lbl_dir.setText(str(self.base))
        s = self.status
        if s is None:
            self.lbl_last.setText("wird geprüft …" if ready else "–")
        elif not s.exists:
            self.lbl_last.setText("noch keins in diesem Ordner")
        else:
            parts = [fmt_date(s.date) if s.complete else "unvollständig (abgebrochen?)", fmt_bytes(s.size)]
            if s.encrypted is not None:
                parts.append("verschlüsselt" if s.encrypted else "unverschlüsselt")
            self.lbl_last.setText(" · ".join(parts))

        self.render_space(self.estimate())

        enc = self.dev.get("encrypt")
        self.sw_enc.setChecked(bool(enc))
        self.sw_enc.setEnabled(ready and not missing and enc is not None and self.proc is None)
        self.lbl_enc.setText(
            "Gilt für alle Backups dieses Geräts, auch für Finder/iTunes. Ohne das Passwort lässt sich ein "
            "verschlüsseltes Backup nicht wiederherstellen – es wird nirgends gespeichert und kann nicht "
            "zurückgesetzt werden." if enc else
            "Aus: Passwörter, Health- und WLAN-Daten werden nicht gesichert.")

        self.btn_start.setEnabled(ready and not missing and self.proc is None)
        if self.dev.get("cloud"):
            self.lbl_cloud.setText(f"An – zuletzt am {fmt_date(self.dev.get('cloud_date'))}. "
                                   "Das iCloud-Backup läuft unabhängig von diesem PC.")
        else:
            self.lbl_cloud.setText("Aus." if self.dev else "–")
        self.box_cloud.setVisible(bool(self.dev))

        self.upd.render()

    def render_space(self, e: bk.Estimate | None) -> None:
        """Bedarf und freien Platz in einer Zeile: Balken = Anteil des freien Platzes, den das Backup braucht."""
        self.bar_space.setVisible(e is not None)
        if e is None:
            self.lbl_space.setText(f"{fmt_bytes(bk.free_space(self.base))} frei · Bedarf unbekannt "
                                   "(Speicherangaben des Geräts fehlen)")
            self.lbl_space.setStyleSheet("")
            return
        level = bk.space_level(e)
        color = {"ok": GREEN, "tight": AMBER, "low": RED}[level]
        self.lbl_space.setText(f"bis zu {fmt_bytes(e.need)} benötigt · {fmt_bytes(e.free)} frei")
        self.lbl_space.setStyleSheet(f"color: {color};")
        self.bar_space.setValue(min(1000, round(1000 * e.need / e.free)) if e.free else 1000)
        self.bar_space.setStyleSheet(
            f"QProgressBar {{ background: {INK}; border: 1px solid {EDGE}; border-radius: 6px; }}"
            f"QProgressBar::chunk {{ background: {color}; border-radius: 5px; }}")

    def set_running(self, running: bool) -> None:
        self.bar.setVisible(running or bool(self.lbl_run.text()))
        self.btn_cancel.setVisible(running)
        self.form.setRowVisible(self.lbl_run, bool(self.lbl_run.text()) or running)

    # ================================================== Aktionen
    def choose_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self.widget.window(), "Zielordner für Backups", str(self.base))
        if d:
            self.cfg.set("backup_dir", d)
            self.status = None
            self.render()
            self.refresh()

    def start_backup(self) -> None:
        p = self.phone
        if not p or not self.udid or self.proc is not None:
            return
        word = device_word(p)
        e = self.estimate()
        lines = [f"Backup von „{p.name}“ nach\n{self.base / self.udid}\n"]
        if e:
            lines.append(f"Belegt auf dem {word}: {fmt_bytes(e.used)} (Obergrenze für das Backup)")
            if e.existing:
                lines.append(f"Vorhandenes Backup: {fmt_bytes(e.existing)} – wird aktualisiert")
            lines.append(f"Benötigt höchstens zusätzlich: {fmt_bytes(e.need)} (inkl. 1 GB Reserve)")
            lines.append(f"Frei am Zielort: {fmt_bytes(e.free)}")
            if not e.enough:
                lines.append(f"\n⚠ Der Platz reicht womöglich nicht (es fehlen bis zu {fmt_bytes(e.need - e.free)}). "
                             "Das Backup bricht dann ab; ein vorhandenes Backup bleibt erhalten.")
        lines.append(f"\nDas {word} bleibt währenddessen angeschlossen und entsperrt. "
                     "Je nach Datenmenge dauert es einige Minuten bis über eine Stunde.")
        box = QMessageBox(QMessageBox.Icon.Warning if e and not e.enough else QMessageBox.Icon.Question,
                          "Backup erstellen", "\n".join(lines), parent=self.widget.window())
        ok = box.addButton("Trotzdem starten" if e and not e.enough else "Backup starten",
                           QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not ok:
            return
        try:
            self.base.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            self.mod.host.message(f"✖ Zielordner nicht anlegbar: {ex}", 8000)
            return
        self.out = ""
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.on_output)
        self.proc.finished.connect(self.on_finished)
        self.proc.errorOccurred.connect(self.on_error)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.lbl_run.setText(f"Backup startet … Fragt das {device_word(p)} nach dem Gerätecode, bitte dort eingeben.")
        self.lbl_run.setStyleSheet("")
        self.set_running(True)
        self.render()
        cmd = bk.backup_command(self.udid, self.base)
        self.proc.start(cmd[0], cmd[1:])

    def on_output(self) -> None:
        chunk = bytes(self.proc.readAllStandardOutput()).decode(errors="replace")
        self.out = (self.out + chunk)[-65536:]
        pct = bk.parse_progress(self.out[-4096:])  # Ende der Ausgabe: „Finished“ kann im nächsten Stück stehen
        word = device_word(self.phone) if self.phone else "iPhone"
        if "Waiting for passcode" in chunk:
            self.lbl_run.setText(f"Code am {word} eingeben, um das Backup zu erlauben …")
        elif pct is not None:
            self.bar.setRange(0, 1000)
            self.bar.setValue(round(pct * 10))
            self.lbl_run.setText(f"Sichere Daten … {pct:.0f} % gesamt")
        elif "Receiving files" in chunk and self.bar.maximum():
            self.bar.setRange(0, 0)  # läuft, Gesamtwert kommt erst mit dem ersten fertigen Block
            self.lbl_run.setText("Sichere Daten …")
        elif "Backup will be" in chunk or "Requesting backup" in chunk:
            self.lbl_run.setText(f"{word} bereitet das Backup vor …")

    def on_error(self, err) -> None:
        if err == QProcess.ProcessError.FailedToStart:
            self.finish(False, f"{bk.TOOL} ließ sich nicht starten.")

    def on_finished(self, code: int, _status) -> None:
        if self.proc is None:
            return
        self.out += bytes(self.proc.readAllStandardOutput()).decode(errors="replace")
        self.finish(*bk.result_text(code, self.out))

    def finish(self, ok: bool, text: str) -> None:
        try:
            log = bk.log_path()
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(self.out.replace("\r", "\n"))
            if not ok:
                text += f" Protokoll: {log}"
        except OSError:
            pass
        if self.proc is not None:
            self.proc.deleteLater()
        self.proc = None
        self.bar.setRange(0, 1000)
        if ok:
            self.bar.setValue(1000)
        self.lbl_run.setText(text)
        self.lbl_run.setStyleSheet("" if ok else f"color: {RED};")
        self.set_running(False)
        self.mod.host.message(("✔ " if ok else "✖ ") + text, 8000)
        self.mod.host.notify(text, warning=not ok)
        self.status = None
        self.render()
        self.refresh()

    def cancel_backup(self) -> None:
        if self.proc is not None:
            self.lbl_run.setText("Breche ab …")
            self.proc.terminate()  # idevicebackup2 beendet die Sitzung sauber

    def shutdown(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            self.proc.waitForFinished(5000)

    def toggle_encryption(self, want: bool) -> None:
        self.sw_enc.setChecked(not want)  # erst nach Erfolg umschalten
        p, udid = self.phone, self.udid
        if not p or not udid:
            return
        word = device_word(p)
        parent = self.widget.window()
        if want:
            ans = QMessageBox.question(
                parent, "Backups verschlüsseln",
                f"Verschlüsselung ist eine Einstellung des {word}s: alle weiteren Backups – auch über Finder/iTunes – "
                "werden mit dem Passwort geschützt.\n\nOhne das Passwort lässt sich das Backup nie wieder "
                "einspielen. DeviceHub speichert es nicht – bitte sicher notieren (z. B. im Passwortmanager).\n\n"
                f"Das {word} fragt anschließend seinen Gerätecode ab.")
            if ans != QMessageBox.StandardButton.Yes:
                return
            pw, ok = QInputDialog.getText(parent, "Backup-Passwort", "Neues Backup-Passwort:",
                                          QLineEdit.EchoMode.Password)
            if not ok or not pw:
                return
            pw2, ok = QInputDialog.getText(parent, "Backup-Passwort", "Passwort wiederholen:",
                                           QLineEdit.EchoMode.Password)
            if not ok:
                return
            if pw != pw2:
                QMessageBox.warning(parent, "Backup-Passwort", "Die Passwörter stimmen nicht überein.")
                return
        else:
            pw, ok = QInputDialog.getText(parent, "Verschlüsselung ausschalten",
                                          "Bisheriges Backup-Passwort:", QLineEdit.EchoMode.Password)
            if not ok or not pw:
                return
        self.sw_enc.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.mod.host.message(f"Gerätecode am {word} eingeben …", 30000)

        def done(res):
            ok_, msg = res
            self.mod.host.message(("✔ Verschlüsselung " + ("an" if want else "aus")) if ok_ else f"✖ {msg}", 8000)
            if not ok_:
                QMessageBox.warning(parent, "Verschlüsselung", msg or "Fehlgeschlagen.")
            self.dev = {}
            self.render()
            self.refresh()
        background(lambda: bk.set_encryption(udid, want, pw), done)
