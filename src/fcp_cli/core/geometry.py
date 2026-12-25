"""Unit conversion between the CLI's units and FCPXML's.

The CLI speaks **canvas pixels** measured from the centre of the frame (+x right,
+y up), and **percent of the clip's own width/height** for crops. FCPXML stores
both as a percentage of the frame *height* on every axis, so ``position="10 10"``
on a 1080-line frame means 108 px right and 108 px up. Every read or write of
those attributes goes through this module.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.timecode import RationalTime

Pair = tuple[float, float]
Rect = tuple[float, float, float, float]


def num(v: float) -> str:
    """Compact decimal without exponent notation or negative zero."""
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def px_to_pct(doc: FCPDocument, xy: Pair) -> Pair:
    h = doc.canvas_size[1]
    return (xy[0] / h * 100.0, xy[1] / h * 100.0)


def pct_to_px(doc: FCPDocument, xy: Pair) -> Pair:
    h = doc.canvas_size[1]
    return (xy[0] * h / 100.0, xy[1] * h / 100.0)


def position_attr(doc: FCPDocument, xy_px: Pair) -> str:
    x, y = px_to_pct(doc, xy_px)
    return f"{num(x)} {num(y)}"


def parse_pair(raw: str | None, default: Pair) -> Pair:
    if not raw:
        return default
    parts = raw.replace(",", " ").split()
    if len(parts) == 1:
        v = float(parts[0])
        return (v, v)
    return (float(parts[0]), float(parts[1]))


def source_size(doc: FCPDocument, el: ET.Element) -> tuple[int, int]:
    """Pixel size of the media behind ``el``; the canvas size when unknown."""
    ref = el.attrib.get("ref")
    asset = doc.get_asset(ref) if ref else None
    fmt_id = asset.attrib.get("format") if asset is not None else None
    if fmt_id:
        for fmt in doc.resources.findall("format"):
            if fmt.attrib.get("id") == fmt_id and fmt.attrib.get("width") and fmt.attrib.get("height"):
                return int(fmt.attrib["width"]), int(fmt.attrib["height"])
    return doc.canvas_size


def rect_attrs(doc: FCPDocument, el: ET.Element, rect: Rect) -> dict[str, str]:
    """Convert ``(left, top, right, bottom)`` percent-of-own-side insets to FCPXML."""
    w, h = source_size(doc, el)
    k = w / h
    left, top, right, bottom = rect
    return {"left": num(left * k), "top": num(top), "right": num(right * k), "bottom": num(bottom)}


def check_region(region: Rect) -> Rect:
    left, top, right, bottom = (float(v) for v in region) if len(region) == 4 else (0.0,) * 4
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise FcpCliError(
            f"region must be left,top,right,bottom from 0 to 1 with left < right and top < bottom, got {region}",
            code="bad_region",
            hint="0.15,0.13,0.68,0.67 shows the middle of a recorded editor window",
        )
    return left, top, right, bottom


def frame_region(doc: FCPDocument, el: ET.Element, region: Rect) -> dict[str, str]:
    """``crop-rect`` attributes that make a region (shares from the top left) fill the frame.

    Final Cut Pro's crop keeps the frame's shape, so a region of another shape is
    narrowed around its middle first.
    """
    left, top, right, bottom = check_region(region)
    w, h = source_size(doc, el)
    cw, ch = doc.canvas_size
    wide, tall = (right - left) * w, (bottom - top) * h
    if wide / tall > cw / ch:
        cut = (wide - tall * cw / ch) / 2 / w
        left, right = left + cut, right - cut
    else:
        cut = (tall - wide * ch / cw) / 2 / h
        top, bottom = top + cut, bottom - cut
    return rect_attrs(doc, el, (left * 100, top * 100, (1 - right) * 100, (1 - bottom) * 100))


# ----------------------------------------------------------------------
# Keyframe curves
# ----------------------------------------------------------------------
Curve = list[tuple[RationalTime, tuple[float, ...]]]


def read_curve(parent: ET.Element, name: str) -> Curve:
    """Read ``<param name><keyframeAnimation>`` as ``[(time, values)]``."""
    for p in parent.findall("param"):
        if p.attrib.get("name") == name:
            out: Curve = []
            for kf in p.findall("./keyframeAnimation/keyframe"):
                raw = kf.attrib.get("value", "0").replace("dB", "")
                out.append((RationalTime.parse(kf.attrib.get("time", "0s")), tuple(float(x) for x in raw.split())))
            return sorted(out, key=lambda k: k[0].value)
    return []


def sample_curve(curve: Curve, t: RationalTime, default: tuple[float, ...]) -> tuple[float, ...]:
    """Linear value of ``curve`` at ``t`` (held flat outside its ends)."""
    if not curve:
        return default
    if t.value <= curve[0][0].value:
        return curve[0][1]
    for (t0, v0), (t1, v1) in zip(curve, curve[1:]):
        if t0.value <= t.value <= t1.value:
            span = t1.value - t0.value
            f = float((t.value - t0.value) / span) if span else 1.0
            return tuple(a + (b - a) * f for a, b in zip(v0, v1))
    return curve[-1][1]


def write_curve(
    parent: ET.Element,
    name: str,
    points: list[tuple[RationalTime, tuple[float, ...], str]],
    *,
    curve: str = "smooth",
    suffix: str = "",
) -> None:
    """Replace the keyframes of ``name``; ``points`` are ``(time, values, interp)``."""
    for p in list(parent.findall("param")):
        if p.attrib.get("name") == name:
            parent.remove(p)
    par = ET.SubElement(parent, "param", {"name": name})
    ka = ET.SubElement(par, "keyframeAnimation")
    seen: set = set()
    for t, vals, interp in sorted(points, key=lambda k: k[0].value):
        if t.value in seen:
            continue
        seen.add(t.value)
        ET.SubElement(
            ka,
            "keyframe",
            {"time": t.to_fcpxml(), "value": " ".join(num(v) for v in vals) + suffix, "interp": interp, "curve": curve},
        )


def merge_window(
    existing: Curve,
    new: list[tuple[RationalTime, tuple[float, ...], str]],
) -> list[tuple[RationalTime, tuple[float, ...], str]]:
    """Insert ``new`` into ``existing``, replacing only the time span ``new`` covers."""
    if not new:
        return [(t, v, "linear") for t, v in existing]
    lo = min(p[0].value for p in new)
    hi = max(p[0].value for p in new)
    kept = [(t, v, "linear") for t, v in existing if t.value < lo or t.value > hi]
    return sorted(kept + new, key=lambda k: k[0].value)


# Average advance of a capital and of a small letter, as shares of the font size.
_LETTERS = {
    "Arial Black": (0.76, 0.60), "Impact": (0.50, 0.46), "Helvetica": (0.67, 0.50), "Helvetica Neue": (0.68, 0.52),
    "Sniglet": (0.56, 0.48), "Georgia": (0.75, 0.56), "Menlo": (0.60, 0.60),
}


def text_width(text: str, font: str, size: float) -> float:
    """Rough width of one line, as a share of the frame height."""
    big, small = _LETTERS.get(font, (0.68, 0.54))
    return sum(0.3 if c in " .,'!:;|ilI" else small if c.islower() else big for c in text) * size / 1080
