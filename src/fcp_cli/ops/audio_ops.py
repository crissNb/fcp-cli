"""Audio operations: volume/fades, ducking, enhancements, pan, mute, AudioUnit/effectBundle FX, music, and SFX."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

from fcp_cli.catalog.registry import get_registry
from fcp_cli.core.document import FCPDocument, is_silent
from fcp_cli.core.media import analyze_loudness, probe_media
from fcp_cli.core.errors import FcpCliError, NotFoundError, ToolError
from fcp_cli.core.geometry import merge_window, read_curve, sample_curve, write_curve
from fcp_cli.core.roles import misnamed_sounds
from fcp_cli.core.selectors import collect_clips, resolve_one, resolve_selector
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.speed_ops import set_speed
from fcp_cli.ops.timeline_ops import overlay_clip

MAX_VOLUME_DB = 12.0  # as far as the volume slider in Final Cut Pro goes


def _ensure_adjust_volume(el: ET.Element) -> ET.Element:
    av = el.find("adjust-volume")
    if av is None:
        av = ET.SubElement(el, "adjust-volume")
    return av


def _ensure_volume_param(av: ET.Element) -> ET.Element:
    for p in av.findall("param"):
        if p.attrib.get("name") == "amount":
            return p
    return ET.SubElement(av, "param", {"name": "amount"})


def _ensure_audio_channel_source(doc: FCPDocument, el: ET.Element) -> ET.Element:
    acs = el.find("audio-channel-source")
    if acs is not None:
        return acs
    channels = 2
    ref = el.attrib.get("ref")
    if ref:
        asset = doc.get_asset(ref)
        if asset is not None and asset.attrib.get("audioChannels"):
            try:
                channels = max(1, int(asset.attrib["audioChannels"]))
            except ValueError:
                pass
    src_ch = "1" if channels == 1 else ", ".join(str(i) for i in range(1, channels + 1))
    return ET.SubElement(el, "audio-channel-source", {"srcCh": src_ch})


def set_volume(
    doc: FCPDocument,
    selector: str,
    *,
    db: float | None = None,
    fade_in: TimeLike | None = None,
    fade_out: TimeLike | None = None,
    fade_in_type: str = "easeIn",
    fade_out_type: str = "easeOut",
    keyframes: list[tuple[TimeLike, float]] | None = None,
) -> dict[str, Any]:
    """Set clip volume (dB), fades, and/or keyframes.

    Strictly nests ``<fadeIn>``, ``<fadeOut>``, and ``<keyframeAnimation>`` inside
    ``<adjust-volume><param name="amount">`` per Apple's FCPXML DTD.
    """
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    av = _ensure_adjust_volume(clip.element)
    if db is not None:
        av.attrib["amount"] = f"{db:g}dB"

    if fade_in is not None or fade_out is not None or keyframes is not None:
        param = _ensure_volume_param(av)
        if fade_in is not None:
            old_fi = param.find("fadeIn")
            if old_fi is not None:
                param.remove(old_fi)
            d = RationalTime.parse(fade_in, frame_duration=fd).snap_to_frame(fd)
            ET.SubElement(param, "fadeIn", {"type": fade_in_type, "duration": d.to_fcpxml()})
        if fade_out is not None:
            old_fo = param.find("fadeOut")
            if old_fo is not None:
                param.remove(old_fo)
            d = RationalTime.parse(fade_out, frame_duration=fd).snap_to_frame(fd)
            ET.SubElement(param, "fadeOut", {"type": fade_out_type, "duration": d.to_fcpxml()})
        if keyframes is not None:
            old_ka = param.find("keyframeAnimation")
            if old_ka is not None:
                param.remove(old_ka)
            ka = ET.SubElement(param, "keyframeAnimation")
            pts: list[tuple[RationalTime, float]] = []
            for raw_t, val_db in keyframes:
                t = (clip.start + RationalTime.parse(raw_t, frame_duration=fd)).snap_to_frame(fd)
                pts.append((t, float(val_db)))
            for t, val_db in sorted(pts, key=lambda x: x[0].value):
                ET.SubElement(ka, "keyframe", {"time": t.to_fcpxml(), "value": f"{val_db:g}dB", "interp": "linear", "curve": "smooth"})

    return {"id": clip.clip_id, "name": clip.name, "amount": av.attrib.get("amount", "0dB")}


def _role(el: ET.Element) -> str:
    return el.attrib.get("audioRole", "") or el.attrib.get("role", "")


def duck_audio(
    doc: FCPDocument,
    music_selector: str,
    intervals: list[tuple[float, float]] | None = None,
    *,
    dialogue_selector: str | None = None,
    base_db: float = -8.0,
    duck_db: float = -22.0,
    attack: float = 0.25,
    release: float = 0.45,
) -> dict[str, Any]:
    """Generate smooth volume-ducking keyframes on a music clip under dialogue intervals."""
    fd = doc.frame_duration
    music = resolve_one(doc.sequence, music_selector, frame_duration=fd)
    m_start = music.timeline_offset.to_seconds()
    m_end = m_start + music.duration.to_seconds()

    raw_windows: list[tuple[float, float]] = list(intervals or [])
    misnamed = misnamed_sounds(doc)
    if dialogue_selector:
        for dlg in resolve_selector(doc.sequence, dialogue_selector, frame_duration=fd):
            if dlg.element is music.element or _role(dlg.element).startswith(("music", "effects")) or dlg.element.tag in ("gap", "title") or id(dlg.element) in misnamed:
                continue
            ds = dlg.timeline_offset.to_seconds()
            raw_windows.append((ds, ds + dlg.duration.to_seconds()))
    if not raw_windows:
        # Auto-collect all clips marked with dialogue audioRole
        for c in collect_clips(doc.sequence):
            if _role(c.element).startswith("dialogue") and id(c.element) not in misnamed:
                cs = c.timeline_offset.to_seconds()
                raw_windows.append((cs, cs + c.duration.to_seconds()))

    if not raw_windows:
        raise NotFoundError(
            "No clip is marked as speech, so there is nothing to lower the music for",
            code="no_voice",
            hint='Name the talking clips with dialogue, such as "all" or "id:c_001", or add them with the audio role dialogue',
        )

    # Merge overlapping/adjacent windows within attack+release gap
    raw_windows.sort()
    merged: list[tuple[float, float]] = []
    for a, b in raw_windows:
        if b <= m_start or a >= m_end:
            continue
        ca, cb = max(m_start, a), min(m_end, b)
        if merged and ca <= merged[-1][1] + attack + release:
            merged[-1] = (merged[-1][0], max(merged[-1][1], cb))
        else:
            merged.append((ca, cb))

    kfs_map: dict[RationalTime, float] = {}

    def _put(abs_t: float, db_val: float) -> None:
        rel = max(0.0, min(music.duration.to_seconds(), abs_t - m_start))
        t = RationalTime.from_seconds(rel).snap_to_frame(fd)
        kfs_map[t] = db_val

    _put(m_start, base_db)
    for ws, we in merged:
        _put(max(m_start, ws - attack), base_db)
        _put(ws, duck_db)
        _put(we, duck_db)
        _put(min(m_end, we + release), base_db)
    _put(m_end, base_db)

    kf_list = [(t, val) for t, val in sorted(kfs_map.items(), key=lambda x: x[0].value)]
    set_volume(doc, music_selector, db=base_db, keyframes=kf_list)
    return {
        "music": music.name,
        "windows": len(merged),
        "keyframes": len(kf_list),
        "base_db": base_db,
        "duck_db": duck_db,
    }


def enhance_audio(
    doc: FCPDocument,
    selector: str,
    *,
    voice_isolation: float | None = None,
    loudness_amount: float | None = None,
    loudness_uniformity: float | None = None,
    noise_reduction: float | None = None,
    hum_frequency: int | None = None,
    eq_mode: str | None = None,
) -> dict[str, Any]:
    """Configure native FCP audio enhancements via ``<audio-channel-source>``."""
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    acs = _ensure_audio_channel_source(doc, clip.element)
    applied: list[str] = []

    if loudness_amount is not None or loudness_uniformity is not None:
        old = acs.find("adjust-loudness")
        if old is not None:
            acs.remove(old)
        ET.SubElement(
            acs,
            "adjust-loudness",
            {
                "amount": f"{loudness_amount if loudness_amount is not None else 0:g}",
                "uniformity": f"{loudness_uniformity if loudness_uniformity is not None else 0:g}",
            },
        )
        applied.append("loudness")

    if noise_reduction is not None:
        old = acs.find("adjust-noiseReduction")
        if old is not None:
            acs.remove(old)
        ET.SubElement(acs, "adjust-noiseReduction", {"amount": f"{noise_reduction:g}"})
        applied.append("noiseReduction")

    if hum_frequency is not None:
        if hum_frequency not in (50, 60):
            raise ValueError("hum_frequency must be 50 or 60 Hz")
        old = acs.find("adjust-humReduction")
        if old is not None:
            acs.remove(old)
        ET.SubElement(acs, "adjust-humReduction", {"frequency": str(hum_frequency)})
        applied.append("humReduction")

    if eq_mode is not None:
        valid_eq = (
            "flat", "voice_enhance", "music_enhance", "loudness",
            "hum_reduction", "bass_boost", "bass_reduce", "treble_boost", "treble_reduce",
        )
        if eq_mode not in valid_eq:
            raise ValueError(f"Invalid eq_mode {eq_mode!r}. Choose from: {', '.join(valid_eq)}")
        old = acs.find("adjust-EQ")
        if old is not None:
            acs.remove(old)
        ET.SubElement(acs, "adjust-EQ", {"mode": eq_mode})
        applied.append(f"eq:{eq_mode}")

    if voice_isolation is not None:
        old = acs.find("adjust-voiceIsolation")
        if old is not None:
            acs.remove(old)
        ET.SubElement(acs, "adjust-voiceIsolation", {"amount": f"{voice_isolation:g}"})
        applied.append("voiceIsolation")

    return {"id": clip.clip_id, "name": clip.name, "enhancements": applied}


def set_pan(
    doc: FCPDocument,
    selector: str,
    amount: float,
    *,
    mode: str | None = None,
) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    pan = clip.element.find("adjust-panner")
    if pan is None:
        pan = ET.SubElement(clip.element, "adjust-panner")
    pan.attrib["amount"] = f"{amount:g}"
    if mode:
        pan.attrib["mode"] = mode
    return {"id": clip.clip_id, "name": clip.name, "pan": amount}


def mute_audio_range(
    doc: FCPDocument,
    selector: str,
    start_rel: TimeLike,
    duration: TimeLike,
    *,
    fade_in: float = 0.02,
    fade_out: float = 0.02,
) -> dict[str, Any]:
    fd = doc.frame_duration
    clip = resolve_one(doc.sequence, selector, frame_duration=fd)
    acs = _ensure_audio_channel_source(doc, clip.element)
    st = (clip.start + RationalTime.parse(start_rel, frame_duration=fd)).snap_to_frame(fd)
    dur = RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    mute_el = ET.SubElement(acs, "mute", {"start": st.to_fcpxml(), "duration": dur.to_fcpxml()})
    if fade_in > 0:
        ET.SubElement(mute_el, "fadeIn", {"type": "linear", "duration": RationalTime.from_seconds(fade_in).to_fcpxml()})
    if fade_out > 0:
        ET.SubElement(mute_el, "fadeOut", {"type": "linear", "duration": RationalTime.from_seconds(fade_out).to_fcpxml()})
    return {"id": clip.clip_id, "name": clip.name, "mute_start": st.to_fcpxml(), "mute_duration": dur.to_fcpxml()}


def add_audio_effect(
    doc: FCPDocument,
    selector: str,
    effect_or_bundle: str,
    *,
    params: dict[str, Any] | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    """Apply a Logic/Apple AudioUnit effect OR expand an FCP ``.effectBundle`` preset chain."""
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    reg = get_registry()

    # Prefer bundle expansion if query matches a built-in .effectBundle preset
    bundle = reg.resolve_audio_bundle(effect_or_bundle)
    if bundle is not None:
        added: list[str] = []
        for eff in bundle.effects:
            eff_id = doc.get_or_create_effect(eff.name, eff.uid)
            fa = ET.SubElement(
                clip.element,
                "filter-audio",
                {
                    "ref": eff_id,
                    "name": eff.name,
                    "nameOverride": bundle.name,
                    "enabled": "1" if enabled else "0",
                },
            )
            for pr in eff.params:
                ET.SubElement(fa, "param", {"name": pr["name"], "key": pr["key"], "value": pr["value"]})
            added.append(eff.name)
        return {
            "id": clip.clip_id,
            "clip": clip.name,
            "bundle": bundle.name,
            "effects_added": added,
        }

    entry = reg.resolve("audio", effect_or_bundle)
    eff_id = doc.get_or_create_effect(entry.name, entry.uid)
    fa = ET.SubElement(
        clip.element,
        "filter-audio",
        {
            "ref": eff_id,
            "name": entry.name,
            "enabled": "1" if enabled else "0",
        },
    )
    if params:
        for k, v in params.items():
            ET.SubElement(fa, "param", {"name": str(k), "key": str(k), "value": str(v)})
    return {"id": clip.clip_id, "clip": clip.name, "effect": entry.name, "uid": entry.uid}


def remove_audio_effect(doc: FCPDocument, selector: str, effect_name: str) -> dict[str, Any]:
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    needle = effect_name.strip().lower()
    removed = 0
    for fa in list(clip.element.findall("filter-audio")):
        if needle in fa.attrib.get("name", "").lower() or needle in fa.attrib.get("nameOverride", "").lower():
            clip.element.remove(fa)
            removed += 1
    return {"clip": clip.name, "removed": removed}


def _volume_for(path: str | Path, loudness: float, start: RationalTime, length: RationalTime) -> float:
    """The volume at which this part of a file plays at ``loudness`` LUFS."""
    found = analyze_loudness(path, duration=length.to_seconds(), start=start.to_seconds())["integrated_lufs"]
    if found is None:
        raise ToolError(f"Could not measure the loudness of {Path(path).name}", hint="Give volume_db instead")
    if found <= -69:  # what the meter shows for silence
        raise FcpCliError(f"{Path(path).name} is silent in the part that plays", hint="Choose another in, or give volume_db")
    return max(-60.0, min(MAX_VOLUME_DB, round(loudness - found, 1)))


def add_music(
    doc: FCPDocument,
    audio_path: str | Path,
    *,
    at_time: TimeLike = "0s",
    duration: TimeLike | None = None,
    in_time: TimeLike | None = None,
    volume_db: float | None = None,
    loudness: float | None = None,
    fade_in: TimeLike = "1s",
    fade_out: TimeLike = "2s",
    lane: int | None = -10,
    name: str | None = None,
) -> dict[str, Any]:
    """Attach background music under the timeline, with its level and fades set.

    ``in_time`` starts the song partway through. Without ``duration`` it runs to the
    end of the timeline or of the song. ``loudness`` (LUFS) measures the part that plays
    and sets the volume from it, so quiet and loud recordings end up equally loud; without
    it and ``volume_db`` the volume is -18 dB.
    """
    if volume_db is not None and loudness is not None:
        raise FcpCliError("Give either volume_db or loudness, not both")
    if lane is None:
        lane = -10
    seq_dur = RationalTime.parse(doc.sequence.attrib.get("duration", "0s"))
    info = probe_media(audio_path)
    target_dur: TimeLike
    if duration is not None:
        target_dur = duration
    elif seq_dur.value > 0:
        tl_off = RationalTime.parse(at_time, frame_duration=doc.frame_duration)
        rem = max(RationalTime.zero(), seq_dur - tl_off)
        left = info.duration - RationalTime.parse(in_time or "0s", frame_duration=doc.frame_duration)
        target_dur = min(rem, left) if rem.value > 0 else left
    else:
        target_dur = info.duration

    begin = RationalTime.parse(at_time, frame_duration=doc.frame_duration)
    length = RationalTime.parse(target_dur, frame_duration=doc.frame_duration)
    lane = doc.free_lane_between(begin, begin + length, first=lane)
    if loudness is not None:
        volume_db = _volume_for(info.path, loudness, RationalTime.parse(in_time or "0s", frame_duration=doc.frame_duration), length)
    elif volume_db is None:
        volume_db = -18.0
    res = overlay_clip(
        doc,
        audio_path,
        at_time=at_time,
        in_time=in_time,
        duration=target_dur,
        lane=lane,
        name=name or info.name,
        mute_audio=False,
        audio_role="music",
        volume_db=volume_db,
    )
    set_volume(doc, f"id:{res['id']}", db=volume_db, fade_in=fade_in, fade_out=fade_out)
    res["volume_db"] = volume_db
    return res


def add_sfx(
    doc: FCPDocument,
    sfx_query_or_path: str,
    *,
    at_time: TimeLike = "0s",
    volume_db: float | None = None,
    lane: int | None = None,
    duration: TimeLike | None = None,
    fade_in: TimeLike | None = None,
    fade_out: TimeLike | None = None,
    speed: float | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Place a sound by profile cue (pop, whoosh, impact...), catalog search, or file path.

    Without ``volume_db`` the level comes from the profile's cue, then -10 dB.
    """
    sfx_path, cue_db = get_registry().resolve_sfx_cue(sfx_query_or_path)
    if volume_db is None:
        volume_db = cue_db if cue_db is not None else -10.0
    fd = doc.frame_duration
    tl_t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    res = overlay_clip(
        doc,
        sfx_path,
        at_time=tl_t,
        duration=duration,
        lane=lane,
        name=name or sfx_path.stem,
        mute_audio=False,
        audio_role="effects",
        volume_db=volume_db,
    )
    if fade_in is not None or fade_out is not None:
        set_volume(doc, f"id:{res['id']}", db=volume_db, fade_in=fade_in, fade_out=fade_out)
    if speed is not None and speed != 1.0:
        set_speed(doc, f"id:{res['id']}", speed)
    res["sfx_file"] = str(sfx_path)
    res["volume_db"] = volume_db
    return res


def voice_chain(
    doc: FCPDocument,
    selector: str = "all",
    *,
    db: float | None = None,
    effects: list[str] | None = None,
) -> dict[str, Any]:
    """Give every matching voice clip the same level and effects in one call.

    Music, sound effects, and clips without audio are skipped. Running it again
    replaces the same effects instead of stacking them.
    """
    done: list[str] = []
    for clip in resolve_selector(doc.sequence, selector, frame_duration=doc.frame_duration):
        role = clip.element.attrib.get("audioRole", "")
        if clip.element.tag != "asset-clip" or is_silent(clip.element) or role.startswith(("music", "effects")):
            continue
        sel = f"id:{clip.clip_id}"
        if db is not None:
            set_volume(doc, sel, db=db)
        for fx in effects or []:
            remove_audio_effect(doc, sel, fx)
            add_audio_effect(doc, sel, fx)
        done.append(clip.clip_id)
    if not done:
        raise NotFoundError(f"No voice clips match {selector!r}", code="no_voice", hint="Music, sound effects, and muted clips do not count. See: fcp-cli project info <project>")
    return {"clips": len(done), "ids": done[:20], "db": db, "effects": effects or []}


def set_role(doc: FCPDocument, selector: str, role: str) -> dict[str, Any]:
    """Say what a sound is, so that checks, ducking, and exports by role treat it right.

    Final Cut Pro gives every file that is dropped on a timeline the role dialogue.
    """
    role = role.strip()
    if not re.fullmatch(r"[^.?]+(\.[^.?]+)?", role):
        raise FcpCliError(f"Not a role: {role!r}", code="bad_param_type", hint="Use dialogue, music, effects, or a role of your own, with a subrole after a dot: music.calm")
    done: list[str] = []
    for clip in resolve_selector(doc.sequence, selector, frame_duration=doc.frame_duration):
        el = clip.element
        if el.tag not in ("asset-clip", "audio"):
            continue
        el.attrib["role" if el.tag == "audio" else "audioRole"] = role
        for source in el.findall("audio-channel-source"):
            source.attrib["role"] = role
        done.append(clip.clip_id)
    if not done:
        raise NotFoundError(f"No clips with sound match {selector!r}", code="no_match")
    return {"clips": len(done), "ids": done[:20], "role": role}


def drop_music(
    doc: FCPDocument,
    at_time: TimeLike,
    duration: TimeLike = "1.2s",
    *,
    sfx_query: str | None = None,
    floor_db: float = -96.0,
    fade: float = 0.04,
) -> dict[str, Any]:
    """Cut all music for a beat of silence, for awkward pauses and punchlines."""
    fd = doc.frame_duration
    t0 = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    t1 = t0 + RationalTime.parse(duration, frame_duration=fd).snap_to_frame(fd)
    hit: list[str] = []
    for clip in collect_clips(doc.sequence):
        if not clip.element.attrib.get("audioRole", "").startswith("music"):
            continue
        end = clip.timeline_offset + clip.duration
        if clip.timeline_offset.value >= t1.value or end.value <= t0.value:
            continue
        av = _ensure_adjust_volume(clip.element)
        level = float(av.attrib.get("amount", "0dB").replace("dB", ""))
        curve = read_curve(av, "amount")
        local = [clip.start + (t - clip.timeline_offset) for t in (t0, t1)]
        ramp = RationalTime.from_seconds(max(fade, fd.to_seconds()))
        before, after = (sample_curve(curve, t, (level,)) for t in local)
        window = [
            ((local[0] - ramp).snap_to_frame(fd), before, "linear"),
            (local[0], (floor_db,), "linear"),
            (local[1], (floor_db,), "linear"),
            ((local[1] + ramp).snap_to_frame(fd), after, "linear"),
        ]
        param = _ensure_volume_param(av)
        fades = [f for f in list(param) if f.tag in ("fadeIn", "fadeOut")]
        write_curve(av, "amount", merge_window(curve, window), suffix="dB")
        for f in fades:
            _ensure_volume_param(av).append(f)
        hit.append(clip.name)
    if not hit:
        raise FcpCliError(
            "No music is playing at that time",
            code="no_music",
            hint="Add music first with: fcp-cli audio music-add <project> <file>",
        )
    sfx = add_sfx(doc, sfx_query, at_time=t0) if sfx_query else None
    return {"silenced": hit, "from": t0.to_fcpxml(), "to": t1.to_fcpxml(), "sfx": sfx["name"] if sfx else None}
