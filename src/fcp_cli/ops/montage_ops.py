"""Music-driven montages: cuts, speed changes, and hits that land on the beat."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fcp_cli.core.beats import detect_beats
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.media import probe_media
from fcp_cli.core.selectors import resolve_one
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.audio_ops import add_music, add_sfx
from fcp_cli.ops.effects_ops import add_flash_frame
from fcp_cli.ops.look_ops import apply_look, blur_background
from fcp_cli.ops.motion_ops import _add_window, _ensure_transform, _scale_at, apply_shake, apply_slide, apply_zoom, apply_zoom_punch
from fcp_cli.ops.speed_ops import set_velocity
from fcp_cli.ops.timeline_ops import add_clip, crop_to_region

ACCENTS = ("punch", "flash", "shake", "whip", "glitch", "none")
FRAMINGS = ("fit", "fill", "blur")


def plan_cuts(
    beats: list[float],
    count: int,
    *,
    start: float,
    beats_per_cut: list[int],
    drop: float | None,
    after_drop: int,
) -> list[tuple[float, float, bool]]:
    """Choose ``(from, to, after_drop)`` music times for ``count`` shots.

    ``beats_per_cut`` repeats until the drop; from the drop on every shot lasts
    ``after_drop`` beats, and a cut always lands exactly on the drop.
    """
    grid = [b for b in beats if b >= start - 0.01]
    if len(grid) < 2:
        raise FcpCliError(f"No beats found after {start:.2f}s in the music", hint="Choose an earlier music start")
    drop_i = min(range(len(grid)), key=lambda i: abs(grid[i] - drop)) if drop is not None and drop > grid[0] else None
    step = grid[-1] - grid[-2]
    shots: list[tuple[float, float, bool]] = []
    i = 0
    while len(shots) < count:
        past = drop_i is not None and i >= drop_i
        j = i + (after_drop if past else beats_per_cut[len(shots) % len(beats_per_cut)])
        if drop_i is not None and i < drop_i < j:
            j = drop_i
        while j >= len(grid):
            grid.append(grid[-1] + step)
        shots.append((grid[i], grid[j], past))
        i = j
    return shots


def beat_montage(
    doc: FCPDocument,
    media: list[Any],
    music_path: str | Path,
    *,
    music_in: float = 0.0,
    beats_per_cut: list[int] | None = None,
    after_drop: int = 1,
    align_drop: bool = True,
    velocity: bool = True,
    fast: float = 2.2,
    slow: float = 0.4,
    accents: list[str] | None = None,
    accent_every: int = 1,
    framing: str = "fill",
    look: str | None = None,
    drop_look: str | None = "glitch",
    impact_sfx: str | None = "impact",
    music_db: float = -6.0,
    shots: int | None = None,
) -> dict[str, Any]:
    """Build a TikTok-style edit: every cut on a beat, speed ramps, and hits on the drop.

    ``media`` items are paths or ``{"file", "in"}``; they repeat when ``shots`` asks
    for more than there are, each time from a later point in the source.
    ``framing``: ``fill`` crops to the frame, ``blur`` adds a blurred background,
    ``fit`` leaves bars. Shots are added to the end of the main storyline.
    """
    if not media:
        raise FcpCliError("A montage needs at least one clip")
    if framing not in FRAMINGS:
        raise FcpCliError(f"Unknown framing {framing!r}", hint=f"Use one of: {', '.join(FRAMINGS)}")
    cycle = accents if accents is not None else ["punch", "flash", "whip", "shake"]
    bad = [a for a in cycle if a not in ACCENTS]
    if bad:
        raise FcpCliError(f"Unknown accent {bad[0]!r}", hint=f"Use any of: {', '.join(ACCENTS)}")
    pattern = beats_per_cut or [2, 2, 1, 1]
    if any(b < 1 for b in [*pattern, after_drop]):
        raise FcpCliError("beats_per_cut and after_drop must be 1 or more")

    fd = doc.frame_duration
    items = [{"file": m} if isinstance(m, (str, Path)) else dict(m) for m in media]
    for i, it in enumerate(items):
        if "file" not in it or set(it) - {"file", "in", "region"}:
            raise FcpCliError(f"media[{i}] must be a path or {{\"file\": ..., \"in\": seconds, \"region\": [left, top, right, bottom]}}")
    count = shots or len(items)
    song = detect_beats(music_path, start=music_in)
    drops = song["drops"]
    drop = max(drops, key=lambda d: d["lift_db"])["time"] if align_drop and drops else None
    cuts = plan_cuts(song["beats"], count, start=music_in, beats_per_cut=pattern, drop=drop, after_drop=after_drop)

    summary = doc.summary()
    begin = RationalTime.parse(summary["duration"])
    zero = cuts[0][0]
    edges = [(begin + RationalTime.from_seconds(c[0] - zero)).snap_to_frame(fd) for c in cuts]
    edges.append((begin + RationalTime.from_seconds(cuts[-1][1] - zero)).snap_to_frame(fd))
    used: dict[int, float] = {}
    ids: list[str] = []
    notes: list[str] = []
    for i, (_, _, past) in enumerate(cuts):
        slot = i % len(items)
        it = items[slot]
        info = probe_media(it["file"])
        dur = edges[i + 1] - edges[i]
        need = dur.to_seconds() * (max(fast, 1.0) if velocity else 1.0)
        src_in = used.get(slot, float(RationalTime.parse(it.get("in", 0), frame_duration=fd).to_seconds()))
        if not info.is_still:
            length = info.duration.to_seconds()
            if length < dur.to_seconds():
                raise FcpCliError(
                    f"{Path(it['file']).name} is {length:.2f}s long, too short for a {dur.to_seconds():.2f}s shot",
                    hint="Use fewer beats per cut, or a longer clip",
                )
            if src_in + dur.to_seconds() > length:
                src_in = max(0.0, length - need) if i < len(items) else 0.0
        res = add_clip(doc, it["file"], in_time=src_in, duration=dur, conform="fill" if framing == "fill" and not it.get("region") else None)
        used[slot] = src_in + need
        sel = f"id:{res['id']}"
        clip = resolve_one(doc.sequence, sel, frame_duration=fd)
        if it.get("region"):
            crop_to_region(doc, clip.element, it["region"])
        if clip.element.tag == "asset-clip" and info.has_audio:
            clip.element.attrib["srcEnable"] = "video"
        if info.is_still:
            apply_zoom(doc, sel, start_scale=1.0 if i % 2 == 0 else 1.12, end_scale=1.12 if i % 2 == 0 else 1.0)
        elif velocity and dur.to_seconds() >= 0.3:
            # Land the slow, readable part on the beat that starts the second half.
            set_velocity(doc, sel, fast=fast, slow=slow)
        if framing == "blur" and not it.get("region"):
            blur_background(doc, sel)
        ids.append(res["id"])
        at = edges[i]
        is_drop = past and (i == 0 or not cuts[i - 1][2])
        if is_drop:
            add_flash_frame(doc, at, duration_frames=5)
            apply_shake(doc, sel, style="impact", intensity=1.4, duration=min(0.5, dur.to_seconds()))
            if drop_look:
                apply_look(doc, sel, drop_look, sfx=False)
            if impact_sfx:
                add_sfx(doc, impact_sfx, at_time=at)
        elif i > 0 and i % accent_every == 0 and cycle:
            kind = cycle[(i // accent_every - 1) % len(cycle)]
            if kind == "punch" and not info.is_still:
                apply_zoom_punch(doc, sel, peak_scale=1.22, settle_scale=1.06, punch_dur=min(0.2, dur.to_seconds() / 2))
            elif kind == "flash":
                add_flash_frame(doc, at, duration_frames=3, peak_opacity=0.7)
            elif kind == "shake":
                apply_shake(doc, sel, style="impact", duration=min(0.3, dur.to_seconds()))
            elif kind == "whip":
                apply_slide(doc, sel, direction="left" if i % 4 < 2 else "right", duration=min(0.18, dur.to_seconds() / 2))
            elif kind == "glitch":
                apply_look(doc, sel, "glitch", sfx=False)
        if look:
            apply_look(doc, sel, look, sfx=False)
    total = edges[-1] - begin
    music = add_music(
        doc, music_path, at_time=begin, in_time=zero, duration=total, volume_db=music_db,
        fade_in="0s" if zero > 0 else "0.05s", fade_out="0.6s", lane=None,
    )
    if song["confidence"] == "low":
        notes.append("The beat is unclear in this track; check a few cuts by ear.")
    if align_drop and drop is None:
        notes.append("No clear drop found; the cut pattern runs to the end.")
    return {
        "ids": ids,
        "shots": len(ids),
        "bpm": song["bpm"],
        "beat_confidence": song["confidence"],
        "drop_at": (begin + RationalTime.from_seconds(drop - zero)).snap_to_frame(fd).to_fcpxml() if drop is not None and any(c[2] for c in cuts) else None,
        "music_id": music["id"],
        "timeline_offset": begin.to_fcpxml(),
        "duration": total.to_fcpxml(),
        "notes": notes,
    }


def beat_pulse(
    doc: FCPDocument,
    selector: str,
    *,
    music_path: str | Path | None = None,
    times: list[float] | None = None,
    music_offset: float = 0.0,
    scale: float = 1.08,
    every: int = 1,
    max_pulses: int = 60,
) -> dict[str, Any]:
    """Make a clip bump in size on the beat.

    Give ``times`` (timeline seconds), or ``music_path`` with ``music_offset``: the
    timeline second at which the song's own time zero falls.
    """
    if times is None and music_path is None:
        raise FcpCliError("beat pulse needs either times or music_path")
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    t0 = clip.timeline_offset.to_seconds()
    t1 = t0 + clip.duration.to_seconds()
    found = list(times) if times is not None else [b + music_offset for b in detect_beats(music_path)["beats"]]  # type: ignore[arg-type]
    hits = [t for t in found[:: max(1, every)] if t0 <= t < t1 - 0.1][:max_pulses]
    if not hits:
        raise FcpCliError(f"No beats fall inside '{clip.name}' ({t0:.2f}s to {t1:.2f}s)", hint="Check music_offset or the clip")
    tr = _ensure_transform(clip.element)
    one = fd.to_seconds()
    for t, following in zip(hits, [*hits[1:], t1]):
        # Full size exactly on the beat, then settle: starting to grow on the beat looks late.
        peak = clip.start + RationalTime.from_seconds(t - t0).snap_to_frame(fd)
        base = _scale_at(tr, peak)
        settle = peak + RationalTime.from_seconds(max(one * 2, min(0.24, following - t - 2 * one))).snap_to_frame(fd)
        points = [(peak, base * scale), (settle, base)]
        if peak.value > clip.start.value:
            points.insert(0, (peak - fd, base))
        _add_window(tr, "scale", [(at, (v, v), "ease") for at, v in points])
    return {"id": clip.clip_id, "pulses": len(hits), "times": [round(t, 3) for t in hits[:20]]}
