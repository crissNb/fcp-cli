"""Analyze existing Final Cut Pro events, projects, or libraries to draft an editing profile."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
from statistics import median
from typing import Any
import unicodedata
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

from fcp_cli import profiles
from fcp_cli.core.document import FCPDocument, is_silent
from fcp_cli.core.errors import FcpCliError, NotFoundError, ToolError
from fcp_cli.core.geometry import parse_pair, pct_to_px
from fcp_cli.core.roles import misnamed_sounds, volume_setting, written_role
from fcp_cli.core.selectors import collect_clips
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.audit_ops import _is_still, _items, _longest_rest, _movement, _sections, audit
from fcp_cli.ops.fcp_bridge import inspect_bundle
from fcp_cli.ops.level_ops import _sounds, level_report

MIN_PROJECT_SECONDS = 5.0
MAX_TEXT_STYLES = 10
MAX_ITEMS = 15

_PREFERRED_PRESETS: tuple[tuple[str, tuple[int, int]], ...] = (
    ("1080p", (1920, 1080)),
    ("4k", (3840, 2160)),
    ("720p", (1280, 720)),
    ("2k", (2560, 1440)),
    ("shorts", (1080, 1920)),
    ("vertical-4k", (2160, 3840)),
    ("vertical-720p", (720, 1280)),
    ("square", (1080, 1080)),
    ("ultrawide", (3440, 1440)),
)
_STANDARD_FPS: tuple[tuple[float, str], ...] = (
    (23.976, "23.976"),
    (24.0, "24"),
    (25.0, "25"),
    (29.97, "29.97"),
    (30.0, "30"),
    (50.0, "50"),
    (59.94, "59.94"),
    (60.0, "60"),
)


def _format_preset(resolution: str) -> str:
    m = re.fullmatch(r"(\d+)x(\d+)", resolution.strip())
    if not m:
        return resolution or "1080p"
    wh = (int(m.group(1)), int(m.group(2)))
    for name, dims in _PREFERRED_PRESETS:
        if dims == wh:
            return name
    return f"{wh[0]}x{wh[1]}"


def _format_fps(fps: float) -> str:
    if fps <= 0:
        return "30"
    for val, label in _STANDARD_FPS:
        if abs(fps - val) < 0.05:
            return label
    return f"{fps:g}"


def _expand_inputs(paths: list[str | Path]) -> tuple[list[Path], list[Path]]:
    """Split input paths into ``(fcpbundles, xml_or_fcpxmld_paths)``."""
    bundles: list[Path] = []
    xmls: list[Path] = []
    for raw in paths:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            raise NotFoundError(f"Path not found: {p}", code="file_not_found")
        if p.is_dir() and p.suffix == ".fcpbundle":
            bundles.append(p)
        elif p.is_dir() and p.suffix == ".fcpxmld":
            xmls.append(p)
        elif p.is_file() and p.suffix.lower() in (".fcpxml", ".xml"):
            xmls.append(p)
        elif p.is_dir():
            found = sorted(
                child
                for child in p.iterdir()
                if (child.is_file() and child.suffix.lower() == ".fcpxml")
                or (child.is_dir() and child.suffix == ".fcpxmld")
            )
            if not found:
                raise NotFoundError(
                    f"No .fcpxml or .fcpxmld files found in {p}",
                    code="no_exports_found",
                    hint="In Final Cut Pro, select your event or project and choose File > Export XML.",
                )
            xmls.extend(found)
        else:
            raise FcpCliError(
                f"Unsupported input file: {p.name}",
                code="unsupported_input",
                hint="Pass an exported .fcpxmld, .fcpxml, folder of exports, or .fcpbundle library.",
            )
    return bundles, xmls


def _matches_project_filter(name: str, filters: list[str]) -> bool:
    low = name.lower()
    return any(f.lower() == low or f.lower() in low for f in filters)


def _decode_file_uri(uri: str) -> Path | None:
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    decoded = unicodedata.normalize("NFC", unquote(parsed.path))
    if not decoded:
        return None
    return Path(decoded)


def _is_inside_fcpbundle(path: Path) -> bool:
    return any(part.endswith(".fcpbundle") for part in path.parts)


def _extract_event_asset_dirs(
    root: ET.Element,
    sfx_asset_ids: set[str],
    sfx_dirs: Counter[str],
    media_dirs: Counter[str],
) -> None:
    for asset in root.findall("./resources/asset"):
        rep = asset.find("media-rep")
        if rep is None:
            continue
        media_path = _decode_file_uri(rep.attrib.get("src", ""))
        if media_path is None or _is_inside_fcpbundle(media_path):
            continue
        parent = media_path.parent
        if not parent.is_dir():
            continue
        parent_str = unicodedata.normalize("NFC", str(parent.resolve()))
        aid = asset.attrib.get("id", "")
        has_video = asset.attrib.get("hasVideo") == "1"
        has_audio = asset.attrib.get("hasAudio") == "1"
        dur = RationalTime.parse(asset.attrib.get("duration", "0s")).to_seconds()
        if aid in sfx_asset_ids or (has_audio and not has_video and 0 < dur <= 10.0):
            sfx_dirs[parent_str] += 1
        else:
            media_dirs[parent_str] += 1


def _extract_text_styles(doc: FCPDocument, clusters: list[dict[str, Any]]) -> None:
    effects = {e.attrib.get("id"): e.attrib.get("name", "") for e in doc.resources.findall("effect")}
    for c in collect_clips(doc.sequence):
        el = c.element
        if el.tag not in ("title", "caption") or el.attrib.get("enabled") == "0":
            continue
        styles_by_id = {d.attrib.get("id"): d.find("text-style") for d in el.findall("text-style-def")}
        raw_text = " ".join("".join(el.itertext()).split())
        if not raw_text:
            raw_text = c.name
        runs = el.findall("text/text-style")
        st = None
        for run in runs:
            cand = styles_by_id.get(run.attrib.get("ref"))
            if cand is not None:
                st = cand
                break
        if st is None and styles_by_id:
            st = next(iter(styles_by_id.values()), None)
        if st is None:
            continue

        font = st.attrib.get("font", "")
        font_face = st.attrib.get("fontFace", "Regular")
        try:
            font_size = round(float(st.attrib.get("fontSize", "60")))
        except ValueError:
            font_size = 60
        color = st.attrib.get("fontColor", "1 1 1 1")
        stroke_color = st.attrib.get("strokeColor")
        stroke_width = st.attrib.get("strokeWidth")
        shadow_color = st.attrib.get("shadowColor")
        alignment = st.attrib.get("alignment", "center")
        tr = el.find("adjust-transform")
        pos_pct = parse_pair(tr.attrib.get("position") if tr is not None else None, (0.0, 0.0))
        pos_px = [round(v) for v in pct_to_px(doc, pos_pct)]
        template = effects.get(el.attrib.get("ref", ""), "")

        entry = next(
            (
                e
                for e in clusters
                if e["font"] == font
                and e["font_face"] == font_face
                and e["color"] == color
                and (e["stroke_color"] or "") == (stroke_color or "")
                and e["template"] == template
                and abs(e["font_size"] - font_size) <= 6
                and abs(e["position"][1] - pos_px[1]) <= 45
            ),
            None,
        )
        if entry is None:
            entry = {
                "count": 0,
                "font": font,
                "font_face": font_face,
                "font_size": font_size,
                "color": color,
                "stroke_color": stroke_color,
                "stroke_width": stroke_width,
                "shadow_color": shadow_color,
                "alignment": alignment,
                "position": pos_px,
                "template": template,
                "upper_hits": 0,
                "samples": [],
            }
            clusters.append(entry)
        entry["count"] += 1
        letters = [ch for ch in raw_text if ch.isalpha()]
        if letters and all(ch.isupper() for ch in letters):
            entry["upper_hits"] += 1
        snippet = raw_text[:40]
        if snippet and snippet not in entry["samples"] and len(entry["samples"]) < 3:
            entry["samples"].append(snippet)


def _max_still_duration(doc: FCPDocument) -> float | None:
    length = RationalTime.parse(doc.sequence.attrib.get("duration", "0s")).to_seconds()
    items = _items(doc)
    texts = [i for i in items if i.kind == "text"]
    longest = 0.0
    for a, b, seen in _sections(items, length, doc):
        if not seen or not all(_is_still(doc, i) for i in seen):
            continue
        busy = [s for i in seen for s in _movement(i)] + [(t.at, t.at) for t in texts] + [(t.end, t.end) for t in texts]
        _, rest = _longest_rest(a, b, busy)
        longest = max(longest, rest)
    return round(longest, 2) if longest > 0 else None


def _range_for(values: list[float], *, is_db: bool = False) -> list[float]:
    if len(values) == 1:
        v = values[0]
        if is_db:
            return [round(v - 3.0, 1), round(v + 3.0, 1)]
        return [round(max(0.0, v * 0.7), 1), round(max(1.0, v * 1.3), 1)]
    low, high = min(values), max(values)
    if low == high:
        return [round(low - 2.0, 1), round(high + 2.0, 1)] if is_db else [round(max(0.0, low * 0.85), 1), round(high * 1.15, 1)]
    return [round(low, 1), round(high, 1)]


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "cue"


def analyze_inputs(
    paths: list[str | Path],
    *,
    projects: list[str] | None = None,
    measure_levels: bool = True,
) -> dict[str, Any]:
    """Analyze exported Final Cut Pro event/project XMLs or inspect ``.fcpbundle`` libraries."""
    bundles, xml_paths = _expand_inputs(paths)
    if bundles and not xml_paths:
        libs = [inspect_bundle(b) for b in bundles]
        return {
            "kind": "fcpbundle",
            "needs_xml_export": True,
            "how_to_export": (
                "Final Cut Pro libraries (.fcpbundle) store edits in a private database. "
                "In Final Cut Pro, select the event (or project) and choose File > Export XML, "
                "then run: fcp-cli profile analyze <exported.fcpxmld> --json"
            ),
            "libraries": libs,
        }

    base_prof = profiles.load_profile(profiles.BASE)
    analyzed_projects: list[dict[str, Any]] = []
    skipped_projects: list[dict[str, Any]] = []
    notes: list[str] = []

    text_clusters: list[dict[str, Any]] = []
    video_fx: Counter[str] = Counter()
    audio_fx: Counter[str] = Counter()
    transitions: Counter[str] = Counter()
    templates: Counter[str] = Counter()
    voice_fx: Counter[str] = Counter()

    music_dbs: list[float] = []
    voice_dbs: list[float] = []
    sfx_vols: dict[str, list[float]] = {}
    sfx_files: dict[str, str] = {}
    sfx_asset_ids_by_xml: dict[Path, set[str]] = {}
    sfx_dirs: Counter[str] = Counter()
    media_dirs: Counter[str] = Counter()

    music_under_vals: list[float] = []
    effects_under_vals: list[float] = []
    still_maxes: list[float] = []
    offline_levels_count = 0

    format_votes: Counter[str] = Counter()
    fps_votes: Counter[str] = Counter()
    audio_rate_votes: Counter[str] = Counter()
    audio_layout_votes: Counter[str] = Counter()

    for xml_path in xml_paths:
        raw_doc = FCPDocument.load(xml_path)
        all_projs = raw_doc.list_projects()
        proj_elements = raw_doc.iter_project_elements()
        sfx_ids: set[str] = set()
        sfx_asset_ids_by_xml[xml_path] = sfx_ids

        if not all_projs:
            notes.append(f"{xml_path.name} has no timeline projects (media-only event export).")
            _extract_event_asset_dirs(raw_doc.root, sfx_ids, sfx_dirs, media_dirs)
            continue

        for meta, (_ev_name, proj_el) in zip(all_projs, proj_elements):
            pname = meta["name"]
            if projects:
                if not _matches_project_filter(pname, projects):
                    skipped_projects.append({
                        "file": xml_path.name,
                        "name": pname,
                        "event": meta["event"],
                        "duration": meta["duration"],
                        "reason": "not_selected",
                    })
                    continue
            elif meta["clip_count"] == 0 or meta["duration"] < MIN_PROJECT_SECONDS:
                skipped_projects.append({
                    "file": xml_path.name,
                    "name": pname,
                    "event": meta["event"],
                    "duration": meta["duration"],
                    "reason": "empty_or_too_short",
                })
                continue

            doc = FCPDocument(raw_doc.root, path=raw_doc.path, is_bundle=raw_doc.is_bundle, selected_project=proj_el)
            doc._name_every_clip()
            with profiles.use(base_prof):
                checked = audit(doc)
            measured = dict(checked["measured"])
            max_still = _max_still_duration(doc)
            if max_still is not None:
                measured["max_still_seconds"] = max_still
                still_maxes.append(max_still)

            fmt_preset = _format_preset(meta["resolution"])
            fps_str = _format_fps(meta["fps"])
            seq = doc.sequence
            audio_rate = seq.attrib.get("audioRate", "48k")
            audio_layout = seq.attrib.get("audioLayout", "stereo")
            format_votes[fmt_preset] += 1
            fps_votes[fps_str] += 1
            audio_rate_votes[audio_rate] += 1
            audio_layout_votes[audio_layout] += 1

            _extract_text_styles(doc, text_clusters)

            # Clips, audio roles, effects, templates, transitions
            assets = {a.attrib.get("id"): a for a in doc.resources.findall("asset")}
            effects_map = {e.attrib.get("id"): e.attrib.get("name", "") for e in doc.resources.findall("effect")}
            clips = collect_clips(seq)
            misnamed = misnamed_sounds(doc, clips)
            animated_pics = 0
            total_pics = 0

            for tr_el in seq.iter("transition"):
                fv = tr_el.find("filter-video")
                tname = tr_el.attrib.get("name") or (fv.attrib.get("name", "") if fv is not None else "")
                if tname:
                    transitions[tname] += 1

            for c in clips:
                el = c.element
                if el.tag in ("gap", "transition") or el.attrib.get("enabled") == "0":
                    continue
                for fv in el.findall("filter-video"):
                    name = fv.attrib.get("name") or effects_map.get(fv.attrib.get("ref", ""), "")
                    if name:
                        video_fx[name] += 1
                for fa in el.findall("filter-audio"):
                    name = fa.attrib.get("name") or effects_map.get(fa.attrib.get("ref", ""), "")
                    if name:
                        audio_fx[name] += 1
                if el.tag in ("title", "generator"):
                    tname = effects_map.get(el.attrib.get("ref", ""), "")
                    if tname:
                        templates[tname] += 1

                asset = assets.get(el.attrib.get("ref", ""))
                has_video = asset is not None and asset.attrib.get("hasVideo") == "1"
                has_audio = asset is not None and asset.attrib.get("hasAudio") == "1"
                if has_video and el.tag != "audio" and el.attrib.get("srcEnable") != "audio":
                    total_pics += 1
                    if el.find(".//keyframe") is not None or el.find("adjust-crop/pan-rect") is not None:
                        animated_pics += 1

                if has_audio and not is_silent(el):
                    role = misnamed.get(id(el)) or written_role(el)
                    vol = volume_setting(el)
                    if role == "music":
                        music_dbs.append(vol)
                    elif role == "effects":
                        sfx_ids.add(el.attrib.get("ref", ""))
                        sname = asset.attrib.get("name") or c.name
                        sfx_vols.setdefault(sname, []).append(vol)
                        mpath = doc.get_asset_media_path(el.attrib.get("ref", ""))
                        if mpath:
                            sfx_files[sname] = Path(mpath).stem
                    elif role == "dialogue":
                        voice_dbs.append(vol)
                        for fa in el.findall("filter-audio"):
                            name = fa.attrib.get("name") or effects_map.get(fa.attrib.get("ref", ""), "")
                            if name:
                                voice_fx[name] += 1

            levels_info: dict[str, Any] | None = None
            if measure_levels:
                sounds = _sounds(doc)
                if sounds and all(s.path and Path(s.path).is_file() for s in sounds):
                    try:
                        with profiles.use(base_prof):
                            lvl = level_report(doc)
                        levels_info = lvl["measured"]
                        if "music_under_speech_db" in levels_info:
                            music_under_vals.append(float(levels_info["music_under_speech_db"]))
                        if "effects_under_speech_db" in levels_info:
                            effects_under_vals.append(float(levels_info["effects_under_speech_db"]))
                    except (ToolError, FcpCliError, OSError):
                        offline_levels_count += 1
                elif sounds:
                    offline_levels_count += 1

            analyzed_projects.append({
                "file": xml_path.name,
                "event": meta["event"],
                "name": pname,
                "format": fmt_preset,
                "resolution": meta["resolution"],
                "fps": fps_str,
                "measured": measured,
                "levels": levels_info,
                "animated_picture_share": round(animated_pics / total_pics, 2) if total_pics else 0.0,
            })

        _extract_event_asset_dirs(raw_doc.root, sfx_ids, sfx_dirs, media_dirs)

    if offline_levels_count:
        notes.append(
            f"Source audio files were offline for {offline_levels_count} project(s); "
            "loudness margins (music_under_speech_db) could not be measured."
        )
    if len(analyzed_projects) == 1:
        notes.append("Only 1 project analyzed; suggested target ranges are widened by ±30% as starting estimates.")
    elif len(analyzed_projects) >= 3:
        notes.append(
            f"Analyzed {len(analyzed_projects)} projects; confirm with the user that none are rough drafts before finalizing."
        )
    if skipped_projects:
        notes.append(
            f"Skipped {len(skipped_projects)} project(s) ({', '.join(p['name'] for p in skipped_projects[:5])}). "
            "Pass --project NAME to include or narrow specific timelines."
        )

    # Sort and finalize text styles
    ranked_styles = sorted(text_clusters, key=lambda s: (-s["count"], s["font"], -s["font_size"]))[:MAX_TEXT_STYLES]
    text_styles_list: list[dict[str, Any]] = []
    suggested_text_styles: dict[str, dict[str, Any]] = {}
    for idx, st in enumerate(ranked_styles, 1):
        uppercase = st["upper_hits"] >= max(1, st["count"] * 0.7)
        clean: dict[str, Any] = {
            "count": st["count"],
            "font": st["font"],
            "font_face": st["font_face"],
            "font_size": st["font_size"],
            "color": st["color"],
            "position": st["position"],
            "alignment": st["alignment"],
            "uppercase": uppercase,
            "samples": st["samples"],
        }
        if st["stroke_color"]:
            clean["stroke_color"] = st["stroke_color"]
        if st["stroke_width"]:
            clean["stroke_width"] = st["stroke_width"]
        if st["shadow_color"]:
            clean["shadow_color"] = st["shadow_color"]
        if st["template"]:
            clean["template"] = st["template"]
        text_styles_list.append(clean)
        if idx <= 5:
            draft: dict[str, Any] = {
                "about": f"observed style ({st['count']}x)",
                "font": st["font"] or "Helvetica Neue",
                "font_face": st["font_face"] or "Regular",
                "font_size": st["font_size"],
                "color": st["color"],
                "position": st["position"],
            }
            if st["stroke_color"]:
                draft["stroke_color"] = st["stroke_color"]
            if st["stroke_width"]:
                draft["stroke_width"] = st["stroke_width"]
            if st["shadow_color"]:
                draft["shadow_color"] = st["shadow_color"]
            if uppercase:
                draft["uppercase"] = True
            suggested_text_styles[f"style-{idx}"] = draft

    # SFX summary
    ranked_sfx = sorted(sfx_vols.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:MAX_ITEMS]
    sfx_list = [
        {"name": name, "count": len(vols), "median_db": round(median(vols), 1), "file": sfx_files.get(name, name)}
        for name, vols in ranked_sfx
    ]
    suggested_sfx = {
        _slug(item["name"]): {"files": [item["file"]], "search": _slug(item["name"]).replace("-", " "), "volume_db": item["median_db"]}
        for item in sfx_list[:8]
    }

    # Aggregate targets across analyzed projects (every key strictly in audit_ops.MEASURES)
    suggested_targets: dict[str, Any] = {}
    for key in ("visual_changes_per_min", "opening_visual_changes_per_min", "voice_cuts_per_min", "titles_per_min", "sfx_per_min"):
        vals = [float(p["measured"][key]) for p in analyzed_projects if key in p["measured"]]
        if vals and any(v > 0 for v in vals):
            suggested_targets[key] = _range_for(vals)
    if still_maxes:
        suggested_targets["max_still_seconds"] = round(max(still_maxes), 1)
    if music_dbs:
        suggested_targets["music_db"] = _range_for(music_dbs, is_db=True)
    if music_under_vals:
        suggested_targets["music_under_speech_db"] = _range_for(music_under_vals, is_db=True)
    if effects_under_vals:
        suggested_targets["effects_under_speech_db"] = _range_for(effects_under_vals, is_db=True)

    suggested_defaults: dict[str, Any] = {}
    if music_dbs:
        suggested_defaults["audio.music_add"] = {"volume_db": round(median(music_dbs), 1)}
    if voice_dbs or voice_fx:
        vdef: dict[str, Any] = {}
        if voice_dbs and abs(median(voice_dbs)) >= 0.5:
            vdef["db"] = round(median(voice_dbs), 1)
        if vdef:
            suggested_defaults["audio.voice"] = vdef

    suggested_project: dict[str, str] = {}
    if format_votes:
        suggested_project["format"] = format_votes.most_common(1)[0][0]
    if fps_votes:
        suggested_project["fps"] = fps_votes.most_common(1)[0][0]
    if audio_rate_votes:
        suggested_project["audio_rate"] = audio_rate_votes.most_common(1)[0][0]
    if audio_layout_votes:
        suggested_project["audio_layout"] = audio_layout_votes.most_common(1)[0][0]

    suggested_assets: dict[str, list[str]] = {}
    if sfx_dirs:
        suggested_assets["sfx_dirs"] = [d for d, _ in sfx_dirs.most_common(8)]
    if media_dirs:
        suggested_assets["media_dirs"] = [d for d, _ in media_dirs.most_common(8)]

    out: dict[str, Any] = {
        "kind": "xml",
        "analyzed_count": len(analyzed_projects),
        "projects": analyzed_projects,
        "skipped_projects": skipped_projects,
        "text_styles": text_styles_list,
        "effects": {
            "video": [{"name": k, "count": v} for k, v in video_fx.most_common(MAX_ITEMS)],
            "audio": [{"name": k, "count": v} for k, v in audio_fx.most_common(MAX_ITEMS)],
            "transitions": [{"name": k, "count": v} for k, v in transitions.most_common(MAX_ITEMS)],
            "templates": [{"name": k, "count": v} for k, v in templates.most_common(MAX_ITEMS)],
        },
        "sfx": sfx_list,
        "suggested": {
            "project": suggested_project,
            "targets": suggested_targets,
            "defaults": suggested_defaults,
            "text_styles": suggested_text_styles,
            "sfx": suggested_sfx,
            "assets": suggested_assets,
        },
        "notes": notes,
    }
    if bundles:
        out["bundles"] = [inspect_bundle(b) for b in bundles]
    return out


def describe_analysis(res: dict[str, Any]) -> str:
    """Short human-readable summary of ``analyze_inputs``."""
    if res.get("kind") == "fcpbundle":
        lines = ["Final Cut Pro library inspection (read-only):"]
        for lib in res.get("libraries", []):
            lines.append(f"  {lib['name']}:")
            for ev in lib.get("events", []):
                projs = ", ".join(ev["projects"]) or "(no projects)"
                lines.append(f"    - {ev['name']}: {projs}")
        lines.append("")
        lines.append(res["how_to_export"])
        return "\n".join(lines)

    lines = [f"Analyzed {res['analyzed_count']} project(s):"]
    for p in res.get("projects", []):
        m = p["measured"]
        lines.append(
            f"  - {p['name']} ({p['format']} @ {p['fps']}fps, {m.get('duration', 0)}s): "
            f"cuts/min={m.get('visual_changes_per_min', 0)}, titles/min={m.get('titles_per_min', 0)}, sfx/min={m.get('sfx_per_min', 0)}"
        )
    if res.get("text_styles"):
        top = res["text_styles"][0]
        lines.append(f"Top font: {top['font']} {top['font_size']}px ({top['count']}x)")
    assets = res.get("suggested", {}).get("assets", {})
    if assets.get("sfx_dirs"):
        lines.append(f"Candidate sfx_dirs: {', '.join(assets['sfx_dirs'])}")
    if assets.get("media_dirs"):
        lines.append(f"Candidate media_dirs: {', '.join(assets['media_dirs'])}")
    for note in res.get("notes", []):
        lines.append(f"Note: {note}")
    return "\n".join(lines)
