"""Named looks (stacks of effects) and framing layouts."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli import profiles
from fcp_cli.core.document import FCPDocument, is_silent, silence
from fcp_cli.core.errors import FcpCliError, NotFoundError
from fcp_cli.core.geometry import check_region, num, source_size
from fcp_cli.core.pngdraw import parse_color, solid
from fcp_cli.core.selectors import ResolvedClip, collect_clips, resolve_one, resolve_selector
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.audio_ops import add_audio_effect, add_sfx
from fcp_cli.ops.effects_ops import add_video_effect, connect_element, solid_element
from fcp_cli.ops.motion_ops import apply_drift, apply_pop_in, apply_slide, apply_zoom, set_transform
from fcp_cli.ops.timeline_ops import isolate_range, overlay_clip
from fcp_cli.ops.title_ops import add_title


def _each_picture(doc: FCPDocument, selector: str) -> list[str]:
    """Selectors of the pictures a selection covers, or nothing when it is a single clip."""
    found = resolve_selector(doc.sequence, selector, frame_duration=doc.frame_duration)
    if len(found) < 2:
        return []
    return [f"id:{c.clip_id}" for c in found if c.clip_id and c.element.tag in ("asset-clip", "video", "ref-clip") and c.element.attrib.get("srcEnable") != "audio"]


def apply_look(
    doc: FCPDocument,
    selector: str,
    look: str,
    *,
    at_rel: TimeLike | None = None,
    duration: TimeLike | None = None,
    sfx: bool = True,
) -> dict[str, Any]:
    """Apply a named look such as ``flashback``, ``vhs``, ``deep-fried``, or ``glitch``.

    With ``at_rel``/``duration`` only that part of the clip changes: the clip is cut
    around it first. Effects that are not installed are reported, not fatal.
    A selection of several clips gets the look on each, and its sound once.
    """
    spec = profiles.active().named("looks", look, "look")
    if at_rel is None and duration is None and (many := _each_picture(doc, selector)):
        parts = [apply_look(doc, s, look, sfx=sfx and i == 0) for i, s in enumerate(many)]
        return {**parts[0], "ids": [p["id"] for p in parts]}
    fd = doc.frame_duration
    if at_rel is not None or duration is not None:
        selector = isolate_range(doc, selector, at_rel, duration)
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    applied: list[str] = []
    missing: list[str] = []
    for fx in spec.get("effects", []):
        fx = {"name": fx} if isinstance(fx, str) else fx
        for cand in [fx["name"], *fx.get("or", [])]:
            try:
                res = add_video_effect(doc, selector, cand, params=fx.get("params"))
            except NotFoundError:
                continue
            applied.append(str(res.get("effect", cand)))
            break
        else:
            missing.append(fx["name"])
    if clip.element.tag == "asset-clip" and not is_silent(clip.element):
        for fx in spec.get("audio", []):
            try:
                add_audio_effect(doc, selector, fx)
                applied.append(f"audio:{fx}")
            except NotFoundError:
                missing.append(f"audio:{fx}")
    if spec.get("effects") and not applied:
        raise NotFoundError(f"None of the effects in look {look!r} are installed: {', '.join(missing)}", code="effects_missing")
    cue = spec.get("sfx") if sfx else None
    sound = add_sfx(doc, cue, at_time=clip.timeline_offset)["name"] if cue else None
    out: dict[str, Any] = {"id": clip.clip_id, "look": look, "applied": applied, "sfx": sound}
    if missing:
        out["missing"] = missing
    return out


def blur_background(
    doc: FCPDocument,
    selector: str,
    *,
    zoom: float = 1.15,
    dim: float = 0.55,
) -> dict[str, Any]:
    """Fill the empty bars around a clip with a blurred, dimmed copy of itself.

    The usual way to put horizontal gameplay into a vertical video.
    """
    if many := _each_picture(doc, selector):
        parts = [blur_background(doc, s, zoom=zoom, dim=dim) for s in many]
        return {**parts[0], "ids": [p["id"] for p in parts]}
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    el = clip.element
    if el.tag not in ("asset-clip", "video"):
        raise FcpCliError(f"Background blur needs a media clip, not <{el.tag}>")
    bg = ET.Element(el.tag, {k: v for k, v in el.attrib.items() if k in ("ref", "name", "start", "duration", "tcFormat", "format")})
    bg.attrib["name"] = f"{clip.name} (background)"
    if bg.tag == "asset-clip":
        silence(bg)
    tm = el.find("timeMap")
    if tm is not None:
        bg.append(copy.deepcopy(tm))
    ET.SubElement(bg, "adjust-conform", {"type": "fill"})
    ET.SubElement(bg, "adjust-transform", {"scale": f"{num(zoom)} {num(zoom)}"})
    ET.SubElement(bg, "adjust-blend", {"amount": num(dim)})
    doc.tag_clip_id(bg)
    if clip.lane > 0:
        lane = doc.lift(el)
    else:
        lane = doc.free_lane_between(clip.timeline_offset, clip.timeline_offset + clip.duration, first=clip.lane - 1)
    _, used = connect_element(doc, bg, clip.timeline_offset, lane)
    bid = doc.get_clip_id(bg)
    add_video_effect(doc, f"id:{bid}", "gaussian-blur")
    return {"id": bid, "for": clip.clip_id, "lane": used}


ENTRANCES = ("none", "pop-in", "slide-left", "slide-right", "slide-top", "slide-bottom", "zoom-in", "zoom-out")


def enter_with(doc: FCPDocument, selector: str, motion: str | None, scale: float = 1.0) -> None:
    """Play a named entrance on a clip that is already placed."""
    if not motion or motion == "none":
        return
    if motion not in ENTRANCES:
        raise FcpCliError(f"Unknown entrance {motion!r}", code="unknown_motion", hint=f"Use one of: {', '.join(ENTRANCES)}")
    if motion == "pop-in":
        apply_pop_in(doc, selector, final_scale=scale)
    elif motion == "zoom-in":
        apply_zoom(doc, selector, start_scale=scale, end_scale=scale * 1.12)
    elif motion == "zoom-out":
        apply_zoom(doc, selector, start_scale=scale * 1.12, end_scale=scale)
    else:
        apply_slide(doc, selector, direction=motion.split("-", 1)[1], mode="in")


def compare(
    doc: FCPDocument,
    media: list[Any],
    *,
    at_time: TimeLike,
    duration: TimeLike = "4s",
    labels: list[str] | None = None,
    background: str = "black",
    height: float = 0.68,
    gap: float = 0.05,
    style: str = "label",
) -> dict[str, Any]:
    """Show two to four clips side by side on a plain background, each with a label above it.

    Each clip keeps its shape and is cropped from its middle to fit its column.
    """
    if not 2 <= len(media) <= 4:
        raise FcpCliError(f"A comparison needs 2 to 4 clips, got {len(media)}")
    if labels and len(labels) != len(media):
        raise FcpCliError(f"Give one label per clip: {len(media)} clips, {len(labels)} labels")
    w, h = doc.canvas_size
    fd = doc.frame_duration
    begin = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    back = solid_element(doc, background, dur, f"Backdrop ({background})")
    _, lane = connect_element(doc, back, begin, None)
    n = len(media)

    def layer() -> int:
        return doc.free_lane_between(begin, begin + dur, first=lane + 1)

    margin = 0.08 * w
    column = (w - 2 * margin - (n - 1) * gap * w) / n
    ids, panels = [], []
    for i, item in enumerate(media):
        spec = dict(item) if isinstance(item, dict) else {"file": item}
        x = -w / 2 + margin + column / 2 + i * (column + gap * w)
        ov = overlay_clip(doc, spec["file"], at_time=begin, duration=dur, in_time=spec.get("in"), lane=layer())
        el = resolve_one(doc.sequence, f"id:{ov['id']}", frame_duration=fd).element
        sw, sh = source_size(doc, el)
        # At scale 1 Final Cut Pro fits the source inside the frame.
        fit = min(w / sw, h / sh)
        left, top, right, bottom = check_region(spec.get("region") or (0, 0, 1, 1))
        part = (bottom - top) * sh * fit
        shown_h = height * h if spec.get("region") else min(height * h, part)
        scale = shown_h / part
        whole_w, whole_h = sw * fit * scale, sh * fit * scale
        cut = max(0.0, ((right - left) * whole_w - column) / 2) / whole_w
        left, right = left + cut, right - cut
        # Trimming leaves the clip centered on its full picture, so shift the visible part into place.
        spot = (x - ((left + right) / 2 - 0.5) * whole_w, ((top + bottom) / 2 - 0.5) * whole_h)
        set_transform(doc, f"id:{ov['id']}", position=spot, scale=scale, crop_mode="trim", crop_rect=(left * 100, top * 100, (1 - right) * 100, (1 - bottom) * 100))
        ids.append(ov["id"])
        panels.append({"id": ov["id"], "x": round(x, 1), "width": round((right - left) * whole_w, 1), "height": round(shown_h, 1)})
        if labels:
            add_title(doc, labels[i], at_time=begin, duration=dur, style=style, position=(x, height * h / 2 + 0.05 * h), lane=layer())
    return {"id": ids[0], "ids": ids, "panels": panels, "backdrop_id": doc.get_clip_id(back), "timeline_offset": begin.to_fcpxml(), "duration": dur.to_fcpxml()}


def add_card(
    doc: FCPDocument,
    media_path: str | Path,
    *,
    at_time: TimeLike,
    duration: TimeLike = "2s",
    in_time: TimeLike | None = None,
    background: str = "black",
    scale: float = 0.65,
    rotation: float | None = None,
    motion: str = "none",
    drift: bool = True,
    sfx_query: str | None = None,
    lane: int | None = None,
    region: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Show an image or clip framed on a plain background, covering the whole screen.

    Good for reaction memes, code snippets, editor panels, and documentation.
    """
    fd = doc.frame_duration
    begin = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    if dur.value <= 0:
        raise ValueError(f"Duration must be positive, got {dur}")
    low = lane if lane is not None else doc.free_lane_between(begin, begin + dur, first=1)
    back = solid_element(doc, background, dur, f"Backdrop ({background})")
    connect_element(doc, back, begin, low)
    top = doc.free_lane_between(begin, begin + dur, first=low + 1)
    ov = overlay_clip(doc, media_path, at_time=begin, duration=dur, in_time=in_time, lane=top, scale=scale, rotation=rotation, region=region)
    sel = f"id:{ov['id']}"
    enter_with(doc, sel, motion, scale)
    if drift and not motion.startswith("zoom"):
        apply_drift(doc, sel, scale_delta=0.03 * scale, dx=0, dy=0)
    sound = add_sfx(doc, sfx_query, at_time=begin)["name"] if sfx_query else None
    return {
        "id": ov["id"],
        "backdrop_id": doc.get_clip_id(back),
        "lanes": [low, top],
        "timeline_offset": begin.to_fcpxml(),
        "duration": dur.to_fcpxml(),
        "sfx": sound,
    }


def _pictures(doc: FCPDocument, begin: RationalTime, end: RationalTime) -> list[ResolvedClip]:
    """Every clip with a picture that is on screen at some moment between two timeline times."""
    found = []
    for c in collect_clips(doc.sequence):
        asset = doc.get_asset(c.element.attrib.get("ref", "")) if c.element.tag in ("asset-clip", "video") else None
        if asset is None or asset.attrib.get("hasVideo") != "1" or c.element.attrib.get("srcEnable") == "audio":
            continue
        if c.timeline_offset.value < end.value and (c.timeline_offset + c.duration).value > begin.value:
            found.append(c)
    return found


def _silent_copy(doc: FCPDocument, clip: ResolvedClip, begin: RationalTime, dur: RationalTime) -> ET.Element:
    """The part of a clip's picture from ``begin`` on, framed and timed as it is in the original."""
    el = ET.Element(clip.element.tag, {k: v for k, v in clip.element.attrib.items() if k in ("ref", "name", "tcFormat", "format")})
    el.attrib.update(start=(clip.start + (begin - clip.timeline_offset)).to_fcpxml(), duration=dur.to_fcpxml())
    el.extend(copy.deepcopy(c) for c in clip.element if c.tag in ("timeMap", "adjust-conform", "adjust-crop", "adjust-transform"))
    if el.tag == "asset-clip":
        silence(el)
    doc.tag_clip_id(el)
    return el


def add_pane(
    doc: FCPDocument,
    media_path: str | Path,
    *,
    at_time: TimeLike,
    duration: TimeLike = "4s",
    in_time: TimeLike | None = None,
    behind: str | Path | None = None,
    behind_in: TimeLike | None = None,
    color: str = "white",
    scale: float = 0.7,
    padding: float = 0.03,
    position: tuple[float, float] = (0.0, 0.0),
    dim: float = 0.7,
    blur: float = 50.0,
    motion: str = "none",
    region: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Show an image or clip in a plain pane, over footage that is blurred and dimmed.

    Good for documents, prompts, and diagrams in a video that otherwise shows gameplay.
    Without ``behind`` the shot already on screen is blurred.
    """
    fd = doc.frame_duration
    begin = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    if dur.value <= 0:
        raise ValueError(f"Duration must be positive, got {dur}")
    w, h = doc.canvas_size

    end = begin + dur
    shots = _pictures(doc, begin, end)

    def layer(first: int) -> int:
        return doc.free_lane_between(begin, end, first=first)

    black = layer(max([0, *(c.lane for c in shots)]) + 1)
    if behind is None:
        whole = [c for c in shots if c.timeline_offset.value <= begin.value and (c.timeline_offset + c.duration).value >= end.value]
        if not whole:
            raise FcpCliError(
                "No single shot is on screen for as long as the pane",
                code="nothing_behind",
                hint="Name the footage to blur with behind, or keep the pane within one shot",
            )
        game = _silent_copy(doc, max(whole, key=lambda c: c.lane), begin, dur)
        connect_element(doc, game, begin, layer(black + 1))
        game_id = doc.get_clip_id(game)
    else:
        # A little larger than the frame, so the blur has no soft edge inside it.
        game_id = overlay_clip(doc, behind, at_time=begin, duration=dur, in_time=behind_in, lane=layer(black + 1), scale=1.08, conform="fill")["id"]
    connect_element(doc, solid_element(doc, "black", dur, "Backdrop (black)"), begin, black)
    set_transform(doc, f"id:{game_id}", opacity=dim)
    add_video_effect(doc, f"id:{game_id}", "gaussian-blur", params={"Amount": num(blur)})

    low = layer(black + 1)
    ov = overlay_clip(doc, media_path, at_time=begin, duration=dur, in_time=in_time, lane=layer(low + 1), scale=scale, position=position, region=region)
    sw, sh = source_size(doc, resolve_one(doc.sequence, f"id:{ov['id']}", frame_duration=fd).element)
    fit = min(w / sw, h / sh)
    shown = (w, h) if region else (sw * fit, sh * fit)
    edge = 2 * padding * h
    pw, ph = round(shown[0] * scale + edge), round(shown[1] * scale + edge)
    r, g, b = parse_color(color)
    asset = doc.add_generated_png(f"solid-{r:02x}{g:02x}{b:02x}-{pw}x{ph}.png", solid(pw, ph, color), pw, ph)
    pane = ET.Element("video", {"ref": asset, "name": f"Pane ({color})", "offset": "0s", "start": "0s", "duration": dur.to_fcpxml()})
    doc.tag_clip_id(pane)
    connect_element(doc, pane, begin, low)
    pane_id = doc.get_clip_id(pane)
    set_transform(doc, f"id:{pane_id}", position=position, conform="none")
    for part, size in ((pane_id, 1.0), (ov["id"], scale)):
        enter_with(doc, f"id:{part}", motion, size)
    return {"id": ov["id"], "pane_id": pane_id, "behind_id": game_id, "timeline_offset": begin.to_fcpxml(), "duration": dur.to_fcpxml()}
