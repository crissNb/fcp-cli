"""Tiny dependency-free PNG painter for solids, arrows, rings, and highlight boxes.

These shapes are written as real image files so they look the same in every
Final Cut Pro install, instead of depending on template parameter keys.
"""

from __future__ import annotations

import math
import struct
import zlib

RGBA = tuple[int, int, int, int]

NAMED_COLORS: dict[str, tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "red": (232, 17, 35),
    "green": (40, 200, 80),
    "blue": (20, 90, 255),
    "yellow": (255, 230, 25),
    "cyan": (30, 170, 255),
    "orange": (255, 140, 20),
    "purple": (150, 60, 230),
    "gray": (128, 128, 128),
}


def parse_color(raw: str) -> tuple[int, int, int]:
    """Accept a colour name, ``#rrggbb``, or FCPXML ``"r g b [a]"`` in 0..1."""
    s = raw.strip().lower()
    if s in NAMED_COLORS:
        return NAMED_COLORS[s]
    if s.startswith("#") and len(s) == 7:
        return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
    parts = s.replace(",", " ").split()
    if len(parts) in (3, 4):
        return tuple(max(0, min(255, round(float(p) * 255))) for p in parts[:3])  # type: ignore[return-value]
    raise ValueError(f"Unknown color {raw!r}. Use a name ({', '.join(NAMED_COLORS)}), '#rrggbb', or 'r g b a' in 0..1.")


def color_attr(raw: str) -> str:
    """Normalize any accepted colour to FCPXML's ``"r g b a"``."""
    parts = raw.replace(",", " ").split()
    if len(parts) == 4:
        return " ".join(parts)
    r, g, b = parse_color(raw)
    return f"{r / 255:.4g} {g / 255:.4g} {b / 255:.4g} 1"


def encode_png(width: int, height: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    head = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def solid(width: int, height: int, color: str) -> bytes:
    r, g, b = parse_color(color)
    row = bytes((r, g, b, 255)) * width
    return encode_png(width, height, [row] * height)


def _paint(width: int, height: int, color: tuple[int, int, int], dist) -> bytes:
    """Anti-aliased fill of a signed-distance function (negative = inside)."""
    r, g, b = color
    rows: list[bytes] = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            a = max(0.0, min(1.0, 0.5 - dist(x + 0.5, y + 0.5)))
            row += bytes((r, g, b, int(a * 255)))
        rows.append(bytes(row))
    return encode_png(width, height, rows)


def _polygon_distance(pts: list[tuple[float, float]]):
    def dist(px: float, py: float) -> float:
        best = float("inf")
        inside = False
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            ex, ey = xj - xi, yj - yi
            wx, wy = px - xi, py - yi
            t = max(0.0, min(1.0, (wx * ex + wy * ey) / (ex * ex + ey * ey)))
            dx, dy = wx - ex * t, wy - ey * t
            best = min(best, dx * dx + dy * dy)
            if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        d = math.sqrt(best)
        return -d if inside else d

    return dist


ARROW_SIZE = (360, 180)


def arrow(color: str = "red") -> bytes:
    """Block arrow pointing right; its tip touches the right edge, vertically centred."""
    w, h = ARROW_SIZE
    mid = h / 2
    pts = [(4, mid - 34), (196, mid - 34), (196, 6), (w - 2, mid), (196, h - 6), (196, mid + 34), (4, mid + 34)]
    return _paint(w, h, parse_color(color), _polygon_distance(pts))


def ring(size: int = 320, thickness: int = 20, color: str = "red") -> bytes:
    c = size / 2
    radius = c - thickness / 2 - 2
    return _paint(size, size, parse_color(color), lambda x, y: abs(math.hypot(x - c, y - c) - radius) - thickness / 2)


def box(width: int, height: int, thickness: int = 8, color: str = "red") -> bytes:
    cx, cy = width / 2, height / 2
    hx, hy = cx - thickness / 2 - 1, cy - thickness / 2 - 1

    def dist(x: float, y: float) -> float:
        qx, qy = abs(x - cx) - hx, abs(y - cy) - hy
        outer = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0)
        return abs(outer) - thickness / 2

    return _paint(width, height, parse_color(color), dist)
