"""Tasten je Mausmodell: Namen und Lage in der Grafik (diagram.py) – ohne Oberfläche.

libratbag meldet nur die Anzahl der Tasten, weder Lage noch Namen; die Reihenfolge legt der Treiber
je Modell fest. Deshalb gibt es hier je USB-ID eine Tabelle. Für unbekannte Mäuse gilt GENERIC:
nur die Tasten, deren Lage bei libratbag praktisch immer gleich ist, stehen in der Grafik; alle
übrigen nur in der Liste als „Taste 6, 7 …“.

Neues Modell: Tasten der Reihe nach an der Maus drücken (z. B. mit „ratbagctl <maus> button N get“
und Belegung ändern) und einen Eintrag in LAYOUTS anlegen.

Koordinaten in Anteilen des Gehäuses (0..1):
  top   Draufsicht, vorne oben, Daumenablage links
  side  linke Seite, vorne links, Unterseite unten
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Part:
    view: str                        # top | side
    shape: str                       # body-left | body-right | rect | pill | tri-left | tri-right
    rect: tuple[float, float, float, float] = (0, 0, 0, 0)  # x, y, w, h
    side: str = "right"              # Draufsicht: Marker links oder rechts der Maus
    anchor: tuple[float, float] | None = None  # Ende der Führungslinie, sonst Mitte der Form


@dataclass
class Layout:
    short: str                       # für Statuszeile, z. B. „G502“
    names: list[str]                 # Tastennamen in libratbag-Reihenfolge
    parts: dict[int, Part] = field(default_factory=dict)
    dpi_hint: str = ""               # wie man an der Maus die DPI-Stufe wechselt
    tested: bool = False             # Reihenfolge am Gerät bestätigt

    def name(self, i: int) -> str:
        return self.names[i] if i < len(self.names) else f"Taste {i + 1}"


# Lage, die bei libratbag-Mäusen praktisch immer gilt
_LEFT = Part("top", "body-left", side="left", anchor=(0.33, 0.07))
_RIGHT = Part("top", "body-right", anchor=(0.67, 0.07))
_WHEEL = Part("top", "rect", (0.455, 0.12, 0.09, 0.19), anchor=(0.50, 0.14))  # Anker oben: Kipptasten mittig
_THUMB_BACK = Part("side", "pill", (0.47, 0.40, 0.15, 0.10))
_THUMB_FRONT = Part("side", "pill", (0.30, 0.40, 0.15, 0.10))

GENERIC = Layout(
    short="Maus",
    names=["Linke Taste", "Rechte Taste", "Mittlere Taste (Rad drücken)",
           "Taste 4 (meist Daumen hinten)", "Taste 5 (meist Daumen vorne)"],
    parts={0: _LEFT, 1: _RIGHT, 2: _WHEEL, 3: _THUMB_BACK, 4: _THUMB_FRONT},
)

# Index 5 = Daumentaste (am Gerät bestätigt: löst dort den belegten Rechtsklick aus),
# Index 8 = Taste hinter dem Rad (ab Werk Profilwechsel).
G502 = Layout(
    short="G502",
    names=["Linke Taste", "Rechte Taste", "Mittlere Taste (Rad drücken)", "Daumen hinten (G4)",
           "Daumen vorne (G5)", "Daumentaste (G6)", "Neben links, hinten (G7)",
           "Neben links, vorne (G8)", "Oben hinter dem Rad (G9)", "Rad nach rechts kippen",
           "Rad nach links kippen"],
    parts={
        0: _LEFT, 1: _RIGHT, 2: _WHEEL, 3: _THUMB_BACK, 4: _THUMB_FRONT,
        5: Part("side", "pill", (0.15, 0.50, 0.08, 0.13)),
        6: Part("top", "pill", (0.22, 0.235, 0.06, 0.075), "left"),
        7: Part("top", "pill", (0.235, 0.145, 0.06, 0.075), "left"),
        8: Part("top", "rect", (0.465, 0.345, 0.07, 0.045)),
        9: Part("top", "tri-right", (0.565, 0.18, 0.04, 0.07)),
        10: Part("top", "tri-left", (0.395, 0.18, 0.04, 0.07), "left"),
    },
    dpi_hint="Mit G7/G8 schaltest du an der Maus zwischen den Stufen um.",
    tested=True,
)

LAYOUTS: dict[str, Layout] = {  # „vid:pid“ (klein) → Tasten
    "046d:c332": G502,           # G502 Proteus Spectrum
}


def usb_id(model: str) -> str:
    """ratbagd-Modell „usb:046d:c332:0“ → „046d:c332“ (leer, wenn nicht USB/Bluetooth)."""
    parts = (model or "").lower().split(":")
    return f"{parts[1]}:{parts[2]}" if len(parts) >= 3 and parts[0] in ("usb", "bluetooth") else ""


def for_model(model: str) -> Layout:
    return LAYOUTS.get(usb_id(model), GENERIC)
