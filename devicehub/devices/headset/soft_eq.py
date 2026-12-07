"""Software-Equalizer über PipeWire filter-chain.

Startet einen eigenen PipeWire-Client-Prozess (`pipewire -c <conf>`), der ein
virtuelles Ausgabegerät anlegt. Audio, das dort hineingeht, läuft durch zehn
Biquad-Filter und wird an das Headset weitergereicht. Die Verstärkungen werden
live per `pw-cli set-param` geändert – ohne Neustart, ohne Aussetzer.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

SINK_NAME = "effect_input.arctis_eq"
OUT_NAME = "effect_output.arctis_eq"
FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]


def _band(i: int, freq: int, gain: float) -> str:
    if i == 0:
        label, q = "bq_lowshelf", 0.7
    elif i == len(FREQS) - 1:
        label, q = "bq_highshelf", 0.7
    else:
        label, q = "bq_peaking", 1.41  # ~1 Oktave Bandbreite
    return (f'{{ type = builtin name = b{i} label = {label} '
            f'control = {{ "Freq" = {float(freq)} "Q" = {q} "Gain" = {float(gain)} }} }}')


def preamp_mult(gains: list[float]) -> float:
    """Vorabsenkung um die größte Anhebung, damit nichts übersteuert."""
    boost = max([0.0, *gains])
    return 10 ** (-boost / 20)


def build_config(target_sink: str, description: str, gains: list[float]) -> str:
    nodes = [f'{{ type = builtin name = pre label = linear '
             f'control = {{ "Mult" = {preamp_mult(gains):.6f} "Add" = 0.0 }} }}']
    nodes += [_band(i, f, g) for i, (f, g) in enumerate(zip(FREQS, gains))]
    links = ['{ output = "pre:Out" input = "b0:In" }']
    links += [f'{{ output = "b{i}:Out" input = "b{i + 1}:In" }}' for i in range(len(FREQS) - 1)]
    nl = "\n                "
    return f"""# automatisch erzeugt von DeviceHub – nicht von Hand bearbeiten
context.properties = {{ log.level = 0 }}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt args = {{ }} flags = [ ifexists nofail ] }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = "{description}"
            media.name       = "{description}"
            filter.graph = {{
                nodes = [
                {nl.join(nodes)}
                ]
                links = [
                {nl.join(links)}
                ]
            }}
            audio.channels = 2
            audio.position = [ FL FR ]
            capture.props = {{
                node.name   = "{SINK_NAME}"
                media.class = Audio/Sink
            }}
            playback.props = {{
                node.name         = "{OUT_NAME}"
                node.passive      = true
                node.dont-reconnect = true
                target.object     = "{target_sink}"
                stream.dont-remix = true
            }}
        }}
    }}
]
"""


class SoftEQ:
    def __init__(self, conf_dir: Path) -> None:
        self.conf_path = conf_dir / "eq-filter-chain.conf"
        self.proc: subprocess.Popen | None = None
        self.node_id: int | None = None
        self.prev_default: str | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, target_sink: str, gains: list[float],
              description: str = "Arctis Nova 7 (Equalizer)") -> str | None:
        """Startet den Filter; liefert Fehlermeldung oder None."""
        self.stop()
        self.conf_path.parent.mkdir(parents=True, exist_ok=True)
        self.conf_path.write_text(build_config(target_sink, description, gains))
        try:
            self.proc = subprocess.Popen(["pipewire", "-c", str(self.conf_path)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        except OSError:
            self.proc = None
            return "Programm „pipewire“ nicht gefunden – siehe Einstellungen → Headset"
        for _ in range(40):  # bis zu 4 s auf den Knoten warten
            time.sleep(0.1)
            if self.proc.poll() is not None:
                err = (self.proc.stderr.read() if self.proc.stderr else "").strip()
                self.proc = None
                return err.splitlines()[-1] if err else "pipewire-Filter beendet sich sofort"
            self.node_id = self._find_node()
            if self.node_id is not None:
                break
        else:
            self.stop()
            return "Equalizer-Gerät erscheint nicht in PipeWire"
        self.prev_default = _default_sink()
        _pactl("set-default-sink", SINK_NAME)
        return None

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            # Standardausgabe zurücksetzen, bevor das Gerät verschwindet
            if _default_sink() == SINK_NAME and self.prev_default and self.prev_default != SINK_NAME:
                _pactl("set-default-sink", self.prev_default)
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self.node_id = None

    def set_gains(self, gains: list[float]) -> bool:
        if not self.running:
            return False
        if self.node_id is None:
            self.node_id = self._find_node()
            if self.node_id is None:
                return False
        params = [f'"pre:Mult" {preamp_mult(gains):.6f}']
        params += [f'"b{i}:Gain" {float(g)}' for i, g in enumerate(gains)]
        r = subprocess.run(["pw-cli", "set-param", str(self.node_id), "Props",
                            "{ params = [ " + " ".join(params) + " ] }"],
                           capture_output=True, text=True)
        return r.returncode == 0

    @staticmethod
    def _find_node() -> int | None:
        try:
            out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=5).stdout
            for obj in json.loads(out):
                if obj.get("type") == "PipeWire:Interface:Node":
                    props = (obj.get("info") or {}).get("props") or {}
                    if props.get("node.name") == SINK_NAME:
                        return obj["id"]
        except (ValueError, subprocess.TimeoutExpired, OSError):
            pass
        return None


def _pactl(*args: str) -> str:
    """pactl aufrufen; ohne pactl (optional) bleibt nur die Standardausgabe unverändert."""
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _default_sink() -> str | None:
    return _pactl("get-default-sink") or None
