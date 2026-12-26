"""Screen movement effects, transform keyframes, Ken Burns, PiP, shake, whip-pan, pop-in, and drift.

Every function takes canvas pixels and converts on write (see ``core.geometry``).
Animations merge with whatever is already on the clip, so pop-in, punch, shake,
and drift can be stacked on one clip in any order.
"""

from __future__ import annotations

import math
import random
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.catalog.registry import get_registry
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.geometry import (
    merge_window,
    frame_region,
    num,
    parse_pair,
    position_attr,
    px_to_pct,
    read_curve,
    rect_attrs,
    sample_curve,
    write_curve,
)
from fcp_cli.core.selectors import resolve_one
from fcp_cli.core.timecode import RationalTime, TimeLike

LAYOUTS = (
    "top-right", "top-left", "bottom-right", "bottom-left",
    "left-half", "right-half", "top-half", "bottom-half", "center-card",
)


def _ensure_transform(el: ET.Element) -> ET.Element:
    tr = el.find("adjust-transform")
    if tr is None:
        tr = ET.SubElement(el, "adjust-transform")
    return tr


def _ensure_blend(el: ET.Element) -> ET.Element:
    bl = el.find("adjust-blend")
    if bl is None:
        bl = ET.SubElement(el, "adjust-blend")
    return bl


def _static_scale(tr: ET.Element) -> float:
    return parse_pair(tr.attrib.get("scale"), (1.0, 1.0))[0]


def _static_pos(tr: ET.Element) -> tuple[float, float]:
    """Stored position, in FCPXML percent-of-height units."""
    return parse_pair(tr.attrib.get("position"), (0.0, 0.0))


def _scale_at(tr: ET.Element, t: RationalTime) -> float:
    return sample_curve(read_curve(tr, "scale"), t, (_static_scale(tr),))[0]


def _add_window(
    tr: ET.Element,
    name: str,
    points: list[tuple[RationalTime, tuple[float, ...], str]],
) -> None:
    """Write keyframes over their own time span and leave the rest of the curve alone."""
    write_curve(tr, name, merge_window(read_curve(tr, name), points))


def _steps(t0: RationalTime, offsets: list[float], fd: RationalTime) -> list[RationalTime]:
    """``t0`` plus each offset in seconds, on frame boundaries and strictly increasing."""
    out: list[RationalTime] = []
    for off in offsets:
        t = (t0 + RationalTime.from_seconds(off)).snap_to_frame(fd)
        if out and t.value <= out[-1].value:
            t = out[-1] + fd
        out.append(t)
    return out


def set_transform(
    doc: FCPDocument,
    selector: str,
    *,
    position: tuple[float, float] | None = None,
    scale: float | tuple[float, float] | None = None,
    rotation: float | None = None,
    anchor: tuple[float, float] | None = None,
    opacity: float | None = None,
    blend_mode: str | None = None,
    conform: str | None = None,
    crop_mode: str | None = None,
    crop_rect: tuple[float, float, float, float] | None = None,
    region: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Set static look values. ``position``/``anchor`` are canvas pixels from the centre
    (+x right, +y up); ``crop_rect`` is left,top,right,bottom in percent of the clip's own size.
    ``region`` shows only that part of the picture, enlarged to the frame, in place of any earlier crop.
    """
    if region is not None and (crop_mode is not None or crop_rect is not None):
        raise FcpCliError("region already crops the picture", hint="Use either region or crop_mode and crop_rect")
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    el = clip.element
    if position is not None or scale is not None or rotation is not None or anchor is not None:
        tr = _ensure_transform(el)
        if position is not None:
            tr.attrib["position"] = position_attr(doc, position)
        if scale is not None:
            if isinstance(scale, tuple):
                tr.attrib["scale"] = f"{scale[0]:g} {scale[1]:g}"
            else:
                tr.attrib["scale"] = f"{scale:g} {scale:g}"
        if rotation is not None:
            tr.attrib["rotation"] = f"{rotation:g}"
        if anchor is not None:
            tr.attrib["anchor"] = position_attr(doc, anchor)

    if opacity is not None or blend_mode is not None:
        bl = _ensure_blend(el)
        if opacity is not None:
            bl.attrib["amount"] = f"{opacity:g}"
        if blend_mode is not None:
            bl.attrib["mode"] = blend_mode

    if conform is not None:
        cf = el.find("adjust-conform")
        if cf is None:
            cf = ET.SubElement(el, "adjust-conform")
        cf.attrib["type"] = conform

    if region is not None or crop_mode is not None or crop_rect is not None:
        old = el.find("adjust-crop")
        if old is not None:
            el.remove(old)
    if region is not None:
        ac = ET.SubElement(el, "adjust-crop", {"mode": "crop", "enabled": "1"})
        ET.SubElement(ac, "crop-rect", frame_region(doc, el, region))
    elif crop_mode is not None or crop_rect is not None:
        mode = crop_mode or "trim"
        ac = ET.SubElement(el, "adjust-crop", {"mode": mode, "enabled": "1"})
        if crop_rect is not None:
            tag = "crop-rect" if mode == "crop" else "trim-rect"
            ET.SubElement(ac, tag, rect_attrs(doc, el, crop_rect))

    return {"id": clip.clip_id, "name": clip.name, "updated": True}


def add_keyframes(
    doc: FCPDocument,
    selector: str,
    target_attr: str,
    points: list[tuple[TimeLike, Any]],
    *,
    interp: str = "linear",
    curve: str = "smooth",
    replace: bool = True,
) -> dict[str, Any]:
    """Add keyframes to ``position``, ``scale``, ``rotation``, ``anchor``, or ``opacity``.

    Positions and anchors are ``"x y"`` canvas pixels from the centre (+y up). Input timestamps are clip-relative (``0s`` = visible clip start); this function
    automatically offsets them by ``clip.start`` for FCPXML's local clip timeline.
    """
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    attr = target_attr.strip().lower()
    if attr == "opacity":
        parent = _ensure_blend(clip.element)
        param_name = "amount"
    elif attr in ("position", "scale", "rotation", "anchor"):
        parent = _ensure_transform(clip.element)
        param_name = attr
    else:
        raise ValueError(f"Unsupported keyframe target {target_attr!r}; use position, scale, rotation, anchor, or opacity")

    pts: list[tuple[RationalTime, tuple[float, ...], str]] = []
    for raw_t, raw_val in points:
        val = " ".join(str(v) for v in raw_val) if isinstance(raw_val, (list, tuple)) else raw_val
        local_t = (clip.start + RationalTime.parse(raw_t, frame_duration=fd)).snap_to_frame(fd)
        if attr in ("position", "anchor"):
            vals: tuple[float, ...] = px_to_pct(doc, parse_pair(str(val), (0.0, 0.0)))
        elif attr == "scale":
            vals = parse_pair(str(val), (1.0, 1.0))
        else:
            vals = (float(val),)
        pts.append((local_t, vals, interp))

    if not replace:
        pts = merge_window(read_curve(parent, param_name), pts)
    write_curve(parent, param_name, pts, curve=curve)
    return {"id": clip.clip_id, "name": clip.name, "param": param_name, "keyframes": len(pts)}


def apply_zoom(
    doc: FCPDocument,
    selector: str,
    *,
    start_scale: float = 1.0,
    end_scale: float = 1.18,
    start_pos: tuple[float, float] | None = None,
    end_pos: tuple[float, float] | None = None,
    interp: str = "ease",
) -> dict[str, Any]:
    """Slow continuous zoom across the whole clip."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    if clip.duration.value <= 0:
        raise ValueError(f"Clip '{clip.name}' has zero duration")
    tr = _ensure_transform(clip.element)
    t0 = clip.start
    t1 = (clip.start + clip.duration).snap_to_frame(fd)
    write_curve(tr, "scale", [(t0, (start_scale, start_scale), interp), (t1, (end_scale, end_scale), interp)])
    if start_pos is not None or end_pos is not None:
        p0 = px_to_pct(doc, start_pos or (0.0, 0.0))
        p1 = px_to_pct(doc, end_pos) if end_pos is not None else p0
        write_curve(tr, "position", [(t0, p0, interp), (t1, p1, interp)])
    return {"id": clip.clip_id, "name": clip.name, "zoom": [start_scale, end_scale]}


def apply_zoom_punch(
    doc: FCPDocument,
    selector: str,
    *,
    at_rel: TimeLike = "0s",
    base_scale: float | None = None,
    peak_scale: float = 1.24,
    settle_scale: float = 1.12,
    punch_dur: float = 0.22,
    overshoot: bool = True,
    hold: float | None = None,
) -> dict[str, Any]:
    """Snappy impact zoom with an optional overshoot bounce.

    Call it several times on one clip to punch on several words: each call only
    replaces the moment it covers. ``hold`` returns to the starting size after
    that many seconds; without it the clip stays at ``settle_scale``.
    """
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    tr = _ensure_transform(clip.element)
    t_at = clip.start + RationalTime.parse(at_rel, frame_duration=fd).snap_to_frame(fd)
    base = base_scale if base_scale is not None else _scale_at(tr, t_at)
    # Relative to the clip's own size, so a small framed clip is not blown up to full screen.
    own = parse_pair(tr.attrib.get("scale"), (1.0, 1.0))[0]
    peak_scale, settle_scale = peak_scale * own, settle_scale * own
    d = max(0.08, punch_dur)
    if overshoot:
        times, values = _steps(t_at, [0.0, d * 0.45, d], fd), [base, peak_scale, settle_scale]
    else:
        times, values = _steps(t_at, [0.0, d], fd), [base, settle_scale]
    if hold is not None:
        times += _steps(times[-1], [max(hold, fd.to_seconds()), hold + d * 0.6], fd)
        values += [settle_scale, base]
    _add_window(tr, "scale", [(t, (v, v), "ease") for t, v in zip(times, values)])
    return {
        "id": clip.clip_id,
        "name": clip.name,
        "at": str(at_rel),
        "peak_scale": peak_scale,
        "settle_scale": settle_scale,
    }


def _focus_position(doc: FCPDocument, focus: tuple[float, float], scale: float) -> tuple[float, float]:
    """Percent position that centres ``focus`` (0..1 from the top left) at ``scale``.

    Clamped so a full-frame clip never shows its own edge.
    """
    w, h = doc.canvas_size
    fx, fy = (max(0.0, min(1.0, v)) for v in focus)
    limit_x, limit_y = max(0.0, (scale - 1.0) * w / 2), max(0.0, (scale - 1.0) * h / 2)
    x = max(-limit_x, min(limit_x, (0.5 - fx) * w * scale))
    y = max(-limit_y, min(limit_y, (fy - 0.5) * h * scale))
    return px_to_pct(doc, (x, y))


def apply_zoom_to(
    doc: FCPDocument,
    selector: str,
    *,
    focus: tuple[float, float] = (0.5, 0.5),
    scale: float = 2.5,
    at_rel: TimeLike = "0s",
    zoom_dur: float = 0.35,
    hold: float | None = None,
    out_dur: float = 0.3,
) -> dict[str, Any]:
    """Push in on one spot of the frame, such as a line of code or a button.

    ``focus`` is the point to look at, 0..1 from the top left. ``hold`` zooms back
    out after that many seconds; without it the clip stays zoomed in.
    """
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    tr = _ensure_transform(clip.element)
    t0 = clip.start + RationalTime.parse(at_rel, frame_duration=fd).snap_to_frame(fd)
    base_sc = _scale_at(tr, t0)
    base_pos = sample_curve(read_curve(tr, "position"), t0, _static_pos(tr))
    target = _focus_position(doc, focus, scale)
    times = _steps(t0, [0.0, zoom_dur], fd)
    scales, spots = [base_sc, scale], [base_pos, target]
    if hold is not None:
        times += _steps(times[-1], [max(hold, fd.to_seconds()), hold + out_dur], fd)
        scales += [scale, base_sc]
        spots += [target, base_pos]
    _add_window(tr, "scale", [(t, (v, v), "ease") for t, v in zip(times, scales)])
    _add_window(tr, "position", [(t, v, "ease") for t, v in zip(times, spots)])
    return {"id": clip.clip_id, "name": clip.name, "focus": list(focus), "scale": scale, "returns": hold is not None}


def apply_smash_zoom(
    doc: FCPDocument,
    selector: str,
    *,
    at_rel: TimeLike = "0s",
    focus: tuple[float, float] = (0.5, 0.4),
    steps: list[float] | None = None,
    step_dur: float = 0.45,
) -> dict[str, Any]:
    """Comedic stepped zoom: hard jumps closer and closer to a face or detail."""
    levels = [float(x) for x in (steps or [1.35, 1.85, 2.7])]
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    tr = _ensure_transform(clip.element)
    t = clip.start + RationalTime.parse(at_rel, frame_duration=fd).snap_to_frame(fd)
    sc_pts: list[tuple[RationalTime, tuple[float, ...], str]] = []
    pos_pts: list[tuple[RationalTime, tuple[float, ...], str]] = []
    cur_sc, cur_pos = _scale_at(tr, t), sample_curve(read_curve(tr, "position"), t, _static_pos(tr))
    hits: list[float] = []
    for level in levels:
        jump = (t + fd).snap_to_frame(fd)
        pos = _focus_position(doc, focus, level)
        sc_pts += [(t, (cur_sc, cur_sc), "linear"), (jump, (level, level), "linear")]
        pos_pts += [(t, cur_pos, "linear"), (jump, pos, "linear")]
        hits.append(round((t - clip.start + clip.timeline_offset).to_seconds(), 3))
        cur_sc, cur_pos = level, pos
        t = (t + RationalTime.from_seconds(max(step_dur, fd.to_seconds() * 2))).snap_to_frame(fd)
    _add_window(tr, "scale", sc_pts)
    _add_window(tr, "position", pos_pts)
    return {"id": clip.clip_id, "name": clip.name, "levels": levels, "hit_times": hits}


def apply_ken_burns(
    doc: FCPDocument,
    selector: str,
    *,
    start_rect: tuple[float, float, float, float] | None = None,
    end_rect: tuple[float, float, float, float] | None = None,
    focal_x: float = 0.5,
    focal_y: float = 0.5,
    zoom_factor: float = 1.25,
    direction: str = "in",
) -> dict[str, Any]:
    """Apply native FCPXML Ken Burns pan/zoom via ``<adjust-crop mode="pan">``."""
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    el = clip.element
    old = el.find("adjust-crop")
    if old is not None:
        el.remove(old)

    def _rect_for(zoom: float) -> tuple[float, float, float, float]:
        inset = max(0.0, (1.0 - 1.0 / max(1.0, zoom)) * 50.0)
        left = inset * 2.0 * max(0.0, min(1.0, focal_x))
        right = inset * 2.0 - left
        top = inset * 2.0 * max(0.0, min(1.0, focal_y))
        bottom = inset * 2.0 - top
        return (round(left, 2), round(top, 2), round(right, 2), round(bottom, 2))

    if start_rect is None or end_rect is None:
        wide = (0.0, 0.0, 0.0, 0.0)
        tight = _rect_for(zoom_factor)
        if direction == "out":
            r0, r1 = tight, wide
        else:
            r0, r1 = wide, tight
    else:
        r0, r1 = start_rect, end_rect

    ac = ET.SubElement(el, "adjust-crop", {"mode": "pan", "enabled": "1"})
    ET.SubElement(ac, "pan-rect", rect_attrs(doc, el, r0))
    ET.SubElement(ac, "pan-rect", rect_attrs(doc, el, r1))
    return {"id": clip.clip_id, "name": clip.name, "mode": "pan", "start_rect": r0, "end_rect": r1}


SHAKE_PRESETS: dict[str, dict[str, float | bool]] = {
    "subtle": {"amp_px": 8.0, "rot_deg": 0.4, "freq": 6.0, "decay": False, "overscale": 1.03},
    "handheld": {"amp_px": 16.0, "rot_deg": 0.9, "freq": 5.0, "decay": False, "overscale": 1.06},
    "impact": {"amp_px": 34.0, "rot_deg": 2.2, "freq": 22.0, "decay": True, "overscale": 1.08},
    "earthquake": {"amp_px": 48.0, "rot_deg": 3.5, "freq": 24.0, "decay": True, "overscale": 1.12},
    "rage": {"amp_px": 62.0, "rot_deg": 4.8, "freq": 28.0, "decay": False, "overscale": 1.15},
}


def apply_shake(
    doc: FCPDocument,
    selector: str,
    *,
    style: str = "impact",
    intensity: float = 1.0,
    at_rel: TimeLike = "0s",
    duration: float | None = 0.45,
    frequency: float | None = None,
    decay: bool | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate deterministic camera-shake keyframes (position + rotation + overscale)."""
    preset = SHAKE_PRESETS.get(style.lower())
    if preset is None:
        raise FcpCliError(f"Unknown shake style {style!r}", hint=f"Use one of: {', '.join(SHAKE_PRESETS)}")
    amp = float(preset["amp_px"]) * intensity
    rot_amp = float(preset["rot_deg"]) * intensity
    freq = frequency if frequency is not None else float(preset["freq"])
    do_decay = decay if decay is not None else bool(preset["decay"])
    overscale = max(1.0, 1.0 + (float(preset["overscale"]) - 1.0) * min(intensity, 2.0))

    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    t0 = clip.start + RationalTime.parse(at_rel, frame_duration=fd).snap_to_frame(fd)
    eff_dur = clip.duration.to_seconds() if duration is None else min(duration, clip.duration.to_seconds())
    step = max(fd.to_seconds(), 1.0 / max(8.0, min(freq * 1.5, 30.0)))

    rng = random.Random(seed)
    tr = _ensure_transform(clip.element)
    # Grow full-frame clips slightly so the shake never uncovers an edge. Smaller
    # overlays keep their size: their edges are meant to be visible.
    scale_curve = read_curve(tr, "scale")
    if scale_curve:
        low = min(v[0] for _, v in scale_curve)
        if 0.98 <= low < overscale:
            k = overscale / low
            write_curve(tr, "scale", [(t, tuple(x * k for x in v), "ease") for t, v in scale_curve])
    elif 0.98 <= _static_scale(tr) < overscale:
        tr.attrib["scale"] = f"{num(overscale)} {num(overscale)}"

    base_pos = read_curve(tr, "position")
    base_rot = read_curve(tr, "rotation")
    static_pos = _static_pos(tr)
    static_rot = (float(tr.attrib.get("rotation", "0")),)
    unit = 100.0 / doc.canvas_size[1]
    pos_pts: list[tuple[RationalTime, tuple[float, ...], str]] = []
    rot_pts: list[tuple[RationalTime, tuple[float, ...], str]] = []

    n_steps = max(3, int(round(eff_dur / step)))
    for i in range(n_steps + 1):
        frac = i / n_steps
        env = math.exp(-3.2 * frac) if do_decay else 1.0
        if i == 0 or i == n_steps:
            dx = dy = dr = 0.0
        else:
            dx = (math.sin(2 * math.pi * freq * frac * eff_dur) * 0.5 + rng.uniform(-0.8, 0.8)) * amp * env
            dy = (math.cos(2 * math.pi * freq * 1.13 * frac * eff_dur) * 0.5 + rng.uniform(-0.8, 0.8)) * amp * env * 0.7
            dr = rng.uniform(-1.0, 1.0) * rot_amp * env
        t = (t0 + RationalTime.from_seconds(frac * eff_dur)).snap_to_frame(fd)
        if pos_pts and t.value <= pos_pts[-1][0].value:
            continue
        bx, by = sample_curve(base_pos, t, static_pos)
        pos_pts.append((t, (bx + dx * unit, by + dy * unit), "linear"))
        rot_pts.append((t, (sample_curve(base_rot, t, static_rot)[0] + dr,), "linear"))

    _add_window(tr, "position", pos_pts)
    _add_window(tr, "rotation", rot_pts)
    return {"id": clip.clip_id, "name": clip.name, "style": style, "keyframes": len(pos_pts)}


def apply_pop_in(
    doc: FCPDocument,
    selector: str,
    *,
    duration: float = 0.24,
    overshoot_scale: float = 1.14,
    final_scale: float | None = None,
    start_scale: float = 0.0,
) -> dict[str, Any]:
    """Elastic pop-in scale animation for overlays, PNGs, memes, and titles."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    tr = _ensure_transform(clip.element)
    target_sc = final_scale if final_scale is not None else _static_scale(tr)
    times = _steps(clip.start, [0.0, duration * 0.65, duration], fd)
    values = [start_scale, target_sc * overshoot_scale, target_sc]
    _add_window(tr, "scale", [(t, (v, v), "ease") for t, v in zip(times, values)])
    return {"id": clip.clip_id, "name": clip.name, "animation": "pop-in", "final_scale": target_sc}


def apply_slide(
    doc: FCPDocument,
    selector: str,
    *,
    direction: str = "left",
    mode: str = "in",
    duration: float = 0.28,
    overshoot: bool = True,
) -> dict[str, Any]:
    """Slide clip in from or out to screen edge."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    w, h = doc.canvas_size
    tr = _ensure_transform(clip.element)
    # Far enough that the clip is fully outside the frame at its current size.
    sc = max(_static_scale(tr), 0.05)
    reach_x, reach_y = w * (1.0 + sc) / 2, h * (1.0 + sc) / 2
    offsets = {
        "left": (-reach_x, 0.0),
        "right": (reach_x, 0.0),
        "top": (0.0, reach_y),
        "up": (0.0, reach_y),
        "bottom": (0.0, -reach_y),
        "down": (0.0, -reach_y),
    }
    key = direction.lower()
    if key not in offsets:
        raise FcpCliError(f"Unknown slide direction {direction!r}", hint=f"Use one of: {', '.join(offsets)}")
    ox, oy = px_to_pct(doc, offsets[key])
    d = max(0.1, duration)
    if mode == "in":
        rest = sample_curve(read_curve(tr, "position"), clip.start, _static_pos(tr))
        times = _steps(clip.start, [0.0, d * 0.72, d] if overshoot else [0.0, d], fd)
        spots = [(rest[0] + ox, rest[1] + oy)]
        if overshoot:
            spots.append((rest[0] - ox * 0.04, rest[1] - oy * 0.04))
        spots.append((rest[0], rest[1]))
    elif mode == "out":
        t_end = (clip.start + clip.duration).snap_to_frame(fd)
        rest = sample_curve(read_curve(tr, "position"), t_end, _static_pos(tr))
        times = [(t_end - RationalTime.from_seconds(d)).snap_to_frame(fd), t_end]
        spots = [(rest[0], rest[1]), (rest[0] + ox, rest[1] + oy)]
    else:
        raise FcpCliError(f"Unknown slide mode {mode!r}", hint="Use 'in' or 'out'")
    _add_window(tr, "position", [(t, v, "ease") for t, v in zip(times, spots)])
    return {"id": clip.clip_id, "name": clip.name, "direction": direction, "mode": mode}


def apply_whip_pan(
    doc: FCPDocument,
    selector: str,
    *,
    direction: str = "left",
    duration: float = 0.22,
    add_blur: bool = True,
) -> dict[str, Any]:
    """Rapid whip-pan slide with optional Directional Blur filter."""
    res = apply_slide(doc, selector, direction=direction, mode="in", duration=duration, overshoot=True)
    if add_blur:
        clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
        entry = get_registry().resolve("video", "directional-blur")
        eid = doc.get_or_create_effect(entry.name, entry.uid)
        fv = ET.SubElement(clip.element, "filter-video", {"ref": eid, "name": entry.name, "enabled": "1"})
        res["blur_effect"] = entry.name
        _ = fv
    return res


def apply_drift(
    doc: FCPDocument,
    selector: str,
    *,
    scale_delta: float = 0.07,
    dx: float = 18.0,
    dy: float = 8.0,
) -> dict[str, Any]:
    """Gentle continuous camera drift to keep screenshots/B-roll feeling alive."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    tr = _ensure_transform(clip.element)
    t1 = (clip.start + clip.duration).snap_to_frame(fd)

    # Start where any entrance animation ends, so pop-in or slide-in still plays.
    scale_curve, pos_curve = read_curve(tr, "scale"), read_curve(tr, "position")
    ts = max([clip.start] + ([scale_curve[-1][0]] if scale_curve else []))
    tp = max([clip.start] + ([pos_curve[-1][0]] if pos_curve else []))
    sc0 = sample_curve(scale_curve, ts, (_static_scale(tr),))[0]
    if ts.value < t1.value:
        _add_window(tr, "scale", [(ts, (sc0, sc0), "linear"), (t1, (sc0 + scale_delta, sc0 + scale_delta), "linear")])
    x0, y0 = sample_curve(pos_curve, tp, _static_pos(tr))
    ddx, ddy = px_to_pct(doc, (dx, dy))
    if not pos_curve:
        x0, y0 = x0 - ddx * 0.5, y0 - ddy * 0.5
    if tp.value < t1.value and (dx or dy):
        _add_window(tr, "position", [(tp, (x0, y0), "linear"), (t1, (x0 + ddx, y0 + ddy), "linear")])
    return {"id": clip.clip_id, "name": clip.name, "drift": {"scale_delta": scale_delta, "dx": dx, "dy": dy}}


def apply_pip(
    doc: FCPDocument,
    selector: str,
    *,
    layout: str = "top-right",
    scale: float | None = None,
    margin: float = 40.0,
) -> dict[str, Any]:
    """Position a connected clip as Picture-in-Picture or split-screen layout."""
    w, h = doc.canvas_size
    key = layout.strip().lower()

    if key in ("top-right", "top-left", "bottom-right", "bottom-left"):
        sc = scale if scale is not None else 0.32
        sx = (w * (1.0 - sc)) * 0.5 - margin
        sy = (h * (1.0 - sc)) * 0.5 - margin
        pos_map = {
            "top-right": (sx, sy),
            "top-left": (-sx, sy),
            "bottom-right": (sx, -sy),
            "bottom-left": (-sx, -sy),
        }
        return set_transform(doc, selector, position=pos_map[key], scale=sc)

    # Halves keep the middle 50% of the picture at full size, so they fill their side exactly.
    halves = {
        "left-half": ((-w * 0.25, 0.0), (25.0, 0.0, 25.0, 0.0)),
        "right-half": ((w * 0.25, 0.0), (25.0, 0.0, 25.0, 0.0)),
        "top-half": ((0.0, h * 0.25), (0.0, 25.0, 0.0, 25.0)),
        "bottom-half": ((0.0, -h * 0.25), (0.0, 25.0, 0.0, 25.0)),
    }
    if key in halves:
        pos, rect = halves[key]
        return set_transform(doc, selector, position=pos, scale=scale or 1.0, crop_mode="trim", crop_rect=rect)
    if key == "center-card":
        return set_transform(doc, selector, position=(0.0, 0.0), scale=scale or 0.72)

    raise FcpCliError(f"Unknown PiP layout {layout!r}", hint=f"Use one of: {', '.join(LAYOUTS)}")
