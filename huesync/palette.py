"""Map stream colours onto terminal colours.

The UI paints the colours it is actually sending to the lamps, so 16-bit RGB
has to land on something a terminal can show. With 256 colours available that
is the 6x6x6 cube plus the 24-step grey ramp; with only 8 it degrades to the
nearest basic colour.
"""

from __future__ import annotations

# xterm cube levels: index 0 is 0, then 95 and +40 per step.
_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)
_GREY_START, _GREY_COUNT = 232, 24
BASIC = {  # 8-colour fallback, (r, g, b) thresholds resolved by nearest
    0: (0, 0, 0), 1: (205, 0, 0), 2: (0, 205, 0), 3: (205, 205, 0),
    4: (0, 0, 238), 5: (205, 0, 205), 6: (0, 205, 205), 7: (229, 229, 229),
}


def to8(r16: int, g16: int, b16: int) -> int:
    """Nearest of the 8 basic colours."""
    r, g, b = (max(0, min(65535, c)) * 255 // 65535 for c in (r16, g16, b16))
    return min(
        BASIC,
        key=lambda i: sum((a - c) ** 2 for a, c in zip(BASIC[i], (r, g, b))),
    )


def _cube_index(value: int) -> int:
    return min(
        range(6), key=lambda i: abs(_CUBE_LEVELS[i] - value)
    )


def to256(r16: int, g16: int, b16: int) -> int:
    """Nearest xterm-256 index, preferring the grey ramp for neutral colours."""
    r, g, b = (max(0, min(65535, c)) * 255 // 65535 for c in (r16, g16, b16))

    cube = 16 + 36 * _cube_index(r) + 6 * _cube_index(g) + _cube_index(b)
    cube_err = sum(
        (_CUBE_LEVELS[_cube_index(c)] - c) ** 2 for c in (r, g, b)
    )

    # The grey ramp is much finer than the cube's three neutral steps, so a
    # near-grey colour looks far better there -- which matters because desktop
    # content averages out close to grey most of the time.
    if max(r, g, b) - min(r, g, b) <= 16:
        level = (r + g + b) // 3
        step = min(_GREY_COUNT - 1, max(0, round((level - 8) / 10)))
        grey_value = 8 + 10 * step
        grey_err = sum((grey_value - c) ** 2 for c in (r, g, b))
        if grey_err <= cube_err:
            return _GREY_START + step
    return cube


def swatch(r16: int, g16: int, b16: int, colors: int) -> int:
    """Terminal colour index for a stream colour, given COLORS."""
    return to256(r16, g16, b16) if colors >= 256 else to8(r16, g16, b16)


def luminance(r16: int, g16: int, b16: int) -> float:
    """Rec.709 luma, 0..1 -- used to decide readable text over a swatch."""
    r, g, b = (max(0, min(65535, c)) / 65535 for c in (r16, g16, b16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
