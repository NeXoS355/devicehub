"""Fensterhülle: Seitenleiste mit Gerätegruppen, Seitenstapel, Tray und Statusleiste.

Kennt keine Gerätedetails – alles Gerätespezifische steckt in devices/<typ>/.

Aufruf:  python3 -m devicehub [--tray] [--test-device]
         python3 -m devicehub --install-desktop [--autostart]
  --tray             nur im Tray starten
  --test-device      HeadsetControl-Testgerät verwenden (alle Funktionen, eigene Einstellungsdatei)
  --install-desktop  Startmenü-Eintrag anlegen (mit --autostart auch Start beim Anmelden)
"""

from __future__ import annotations

import os
import sys

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMenu, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
    QWidget,
)

from . import APP_NAME
from .core import desktop
from .core.config import Config, migrate_config_dir
from .core.system import init_dispatcher
from .devices import REGISTRY, enabled, install_hint
from .devices.base import DeviceModule
from .ui.theme import HUES, apply_theme
from .ui.info_page import InfoPage
from .ui.settings_page import SettingsPage
from .ui.widgets import LOW_BATTERY, DeviceNav, DeviceTile, PageTabs, app_icon, hint, page


class MainWindow(QMainWindow):
    def __init__(self, test_mode: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(980, 760)
        self.test_mode = test_mode
        self.config = Config("settings-testdevice.json" if test_mode else "settings.json")

        # Zwei Ebenen: links die Geräte, rechts oben die Seiten (Reiter) des gewählten Geräts
        self.devices = QStackedWidget()
        self.nav = DeviceNav(APP_NAME)
        self.modules: list[DeviceModule] = []
        self.tiles: dict[DeviceModule, DeviceTile] = {}
        self.tile_index: dict[DeviceModule, int] = {}
        self.low_warned: set[str] = set()
        self.page_tabs: dict[QWidget, tuple[PageTabs, int]] = {}
        self.restart_requested = False
        choices = self.config.section("app").get("modules") or {}
        running: set[str] = set()
        errors: dict[str, str] = {}
        for info in REGISTRY:
            if not enabled(info, choices):
                continue  # abgeschaltet: nicht laden, keine Kachel
            running.add(info.key)
            hue = HUES.get(info.kind, "#8494A5")
            tile = self.nav.addDevice(info.kind, info.title, hue)
            missing = info.missing()
            cls = None
            if not missing:
                try:
                    cls = info.load()
                except Exception as e:  # z. B. fehlendes Python-Modul – die übrigen Module laufen weiter
                    errors[info.key] = f"{type(e).__name__}: {e}"
            if cls is None:  # Programm fehlt oder Laden gescheitert → Hinweisseite statt Modul
                w, v = page(info.title)
                v.addWidget(hint(
                    f"Für dieses Gerät fehlt: {', '.join(n.title for n in missing)} – installieren mit "
                    f"„{install_hint(missing)}“. Danach die App neu starten." if missing else
                    f"Das Modul konnte nicht geladen werden ({errors[info.key]})."))
                v.addWidget(hint("Unter „Einstellungen“ stehen alle Abhängigkeiten und Befehle für andere "
                                 "Systeme; dort lässt sich das Modul auch abschalten."))
                v.addStretch()
                self.devices.addWidget(w)
                tile.setStatus("Einrichtung nötig" if missing else "Fehler beim Laden")
                continue
            mod = cls(self)
            pages = mod.build_pages() + [("Info", InfoPage(mod).widget)]
            self.tile_index[mod] = self.devices.addWidget(self._device_panel(pages, hue))
            self.modules.append(mod)
            self.tiles[mod] = tile
            tile.setVisible(False)  # erst zeigen, wenn ein passendes Gerät erkannt ist
        # Einstellungen: fester Eintrag unten in der Seitenleiste
        loaded = {m.key: m for m in self.modules}
        self.settings = SettingsPage(self.config, running, errors, self.restart,
                                     lambda key: loaded[key].available() if key in loaded else None)
        self.nav.addDevice("settings", "Einstellungen", "#8494A5", footer=True).setStatus("Module")
        self.settings_panel = self._device_panel([("Einstellungen", self.settings.widget)], "#8494A5")
        self.devices.addWidget(self.settings_panel)
        # Platzhalter, solange kein unterstütztes Gerät angeschlossen ist
        self.empty_page, ev = page()
        ev.addStretch()
        self.lbl_empty = QLabel("Suche nach Geräten …")
        self.lbl_empty.setObjectName("deviceName")
        ev.addWidget(self.lbl_empty)
        ev.addWidget(hint("Unterstützte Geräte erscheinen hier automatisch, sobald sie angeschlossen sind. "
                          "Welche Gerätetypen die App sucht, legst du unter „Einstellungen“ fest."))
        ev.addStretch()
        self.devices.addWidget(self.empty_page)
        self.nav.currentChanged.connect(
            lambda i: self.devices.setCurrentIndex(i) if i >= 0 else self.devices.setCurrentWidget(self.empty_page))
        QTimer.singleShot(15_000, lambda: self.lbl_empty.setText("Keine unterstützten Geräte gefunden"))

        central = QWidget()
        central.setObjectName("central")
        cl = QHBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.nav)
        cl.addWidget(self.devices, 1)
        self.setCentralWidget(central)
        central.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        central.setFocus()  # kein Fokusrahmen in der Seitenleiste beim Start

        self.tray = QSystemTrayIcon(app_icon(), self)
        menu = QMenu()
        menu.addAction(QAction("Öffnen", self, triggered=self.show_normal))
        for mod in self.modules:
            for act in mod.tray_actions():
                menu.addAction(act)
        menu.addSeparator()
        menu.addAction(QAction("Beenden", self, triggered=QApplication.quit))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_tray)
        self.tray.show()
        QApplication.instance().aboutToQuit.connect(self.shutdown)

        self._background: bool | None = None  # noch unbekannt
        for mod in self.modules:
            mod.start()

    def _device_panel(self, pages: list[tuple[str, QWidget]], hue: str) -> QWidget:
        """Reiterleiste + Seitenstapel für ein Gerät."""
        panel = QWidget()
        panel.setObjectName("central")
        v = QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        tabs = PageTabs(hue)
        stack = QStackedWidget()
        for i, (title, w) in enumerate(pages):
            tabs.addTab(title)
            stack.addWidget(w)
            self.page_tabs[w] = (tabs, i)
        tabs.currentChanged.connect(stack.setCurrentIndex)
        tabs.setVisible(len(pages) > 1)
        v.addWidget(tabs)
        v.addWidget(stack, 1)
        return panel

    # ---------------------------------------------------- Host-API für Module
    def message(self, text: str, timeout_ms: int = 5000) -> None:
        self.statusBar().showMessage(text, timeout_ms)

    def notify(self, text: str, warning: bool = False) -> None:
        icon = QSystemTrayIcon.MessageIcon.Warning if warning else QSystemTrayIcon.MessageIcon.Information
        self.tray.showMessage(APP_NAME, text, icon, 8000 if warning else 2000)

    def set_page_visible(self, page_widget: QWidget, visible: bool) -> None:
        if page_widget in self.page_tabs:
            tabs, i = self.page_tabs[page_widget]
            tabs.setTabVisible(i, visible)

    def status_changed(self) -> None:
        """Statuszeilen der Geräteleiste aktualisieren, Module ohne Gerät ausblenden."""
        for mod, tile in self.tiles.items():
            tile.setStatus(mod.status_text())
            self.nav.setTileVisible(self.tile_index[mod], mod.available())
        if self.devices.currentWidget() is self.settings_panel:
            self.settings.render()  # Kennzeichen „Gerät verbunden“ aktuell halten
        elif not self.nav.hasVisibleTiles():
            self.devices.setCurrentWidget(self.empty_page)

    def battery_changed(self) -> None:
        """Der Tooltip des Tray-Symbols listet die Akkustände aller Geräte."""
        self.status_changed()
        states = [s for s in (m.battery() for m in self.modules) if s is not None]
        for s in states:  # einmal warnen, wenn ein Akku knapp wird (gilt für alle Geräte)
            low = s.level is not None and s.level <= LOW_BATTERY and not s.charging
            if low and s.device not in self.low_warned:
                self.notify(f"{s.device}: Akku niedrig ({s.level} %)", warning=True)
                self.low_warned.add(s.device)
            elif not low:
                self.low_warned.discard(s.device)
        lines = [f"{s.device}: {s.text}" for s in states] or ["Kein Gerät verbunden"]
        self.tray.setToolTip(APP_NAME + "\n" + "\n".join(lines))

    # ---------------------------------------------------- Fenster/Tray
    def on_tray(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.hide() if self.isVisible() else self.show_normal()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            for mod in self.modules:
                if mod.on_tray_middle_click():
                    break

    def show_normal(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def update_background(self) -> None:
        """Module zwischen Vorder- und Hintergrundbetrieb umschalten (versteckt oder minimiert)."""
        bg = not self.isVisible() or self.isMinimized()
        if bg == self._background:
            return
        first = self._background is None
        self._background = bg
        for mod in self.modules:
            mod.set_background(bg)
            if not bg and not first:  # beim Start haben die Module gerade erst gelesen
                mod.on_window_shown()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.update_background()

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.update_background()

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange:
            self.update_background()

    def restart(self) -> None:
        """App beenden und neu starten (nach dem Ein-/Ausschalten von Modulen); main() startet neu."""
        self.restart_requested = True
        QApplication.quit()

    def shutdown(self) -> None:
        for mod in self.modules:
            mod.shutdown()

    def closeEvent(self, e) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            e.ignore()
            self.hide()
        else:
            e.accept()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    if "--install-desktop" in argv:
        for path in desktop.install(autostart="--autostart" in argv):
            print(f"Angelegt: {path}")
        return 0
    desktop.refresh()  # App verschoben/umbenannt? Dann Startmenü/Autostart nachziehen
    migrate_config_dir()  # nur hier und im Tastendienst – nie schon beim Import (Tests, Werkzeuge)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("devicehub")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    init_dispatcher()
    win = MainWindow(test_mode="--test-device" in argv)
    if "--tray" not in argv:
        win.show()
    QTimer.singleShot(0, win.update_background)  # auch beim Start nur im Tray
    code = app.exec()
    if win.restart_requested:  # erst hier: alle Module haben ihre shutdown()-Arbeit erledigt
        os.execv(sys.executable, restart_argv(sys.executable, sys.orig_argv))
    return code


def restart_argv(executable: str, orig_argv: list[str]) -> list[str]:
    """Aufruf für den Neustart: derselbe Interpreter mit denselben Argumenten (auch „-m devicehub“),
    aber mit Fenster – wer auf „Neu starten“ klickt, hat es gerade offen."""
    return [executable, *(a for a in orig_argv[1:] if a != "--tray")]
