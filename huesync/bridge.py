"""Hue Bridge client -- CLIP v2 (`/clip/v2/resource/...`).

Pairing still goes through the legacy v1 endpoint; that is the documented way
to mint an application key.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .http import HueHTTPError, request


class NotPressed(Exception):
    """Link button was not pressed within the pairing window."""


def pair(
    ip: str, app: str = "huesync-tui", device: str = "pc", wait: float = 30.0
) -> tuple[str, str]:
    """Poll /api until the link button is pressed.

    Returns (application_key, client_key). The client key is the DTLS pre-shared
    key for the Entertainment API and is handed out ONLY at pairing time -- it
    cannot be read back later, so always store it.
    """
    deadline = time.monotonic() + wait
    while True:
        try:
            resp = request(
                "POST", f"https://{ip}/api",
                body={"devicetype": f"{app}#{device}", "generateclientkey": True},
            )
        except HueHTTPError as exc:
            raise RuntimeError(f"pairing failed: {exc}") from None
        if isinstance(resp, list) and resp:
            item = resp[0]
            if "success" in item:
                ok = item["success"]
                return ok["username"], ok.get("clientkey", "")
            err = item.get("error", {})
            if err.get("type") != 101:  # 101 = link button not pressed
                raise RuntimeError(f"pairing failed: {err}")
        if time.monotonic() >= deadline:
            raise NotPressed("link button not pressed in time")
        time.sleep(1.0)


@dataclass
class Light:
    id: str
    name: str
    on: bool
    brightness: float          # 0..100
    mirek: int | None = None   # colour temperature, None if unsupported
    mirek_range: tuple[int, int] = (153, 500)
    reachable: bool = True
    is_group: bool = False
    members: list[str] = field(default_factory=list)


class Bridge:
    def __init__(self, ip: str, key: str):
        self.ip = ip
        self.key = key

    # -- plumbing ---------------------------------------------------------- #

    def _url(self, path: str) -> str:
        return f"https://{self.ip}/clip/v2/resource/{path}"

    def _get(self, path: str) -> list[dict]:
        resp = request("GET", self._url(path), headers={"hue-application-key": self.key})
        return (resp or {}).get("data", []) if isinstance(resp, dict) else []

    def _put(self, path: str, body: dict) -> object:
        return request(
            "PUT", self._url(path), body=body, headers={"hue-application-key": self.key}
        )

    # -- reads ------------------------------------------------------------- #

    def resources(self, kind: str) -> list[dict]:
        """Raw CLIP v2 items of one resource type ("light", "room", "zone", ...),
        for callers that need fields the typed readers below leave out."""
        return self._get(kind)

    def lights(self) -> list[Light]:
        out = []
        for item in self._get("light"):
            ct = item.get("color_temperature") or {}
            schema = ct.get("mirek_schema") or {}
            out.append(
                Light(
                    id=item["id"],
                    name=(item.get("metadata") or {}).get("name", item["id"][:8]),
                    on=bool((item.get("on") or {}).get("on")),
                    brightness=float((item.get("dimming") or {}).get("brightness", 0.0)),
                    mirek=ct.get("mirek") if ct.get("mirek_valid") else None,
                    mirek_range=(
                        schema.get("mirek_minimum", 153),
                        schema.get("mirek_maximum", 500),
                    ),
                    reachable=True,
                )
            )
        return sorted(out, key=lambda l: l.name.lower())

    def groups(self) -> list[Light]:
        """Rooms and zones, addressed through their grouped_light service."""
        glights = {g["id"]: g for g in self._get("grouped_light")}
        out = []
        for kind in ("room", "zone"):
            for item in self._get(kind):
                svc = next(
                    (s["rid"] for s in item.get("services", [])
                     if s["rtype"] == "grouped_light"),
                    None,
                )
                if svc is None or svc not in glights:
                    continue
                g = glights[svc]
                out.append(
                    Light(
                        id=svc,
                        name=(item.get("metadata") or {}).get("name", kind),
                        on=bool((g.get("on") or {}).get("on")),
                        brightness=float((g.get("dimming") or {}).get("brightness", 0.0)),
                        is_group=True,
                        members=[c["rid"] for c in item.get("children", [])],
                    )
                )
        return sorted(out, key=lambda l: l.name.lower())

    def scenes(self) -> list[tuple[str, str, str]]:
        """(scene id, scene name, group rid)."""
        return [
            (s["id"], (s.get("metadata") or {}).get("name", s["id"][:8]),
             (s.get("group") or {}).get("rid", ""))
            for s in self._get("scene")
        ]

    # -- writes ------------------------------------------------------------ #

    def _res(self, light: Light) -> str:
        return f"{'grouped_light' if light.is_group else 'light'}/{light.id}"

    def set_on(self, light: Light, on: bool) -> None:
        self._put(self._res(light), {"on": {"on": on}})

    def set_brightness(self, light: Light, pct: float) -> None:
        pct = max(0.0, min(100.0, pct))
        body: dict = {"dimming": {"brightness": round(pct, 1)}}
        # brightness 0 is not "off" in CLIP v2; be explicit about both.
        body["on"] = {"on": pct > 0}
        self._put(self._res(light), body)

    def set_mirek(self, light: Light, mirek: int) -> None:
        lo, hi = light.mirek_range
        self._put(self._res(light), {"color_temperature": {"mirek": max(lo, min(hi, mirek))}})

    def rest_state(
        self, light_ids: list[str], mirek: int = 370, percent: float = 50.0
    ) -> list[str]:
        """Put lights back to a neutral warm white at a usable brightness.

        Meant for leaving the room in a sane state after a stream ends: a
        stream can leave a lamp on any colour at any level, including nearly
        black, which looks broken rather than off. mirek 370 is about 2700 K.

        Only works once the entertainment stream has been released -- while one
        is active the next frame overwrites anything written here. Returns the
        ids it could not set.
        """
        failed = []
        for light_id in light_ids:
            body = {
                "on": {"on": True},
                "dimming": {"brightness": round(max(0.0, min(100.0, percent)), 1)},
                "color_temperature": {"mirek": max(153, min(500, int(mirek)))},
            }
            try:
                self._put(f"light/{light_id}", body)
            except Exception:
                failed.append(light_id)
        return failed

    def lights_off(self, light_ids: list[str]) -> list[str]:
        """Switch individual lights off. Returns the ids it could not set."""
        failed = []
        for light_id in light_ids:
            try:
                self._put(f"light/{light_id}", {"on": {"on": False}})
            except Exception:
                failed.append(light_id)
        return failed

    def recall_scene(self, scene_id: str) -> None:
        self._put(f"scene/{scene_id}", {"recall": {"action": "active"}})
