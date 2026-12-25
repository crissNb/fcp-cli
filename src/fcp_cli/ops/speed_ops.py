"""Speed retiming operations: constant speed, variable speed ramps, freeze frame, and reverse."""

from __future__ import annotations

from fractions import Fraction
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.selectors import ANCHORED_TAGS, resolve_one
from fcp_cli.core.timecode import RationalTime, TimeLike

VALID_FRAME_SAMPLING = (
    "floor",
    "nearest-neighbor",
    "frame-blending",
    "optical-flow-classic",
    "optical-flow",
    "optical-flow-frc",
)


def _replace_timemap(
    el: ET.Element,
    frame_sampling: str = "floor",
    preserves_pitch: bool = True,
) -> ET.Element:
    if frame_sampling not in VALID_FRAME_SAMPLING:
        raise ValueError(
            f"Invalid quality/frameSampling {frame_sampling!r}. Choose from: {', '.join(VALID_FRAME_SAMPLING)}"
        )
    old = el.find("timeMap")
    if old is not None:
        el.remove(old)
    return ET.SubElement(
        el,
        "timeMap",
        {
            "frameSampling": frame_sampling,
            "preservesPitch": "1" if preserves_pitch else "0",
        },
    )


def _remap_local_times(el: ET.Element, old: list[Fraction], new: list[Fraction]) -> None:
    """Move everything stored in the clip's local time after a retime.

    ``old`` and ``new`` are matching breakpoints. Connected clips, markers, and
    keyframes keep their place relative to the picture they were set against.
    """

    def move(raw: str) -> str:
        t = RationalTime.parse(raw).value
        if t <= old[0]:
            return RationalTime(new[0] + (t - old[0])).to_fcpxml()
        for o0, o1, n0, n1 in zip(old, old[1:], new, new[1:]):
            if o0 <= t <= o1 and o1 > o0:
                return RationalTime(n0 + (t - o0) * (n1 - n0) / (o1 - o0)).to_fcpxml()
        return RationalTime(new[-1] + (t - old[-1])).to_fcpxml()

    for ch in el:
        if ch.tag in ANCHORED_TAGS and "lane" in ch.attrib:
            ch.attrib["offset"] = move(ch.attrib.get("offset", "0s"))
        elif ch.tag in ("marker", "chapter-marker", "keyword") and "start" in ch.attrib:
            ch.attrib["start"] = move(ch.attrib["start"])
        elif ch.tag.startswith("adjust-") or ch.tag.startswith("filter-"):
            for kf in ch.iter("keyframe"):
                kf.attrib["time"] = move(kf.attrib.get("time", "0s"))


def _asset_duration(doc: FCPDocument, el: ET.Element) -> RationalTime:
    ref = el.attrib.get("ref")
    if ref:
        asset = doc.get_asset(ref)
        if asset is not None and asset.attrib.get("duration"):
            try:
                return RationalTime.parse(asset.attrib["duration"])
            except ValueError:
                pass
    return RationalTime.zero()


def set_speed(
    doc: FCPDocument,
    target_selector: str,
    rate: float,
    *,
    preserve_pitch: bool = True,
    quality: str = "floor",
) -> dict[str, Any]:
    """Apply a constant playback speed multiplier (e.g. ``2.0`` = 2x fast, ``0.5`` = slow-mo)."""
    if rate <= 0:
        raise ValueError(f"Speed rate must be positive (use speed reverse for negative speeds), got {rate}")
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    if el.tag not in ("asset-clip", "clip", "video", "audio", "ref-clip", "sync-clip", "mc-clip"):
        raise ValueError(f"Cannot retime <{el.tag}>")

    rate_frac = Fraction(str(rate)).limit_denominator(10000)
    src_start = target.start
    src_dur = target.duration
    asset_dur = _asset_duration(doc, el)

    tm = _replace_timemap(el, frame_sampling=quality, preserves_pitch=preserve_pitch)
    if asset_dur.value > 0 and asset_dur.value >= (src_start + src_dur).value:
        mapped_asset_dur = RationalTime(asset_dur.value / rate_frac).snap_to_frame(fd)
        new_start = RationalTime(src_start.value / rate_frac).snap_to_frame(fd)
        new_dur = RationalTime(src_dur.value / rate_frac).snap_to_frame(fd)
        if new_dur.value < fd.value:
            new_dur = fd
        ET.SubElement(tm, "timept", {"time": "0s", "value": "0s", "interp": "linear"})
        ET.SubElement(
            tm,
            "timept",
            {"time": mapped_asset_dur.to_fcpxml(), "value": asset_dur.to_fcpxml(), "interp": "linear"},
        )
        el.attrib["start"] = new_start.to_fcpxml()
        el.attrib["duration"] = new_dur.to_fcpxml()
        _remap_local_times(
            el,
            [src_start.value, (src_start + src_dur).value],
            [new_start.value, (new_start + new_dur).value],
        )
    else:
        src_end = src_start + src_dur
        new_dur = RationalTime(src_dur.value / rate_frac).snap_to_frame(fd)
        if new_dur.value < fd.value:
            new_dur = fd
        ET.SubElement(tm, "timept", {"time": "0s", "value": src_start.to_fcpxml(), "interp": "linear"})
        ET.SubElement(
            tm,
            "timept",
            {"time": new_dur.to_fcpxml(), "value": src_end.to_fcpxml(), "interp": "linear"},
        )
        el.attrib["start"] = "0s"
        el.attrib["duration"] = new_dur.to_fcpxml()
        _remap_local_times(el, [src_start.value, src_end.value], [Fraction(0), new_dur.value])

    total = doc.recalculate_spine() if target.lane == 0 else RationalTime.parse(doc.sequence.attrib.get("duration", "0s"))
    return {
        "id": target.clip_id,
        "name": target.name,
        "rate": rate,
        "quality": quality,
        "start": el.attrib["start"],
        "duration": el.attrib["duration"],
        "sequence_duration": total.to_fcpxml(),
    }


def add_speed_ramp(
    doc: FCPDocument,
    target_selector: str,
    segments: list[dict[str, Any]],
    *,
    quality: str = "optical-flow",
    preserve_pitch: bool = True,
    transition_sec: float = 0.25,
) -> dict[str, Any]:
    """Build a smooth multi-segment variable speed ramp.

    Each segment dict specifies ``{"src_duration": <time>, "rate": <float>}`` (or
    ``{"start": <rel>, "end": <rel>, "rate": <float>}`` covering the clip's source range).
    """
    if not segments:
        raise ValueError("Speed ramp requires at least one segment")
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    orig_start = target.start
    orig_dur = target.duration

    # Normalize segments into (src_dur_frac, rate_frac)
    norm: list[tuple[Fraction, Fraction]] = []
    if "src_duration" in segments[0]:
        for seg in segments:
            sd = RationalTime.parse(seg["src_duration"], frame_duration=fd).value
            rt = Fraction(str(float(seg["rate"]))).limit_denominator(10000)
            if sd <= 0 or rt <= 0:
                raise ValueError(f"Invalid speed ramp segment: {seg}")
            norm.append((sd, rt))
    else:
        cursor = Fraction(0, 1)
        for seg in sorted(segments, key=lambda s: RationalTime.parse(s["start"], frame_duration=fd).value):
            s0 = RationalTime.parse(seg["start"], frame_duration=fd).value
            s1 = RationalTime.parse(seg["end"], frame_duration=fd).value
            rt = Fraction(str(float(seg["rate"]))).limit_denominator(10000)
            if s0 > cursor:
                norm.append((s0 - cursor, Fraction(1, 1)))
            if s1 > s0:
                norm.append((s1 - s0, rt))
                cursor = s1
        if cursor < orig_dur.value:
            norm.append((orig_dur.value - cursor, Fraction(1, 1)))

    tm = _replace_timemap(el, frame_sampling=quality, preserves_pitch=preserve_pitch)
    out_cursor = RationalTime.zero()
    src_cursor = orig_start
    points: list[tuple[RationalTime, RationalTime]] = [(out_cursor, src_cursor)]

    for sd, rt in norm:
        out_dt = RationalTime(sd / rt).snap_to_frame(fd)
        if out_dt.value < fd.value:
            out_dt = fd
        out_cursor = out_cursor + out_dt
        src_cursor = src_cursor + RationalTime(sd)
        points.append((out_cursor, src_cursor))

    ease = RationalTime.from_seconds(max(0.0, transition_sec))
    for i, (ot, sv) in enumerate(points):
        attrs = {
            "time": ot.to_fcpxml(),
            "value": sv.to_fcpxml(),
            "interp": "smooth2",
        }
        if 0 < i < len(points) - 1 and ease.value > 0:
            prev_gap = ot - points[i - 1][0]
            next_gap = points[i + 1][0] - ot
            in_t = min(ease, prev_gap / 3)
            out_t = min(ease, next_gap / 3)
            attrs["inTime"] = in_t.to_fcpxml()
            attrs["outTime"] = out_t.to_fcpxml()
        ET.SubElement(tm, "timept", attrs)

    el.attrib["start"] = "0s"
    el.attrib["duration"] = out_cursor.to_fcpxml()
    _remap_local_times(el, [sv.value for _, sv in points], [ot.value for ot, _ in points])
    total = doc.recalculate_spine() if target.lane == 0 else RationalTime.parse(doc.sequence.attrib.get("duration", "0s"))
    return {
        "id": target.clip_id,
        "name": target.name,
        "segments": len(norm),
        "quality": quality,
        "duration": el.attrib["duration"],
        "sequence_duration": total.to_fcpxml(),
    }


def freeze_frame(
    doc: FCPDocument,
    target_selector: str,
    *,
    at_rel_time: TimeLike = "0s",
    hold_duration: TimeLike = "2s",
) -> dict[str, Any]:
    """Hold a single source frame at ``at_rel_time`` for ``hold_duration`` using ``<timeMap>``."""
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    orig_start = target.start
    orig_dur = target.duration

    rel = RationalTime.parse(at_rel_time, frame_duration=fd).snap_to_frame(fd)
    hold = RationalTime.parse(hold_duration, frame_duration=fd).snap_to_frame(fd)
    if hold.value <= 0:
        raise ValueError(f"Hold duration must be positive, got {hold}")
    if rel.value < 0 or rel.value > orig_dur.value:
        raise ValueError(f"Freeze point {rel} is outside clip duration {orig_dur}")

    freeze_src = orig_start + rel
    tm = _replace_timemap(el, frame_sampling="floor", preserves_pitch=True)
    pts: list[tuple[RationalTime, RationalTime]] = []

    if rel.value > 0:
        pts.append((RationalTime.zero(), orig_start))
        pts.append((rel, freeze_src))
    else:
        pts.append((RationalTime.zero(), freeze_src))

    pts.append((rel + hold, freeze_src))

    tail = orig_dur - rel
    if tail.value > 0:
        pts.append((rel + hold + tail, orig_start + orig_dur))

    for ot, sv in pts:
        ET.SubElement(tm, "timept", {"time": ot.to_fcpxml(), "value": sv.to_fcpxml(), "interp": "linear"})

    new_dur = orig_dur + hold
    el.attrib["start"] = "0s"
    el.attrib["duration"] = new_dur.to_fcpxml()
    if rel.value > 0:
        _remap_local_times(el, [orig_start.value, freeze_src.value], [Fraction(0), rel.value])
    else:
        _remap_local_times(el, [orig_start.value, (orig_start + orig_dur).value], [hold.value, new_dur.value])
    total = doc.recalculate_spine() if target.lane == 0 else RationalTime.parse(doc.sequence.attrib.get("duration", "0s"))
    return {
        "id": target.clip_id,
        "name": target.name,
        "freeze_at_src": freeze_src.to_fcpxml(),
        "hold_duration": hold.to_fcpxml(),
        "duration": el.attrib["duration"],
        "sequence_duration": total.to_fcpxml(),
    }


def reverse_clip(
    doc: FCPDocument,
    target_selector: str,
    *,
    rate: float = 1.0,
    preserve_pitch: bool = True,
    quality: str = "floor",
) -> dict[str, Any]:
    """Reverse clip playback direction with optional speed multiplier."""
    if rate <= 0:
        raise ValueError(f"Rate magnitude must be positive, got {rate}")
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    rate_frac = Fraction(str(rate)).limit_denominator(10000)

    src_start = target.start
    src_end = src_start + target.duration
    new_dur = RationalTime(target.duration.value / rate_frac).snap_to_frame(fd)
    if new_dur.value < fd.value:
        new_dur = fd

    tm = _replace_timemap(el, frame_sampling=quality, preserves_pitch=preserve_pitch)
    ET.SubElement(tm, "timept", {"time": "0s", "value": src_end.to_fcpxml(), "interp": "linear"})
    ET.SubElement(tm, "timept", {"time": new_dur.to_fcpxml(), "value": src_start.to_fcpxml(), "interp": "linear"})
    el.attrib["start"] = "0s"
    el.attrib["duration"] = new_dur.to_fcpxml()
    _remap_local_times(el, [src_start.value, src_end.value], [Fraction(0), new_dur.value])

    total = doc.recalculate_spine() if target.lane == 0 else RationalTime.parse(doc.sequence.attrib.get("duration", "0s"))
    return {
        "id": target.clip_id,
        "name": target.name,
        "reversed": True,
        "rate": rate,
        "duration": el.attrib["duration"],
        "sequence_duration": total.to_fcpxml(),
    }


def set_velocity(
    doc: FCPDocument,
    target_selector: str,
    *,
    fast: float = 2.5,
    slow: float = 0.35,
    slow_at: float = 0.5,
    pulses: int = 1,
    quality: str = "optical-flow",
) -> dict[str, Any]:
    """Velocity edit: rush, then glide, repeated ``pulses`` times, without changing the length.

    ``slow_at`` is where in each pulse the slow part begins (0..1). The clip keeps its
    place and duration on the timeline and simply uses more or less of its source.
    """
    if fast <= 0 or slow <= 0 or not 0 < slow_at < 1 or pulses < 1:
        raise ValueError("velocity needs fast > 0, slow > 0, 0 < slow_at < 1, and pulses >= 1")
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    out_dur = target.duration
    src0 = target.start
    avail = _asset_duration(doc, el) - src0
    want = out_dur.to_seconds() * (slow_at * fast + (1 - slow_at) * slow)
    # Not enough footage: scale both speeds down together and keep the shape.
    k = min(1.0, avail.to_seconds() / want) if avail.value > 0 else 1.0

    points: list[tuple[RationalTime, RationalTime]] = [(RationalTime.zero(), src0)]
    for i in range(pulses):
        begin = i / pulses
        for frac, rate in ((slow_at, fast * k), (1.0, slow * k)):
            t = RationalTime.from_seconds(out_dur.to_seconds() * (begin + frac / pulses)).snap_to_frame(fd)
            if i == pulses - 1 and frac == 1.0:
                t = out_dur
            prev_t, prev_v = points[-1]
            if t.value <= prev_t.value:
                continue
            points.append((t, prev_v + RationalTime.from_seconds((t - prev_t).to_seconds() * rate)))
    tm = _replace_timemap(el, frame_sampling=quality, preserves_pitch=True)
    for i, (ot, sv) in enumerate(points):
        attrs = {"time": ot.to_fcpxml(), "value": sv.to_fcpxml(), "interp": "smooth2"}
        if 0 < i < len(points) - 1:
            attrs["inTime"] = ((ot - points[i - 1][0]) / 3).to_fcpxml()
            attrs["outTime"] = ((points[i + 1][0] - ot) / 3).to_fcpxml()
        ET.SubElement(tm, "timept", attrs)
    el.attrib["start"] = "0s"
    _remap_local_times(el, [src0.value, (src0 + out_dur).value], [Fraction(0), out_dur.value])
    return {
        "id": target.clip_id,
        "name": target.name,
        "fast": round(fast * k, 3),
        "slow": round(slow * k, 3),
        "duration": out_dur.to_fcpxml(),
        "source_used_sec": round((points[-1][1] - src0).to_seconds(), 3),
    }
