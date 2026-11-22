"""Map a 2D zone grid of the screen onto lights placed around the room.

The screen is treated as if it were laid flat onto the room's floor plan:

    screen x (left -> right)   ->  room x (-1 left  .. +1 right)
    screen y (top  -> bottom)  ->  room y (-1 back  .. +1 front)

So the top-left corner of the picture drives lights at the back-left of the
room, and the bottom edge drives whatever stands closest to the viewer.  Room z
(height) is deliberately ignored: a flat projection has no height axis, and
mixing it in would make two lights at different heights but the same floor
position fight over the same zone.

Pass flip_y=True if the room is set up the other way round, i.e. the top of the
picture should drive the lights nearest the viewer.
"""

from __future__ import annotations

import math

try:
    import numpy as _np
except ImportError:  # optional: the pure-Python path below is equivalent
    _np = None

Rgb = tuple[float, float, float]


def zone_colors(data: bytes, w: int, h: int, cols: int, rows: int) -> list[Rgb]:
    """Mean RGB per zone, row-major. Uses numpy when available."""
    if _np is not None and rows <= h and cols <= w:
        return _zone_colors_np(data, w, h, cols, rows)
    return _zone_colors_py(data, w, h, cols, rows)


def _edges(n: int, parts: int) -> list[int]:
    return [i * n // parts for i in range(parts)]


def _zone_colors_np(data: bytes, w: int, h: int, cols: int, rows: int) -> list[Rgb]:
    arr = _np.frombuffer(data, dtype=_np.uint8).reshape(h, w, 3)
    ry, rx = _edges(h, rows), _edges(w, cols)
    # reduceat sums each slice [edge_i, edge_i+1); only valid while no slice is
    # empty, which the rows<=h / cols<=w guard in zone_colors ensures.
    sums = _np.add.reduceat(
        _np.add.reduceat(arr.astype(_np.float64), ry, axis=0), rx, axis=1
    )
    counts_y = _np.diff(ry + [h]).reshape(rows, 1, 1)
    counts_x = _np.diff(rx + [w]).reshape(1, cols, 1)
    means = sums / (counts_y * counts_x)
    return [tuple(px) for px in means.reshape(rows * cols, 3)]


def _zone_colors_py(
    data: bytes, w: int, h: int, cols: int, rows: int
) -> list[Rgb]:
    """Mean RGB per zone, row-major (index = row * cols + col).

    Zone edges are computed with integer arithmetic so every pixel belongs to
    exactly one zone and no pixel is counted twice, whatever w/h and cols/rows
    are.  Sums run over strided slices to stay in C.
    """
    out: list[Rgb] = []
    for row in range(rows):
        y0 = row * h // rows
        y1 = max(y0 + 1, (row + 1) * h // rows)
        for col in range(cols):
            x0 = col * w // cols
            x1 = max(x0 + 1, (col + 1) * w // cols)
            span = (x1 - x0) * 3
            r = g = b = 0
            for y in range(y0, min(y1, h)):
                start = (y * w + x0) * 3
                chunk = data[start : start + span]
                r += sum(chunk[0::3])
                g += sum(chunk[1::3])
                b += sum(chunk[2::3])
            count = (x1 - x0) * (min(y1, h) - y0)
            if count <= 0:
                out.append((0.0, 0.0, 0.0))
            else:
                out.append((r / count, g / count, b / count))
    return out


def zone_centers(cols: int, rows: int, flip_y: bool = False) -> list[tuple[float, float]]:
    """Room coordinates (x, y) of each zone centre, same order as zone_colors."""
    centers = []
    for row in range(rows):
        y = -1.0 + (2.0 * row + 1.0) / rows
        if flip_y:
            y = -y
        for col in range(cols):
            x = -1.0 + (2.0 * col + 1.0) / cols
            centers.append((x, y))
    return centers


def sample_centers(
    positions: dict[int, tuple[float, float]], spread: float = 1.0
) -> dict[int, tuple[float, float]]:
    """Where each channel actually reads the picture.

    A lamp's room position decides which part of the screen it samples, but the
    two need not be identical: `spread` scales the positions outwards (>1) or
    inwards (<1) before they are matched against the zone grid, which is how
    far apart the sampled points sit on screen. Results are clamped to the
    [-1, 1] box the zone centres live in, so a large spread parks a lamp on the
    outermost zone rather than off the grid.
    """
    out = {}
    for channel, (x, y) in positions.items():
        out[channel] = (
            max(-1.0, min(1.0, x * spread)),
            max(-1.0, min(1.0, y * spread)),
        )
    return out


def channel_weights(
    positions: dict[int, tuple[float, float]],
    cols: int,
    rows: int,
    blend: float = 1.0,
    mode: str = "weighted",
    flip_y: bool = False,
    spread: float = 1.0,
) -> dict[int, list[float]]:
    """How much each zone contributes to each channel.

    "weighted" gives every channel a normalised Gaussian window over the zone
    grid, so a light reads mostly the picture area above it and blends
    neighbours in -- that is far steadier than a hard assignment, which makes a
    light flip between two zones whenever the picture shifts slightly.

    `blend` is the width of that window **in zone widths**, measured per axis.
    It used to be an absolute distance, which quietly changed meaning whenever
    the grid changed: 0.5 spanned two zones across an 8-column grid but only
    one across a 4-column grid. Worse, at two zones wide a lamp sitting over a
    black half still drew 11% of its colour from a red half elsewhere, so it
    glowed red while its marker sat on black.

    "nearest" assigns each channel exactly one zone; useful when lights sit far
    apart and should stay strictly independent.
    """
    if mode not in ("weighted", "nearest"):
        raise ValueError(f"unknown mapping mode {mode!r}")
    if blend <= 0:
        raise ValueError("blend must be > 0")

    centers = zone_centers(cols, rows, flip_y)
    zone_w, zone_h = 2.0 / cols, 2.0 / rows
    out: dict[int, list[float]] = {}
    for channel, (lx, ly) in sample_centers(positions, spread).items():
        # Distances in zone widths, so the window keeps its meaning when the
        # grid is re-split, and so a 1x8 grid is not dominated by the depth axis.
        dists = [
            math.hypot((lx - cx) / zone_w, (ly - cy) / zone_h)
            for cx, cy in centers
        ]
        if mode == "nearest":
            best = min(range(len(dists)), key=dists.__getitem__)
            weights = [0.0] * len(centers)
            weights[best] = 1.0
        else:
            raw = [math.exp(-(d * d) / (2.0 * blend * blend)) for d in dists]
            total = sum(raw)
            if total <= 0.0:  # light absurdly far away: fall back to nearest
                best = min(range(len(dists)), key=dists.__getitem__)
                raw = [0.0] * len(centers)
                raw[best] = 1.0
                total = 1.0
            weights = [v / total for v in raw]
        out[channel] = weights
    return out


def mapping_warnings(
    positions: dict[int, tuple[float, float]],
    cols: int,
    rows: int,
    blend: float = 1.0,
    spread_floor: float = 0.2,
) -> list[str]:
    """Flag zone grids that sample the screen unevenly for this light placement.

    Splitting an axis the lights do not actually spread along does not add
    resolution -- it biases. Lights all sitting at y=-0.6 with rows=4 are much
    closer to the back row (distance 0.15) than to the front one (1.35), so the
    front row contributes far less and the bottom of the picture effectively
    disappears. One row along that axis weights every zone equally.
    """
    if not positions:
        return []
    out = []
    xs = [p[0] for p in positions.values()]
    ys = [p[1] for p in positions.values()]
    for axis, values, count, hint in (
        ("depth (y)", ys, rows, "rows"),
        ("width (x)", xs, cols, "cols"),
    ):
        if count > 1 and max(values) - min(values) < spread_floor:
            far = 2.0 * (count - 1) / count  # centre-to-centre span of the grid
            out.append(
                f"all lights share nearly the same {axis} "
                f"(spread {max(values) - min(values):.2f}); {hint}={count} samples "
                f"unevenly across a span of {far:.2f} -- consider {hint}=1"
            )
    return out


def mix(zones: list[Rgb], weights: list[float]) -> Rgb:
    """Weighted mean of zone colours. Weights are expected to sum to 1."""
    r = g = b = 0.0
    for (zr, zg, zb), weight in zip(zones, weights):
        if weight:
            r += zr * weight
            g += zg * weight
            b += zb * weight
    return r, g, b


def weight_profile(weights: list[float], shades: str = " ░▒▓█") -> str:
    """One character per zone, shaded by how much that zone contributes.

    The marker alone implies a point sample. This shows the window, which is
    what actually decides a lamp's colour.
    """
    top = max(weights) if weights else 0.0
    if top <= 0:
        return shades[0] * len(weights)
    out = []
    for weight in weights:
        level = int(round(weight / top * (len(shades) - 1)))
        out.append(shades[max(0, min(len(shades) - 1, level))])
    return "".join(out)


def ascii_map(
    positions: dict[int, tuple[float, float]],
    weights: dict[int, list[float]],
    cols: int,
    rows: int,
    names: dict[int, str] | None = None,
) -> str:
    """Grid showing which channel dominates each zone, for eyeballing a setup."""
    names = names or {}
    # Prefer the light's initial, but names like "Hue color lamp 1" and
    # "Hue color lamp 2" collide -- fall back to spare letters so every channel
    # stays distinguishable on the map.
    labels: dict[int, str] = {}
    used: set[str] = set()
    spare = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    for ch in sorted(positions):
        want = (names.get(ch, "") or str(ch))[:1].upper()
        if want in used:
            want = next((s for s in spare if s not in used), "?")
        used.add(want)
        labels[ch] = want
    lines = [f"screen, {cols}x{rows} zones  (top row = back of room)"]
    for row in range(rows):
        cells = []
        for col in range(cols):
            idx = row * cols + col
            best_ch, best_w = None, 0.0
            for ch, w in weights.items():
                if w[idx] > best_w:
                    best_ch, best_w = ch, w[idx]
            cells.append(f" {labels.get(best_ch, '·')} " if best_ch is not None else " · ")
        lines.append("|" + "|".join(cells) + "|")
    legend = ", ".join(
        f"{labels[ch]} = ch{ch} {names.get(ch, '')} samples x={positions[ch][0]:+.2f},"
        f" y={positions[ch][1]:+.2f}".rstrip()
        for ch in sorted(positions)
    )
    lines.append(legend)
    return "\n".join(lines)
