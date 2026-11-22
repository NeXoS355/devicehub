"""PipeWire/PulseAudio-Helfer über pactl (Lautstärke, Stumm, Audioprofile)."""

from __future__ import annotations

import json

from .system import run


def find_node(kind: str, vid: str, pid: str, name_hint: str = "") -> str | None:
    """Ausgabe- oder Eingabegerät (kind = 'sinks' | 'sources') über die USB-ID finden."""
    code, out = run(["pactl", "-f", "json", "list", kind])
    if code != 0:
        return None
    try:
        nodes = json.loads(out)
    except ValueError:
        return None
    vid, pid = vid.lower(), pid.lower()
    hint = name_hint.replace(" ", "_").lower()
    for n in nodes:
        p = n.get("properties", {})
        if p.get("device.class") == "monitor" or n.get("name", "").endswith(".monitor"):
            continue
        if vid and p.get("device.vendor.id", "").lower() == vid and \
           p.get("device.product.id", "").lower() == pid:
            return n["name"]
    if hint:  # Fallback: Name enthält Produktbezeichnung
        for n in nodes:
            name = n.get("name", "")
            if hint in name.lower() and not name.endswith(".monitor"):
                return name
    return None


def find_card(vid: str, pid: str) -> dict | None:
    code, out = run(["pactl", "-f", "json", "list", "cards"])
    if code != 0:
        return None
    try:
        for c in json.loads(out):
            p = c.get("properties", {})
            if p.get("device.vendor.id", "").lower() == vid.lower() and \
               p.get("device.product.id", "").lower() == pid.lower():
                return c
    except ValueError:
        pass
    return None


def input_profile_for(card: dict) -> str | None:
    """Profil mit Mikrofon-Eingang, das zum aktuellen Ausgabeprofil passt."""
    active = card.get("active_profile", "")
    profiles = card.get("profiles", {})
    if "input:" in active:
        return None
    candidates = [k for k, v in profiles.items() if "input:" in k and v.get("available", True)]
    for k in candidates:
        if k.startswith(active + "+"):
            return k
    return next((k for k in candidates if k.startswith("output:")), None)


def set_card_profile(card_name: str, profile: str) -> tuple[int, str]:
    return run(["pactl", "set-card-profile", card_name, profile])


def _kind(kind: str) -> str:
    return "sink" if kind == "sinks" else "source"


def get_volume(kind: str, node: str) -> tuple[int, bool]:
    k = _kind(kind)
    _, vol = run(["pactl", f"get-{k}-volume", node])
    _, mute = run(["pactl", f"get-{k}-mute", node])
    pct = 0
    for tok in vol.split():
        if tok.endswith("%"):
            pct = int(tok.rstrip("%"))
            break
    return pct, ("yes" in mute.lower() or "ja" in mute.lower())


def set_volume(kind: str, node: str, percent: int) -> None:
    run(["pactl", f"set-{_kind(kind)}-volume", node, f"{percent}%"])


def set_mute(kind: str, node: str, mute: bool | None) -> None:
    """mute=None schaltet um."""
    run(["pactl", f"set-{_kind(kind)}-mute", node, "toggle" if mute is None else ("1" if mute else "0")])
