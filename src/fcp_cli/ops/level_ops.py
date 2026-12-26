"""Measure how loud speech is against everything else, from the media files themselves.

A volume setting says nothing about how loud a clip is: a quiet song at 0 dB can be
inaudible and a loud effect at -9 dB can cover a sentence. Every audible clip is read
with ffmpeg, reduced to its level per ``STEP``, and added up at its place, speed, and
volume. Only the range that carries speech is compared, so deep bass does not count as
covering a voice.
"""

from __future__ import annotations

from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
from operator import mul
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli import profiles
from fcp_cli.core.document import FCPDocument, is_silent
from fcp_cli.core.errors import ToolError
from fcp_cli.core.preview import _source_time
from fcp_cli.core.roles import misnamed_sounds, written_role
from fcp_cli.core.selectors import ResolvedClip, collect_clips
from fcp_cli.core.timecode import RationalTime

RATE = 16000
STEP = 0.1  # seconds
SPEECH_BAND = "highpass=f=200,lowpass=f=5000"
SILENT_DB = -60.0  # quieter than this is not heard at all
COVERED_DB = 3.0  # speech is hard to follow when the rest is nearly as loud
COVERED_SECONDS = 0.4  # a single hit may cover a syllable
JOIN_SECONDS = 0.35  # covered moments this close together are one place
CONSTANT_SECONDS = 0.6  # a sound this long under speech is a layer, not a hit
INAUDIBLE_DB = 32.0  # music this far under the voice might as well not be there
MAX_ISSUES = 30


@dataclass
class _Sound:
    clip: ResolvedClip
    path: str
    asset: ET.Element
    role: str
    levels: dict[int, float] | None = None  # power per step of the timeline


def _db(power: float) -> float:
    return 10 * math.log10(power) if power > 1e-12 else -120.0


def _sounds(doc: FCPDocument) -> list[_Sound]:
    assets = {a.attrib["id"]: a for a in doc.resources.findall("asset")}
    out: list[_Sound] = []
    clips = collect_clips(doc.sequence)
    misnamed = misnamed_sounds(doc, clips)
    for clip in clips:
        el = clip.element
        asset = assets.get(el.attrib.get("ref", ""))
        if el.tag not in ("asset-clip", "audio") or asset is None or asset.attrib.get("hasAudio") != "1":
            continue
        if el.attrib.get("enabled") == "0" or is_silent(el):
            continue
        role = misnamed.get(id(el)) or written_role(el)
        path = doc.get_asset_media_path(asset.attrib["id"])
        out.append(_Sound(clip, path or "", asset, role))
    return out


def _gain(clip: ResolvedClip, local: float) -> float:
    """Volume in dB ``local`` seconds into the clip."""
    volume = clip.element.find("adjust-volume")
    if volume is None:
        return 0.0
    db = float(volume.attrib.get("amount", "0dB").removesuffix("dB"))
    param = volume.find("param")
    if param is None:
        return db
    start = clip.start.to_seconds()
    points = sorted(
        (RationalTime.parse(k.attrib["time"]).to_seconds() - start, float(k.attrib["value"].removesuffix("dB")))
        for k in param.findall("keyframeAnimation/keyframe")
    )
    if points:
        db = points[0][1] if local <= points[0][0] else points[-1][1]
        for (t0, v0), (t1, v1) in zip(points, points[1:]):
            if t0 <= local <= t1 and t1 > t0:
                db = v0 + (v1 - v0) * (local - t0) / (t1 - t0)
                break
    share = 1.0
    for name, passed in (("fadeIn", local), ("fadeOut", clip.duration.to_seconds() - local)):
        fade = param.find(name)
        length = RationalTime.parse(fade.attrib["duration"]).to_seconds() if fade is not None else 0.0
        if length > 0:
            share *= max(0.0, min(1.0, passed / length))
    return db + (20 * math.log10(share) if share > 1e-6 else -120.0)


def _read(path: str, start: float, length: float) -> list[float]:
    """Power of each ``STEP`` of a file, in the range that carries speech."""
    cmd = [shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-ss", f"{start:.4f}", "-t", f"{length:.4f}", "-i", path,
           "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-af", SPEECH_BAND, "-f", "s16le", "-"]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        raise ToolError(f"Could not read audio from {Path(path).name}: {proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
    data = array("h")
    data.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    size = int(RATE * STEP)
    parts = (data[i: i + size] for i in range(0, len(data), size))
    return [sum(map(mul, p, p)) / len(p) / 32768**2 for p in parts]


def _measure(sound: _Sound) -> None:
    clip = sound.clip
    at, length = clip.timeline_offset.to_seconds(), clip.duration.to_seconds()
    steps: list[tuple[int, float, float, float]] = []  # step, share of it covered, gain, source time
    for n in range(int(at / STEP), math.ceil((at + length) / STEP - 1e-6)):
        begin, end = max(at, n * STEP), min(at + length, (n + 1) * STEP)
        middle = (begin + end) / 2
        gain = _gain(clip, middle - at)
        if end - begin > 1e-3 and gain > SILENT_DB:
            steps.append((n, (end - begin) / STEP, gain, _source_time(clip, middle, sound.asset)))
    if not steps:
        sound.levels = {}
        return
    first, last = min(s[3] for s in steps), max(s[3] for s in steps)
    if last - first < 1e-3 and len(steps) > 1:  # a frozen picture has no sound
        sound.levels = {}
        return
    begin = max(0.0, first - STEP / 2)
    power = _read(sound.path, begin, last - begin + STEP)
    sound.levels = {}
    for n, share, gain, source in steps:
        i = int((source - begin) / STEP)
        if i < len(power):
            sound.levels[n] = power[i] * share * 10 ** (gain / 10)


def _stretches(steps: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in steps:
        if out and (n - out[-1][-1]) * STEP <= JOIN_SECONDS:
            out[-1].append(n)
        else:
            out.append([n])
    return out


def level_report(doc: FCPDocument) -> dict[str, Any]:
    """Return the measured levels and every place where speech is covered."""
    if shutil.which("ffmpeg") is None:
        raise ToolError("ffmpeg is required to measure levels", code="missing_tool", hint="Install it with: brew install ffmpeg")
    prof = profiles.active()
    want = prof.section("targets")
    every = _sounds(doc)
    sounds = [s for s in every if s.path and Path(s.path).is_file()]
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        list(pool.map(_measure, sounds))

    speech: dict[int, float] = {}
    rest: dict[int, float] = {}
    for s in sounds:
        total = speech if s.role == "dialogue" else rest
        for n, power in (s.levels or {}).items():
            total[n] = total.get(n, 0.0) + power
    # Breaths and the gaps between words are not speech: compare with the louder half.
    loud = sorted(speech.values(), reverse=True)
    loud = loud[: max(1, len(loud) // 2)]
    voice = sum(loud) / len(loud) if loud else 0.0
    spoken = sorted(n for n, power in speech.items() if voice and power > voice / 30)

    issues: list[dict[str, Any]] = []
    others = [s for s in sounds if s.role != "dialogue"]
    covered = [n for n in spoken if _db(speech[n]) - _db(rest.get(n, 0.0)) < COVERED_DB]
    causes: dict[int, tuple[_Sound, list[tuple[float, float, float]]]] = {}  # (at, duration, margin) by clip
    for stretch in _stretches(covered):
        if len(stretch) * STEP < COVERED_SECONDS - 1e-6:
            continue
        margin = _db(sum(speech[n] for n in stretch)) - _db(sum(rest[n] for n in stretch))
        cause = max(others, key=lambda s: sum((s.levels or {}).get(n, 0.0) for n in stretch))
        causes.setdefault(id(cause), (cause, []))[1].append((stretch[0] * STEP, (stretch[-1] - stretch[0] + 1) * STEP, margin))
    for cause, places in causes.values():
        at, length, margin = min(places, key=lambda p: p[2])
        now = _gain(cause.clip, at + length / 2 - cause.clip.timeline_offset.to_seconds())
        better = math.floor(now + margin - COVERED_DB - 3)
        issue = {
            "code": "speech_covered", "severity": "problem", "id": cause.clip.clip_id, "at": round(at, 1), "duration": round(length, 1),
            "margin_db": round(margin, 1), "suggested_db": better,
            "message": f"{cause.clip.name!r} covers the voice" + (f" in {len(places)} places" if len(places) > 1 else ""),
            "fix": f"fcp-cli audio volume <project> id:{cause.clip.clip_id} --db {better:g}, or move it into a pause",
        }
        if len(places) > 1:
            issue["places"] = [[round(p[0], 1), round(p[1], 1)] for p in places]
        issues.append(issue)

    measured: dict[str, Any] = {"speech_db": round(_db(voice), 1) if voice else None}
    target = want.get("music_under_speech_db")
    under: list[tuple[float, float]] = []  # (dB under the voice, seconds) for each song that plays under speech
    talking = set(spoken)
    for s in sounds:
        if s.role != "music" or not s.levels or not voice:
            continue
        both = [p for n, p in s.levels.items() if n in talking]
        if len(both) * STEP < 1:
            continue
        gap = _db(voice) - _db(sum(both) / len(both))
        under.append((gap, len(both) * STEP))
        base = {"id": s.clip.clip_id, "at": round(s.clip.timeline_offset.to_seconds(), 1), "severity": "style", "under_speech_db": round(gap, 1)}
        if gap > max(INAUDIBLE_DB, target[1] if target else 0):
            issues.append({**base, "code": "music_inaudible", "message": f"Music {s.clip.name!r} is {gap:.0f} dB under the voice and can hardly be heard",
                           "fix": "Raise it, or add it with loudness instead of volume_db"})
        elif target and not target[0] <= gap <= target[1]:
            issues.append({**base, "code": "music_under_speech", "message": f"Music {s.clip.name!r} is {gap:.0f} dB under the voice, usually {target[0]} to {target[1]}",
                           "fix": f"Change its volume by {gap - sum(target) / 2:+.0f} dB"})
    if under:
        measured["music_under_speech_db"] = round(sum(g * t for g, t in under) / sum(t for _, t in under), 1)

    least = want.get("effects_under_speech_db")
    flagged = {i["id"] for i in issues}
    for s in others if least and voice else []:
        both = [n for n, p in (s.levels or {}).items() if n in talking and _db(p) > SILENT_DB]
        if s.role == "music" or s.clip.clip_id in flagged or len(both) * STEP < CONSTANT_SECONDS - 1e-6:
            continue
        gap = _db(voice) - _db(sum((s.levels or {})[n] for n in both) / len(both))
        if gap < least[0]:
            now = _gain(s.clip, (min(both) + 0.5) * STEP - s.clip.timeline_offset.to_seconds())
            better = math.floor(now + gap - least[0])
            issues.append({
                "code": "effect_under_speech", "severity": "style", "id": s.clip.clip_id, "at": round(min(both) * STEP, 1),
                "duration": round(len(both) * STEP, 1), "under_speech_db": round(gap, 1), "suggested_db": better,
                "message": f"{s.clip.name!r} plays {gap:.0f} dB under the voice, usually at least {least[0]:g}",
                "fix": f"fcp-cli audio mute <project> id:{s.clip.clip_id}, or audio volume --db {better:g}, or move it into a pause",
            })

    issues.sort(key=lambda i: (i["severity"] != "problem", i["at"]))
    out: dict[str, Any] = {
        "passed": not any(i["severity"] == "problem" for i in issues),
        "profile": prof.name,
        "measured": measured,
        "issues": issues[:MAX_ISSUES],
    }
    if len(issues) > MAX_ISSUES:
        out["more_issues"] = len(issues) - MAX_ISSUES
    if missing := sorted({s.clip.name for s in every if s not in sounds}):
        out["not_measured"] = missing
    return out
