"""Measure an edit and compare it with the active profile's targets.

Problems (black screen, text off the screen, overlapping layers) are mistakes in
any style. Style notes come from the profile's ``targets`` and are advice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli import profiles
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.geometry import parse_pair, read_curve, sample_curve, source_size, text_width
from fcp_cli.core.roles import misnamed_sounds, written_role
from fcp_cli.core.selectors import ResolvedClip, collect_clips
from fcp_cli.core.timecode import RationalTime

# Shorter pictures are flashes and counter steps, not something a viewer reads as a cut.
BLINK = 0.2
MAX_ISSUES = 30
FLICKER = 0.25  # a black moment this short is an accident

ADVICE = {
    "visual_changes_per_min": (
        "Add pictures, clips, or cutaways where one shot runs long: clip overlay, clip card, gag meme",
        "Let some shots breathe; join very short ones",
    ),
    "opening_visual_changes_per_min": (
        "Put more pictures in the first 30 seconds, where most viewers leave",
        "Slow the opening down enough to follow",
    ),
    "voice_cuts_per_min": (
        "Cut pauses and filler from the voice: viral jump-cut, or build with story build",
        "Keep whole sentences together",
    ),
    "titles_per_min": ("Add short text for jokes, names, and numbers: title add", "Remove text that repeats the voice"),
    "sfx_per_min": ("Add sounds to entrances and hits: sfx add", "Keep sounds for entrances and punchlines"),
}


# Everything a profile's targets may set.
MEASURES = (*ADVICE, "max_still_seconds", "music_db", "music_under_speech_db", "effects_under_speech_db")


@dataclass
class _Item:
    clip: ResolvedClip
    at: float
    end: float
    kind: str  # "picture", "text", or "sound"

    @property
    def el(self) -> ET.Element:
        return self.clip.element


def _items(doc: FCPDocument) -> list[_Item]:
    video = {a.attrib["id"]: a.attrib.get("hasVideo") == "1" for a in doc.resources.findall("asset")}
    out: list[_Item] = []
    for c in collect_clips(doc.sequence):
        el = c.element
        if el.tag == "gap" or el.attrib.get("enabled") == "0":
            continue
        if el.tag in ("title", "caption"):
            kind = "text"
        elif el.attrib.get("srcEnable") == "audio" or el.tag == "audio" or (el.tag == "asset-clip" and not video.get(el.attrib.get("ref", ""), True)):
            kind = "sound"
        else:
            kind = "picture"
        at = c.timeline_offset.to_seconds()
        out.append(_Item(c, at, at + c.duration.to_seconds(), kind))
    return out


def black_holes(doc: FCPDocument, longest: float, items: list[_Item] | None = None) -> list[tuple[float, float]]:
    """Moments up to ``longest`` seconds with neither picture nor text, as (start, end)."""
    shown = sorted((i.at, i.end) for i in (items or _items(doc)) if i.kind != "sound")
    length = RationalTime.parse(doc.sequence.attrib.get("duration", "0s")).to_seconds()
    half = doc.frame_duration.to_seconds() / 2
    out, cursor = [], 0.0
    for at, end in [*shown, (length, length)]:
        if half < at - cursor <= longest + half:
            out.append((cursor, at))
        cursor = max(cursor, end)
    return out


def _covers_frame(it: _Item, doc: FCPDocument) -> bool:
    """True when nothing below this picture can be seen."""
    tr, blend = it.el.find("adjust-transform"), it.el.find("adjust-blend")
    if blend is not None and (blend.attrib.get("amount", "1") != "1" or blend.find("param") is not None):
        return False
    if it.el.find("adjust-crop") is not None and it.el.find("adjust-crop").attrib.get("mode") != "pan":
        return False
    sx, sy = parse_pair(tr.attrib.get("scale"), (1.0, 1.0)) if tr is not None else (1.0, 1.0)
    conform = it.el.find("adjust-conform")
    if conform is None or conform.attrib.get("type", "fit") == "fit":
        # A picture of another shape is fitted inside the frame, so two of its sides stay open.
        (w, h), (cw, ch) = source_size(doc, it.el), doc.canvas_size
        shape = (w / h) / (cw / ch)
        sx, sy = sx * min(1.0, shape), sy * min(1.0, 1 / shape)
    return min(sx, sy) >= 0.99


def _sections(items: list[_Item], length: float, doc: FCPDocument) -> list[tuple[float, float, list[_Item]]]:
    """Split the timeline wherever the visible pictures change; items are listed top first."""
    pics = sorted((i for i in items if i.kind == "picture" and i.end - i.at >= BLINK), key=lambda i: -i.clip.lane)
    edges = sorted({0.0, length, *(round(t, 4) for i in pics for t in (i.at, i.end) if t < length)})
    out: list[tuple[float, float, list[_Item]]] = []
    for a, b in zip(edges, edges[1:]):
        if b - a < 0.005:
            continue
        seen: list[_Item] = []
        for i in pics:
            if i.at <= a + 0.002 and i.end >= b - 0.002:
                seen.append(i)
                if _covers_frame(i, doc):
                    break
        if out and [id(i) for i in out[-1][2]] == [id(i) for i in seen]:
            out[-1] = (out[-1][0], b, seen)
        else:
            out.append((a, b, seen))
    return out


def _is_still(doc: FCPDocument, it: _Item) -> bool:
    if it.el.tag == "video":
        ref = doc.get_asset(it.el.attrib.get("ref", ""))
        return ref is not None  # a generator has no asset, and most of them move
    tm = it.el.find("timeMap")
    return tm is not None and len({p.attrib.get("value") for p in tm.findall("timept")}) == 1


def _movement(it: _Item) -> list[tuple[float, float]]:
    """Timeline spans in which this picture is animated."""
    if it.el.find("adjust-crop/pan-rect") is not None:
        return [(it.at, it.end)]
    spans: list[tuple[float, float]] = []
    start = it.clip.start.to_seconds()
    for host in it.el:
        if not host.tag.startswith("adjust-") or host.tag == "adjust-volume":
            continue
        for param in host.findall("param"):
            curve = read_curve(host, param.attrib.get("name", ""))
            for (t0, v0), (t1, v1) in zip(curve, curve[1:]):
                if v0 != v1:
                    spans.append((it.at + t0.to_seconds() - start, it.at + t1.to_seconds() - start))
    return spans


def _past_the_end(doc: FCPDocument, it: _Item) -> float:
    """Seconds of the clip, in the file's time, that lie after the end of the file."""
    asset = doc.get_asset(it.el.attrib.get("ref", "")) if it.el.tag == "asset-clip" else None
    if asset is None:
        return 0.0
    length = RationalTime.parse(asset.attrib.get("duration", "0s")).to_seconds()
    if length <= 0:  # stills
        return 0.0
    end = RationalTime.parse(asset.attrib.get("start", "0s")).to_seconds() + length
    points = it.el.findall("timeMap/timept")
    used = max(RationalTime.parse(p.attrib["value"]).to_seconds() for p in points) if points else (it.clip.start + it.clip.duration).to_seconds()
    return used - end


def _longest_rest(a: float, b: float, busy: list[tuple[float, float]]) -> tuple[float, float]:
    """The longest stretch of ``a..b`` that no span in ``busy`` touches, as (start, length)."""
    best, cursor = (a, 0.0), a
    for s, e in sorted([*busy, (b, b)]):
        s, e = max(a, min(s, b)), max(a, min(e, b))
        if s - cursor > best[1]:
            best = (cursor, s - cursor)
        cursor = max(cursor, e)
    return best


def _text_width(it: _Item) -> float:
    """Rough width of the longest line, as a share of the frame height."""
    styles = {d.attrib.get("id"): d.find("text-style") for d in it.el.findall("text-style-def")}
    line, widest = 0.0, 0.0
    for run in it.el.findall("text/text-style"):
        st = styles.get(run.attrib.get("ref"))
        size = float(st.attrib.get("fontSize", 60)) if st is not None else 60.0
        font = st.attrib.get("font", "") if st is not None else ""
        for n, part in enumerate((run.text or "").split("\n")):
            if n:
                line = 0.0
            line += text_width(part, font, size)
            widest = max(widest, line)
    tr = it.el.find("adjust-transform")
    return widest * (parse_pair(tr.attrib.get("scale"), (1.0, 1.0))[0] if tr is not None else 1.0)


def _positions(it: _Item) -> list[tuple[float, float]]:
    tr = it.el.find("adjust-transform")
    if tr is None:
        return [(0.0, 0.0)]
    curve = read_curve(tr, "position")
    return [(v[0], v[1]) for _, v in curve] or [parse_pair(tr.attrib.get("position"), (0.0, 0.0))]


def _uncovered(it: _Item, half_w: float) -> float | None:
    """When a full-size picture first leaves part of the frame empty for more than a moment."""
    tr = it.el.find("adjust-transform")
    scale, position = read_curve(tr, "scale"), read_curve(tr, "position")
    fixed_scale, fixed_position = parse_pair(tr.attrib.get("scale"), (1.0, 1.0)), parse_pair(tr.attrib.get("position"), (0.0, 0.0))
    moving = bool(scale or position)
    step, since = 0.1, None
    for n in range(min(600, int((it.end - it.at) / step) + 1) if moving else 1):
        t = it.at + n * step
        local = it.clip.start + RationalTime.from_seconds(n * step)
        sx, sy = sample_curve(scale, local, fixed_scale)
        x, y = sample_curve(position, local, fixed_position)
        gap = min(sx, sy) >= 0.97 and (abs(x) > half_w * (sx - 1) + 0.5 or abs(y) > 50 * (sy - 1) + 0.5)
        if not gap:
            since = None
        elif since is None:
            since = t
        # Entrances and whip pans uncover the frame for an instant on purpose.
        if since is not None and (not moving or t - since >= 0.4):
            return since
    return None


def audit(doc: FCPDocument) -> dict[str, Any]:
    """Return measurements, problems, and how the edit compares with the profile."""
    prof = profiles.active()
    want = prof.section("targets")
    w, h = doc.canvas_size
    half_w = w / h * 50.0
    length = RationalTime.parse(doc.sequence.attrib.get("duration", "0s")).to_seconds()
    items = _items(doc)
    sections = _sections(items, length, doc)
    texts = [i for i in items if i.kind == "text"]
    issues: list[dict[str, Any]] = []

    def report(code: str, severity: str, message: str, fix: str, it: _Item | None = None, **extra: Any) -> None:
        entry: dict[str, Any] = {"code": code, "severity": severity, "message": message, "fix": fix}
        if it is not None:
            entry.update(id=it.clip.clip_id, at=round(it.at, 3))
        issues.append({**entry, **extra})

    # --- mistakes in any style
    if not items:
        report("empty", "problem", "The timeline is empty", "Add clips with story build, apply, or clip add")
        want = {}
    for a, b, seen in sections:
        covered = [(t.at, t.end) for t in texts]
        at, rest = _longest_rest(a, b, covered)
        if not seen and rest > FLICKER:
            # A flicker is a mistake and so is a long hole, but a black second can be the joke.
            report("black_screen", "style" if 0.6 <= rest <= 2 else "problem", f"Nothing on screen for {rest:.2f}s", "Cover it with clip overlay, clip card, or generator solid, or remove the time", at=round(at, 3), duration=round(rest, 3))

    if flickers := black_holes(doc, FLICKER, items):
        report("black_flicker", "problem", f"The screen flickers black in {len(flickers)} place{'s' if len(flickers) > 1 else ''}, where one picture ends just before the next", "fcp-cli clip close-holes <project>",
               at=round(flickers[0][0], 3), places=[[round(a, 3), round(b - a, 3)] for a, b in flickers])

    for it in texts:
        if all(abs(x) > half_w or abs(y) > 50 for x, y in _positions(it)):
            report("off_screen", "problem", f"Text {it.clip.name!r} is outside the frame", f"Keep position within {w // 2} pixels sideways and {h // 2} up or down", it)
        elif it.el.tag == "title" and _text_width(it) > w / h:
            report("text_too_wide", "problem", f"Text {it.clip.name!r} is probably wider than the screen", "Shorten it, break it with a line break, or use a smaller font_size", it)

    lowest = {id(seen[-1]) for _, _, seen in sections if seen}
    for it in items:
        tr = it.el.find("adjust-transform")
        if it.kind != "picture" or tr is None:
            continue
        sx, sy = parse_pair(tr.attrib.get("scale"), (1.0, 1.0))
        spots = _positions(it)
        if all(abs(x) > half_w * (1 + sx) or abs(y) > 50 * (1 + sy) for x, y in spots):
            report("off_screen", "problem", f"{it.clip.name!r} is outside the frame", "Move it closer to the center with motion transform", it)
        elif id(it) in lowest and it.el.find("adjust-crop") is None:
            shown = _uncovered(it, half_w)
            if shown is not None:
                report("edge_visible", "problem", f"The edge of {it.clip.name!r} shows inside the frame", "Raise its scale, or move it back to the center", it, at=round(shown, 3))

    frame = doc.frame_duration.to_seconds()
    for it in items:
        missing = _past_the_end(doc, it)
        if missing > frame * 1.5:
            report("runs_past_media", "problem", f"{it.clip.name!r} needs {missing:.2f}s more than its file has", "Shorten it, start earlier in the file, or slow it down", it, duration=round(missing, 3))

    lanes: dict[int, list[_Item]] = {}
    for it in items:
        # Overlapping sounds just mix, and Final Cut Pro itself puts them on one layer.
        if "lane" in it.el.attrib and it.kind != "sound":
            lanes.setdefault(it.clip.lane, []).append(it)
    for lane, group in lanes.items():
        group.sort(key=lambda i: i.at)
        for left, right in zip(group, group[1:]):
            if left.end - right.at > frame * 1.5:
                report("overlap", "problem", f"{right.clip.name!r} starts before {left.clip.name!r} ends, both on layer {lane}", "Leave lane out so a free layer is chosen", right)

    # --- the profile's taste
    limit = want.get("max_still_seconds")
    if limit:
        for a, b, seen in sections:
            if not seen or not all(_is_still(doc, i) for i in seen):
                continue
            busy = [s for i in seen for s in _movement(i)] + [(t.at, t.at) for t in texts] + [(t.end, t.end) for t in texts]
            at, rest = _longest_rest(a, b, busy)
            if rest > limit:
                report("nothing_moves", "style", f"The picture is completely still for {rest:.1f}s", "Add motion drift or motion zoom-to, or show something new", at=round(at, 3), duration=round(rest, 3))

    minutes = length / 60 or 1.0
    changes = [a for i, (a, _, seen) in enumerate(sections) if seen or i]
    main_sound = [i for i in items if i.clip.lane == 0 and (i.kind == "sound" or i.el.tag == "asset-clip")]
    misnamed = misnamed_sounds(doc, [i.clip for i in items])

    def role(it: _Item) -> str:
        return misnamed.get(id(it.el)) or (written_role(it.el) if "audioRole" in it.el.attrib else "")

    music = [i for i in items if role(i) == "music"]
    measured: dict[str, Any] = {
        "duration": round(length, 2),
        "visual_changes_per_min": round(len(changes) / minutes, 1),
        "voice_cuts_per_min": round(len(main_sound) / minutes, 1),
        "titles_per_min": round(sum(t.el.tag == "title" and t.end - t.at >= 0.3 and not t.clip.name.startswith("Cap: ") for t in texts) / minutes, 1),
        "sfx_per_min": round(sum(role(i) == "effects" for i in items) / minutes, 1),
        "songs": len(music),
    }
    if length >= 30:
        measured["opening_visual_changes_per_min"] = 2.0 * sum(a < 30 for a in changes)
    for key, (more, less) in ADVICE.items():
        if key in want and key in measured:
            low, high = want[key]
            if not low <= measured[key] <= high:
                report(key, "style", f"{key.replace('_', ' ')} is {measured[key]:g}, usually {low} to {high}", more if measured[key] < low else less, measured=measured[key], target=want[key])

    for it in items:
        if id(it.el) in misnamed:
            kind = misnamed[id(it.el)]
            report("role", "style", f"{it.clip.name!r} runs quietly under the voice, but its role is dialogue", f"fcp-cli audio role <project> id:{it.clip.clip_id} {kind}", it)

    if "music_db" in want:
        low, high = want["music_db"]
        for it in music:
            vol = it.el.find("adjust-volume")
            db = float(vol.attrib.get("amount", "0dB").replace("dB", "")) if vol is not None else 0.0
            if not low <= db <= high:
                report("music_level", "style", f"Music {it.clip.name!r} is at {db:g} dB, usually {low} to {high}", f"fcp-cli audio volume <project> id:{it.clip.clip_id} --db {(low + high) / 2:g}", it, measured=db, target=[low, high])

    issues.sort(key=lambda i: (i["severity"] != "problem", i.get("at", 0)))
    out: dict[str, Any] = {
        "passed": not any(i["severity"] == "problem" for i in issues),
        "profile": prof.name,
        "measured": measured,
        "issues": issues[:MAX_ISSUES],
    }
    if len(issues) > MAX_ISSUES:
        out["more_issues"] = len(issues) - MAX_ISSUES
    return out
