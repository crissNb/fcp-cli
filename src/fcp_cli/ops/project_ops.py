"""Project creation, inspection, validation, diffing, and undo/redo operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.dtd import validate_all
from fcp_cli.core.formats import REC709
from fcp_cli.core.selectors import collect_clips
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.compare_ops import compare


def create_project(
    path: str | Path,
    *,
    project_name: str = "Untitled Project",
    event_name: str = "fcp-cli",
    format_preset: str = "1080p",
    fps: str | int | float = 30,
    audio_rate: str = "48k",
    audio_layout: str = "stereo",
    color_space: str = REC709,
    fcpxml_version: str = "1.14",
    library_location: str | None = None,
    profile: str | None = None,
    validate: bool = True,
) -> dict[str, Any]:
    doc = FCPDocument.create(
        path,
        project_name=project_name,
        event_name=event_name,
        format_preset=format_preset,
        fps=fps,
        audio_rate=audio_rate,
        audio_layout=audio_layout,
        color_space=color_space,
        fcpxml_version=fcpxml_version,
        library_location=library_location,
    )
    if profile:
        doc.set_setting("profile", profile)
    val = doc.save(validate=validate, save_history=False)
    info = doc.summary()
    info["profile"] = profile
    info["validation"] = val.to_dict() if val else None
    return info


def get_project_info(path: str | Path) -> dict[str, Any]:
    doc = FCPDocument.load(path)
    return doc.summary()


def outline(
    doc: FCPDocument,
    *,
    begin: float | None = None,
    end: float | None = None,
    lane: int | None = None,
) -> dict[str, Any]:
    """The timeline as short entries in playing order, with times in seconds."""
    clips: list[dict[str, Any]] = []
    everything = collect_clips(doc.sequence)
    for c in everything:
        at, length = c.timeline_offset.to_seconds(), c.duration.to_seconds()
        if (lane is not None and c.lane != lane) or (begin is not None and at + length <= begin) or (end is not None and at >= end):
            continue
        d = doc._describe_clip(c.element, lane=c.lane)
        entry: dict[str, Any] = {
            "id": c.clip_id,
            "kind": {"asset-clip": "clip", "ref-clip": "compound", "video": "image"}.get(c.element.tag, c.element.tag),
            "name": d.get("text") or c.name,
            "lane": c.lane,
            "at": round(at, 3),
            "duration": round(length, 3),
        }
        if d.get("role"):
            entry["role"] = d["role"]
        if d.get("volume"):
            entry["volume"] = d["volume"]
        effects = [*d.get("video_effects", []), *d.get("audio_effects", [])]
        if effects:
            entry["effects"] = effects
        if "timeMap_points" in d:
            entry["retimed"] = True
        if (d.get("transform") or {}).get("keyframes"):
            entry["animated"] = True
        if not d["enabled"]:
            entry["off"] = True
        clips.append(entry)
    clips.sort(key=lambda e: (e["at"], e["lane"]))
    w, h = doc.canvas_size
    return {
        "path": str(doc.path) if doc.path else None,
        "project": doc.project.attrib.get("name", ""),
        "profile": doc.get_setting("profile"),
        "resolution": f"{w}x{h}",
        "fps": round(doc.fps, 3),
        "duration": round(RationalTime.parse(doc.sequence.attrib.get("duration", "0s")).to_seconds(), 3),
        "spine_count": sum(c.lane == 0 for c in everything),
        "anchored_count": sum(c.lane != 0 for c in everything),
        "transition_count": len(list(doc.sequence.iter("transition"))),
        "clips": clips,
    }


def validate_project(path: str | Path, check_media_exists: bool = True) -> dict[str, Any]:
    doc = FCPDocument.load(path)
    xml_path = doc.xml_path
    assert xml_path is not None
    res = validate_all(xml_path, root=doc.root, version=doc.version, check_media_exists=check_media_exists)
    return res.to_dict()


def diff_projects(path_a: str | Path, path_b: str | Path) -> dict[str, Any]:
    """What changed between two versions of an edit, also after a round trip through Final Cut Pro."""
    return compare(FCPDocument.load(path_a), FCPDocument.load(path_b))


def undo_project(path: str | Path) -> dict[str, Any]:
    return FCPDocument.undo(path)


def redo_project(path: str | Path) -> dict[str, Any]:
    return FCPDocument.redo(path)
