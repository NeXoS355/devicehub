"""Anbindung an HeadsetControl – ohne Oberfläche.

Achtung: "--test-device" allein schickt Befehle trotzdem auch ans echte Headset;
erst zusammen mit "-d" der Testgeräte-ID bleibt es beim Testgerät.
"""

from __future__ import annotations

import json
import shutil

from ...core.system import run

TEST_DEVICE_ID = "f00b:a00c"
MAX_DISCRETE_STEPS = 21  # mehr Stufen → stufenloser Regler


class HeadsetControl:
    def __init__(self, test_mode: bool = False) -> None:
        self.test_mode = test_mode
        self.extra = ["--test-device"] if test_mode else []
        self.device_id: str | None = TEST_DEVICE_ID if test_mode else None  # "vid:pid"

    @staticmethod
    def installed() -> bool:
        return shutil.which("headsetcontrol") is not None

    def select(self, vid: str, pid: str) -> None:
        """Alle weiteren Befehle gezielt an dieses Headset schicken."""
        if not self.test_mode:
            self.device_id = f"{vid.lower().removeprefix('0x')}:{pid.lower().removeprefix('0x')}"

    def call(self, args: list[str], timeout: float = 8.0, select: bool = True) -> tuple[int, str]:
        dev = ["-d", self.device_id] if (select and self.device_id) else []
        return run(["headsetcontrol", *dev, *self.extra, *args], timeout)

    def status(self) -> dict:
        """Alle Headsets mit Status als JSON (blockiert)."""
        code, out = self.call(["-o", "json"], select=self.test_mode)
        try:
            return json.loads(out)
        except ValueError:
            return {"error": out or f"Exit {code}"}

    def read_sidetone(self) -> dict:
        _, out = self.call(["-s", "-o", "json"])
        try:
            side = json.loads(out)["devices"][0].get("sidetone")
            return side if isinstance(side, dict) else {}
        except (ValueError, KeyError, IndexError):
            return {}


# ------------------------------------------------------------ Sidetone-Stufen
def step_names(n: int) -> list[str]:
    named = {2: ["Aus", "An"], 3: ["Aus", "Niedrig", "Hoch"],
             4: ["Aus", "Niedrig", "Mittel", "Hoch"]}
    return named.get(n, ["Aus"] + [f"Stufe {i}/{n - 1}" for i in range(1, n)])


def level_to_step(level: int, n: int) -> int:
    return max(0, min(n - 1, round(level * (n - 1) / 128)))


def step_candidates(i: int, n: int) -> list[int]:
    """0–128-Werte, die bei den Umrechnungen von HeadsetControl auf Stufe i landen."""
    if i <= 0:
        return [0]
    if i >= n - 1:
        return [128]
    linear = round(i * 128 / (n - 1))       # lineare Abbildung
    bucket = 128 // n
    mid = bucket * i + bucket // 2          # mapSidetoneToDiscrete<N>
    return list(dict.fromkeys([linear, mid]))


# ------------------------------------------------------------ Funktionen
# Einfache Gerätefunktionen: Config-Key → (Capability, CLI-Option, Bezeichnung, Auswahl)
# Auswahl = Anzeigenamen (Index = Wert) oder None für Ein/Aus-Schalter.
SIMPLE_OPTIONS = {
    "lights":         ("CAP_LIGHTS", "-l", "Beleuchtung (LEDs)", None),
    "voice_prompts":  ("CAP_VOICE_PROMPTS", "-v", "Sprachansagen", None),
    "rotate_to_mute": ("CAP_ROTATE_TO_MUTE", "-r", "Stumm beim Hochklappen des Mikrofonarms", None),
    "volume_limiter": ("CAP_VOLUME_LIMITER", "--volume-limiter", "Lautstärkebegrenzer (Hardware)", None),
    "bt_on":          ("CAP_BT_WHEN_POWERED_ON", "--bt-when-powered-on",
                       "Bluetooth beim Einschalten aktivieren", None),
    "noise_filter":   ("CAP_NOISE_FILTER", "--noise-filter", "Rauschfilter", ["Aus", "Niedrig", "Hoch"]),
    "mute_led":       ("CAP_MICROPHONE_MUTE_LED_BRIGHTNESS", "--microphone-mute-led-brightness",
                       "Mute-LED Helligkeit", ["Aus", "Niedrig", "Mittel", "Hoch"]),
    "anc":            ("CAP_ANC", "--anc", "Geräuschunterdrückung (ANC)",
                       ["Aus", "Geräuschunterdrückung", "Umgebungsgeräusche"]),
    "anc_startup":    ("CAP_ANC_STARTUP_MODE", "--anc-startup-mode", "ANC beim Einschalten",
                       ["Aus", "Geräuschunterdrückung", "Umgebungsgeräusche", "Wie beim Ausschalten"]),
}
# Schieberegler: Config-Key → (Capability, CLI-Option, min, max, Standard, Suffix)
SLIDER_OPTIONS = {
    "mic_volume":     ("CAP_MICROPHONE_VOLUME", "--microphone-volume", 0, 128, 64, ""),
    "bt_call_volume": ("CAP_BT_CALL_VOLUME", "--bt-call-volume", 0, 100, 50, " %"),
}
# Funktionen, die auf der Seite „Gerät“ liegen (für das Ein-/Ausblenden der Seite)
DEVICE_PAGE_CAPS = {"CAP_INACTIVE_TIME", "CAP_ANC_STARTUP_MODE", "CAP_LIGHTS", "CAP_VOICE_PROMPTS",
                    "CAP_NOTIFICATION_SOUND", "CAP_BT_WHEN_POWERED_ON", "CAP_BT_CALL_VOLUME"}

EQ_FREQS = ["32", "64", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
# Kurven der SteelSeries-Presets (aus HeadsetControl übernommen)
EQ_PRESETS = {
    "Flat":   [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Bass":   [3.5, 5.5, 4, 1, -1.5, -1.5, -1, -1, -1, -1],
    "Focus":  [-5, -3.5, -1, -3.5, -2.5, 4, 6, -3.5, 0, 0],
    "Smiley": [3, 3.5, 1.5, -1.5, -4, -4, -2.5, 1.5, 3, 4],
}
