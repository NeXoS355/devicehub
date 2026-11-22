"""Webcam-Modul: Vorschau (nur auf Knopfdruck), Bildregler, gemerkte Einstellungen."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QProcess, Qt, QTimer
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget,
)

from ...core.system import background, dir_signature, usb_devices
from ...ui.widgets import ToggleSwitch, form_layout, hint, labeled_slider, page
from ..base import DeviceModule
from . import v4l2

POLL_MS = 3000
POLL_BG_MS = 10_000   # im Tray: nur Anstecken bemerken, um gemerkte Einstellungen zu setzen
PREVIEW_W = 640


class CameraModule(DeviceModule):
    key = "camera"
    title = "Webcam"
    kind = "camera"

    @classmethod
    def missing_requirements(cls) -> list[str]:
        missing = v4l2.installed()
        return [f"{', '.join(missing)} (sudo pacman -S v4l-utils ffmpeg)"] if missing else []

    def __init__(self, host) -> None:
        super().__init__(host)
        self.cams: list[v4l2.Camera] = []
        self.cam: v4l2.Camera | None = None
        self.ctrls: list[v4l2.Control] = []
        self.sig: frozenset[str] = frozenset()
        self.seen: set[str] = set()
        self.proc: QProcess | None = None
        self.buf = bytearray()
        self.frame = (0, 0)

    # ================================================== DeviceModule-API
    def build_pages(self) -> list[tuple[str, QWidget]]:
        self.timer = QTimer(self, interval=POLL_MS, timeout=self.poll)
        return [("Bild", self.build_main())]

    def start(self) -> None:
        self.timer.start()
        self.poll(force=True)

    def shutdown(self) -> None:
        self.stop_preview()

    def on_window_shown(self) -> None:
        self.poll()

    def set_background(self, background: bool) -> None:
        self.timer.setInterval(POLL_BG_MS if background else POLL_MS)
        if background:
            self.stop_preview()

    def available(self) -> bool:
        return bool(self.cams)

    def status_text(self) -> str:
        if not self.cam:
            return "Nicht verbunden"
        return self.cam.name + (" · Vorschau läuft" if self.proc else "")

    def device_info(self) -> list:
        from ...core.deviceinfo import usb_dev_target
        return [usb_dev_target(c.name, c.usb, [("Gerätedatei", c.path)]) for c in self.cams]

    # ================================================== Seite
    def build_main(self) -> QWidget:
        w, v = page()
        head = QHBoxLayout()
        self.lbl_name = QLabel("Suche Webcam …")
        self.lbl_name.setObjectName("deviceName")
        head.addWidget(self.lbl_name)
        self.cmb = QComboBox()
        self.cmb.setVisible(False)
        self.cmb.currentIndexChanged.connect(self.select_index)
        head.addWidget(self.cmb)
        head.addStretch()
        v.addLayout(head)

        self.preview = QLabel("Vorschau aus")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(240)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.preview.setObjectName("hint")
        v.addWidget(self.preview)
        row = QHBoxLayout()
        self.btn_prev = QPushButton("Vorschau starten")
        self.btn_prev.setObjectName("primary")
        self.btn_prev.clicked.connect(self.toggle_preview)
        row.addWidget(self.btn_prev)
        row.addWidget(hint("Die Vorschau läuft nur, solange diese Seite offen ist. "
                           "Nutzt ein anderes Programm die Kamera, ist sie hier belegt."), 1)
        v.addLayout(row)

        self.box = QGroupBox("Einstellungen")
        self.form = form_layout(self.box)
        v.addWidget(self.box)
        row2 = QHBoxLayout()
        self.sw_keep = ToggleSwitch("Einstellungen merken und beim Anschließen wieder setzen")
        self.sw_keep.toggled.connect(self.toggle_keep)
        btn_reset = QPushButton("Auf Standard zurücksetzen")
        btn_reset.clicked.connect(self.reset)
        row2.addWidget(self.sw_keep, 1)
        row2.addWidget(btn_reset)
        v.addLayout(row2)
        v.addWidget(hint("Viele Webcams vergessen ihre Einstellungen beim Abstecken oder Neustart. "
                         "Mit „merken“ setzt die App sie automatisch wieder – auch wenn sie nur im Tray läuft."))
        v.addStretch()
        w.installEventFilter(self)
        self.page_widget = w
        return w

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.page_widget and ev.type() == QEvent.Type.Hide:
            self.stop_preview()
        return False

    # ================================================== Erkennung
    def poll(self, force: bool = False) -> None:
        sig = dir_signature("/sys/class/video4linux", "video*")
        if not force and sig == self.sig:
            return
        self.sig = sig
        self.cams = v4l2.find_cameras(usb_devices())
        for c in self.cams:  # neu angesteckt → gemerkte Werte setzen
            if c.key not in self.seen:
                self.seen.add(c.key)
                saved = self.saved(c)
                if saved:
                    background(lambda c=c, s=saved: v4l2.apply(c.path, s),
                               lambda failed, c=c: self.reload_controls() if c is self.cam else None)
        self.seen &= {c.key for c in self.cams}
        keep = self.cam.key if self.cam else None
        self.cmb.blockSignals(True)
        self.cmb.clear()
        self.cmb.addItems([c.name for c in self.cams])
        self.cmb.setVisible(len(self.cams) > 1)
        idx = next((i for i, c in enumerate(self.cams) if c.key == keep), 0)
        if self.cams:
            self.cmb.setCurrentIndex(idx)
        self.cmb.blockSignals(False)
        self.select(self.cams[idx] if self.cams else None)
        self.host.status_changed()

    def select_index(self, i: int) -> None:
        if 0 <= i < len(self.cams):
            self.select(self.cams[i])

    def select(self, cam: v4l2.Camera | None) -> None:
        if cam is not None and self.cam is not None and cam.key == self.cam.key and cam.path == self.cam.path:
            return
        self.stop_preview()
        self.cam = cam
        self.lbl_name.setText(cam.name if cam else "Keine Webcam gefunden")
        self.btn_prev.setEnabled(cam is not None)
        self.sw_keep.blockSignals(True)
        self.sw_keep.setChecked(bool(cam and self.saved(cam) is not None))
        self.sw_keep.blockSignals(False)
        self.reload_controls()

    # ================================================== Regler
    def saved(self, cam: v4l2.Camera) -> dict | None:
        return self.cfg.get("cams", {}).get(cam.key)

    def reload_controls(self) -> None:
        cam = self.cam
        if cam is None:
            self.ctrls = []
            return self.render_controls()
        background(lambda: v4l2.controls(cam.path),
                   lambda ctrls: (setattr(self, "ctrls", ctrls), self.render_controls()) if cam is self.cam else None)

    def render_controls(self) -> None:
        while self.form.rowCount():
            self.form.removeRow(0)
        for c in self.ctrls:
            if c.type == "bool":
                w = ToggleSwitch(c.label)
                w.setChecked(bool(c.value))
                w.toggled.connect(lambda on, n=c.name: self.change(n, int(on)))
                self.form.addRow(w)
            elif c.type == "menu":
                w = QComboBox()
                for val, text in c.menu.items():
                    w.addItem(text, val)
                w.setCurrentIndex(w.findData(c.value))
                w.activated.connect(lambda _i, n=c.name, cb=w: self.change(n, cb.currentData()))
                self.form.addRow(c.label, w)
            else:
                w, s = labeled_slider(c.min, c.max, c.value)
                s.setSingleStep(c.step)
                s.sliderReleased.connect(lambda n=c.name, sl=s: self.change(n, sl.value()))
                self.form.addRow(c.label, w)
            w.setEnabled(not c.inactive)  # z. B. Belichtungszeit, solange die Automatik an ist
            w.setToolTip("Gerade von einer Automatik gesteuert." if c.inactive else "")
        if not self.ctrls:
            self.form.addRow(hint("Keine einstellbaren Regler." if self.cam else "–"))
        self.box.setVisible(self.cam is not None)

    def change(self, name: str, value: int) -> None:
        cam = self.cam
        if cam is None:
            return

        def done(res):
            ok, out = res
            if not ok:
                self.host.message(f"✖ Webcam lehnt „{name}“ ab: {out.splitlines()[-1] if out else ''}", 6000)
            elif self.sw_keep.isChecked():
                self.remember()
            self.reload_controls()  # Automatiken schalten andere Regler frei oder sperren sie
        background(lambda: v4l2.set_control(cam.path, name, value), done)

    def remember(self) -> None:
        if not self.cam:
            return
        cams = dict(self.cfg.get("cams", {}))
        cams[self.cam.key] = {c.name: c.value for c in v4l2.controls(self.cam.path) if not c.inactive}
        self.cfg.set("cams", cams)

    def toggle_keep(self, on: bool) -> None:
        if not self.cam:
            return
        if on:
            self.remember()
            self.host.message("✔ Einstellungen gemerkt")
        else:
            cams = dict(self.cfg.get("cams", {}))
            cams.pop(self.cam.key, None)
            self.cfg.set("cams", cams)

    def reset(self) -> None:
        cam = self.cam
        if not cam:
            return
        defaults = {c.name: c.default for c in self.ctrls}

        def done(failed):
            if self.sw_keep.isChecked():
                self.remember()
            self.reload_controls()
            self.host.message("✔ Standardwerte gesetzt" if not failed else "Standardwerte teilweise gesetzt")
        background(lambda: v4l2.apply(cam.path, defaults), done)

    # ================================================== Vorschau (ffmpeg → Rohbilder)
    def toggle_preview(self) -> None:
        self.stop_preview() if self.proc else self.start_preview()

    def start_preview(self) -> None:
        cam = self.cam
        if not cam:
            return
        fmt, w, h = v4l2.preview_mode(cam.path)
        ph = round(PREVIEW_W * h / w / 2) * 2
        self.frame = (PREVIEW_W, ph)
        self.buf.clear()
        args = ["-hide_banner", "-loglevel", "error", "-f", "v4l2"]
        if fmt:
            args += ["-input_format", fmt]
        args += ["-video_size", f"{w}x{h}", "-i", cam.path,
                 "-vf", f"fps=15,scale={PREVIEW_W}:{ph}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.on_frame_data)
        self.proc.finished.connect(self.on_preview_end)
        self.proc.start("ffmpeg", args)
        self.btn_prev.setText("Vorschau stoppen")
        self.preview.setText("Starte Vorschau …")
        self.host.status_changed()

    def on_frame_data(self) -> None:
        if not self.proc:
            return
        self.buf += bytes(self.proc.readAllStandardOutput())
        w, h = self.frame
        size = w * h * 3
        if len(self.buf) < size:
            return
        n = len(self.buf) // size
        data = bytes(self.buf[(n - 1) * size:n * size])  # nur das neueste Bild zeigen
        del self.buf[:n * size]
        img = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888)
        self.preview.setPixmap(QPixmap.fromImage(img).scaled(
            self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def on_preview_end(self, code: int, _status) -> None:
        proc, self.proc = self.proc, None
        err = bytes(proc.readAllStandardError()).decode(errors="replace").strip() if proc else ""
        self.btn_prev.setText("Vorschau starten")
        if code != 0 and err:
            busy = "busy" in err.lower()
            self.preview.setText("Kamera wird gerade von einem anderen Programm benutzt." if busy
                                 else f"Vorschau beendet: {err.splitlines()[-1]}")
        else:
            self.preview.setText("Vorschau aus")
        self.host.status_changed()

    def stop_preview(self) -> None:
        if self.proc:
            self.proc.finished.disconnect()
            self.proc.kill()
            self.proc.waitForFinished(1000)
            self.proc = None
            self.btn_prev.setText("Vorschau starten")
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Vorschau aus")
            self.host.status_changed()
