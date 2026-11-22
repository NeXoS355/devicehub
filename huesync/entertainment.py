"""Hue Entertainment API v2: areas, the DTLS stream, and the HueStream frame.

Only one entertainment stream can be active on a bridge at a time -- starting
one here kicks whatever was streaming before, including the Play HDMI Sync Box.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field

from .bridge import Bridge
from .dtls import DTLSPSKSocket
from .http import HueHTTPError

PORT = 2100
HEADER = b"HueStream"
COLORSPACE_RGB = 0x00
COLORSPACE_XY = 0x01


@dataclass
class Area:
    id: str
    name: str
    status: str
    channels: list[int] = field(default_factory=list)
    active_streamer: str | None = None

    def __str__(self) -> str:
        return (f"{self.name}  ({self.id})  status={self.status} "
                f"channels={len(self.channels)}")


def areas(bridge: Bridge) -> list[Area]:
    out = []
    for e in bridge._get("entertainment_configuration"):
        out.append(
            Area(
                id=e["id"],
                name=(e.get("metadata") or {}).get("name", e["id"][:8]),
                status=e.get("status", "?"),
                channels=[c["channel_id"] for c in (e.get("channels") or [])],
                active_streamer=(e.get("active_streamer") or {}).get("rid"),
            )
        )
    return sorted(out, key=lambda a: a.name.lower())


def find_area(bridge: Bridge, name: str) -> Area:
    found = [a for a in areas(bridge) if name.lower() in a.name.lower()]
    if not found:
        raise LookupError(f"no entertainment area matching {name!r}")
    return found[0]


def light_services(bridge: Bridge) -> dict[str, str]:
    """light resource id -> its entertainment service id (renderers only)."""
    devices = {d["id"]: d for d in bridge._get("device")}
    out: dict[str, str] = {}
    for ent in bridge._get("entertainment"):
        if not ent.get("renderer"):
            continue
        dev = devices.get((ent.get("owner") or {}).get("rid"))
        if not dev:
            continue
        for svc in dev.get("services", []):
            if svc["rtype"] == "light":
                out[svc["rid"]] = ent["id"]
    return out


def raw_area(bridge: Bridge, area_id: str) -> dict:
    for e in bridge._get("entertainment_configuration"):
        if e["id"] == area_id:
            return e
    raise LookupError(f"no entertainment area {area_id}")


def channel_positions(bridge: Bridge, area_id: str) -> dict[int, tuple[float, float]]:
    """channel id -> (x, y) in room coordinates. Height (z) is not used."""
    raw = raw_area(bridge, area_id)
    out = {}
    for ch in raw.get("channels") or []:
        pos = ch.get("position") or {}
        out[ch["channel_id"]] = (float(pos.get("x", 0.0)), float(pos.get("y", 0.0)))
    return out


def channel_names(bridge: Bridge, area_id: str) -> dict[int, str]:
    """channel id -> name of the light behind it, for readable output."""
    raw = raw_area(bridge, area_id)
    svc_to_light = {v: k for k, v in light_services(bridge).items()}
    names = {l.id: l.name for l in bridge.lights()}
    out = {}
    for ch in raw.get("channels") or []:
        for member in ch.get("members") or []:
            rid = (member.get("service") or {}).get("rid")
            light = svc_to_light.get(rid)
            if light and light in names:
                out[ch["channel_id"]] = names[light]
                break
    return out


def set_positions(
    bridge: Bridge, area_id: str, places: dict[str, tuple[float, float, float]]
) -> None:
    """Move lights inside an area. `places` maps light resource id -> (x, y, z).

    The bridge replaces the whole service_locations list on write, so the
    untouched entries have to be sent back unchanged alongside the new ones.
    """
    raw = raw_area(bridge, area_id)
    svc_of = light_services(bridge)
    wanted = {}
    for light_id, pos in places.items():
        svc = svc_of.get(light_id)
        if not svc:
            raise LookupError(f"light {light_id} has no entertainment service")
        wanted[svc] = pos

    locations = []
    for loc in (raw.get("locations") or {}).get("service_locations") or []:
        rid = (loc.get("service") or {}).get("rid")
        if rid in wanted:
            x, y, z = wanted.pop(rid)
            positions = [{"x": round(x, 5), "y": round(y, 5), "z": round(z, 5)}]
        else:
            positions = loc.get("positions") or [{"x": 0.0, "y": 0.0, "z": 0.0}]
        locations.append(
            {"service": {"rtype": "entertainment", "rid": rid}, "positions": positions}
        )
    if wanted:
        raise LookupError(
            f"lights not part of this area: {sorted(wanted)}"
        )
    bridge._put(
        f"entertainment_configuration/{area_id}",
        {"locations": {"service_locations": locations}},
    )


def create_area(bridge: Bridge, name: str, light_ids: list[str]) -> str:
    """Create a 'screen' area, one channel per light, spread left to right.

    Positions are in the bridge's room coordinate system: x -1 (left) .. +1
    (right), y -1 (back) .. +1 (front), z -1 (floor) .. +1 (ceiling). Lights are
    laid out along x behind the screen, which is what a monitor setup looks like.
    """
    svc_of = light_services(bridge)
    missing = [l for l in light_ids if l not in svc_of]
    if missing:
        raise LookupError(f"lights without an entertainment service: {missing}")

    n = len(light_ids)
    locations = []
    for i, light in enumerate(light_ids):
        x = 0.0 if n == 1 else round(-1.0 + 2.0 * i / (n - 1), 4)
        pos = {"x": x, "y": -0.5, "z": 0.0}  # behind the screen, eye height
        locations.append(
            {"service": {"rtype": "entertainment", "rid": svc_of[light]},
             "positions": [pos]}
        )

    body: dict = {
        "metadata": {"name": name},
        "configuration_type": "screen",
        "locations": {"service_locations": locations},
    }
    # No stream_proxy: the bridge rejects an explicit node together with mode
    # "auto" and picks a proxy itself when the field is absent.
    from .http import request
    resp = request(
        "POST", f"https://{bridge.ip}/clip/v2/resource/entertainment_configuration",
        body=body, headers={"hue-application-key": bridge.key},
    )
    data = (resp or {}).get("data") if isinstance(resp, dict) else None
    if not data:
        raise RuntimeError(f"area creation failed: {resp}")
    return data[0]["rid"]


def delete_area(bridge: Bridge, area_id: str) -> None:
    from .http import request
    request(
        "DELETE",
        f"https://{bridge.ip}/clip/v2/resource/entertainment_configuration/{area_id}",
        headers={"hue-application-key": bridge.key},
    )


def area_light_ids(bridge: Bridge, area_id: str) -> list[str]:
    """The light resource ids an area drives, in the bridge's own order."""
    raw = raw_area(bridge, area_id)
    return [
        svc["rid"] for svc in raw.get("light_services") or []
        if svc.get("rtype") == "light"
    ]


def frame(
    area_id: str,
    channels: list[tuple[int, tuple[int, int, int]]],
    seq: int = 0,
) -> bytes:
    """One HueStream v2 datagram.

    `channels` is an explicit list of (channel_id, (r, g, b)) with 16-bit
    components. Channel ids are spelled out rather than derived from list
    position: the bridge numbers channels itself, and nothing guarantees they
    start at 0 or stay contiguous once an area is edited.
    """
    if len(area_id) != 36:
        raise ValueError(f"entertainment area id must be 36 chars, got {len(area_id)}")
    out = bytearray(HEADER)
    out += bytes([0x02, 0x00])          # protocol version 2.0
    out += bytes([seq & 0xFF])          # sequence id (informational)
    out += b"\x00\x00"                  # reserved
    out += bytes([COLORSPACE_RGB])
    out += b"\x00"                       # reserved
    out += area_id.encode("ascii")      # 36 ASCII bytes
    for channel, (r, g, b) in channels:
        if not 0 <= channel <= 255:
            raise ValueError(f"channel id out of range: {channel}")
        out += bytes([channel]) + struct.pack(">HHH", r, g, b)
    return bytes(out)


class Stream:
    """Context manager: claims the area, opens DTLS, releases on exit."""

    def __init__(self, bridge: Bridge, clientkey: str, area: Area):
        self.bridge = bridge
        self.area = area
        self.clientkey = clientkey
        self.sock: DTLSPSKSocket | None = None
        self.seq = 0

    def __enter__(self) -> "Stream":
        self.bridge._put(
            f"entertainment_configuration/{self.area.id}", {"action": "start"}
        )
        # The bridge only accepts the handshake while the area is claimed, and
        # drops the claim again if nothing connects within a few seconds.
        #
        # Back off instead of hammering: right after a previous stream ends the
        # bridge needs a moment to release the port, and three attempts 0.5 s
        # apart was not enough -- restarting a stream then failed with
        # SSL_ERROR_SYSCALL and an empty error queue.
        last: Exception | None = None
        for delay in (0.0, 0.4, 0.8, 1.5, 2.5):
            if delay:
                time.sleep(delay)
            try:
                self.sock = DTLSPSKSocket(
                    self.bridge.ip, PORT,
                    identity=self.bridge.key.encode(),
                    psk=bytes.fromhex(self.clientkey),
                )
                return self
            except RuntimeError as exc:
                last = exc
        self._stop()
        raise RuntimeError(
            f"could not open entertainment stream after 5 attempts: {last}"
        )

    def send(
        self,
        colors: list[tuple[int, int, int]],
        channel_ids: list[int] | None = None,
    ) -> None:
        """Send one frame. Without channel_ids, the area's own ids are used."""
        if self.sock is None:
            raise RuntimeError("stream is not open")
        ids = channel_ids if channel_ids is not None else self.area.channels
        if len(ids) != len(colors):
            raise ValueError(f"got {len(colors)} colours for {len(ids)} channels")
        self.sock.send(frame(self.area.id, list(zip(ids, colors)), self.seq))
        self.seq = (self.seq + 1) & 0xFF

    def _stop(self) -> None:
        try:
            self.bridge._put(
                f"entertainment_configuration/{self.area.id}", {"action": "stop"}
            )
        except Exception:
            # Teardown must not mask the original error, and a failed release
            # is not fatal: the bridge drops the claim once the DTLS session
            # goes away.
            pass

    def __exit__(self, *_exc) -> None:
        # try/finally with a bare except: a second Ctrl-C landing here must not
        # skip releasing the area, or the bridge stays claimed and nothing else
        # (the Sync Box included) can stream until it times out.
        try:
            if self.sock:
                try:
                    self.sock.close()
                except Exception:
                    pass
                self.sock = None
        finally:
            self._stop()
