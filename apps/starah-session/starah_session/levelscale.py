"""The level slider's geometry, colours and motion, without GTK (unit-tested).

Positions are in level units: 0.0 (Observe, at the bottom) to 4.0 (Delegate, at the
top); a knob between two stops has a fractional position.
"""

from __future__ import annotations

import math

TOP_LEVEL = 4

# From the coolest (the least an agent may do) to the warmest (the most).
COLOURS = [
    (0x35, 0x84, 0xE4),  # 0 · Observe: blue
    (0x2E, 0xC2, 0x7E),  # 1 · Propose: teal-green
    (0xF6, 0xD3, 0x2D),  # 2 · Routine: yellow
    (0xFF, 0x78, 0x00),  # 3 · Administer: orange
    (0xE0, 0x1B, 0x24),  # 4 · Delegate: red
]


def clamp(p: float) -> float:
    return max(0.0, min(float(TOP_LEVEL), p))


def y_of(p: float, pad: float, height: float) -> float:
    """Where position `p` is drawn, in a widget `height` tall with `pad` above and below."""
    step = (height - 2 * pad) / TOP_LEVEL
    return pad + (TOP_LEVEL - p) * step


def position_at(y: float, pad: float, height: float) -> float:
    """The position under the pointer at `y`, clamped to the track."""
    step = (height - 2 * pad) / TOP_LEVEL
    return clamp(TOP_LEVEL - (y - pad) / step)


def nearest(p: float) -> int:
    """The level a knob at `p` settles on."""
    return int(math.floor(clamp(p) + 0.5))


def colour_at(p: float) -> tuple[float, float, float]:
    """The scale's colour at `p` (0–1 RGB), blended between the two stops around it."""
    p = clamp(p)
    i = min(int(p), TOP_LEVEL - 1)
    t = p - i
    a, b = COLOURS[i], COLOURS[i + 1]
    return tuple((a[k] + (b[k] - a[k]) * t) / 255 for k in range(3))


# A spring that overshoots a little and settles in about a quarter of a second.
STIFFNESS = 420.0
DAMPING = 2 * 0.55 * math.sqrt(STIFFNESS)  # under-damped: a small bounce


def spring_step(x: float, v: float, target: float, dt: float,
                stiffness: float = STIFFNESS, damping: float = DAMPING) -> tuple[float, float]:
    """Moves (`x`, velocity `v`) toward `target` over `dt` seconds."""
    # Small steps keep it stable whatever the frame rate (or a stalled frame).
    dt = min(dt, 0.1)
    n = max(1, math.ceil(dt / (1 / 240)))
    h = dt / n
    for _ in range(n):
        a = -stiffness * (x - target) - damping * v
        v += a * h
        x += v * h
    return x, v


def settled(x: float, v: float, target: float, eps: float = 0.002) -> bool:
    return abs(x - target) < eps and abs(v) < eps * 10


def ease_out(t: float) -> float:
    """0→1, fast at first and gently at the end."""
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3
