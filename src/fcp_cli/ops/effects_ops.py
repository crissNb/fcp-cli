"""Video effects, masks, transitions, generators, and viral flash-frame overlays."""

from __future__ import annotations

import re
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.catalog.registry import get_registry
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, NotFoundError
from fcp_cli.core.geometry import num, write_curve
from fcp_cli.core.pngdraw import color_attr, parse_color, solid
from fcp_cli.core.selectors import CLIP_TAGS, resolve_one
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.timeline_ops import find_anchor_parent

def add_video_effect(
    doc: FCPDocument,
    selector: str,
    effect_query: str,
    *,
    params: dict[str, Any] | None = None,
    keyframed_params: dict[str, list[tuple[TimeLike, str]]] | None = None,
    enabled: bool = True,
    name_override: str | None = None,
) -> dict[str, Any]:
    """Attach a video filter effect (FxPlug or Motion ``.moef``) to a clip."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    entry = get_registry().resolve("video", effect_query)
    eff_id = doc.get_or_create_effect(entry.name, entry.uid)

    attrs: dict[str, str] = {
        "ref": eff_id,
        "name": entry.name,
        "enabled": "1" if enabled else "0",
    }
    if name_override:
        attrs["nameOverride"] = name_override
    fv = ET.SubElement(clip.element, "filter-video", attrs)

    if params:
        for k, v in params.items():
            ET.SubElement(fv, "param", {"name": str(k), "key": str(k), "value": str(v)})

    if keyframed_params:
        for k, pts in keyframed_params.items():
            p_el = ET.SubElement(fv, "param", {"name": str(k), "key": str(k)})
            ka = ET.SubElement(p_el, "keyframeAnimation")
            for raw_t, val in pts:
                local_t = (clip.start + RationalTime.parse(raw_t, frame_duration=fd)).snap_to_frame(fd)
                ET.SubElement(ka, "keyframe", {"time": local_t.to_fcpxml(), "value": str(val), "interp": "linear", "curve": "smooth"})

    return {"id": clip.clip_id, "clip": clip.name, "effect": entry.name, "uid": entry.uid}


def add_masked_video_effect(
    doc: FCPDocument,
    selector: str,
    effect_query: str,
    *,
    mask_name: str = "Shape Mask",
    mask_params: dict[str, Any] | None = None,
    effect_params: dict[str, Any] | None = None,
    inverted: bool = False,
) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    entry = get_registry().resolve("video", effect_query)
    eff_id = doc.get_or_create_effect(entry.name, entry.uid)

    mask_wrap = ET.SubElement(
        clip.element,
        "filter-video-mask",
        {"enabled": "1", "inverted": "1" if inverted else "0"},
    )
    ms = ET.SubElement(mask_wrap, "mask-shape", {"name": mask_name, "enabled": "1", "blendMode": "add"})
    if mask_params:
        for k, v in mask_params.items():
            ET.SubElement(ms, "param", {"name": str(k), "key": str(k), "value": str(v)})
    fv = ET.SubElement(mask_wrap, "filter-video", {"ref": eff_id, "name": entry.name, "enabled": "1"})
    if effect_params:
        for k, v in effect_params.items():
            ET.SubElement(fv, "param", {"name": str(k), "key": str(k), "value": str(v)})
    return {"id": clip.clip_id, "clip": clip.name, "effect": entry.name, "masked": True, "inverted": inverted}


def remove_video_effect(doc: FCPDocument, selector: str, effect_name: str) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    needle = effect_name.strip().lower()
    removed = 0
    for fv in list(clip.element.findall("filter-video")):
        if needle in fv.attrib.get("name", "").lower() or needle == fv.attrib.get("nameOverride", "").lower():
            clip.element.remove(fv)
            removed += 1
    return {"clip": clip.name, "removed": removed}


def toggle_video_effect(doc: FCPDocument, selector: str, effect_name: str, enabled: bool = True) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    needle = effect_name.strip().lower()
    count = 0
    for fv in clip.element.findall("filter-video"):
        if needle in fv.attrib.get("name", "").lower():
            fv.attrib["enabled"] = "1" if enabled else "0"
            count += 1
    return {"clip": clip.name, "updated": count, "enabled": enabled}


def list_clip_effects(doc: FCPDocument, selector: str) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    vfx = [
        {"name": f.attrib.get("name", ""), "enabled": f.attrib.get("enabled", "1") != "0", "ref": f.attrib.get("ref", "")}
        for f in clip.element.findall("filter-video")
    ]
    afx = [
        {"name": f.attrib.get("name", ""), "enabled": f.attrib.get("enabled", "1") != "0", "ref": f.attrib.get("ref", "")}
        for f in clip.element.findall("filter-audio")
    ]
    return {"id": clip.clip_id, "clip": clip.name, "video_effects": vfx, "audio_effects": afx}


def _cut_after(doc: FCPDocument, after: str | int) -> tuple[list[ET.Element], int]:
    """Main-storyline clips, and the position of the one named by index or selector."""
    clips = [c for c in list(doc.spine) if c.tag in CLIP_TAGS]
    if isinstance(after, int) or re.fullmatch(r"-?\d+", str(after).strip()):
        index = int(after)
        index = index + len(clips) if index < 0 else index
        if not 0 <= index < len(clips):
            raise NotFoundError(f"There is no main-storyline clip {after}; there are {len(clips)}, counted from 0", code="selector_no_match")
        return clips, index
    found = resolve_one(doc.sequence, after, frame_duration=doc.frame_duration)
    if found.element not in clips:
        raise FcpCliError(
            f"{after} is not on the main storyline",
            code="not_on_main_storyline",
            hint="Transitions between connected shots need a storyline: fcp-cli clip storyline",
        )
    return clips, clips.index(found.element)


def add_transition(
    doc: FCPDocument,
    after_clip_index: str | int,
    transition_query: str = "cross-dissolve",
    *,
    duration: TimeLike = "0.5s",
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Insert a centered ``<transition>`` after spine clip ``after_clip_index``.

    Automatically checks adjacent clip media handles and trims overlapping frames
    only if handles are insufficient to keep the timeline clean.
    """
    fd = doc.frame_duration
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    if dur.value <= 0:
        raise ValueError(f"Transition duration must be positive, got {dur}")
    half = dur / 2
    assert isinstance(half, RationalTime)

    spine = doc.spine
    spine_clips, after_clip_index = _cut_after(doc, after_clip_index)

    left_el = spine_clips[after_clip_index]
    left_pos = list(spine).index(left_el)

    # Remove existing transition at this boundary if present
    if left_pos + 1 < len(spine) and list(spine)[left_pos + 1].tag == "transition":
        spine.remove(list(spine)[left_pos + 1])

    handles_adjusted = {"left": "0s", "right": "0s"}
    if after_clip_index + 1 < len(spine_clips):
        right_el = spine_clips[after_clip_index + 1]
        # Check trailing handle on left clip
        if left_el.tag == "asset-clip" and left_el.find("timeMap") is None:
            l_asset = doc.get_asset(left_el.attrib.get("ref", ""))
            if l_asset is not None and l_asset.attrib.get("duration"):
                l_asset_dur = RationalTime.parse(l_asset.attrib["duration"])
                l_start = RationalTime.parse(left_el.attrib.get("start", "0s"))
                l_dur = RationalTime.parse(left_el.attrib.get("duration", "0s"))
                if l_asset_dur.value > 0:
                    trailing = l_asset_dur - (l_start + l_dur)
                    if trailing.value < half.value and l_dur.value > dur.value:
                        short = (half - trailing).snap_to_frame(fd)
                        left_el.attrib["duration"] = (l_dur - short).to_fcpxml()
                        handles_adjusted["left"] = short.to_fcpxml()
        # Check leading handle on right clip
        if right_el.tag == "asset-clip" and right_el.find("timeMap") is None:
            r_asset = doc.get_asset(right_el.attrib.get("ref", ""))
            if r_asset is not None and r_asset.attrib.get("duration"):
                r_asset_dur = RationalTime.parse(r_asset.attrib["duration"])
                r_start = RationalTime.parse(right_el.attrib.get("start", "0s"))
                r_dur = RationalTime.parse(right_el.attrib.get("duration", "0s"))
                if r_asset_dur.value > 0 and r_start.value < half.value and r_dur.value > dur.value:
                    short = (half - r_start).snap_to_frame(fd)
                    right_el.attrib["start"] = (r_start + short).to_fcpxml()
                    right_el.attrib["duration"] = (r_dur - short).to_fcpxml()
                    handles_adjusted["right"] = short.to_fcpxml()

    entry = get_registry().resolve("transition", transition_query)
    eff_id = doc.get_or_create_effect(entry.name, entry.uid)

    trans = ET.Element("transition", {"name": entry.name, "offset": "0s", "duration": dur.to_fcpxml()})
    fv = ET.SubElement(trans, "filter-video", {"ref": eff_id, "name": entry.name})
    if params:
        for k, v in params.items():
            ET.SubElement(fv, "param", {"name": str(k), "key": str(k), "value": str(v)})

    spine.insert(left_pos + 1, trans)
    total = doc.recalculate_spine()
    return {
        "transition": entry.name,
        "uid": entry.uid,
        "after_index": after_clip_index,
        "offset": trans.attrib["offset"],
        "duration": trans.attrib["duration"],
        "handles_adjusted": handles_adjusted,
        "sequence_duration": total.to_fcpxml(),
    }


def remove_transition(doc: FCPDocument, after_clip_index: str | int) -> dict[str, Any]:
    spine = doc.spine
    spine_clips, after_clip_index = _cut_after(doc, after_clip_index)
    left_pos = list(spine).index(spine_clips[after_clip_index])
    removed = False
    if left_pos + 1 < len(spine) and list(spine)[left_pos + 1].tag == "transition":
        spine.remove(list(spine)[left_pos + 1])
        removed = True
    total = doc.recalculate_spine()
    return {"removed": removed, "sequence_duration": total.to_fcpxml()}


def add_generator(
    doc: FCPDocument,
    generator_query: str = "solid",
    *,
    at_time: TimeLike | None = None,
    duration: TimeLike = "2s",
    lane: int = 0,
    name: str | None = None,
    color: str | None = None,
    blend_mode: str | None = None,
    opacity: float | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fd = doc.frame_duration
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    entry = get_registry().resolve("generator", generator_query)
    if entry.name == "Custom" and color:
        el = solid_element(doc, color, dur, name or f"Solid ({color})")
        color = None
    else:
        eff_id = doc.get_or_create_effect(entry.name, entry.uid)
        el = ET.Element(
            "video",
            {
                "ref": eff_id,
                "name": name or entry.name,
                "offset": "0s",
                "start": "0s",
                "duration": dur.to_fcpxml(),
            },
        )
        doc.tag_clip_id(el)
    if color:
        ET.SubElement(el, "param", {"name": "Color", "key": "Color", "value": color_attr(color)})
    if params:
        for k, v in params.items():
            ET.SubElement(el, "param", {"name": str(k), "key": str(k), "value": str(v)})
    if opacity is not None or blend_mode is not None:
        bl_attrs: dict[str, str] = {"amount": f"{opacity:g}" if opacity is not None else "1.0"}
        if blend_mode:
            bl_attrs["mode"] = blend_mode
        ET.SubElement(el, "adjust-blend", bl_attrs)

    if lane == 0:
        doc.spine.append(el)
        total = doc.recalculate_spine()
        return {"id": doc.get_clip_id(el), "generator": entry.name, "lane": 0, "offset": el.attrib["offset"], "duration": dur.to_fcpxml(), "sequence_duration": total.to_fcpxml()}

    tl_t = RationalTime.parse(at_time or "0s", frame_duration=fd).snap_to_frame(fd)
    parent = find_anchor_parent(doc, tl_t)
    local_off = parent.start + (tl_t - parent.timeline_offset)
    if local_off.value < 0:
        local_off = RationalTime.zero()
    el.attrib["lane"] = str(lane)
    el.attrib["offset"] = local_off.to_fcpxml()
    parent.element.append(el)
    return {"id": doc.get_clip_id(el), "generator": entry.name, "lane": lane, "timeline_offset": tl_t.to_fcpxml(), "duration": dur.to_fcpxml()}


def solid_element(doc: FCPDocument, color: str, dur: RationalTime, name: str) -> ET.Element:
    """Full-frame colour as a generated image, so the colour is certain on every machine."""
    w, h = doc.canvas_size
    r, g, b = parse_color(color)
    asset = doc.add_generated_png(f"solid-{r:02x}{g:02x}{b:02x}-{w}x{h}.png", solid(w, h, color), w, h)
    el = ET.Element("video", {"ref": asset, "name": name, "offset": "0s", "start": "0s", "duration": dur.to_fcpxml()})
    doc.tag_clip_id(el)
    return el


def connect_element(
    doc: FCPDocument,
    el: ET.Element,
    at_time: TimeLike,
    lane: int | None,
    first_lane: int = 1,
) -> tuple[RationalTime, int]:
    """Attach a prepared element at a timeline time; picks a free lane when none is given."""
    fd = doc.frame_duration
    tl_t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    parent = find_anchor_parent(doc, tl_t)
    local_off = parent.start + (tl_t - parent.timeline_offset)
    if local_off.value < 0:
        local_off = RationalTime.zero()
    if lane is None:
        lane = doc.free_lane_between(tl_t, tl_t + RationalTime.parse(el.attrib["duration"]), first=first_lane)
    el.attrib["lane"] = str(lane)
    el.attrib["offset"] = local_off.snap_to_frame(fd).to_fcpxml()
    parent.element.append(el)
    return tl_t, lane


def add_solid(
    doc: FCPDocument,
    color: str = "black",
    *,
    at_time: TimeLike = "0s",
    duration: TimeLike = "2s",
    lane: int | None = None,
    opacity: float | None = None,
) -> dict[str, Any]:
    """Full-frame colour behind text, memes, or framed footage."""
    fd = doc.frame_duration
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    if dur.value <= 0:
        raise ValueError(f"Duration must be positive, got {dur}")
    el = solid_element(doc, color, dur, f"Solid ({color})")
    if opacity is not None:
        ET.SubElement(el, "adjust-blend", {"amount": num(opacity)})
    tl_t, used = connect_element(doc, el, at_time, lane)
    return {"id": doc.get_clip_id(el), "color": color, "lane": used, "timeline_offset": tl_t.to_fcpxml(), "duration": dur.to_fcpxml()}


def add_flash_frame(
    doc: FCPDocument,
    at_time: TimeLike,
    *,
    duration_frames: int = 3,
    color: str = "white",
    lane: int | None = None,
    peak_opacity: float = 0.85,
) -> dict[str, Any]:
    """Impact flash: a colour that appears at full strength and fades within a few frames."""
    fd = doc.frame_duration
    dur = fd * max(2, duration_frames)
    el = solid_element(doc, color, dur, f"Flash ({color})")
    bl = ET.SubElement(el, "adjust-blend", {"amount": num(peak_opacity)})
    write_curve(bl, "amount", [(RationalTime.zero(), (peak_opacity,), "linear"), (dur, (0.0,), "linear")])
    tl_t, used = connect_element(doc, el, at_time, lane, first_lane=5)
    return {"id": doc.get_clip_id(el), "flash": color, "lane": used, "timeline_offset": tl_t.to_fcpxml(), "duration": dur.to_fcpxml()}
