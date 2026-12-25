"""Titles, lower thirds, native captions, and kinetic word-by-word captions.

Looks come from the active profile's ``text_styles`` and ``caption_styles``.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Callable
import xml.etree.ElementTree as ET

from fcp_cli import profiles
from fcp_cli.catalog.registry import get_registry
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, NotFoundError
from fcp_cli.core.geometry import num, position_attr, px_to_pct, text_width, write_curve
from fcp_cli.core.pngdraw import color_attr
from fcp_cli.core.selectors import resolve_selector
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.timeline_ops import find_anchor_parent

ANIMATIONS = ("none", "pop-in", "slide-up", "slam", "wobble", "fade")


def _style_run(style: dict[str, Any], color: str | None = None) -> dict[str, str]:
    """Build ``<text-style>`` attributes from a profile text style."""
    attrs: dict[str, str] = {
        "font": str(style["font"]),
        "fontSize": f"{float(style['font_size']):g}",
        "fontFace": str(style.get("font_face", "Regular")),
        "fontColor": color_attr(color or str(style["color"])),
        "alignment": str(style.get("alignment", "center")),
    }
    if style.get("stroke_color") and style.get("stroke_width"):
        attrs["strokeColor"] = color_attr(str(style["stroke_color"]))
        attrs["strokeWidth"] = str(style["stroke_width"])
    if style.get("shadow_color"):
        attrs["shadowColor"] = color_attr(str(style["shadow_color"]))
        attrs["shadowOffset"] = str(style.get("shadow_offset", "4 315"))
        attrs["shadowBlurRadius"] = str(style.get("shadow_blur", 8))
    return attrs


def _animate(
    doc: FCPDocument,
    title_el: ET.Element,
    animation: str | None,
    dur: RationalTime,
    position: tuple[float, float],
    scale: float,
    rotation: float,
) -> None:
    """Entrance animation. Title clips start at local time zero."""
    if not animation or animation == "none":
        return
    if animation not in ANIMATIONS:
        raise FcpCliError(f"Unknown title animation {animation!r}", hint=f"Use one of: {', '.join(ANIMATIONS)}")
    fd = doc.frame_duration
    total = dur.to_seconds()

    def times(*secs: float) -> list[RationalTime]:
        out: list[RationalTime] = []
        for s in secs:
            t = RationalTime.from_seconds(min(s, total)).snap_to_frame(fd)
            if out and t.value <= out[-1].value:
                t = out[-1] + fd
            out.append(t)
        return [t for t in out if t.value <= dur.value]

    tr = title_el.find("adjust-transform")
    assert tr is not None
    if animation == "pop-in":
        write_curve(tr, "scale", [(t, (v, v), "ease") for t, v in zip(times(0, 0.13, 0.22), (scale * 0.2, scale * 1.15, scale))])
    elif animation == "slam":
        write_curve(tr, "scale", [(t, (v, v), "ease") for t, v in zip(times(0, 0.1, 0.18), (scale * 2.4, scale * 0.94, scale))])
    elif animation == "slide-up":
        x, y = position
        write_curve(tr, "position", [(t, px_to_pct(doc, p), "ease") for t, p in zip(times(0, 0.24), ((x, y - 90), (x, y)))])
    elif animation == "wobble":
        turns = (rotation - 7, rotation + 5, rotation - 3, rotation)
        write_curve(tr, "rotation", [(t, (v,), "ease") for t, v in zip(times(0, 0.1, 0.2, 0.3), turns)])
        write_curve(tr, "scale", [(t, (v, v), "ease") for t, v in zip(times(0, 0.12, 0.22), (scale * 0.4, scale * 1.12, scale))])
    elif animation == "fade":
        bl = ET.SubElement(title_el, "adjust-blend", {"amount": "1"})
        write_curve(bl, "amount", [(t, (v,), "linear") for t, v in zip(times(0, 0.25), (0.0, 1.0))])


def _attach_title(
    doc: FCPDocument,
    *,
    entry: Any,
    text_runs: list[tuple[str, dict[str, str]]],
    name: str,
    begin: RationalTime,
    dur: RationalTime,
    lane: int,
    position: tuple[float, float],
    scale: float = 1.0,
    rotation: float = 0.0,
    animation: str | None = None,
    params: dict[str, Any] | None = None,
    target_selector: str | None = None,
) -> str:
    """Create one ``<title>`` connected to whatever spine clip covers ``begin``."""
    fd = doc.frame_duration
    eff_id = doc.get_or_create_effect(entry.name, entry.uid)
    parent = find_anchor_parent(doc, begin, target_selector=target_selector)
    local_off = parent.start + (begin - parent.timeline_offset)
    if local_off.value < 0:
        local_off = RationalTime.zero()
    title_el = ET.Element(
        "title",
        {
            "ref": eff_id,
            "name": name,
            "lane": str(lane),
            "offset": local_off.snap_to_frame(fd).to_fcpxml(),
            "start": "0s",
            "duration": dur.to_fcpxml(),
        },
    )
    for k, v in (params or {}).items():
        ET.SubElement(title_el, "param", {"name": str(k), "value": str(v)})
    text_el = ET.SubElement(title_el, "text")
    defs: list[tuple[str, dict[str, str]]] = []
    for run_text, attrs in text_runs:
        ts_id = next((i for i, a in defs if a == attrs), None)
        if ts_id is None:
            ts_id = doc.alloc_id("ts")
            defs.append((ts_id, attrs))
        ET.SubElement(text_el, "text-style", {"ref": ts_id}).text = run_text
    for ts_id, attrs in defs:
        ET.SubElement(ET.SubElement(title_el, "text-style-def", {"id": ts_id}), "text-style", attrs)

    tr = ET.SubElement(title_el, "adjust-transform", {"position": position_attr(doc, position)})
    if scale != 1.0:
        tr.attrib["scale"] = f"{num(scale)} {num(scale)}"
    if rotation:
        tr.attrib["rotation"] = num(rotation)
    _animate(doc, title_el, animation, dur, position, scale, rotation)
    parent.element.append(title_el)
    return doc.tag_clip_id(title_el)


def resolve_text_style(doc: FCPDocument, name: str, overrides: dict[str, Any]) -> dict[str, Any]:
    """Profile text style plus explicit overrides, with its position scaled to the canvas.

    Styles are written for a 1080-line frame, so one style fits any resolution.
    """
    prof = profiles.active()
    base = prof.named("text_styles", "default", "text style")
    merged = {**base, **prof.named("text_styles", name, "text style")}
    k = doc.canvas_size[1] / 1080.0
    merged["position"] = tuple(float(v) * k for v in merged.get("position", (0, 0)))
    merged.update({key: v for key, v in overrides.items() if v is not None})
    return merged


def add_title(
    doc: FCPDocument,
    text: str,
    *,
    at_time: TimeLike = "0s",
    duration: TimeLike | None = None,
    style: str = "default",
    template: str | None = None,
    lane: int | None = None,
    name: str | None = None,
    font: str | None = None,
    font_size: int | None = None,
    font_face: str | None = None,
    color: str | None = None,
    stroke_color: str | None = None,
    stroke_width: str | None = None,
    shadow_color: str | None = None,
    shadow_offset: str | None = None,
    shadow_blur: str | None = None,
    alignment: str | None = None,
    position: tuple[float, float] | None = None,
    scale: float | None = None,
    rotation: float | None = None,
    animation: str | None = None,
    params: dict[str, str] | None = None,
    target_selector: str | None = None,
) -> dict[str, Any]:
    """Add on-screen text in a named style; any look parameter overrides the style.

    ``position`` is canvas pixels from the centre (+y up). Without ``duration`` the
    text stays long enough to read.
    """
    fd = doc.frame_duration
    begin = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    st = resolve_text_style(
        doc,
        style,
        {
            "template": template, "font": font, "font_size": font_size, "font_face": font_face, "color": color,
            "stroke_color": stroke_color, "stroke_width": stroke_width, "shadow_color": shadow_color,
            "shadow_offset": shadow_offset, "shadow_blur": shadow_blur, "alignment": alignment,
            "position": position, "scale": scale, "rotation": rotation, "animation": animation,
        },
    )
    shown = str(st.get("prefix", "")) + (text.upper() if st.get("uppercase") else text)
    if duration is None:
        # About 3 words per second to read, never shorter than a glance.
        duration = f"{max(1.2, min(6.0, 0.8 + len(shown.split()) * 0.33)):.2f}s"
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    if dur.value <= 0:
        raise ValueError(f"Title duration must be positive, got {dur}")
    if lane is None:
        lane = doc.free_lane_between(begin, begin + dur, first=int(st.get("lane", 2)))
    entry = get_registry().resolve("title", str(st["template"]))
    cid = _attach_title(
        doc,
        entry=entry,
        text_runs=[(shown, _style_run(st))],
        name=name or (text[:32] + ("..." if len(text) > 32 else "")),
        begin=begin,
        dur=dur,
        lane=lane,
        position=st["position"],
        scale=float(st.get("scale") or 1.0),
        rotation=float(st.get("rotation") or 0.0),
        animation=st.get("animation"),
        params=params,
        target_selector=target_selector,
    )
    return {
        "id": cid,
        "text": shown,
        "style": style,
        "template": entry.name,
        "lane": lane,
        "timeline_offset": begin.to_fcpxml(),
        "duration": dur.to_fcpxml(),
    }


def build_up_title(
    doc: FCPDocument,
    text: str,
    *,
    at_time: TimeLike,
    times: list[float] | None = None,
    every: float = 0.22,
    hold: TimeLike = "0.8s",
    style: str = "caption",
    position: tuple[float, float] | None = None,
    lane: int | None = None,
) -> dict[str, Any]:
    """Show text one word at a time, each word staying on screen.

    ``times`` holds when each word appears, in seconds after ``at_time``; without it
    the words are evenly spaced.
    """
    fd = doc.frame_duration
    words = text.split()
    if not words:
        raise FcpCliError("The text is empty")
    offsets = [float(t) for t in times] if times else [i * every for i in range(len(words))]
    if len(offsets) != len(words):
        raise FcpCliError(f"times needs one value per word: {len(words)} words, {len(offsets)} times")
    if offsets != sorted(offsets):
        raise FcpCliError("times must go up")
    begin = RationalTime.parse(at_time, frame_duration=fd).to_seconds()
    starts = [RationalTime.from_seconds(begin + t).snap_to_frame(fd) for t in offsets]
    stop = (starts[-1] + RationalTime.parse(hold, frame_duration=fd)).snap_to_frame(fd)
    st = resolve_text_style(doc, style, {"position": position})
    if lane is None:
        lane = doc.free_lane_between(starts[0], stop, first=int(st.get("lane", 2)))
    entry = get_registry().resolve("title", str(st["template"]))
    ids: list[str] = []
    for i, (a, b) in enumerate(zip(starts, [*starts[1:], stop])):
        if b.value <= a.value:
            continue  # two words on one frame: the longer text wins
        shown = " ".join(words[: i + 1])
        ids.append(_attach_title(
            doc,
            entry=entry,
            text_runs=[(shown.upper() if st.get("uppercase") else shown, _style_run(st))],
            name=f"Cap: {words[i]}",
            begin=a,
            dur=b - a,
            lane=lane,
            position=st["position"],
            scale=float(st.get("scale") or 1.0),
            rotation=float(st.get("rotation") or 0.0),
            animation=st.get("animation") if not ids else None,
        ))
    return {"id": ids[-1], "ids": ids, "text": text, "lane": lane, "timeline_offset": starts[0].to_fcpxml(), "duration": (stop - starts[0]).to_fcpxml()}


def _parse_srt_time(raw: str) -> float:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", raw.strip())
    if not m:
        raise ValueError(f"Invalid SRT timestamp: {raw!r}")
    hh, mm, ss, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    return hh * 3600 + mm * 60 + ss + ms / 1000.0


def parse_srt(path: str | Path) -> list[dict[str, Any]]:
    content = Path(path).read_text(encoding="utf-8-sig")
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    items: list[dict[str, Any]] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 1 if "-->" in lines[1] else 0 if "-->" in lines[0] else -1
        if ts_idx < 0:
            continue
        a_str, b_str = lines[ts_idx].split("-->", 1)
        text = " ".join(lines[ts_idx + 1 :]).strip()
        if text:
            items.append({"text": text, "start": _parse_srt_time(a_str), "end": _parse_srt_time(b_str)})
    return items


def load_words(source: str | Path | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Read word timings from SRT, word-level JSON, or an in-memory list.

    SRT cues have no word times, so their words are spread evenly over the cue.
    """
    if isinstance(source, list):
        raw = source
    else:
        p = Path(source).expanduser()
        if not p.is_file():
            raise NotFoundError(f"Caption source not found: {p}", code="file_not_found")
        raw = parse_srt(p) if p.suffix.lower() == ".srt" else json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw = raw.get("words") or raw.get("segments") or []
    words: list[dict[str, Any]] = []
    for item in raw:
        if "word" in item:
            w = str(item["word"]).strip()
            if w:
                words.append({"word": w, "start": float(item["start"]), "end": float(item["end"])})
        elif "text" in item:
            parts = str(item["text"]).split()
            s0, s1 = float(item["start"]), float(item["end"])
            for i, w in enumerate(parts):
                step = (s1 - s0) / len(parts)
                words.append({"word": w, "start": s0 + i * step, "end": s0 + (i + 1) * step})
    if not words:
        raise FcpCliError(
            "No caption words found in the input",
            code="empty_captions",
            hint='Pass an .srt file or JSON like [{"word": "Stop", "start": 0.0, "end": 0.35}]',
        )
    return words


def group_words(
    words: list[dict[str, Any]],
    size: int,
    max_gap: float = 0.45,
    fits: Callable[[list[dict[str, Any]]], bool] = lambda group: True,
) -> list[list[dict[str, Any]]]:
    """Split into on-screen groups, also breaking at pauses, sentence ends, and the edge of the screen."""
    groups: list[list[dict[str, Any]]] = []
    for w in words:
        prev = groups[-1][-1] if groups else None
        fresh = (
            prev is None
            or len(groups[-1]) >= size
            or w["start"] - prev["end"] > max_gap
            or prev["word"].rstrip("\"'").endswith((".", "!", "?"))
            or not fits([*groups[-1], w])
        )
        if fresh:
            groups.append([w])
        else:
            groups[-1].append(w)
    return groups


def add_kinetic_captions(
    doc: FCPDocument,
    source: str | Path | list[dict[str, Any]],
    *,
    style: str = "viral-bold",
    lane: int | None = None,
    words_per_group: int | None = None,
    highlight: bool | None = None,
    highlight_color: str | None = None,
    base_color: str | None = None,
    font: str | None = None,
    font_size: int | None = None,
    y_position: float | None = None,
    pop_animation: bool | None = None,
    uppercase: bool | None = None,
    start_offset: float = 0.0,
    from_time: float | None = None,
    to_time: float | None = None,
) -> dict[str, Any]:
    """Animated word-group captions from an SRT file or word-level JSON.

    With ``highlight`` the spoken word changes colour (one title per word); without
    it each group is one title. ``y_position`` is canvas pixels from the centre, so
    captions near the bottom of a 1080-line frame sit around -380.
    """
    st = profiles.active().named("caption_styles", style, "caption style")
    k = doc.canvas_size[1] / 1080.0
    look = {
        **st,
        "font": font or st["font"],
        "font_size": font_size or st["font_size"],
        "color": base_color or st["color"],
    }
    size = max(1, int(words_per_group or st.get("words_per_group", 2)))
    use_hl = bool(st.get("highlight", True)) if highlight is None else highlight
    pop = bool(st.get("pop", True)) if pop_animation is None else pop_animation
    upper = bool(st.get("uppercase", True)) if uppercase is None else uppercase
    eff_y = y_position if y_position is not None else float(st["y_position"]) * k
    hl_color = highlight_color or st.get("highlight_color") or look["color"]

    words = [{**w, "start": w["start"] + start_offset, "end": w["end"] + start_offset} for w in load_words(source)]
    words = [w for w in words if (from_time is None or w["end"] > from_time) and (to_time is None or w["start"] < to_time)]
    if not words:
        raise FcpCliError("No caption words fall inside the requested time range", code="empty_captions")

    fd = doc.frame_duration
    entry = get_registry().resolve("title", str(st.get("template", "basic")))
    base_run, hl_run = _style_run(look), _style_run(look, hl_color)
    # Captions grow past their size for a moment when they pop in.
    room = 0.86 * doc.canvas_size[0] / doc.canvas_size[1]

    def width(group: list[dict[str, Any]]) -> float:
        line = " ".join(w["word"] for w in group)
        return text_width(line.upper() if upper else line, look["font"], float(look["font_size"]))

    # Work out every on-screen moment first, so none overlaps the next.
    moments: list[tuple[float, float, list[dict[str, Any]], int | None]] = []
    for group in group_words(words, size, fits=lambda g: width(g) <= room):
        if use_hl and len(group) > 1:
            moments += [(w["start"], w["end"], group, i) for i, w in enumerate(group)]
        else:
            moments.append((group[0]["start"], group[-1]["end"], group, 0 if use_hl else None))
    snapped = [RationalTime.from_seconds(max(0.0, m[0])).snap_to_frame(fd) for m in moments]
    seq_first, seq_last = snapped[0], RationalTime.from_seconds(moments[-1][1]).snap_to_frame(fd)
    if lane is None:
        lane = doc.free_lane_between(seq_first, seq_last, first=int(st.get("lane", 3)))

    created = 0
    for i, (_, stop, group, active_idx) in enumerate(moments):
        begin = snapped[i]
        end = max(RationalTime.from_seconds(stop).snap_to_frame(fd), begin + fd * 3)
        if i + 1 < len(moments):
            nxt = snapped[i + 1]
            # Stay up through short gaps so captions do not flicker between words.
            if nxt.value < end.value or (nxt - end).to_seconds() < 0.2:
                end = nxt
        if end.value <= begin.value:
            continue
        if width(group) > room:
            small = {**look, "font_size": int(float(look["font_size"]) * room / width(group))}
            styles = _style_run(small), _style_run(small, hl_color)
        else:
            styles = base_run, hl_run
        runs = []
        for wi, w in enumerate(group):
            txt = w["word"].upper() if upper else w["word"]
            runs.append((txt + (" " if wi < len(group) - 1 else ""), styles[wi == active_idx]))
        _attach_title(
            doc,
            entry=entry,
            text_runs=runs,
            name=f"Cap: {group[active_idx or 0]['word']}",
            begin=begin,
            dur=end - begin,
            lane=lane,
            position=(0.0, eff_y),
            animation="pop-in" if pop and active_idx in (None, 0) else None,
        )
        created += 1

    return {"captions_created": created, "style": style, "lane": lane, "words_per_group": size, "words": len(words)}


def import_srt_native_captions(
    doc: FCPDocument,
    srt_path: str | Path,
    *,
    role: str = "iTT?captionFormat=ITT.en",
    lane: int = 4,
) -> dict[str, Any]:
    """Import an SRT file as native FCPXML ``<caption>`` elements."""
    cues = parse_srt(srt_path)
    if not cues:
        raise ValueError(f"No cues parsed from {srt_path}")
    fd = doc.frame_duration
    spine_clips = resolve_selector(doc.sequence, "all", frame_duration=fd)
    if not spine_clips:
        raise ValueError("Cannot add captions: sequence spine is empty")

    count = 0
    for cue in cues:
        t0 = RationalTime.from_seconds(cue["start"]).snap_to_frame(fd)
        t1 = RationalTime.from_seconds(cue["end"]).snap_to_frame(fd)
        dur = max(fd * 2, t1 - t0)
        parent = find_anchor_parent(doc, t0)
        local_off = parent.start + (t0 - parent.timeline_offset)
        if local_off.value < 0:
            local_off = RationalTime.zero()
        cap = ET.Element(
            "caption",
            {
                "name": cue["text"][:28],
                "lane": str(lane),
                "offset": local_off.to_fcpxml(),
                "start": "0s",
                "duration": dur.to_fcpxml(),
                "role": role,
            },
        )
        ts_id = doc.alloc_id("ts")
        t_el = ET.SubElement(cap, "text")
        run = ET.SubElement(t_el, "text-style", {"ref": ts_id})
        run.text = cue["text"]
        tsd = ET.SubElement(cap, "text-style-def", {"id": ts_id})
        ET.SubElement(tsd, "text-style", {"font": "Helvetica Neue", "fontSize": "48", "fontColor": "1 1 1 1"})
        parent.element.append(cap)
        count += 1
    return {"captions_imported": count, "role": role, "lane": lane}
