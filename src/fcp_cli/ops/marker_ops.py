"""Marker, chapter marker, keyword, and note operations."""

from __future__ import annotations

from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.selectors import collect_clips, resolve_one, write_note
from fcp_cli.core.timecode import RationalTime, TimeLike


def _resolve_marker_target(
    doc: FCPDocument,
    target_selector: str | None,
    at_time: TimeLike,
    timeline_mode: bool,
) -> tuple[ET.Element, RationalTime, str]:
    fd = doc.frame_duration
    t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    if target_selector:
        clip = resolve_one(doc.sequence, target_selector, frame_duration=fd)
        local_t = (clip.start + (t - clip.timeline_offset)) if timeline_mode else (clip.start + t)
        return clip.element, local_t, clip.name
    # Auto-locate spine clip covering timeline timestamp t
    spine_clips = [c for c in collect_clips(doc.sequence) if c.lane == 0]
    if not spine_clips:
        raise ValueError("Cannot add marker: sequence spine is empty")
    for c in spine_clips:
        if c.timeline_offset.value <= t.value < (c.timeline_offset + c.duration).value:
            return c.element, c.start + (t - c.timeline_offset), c.name
    last = spine_clips[-1]
    return last.element, last.start + (t - last.timeline_offset), last.name


def add_marker(
    doc: FCPDocument,
    value: str,
    *,
    at_time: TimeLike = "0s",
    target_selector: str | None = None,
    duration: TimeLike | None = None,
    note: str | None = None,
    todo: bool = False,
    completed: bool = False,
    timeline_mode: bool = True,
) -> dict[str, Any]:
    el, local_t, cname = _resolve_marker_target(doc, target_selector, at_time, timeline_mode)
    attrs: dict[str, str] = {"start": local_t.to_fcpxml(), "value": value}
    if duration is not None:
        attrs["duration"] = RationalTime.parse(duration, frame_duration=doc.frame_duration).to_fcpxml()
    if note:
        attrs["note"] = note
    if todo or completed:
        attrs["completed"] = "1" if completed else "0"
    ET.SubElement(el, "marker", attrs)
    return {"clip": cname, "type": "marker", **attrs}


def add_chapter_marker(
    doc: FCPDocument,
    value: str,
    *,
    at_time: TimeLike = "0s",
    target_selector: str | None = None,
    note: str | None = None,
    poster_offset: TimeLike | None = None,
    timeline_mode: bool = True,
) -> dict[str, Any]:
    el, local_t, cname = _resolve_marker_target(doc, target_selector, at_time, timeline_mode)
    attrs: dict[str, str] = {"start": local_t.to_fcpxml(), "value": value}
    if note:
        attrs["note"] = note
    if poster_offset is not None:
        attrs["posterOffset"] = RationalTime.parse(poster_offset, frame_duration=doc.frame_duration).to_fcpxml()
    ET.SubElement(el, "chapter-marker", attrs)
    return {"clip": cname, "type": "chapter-marker", **attrs}


def add_keyword(
    doc: FCPDocument,
    keywords: str,
    target_selector: str,
    *,
    note: str | None = None,
) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, target_selector, frame_duration=doc.frame_duration)
    attrs: dict[str, str] = {
        "start": clip.start.to_fcpxml(),
        "duration": clip.duration.to_fcpxml(),
        "value": keywords,
    }
    if note:
        attrs["note"] = note
    ET.SubElement(clip.element, "keyword", attrs)
    return {"clip": clip.name, "keywords": keywords}


def set_note(doc: FCPDocument, text: str, target_selector: str | None = None) -> dict[str, Any]:
    if target_selector:
        clip = resolve_one(doc.sequence, target_selector, frame_duration=doc.frame_duration)
        target_el = clip.element
        label = clip.name
    else:
        target_el = doc.sequence
        label = doc.project.attrib.get("name", "sequence")
    write_note(target_el, text=text)
    return {"target": label, "note": text}


def list_markers(doc: FCPDocument) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for clip in collect_clips(doc.sequence):
        for tag in ("marker", "chapter-marker"):
            for m in clip.element.findall(tag):
                st = RationalTime.parse(m.attrib.get("start", "0s"))
                tl_t = clip.timeline_offset + (st - clip.start)
                results.append(
                    {
                        "type": tag,
                        "value": m.attrib.get("value", ""),
                        "timeline_time": tl_t.to_fcpxml(),
                        "timeline_sec": round(tl_t.to_seconds(), 3),
                        "clip": clip.name,
                        "clip_id": clip.clip_id,
                        "note": m.attrib.get("note", ""),
                    }
                )
    return sorted(results, key=lambda x: x["timeline_sec"])
