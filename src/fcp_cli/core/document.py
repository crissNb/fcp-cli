"""Transactional FCPXML document engine with atomic saves, DTD normalization, and undo/redo."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import os
from pathlib import Path
import plistlib
import re
import shutil
import tempfile
from typing import Any
import uuid
import xml.etree.ElementTree as ET

from fcp_cli.core.dtd import ValidationResult, normalize_tree, validate_all
from fcp_cli.core.formats import (
    FormatSpec,
    REC709,
    format_still_spec,
    resolve_format,
    sequence_audio_rate,
    asset_audio_rate,
)
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.errors import FcpCliError, NotFoundError, ProjectInvalidError, suggest
from fcp_cli.core.selectors import ANCHORED_TAGS, CLIP_TAGS, NOTE_ID_TAGS, collect_clips, write_note
from fcp_cli.core.selectors import _get_clip_id as read_clip_id
from fcp_cli.core.timecode import RationalTime

HISTORY_DIRNAME = ".fcp-cli-history"
DEFAULT_FCPXML_VERSION = "1.14"

# Elements whose FCPXML DTD content model permits a <metadata> child.
# (<video> and <audio> do NOT allow <metadata> in FCPXML 1.11-1.15!)
METADATA_ALLOWED_TAGS = frozenset(
    {"asset-clip", "clip", "ref-clip", "sync-clip", "mc-clip", "title", "gap"}
)


def _indent_xml(elem: ET.Element, level: int = 0) -> None:
    """Pretty-print XML cleanly without touching text content of <text-style>."""
    if elem.tag in ("text-style", "note", "data"):
        return
    indent = "\n" + "  " * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = indent + "  "
        last = None
        for child in elem:
            _indent_xml(child, level + 1)
            if not child.tail or not child.tail.strip():
                child.tail = indent + "  "
            last = child
        if last is not None:
            last.tail = indent
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = indent


SILENT_DB = "-96dB"  # shown as minus infinity in Final Cut Pro


def silence(clip: ET.Element) -> None:
    """Turn a clip's sound all the way down, and leave it attached.

    Switching the sound off with ``srcEnable="video"`` is not enough: Final Cut Pro then still
    shows the sound at 0 dB, and plays it at that level once the clip has a ``timeMap``.
    """
    if clip.attrib.get("srcEnable") == "video":
        del clip.attrib["srcEnable"]
    volume = clip.find("adjust-volume")
    if volume is None:
        volume = ET.SubElement(clip, "adjust-volume")
    for child in list(volume):
        volume.remove(child)
    volume.attrib["amount"] = SILENT_DB


def is_silent(clip: ET.Element) -> bool:
    """True for a clip whose sound cannot be heard: switched off, or turned all the way down."""
    if clip.attrib.get("srcEnable") == "video":
        return True
    volume = clip.find("adjust-volume")
    if volume is None or volume.find(".//keyframe") is not None:
        return False
    return float(volume.attrib.get("amount", "0dB").removesuffix("dB")) <= -90


def _turn_down_switched_off(root: ET.Element) -> None:
    """Give picture-only clips the volume that is heard, so nothing in the project reads 0 dB and is silent."""
    with_sound = {a.attrib.get("id") for a in root.iter("asset") if a.attrib.get("hasAudio") == "1"}
    for clip in root.iter("asset-clip"):
        if clip.attrib.get("srcEnable") == "video" and clip.attrib.get("ref") in with_sound and clip.find("adjust-volume") is None:
            ET.SubElement(clip, "adjust-volume", {"amount": SILENT_DB})


class FCPDocument:
    """In-memory transactional wrapper around an FCPXML document."""

    def __init__(
        self,
        root: ET.Element,
        path: Path | None = None,
        is_bundle: bool = False,
        selected_project: ET.Element | None = None,
    ) -> None:
        self.root = root
        self.path = path
        self.is_bundle = is_bundle
        self._selected_project = selected_project
        # Generated art (solids, arrows) is written next to the project on save,
        # so a dry run never leaves files behind.
        self.pending_files: dict[Path, bytes] = {}
        self._id_counters: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Construction & loading
    # ------------------------------------------------------------------
    @classmethod
    def create(
        cls,
        path: str | Path | None = None,
        *,
        project_name: str = "Untitled Project",
        event_name: str = "fcp-cli",
        format_preset: str = "1080p",
        fps: str | int | float = 30,
        audio_rate: str = "48k",
        audio_layout: str = "stereo",
        color_space: str = REC709,
        fcpxml_version: str = DEFAULT_FCPXML_VERSION,
        library_location: str | None = None,
    ) -> "FCPDocument":
        spec = resolve_format(format_preset, fps=fps, color_space=color_space)
        root = ET.Element("fcpxml", {"version": fcpxml_version})

        resources = ET.SubElement(root, "resources")
        ET.SubElement(resources, "format", spec.to_attrs("r1"))

        lib_attrs: dict[str, str] = {"colorProcessing": "standard"}
        if library_location:
            lib_attrs["location"] = Path(library_location).expanduser().resolve().as_uri()
        library = ET.SubElement(root, "library", lib_attrs)

        event = ET.SubElement(
            library,
            "event",
            {"name": event_name, "uid": str(uuid.uuid4()).upper()},
        )
        project = ET.SubElement(
            event,
            "project",
            {
                "name": project_name,
                "uid": str(uuid.uuid4()).upper(),
                "modDate": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S +0000"),
            },
        )
        seq = ET.SubElement(
            project,
            "sequence",
            {
                "format": "r1",
                "duration": "0s",
                "tcStart": "0s",
                "tcFormat": "NDF",
                "audioLayout": audio_layout,
                "audioRate": sequence_audio_rate(audio_rate),
            },
        )
        ET.SubElement(seq, "spine")
        doc_path = Path(path).expanduser().resolve() if path is not None else None
        return cls(root, path=doc_path)

    @staticmethod
    def _resolve_project(root: ET.Element, name: str) -> ET.Element:
        projects = root.findall(".//project")
        if not projects:
            raise FcpCliError(
                "FCPXML document contains no projects",
                code="no_project",
                hint="Export a project, or an event containing at least one project, from Final Cut Pro.",
            )
        names = [p.attrib.get("name", "(unnamed)") for p in projects]
        exact = [p for p in projects if p.attrib.get("name") == name]
        if len(exact) == 1:
            return exact[0]
        lower = name.lower()
        ci_exact = [p for p in projects if p.attrib.get("name", "").lower() == lower]
        if len(ci_exact) == 1:
            return ci_exact[0]
        sub = [p for p in projects if lower in p.attrib.get("name", "").lower()]
        if len(sub) == 1:
            return sub[0]
        if len(sub) > 1:
            matched = ", ".join(p.attrib.get("name", "(unnamed)") for p in sub)
            raise NotFoundError(
                f"Project name {name!r} matches multiple projects: {matched}",
                code="project_not_found",
                hint=f"Available projects: {', '.join(names)}",
            )
        near = suggest(name, names)
        hint = (f"Did you mean {near[0]}? " if near else "") + f"Available projects: {', '.join(names)}"
        raise NotFoundError(f"Project not found: {name!r}", code="project_not_found", hint=hint)

    @classmethod
    def load(cls, path: str | Path, *, project: str | None = None) -> "FCPDocument":
        p = Path(path).expanduser().resolve()
        is_bundle = False
        xml_file = p
        if p.is_dir() and p.suffix == ".fcpxmld":
            xml_file = p / "Info.fcpxml"
            is_bundle = True
        if not xml_file.is_file():
            raise NotFoundError(
                f"FCPXML file not found: {xml_file}",
                code="project_not_found",
                hint=f"Create it first: fcp-cli project create {p}",
            )
        tree = ET.parse(xml_file)
        root = tree.getroot()
        selected = cls._resolve_project(root, project) if project is not None else None
        doc = cls(root, path=p, is_bundle=is_bundle, selected_project=selected)
        doc._name_every_clip()
        return doc

    @classmethod
    def projects_in(cls, path: str | Path) -> list[dict[str, Any]]:
        """List every ``<project>`` in an FCPXML file or ``.fcpxmld`` event export."""
        return cls.load(path).list_projects()

    def iter_project_elements(self) -> list[tuple[str, ET.Element]]:
        """Return ``(event_name, project_element)`` pairs in document order, deduplicated."""
        out: list[tuple[str, ET.Element]] = []
        seen: set[int] = set()
        for ev in self.root.findall(".//event"):
            ev_name = ev.attrib.get("name", "")
            for proj in ev.findall("project"):
                if id(proj) not in seen:
                    seen.add(id(proj))
                    out.append((ev_name, proj))
        for proj in self.root.findall(".//project"):
            if id(proj) not in seen:
                seen.add(id(proj))
                out.append(("", proj))
        return out

    def list_projects(self) -> list[dict[str, Any]]:
        """Return metadata for every ``<project>`` in this FCPXML document."""
        formats = {f.attrib.get("id"): f for f in self.resources.findall("format")}
        out: list[dict[str, Any]] = []
        for event_name, proj in self.iter_project_elements():
            seq = proj.find("sequence")
            fmt = formats.get(seq.attrib.get("format", "")) if seq is not None else None
            w = int(fmt.attrib.get("width", "1920")) if fmt is not None else 0
            h = int(fmt.attrib.get("height", "1080")) if fmt is not None else 0
            fd_raw = fmt.attrib.get("frameDuration") if fmt is not None else None
            fd = RationalTime.parse(fd_raw) if fd_raw else RationalTime.parse("100/3000s")
            fps = round(1.0 / fd.to_seconds(), 3) if fd.to_seconds() > 0 else 0.0
            dur = RationalTime.parse(seq.attrib.get("duration", "0s")).to_seconds() if seq is not None else 0.0
            clips = collect_clips(seq) if seq is not None else []
            non_gap = [c for c in clips if c.element.tag != "gap"]
            out.append({
                "name": proj.attrib.get("name", ""),
                "event": event_name,
                "uid": proj.attrib.get("uid", ""),
                "resolution": f"{w}x{h}" if w and h else "",
                "fps": fps,
                "duration": round(dur, 3),
                "spine_count": sum(1 for c in non_gap if c.lane == 0),
                "clip_count": len(non_gap),
            })
        return out

    def _name_every_clip(self) -> None:
        """Give an id to clips without one of their own: made in Final Cut Pro, or copied there."""
        proj = self._selected_project if self._selected_project is not None else self.root.find(".//project")
        spine = proj.find("sequence/spine") if proj is not None else self.root.find(".//sequence/spine")
        seen: set[str] = set()
        for el in spine.iter() if spine is not None else ():
            if el.tag not in ANCHORED_TAGS:
                continue
            cid = read_clip_id(el)
            if cid and cid not in seen:
                seen.add(cid)
            else:
                self.tag_clip_id(el)

    def clone(self) -> "FCPDocument":
        root_copy = copy.deepcopy(self.root)
        selected_copy: ET.Element | None = None
        if self._selected_project is not None:
            orig_projects = self.root.findall(".//project")
            copy_projects = root_copy.findall(".//project")
            for idx, proj in enumerate(orig_projects):
                if proj is self._selected_project and idx < len(copy_projects):
                    selected_copy = copy_projects[idx]
                    break
        twin = FCPDocument(root_copy, path=self.path, is_bundle=self.is_bundle, selected_project=selected_copy)
        twin.pending_files = dict(self.pending_files)
        twin._id_counters = dict(self._id_counters)
        return twin

    def adopt(self, other: "FCPDocument") -> None:
        """Take over the state of a staged clone (commit step of an atomic batch)."""
        self.root = other.root
        self._selected_project = other._selected_project
        self.pending_files = other.pending_files
        self._id_counters = other._id_counters

    def empty_timeline(self) -> None:
        """Remove every clip, and the files and effects only they used."""
        for child in list(self.spine):
            self.spine.remove(child)
        for res in list(self.resources):
            if res.tag != "format":
                self.resources.remove(res)
        self.pending_files.clear()

    # ------------------------------------------------------------------
    # Properties & element accessors
    # ------------------------------------------------------------------
    @property
    def version(self) -> str:
        return self.root.attrib.get("version", DEFAULT_FCPXML_VERSION)

    @property
    def xml_path(self) -> Path | None:
        if self.path is None:
            return None
        return (self.path / "Info.fcpxml") if self.is_bundle else self.path

    @property
    def resources(self) -> ET.Element:
        res = self.root.find("resources")
        if res is None:
            res = ET.Element("resources")
            insert_idx = 1 if self.root.find("import-options") is not None else 0
            self.root.insert(insert_idx, res)
        return res

    @property
    def library(self) -> ET.Element:
        lib = self.root.find("library")
        if lib is None:
            lib = ET.SubElement(self.root, "library")
        return lib

    @property
    def event(self) -> ET.Element:
        if self._selected_project is not None:
            for ev in self.root.findall(".//event"):
                if self._selected_project in list(ev):
                    return ev
        ev = self.root.find(".//event")
        if ev is None:
            ev = ET.SubElement(self.library, "event", {"name": "fcp-cli"})
        return ev

    @property
    def project(self) -> ET.Element:
        proj = self._selected_project if self._selected_project is not None else self.root.find(".//project")
        if proj is None:
            raise FcpCliError(
                "FCPXML document contains no projects",
                code="no_project",
                hint="Export a project, or an event containing at least one project, from Final Cut Pro.",
            )
        return proj

    @property
    def sequence(self) -> ET.Element:
        if self._selected_project is not None:
            seq = self._selected_project.find("sequence")
            if seq is None:
                name = self._selected_project.attrib.get("name", "(unnamed)")
                raise FcpCliError(
                    f"Project {name!r} has no timeline sequence",
                    code="no_project",
                    hint="Choose a different project or re-export the timeline from Final Cut Pro.",
                )
            return seq
        proj = self.root.find(".//project")
        if proj is not None:
            seq = proj.find("sequence")
            if seq is not None:
                return seq
        seq = self.root.find(".//sequence")
        if seq is None:
            raise FcpCliError(
                "FCPXML document contains no projects",
                code="no_project",
                hint="Export a project, or an event containing at least one project, from Final Cut Pro.",
            )
        return seq

    @property
    def spine(self) -> ET.Element:
        sp = self.sequence.find("spine")
        if sp is None:
            sp = ET.SubElement(self.sequence, "spine")
        return sp

    @property
    def sequence_format_id(self) -> str:
        return self.sequence.attrib.get("format", "r1")

    @property
    def sequence_format(self) -> ET.Element:
        fid = self.sequence_format_id
        for f in self.resources.findall("format"):
            if f.attrib.get("id") == fid:
                return f
        raise ValueError(f"Sequence format {fid!r} not found in <resources>")

    @property
    def frame_duration(self) -> RationalTime:
        fmt = self.sequence_format
        raw = fmt.attrib.get("frameDuration")
        if not raw:
            return RationalTime.parse("100/3000s")
        return RationalTime.parse(raw)

    @property
    def fps(self) -> float:
        return 1.0 / self.frame_duration.to_seconds()

    @property
    def canvas_size(self) -> tuple[int, int]:
        fmt = self.sequence_format
        return int(fmt.attrib.get("width", "1920")), int(fmt.attrib.get("height", "1080"))

    # ------------------------------------------------------------------
    # ID allocation & resource deduplication
    # ------------------------------------------------------------------
    def _used_ids(self) -> set[str]:
        return {el.attrib["id"] for el in self.root.iter() if "id" in el.attrib}

    def alloc_id(self, prefix: str = "r") -> str:
        """Next free XML ID. The tree is scanned once per prefix, then counted."""
        if prefix not in self._id_counters:
            pat = re.compile(rf"^{re.escape(prefix)}(\d+)h?$")
            hits = (pat.match(i) for i in self._used_ids())
            self._id_counters[prefix] = max((int(m.group(1)) for m in hits if m), default=0)
        self._id_counters[prefix] += 1
        return f"{prefix}{self._id_counters[prefix]}"

    def alloc_clip_id(self) -> str:
        if "clip" not in self._id_counters:
            max_n = 0
            for el in self.root.iter():
                if el.tag in ANCHORED_TAGS:
                    m = re.match(r"^c_(\d+)$", read_clip_id(el) or "")
                    if m:
                        max_n = max(max_n, int(m.group(1)))
            self._id_counters["clip"] = max_n
        self._id_counters["clip"] += 1
        return f"c_{self._id_counters['clip']:03d}"

    def tag_clip_id(self, element: ET.Element, clip_id: str | None = None) -> str:
        if element.tag not in METADATA_ALLOWED_TAGS and element.tag not in NOTE_ID_TAGS:
            return ""
        cid = clip_id or self.alloc_clip_id()
        if element.tag in NOTE_ID_TAGS:
            write_note(element, clip_id=cid)
            return cid
        md_block = element.find("metadata")
        if md_block is None:
            md_block = ET.SubElement(element, "metadata")
        for existing in md_block.findall("md"):
            if existing.attrib.get("key") == "com.fcpcli.id":
                existing.attrib["value"] = cid
                return cid
        ET.SubElement(md_block, "md", {"key": "com.fcpcli.id", "value": cid})
        return cid

    def get_clip_id(self, element: ET.Element) -> str | None:
        return read_clip_id(element)

    # ------------------------------------------------------------------
    # Project settings stored in the file itself
    # ------------------------------------------------------------------
    def get_setting(self, key: str) -> str | None:
        for md in self.sequence.findall("./metadata/md"):
            if md.attrib.get("key") == f"com.fcpcli.{key}":
                return md.attrib.get("value")
        return None

    def set_setting(self, key: str, value: str | None) -> None:
        block = self.sequence.find("metadata")
        if block is None:
            if value is None:
                return
            block = ET.SubElement(self.sequence, "metadata")
        full = f"com.fcpcli.{key}"
        for md in list(block.findall("md")):
            if md.attrib.get("key") == full:
                block.remove(md)
        if value is not None:
            ET.SubElement(block, "md", {"key": full, "value": value})
        if len(block) == 0:
            self.sequence.remove(block)

    # ------------------------------------------------------------------
    # Generated art
    # ------------------------------------------------------------------
    @property
    def art_dir(self) -> Path:
        base = self.path.parent if self.path is not None else Path.home() / ".config" / "fcp-cli"
        return base / "fcp-cli-assets"

    def add_generated_png(self, filename: str, data: bytes, width: int, height: int) -> str:
        """Register a generated PNG and return its asset ID."""
        path = self.art_dir / filename
        if not path.is_file():
            self.pending_files[path] = data
        info = MediaInfo(
            path=str(path),
            uri=path.as_uri(),
            name=path.stem,
            media_kind="still",
            duration=RationalTime.zero(),
            width=width,
            height=height,
            video_streams=1,
        )
        return self.get_or_create_asset(info)

    def get_or_create_format(self, spec: FormatSpec) -> str:
        want_fd = spec.frame_duration.to_fcpxml() if spec.frame_duration else None
        for fmt in self.resources.findall("format"):
            same_w = fmt.attrib.get("width") == str(spec.width)
            same_h = fmt.attrib.get("height") == str(spec.height)
            same_fd = fmt.attrib.get("frameDuration") == want_fd
            if same_w and same_h and same_fd:
                return fmt.attrib["id"]
        fid = self.alloc_id("r")
        ET.SubElement(self.resources, "format", spec.to_attrs(fid))
        return fid

    def get_or_create_asset(self, info: MediaInfo) -> str:
        # Deduplicate by media-rep URI
        for asset in self.resources.findall("asset"):
            rep = asset.find("media-rep")
            if rep is not None and rep.attrib.get("src") == info.uri:
                return asset.attrib["id"]

        fmt_id: str | None = None
        if info.has_video and info.width and info.height:
            if info.is_still:
                spec = format_still_spec(info.width, info.height, info.color_space or REC709)
            else:
                fd = info.frame_duration or self.frame_duration
                fps_label = f"{round(1.0 / fd.to_seconds())}"
                if abs(1.0 / fd.to_seconds() - 23.976) < 0.05:
                    fps_label = "2398"
                elif abs(1.0 / fd.to_seconds() - 29.97) < 0.05:
                    fps_label = "2997"
                elif abs(1.0 / fd.to_seconds() - 59.94) < 0.05:
                    fps_label = "5994"
                spec = FormatSpec(
                    width=info.width,
                    height=info.height,
                    frame_duration=fd,
                    fps_label=fps_label,
                    name=f"FFVideoFormat{info.width}x{info.height}p{fps_label}",
                    color_space=info.color_space or REC709,
                )
            fmt_id = self.get_or_create_format(spec)

        aid = self.alloc_id("r")
        attrs: dict[str, str] = {
            "id": aid,
            "name": info.name,
            "start": "0s",
            "duration": info.duration.to_fcpxml(),
        }
        if info.has_video:
            attrs["hasVideo"] = "1"
            attrs["videoSources"] = str(max(1, info.video_streams))
            if fmt_id:
                attrs["format"] = fmt_id
        if info.has_audio:
            attrs["hasAudio"] = "1"
            attrs["audioSources"] = str(max(1, info.audio_streams))
            attrs["audioChannels"] = str(info.audio_channels or 2)
            attrs["audioRate"] = asset_audio_rate(info.audio_sample_rate)

        asset_el = ET.SubElement(self.resources, "asset", attrs)
        ET.SubElement(asset_el, "media-rep", {"kind": "original-media", "src": info.uri})
        return aid

    def get_or_create_effect(self, name: str, uid: str, src: str | None = None) -> str:
        for eff in self.resources.findall("effect"):
            if eff.attrib.get("uid") == uid:
                return eff.attrib["id"]
        eid = self.alloc_id("r")
        attrs = {"id": eid, "name": name, "uid": uid}
        if src:
            attrs["src"] = src
        ET.SubElement(self.resources, "effect", attrs)
        return eid

    def get_asset(self, asset_id: str) -> ET.Element | None:
        for asset in self.resources.findall("asset"):
            if asset.attrib.get("id") == asset_id:
                return asset
        return None

    def get_asset_media_path(self, asset_id: str) -> str | None:
        from urllib.parse import unquote, urlparse

        asset = self.get_asset(asset_id)
        if asset is None:
            return None
        rep = asset.find("media-rep")
        if rep is None:
            return None
        src = rep.attrib.get("src", "")
        parsed = urlparse(src)
        if parsed.scheme == "file":
            return unquote(parsed.path)
        return None

    def get_free_lane(self, parent: ET.Element, positive: bool = True) -> int:
        used = {
            int(ch.attrib["lane"])
            for ch in parent
            if "lane" in ch.attrib and ch.tag in ANCHORED_TAGS
        }
        if positive:
            lane = 1
            while lane in used:
                lane += 1
            return lane
        lane = -1
        while lane in used:
            lane -= 1
        return lane

    def free_lane_between(self, begin: RationalTime, end: RationalTime, first: int = 1) -> int:
        """Lowest lane at or beyond ``first`` with nothing on it between two timeline times.

        ``first`` also sets the direction: negative lanes count downwards.
        """
        busy: set[int] = set()
        for c in collect_clips(self.sequence):
            if c.lane != 0 and c.timeline_offset.value < end.value and (c.timeline_offset + c.duration).value > begin.value:
                busy.add(c.lane)
        step = 1 if first > 0 else -1
        lane = first
        while lane in busy:
            lane += step
        return lane

    def lift(self, element: ET.Element) -> int:
        """Move a connected clip up one lane, and whatever it would then collide with; returns the lane left free."""
        spans: dict[int, list[Any]] = {}
        for c in collect_clips(self.sequence):
            if c.lane > 0:
                holder = c.element if "lane" in c.element.attrib else c.parent
                begin, end = c.timeline_offset.to_seconds(), (c.timeline_offset + c.duration).to_seconds()
                known = spans.setdefault(id(holder), [holder, begin, end])
                known[1:] = [min(known[1], begin), max(known[2], end)]

        def raise_one(row: list[Any]) -> None:
            lane = int(row[0].attrib["lane"])
            for other in spans.values():
                if other is not row and int(other[0].attrib["lane"]) == lane + 1 and other[1] < row[2] - 1e-6 and other[2] > row[1] + 1e-6:
                    raise_one(other)
            row[0].attrib["lane"] = str(lane + 1)

        mine = next(row for row in spans.values() if row[0] is element or element in list(row[0]))
        raise_one(mine)
        return int(mine[0].attrib["lane"]) - 1

    # ------------------------------------------------------------------
    # Timeline recalculation
    # ------------------------------------------------------------------
    def recalculate_spine(self) -> RationalTime:
        """Recompute contiguous spine offsets and sequence duration.

        Handles ``<transition>`` elements centered across the boundary between
        their adjacent clips without advancing the spine cursor twice.
        """
        spine = self.spine
        cursor = RationalTime.zero()
        children = list(spine)

        for i, child in enumerate(children):
            if child.tag == "transition":
                dur = RationalTime.parse(child.attrib.get("duration", "0s"))
                half = dur / 2
                assert isinstance(half, RationalTime)
                off = cursor - half
                if off.value < 0:
                    off = RationalTime.zero()
                child.attrib["offset"] = off.snap_to_frame(self.frame_duration).to_fcpxml()
                continue

            if child.tag not in CLIP_TAGS:
                continue

            child.attrib["offset"] = cursor.to_fcpxml()
            dur = RationalTime.parse(child.attrib.get("duration", "0s"))
            cursor = cursor + dur

        for storyline in spine.iter("spine"):
            if "lane" in storyline.attrib:
                self._recalculate_storyline(storyline)

        self.sequence.attrib["duration"] = cursor.to_fcpxml()
        self.project.attrib["modDate"] = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S +0000"
        )
        return cursor

    def _recalculate_storyline(self, storyline: ET.Element) -> None:
        cursor: RationalTime | None = None
        for child in list(storyline):
            if child.tag == "transition":
                half = RationalTime.parse(child.attrib.get("duration", "0s")) / 2
                base = cursor or RationalTime.zero()
                off = base if base.value < half.value else base - half
                child.attrib["offset"] = off.snap_to_frame(self.frame_duration).to_fcpxml()
            elif child.tag in CLIP_TAGS:
                if cursor is None:
                    cursor = RationalTime.zero()
                child.attrib["offset"] = cursor.to_fcpxml()
                cursor = cursor + RationalTime.parse(child.attrib.get("duration", "0s"))

    # ------------------------------------------------------------------
    # Serialization, validation & history
    # ------------------------------------------------------------------
    def to_xml_bytes(self) -> bytes:
        root_copy = copy.deepcopy(self.root)
        normalize_tree(root_copy)
        _indent_xml(root_copy)
        body = ET.tostring(root_copy, encoding="unicode")
        header = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
        return (header + body + "\n").encode("utf-8")

    def _history_dir(self, target_file: Path) -> Path:
        return target_file.parent / HISTORY_DIRNAME / target_file.stem

    def _push_history(self, target_file: Path) -> None:
        if not target_file.is_file():
            return
        hdir = self._history_dir(target_file)
        undo_dir = hdir / "undo"
        redo_dir = hdir / "redo"
        undo_dir.mkdir(parents=True, exist_ok=True)
        # Clear redo stack on new mutation
        if redo_dir.is_dir():
            shutil.rmtree(redo_dir)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
        shutil.copy2(target_file, undo_dir / f"{stamp}.fcpxml")
        # Retain at most 50 snapshots
        snaps = sorted(undo_dir.glob("*.fcpxml"))
        for old in snaps[:-50]:
            old.unlink(missing_ok=True)

    def save(
        self,
        path: str | Path | None = None,
        *,
        validate: bool = True,
        save_history: bool = True,
        check_media_exists: bool = False,
    ) -> ValidationResult | None:
        dest = Path(path).expanduser().resolve() if path is not None else self.path
        if dest is None:
            raise ValueError("No output path specified for FCPDocument.save()")

        is_bundle = dest.suffix == ".fcpxmld"
        if is_bundle:
            dest.mkdir(parents=True, exist_ok=True)
            xml_dest = dest / "Info.fcpxml"
            plist_path = dest / "Info.plist"
            if not plist_path.exists():
                with plist_path.open("wb") as f:
                    plistlib.dump({"FCPXMLVersion": self.version}, f)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            xml_dest = dest

        _turn_down_switched_off(self.root)
        normalize_tree(self.root)
        payload = self.to_xml_bytes()

        fd, tmp_name = tempfile.mkstemp(dir=xml_dest.parent, suffix=".fcpxml.tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
            val_res: ValidationResult | None = None
            if validate:
                val_res = validate_all(
                    tmp_path,
                    root=self.root,
                    version=self.version,
                    check_media_exists=check_media_exists,
                )
                if not val_res.valid:
                    msgs = "; ".join(i.message for i in val_res.errors[:5])
                    raise ProjectInvalidError(
                        f"FCPXML validation failed: {msgs}",
                        hint="Nothing was written; the project on disk is unchanged.",
                        details=[i.to_dict() for i in val_res.errors[:10]],
                    )
            for art_path, blob in self.pending_files.items():
                art_path.parent.mkdir(parents=True, exist_ok=True)
                art_path.write_bytes(blob)
            self.pending_files = {}
            if save_history and xml_dest.is_file():
                self._push_history(xml_dest)
            os.replace(tmp_path, xml_dest)
        finally:
            tmp_path.unlink(missing_ok=True)

        self.path = dest
        self.is_bundle = is_bundle
        return val_res

    @classmethod
    def undo(cls, path: str | Path) -> dict[str, Any]:
        p = Path(path).expanduser().resolve()
        xml_file = (p / "Info.fcpxml") if p.suffix == ".fcpxmld" else p
        hdir = xml_file.parent / HISTORY_DIRNAME / xml_file.stem
        undo_dir = hdir / "undo"
        redo_dir = hdir / "redo"
        snaps = sorted(undo_dir.glob("*.fcpxml")) if undo_dir.is_dir() else []
        if not snaps:
            raise ValueError(f"No undo history available for {p}")
        redo_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
        shutil.copy2(xml_file, redo_dir / f"{stamp}.fcpxml")
        latest = snaps[-1]
        shutil.copy2(latest, xml_file)
        latest.unlink()
        return {"restored": str(latest.name), "remaining_undo": len(snaps) - 1}

    @classmethod
    def redo(cls, path: str | Path) -> dict[str, Any]:
        p = Path(path).expanduser().resolve()
        xml_file = (p / "Info.fcpxml") if p.suffix == ".fcpxmld" else p
        hdir = xml_file.parent / HISTORY_DIRNAME / xml_file.stem
        undo_dir = hdir / "undo"
        redo_dir = hdir / "redo"
        snaps = sorted(redo_dir.glob("*.fcpxml")) if redo_dir.is_dir() else []
        if not snaps:
            raise ValueError(f"No redo history available for {p}")
        undo_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
        shutil.copy2(xml_file, undo_dir / f"{stamp}.fcpxml")
        latest = snaps[-1]
        shutil.copy2(latest, xml_file)
        latest.unlink()
        return {"reapplied": str(latest.name), "remaining_redo": len(snaps) - 1}

    # ------------------------------------------------------------------
    # Inspection & diffing
    # ------------------------------------------------------------------
    def summary(self) -> dict[str, Any]:
        w, h = self.canvas_size
        seq = self.sequence
        clips = collect_clips(seq)
        spine_items: list[dict[str, Any]] = []
        transitions: list[dict[str, Any]] = []

        for child in list(self.spine):
            if child.tag == "transition":
                fv = child.find("filter-video")
                transitions.append(
                    {
                        "name": child.attrib.get("name", fv.attrib.get("name", "") if fv is not None else ""),
                        "offset": child.attrib.get("offset", "0s"),
                        "duration": child.attrib.get("duration", "0s"),
                    }
                )
            elif child.tag in CLIP_TAGS:
                entry = self._describe_clip(child, lane=0)
                spine_items.append(entry)

        anchored_items: list[dict[str, Any]] = []
        for c in clips:
            if c.lane != 0:
                d = self._describe_clip(c.element, lane=c.lane)
                d["timeline_offset"] = c.timeline_offset.to_fcpxml()
                d["timeline_offset_sec"] = round(c.timeline_offset.to_seconds(), 3)
                anchored_items.append(d)

        dur = RationalTime.parse(seq.attrib.get("duration", "0s"))
        return {
            "path": str(self.path) if self.path else None,
            "version": self.version,
            "event": self.event.attrib.get("name", ""),
            "project": self.project.attrib.get("name", ""),
            "resolution": f"{w}x{h}",
            "fps": round(self.fps, 3),
            "frame_duration": self.frame_duration.to_fcpxml(),
            "audio_rate": seq.attrib.get("audioRate", "48k"),
            "audio_layout": seq.attrib.get("audioLayout", "stereo"),
            "duration": dur.to_fcpxml(),
            "duration_seconds": round(dur.to_seconds(), 3),
            "duration_tc": dur.to_timecode(self.fps),
            "resource_counts": {
                "formats": len(self.resources.findall("format")),
                "assets": len(self.resources.findall("asset")),
                "effects": len(self.resources.findall("effect")),
                "media": len(self.resources.findall("media")),
            },
            "spine_count": len(spine_items),
            "anchored_count": len(anchored_items),
            "transition_count": len(transitions),
            "spine": spine_items,
            "transitions": transitions,
            "anchored": sorted(anchored_items, key=lambda x: (x["timeline_offset_sec"], x["lane"])),
        }

    def _describe_clip(self, el: ET.Element, lane: int) -> dict[str, Any]:
        dur = RationalTime.parse(el.attrib.get("duration", "0s"))
        off = RationalTime.parse(el.attrib.get("offset", "0s"))
        st = RationalTime.parse(el.attrib.get("start", "0s"))
        info: dict[str, Any] = {
            "id": self.get_clip_id(el),
            "tag": el.tag,
            "name": el.attrib.get("name", ""),
            "lane": lane,
            "offset": off.to_fcpxml(),
            "offset_sec": round(off.to_seconds(), 3),
            "start": st.to_fcpxml(),
            "duration": dur.to_fcpxml(),
            "duration_sec": round(dur.to_seconds(), 3),
            "enabled": el.attrib.get("enabled", "1") != "0",
        }
        if "audioRole" in el.attrib or "role" in el.attrib:
            info["role"] = el.attrib.get("audioRole") or el.attrib.get("role")
        if "audioStart" in el.attrib:
            info["audioStart"] = el.attrib["audioStart"]
        if "audioDuration" in el.attrib:
            info["audioDuration"] = el.attrib["audioDuration"]
        vfx = [f.attrib.get("name", "") for f in el.findall("filter-video")]
        if vfx:
            info["video_effects"] = vfx
        afx = [f.attrib.get("name", "") for f in el.findall("filter-audio")]
        if afx:
            info["audio_effects"] = afx
        tm = el.find("timeMap")
        if tm is not None:
            info["timeMap_points"] = len(tm.findall("timept"))
        tr = el.find("adjust-transform")
        if tr is not None:
            kf_count = len(tr.findall(".//keyframe"))
            info["transform"] = {
                "position": tr.attrib.get("position", "0 0"),
                "scale": tr.attrib.get("scale", "1 1"),
                "rotation": tr.attrib.get("rotation", "0"),
                "keyframes": kf_count,
            }
        av = el.find("adjust-volume")
        if av is not None:
            info["volume"] = av.attrib.get("amount", "0dB")
            info["volume_keyframes"] = len(av.findall(".//keyframe"))
        if el.tag == "title":
            texts = ["".join(t.itertext()).strip() for t in el.findall("text")]
            info["text"] = " | ".join(t for t in texts if t)
        markers = [m.attrib.get("value", "") for m in el.findall("marker") + el.findall("chapter-marker")]
        if markers:
            info["markers"] = markers
        return info
