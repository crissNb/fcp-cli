"""High-level viral YouTube editing macros combining cuts, motion, titles, effects, and SFX."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.beats import detect_beats
from fcp_cli.core.media import detect_silence
from fcp_cli.core.selectors import resolve_one
from fcp_cli.core.timecode import RationalTime, TimeLike
from fcp_cli.ops.audio_ops import add_music, add_sfx, mute_audio_range
from fcp_cli.ops.effects_ops import add_flash_frame, add_transition, add_video_effect
from fcp_cli.ops.look_ops import enter_with
from fcp_cli.ops.motion_ops import (
    apply_drift,
    apply_ken_burns,
    apply_shake,
    apply_zoom_punch,
    set_transform,
)
from fcp_cli.ops.speed_ops import add_speed_ramp
from fcp_cli.ops.timeline_ops import add_clip, blade_clip, isolate_range, overlay_clip, remove_clip
from fcp_cli.ops.title_ops import add_title


def viral_jump_cut(
    doc: FCPDocument,
    selector: str,
    *,
    noise_db: float = -35.0,
    min_silence: float = 0.45,
    pad: float = 0.08,
    punch_in_scale: float = 1.12,
    alternate_zoom: bool = True,
) -> dict[str, Any]:
    """Detect silences in a clip's media, cut dead air, and alternate punch-in zooms."""
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    asset_id = clip.element.attrib.get("ref", "")
    media_path = doc.get_asset_media_path(asset_id)
    if not media_path:
        raise ValueError(f"Clip '{clip.name}' has no local media path for silence detection")

    st_sec = clip.start.to_seconds()
    dur_sec = clip.duration.to_seconds()
    analysis = detect_silence(
        media_path,
        noise_db=noise_db,
        min_duration=min_silence,
        start_time=st_sec,
        duration=dur_sec,
    )
    speech = analysis["speech"]
    if len(speech) <= 1:
        return {"clip": clip.name, "kept_segments": len(speech), "cuts_made": 0}

    # Build padded keep ranges in clip-relative time
    keeps: list[tuple[float, float]] = []
    for seg in speech:
        a = max(0.0, (seg["start"] - st_sec) - pad)
        b = min(dur_sec, (seg["end"] - st_sec) + pad)
        if b - a < 0.12:
            continue
        if keeps and a <= keeps[-1][1] + 0.08:
            keeps[-1] = (keeps[-1][0], max(keeps[-1][1], b))
        else:
            keeps.append((a, b))

    if len(keeps) <= 1:
        return {"clip": clip.name, "kept_segments": len(keeps), "cuts_made": 0}

    # Blade at all segment boundaries
    cuts: list[TimeLike] = []
    for a, b in keeps:
        if a > 0.05:
            cuts.append(RationalTime.from_seconds(a))
        if b < dur_sec - 0.05:
            cuts.append(RationalTime.from_seconds(b))
    blade_res = blade_clip(doc, f"id:{clip.clip_id}" if clip.clip_id else selector, cuts)

    # Remove silent slices (reverse order)
    kept_ids: list[str] = []
    for part in reversed(blade_res["parts"]):
        p_start = RationalTime.parse(part["start"]).to_seconds() - st_sec
        p_dur = RationalTime.parse(part["duration"]).to_seconds()
        mid = p_start + p_dur * 0.5
        is_speech = any(a - 0.02 <= mid <= b + 0.02 for a, b in keeps)
        if is_speech:
            if part.get("id"):
                kept_ids.append(part["id"])
        else:
            remove_clip(doc, f"id:{part['id']}", ripple=True)

    kept_ids.reverse()
    if alternate_zoom and punch_in_scale > 1.0:
        for idx, cid in enumerate(kept_ids):
            if idx % 2 == 1:
                set_transform(doc, f"id:{cid}", scale=punch_in_scale)

    return {
        "clip": clip.name,
        "kept_segments": len(kept_ids),
        "cuts_made": len(blade_res["parts"]) - len(kept_ids),
        "alternate_zoom": alternate_zoom,
        "punch_in_scale": punch_in_scale,
    }


def viral_punch_moment(
    doc: FCPDocument,
    at_time: TimeLike,
    *,
    target_selector: str | None = None,
    text: str | None = None,
    sfx_query: str | None = "impact",
    sfx_volume_db: float | None = None,
    peak_scale: float = 1.24,
    settle_scale: float = 1.12,
    shake_style: str = "impact",
    flash: bool = True,
    flash_color: str = "white",
    title_duration: TimeLike = "1.4s",
    text_style: str = "impact",
) -> dict[str, Any]:
    """Combine zoom punch + camera shake + optional callout title + flash + impact SFX."""
    fd = doc.frame_duration
    tl_t = RationalTime.parse(at_time, frame_duration=fd).snap_to_frame(fd)
    sel = target_selector or f"at:{tl_t.to_fcpxml()}"
    clip = resolve_one(doc.sequence, sel, frame_duration=fd)
    rel_t = max(RationalTime.zero(), tl_t - clip.timeline_offset)

    actions: dict[str, Any] = {"at_time": tl_t.to_fcpxml(), "clip": clip.name}
    actions["zoom_punch"] = apply_zoom_punch(
        doc,
        f"id:{clip.clip_id}" if clip.clip_id else sel,
        at_rel=rel_t,
        peak_scale=peak_scale,
        settle_scale=settle_scale,
    )
    if shake_style and shake_style.lower() != "none":
        actions["shake"] = apply_shake(
            doc,
            f"id:{clip.clip_id}" if clip.clip_id else sel,
            style=shake_style,
            at_rel=rel_t,
            duration=0.35,
        )
    if flash:
        actions["flash"] = add_flash_frame(doc, tl_t, duration_frames=2, color=flash_color)
    if text:
        actions["title"] = add_title(doc, text, at_time=tl_t, duration=title_duration, style=text_style)
    if sfx_query and sfx_query.lower() != "none":
        actions["sfx"] = add_sfx(doc, sfx_query, at_time=tl_t, volume_db=sfx_volume_db)
    return actions


def viral_broll_insert(
    doc: FCPDocument,
    media_path: str | Path,
    *,
    at_time: TimeLike,
    duration: TimeLike = "3s",
    in_time: TimeLike | None = None,
    lane: int | None = None,
    scale: float = 0.85,
    position: tuple[float, float] | None = None,
    motion: str = "pop-in",
    drift: bool = True,
    sfx_query: str | None = "whoosh",
    sfx_volume_db: float | None = None,
    effect: str | None = "drop-shadow",
) -> dict[str, Any]:
    """Overlay B-roll or a screenshot with an entrance, slow drift, shadow, and sound.

    ``motion``: pop-in, slide-left, slide-right, slide-top, slide-bottom, zoom-in,
    zoom-out, ken-burns, or none.
    """
    ov = overlay_clip(
        doc,
        media_path,
        at_time=at_time,
        in_time=in_time,
        duration=duration,
        lane=lane,
        scale=scale,
        position=position,
        mute_audio=True,
    )
    sel = f"id:{ov['id']}"
    if motion == "ken-burns":
        apply_ken_burns(doc, sel, zoom_factor=1.2)
    else:
        enter_with(doc, sel, motion, scale)
    if drift and motion not in ("ken-burns", "zoom-in", "zoom-out"):
        apply_drift(doc, sel, scale_delta=0.05, dx=14, dy=6)
    if effect and effect.lower() != "none":
        add_video_effect(doc, sel, effect)
    sfx_res = None
    if sfx_query and sfx_query.lower() != "none":
        sfx_res = add_sfx(doc, sfx_query, at_time=at_time, volume_db=sfx_volume_db)
    return {"overlay": ov, "motion": motion, "sfx": sfx_res}


def viral_speed_whoosh(
    doc: FCPDocument,
    selector: str,
    *,
    fast_rate: float = 4.0,
    quality: str = "optical-flow",
    sfx_query: str | None = "whoosh",
    sfx_volume_db: float | None = None,
) -> dict[str, Any]:
    """Apply a 1x -> fast -> 1x speed ramp with a synchronized whoosh SFX."""
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    dur_sec = clip.duration.to_seconds()
    ramp_seg = [
        {"src_duration": RationalTime.from_seconds(dur_sec * 0.25), "rate": 1.0},
        {"src_duration": RationalTime.from_seconds(dur_sec * 0.50), "rate": fast_rate},
        {"src_duration": RationalTime.from_seconds(dur_sec * 0.25), "rate": 1.0},
    ]
    ramp_res = add_speed_ramp(doc, selector, ramp_seg, quality=quality)
    whoosh_t = clip.timeline_offset + RationalTime.from_seconds(dur_sec * 0.2)
    sfx_res = add_sfx(doc, sfx_query, at_time=whoosh_t, volume_db=sfx_volume_db) if sfx_query else None
    return {"ramp": ramp_res, "sfx": sfx_res}


def viral_censor_bleep(
    doc: FCPDocument,
    selector: str,
    at_rel: TimeLike,
    duration: TimeLike = "0.35s",
    *,
    pixelate: bool = True,
    sfx_query: str | None = "bleep",
    sfx_volume_db: float | None = None,
) -> dict[str, Any]:
    """Mute dialogue range, add optional censor pixelation, and layer a bleep SFX."""
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    tl_t = clip.timeline_offset + RationalTime.parse(at_rel, frame_duration=doc.frame_duration)
    # Work on just the censored moment, so the rest of the clip stays sharp.
    part = isolate_range(doc, selector, at_rel, duration)
    m_res = mute_audio_range(doc, part, "0s", duration)
    fx_res = add_video_effect(doc, part, "censor") if pixelate else None
    sfx_res = add_sfx(doc, sfx_query, at_time=tl_t, volume_db=sfx_volume_db) if sfx_query else None
    return {"mute": m_res, "fx": fx_res, "sfx": sfx_res}


def viral_montage(
    doc: FCPDocument,
    media_paths: list[str | Path],
    *,
    clip_duration: TimeLike = "1.5s",
    music_path: str | Path | None = None,
    sync_to_beats: bool = False,
    transition: str | None = "flash",
    transition_duration: TimeLike = "0.2s",
    ken_burns: bool = True,
) -> dict[str, Any]:
    """Assemble a fast-paced montage with optional beat-sync cuts, Ken Burns, transitions, and music."""
    if not media_paths:
        raise ValueError("Montage requires at least one media file")

    begin = RationalTime.parse(doc.summary()["duration"])
    first = doc.summary()["spine_count"]
    default_d = RationalTime.parse(clip_duration, frame_duration=doc.frame_duration).to_seconds()
    durations = [default_d] * len(media_paths)
    if music_path and sync_to_beats:
        beats = detect_beats(music_path)["beats"]
        # Closest whole number of beats to the requested shot length.
        gap = (beats[-1] - beats[0]) / (len(beats) - 1)
        per = max(1, round(default_d / gap))
        marks = [0.0] + [b for b in beats if b > default_d * 0.4][per - 1 :: per]
        while len(marks) <= len(media_paths):
            marks.append(marks[-1] + per * gap)
        fd = doc.frame_duration
        snapped = [RationalTime.from_seconds(m).snap_to_frame(fd).to_seconds() for m in marks]
        durations = [y - x for x, y in zip(snapped, snapped[1:])][: len(media_paths)]

    added: list[dict[str, Any]] = []
    for idx, (mp, d_sec) in enumerate(zip(media_paths, durations)):
        res = add_clip(doc, mp, duration=RationalTime.from_seconds(d_sec))
        added.append(res)
        if ken_burns:
            apply_ken_burns(doc, f"id:{res['id']}", direction="in" if idx % 2 == 0 else "out", zoom_factor=1.18)

    if transition:
        for i in range(len(added) - 1):
            add_transition(doc, first + i, transition, duration=transition_duration)

    music_res = None
    if music_path:
        music_res = add_music(doc, music_path, at_time=begin, volume_db=-14.0, fade_in="0.5s", fade_out="1.5s")

    return {"clips_added": len(added), "music": music_res, "transition": transition}
