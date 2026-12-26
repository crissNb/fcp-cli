"""Timeline operations: adding, overlaying, blading, trimming, removing, reordering, J/L cuts, and compounds."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
import uuid
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.media import MediaInfo, probe_media
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.geometry import frame_region, position_attr
from fcp_cli.core.selectors import ANCHORED_TAGS, CLIP_TAGS, ResolvedClip, resolve_one, resolve_selector
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.audit_ops import FLICKER, _items, _past_the_end, black_holes


def _ensure_adjust_transform(el: ET.Element) -> ET.Element:
    tr = el.find("adjust-transform")
    if tr is None:
        tr = ET.SubElement(el, "adjust-transform")
    return tr


def _ensure_adjust_volume(el: ET.Element) -> ET.Element:
    av = el.find("adjust-volume")
    if av is None:
        av = ET.SubElement(el, "adjust-volume")
    return av


def _spine_clip_elements(spine: ET.Element) -> list[ET.Element]:
    return [c for c in list(spine) if c.tag in CLIP_TAGS]


def _build_media_element(
    doc: FCPDocument,
    info: MediaInfo,
    asset_id: str,
    *,
    in_time: TimeLike | None = None,
    out_time: TimeLike | None = None,
    duration: TimeLike | None = None,
    name: str | None = None,
    conform: str | None = None,
    audio_role: str | None = None,
    video_role: str | None = None,
    volume_db: float | None = None,
    mute_audio: bool = False,
    default_still_duration: str = "3s",
) -> ET.Element:
    fd = doc.frame_duration
    src_in = RationalTime.parse(in_time, frame_duration=fd) if in_time is not None else RationalTime.zero()
    if src_in.value < 0:
        src_in = RationalTime.zero()

    if info.is_still:
        dur = RationalTime.parse(duration if duration is not None else default_still_duration, frame_duration=fd)
        dur = dur.snap_to_frame(fd)
        if dur.value <= 0:
            raise ValueError(f"Still duration must be positive, got {dur}")
        el = ET.Element(
            "video",
            {
                "ref": asset_id,
                "name": name or info.name,
                "offset": "0s",
                "start": "0s",
                "duration": dur.to_fcpxml(),
            },
        )
        if video_role:
            el.attrib["role"] = video_role
    else:
        if out_time is not None:
            src_out = RationalTime.parse(out_time, frame_duration=fd)
            dur = (src_out - src_in).snap_to_frame(fd)
        elif duration is not None:
            dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
        else:
            dur = (info.duration - src_in).snap_to_frame(fd)

        if dur.value <= 0:
            raise ValueError(f"Computed clip duration must be positive (in={src_in}, dur={dur})")

        attrs: dict[str, str] = {
            "ref": asset_id,
            "name": name or info.name,
            "offset": "0s",
            "start": src_in.snap_to_frame(fd).to_fcpxml(),
            "duration": dur.to_fcpxml(),
            "tcFormat": "NDF",
        }
        if info.has_audio and not info.has_video:
            attrs["audioRole"] = audio_role or "dialogue"
        else:
            if audio_role:
                attrs["audioRole"] = audio_role
            if video_role:
                attrs["videoRole"] = video_role
            if info.has_video and not info.has_audio:
                attrs["srcEnable"] = "video"
            elif mute_audio and info.has_audio:
                attrs["srcEnable"] = "video"
        el = ET.Element("asset-clip", attrs)

    if conform and info.has_video:
        ET.SubElement(el, "adjust-conform", {"type": conform})

    if volume_db is not None and info.has_audio and not mute_audio:
        av = _ensure_adjust_volume(el)
        av.attrib["amount"] = f"{volume_db:g}dB"

    doc.tag_clip_id(el)
    return el


def add_clip(
    doc: FCPDocument,
    media_path: str | Path,
    *,
    in_time: TimeLike | None = None,
    out_time: TimeLike | None = None,
    duration: TimeLike | None = None,
    at_index: int | None = None,
    at_time: TimeLike | None = None,
    name: str | None = None,
    conform: str | None = None,
    audio_role: str | None = None,
    video_role: str | None = None,
    volume_db: float | None = None,
    default_still_duration: str = "3s",
) -> dict[str, Any]:
    """Append or insert a video, audio, or still image onto the primary spine."""
    info = probe_media(media_path)
    aid = doc.get_or_create_asset(info)
    el = _build_media_element(
        doc,
        info,
        aid,
        in_time=in_time,
        out_time=out_time,
        duration=duration,
        name=name,
        conform=conform,
        audio_role=audio_role,
        video_role=video_role,
        volume_db=volume_db,
        default_still_duration=default_still_duration,
    )

    spine = doc.spine
    if at_index is not None:
        clip_els = _spine_clip_elements(spine)
        if at_index < 0:
            at_index = max(0, len(clip_els) + at_index + 1)
        if at_index >= len(clip_els):
            spine.append(el)
        else:
            ref_el = clip_els[at_index]
            pos = list(spine).index(ref_el)
            spine.insert(pos, el)
    elif at_time is not None:
        t = RationalTime.parse(at_time, frame_duration=doc.frame_duration)
        inserted = False
        for child in list(spine):
            if child.tag not in CLIP_TAGS:
                continue
            off = RationalTime.parse(child.attrib.get("offset", "0s"))
            if off.value >= t.value:
                pos = list(spine).index(child)
                spine.insert(pos, el)
                inserted = True
                break
        if not inserted:
            spine.append(el)
    else:
        spine.append(el)

    total = doc.recalculate_spine()
    return {
        "id": doc.get_clip_id(el),
        "name": el.attrib.get("name", ""),
        "tag": el.tag,
        "media_kind": info.media_kind,
        "offset": el.attrib.get("offset", "0s"),
        "start": el.attrib.get("start", "0s"),
        "duration": el.attrib.get("duration", "0s"),
        "sequence_duration": total.to_fcpxml(),
    }


def insert_gap(
    doc: FCPDocument,
    duration: TimeLike,
    *,
    at_index: int | None = None,
    name: str = "Gap",
) -> dict[str, Any]:
    dur = RationalTime.parse(duration, frame_duration=doc.frame_duration).snap_to_frame(doc.frame_duration)
    if dur.value <= 0:
        raise ValueError(f"Gap duration must be positive, got {dur}")
    gap = ET.Element("gap", {"name": name, "offset": "0s", "start": "0s", "duration": dur.to_fcpxml()})
    doc.tag_clip_id(gap)
    spine = doc.spine
    if at_index is None:
        spine.append(gap)
    else:
        clip_els = _spine_clip_elements(spine)
        if at_index >= len(clip_els):
            spine.append(gap)
        else:
            pos = list(spine).index(clip_els[at_index])
            spine.insert(pos, gap)
    total = doc.recalculate_spine()
    return {
        "id": doc.get_clip_id(gap),
        "name": name,
        "offset": gap.attrib["offset"],
        "duration": gap.attrib["duration"],
        "sequence_duration": total.to_fcpxml(),
    }


def find_anchor_parent(
    doc: FCPDocument,
    at_time: RationalTime,
    target_selector: str | None = None,
) -> ResolvedClip:
    if target_selector:
        return resolve_one(doc.sequence, target_selector, frame_duration=doc.frame_duration)
    spine_clips = resolve_selector(doc.sequence, "all", frame_duration=doc.frame_duration)
    if not spine_clips:
        raise FcpCliError(
            "Nothing to attach to: the timeline is empty",
            code="empty_timeline",
            hint="Connected items need a main-storyline clip under them. Add one first with: fcp-cli clip add <project> <media>",
        )
    for c in spine_clips:
        if c.timeline_offset.value <= at_time.value < (c.timeline_offset + c.duration).value:
            return c
    # Clamp to last clip if past end
    return spine_clips[-1]


def crop_to_region(doc: FCPDocument, el: ET.Element, region: Any) -> None:
    """Show only part of a clip's picture, enlarged to the frame."""
    crop = ET.SubElement(el, "adjust-crop", {"mode": "crop", "enabled": "1"})
    ET.SubElement(crop, "crop-rect", frame_region(doc, el, tuple(region)))


def overlay_clip(
    doc: FCPDocument,
    media_path: str | Path,
    *,
    at_time: TimeLike = "0s",
    target_selector: str | None = None,
    lane: int | None = None,
    in_time: TimeLike | None = None,
    out_time: TimeLike | None = None,
    duration: TimeLike | None = None,
    name: str | None = None,
    position: tuple[float, float] | None = None,
    scale: float | tuple[float, float] | None = None,
    rotation: float | None = None,
    opacity: float | None = None,
    blend_mode: str | None = None,
    conform: str | None = None,
    mute_audio: bool = True,
    audio_role: str | None = None,
    video_role: str | None = None,
    volume_db: float | None = None,
    default_still_duration: str = "3s",
    region: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Attach a B-roll video, still image, or audio clip on a connected lane.

    ``position`` is canvas pixels from the centre (+x right, +y up). Without
    ``lane`` the nearest free lane at that time is used. ``region`` shows only part
    of the picture, enlarged to the whole frame.
    """
    fd = doc.frame_duration
    tl_t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    info = probe_media(media_path)
    aid = doc.get_or_create_asset(info)
    parent = find_anchor_parent(doc, tl_t, target_selector=target_selector)

    want_lane = lane
    if lane is None:
        lane = 1 if info.has_video else -1

    el = _build_media_element(
        doc,
        info,
        aid,
        in_time=in_time,
        out_time=out_time,
        duration=duration,
        name=name,
        conform=conform,
        audio_role=audio_role or ("effects" if (not info.has_video and lane < 0) else None),
        video_role=video_role,
        volume_db=volume_db,
        mute_audio=mute_audio if info.has_video else False,
        default_still_duration=default_still_duration,
    )

    if want_lane is None:
        lane = doc.free_lane_between(tl_t, tl_t + RationalTime.parse(el.attrib["duration"]), first=lane)

    # CRITICAL: anchored offset is in parent clip's LOCAL timeline!
    local_offset = parent.start + (tl_t - parent.timeline_offset)
    if local_offset.value < 0:
        local_offset = RationalTime.zero()
    el.attrib["lane"] = str(lane)
    el.attrib["offset"] = local_offset.snap_to_frame(fd).to_fcpxml()

    if position is not None or scale is not None or rotation is not None:
        tr = _ensure_adjust_transform(el)
        if position is not None:
            tr.attrib["position"] = position_attr(doc, position)
        if scale is not None:
            if isinstance(scale, tuple):
                tr.attrib["scale"] = f"{scale[0]:g} {scale[1]:g}"
            else:
                tr.attrib["scale"] = f"{scale:g} {scale:g}"
        if rotation is not None:
            tr.attrib["rotation"] = f"{rotation:g}"

    if region is not None:
        crop_to_region(doc, el, region)

    if opacity is not None or blend_mode is not None:
        bl = el.find("adjust-blend")
        if bl is None:
            bl = ET.SubElement(el, "adjust-blend")
        if opacity is not None:
            bl.attrib["amount"] = f"{opacity:g}"
        if blend_mode is not None:
            bl.attrib["mode"] = blend_mode

    parent.element.append(el)
    return {
        "id": doc.get_clip_id(el),
        "name": el.attrib.get("name", ""),
        "tag": el.tag,
        "lane": lane,
        "parent_id": parent.clip_id,
        "parent_name": parent.name,
        "timeline_offset": tl_t.to_fcpxml(),
        "local_offset": el.attrib["offset"],
        "duration": el.attrib["duration"],
    }


def add_storyline(
    doc: FCPDocument,
    media: list[Any],
    *,
    at_time: TimeLike = "0s",
    clip_duration: TimeLike = "2s",
    lane: int | None = None,
    transition: str | None = "slide",
    transition_duration: TimeLike = "0.4s",
    transition_in: bool = False,
    transition_out: bool = False,
    scale: float | None = None,
    position: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Lay several shots in one connected storyline, with transitions between them.

    Connected clips can only carry transitions inside a storyline, so this is how to
    slide or dissolve between visuals while a voiceover runs underneath. Each item is
    a path, or ``{"file", "in", "duration", "scale", "position"}``.
    """
    from fcp_cli.catalog.registry import get_registry

    fd = doc.frame_duration
    tl_t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    parent = find_anchor_parent(doc, tl_t)
    local_offset = parent.start + (tl_t - parent.timeline_offset)
    if local_offset.value < 0:
        local_offset = RationalTime.zero()
    storyline = ET.Element("spine", {"lane": str(lane or 1), "offset": local_offset.snap_to_frame(fd).to_fcpxml()})
    t_dur = RationalTime.parse(transition_duration, frame_duration=fd).snap_to_frame(fd)
    entry = get_registry().resolve("transition", transition) if transition else None

    def make_transition() -> ET.Element:
        assert entry is not None
        el = ET.Element("transition", {"name": entry.name, "offset": "0s", "duration": t_dur.to_fcpxml()})
        ET.SubElement(el, "filter-video", {"ref": doc.get_or_create_effect(entry.name, entry.uid), "name": entry.name})
        return el

    ids: list[str] = []
    total = RationalTime.zero()
    for i, item in enumerate(media):
        spec = {"file": item} if isinstance(item, (str, Path)) else dict(item)
        extra = set(spec) - {"file", "in", "duration", "scale", "position", "region"}
        if "file" not in spec or extra:
            raise FcpCliError(
                f"media[{i}] is invalid: {'missing file' if 'file' not in spec else 'unknown keys ' + ', '.join(sorted(extra))}",
                hint='Use a path, or {"file": "a.mov", "in": "3s", "duration": "2s", "scale": 0.8, "position": [0, 0]}',
            )
        info = probe_media(spec["file"])
        el = _build_media_element(
            doc,
            info,
            doc.get_or_create_asset(info),
            in_time=spec.get("in"),
            duration=spec.get("duration", clip_duration),
            mute_audio=True,
        )
        dur = RationalTime.parse(el.attrib["duration"])
        if entry is not None and dur.value <= t_dur.value:
            raise FcpCliError(
                f"media[{i}] lasts {dur.to_seconds():.2f}s, too short for {t_dur.to_seconds():.2f}s transitions",
                hint="Use longer shots, a shorter transition_duration, or transition none",
            )
        sc, pos = spec.get("scale", scale), spec.get("position", position)
        if sc is not None or pos is not None:
            tr = _ensure_adjust_transform(el)
            if sc is not None:
                tr.attrib["scale"] = f"{sc:g} {sc:g}"
            if pos is not None:
                tr.attrib["position"] = position_attr(doc, tuple(pos))
        if spec.get("region"):
            crop_to_region(doc, el, spec["region"])
        if entry is not None and (i > 0 or transition_in):
            storyline.append(make_transition())
        storyline.append(el)
        ids.append(doc.get_clip_id(el) or "")
        total = total + dur
    if not ids:
        raise FcpCliError("A storyline needs at least one media item")
    if entry is not None and transition_out:
        storyline.append(make_transition())
    if lane is None:
        storyline.attrib["lane"] = str(doc.free_lane_between(tl_t, tl_t + total, first=1))
    parent.element.append(storyline)
    doc.recalculate_spine()
    return {
        "ids": ids,
        "lane": int(storyline.attrib["lane"]),
        "timeline_offset": tl_t.to_fcpxml(),
        "duration": total.to_fcpxml(),
        "transition": entry.name if entry else None,
    }


def blade_clip(
    doc: FCPDocument,
    target_selector: str,
    cut_times: list[TimeLike],
    *,
    timeline_mode: bool = False,
) -> dict[str, Any]:
    """Split a clip at one or more timestamps (clip-relative by default)."""
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    # Connected clips carry their own timeline position; storyline clips are laid end to end.
    connected = target.lane != 0 and "lane" in target.element.attrib

    el = target.element
    orig_start = target.start
    orig_dur = target.duration
    orig_tl_off = target.timeline_offset

    # Convert cut times to clip-relative offsets (0, orig_dur)
    rel_cuts: list[RationalTime] = []
    for raw in cut_times:
        ct = RationalTime.parse(raw, frame_duration=fd)
        rel = (ct - orig_tl_off) if timeline_mode else ct
        rel = rel.snap_to_frame(fd)
        if RationalTime.zero().value < rel.value < orig_dur.value:
            rel_cuts.append(rel)
    rel_cuts = sorted(set(rel_cuts))
    if not rel_cuts:
        raise ValueError(
            f"No valid cut points strictly inside clip '{target.name}' (duration={orig_dur})"
        )

    boundaries = [RationalTime.zero()] + rel_cuts + [orig_dur]
    spine = target.parent
    insert_pos = list(spine).index(el)

    # Extract anchored items and markers so each lands in its corresponding slice
    anchored = [ch for ch in list(el) if "lane" in ch.attrib and ch.tag in ANCHORED_TAGS]
    markers = [ch for ch in list(el) if ch.tag in ("marker", "chapter-marker")]
    base_template = copy.deepcopy(el)
    for ch in list(base_template):
        if ("lane" in ch.attrib and ch.tag in ANCHORED_TAGS) or ch.tag in ("marker", "chapter-marker"):
            base_template.remove(ch)

    # Remove J/L split-edit attributes when blading to avoid corrupting slices
    base_template.attrib.pop("audioStart", None)
    base_template.attrib.pop("audioDuration", None)

    spine.remove(el)
    created: list[dict[str, Any]] = []

    for idx in range(len(boundaries) - 1):
        seg_rel_start = boundaries[idx]
        seg_rel_end = boundaries[idx + 1]
        seg_dur = seg_rel_end - seg_rel_start
        seg_local_start = orig_start + seg_rel_start
        seg_local_end = orig_start + seg_rel_end

        seg = copy.deepcopy(base_template)
        seg.attrib["start"] = seg_local_start.to_fcpxml()
        seg.attrib["duration"] = seg_dur.to_fcpxml()
        if connected:
            seg.attrib["offset"] = (RationalTime.parse(el.attrib.get("offset", "0s")) + seg_rel_start).to_fcpxml()

        # Re-attach anchored children whose local offset falls in [seg_local_start, seg_local_end)
        for a_ch in anchored:
            a_off = RationalTime.parse(a_ch.attrib.get("offset", "0s"))
            if seg_local_start.value <= a_off.value < seg_local_end.value or (
                idx == 0 and a_off.value < seg_local_start.value
            ):
                seg.append(copy.deepcopy(a_ch))

        for m_ch in markers:
            m_st = RationalTime.parse(m_ch.attrib.get("start", "0s"))
            if seg_local_start.value <= m_st.value < seg_local_end.value:
                seg.append(copy.deepcopy(m_ch))

        spine.insert(insert_pos + idx, seg)
        if idx == 0 and target.clip_id:
            doc.tag_clip_id(seg, target.clip_id)
        else:
            doc.tag_clip_id(seg)
        created.append(
            {
                "id": doc.get_clip_id(seg),
                "name": seg.attrib.get("name", ""),
                "start": seg.attrib["start"],
                "duration": seg.attrib["duration"],
            }
        )

    total = doc.recalculate_spine()
    return {
        "original_clip": target.name,
        "parts_created": len(created),
        "parts": created,
        "sequence_duration": total.to_fcpxml(),
    }


def isolate_range(doc: FCPDocument, selector: str, at_rel: TimeLike | None, duration: TimeLike | None) -> str:
    """Cut out part of a clip so an effect can cover only that part; returns its selector."""
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    begin = RationalTime.parse(at_rel or "0s", frame_duration=fd).snap_to_frame(fd)
    end = clip.duration if duration is None else begin + RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    if begin.value >= clip.duration.value:
        raise FcpCliError(f"Start {begin.to_seconds():.2f}s is past the end of '{clip.name}' ({clip.duration.to_seconds():.2f}s)")
    cuts: list[TimeLike] = [t for t in (begin, end) if 0 < t.value < clip.duration.value]
    if not cuts:
        return f"id:{clip.clip_id}" if clip.clip_id else selector
    parts = blade_clip(doc, selector, cuts)["parts"]
    return f"id:{parts[1 if begin.value > 0 else 0]['id']}"


def open_time(doc: FCPDocument, at_time: TimeLike, duration: TimeLike) -> dict[str, Any]:
    """Insert empty time into the main storyline, pushing everything after it later.

    Use it to give a joke, card, or silence its own moment inside a voiceover.
    """
    fd = doc.frame_duration
    t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    clip = find_anchor_parent(doc, t)
    rel = t - clip.timeline_offset
    index = clip.spine_index or 0
    if 0 < rel.value < clip.duration.value:
        blade_clip(doc, f"@{index}", [rel])
        index += 1
    elif rel.value >= clip.duration.value:
        index += 1
    return {**insert_gap(doc, duration, at_index=index, name="Pause"), "at_time": t.to_fcpxml()}


def close_holes(doc: FCPDocument, longest: TimeLike = FLICKER) -> dict[str, Any]:
    """Close short black moments between connected pictures.

    The picture before runs on until the next one starts. When its file is over, the
    next one starts earlier instead. The main storyline and everything on it stay put.
    """
    fd = doc.frame_duration
    half = fd.to_seconds() / 2
    closed, left = 0, []
    for begin, end in black_holes(doc, RationalTime.parse(longest, frame_duration=fd).to_seconds()):
        more = RationalTime.from_seconds(end - begin).snap_to_frame(fd)
        items = _items(doc)
        loose = [i for i in items if i.kind == "picture" and "lane" in i.el.attrib and i.el.find("timeMap") is None]
        busy = {i.clip.lane for i in items if begin + half < i.at < end - half}
        before = [i for i in loose if abs(i.end - begin) < half and i.clip.lane not in busy]
        after = [i for i in loose if abs(i.at - end) < half and i.clip.lane not in busy]
        if before and all(_past_the_end(doc, i) + more.to_seconds() < half for i in before if i.el.tag == "asset-clip"):
            for i in before:
                i.el.attrib["duration"] = (i.clip.duration + more).to_fcpxml()
        elif after and all((i.clip.start - more - _file_start(doc, i.el)).to_seconds() > -half for i in after):
            for i in after:
                offset = RationalTime.parse(i.el.attrib.get("offset", "0s"))
                i.el.attrib.update(offset=(offset - more).to_fcpxml(), start=(i.clip.start - more).to_fcpxml(), duration=(i.clip.duration + more).to_fcpxml())
        else:
            left.append(round(begin, 3))
            continue
        closed += 1
    return {"closed": closed, "left": left}


def _file_start(doc: FCPDocument, el: ET.Element) -> RationalTime:
    asset = doc.get_asset(el.attrib.get("ref", ""))
    return RationalTime.parse(asset.attrib.get("start", "0s")) if asset is not None else RationalTime.zero()


def trim_clip(
    doc: FCPDocument,
    target_selector: str,
    *,
    trim_start: TimeLike | None = None,
    trim_end: TimeLike | None = None,
    new_in: TimeLike | None = None,
    new_out: TimeLike | None = None,
    new_duration: TimeLike | None = None,
) -> dict[str, Any]:
    """Trim head/tail or set explicit in/out/duration on a clip."""
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    cur_start = target.start
    cur_dur = target.duration
    cur_end = cur_start + cur_dur

    if new_in is not None:
        cur_start = RationalTime.parse(new_in, frame_duration=fd).snap_to_frame(fd)
    if trim_start is not None:
        delta = RationalTime.parse(trim_start, frame_duration=fd).snap_to_frame(fd)
        cur_start = cur_start + delta
        cur_end = cur_end  # keep end fixed

    if new_out is not None:
        cur_end = RationalTime.parse(new_out, frame_duration=fd).snap_to_frame(fd)
    elif new_duration is not None:
        dur = RationalTime.parse(new_duration, frame_duration=fd).snap_to_frame(fd)
        cur_end = cur_start + dur
    elif trim_end is not None:
        delta = RationalTime.parse(trim_end, frame_duration=fd).snap_to_frame(fd)
        cur_end = cur_end - delta

    final_dur = cur_end - cur_start
    if cur_start.value < 0:
        cur_start = RationalTime.zero()
    if final_dur.value <= 0:
        raise ValueError(f"Trim produces non-positive duration ({final_dur}) for '{target.name}'")

    el.attrib["start"] = cur_start.to_fcpxml()
    el.attrib["duration"] = final_dur.to_fcpxml()
    total = doc.recalculate_spine() if target.lane == 0 else RationalTime.parse(doc.sequence.attrib.get("duration", "0s"))
    return {
        "id": target.clip_id,
        "name": target.name,
        "start": el.attrib["start"],
        "duration": el.attrib["duration"],
        "sequence_duration": total.to_fcpxml(),
    }


def remove_clip(doc: FCPDocument, target_selector: str, *, ripple: bool = True) -> dict[str, Any]:
    """Delete matched clip(s). On the spine, ``ripple=False`` replaces with a gap."""
    matches = resolve_selector(doc.sequence, target_selector, frame_duration=doc.frame_duration)
    if not matches:
        raise ValueError(f"No clips matched {target_selector!r}")
    removed: list[str] = []
    # Process in reverse so indices remain valid
    for m in reversed(matches):
        parent = m.parent
        el = m.element
        removed.append(m.name or m.clip_id)
        if m.lane == 0 and not ripple:
            pos = list(parent).index(el)
            gap = ET.Element(
                "gap",
                {
                    "name": "Gap",
                    "offset": el.attrib.get("offset", "0s"),
                    "start": "0s",
                    "duration": el.attrib.get("duration", "1s"),
                },
            )
            parent.remove(el)
            parent.insert(pos, gap)
        else:
            siblings = list(parent)
            pos = siblings.index(el)
            # A transition cannot survive without a clip on both sides of its cut.
            for near in (pos - 1, pos + 1):
                if 0 <= near < len(siblings) and siblings[near].tag == "transition":
                    parent.remove(siblings[near])
            parent.remove(el)
            if parent.tag == "spine" and "lane" in parent.attrib and not any(c.tag in CLIP_TAGS for c in parent):
                for owner in doc.sequence.iter():
                    if parent in list(owner):
                        owner.remove(parent)
                        break

    total = doc.recalculate_spine()
    return {
        "removed_count": len(removed),
        "removed": list(reversed(removed)),
        "ripple": ripple,
        "sequence_duration": total.to_fcpxml(),
    }


def reorder_clip(doc: FCPDocument, target_selector: str, new_index: int) -> dict[str, Any]:
    target = resolve_one(doc.sequence, target_selector, frame_duration=doc.frame_duration)
    if target.lane != 0:
        raise ValueError("reorder only supports primary spine clips")
    spine = doc.spine
    spine.remove(target.element)
    clips = _spine_clip_elements(spine)
    if new_index < 0:
        new_index = max(0, len(clips) + new_index + 1)
    if new_index >= len(clips):
        spine.append(target.element)
    else:
        pos = list(spine).index(clips[new_index])
        spine.insert(pos, target.element)
    total = doc.recalculate_spine()
    return {"moved": target.name, "new_index": new_index, "sequence_duration": total.to_fcpxml()}


def duplicate_clip(doc: FCPDocument, target_selector: str, *, after: bool = True) -> dict[str, Any]:
    target = resolve_one(doc.sequence, target_selector, frame_duration=doc.frame_duration)
    dup = copy.deepcopy(target.element)
    parent = target.parent
    pos = list(parent).index(target.element)
    parent.insert(pos + 1 if after else pos, dup)
    new_id = doc.tag_clip_id(dup)
    total = doc.recalculate_spine()
    return {"id": new_id, "name": dup.attrib.get("name", ""), "sequence_duration": total.to_fcpxml()}


def set_clip_enabled(doc: FCPDocument, target_selector: str, enabled: bool = True) -> dict[str, Any]:
    matches = resolve_selector(doc.sequence, target_selector, frame_duration=doc.frame_duration)
    for m in matches:
        m.element.attrib["enabled"] = "1" if enabled else "0"
    return {"updated": len(matches), "enabled": enabled}


def set_split_edit(
    doc: FCPDocument,
    target_selector: str,
    *,
    jcut_lead: TimeLike | None = None,
    lcut_trail: TimeLike | None = None,
) -> dict[str, Any]:
    """Configure J-cut (audio leads video) or L-cut (audio trails video) on an ``asset-clip``."""
    fd = doc.frame_duration
    target = resolve_one(doc.sequence, target_selector, frame_duration=fd)
    el = target.element
    if el.tag not in ("asset-clip", "clip", "ref-clip", "sync-clip"):
        raise ValueError(f"Split edits (J/L cuts) require an A/V clip, got <{el.tag}>")

    a_start = target.start
    a_dur = target.duration
    if jcut_lead is not None:
        lead = RationalTime.parse(jcut_lead, frame_duration=fd).snap_to_frame(fd)
        # Clamp so audioStart doesn't go below 0
        actual_lead = min(lead, a_start)
        a_start = a_start - actual_lead
        a_dur = a_dur + actual_lead
    if lcut_trail is not None:
        trail = RationalTime.parse(lcut_trail, frame_duration=fd).snap_to_frame(fd)
        a_dur = a_dur + trail

    el.attrib["audioStart"] = a_start.to_fcpxml()
    el.attrib["audioDuration"] = a_dur.to_fcpxml()
    return {
        "id": target.clip_id,
        "name": target.name,
        "start": el.attrib.get("start", "0s"),
        "duration": el.attrib.get("duration", "0s"),
        "audioStart": el.attrib["audioStart"],
        "audioDuration": el.attrib["audioDuration"],
    }


def create_compound_clip(
    doc: FCPDocument,
    start_index: int,
    end_index: int,
    name: str = "Compound Clip",
) -> dict[str, Any]:
    """Wrap a contiguous range of spine clips ``[start_index, end_index]`` into a compound ``<ref-clip>``."""
    spine = doc.spine
    clips = _spine_clip_elements(spine)
    if end_index < 0:
        end_index = len(clips) + end_index
    if start_index < 0 or end_index >= len(clips) or start_index > end_index:
        raise ValueError(f"Invalid clip range [{start_index}..{end_index}] (spine count={len(clips)})")

    selected = clips[start_index : end_index + 1]
    media_id = doc.alloc_id("r")
    media_el = ET.SubElement(
        doc.resources,
        "media",
        {"id": media_id, "name": name, "uid": str(uuid.uuid4()).upper()},
    )
    inner_seq = ET.SubElement(
        media_el,
        "sequence",
        {
            "format": doc.sequence_format_id,
            "duration": "0s",
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": doc.sequence.attrib.get("audioLayout", "stereo"),
            "audioRate": doc.sequence.attrib.get("audioRate", "48k"),
        },
    )
    inner_spine = ET.SubElement(inner_seq, "spine")

    insert_pos = list(spine).index(selected[0])
    inner_cursor = RationalTime.zero()
    for ch in selected:
        cloned = copy.deepcopy(ch)
        cloned.attrib["offset"] = inner_cursor.to_fcpxml()
        dur = RationalTime.parse(cloned.attrib.get("duration", "0s"))
        inner_cursor = inner_cursor + dur
        inner_spine.append(cloned)
        spine.remove(ch)

    inner_seq.attrib["duration"] = inner_cursor.to_fcpxml()
    ref_clip = ET.Element(
        "ref-clip",
        {
            "ref": media_id,
            "name": name,
            "offset": "0s",
            "start": "0s",
            "duration": inner_cursor.to_fcpxml(),
        },
    )
    spine.insert(insert_pos, ref_clip)
    cid = doc.tag_clip_id(ref_clip)
    total = doc.recalculate_spine()
    return {
        "id": cid,
        "media_id": media_id,
        "name": name,
        "duration": inner_cursor.to_fcpxml(),
        "wrapped_clips": len(selected),
        "sequence_duration": total.to_fcpxml(),
    }
