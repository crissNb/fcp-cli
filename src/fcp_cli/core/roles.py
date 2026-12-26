"""What a sound is there for: speech, music, or an effect.

A clip's role says so, except after editing by hand: Final Cut Pro gives every file
that is dropped on a timeline the role dialogue, songs and effects included.
"""

from __future__ import annotations

from statistics import median
from typing import Iterable
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument, is_silent
from fcp_cli.core.selectors import ResolvedClip, collect_clips

UNDER_DB = 10.0  # a sound set this much lower than the speech over it is not speech
SONG_SECONDS = 5.0


def written_role(el: ET.Element) -> str:
    """The main role in the file, without its subrole. A clip without one is dialogue."""
    return (el.attrib.get("audioRole") or el.attrib.get("role") or "dialogue").split(".")[0].lower()


def volume_setting(el: ET.Element) -> float:
    """The clip's volume in dB; the middle value when it is animated."""
    volume = el.find("adjust-volume")
    if volume is None:
        return 0.0
    points = [float(k.attrib["value"].removesuffix("dB")) for k in volume.findall("param/keyframeAnimation/keyframe")]
    return median(points) if points else float(volume.attrib.get("amount", "0dB").removesuffix("dB"))


def misnamed_sounds(doc: FCPDocument, clips: Iterable[ResolvedClip] | None = None) -> dict[int, str]:
    """Sounds whose role says dialogue but that run quietly under other speech.

    Returns ``{id(element): "music" or "effects"}``. Two people talking at once stay
    dialogue, because their volumes are alike.
    """
    assets = {a.attrib["id"]: a for a in doc.resources.findall("asset")}
    spoken: list[tuple[ResolvedClip, float, float, float, bool]] = []
    for clip in clips if clips is not None else collect_clips(doc.sequence):
        el = clip.element
        asset = assets.get(el.attrib.get("ref", ""))
        if el.tag not in ("asset-clip", "audio") or asset is None or asset.attrib.get("hasAudio") != "1":
            continue
        if el.attrib.get("enabled") == "0" or is_silent(el) or written_role(el) != "dialogue":
            continue
        only_sound = clip.lane != 0 and (el.tag == "audio" or el.attrib.get("srcEnable") == "audio" or asset.attrib.get("hasVideo") != "1")
        at = clip.timeline_offset.to_seconds()
        spoken.append((clip, at, at + clip.duration.to_seconds(), volume_setting(el), only_sound))

    out: dict[int, str] = {}
    for clip, at, end, level, only_sound in spoken:
        if not only_sound or end <= at:
            continue
        covered, cursor = 0.0, at
        for a, b in sorted((max(at, a), min(end, b)) for o, a, b, v, _ in spoken if o is not clip and v - level >= UNDER_DB):
            if b > cursor:
                covered += b - max(a, cursor)
                cursor = b
        if covered >= (end - at) / 2:
            out[id(clip.element)] = "music" if end - at >= SONG_SECONDS else "effects"
    return out
