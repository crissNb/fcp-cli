"""Comedy and emphasis macros used in fast, overedited videos.

Each macro is one call for something that takes an editor many small steps. They
combine picture, text, and sound, and return the IDs they created so the result
can be adjusted or removed afterwards.
"""

from __future__ import annotations

import copy
import math
from pathlib import Path
import random
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.core import pngdraw
from fcp_cli.core.document import FCPDocument, silence
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.geometry import num, position_attr, px_to_pct, write_curve
from fcp_cli.core.media import probe_media
from fcp_cli.core.selectors import ANCHORED_TAGS, resolve_one
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.audio_ops import add_sfx, drop_music
from fcp_cli.ops.effects_ops import connect_element, solid_element
from fcp_cli.ops.look_ops import apply_look
from fcp_cli.ops.marker_ops import add_chapter_marker
from fcp_cli.ops.motion_ops import apply_pop_in, apply_smash_zoom, apply_zoom_to
from fcp_cli.ops.speed_ops import _asset_duration, reverse_clip, set_speed
from fcp_cli.ops.timeline_ops import blade_clip, isolate_range, open_time, overlay_clip
from fcp_cli.ops.title_ops import add_title, resolve_text_style


def _time(doc: FCPDocument, raw: TimeLike) -> RationalTime:
    return RationalTime.parse(raw, frame_duration=doc.frame_duration).snap_to_frame(doc.frame_duration)


def _sound(doc: FCPDocument, cue: str | None, at: RationalTime) -> str | None:
    return add_sfx(doc, cue, at_time=at)["name"] if cue else None


def chapter_card(
    doc: FCPDocument,
    text: str,
    *,
    at_time: TimeLike,
    subtitle: str | None = None,
    duration: TimeLike = "1.8s",
    background: str = "black",
    style: str = "chapter",
    subtitle_style: str = "chapter-sub",
    sfx_query: str | None = "chapter",
    insert: bool = False,
    marker: bool = True,
) -> dict[str, Any]:
    """Full-screen chapter card with text, a sound, and a YouTube chapter marker.

    ``insert`` pushes the video later so the card gets its own time; otherwise the
    card covers whatever is on screen while the voice keeps going.
    """
    begin, dur = _time(doc, at_time), _time(doc, duration)
    if insert:
        open_time(doc, begin, dur)
    back = solid_element(doc, background, dur, f"Chapter ({background})")
    _, lane = connect_element(doc, back, begin, None)
    ids = [doc.get_clip_id(back) or ""]
    ids.append(add_title(doc, text, at_time=begin, duration=dur, style=style, lane=lane + 1)["id"])
    if subtitle:
        ids.append(add_title(doc, subtitle, at_time=begin, duration=dur, style=subtitle_style, lane=lane + 2)["id"])
    if marker:
        add_chapter_marker(doc, f"{text}: {subtitle}" if subtitle else text, at_time=begin)
    return {"ids": ids, "timeline_offset": begin.to_fcpxml(), "duration": dur.to_fcpxml(), "inserted": insert, "sfx": _sound(doc, sfx_query, begin)}


def fast_talk(
    doc: FCPDocument,
    selector: str,
    *,
    at_rel: TimeLike | None = None,
    duration: TimeLike | None = None,
    speed: float = 1.6,
    text: str | None = None,
    style: str = "aside",
) -> dict[str, Any]:
    """Speed up part of the voice and let the pitch rise: the "nerd explains it" joke."""
    if speed <= 1:
        raise FcpCliError(f"speed must be above 1 for fast talk, got {speed}")
    if at_rel is not None or duration is not None:
        selector = isolate_range(doc, selector, at_rel, duration)
    res = set_speed(doc, selector, speed, preserve_pitch=False)
    clip = resolve_one(doc.sequence, f"id:{res['id']}", frame_duration=doc.frame_duration)
    title = add_title(doc, text, at_time=clip.timeline_offset, duration=clip.duration, style=style) if text else None
    return {**res, "title_id": title["id"] if title else None}


def rewind(
    doc: FCPDocument,
    selector: str,
    *,
    at_rel: TimeLike | None = None,
    duration: TimeLike | None = None,
    speed: float = 3.0,
    look: str | None = "rewind",
    sfx_query: str | None = "rewind",
) -> dict[str, Any]:
    """Play a visual backwards at speed with a tape look, for "let's go back" moments.

    The clip keeps its length: a faster rewind simply covers more of the source.
    """
    if speed <= 0:
        raise ValueError(f"speed must be positive, got {speed}")
    fd = doc.frame_duration
    if at_rel is not None or duration is not None:
        selector = isolate_range(doc, selector, at_rel, duration)
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    el, keep = clip.element, clip.duration
    left = _asset_duration(doc, el) - clip.start
    source = RationalTime(keep.value * RationalTime.parse(speed).value).snap_to_frame(fd)
    if left.value > 0 and source.value > left.value:
        source = left
    el.attrib["duration"] = source.to_fcpxml()
    res = reverse_clip(doc, selector, rate=source.to_seconds() / keep.to_seconds())
    el.attrib["duration"] = keep.to_fcpxml()
    doc.recalculate_spine()
    if look:
        apply_look(doc, selector, look, sfx=False)
    return {**res, "duration": keep.to_fcpxml(), "sfx": _sound(doc, sfx_query, clip.timeline_offset)}


def freeze_label(
    doc: FCPDocument,
    selector: str,
    text: str | None = None,
    *,
    at_rel: TimeLike = "0s",
    hold: TimeLike = "1.6s",
    look: str | None = "freeze",
    style: str = "impact",
    sfx_query: str | None = "freeze",
) -> dict[str, Any]:
    """Freeze the picture, tint it, and slap text on it: "yep, that's me".

    On the main storyline the video waits for the freeze. A connected clip
    keeps its length and plays on after the freeze, so the voice stays in sync.
    """
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    el = clip.element
    if el.tag not in ("asset-clip", "ref-clip"):
        raise FcpCliError(f"Freezing needs a video clip, not <{el.tag}>")
    rel, want = _time(doc, at_rel), _time(doc, hold)
    if not 0 <= rel.value < clip.duration.value:
        raise FcpCliError(f"at_rel {rel.to_seconds():.2f}s is outside '{clip.name}' ({clip.duration.to_seconds():.2f}s)")
    if clip.lane != 0:
        want = min(want, clip.duration - rel)
        if (clip.duration - rel - want).to_seconds() < 0.5:
            want = clip.duration - rel  # too short to be worth going back to
    source_at = clip.start + rel
    if el.find("timeMap") is not None:
        raise FcpCliError(
            f"'{clip.name}' is already retimed",
            code="already_retimed",
            hint="Freeze the clip before changing its speed, or use: fcp-cli speed freeze",
        )

    sel = f"id:{clip.clip_id}"
    frozen = copy.deepcopy(el)
    for ch in list(frozen):
        if (ch.tag in ANCHORED_TAGS and "lane" in ch.attrib) or ch.tag in ("marker", "chapter-marker", "metadata", "note"):
            frozen.remove(ch)
    frozen.attrib.update({"start": "0s", "duration": want.to_fcpxml()})
    silence(frozen)
    for key in ("audioStart", "audioDuration"):
        frozen.attrib.pop(key, None)
    tm = ET.SubElement(frozen, "timeMap", {"frameSampling": "floor", "preservesPitch": "1"})
    for t in (RationalTime.zero(), want):
        ET.SubElement(tm, "timept", {"time": t.to_fcpxml(), "value": source_at.to_fcpxml(), "interp": "linear"})
    fid = doc.tag_clip_id(frozen, doc.alloc_clip_id())

    parent = clip.parent
    if clip.lane == 0:
        if rel.value > 0:
            blade_clip(doc, sel, [rel])
            first = resolve_one(doc.sequence, sel, frame_duration=fd).element
            parent.insert(list(parent).index(first) + 1, frozen)
        else:
            parent.insert(list(parent).index(el), frozen)
        doc.recalculate_spine()
    else:
        if "lane" in frozen.attrib:
            frozen.attrib["offset"] = (RationalTime.parse(el.attrib.get("offset", "0s")) + rel).to_fcpxml()
        parent.insert(list(parent).index(el) + 1, frozen)
        left = clip.duration - rel - want
        if left.value > 0:
            rest = copy.deepcopy(el)
            for ch in [c for c in rest if (c.tag in ANCHORED_TAGS and "lane" in c.attrib) or c.tag in ("marker", "chapter-marker")]:
                rest.remove(ch)
            rest.attrib.update({"start": source_at.to_fcpxml(), "duration": left.to_fcpxml()})
            if "lane" in rest.attrib:
                rest.attrib["offset"] = (RationalTime.parse(el.attrib.get("offset", "0s")) + rel + want).to_fcpxml()
            doc.tag_clip_id(rest, doc.alloc_clip_id())
            parent.insert(list(parent).index(frozen) + 1, rest)
        if rel.value > 0:
            el.attrib["duration"] = rel.to_fcpxml()
        else:
            parent.remove(el)
        doc.recalculate_spine()
    begin = resolve_one(doc.sequence, f"id:{fid}", frame_duration=fd).timeline_offset
    if look:
        apply_look(doc, f"id:{fid}", look, sfx=False)
    title = add_title(doc, text, at_time=begin, duration=want, style=style) if text else None
    return {
        "id": fid,
        "title_id": title["id"] if title else None,
        "timeline_offset": begin.to_fcpxml(),
        "duration": want.to_fcpxml(),
        "sfx": _sound(doc, sfx_query, begin),
    }


def instant_replay(
    doc: FCPDocument,
    selector: str,
    *,
    length: TimeLike = "1.2s",
    speed: float = 0.4,
    text: str | None = "INSTANT REPLAY",
    look: str | None = "replay",
    style: str = "replay",
    sfx_query: str | None = "rewind",
) -> dict[str, Any]:
    """Show the last moment of a clip again in slow motion with a label."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    el = clip.element
    if el.tag != "asset-clip" or el.find("timeMap") is not None:
        raise FcpCliError("Instant replay needs a normal-speed video clip", hint="Pick the original clip, before any speed change")
    span = min(_time(doc, length), clip.duration)
    again = copy.deepcopy(el)
    for ch in list(again):
        if (ch.tag in ANCHORED_TAGS and "lane" in ch.attrib) or ch.tag in ("marker", "chapter-marker"):
            again.remove(ch)
    again.attrib.update({"start": (clip.start + clip.duration - span).to_fcpxml(), "duration": span.to_fcpxml()})
    silence(again)
    rid = doc.tag_clip_id(again, doc.alloc_clip_id())
    if "lane" in el.attrib:
        again.attrib["offset"] = (RationalTime.parse(el.attrib.get("offset", "0s")) + clip.duration).to_fcpxml()
    clip.parent.insert(list(clip.parent).index(el) + 1, again)
    doc.recalculate_spine()
    sel = f"id:{rid}"
    set_speed(doc, sel, speed, quality="optical-flow")
    if look:
        apply_look(doc, sel, look, sfx=False)
    done = resolve_one(doc.sequence, sel, frame_duration=fd)
    title = add_title(doc, text, at_time=done.timeline_offset, duration=done.duration, style=style) if text else None
    return {
        "id": rid,
        "title_id": title["id"] if title else None,
        "timeline_offset": done.timeline_offset.to_fcpxml(),
        "duration": done.duration.to_fcpxml(),
        "sfx": _sound(doc, sfx_query, done.timeline_offset),
    }


def counter(
    doc: FCPDocument,
    to_value: float,
    *,
    at_time: TimeLike,
    from_value: float = 0,
    duration: TimeLike = "2s",
    hold: TimeLike = "1s",
    label: str | None = None,
    prefix: str = "",
    suffix: str = "",
    decimals: int = 0,
    acceleration: float = 3.0,
    style: str = "counter",
    position: tuple[float, float] | None = None,
    tick_sfx: str | None = "tick",
    end_sfx: str | None = "impact",
) -> dict[str, Any]:
    """A number that races from one value to another, then lands with a hit.

    ``acceleration`` above 1 starts slow and explodes at the end; 1 is steady.
    """
    fd = doc.frame_duration
    begin, run, rest = _time(doc, at_time), _time(doc, duration), _time(doc, hold)
    if run.value <= 0:
        raise ValueError("duration must be positive")
    # About 15 changes a second reads as motion without filling the timeline.
    steps = max(4, min(40, int(run.to_seconds() * 15)))
    lane = doc.free_lane_between(begin, begin + run + rest, first=2)

    def fmt(v: float) -> str:
        return f"{prefix}{v:,.{decimals}f}{suffix}"

    ids: list[str] = []
    edges = [(begin + RationalTime.from_seconds(run.to_seconds() * i / steps)).snap_to_frame(fd) for i in range(steps + 1)]
    shown = ""
    for i in range(steps):
        text = fmt(from_value + (to_value - from_value) * (i / steps) ** acceleration)
        if edges[i + 1].value <= edges[i].value:
            continue
        if text == shown and ids:
            last = resolve_one(doc.sequence, f"id:{ids[-1]}", frame_duration=fd)
            last.element.attrib["duration"] = (last.duration + (edges[i + 1] - edges[i])).to_fcpxml()
            continue
        shown = text
        ids.append(add_title(doc, text, at_time=edges[i], duration=edges[i + 1] - edges[i], style=style, lane=lane, position=position, animation="none")["id"])
    land = add_title(doc, fmt(to_value), at_time=edges[-1], duration=max(rest, fd * 6), style=style, lane=lane, position=position, animation="slam")
    if label:
        h = doc.canvas_size[1]
        px, py = position or (0.0, 0.0)
        add_title(doc, label, at_time=begin, duration=run + rest, style=f"{style}-label", position=(px, py + h * 0.13))
    if tick_sfx:
        # One tick on each of a few evenly spaced changes keeps it audible, not noisy.
        for i in range(0, steps, max(1, steps // 8)):
            add_sfx(doc, tick_sfx, at_time=edges[i])
    return {"ids": ids + [land["id"]], "lane": lane, "lands_at": edges[-1].to_fcpxml(), "sfx": _sound(doc, end_sfx, edges[-1])}


def card_stack(
    doc: FCPDocument,
    media: list[str],
    *,
    at_time: TimeLike,
    every: TimeLike = "0.35s",
    hold: TimeLike = "1.5s",
    scale: float = 0.45,
    spread: float = 0.55,
    tilt: float = 6.0,
    background: str | None = None,
    sfx_query: str | None = "pop",
    seed: int = 7,
) -> dict[str, Any]:
    """Pile up screenshots, comments, or tweets one after another at slight angles."""
    if not media:
        raise FcpCliError("card stack needs at least one image")
    fd = doc.frame_duration
    begin, gap, rest = _time(doc, at_time), _time(doc, every), _time(doc, hold)
    end = begin + RationalTime(gap.value * (len(media) - 1)) + rest
    rng = random.Random(seed)
    w, h = doc.canvas_size
    ids: list[str] = []
    if background:
        back = solid_element(doc, background, end - begin, f"Backdrop ({background})")
        connect_element(doc, back, begin, None)
    lane = doc.free_lane_between(begin, end, first=1)
    for i, item in enumerate(media):
        t = begin + RationalTime(gap.value * i)
        # Alternate sides and move down the frame so every card stays readable.
        x = (-1 if i % 2 else 1) * w * spread * rng.uniform(0.12, 0.42) if i else 0.0
        y = h * spread * (0.45 - 0.9 * ((i + 0.5) / len(media))) if len(media) > 1 else 0.0
        ov = overlay_clip(
            doc, item, at_time=t, duration=end - t, lane=lane + i, scale=scale,
            position=(x, y), rotation=round(rng.uniform(-tilt, tilt), 2),
        )
        apply_pop_in(doc, f"id:{ov['id']}", duration=0.18, final_scale=scale, start_scale=scale * 0.3)
        if sfx_query:
            add_sfx(doc, sfx_query, at_time=t)
        ids.append(ov["id"])
    return {"ids": ids, "lanes": [lane, lane + len(media) - 1], "timeline_offset": begin.to_fcpxml(), "duration": (end - begin).to_fcpxml()}


def smash_zoom(
    doc: FCPDocument,
    selector: str,
    *,
    at_rel: TimeLike = "0s",
    focus: tuple[float, float] = (0.5, 0.4),
    steps: list[float] | None = None,
    step_dur: float = 0.45,
    sfx_query: str | None = "boom",
) -> dict[str, Any]:
    """Stepped zoom onto a face or detail with a hit on every jump."""
    res = apply_smash_zoom(doc, selector, at_rel=at_rel, focus=focus, steps=steps, step_dur=step_dur)
    if sfx_query:
        for t in res["hit_times"]:
            add_sfx(doc, sfx_query, at_time=t)
    return res


def dramatic_zoom(
    doc: FCPDocument,
    selector: str,
    *,
    at_rel: TimeLike | None = None,
    duration: TimeLike | None = None,
    focus: tuple[float, float] = (0.5, 0.45),
    scale: float = 1.6,
    look: str | None = "sad",
    text: str | None = None,
    style: str = "caption",
    sfx_query: str | None = "sad",
    cut_music: bool = True,
) -> dict[str, Any]:
    """Slow push-in, black and white, music gone: mock tragedy."""
    fd = doc.frame_duration
    if at_rel is not None or duration is not None:
        selector = isolate_range(doc, selector, at_rel, duration)
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    apply_zoom_to(doc, selector, focus=focus, scale=scale, zoom_dur=clip.duration.to_seconds())
    if look:
        apply_look(doc, selector, look, sfx=False)
    silenced = None
    if cut_music:
        try:
            silenced = drop_music(doc, clip.timeline_offset, clip.duration)["silenced"]
        except FcpCliError as exc:
            if exc.code != "no_music":
                raise
    title = add_title(doc, text, at_time=clip.timeline_offset, duration=clip.duration, style=style) if text else None
    return {
        "id": clip.clip_id,
        "title_id": title["id"] if title else None,
        "timeline_offset": clip.timeline_offset.to_fcpxml(),
        "duration": clip.duration.to_fcpxml(),
        "music_cut": silenced,
        "sfx": _sound(doc, sfx_query, clip.timeline_offset),
    }


CALLOUTS = ("arrow", "ring", "box")


def callout(
    doc: FCPDocument,
    point: tuple[float, float],
    *,
    at_time: TimeLike,
    duration: TimeLike = "1.5s",
    kind: str = "arrow",
    angle: float = 225.0,
    size: float = 0.22,
    color: str = "red",
    text: str | None = None,
    style: str = "label",
    poke: bool = True,
    sfx_query: str | None = "pop",
    lane: int | None = None,
) -> dict[str, Any]:
    """Point at something on screen with an arrow, ring, or box, plus optional text.

    ``point`` is the target, 0..1 from the top left. ``angle`` is the direction the
    arrow points, in degrees counterclockwise from right (225 = down and to the
    left). ``size`` is a share of the frame height.
    """
    if kind not in CALLOUTS:
        raise FcpCliError(f"Unknown callout {kind!r}", hint=f"Use one of: {', '.join(CALLOUTS)}")
    if not all(0 <= v <= 1 for v in point):
        raise FcpCliError(f"point must be 0..1 from the top left, got {point[0]:g},{point[1]:g}", code="point_out_of_range")
    fd = doc.frame_duration
    begin, dur = _time(doc, at_time), _time(doc, duration)
    w, h = doc.canvas_size
    tag = "".join(f"{c:02x}" for c in pngdraw.parse_color(color))
    if kind == "arrow":
        (aw, ah), data = pngdraw.ARROW_SIZE, pngdraw.arrow(color)
    elif kind == "ring":
        aw = ah = 320
        data = pngdraw.ring(aw, 20, color)
    else:
        aw, ah = 480, 270
        data = pngdraw.box(aw, ah, 12, color)
    asset = doc.add_generated_png(f"{kind}-{tag}.png", data, aw, ah)
    # Stills are fitted to the frame first, so undo that to reach the wanted size.
    fit = min(w / aw, h / ah)
    want = size * h
    scale = want / ((aw if kind == "arrow" else ah) * fit)
    tx, ty = (point[0] - 0.5) * w, (0.5 - point[1]) * h
    ux, uy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    cx, cy = (tx - ux * want / 2, ty - uy * want / 2) if kind == "arrow" else (tx, ty)

    el = ET.Element("video", {"ref": asset, "name": f"Callout ({kind})", "offset": "0s", "start": "0s", "duration": dur.to_fcpxml()})
    tr = ET.SubElement(el, "adjust-transform", {"position": position_attr(doc, (cx, cy)), "scale": f"{num(scale)} {num(scale)}"})
    if kind == "arrow":
        tr.attrib["rotation"] = num(angle if angle <= 180 else angle - 360)
    doc.tag_clip_id(el)
    connect_element(doc, el, begin, lane, first_lane=2)
    cid = doc.get_clip_id(el)
    apply_pop_in(doc, f"id:{cid}", duration=0.2, final_scale=scale)
    if poke and kind == "arrow" and dur.to_seconds() > 0.6:
        back = want * 0.12
        pts, t, far = [], 0.2, False
        while t < dur.to_seconds():
            spot = (cx - ux * back, cy - uy * back) if far else (cx, cy)
            pts.append((RationalTime.from_seconds(t).snap_to_frame(fd), px_to_pct(doc, spot), "ease"))
            t, far = t + 0.22, not far
        write_curve(tr, "position", pts)
    title = None
    if text:
        if kind == "arrow":
            # Start past the tail at its furthest poke, then far enough for the text to clear it.
            letters = float(resolve_text_style(doc, style, {})["font_size"]) * h / 1080
            half_w, half_h = len(text) * 0.27 * letters + 0.03 * h, 0.6 * letters + 0.03 * h
            reach = want * 1.12 + min(half_w / max(abs(ux), 1e-6), half_h / max(abs(uy), 1e-6))
            off = (-ux * reach, -uy * reach)
        else:
            off = (0.0, -(want / 2 + h * 0.06))
        lim_x, lim_y = w * 0.40, h * 0.44
        spot = (max(-lim_x, min(lim_x, tx + off[0])), max(-lim_y, min(lim_y, ty + off[1])))
        title = add_title(doc, text, at_time=begin, duration=dur, style=style, position=spot)
    return {
        "id": cid,
        "title_id": title["id"] if title else None,
        "timeline_offset": begin.to_fcpxml(),
        "duration": dur.to_fcpxml(),
        "sfx": _sound(doc, sfx_query, begin),
    }


def meme(
    doc: FCPDocument,
    media_path: str | Path,
    *,
    at_time: TimeLike,
    duration: TimeLike | None = None,
    in_time: TimeLike | None = None,
    layout: str = "center",
    position: tuple[float, float] | None = None,
    scale: float | None = None,
    text: str | None = None,
    style: str = "caption",
    keep_audio: bool | None = None,
    volume_db: float = -8.0,
    sfx_query: str | None = "pop",
    motion: str = "pop-in",
) -> dict[str, Any]:
    """Drop in a meme image, GIF-style clip, or reaction video.

    ``layout``: ``center``, ``left``, ``right``, ``corner`` (small, top right), or
    ``full``; ``position`` puts it exactly beside the thing it reacts to. A meme video keeps its own sound unless ``keep_audio`` is false.
    """
    places = {"center": (0.0, 0.0, 0.6), "left": (-0.27, 0.0, 0.45), "right": (0.27, 0.0, 0.45), "corner": (0.33, 0.3, 0.3), "full": (0.0, 0.0, 1.0)}
    if layout not in places:
        raise FcpCliError(f"Unknown meme layout {layout!r}", hint=f"Use one of: {', '.join(places)}")
    fx, fy, default_scale = places[layout]
    sc = scale if scale is not None else default_scale
    info = probe_media(media_path)
    has_sound = info.has_audio and keep_audio is not False
    w, h = doc.canvas_size
    ov = overlay_clip(
        doc, media_path, at_time=at_time, in_time=in_time,
        duration=duration if duration is not None else ("1.5s" if info.is_still else None),
        position=position or (fx * w, fy * h), scale=sc, mute_audio=not has_sound,
        audio_role="effects" if has_sound else None, volume_db=volume_db if has_sound else None,
    )
    if layout != "full" or motion != "pop-in":
        from fcp_cli.ops.look_ops import enter_with

        enter_with(doc, f"id:{ov['id']}", motion, sc)
    title = add_title(doc, text, at_time=at_time, duration=ov["duration"], style=style) if text else None
    # The meme's own sound replaces the entrance sound.
    sound = None if has_sound else _sound(doc, sfx_query, _time(doc, at_time))
    return {**ov, "title_id": title["id"] if title else None, "sfx": sound}
