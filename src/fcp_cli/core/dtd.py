"""FCPXML DTD child ordering normalizer and semantic/DTD validators."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
import subprocess
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

from fcp_cli.core.timecode import RationalTime

FCP_DTD_DIR = Path(
    "/Applications/Final Cut Pro.app/Contents/Frameworks/"
    "Interchange.framework/Versions/A/Resources"
)

# Shared DTD content-model entity groups (FCPXML 1.11 - 1.15)
_TIMING_PARAMS = ("conform-rate", "timeMap")
_INTRINSIC_VIDEO = (
    "object-tracker",
    "adjust-crop",
    "adjust-corners",
    "adjust-conform",
    "adjust-transform",
    "adjust-blend",
    "adjust-stabilization",
    "adjust-rollingShutter",
    "adjust-360-transform",
    "adjust-reorient",
    "adjust-orientation",
    "adjust-cinematic",
    "adjust-colorConform",
    "adjust-stereo-3D",
)
_INTRINSIC_PRIMITIVE_VIDEO = _INTRINSIC_VIDEO + ("adjust-natural-motion-blur",)
_INTRINSIC_AUDIO = ("adjust-volume", "adjust-panner")
_AUDIO_ENHANCEMENTS = (
    "adjust-loudness",
    "adjust-noiseReduction",
    "adjust-humReduction",
    "adjust-EQ",
    "adjust-matchEQ",
    "adjust-voiceIsolation",
)
_ANCHOR_ITEMS = (
    "audio",
    "video",
    "clip",
    "title",
    "caption",
    "mc-clip",
    "ref-clip",
    "sync-clip",
    "asset-clip",
    "audition",
    "spine",
    "live-drawing",
)
_CLIP_ITEMS = (
    "audio",
    "video",
    "clip",
    "title",
    "mc-clip",
    "ref-clip",
    "sync-clip",
    "asset-clip",
    "audition",
    "gap",
    "live-drawing",
)
_MARKER_ITEMS = (
    "marker",
    "chapter-marker",
    "rating",
    "keyword",
    "analysis-marker",
    "hidden-clip-marker",
)
_VIDEO_FILTERS = ("filter-video", "filter-video-mask")

# Map parent tag -> tuple of slots (each slot is a tuple of tags sharing order rank).
# Relative order within the same slot is ALWAYS preserved (stable sort).
_DTD_ORDER_SLOTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "fcpxml": (
        ("import-options",),
        ("resources",),
        ("library", "event") + _CLIP_ITEMS + ("collection-folder", "keyword-collection", "smart-collection", "project"),
    ),
    "resources": (
        ("asset", "effect", "format", "media", "locator"),
    ),
    "asset": (
        ("media-rep",),
        ("metadata",),
    ),
    "sequence": (
        ("note",),
        ("spine",),
        ("metadata",),
    ),
    "asset-clip": (
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        *((t,) for t in _INTRINSIC_VIDEO),
        *((t,) for t in _INTRINSIC_AUDIO),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        ("audio-channel-source",),
        _VIDEO_FILTERS,
        ("filter-audio",),
        ("metadata",),
    ),
    "clip": (
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        *((t,) for t in _INTRINSIC_VIDEO),
        *((t,) for t in _INTRINSIC_AUDIO),
        _CLIP_ITEMS + ("spine", "caption"),
        _MARKER_ITEMS,
        ("audio-channel-source",),
        _VIDEO_FILTERS,
        ("filter-audio",),
        ("metadata",),
    ),
    "video": (
        ("param",),
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        *((t,) for t in _INTRINSIC_PRIMITIVE_VIDEO),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        _VIDEO_FILTERS,
        ("reserved",),
    ),
    "audio": (
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        ("adjust-volume",),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        ("filter-audio",),
    ),
    "title": (
        ("param",),
        ("text",),
        ("text-style-def",),
        ("note",),
        *((t,) for t in _INTRINSIC_VIDEO),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        _VIDEO_FILTERS,
        ("metadata",),
    ),
    "gap": (
        ("note",),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        ("metadata",),
    ),
    "ref-clip": (
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        *((t,) for t in _INTRINSIC_VIDEO),
        *((t,) for t in _INTRINSIC_AUDIO),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        ("audio-role-source",),
        _VIDEO_FILTERS,
        ("filter-audio",),
        ("metadata",),
    ),
    "sync-clip": (
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        *((t,) for t in _INTRINSIC_VIDEO),
        *((t,) for t in _INTRINSIC_AUDIO),
        _CLIP_ITEMS + ("spine", "caption"),
        _MARKER_ITEMS,
        ("sync-source",),
        _VIDEO_FILTERS,
        ("filter-audio",),
        ("metadata",),
    ),
    "mc-clip": (
        ("note",),
        *((t,) for t in _TIMING_PARAMS),
        *((t,) for t in _INTRINSIC_AUDIO),
        ("mc-source",),
        _ANCHOR_ITEMS,
        _MARKER_ITEMS,
        ("filter-audio",),
        ("metadata",),
    ),
    "param": (
        ("fadeIn",),
        ("fadeOut",),
        ("keyframeAnimation",),
        ("param",),
    ),
    "adjust-crop": (
        ("crop-rect",),
        ("trim-rect",),
        ("pan-rect",),
    ),
    "audio-channel-source": (
        *((t,) for t in _AUDIO_ENHANCEMENTS),
        *((t,) for t in _INTRINSIC_AUDIO),
        ("filter-audio",),
        ("mute",),
    ),
    "audio-role-source": (
        *((t,) for t in _AUDIO_ENHANCEMENTS),
        *((t,) for t in _INTRINSIC_AUDIO),
        ("filter-audio",),
        ("mute",),
    ),
    "transition": (
        ("filter-video",),
        ("filter-audio",),
        _MARKER_ITEMS,
        ("metadata",),
        ("reserved",),
    ),
    "filter-video": (
        ("data",),
        ("param",),
    ),
    "filter-video-mask": (
        ("mask-shape", "mask-isolation", "mask-semantic"),
        ("filter-video",),
    ),
    "filter-audio": (
        ("data",),
        ("param",),
    ),
    "caption": (
        ("text",),
        ("text-style-def",),
        ("note",),
    ),
    "adjust-blend": (
        ("param",),
        ("reserved",),
    ),
}

_TAG_RANK: dict[str, dict[str, int]] = {
    parent: {tag: idx for idx, slot in enumerate(slots) for tag in slot}
    for parent, slots in _DTD_ORDER_SLOTS.items()
}


def normalize_tree(element: ET.Element) -> None:
    """Recursively reorder child elements to strictly match FCPXML DTD order."""
    ranks = _TAG_RANK.get(element.tag)
    if ranks is not None and len(element) > 1:
        unknown_rank = len(_DTD_ORDER_SLOTS[element.tag]) + 1
        children = list(element)
        # Python's list.sort / sorted is Timsort (stable)
        indexed = sorted(
            enumerate(children),
            key=lambda pair: (ranks.get(pair[1].tag, unknown_rank), pair[0]),
        )
        new_order = [child for _, child in indexed]
        if new_order != children:
            for child in children:
                element.remove(child)
            element.extend(new_order)

    for child in element:
        normalize_tree(child)


def find_dtd(version: str = "1.14") -> Path | None:
    """Locate the official Apple FCPXML DTD matching ``version``."""
    ver = version.strip().replace(".", "_")
    candidate = FCP_DTD_DIR / f"FCPXMLv{ver}.dtd"
    if candidate.is_file():
        return candidate
    if FCP_DTD_DIR.is_dir():
        # Fall back to closest installed DTD (prefer highest <= requested, else highest)
        available = sorted(FCP_DTD_DIR.glob("FCPXMLv*.dtd"))
        if available:
            return available[-1]
    return None


@dataclass
class ValidationIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str
    element: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "element": self.element,
        }


@dataclass
class ValidationResult:
    valid: bool
    dtd_path: str | None = None
    dtd_output: str = ""
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    def to_dict(self) -> dict:
        return {
            "valid": self.valid,
            "dtd_path": self.dtd_path,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "dtd_output": self.dtd_output,
            "issues": [i.to_dict() for i in self.issues],
        }


def validate_dtd(xml_path: str | Path, version: str | None = None) -> ValidationResult:
    """Validate an FCPXML file against Apple's official DTD using ``xmllint``."""
    path = Path(xml_path)
    if not path.is_file():
        return ValidationResult(
            valid=False,
            issues=[ValidationIssue("error", "file_not_found", f"File not found: {path}")],
        )

    if version is None:
        try:
            root = ET.parse(path).getroot()
            version = root.attrib.get("version", "1.14")
        except ET.ParseError as exc:
            return ValidationResult(
                valid=False,
                issues=[ValidationIssue("error", "xml_parse_error", str(exc))],
            )

    dtd = find_dtd(version)
    xmllint = shutil.which("xmllint")
    if dtd is None or xmllint is None:
        return ValidationResult(
            valid=True,
            dtd_path=str(dtd) if dtd else None,
            issues=[
                ValidationIssue(
                    "warning",
                    "dtd_unavailable",
                    "Official FCPXML DTD or xmllint not available; skipped DTD check.",
                )
            ],
        )

    proc = subprocess.run(
        [xmllint, "--noout", "--dtdvalid", dtd.resolve().as_uri(), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    output = (proc.stderr or proc.stdout).strip()
    issues: list[ValidationIssue] = []
    if proc.returncode != 0:
        for line in output.splitlines():
            if line.strip():
                issues.append(ValidationIssue("error", "dtd_invalid", line.strip()))
        return ValidationResult(
            valid=False,
            dtd_path=str(dtd),
            dtd_output=output,
            issues=issues,
        )
    return ValidationResult(valid=True, dtd_path=str(dtd), dtd_output=output, issues=[])


def _uri_to_path(uri: str) -> Path | None:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    return Path(unquote(parsed.path))


def validate_semantic(root: ET.Element, check_media_exists: bool = True) -> list[ValidationIssue]:
    """Run semantic integrity and editorial QC checks on an FCPXML tree."""
    issues: list[ValidationIssue] = []
    seen_ids: dict[str, str] = {}
    ref_attrs = ("ref", "format", "projectRef", "tracking", "dataLocator")

    # 1. Duplicate IDs
    for el in root.iter():
        eid = el.attrib.get("id")
        if eid is not None:
            if not eid or not (eid[0].isalpha() or eid[0] == "_"):
                issues.append(
                    ValidationIssue("error", "invalid_id", f"XML ID {eid!r} must start with a letter", el.tag)
                )
            if eid in seen_ids:
                issues.append(
                    ValidationIssue(
                        "error",
                        "duplicate_id",
                        f"Duplicate XML ID {eid!r} on <{el.tag}> and <{seen_ids[eid]}>",
                        el.tag,
                    )
                )
            else:
                seen_ids[eid] = el.tag

    # 2. Broken IDREFs
    for el in root.iter():
        for attr in ref_attrs:
            ref = el.attrib.get(attr)
            if ref and ref not in seen_ids:
                issues.append(
                    ValidationIssue(
                        "error",
                        "broken_ref",
                        f"<{el.tag}> attribute {attr}={ref!r} references missing ID",
                        el.tag,
                    )
                )

    # 3. Asset checks (<asset> must not have src; media-rep files exist)
    for asset in root.findall("./resources/asset"):
        if "src" in asset.attrib:
            issues.append(
                ValidationIssue(
                    "error",
                    "asset_has_src",
                    f"<asset id={asset.attrib.get('id')}> has forbidden 'src' attribute; use <media-rep src='...'>",
                    "asset",
                )
            )
        reps = asset.findall("media-rep")
        if not reps:
            issues.append(
                ValidationIssue(
                    "error",
                    "missing_media_rep",
                    f"<asset id={asset.attrib.get('id')}> has no <media-rep>",
                    "asset",
                )
            )
        if check_media_exists:
            for rep in reps:
                src = rep.attrib.get("src", "")
                p = _uri_to_path(src)
                if p is not None and not p.exists():
                    issues.append(
                        ValidationIssue(
                            "warning",
                            "missing_media_file",
                            f"Media file does not exist: {p}",
                            "media-rep",
                        )
                    )

    # 4. Sequence / spine checks (flash frames, gaps, timeMaps, transitions, music)
    format_map = {f.attrib["id"]: f for f in root.findall("./resources/format") if "id" in f.attrib}
    for seq in root.iter("sequence"):
        fmt = format_map.get(seq.attrib.get("format", ""))
        fd = RationalTime.parse("1/30s")
        if fmt is not None and "frameDuration" in fmt.attrib:
            try:
                fd = RationalTime.parse(fmt.attrib["frameDuration"])
            except ValueError:
                pass
        spine = seq.find("spine")
        if spine is None:
            continue
        children = list(spine)
        for i, child in enumerate(children):
            dur_str = child.attrib.get("duration")
            if dur_str is not None:
                try:
                    dur = RationalTime.parse(dur_str)
                    if dur.value <= 0 and child.tag != "gap":
                        issues.append(
                            ValidationIssue(
                                "error",
                                "non_positive_duration",
                                f"Spine <{child.tag}> '{child.attrib.get('name', '')}' has duration {dur_str}",
                                child.tag,
                            )
                        )
                    elif (
                        child.tag not in ("transition", "gap")
                        and fd.value > 0
                        and dur.value < fd.value * 3
                    ):
                        issues.append(
                            ValidationIssue(
                                "warning",
                                "flash_frame",
                                f"Spine <{child.tag}> '{child.attrib.get('name', '')}' is shorter than 3 frames ({dur_str})",
                                child.tag,
                            )
                        )
                except ValueError as exc:
                    issues.append(
                        ValidationIssue("error", "invalid_duration", f"Invalid duration {dur_str!r}: {exc}", child.tag)
                    )
            # Chapters and pauses are placed on purpose; project check finds real black holes.
            if child.tag == "gap" and child.attrib.get("name") not in ("Chapter", "Pause"):
                issues.append(
                    ValidationIssue(
                        "warning",
                        "timeline_gap",
                        f"Gap of {child.attrib.get('duration', '?')} at offset {child.attrib.get('offset', '?')}",
                        "gap",
                    )
                )
            if child.tag == "transition" and (i == 0 or i == len(children) - 1):
                issues.append(
                    ValidationIssue(
                        "warning",
                        "edge_transition",
                        f"Transition '{child.attrib.get('name', '')}' is at spine edge",
                        "transition",
                    )
                )

    # 5. Monotonic timeMap check
    for tm in root.iter("timeMap"):
        pts = tm.findall("timept")
        prev_t: RationalTime | None = None
        for pt in pts:
            try:
                cur_t = RationalTime.parse(pt.attrib.get("time", ""))
            except ValueError:
                issues.append(
                    ValidationIssue("error", "invalid_timept", f"Invalid timept time: {pt.attrib}", "timept")
                )
                continue
            if prev_t is not None and cur_t.value <= prev_t.value:
                issues.append(
                    ValidationIssue(
                        "error",
                        "non_monotonic_timemap",
                        f"<timept time='{cur_t}'> is not strictly greater than previous '{prev_t}'",
                        "timept",
                    )
                )
            prev_t = cur_t

    # 6. Check adjust-volume child ordering
    for av in root.iter("adjust-volume"):
        for ch in av:
            if ch.tag != "param":
                issues.append(
                    ValidationIssue(
                        "error",
                        "invalid_adjust_volume_child",
                        f"<{ch.tag}> must be nested inside <adjust-volume><param name='amount'>, not directly under <adjust-volume>",
                        "adjust-volume",
                    )
                )

    # 7. Check for un-ducked music clips alongside dialogue
    has_dialogue = any(
        (el.attrib.get("audioRole", "") or el.attrib.get("role", "")).startswith("dialogue")
        for el in root.iter()
    )
    if has_dialogue:
        for el in root.iter():
            role = el.attrib.get("audioRole", "") or el.attrib.get("role", "")
            if role.startswith("music"):
                av = el.find("adjust-volume")
                has_kf = av is not None and av.find(".//keyframeAnimation") is not None
                level = av.attrib.get("amount", "0dB") if av is not None else "0dB"
                try:
                    quiet = float(level.replace("dB", "")) <= -16
                except ValueError:
                    quiet = False
                if not has_kf and not quiet:
                    issues.append(
                        ValidationIssue(
                            "warning",
                            "unducked_music",
                            f"Music clip '{el.attrib.get('name', '')}' is set to {level} under speech; measure it with project levels, then lower it or use audio duck if it is too loud",
                            el.tag,
                        )
                    )

    return issues


def validate_all(
    xml_path: str | Path,
    root: ET.Element | None = None,
    version: str | None = None,
    check_media_exists: bool = True,
) -> ValidationResult:
    """Run both DTD validation and semantic QC checks."""
    dtd_res = validate_dtd(xml_path, version=version)
    if root is None:
        try:
            root = ET.parse(xml_path).getroot()
        except ET.ParseError:
            return dtd_res
    sem_issues = validate_semantic(root, check_media_exists=check_media_exists)
    combined = list(dtd_res.issues) + sem_issues
    has_errors = any(i.severity == "error" for i in combined)
    return ValidationResult(
        valid=not has_errors,
        dtd_path=dtd_res.dtd_path,
        dtd_output=dtd_res.dtd_output,
        issues=combined,
    )
