"""Find Hue Bridges on the LAN.

Three strategies, tried in order and merged:
  1. mDNS  -- "_hue._tcp.local."
  2. N-UPnP -- https://discovery.meethue.com (needs internet)
  3. subnet probe -- fingerprint every host on the local /24 via its HTTPS API
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import socket
import struct
import subprocess
import time
from dataclasses import dataclass

from .http import request

MDNS_ADDR = "224.0.0.251"
MDNS_PORT = 5353
BRIDGE_SERVICE = "_hue._tcp.local."


@dataclass
class Device:
    kind: str  # always "bridge"; kept so output stays self-describing
    ip: str
    name: str = ""
    id: str = ""
    source: str = ""

    def __str__(self) -> str:
        label = self.name or "?"
        extra = f" [{self.id}]" if self.id else ""
        return f"{self.kind:8s} {self.ip:15s} {label}{extra} (via {self.source})"


# --------------------------------------------------------------------------- #
# mDNS
# --------------------------------------------------------------------------- #

def _encode_name(name: str) -> bytes:
    out = b""
    for label in name.rstrip(".").split("."):
        out += bytes([len(label)]) + label.encode()
    return out + b"\x00"


def _query(services: list[str]) -> bytes:
    header = struct.pack(">HHHHHH", 0, 0, len(services), 0, 0, 0)
    body = b""
    for svc in services:
        body += _encode_name(svc) + struct.pack(">HH", 12, 1)  # PTR / IN
    return header + body


def _read_name(buf: bytes, off: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    end = off
    while True:
        if off >= len(buf):
            break
        length = buf[off]
        if length == 0:
            off += 1
            if not jumped:
                end = off
            break
        if length & 0xC0 == 0xC0:  # compression pointer
            ptr = struct.unpack(">H", buf[off : off + 2])[0] & 0x3FFF
            if not jumped:
                end = off + 2
            off = ptr
            jumped = True
            continue
        off += 1
        labels.append(buf[off : off + length].decode(errors="replace"))
        off += length
        if not jumped:
            end = off
    return ".".join(labels), end


def _parse(buf: bytes) -> dict[str, list[tuple]]:
    """Return records grouped by type: A, PTR, SRV, TXT."""
    out: dict[str, list[tuple]] = {"A": [], "PTR": [], "SRV": [], "TXT": []}
    try:
        _, _, qd, an, ns, ar = struct.unpack(">HHHHHH", buf[:12])
    except struct.error:
        return out
    off = 12
    for _ in range(qd):
        _, off = _read_name(buf, off)
        off += 4
    for _ in range(an + ns + ar):
        name, off = _read_name(buf, off)
        if off + 10 > len(buf):
            break
        rtype, _rclass, _ttl, rdlen = struct.unpack(">HHIH", buf[off : off + 10])
        off += 10
        rdata = buf[off : off + rdlen]
        if rtype == 1 and rdlen == 4:
            out["A"].append((name, socket.inet_ntoa(rdata)))
        elif rtype == 12:
            target, _ = _read_name(buf, off)
            out["PTR"].append((name, target))
        elif rtype == 33 and rdlen >= 6:
            host, _ = _read_name(buf, off + 6)
            port = struct.unpack(">H", rdata[4:6])[0]
            out["SRV"].append((name, host, port))
        elif rtype == 16:
            pairs = {}
            i = 0
            while i < len(rdata):
                n = rdata[i]
                item = rdata[i + 1 : i + 1 + n].decode(errors="replace")
                k, _, v = item.partition("=")
                pairs[k] = v
                i += 1 + n
            out["TXT"].append((name, pairs))
        off += rdlen
    return out


def mdns_discover(timeout: float = 3.0) -> list[Device]:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", MDNS_PORT))
        sock.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_ADD_MEMBERSHIP,
            struct.pack("4s4s", socket.inet_aton(MDNS_ADDR), socket.inet_aton("0.0.0.0")),
        )
    except OSError:
        return []

    addrs: dict[str, str] = {}      # hostname -> ip
    srv: dict[str, str] = {}        # instance -> hostname
    txt: dict[str, dict] = {}       # instance -> txt pairs
    instances: dict[str, str] = {}  # instance -> service

    with sock:
        sock.sendto(_query([BRIDGE_SERVICE]), (MDNS_ADDR, MDNS_PORT))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            sock.settimeout(max(0.1, deadline - time.monotonic()))
            try:
                data, _ = sock.recvfrom(9000)
            except (TimeoutError, OSError):
                continue
            rec = _parse(data)
            for name, ip in rec["A"]:
                addrs[name.lower()] = ip
            for name, host, _port in rec["SRV"]:
                srv[name.lower()] = host.lower()
            for name, pairs in rec["TXT"]:
                txt[name.lower()] = pairs
            for name, target in rec["PTR"]:
                low = name.lower()
                svc = BRIDGE_SERVICE
                if low in (svc.rstrip(".").lower(), svc.lower()):
                    instances[target.lower()] = svc

    found: list[Device] = []
    for inst, svc in instances.items():
        host = srv.get(inst, "")
        ip = addrs.get(host) or addrs.get(inst)
        if not ip:
            continue
        pairs = txt.get(inst, {})
        found.append(
            Device(
                kind="bridge",
                ip=ip,
                name=inst.split("._")[0].replace("\\032", " "),
                id=pairs.get("bridgeid", "") or pairs.get("uniqueid", ""),
                source="mdns",
            )
        )
    return found


# --------------------------------------------------------------------------- #
# N-UPnP (cloud-assisted, bridges only)
# --------------------------------------------------------------------------- #

def nupnp_discover() -> list[Device]:
    try:
        data = request("GET", "https://discovery.meethue.com/", timeout=4.0)
    except Exception:
        return []
    out = []
    if isinstance(data, list):
        for item in data:
            ip = item.get("internalipaddress")
            if ip:
                out.append(
                    Device("bridge", ip, item.get("name", ""), item.get("id", ""), "nupnp")
                )
    return out


# --------------------------------------------------------------------------- #
# Subnet probe
# --------------------------------------------------------------------------- #

def local_subnets() -> list[ipaddress.IPv4Network]:
    nets: list[ipaddress.IPv4Network] = []
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "scope", "global"],
            capture_output=True, text=True, timeout=3,
        ).stdout
        for line in out.splitlines():
            for tok in line.split():
                if "/" in tok and tok[0].isdigit():
                    net = ipaddress.ip_network(tok, strict=False)
                    if isinstance(net, ipaddress.IPv4Network) and net.num_addresses <= 1024:
                        nets.append(net)
    except Exception:
        pass
    if not nets:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            nets.append(ipaddress.ip_network(f"{s.getsockname()[0]}/24", strict=False))
    return nets


def _fingerprint(ip: str) -> Device | None:
    with socket.socket() as s:  # cheap gate: is 443 even open?
        s.settimeout(0.4)
        if s.connect_ex((ip, 443)) != 0:
            return None
    try:  # bridge exposes an unauthenticated config endpoint
        cfg = request("GET", f"https://{ip}/api/config", timeout=3.0)
        if isinstance(cfg, dict) and "bridgeid" in cfg:
            return Device("bridge", ip, cfg.get("name", ""), cfg.get("bridgeid", ""), "scan")
    except Exception:
        pass
    return None


def scan_discover(workers: int = 64) -> list[Device]:
    hosts = [str(h) for net in local_subnets() for h in net.hosts()]
    found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for dev in pool.map(_fingerprint, hosts):
            if dev:
                found.append(dev)
    return found


# --------------------------------------------------------------------------- #

def discover(*, scan: bool = True, timeout: float = 3.0) -> list[Device]:
    """Merged discovery, deduplicated by (kind, ip). Earlier sources win."""
    devices: dict[tuple[str, str], Device] = {}

    def add(items):
        for dev in items:
            devices.setdefault((dev.kind, dev.ip), dev)

    add(mdns_discover(timeout))
    add(nupnp_discover())
    if scan and not devices:
        add(scan_discover())
    return sorted(devices.values(), key=lambda d: d.ip)
