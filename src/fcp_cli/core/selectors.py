"""Selector resolution for targeting clips in an FCPXML sequence.

Supported selector forms:
- ``@0``, ``@2``, ``@-1``: primary spine element index (supports negative indices)
- ``last``: last non-transition clip on the primary spine
- ``all``: all non-transition clips on the primary spine
- ``even`` / ``odd``: even/odd indexed non-transition clips on the primary spine
- ``range:0..4``: inclusive slice of spine clip indices
- ``id:c_001``: persistent ``com.fcpcli.id`` metadata ID
- ``name:substr``: case-insensitive substring match on clip name (spine + anchored)
- ``at:12.5s``: clip spanning timeline timestamp ``12.5s``
- ``lane:1``: all anchored items on lane 1
- ``lane:1@0``: Nth anchored item on lane 1 (ordered by timeline time)
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import xml.etree.ElementTree as ET

from fcp_cli.core.errors import FcpCliError, NotFoundError
from fcp_cli.core.timecode import RationalTime

CLIP_TAGS = frozenset(
    {
        "asset-clip",
        "clip",
        "video",
        "audio",
        "title",
        "ref-clip",
        "sync-clip",
        "mc-clip",
        "gap",
    }
)

# Everything that can hang off a clip through ``lane``.
ANCHORED_TAGS = CLIP_TAGS | {"spine", "caption"}


@dataclass
class ResolvedClip:
    element: ET.Element
    parent: ET.Element
    lane: int
    spine_index: int | None
    timeline_offset: RationalTime
    duration: RationalTime
    start: RationalTime

    @property
    def clip_id(self) -> str:
        return _get_clip_id(self.element) or ""

    @property
    def name(self) -> str:
        return self.element.attrib.get("name", "")


# <video> and <audio> cannot hold <metadata>, so their ID lives on its own line in <note>.
NOTE_ID_TAGS = frozenset({"video", "audio"})
_NOTE_ID_RE = re.compile(r"^fcpcli-id:(\S+)$", re.MULTILINE)


def _get_clip_id(el: ET.Element) -> str | None:
    if el.tag in NOTE_ID_TAGS:
        note = el.find("note")
        m = _NOTE_ID_RE.search(note.text or "") if note is not None else None
        return m.group(1) if m else None
    md_block = el.find("metadata")
    if md_block is None:
        return None
    for md in md_block.findall("md"):
        if md.attrib.get("key") == "com.fcpcli.id":
            return md.attrib.get("value")
    return None


def read_note(el: ET.Element) -> str:
    """User-visible note text, without the embedded clip ID line."""
    note = el.find("note")
    if note is None or not note.text:
        return ""
    return _NOTE_ID_RE.sub("", note.text).strip()


def write_note(el: ET.Element, text: str | None = None, clip_id: str | None = None) -> None:
    """Set the note text and/or the embedded ID, keeping whichever is not given."""
    keep_text = read_note(el) if text is None else text.strip()
    cid = clip_id or (_get_clip_id(el) if el.tag in NOTE_ID_TAGS else None)
    lines = [keep_text] if keep_text else []
    if cid and el.tag in NOTE_ID_TAGS:
        lines.append(f"fcpcli-id:{cid}")
    note = el.find("note")
    if note is None:
        note = ET.SubElement(el, "note")
    note.text = "\n".join(lines)


SELECTOR_HINT = "Valid forms: id:c_001, @0, @-1, last, at:12.5s, lane:1@0, name:text. List clips with: fcp-cli project info <project>"


def _no_match(message: str, clips: list["ResolvedClip"]) -> NotFoundError:
    ids = [f"id:{c.clip_id} ({c.name})" for c in clips[:6] if c.clip_id]
    hint = SELECTOR_HINT if not ids else f"{SELECTOR_HINT}. First clips: {', '.join(ids)}"
    return NotFoundError(message, code="selector_no_match", hint=hint)


def _parse_dur(el: ET.Element) -> RationalTime:
    raw = el.attrib.get("duration")
    if not raw:
        return RationalTime.zero()
    return RationalTime.parse(raw)


def _parse_start(el: ET.Element) -> RationalTime:
    raw = el.attrib.get("start")
    if not raw:
        return RationalTime.zero()
    return RationalTime.parse(raw)


def _parse_offset(el: ET.Element) -> RationalTime:
    raw = el.attrib.get("offset")
    if not raw:
        return RationalTime.zero()
    return RationalTime.parse(raw)


def collect_clips(sequence: ET.Element) -> list[ResolvedClip]:
    """Collect all primary spine clips and their direct anchored clips."""
    spine = sequence.find("spine")
    if spine is None:
        return []

    results: list[ResolvedClip] = []
    spine_idx = 0
    for child in list(spine):
        if child.tag not in CLIP_TAGS:
            continue
        p_off = _parse_offset(child)
        p_start = _parse_start(child)
        p_dur = _parse_dur(child)
        results.append(
            ResolvedClip(
                element=child,
                parent=spine,
                lane=0,
                spine_index=spine_idx,
                timeline_offset=p_off,
                duration=p_dur,
                start=p_start,
            )
        )
        # Collect anchored descendants recursively
        _collect_anchored(child, p_off, p_start, results)
        spine_idx += 1
    return results


def _collect_anchored(
    parent: ET.Element,
    parent_timeline_offset: RationalTime,
    parent_start: RationalTime,
    out: list[ResolvedClip],
) -> None:
    for child in list(parent):
        lane_str = child.attrib.get("lane")
        if lane_str is not None and child.tag == "spine":
            _collect_storyline(child, int(lane_str), parent_timeline_offset + (_parse_offset(child) - parent_start), out)
            continue
        if lane_str is None or child.tag not in CLIP_TAGS:
            continue
        lane = int(lane_str)
        c_off = _parse_offset(child)
        c_start = _parse_start(child)
        c_dur = _parse_dur(child)
        # Anchored item's timeline position = parent_tl_off + (child.offset - parent.start)
        tl_off = parent_timeline_offset + (c_off - parent_start)
        out.append(
            ResolvedClip(
                element=child,
                parent=parent,
                lane=lane,
                spine_index=None,
                timeline_offset=tl_off,
                duration=c_dur,
                start=c_start,
            )
        )
        _collect_anchored(child, tl_off, c_start, out)


def _collect_storyline(spine: ET.Element, lane: int, storyline_offset: RationalTime, out: list[ResolvedClip]) -> None:
    """Collect the clips of a connected (secondary) storyline."""
    for child in list(spine):
        if child.tag not in CLIP_TAGS:
            continue
        tl_off = storyline_offset + _parse_offset(child)
        c_start = _parse_start(child)
        out.append(
            ResolvedClip(
                element=child,
                parent=spine,
                lane=lane,
                spine_index=None,
                timeline_offset=tl_off,
                duration=_parse_dur(child),
                start=c_start,
            )
        )
        _collect_anchored(child, tl_off, c_start, out)


def resolve_selector(
    sequence: ET.Element,
    selector: str,
    frame_duration: RationalTime | None = None,
) -> list[ResolvedClip]:
    """Resolve a selector string into matching ``ResolvedClip`` objects."""
    s = selector.strip()
    all_clips = collect_clips(sequence)
    spine_clips = [c for c in all_clips if c.lane == 0]

    if s == "all":
        return spine_clips
    if s == "last":
        if not spine_clips:
            raise ValueError("Sequence spine has no clips")
        return [spine_clips[-1]]
    if s == "even":
        return [c for i, c in enumerate(spine_clips) if i % 2 == 0]
    if s == "odd":
        return [c for i, c in enumerate(spine_clips) if i % 2 == 1]

    # @index
    if s.startswith("@"):
        idx = int(s[1:])
        try:
            return [spine_clips[idx]]
        except IndexError as exc:
            raise _no_match(f"Spine clip index {s} out of range (count={len(spine_clips)})", all_clips) from exc

    # Bare integer fallback
    if re.match(r"^-?\d+$", s):
        idx = int(s)
        try:
            return [spine_clips[idx]]
        except IndexError as exc:
            raise _no_match(f"Spine clip index {idx} out of range (count={len(spine_clips)})", all_clips) from exc

    # range:start..end (inclusive)
    if s.startswith("range:"):
        body = s[6:]
        sep = ".." if ".." in body else ":"
        if sep not in body:
            raise ValueError(f"Invalid range selector {selector!r}; expected range:0..3")
        a_str, b_str = body.split(sep, 1)
        a, b = int(a_str), int(b_str)
        if b < 0:
            b = len(spine_clips) + b
        if not spine_clips[a : b + 1]:
            raise _no_match(f"No spine clips in {s} (count={len(spine_clips)})", all_clips)
        return spine_clips[a : b + 1]

    # id:c_001
    if s.startswith("id:"):
        target_id = s[3:].strip()
        matches = [c for c in all_clips if c.clip_id == target_id]
        if not matches:
            raise _no_match(f"No clip found with id {target_id!r}", all_clips)
        return matches

    # name:substring
    if s.startswith("name:"):
        needle = s[5:].strip().lower()
        matches = [c for c in all_clips if needle in c.name.lower()]
        if not matches:
            raise _no_match(f"No clip found matching name {needle!r}", all_clips)
        return matches

    # lane:L or lane:L@N
    if s.startswith("lane:"):
        body = s[5:]
        if "@" in body:
            lane_str, idx_str = body.split("@", 1)
            lane = int(lane_str)
            idx = int(idx_str)
            lane_clips = sorted(
                [c for c in all_clips if c.lane == lane],
                key=lambda c: c.timeline_offset.value,
            )
            try:
                return [lane_clips[idx]]
            except IndexError as exc:
                raise _no_match(f"Lane {lane} index @{idx} out of range (count={len(lane_clips)})", all_clips) from exc
        lane = int(body)
        on_lane = sorted((c for c in all_clips if c.lane == lane), key=lambda c: c.timeline_offset.value)
        if not on_lane:
            raise _no_match(f"No clips on lane {lane}", all_clips)
        return on_lane

    # at:TIME
    if s.startswith("at:"):
        t = RationalTime.parse(s[3:], frame_duration=frame_duration)
        matches = [
            c
            for c in spine_clips
            if c.timeline_offset.value <= t.value < (c.timeline_offset + c.duration).value
        ]
        if not matches and spine_clips and t.value == (spine_clips[-1].timeline_offset + spine_clips[-1].duration).value:
            return [spine_clips[-1]]
        if not matches:
            raise _no_match(f"No spine clip spans timeline time {t}", all_clips)
        return matches

    # Fallback: try matching by clip_id or name substring
    by_id = [c for c in all_clips if c.clip_id == s]
    if by_id:
        return by_id
    by_name = [c for c in all_clips if s.lower() in c.name.lower()]
    if by_name:
        return by_name

    raise _no_match(f"Cannot resolve clip selector: {selector!r}", all_clips)


def resolve_one(
    sequence: ET.Element,
    selector: str,
    frame_duration: RationalTime | None = None,
) -> ResolvedClip:
    matches = resolve_selector(sequence, selector, frame_duration=frame_duration)
    if len(matches) != 1:
        ids = [f"id:{m.clip_id}" for m in matches[:8] if m.clip_id]
        raise FcpCliError(
            f"Selector {selector!r} matched {len(matches)} clips; expected exactly 1",
            code="selector_ambiguous" if matches else "selector_no_match",
            hint=f"Use one of: {', '.join(ids)}" if ids else SELECTOR_HINT,
        )
    return matches[0]
