"""Project files: create, inspect, check, compare, undo."""

from __future__ import annotations

import argparse
from typing import Any

from fcp_cli.commands import Tree, choose_profile, cut, emit, open_project, pick_fields
from fcp_cli.commands.profile_cmd import check_defaults
from fcp_cli.core.errors import EXIT_VALIDATION, FcpCliError
from fcp_cli.ops.compare_ops import describe
from fcp_cli.ops.project_ops import create_project, diff_projects, outline, redo_project, undo_project, validate_project

# Values used when neither the command nor the profile gives one.
NEW_PROJECT = {"format": "1080p", "fps": "30", "audio_rate": "48k", "audio_layout": "stereo"}


def register(tree: Tree) -> None:
    p = tree.add("project", "create", help="Create an empty project file")
    p.add_argument("xml", help="new .fcpxml or .fcpxmld path")
    p.add_argument("--name", default="Untitled Project", help="project name")
    p.add_argument("--event", default="fcp-cli", help="event name")
    p.add_argument("--format", help="1080p, 4k, 720p, shorts, square, ultrawide, or WxH (default: profile, then 1080p)")
    p.add_argument("--fps", help="23.976, 24, 25, 29.97, 30, 50, 59.94, or 60 (default: profile, then 30)")
    p.add_argument("--audio-rate", help="44.1k, 48k, or 96k")
    p.add_argument("--audio-layout", choices=["mono", "stereo", "surround"])
    p.add_argument("--fcpxml-version", default="1.14", help="FCPXML version")
    p.add_argument("--library", default=None, help="target .fcpbundle path, stored as metadata")
    p.set_defaults(func=_create)

    for group, name in (("project", "info"), ("timeline", "inspect")):
        p = tree.add(group, name, help="Show the timeline in order, one short entry per clip")
        p.add_argument("xml", help="project file")
        p.add_argument("--project", default=None, help="project name inside a multi-project event export")
        p.add_argument("--from", dest="begin", type=float, default=None, help="only clips after this second")
        p.add_argument("--to", dest="end", type=float, default=None, help="only clips before this second")
        p.add_argument("--lane", type=int, default=None, help="only this layer; 0 is the main storyline")
        p.add_argument("--fields", default=None, help="comma-separated fields to keep")
        p.add_argument("--limit", type=int, default=60, help="how many clips to show (default: 60; 0 for all)")
        p.add_argument("--skip", type=int, default=0, help="how many clips to skip")
        p.add_argument("--full", action="store_true", help="every detail of every clip")
        p.set_defaults(func=_info)
    for group in ("project", "timeline"):
        p = tree.add(group, "validate", help="Check against Apple's file definition and look for broken edits")
        p.add_argument("xml", help="project file")
        p.add_argument("--skip-media-check", action="store_true", help="do not check that media files exist")
        p.set_defaults(func=_validate)

    p = tree.add("project", "diff", help="Show what changed between two versions of an edit, such as after editing it in Final Cut Pro")
    p.add_argument("xml_a")
    p.add_argument("xml_b")
    p.set_defaults(func=_diff)
    p = tree.add("project", "undo", help="Go back to the version before the last change")
    p.add_argument("xml", help="project file")
    p.set_defaults(func=lambda a: _print(undo_project(a.xml), a))
    p = tree.add("project", "redo", help="Undo the last undo")
    p.add_argument("xml", help="project file")
    p.set_defaults(func=lambda a: _print(redo_project(a.xml), a))


def _print(data: Any, args: argparse.Namespace) -> int:
    emit(data, as_json=args.json)
    return 0


def _create(args: argparse.Namespace) -> int:
    prof = choose_profile(args)
    settings = dict(NEW_PROJECT)
    if prof is not None:
        check_defaults(prof)
        wrong = set(prof.section("project")) - set(NEW_PROJECT)
        if wrong:
            raise FcpCliError(f"Profile {prof.name!r}: unknown project setting {sorted(wrong)[0]!r}", code="invalid_profile", hint=f"Allowed: {', '.join(NEW_PROJECT)}")
        settings.update(prof.section("project"))
    settings.update({k: getattr(args, k) for k in NEW_PROJECT if getattr(args, k) is not None})
    res = create_project(
        args.xml,
        project_name=args.name,
        event_name=args.event,
        format_preset=settings["format"],
        fps=settings["fps"],
        audio_rate=settings["audio_rate"],
        audio_layout=settings["audio_layout"],
        fcpxml_version=args.fcpxml_version,
        library_location=args.library,
        profile=prof.name if prof else None,
        validate=not args.no_validate,
    )
    emit(
        {k: res[k] for k in ("path", "project", "event", "resolution", "fps", "profile")},
        as_json=args.json,
        text=f"Created {args.xml} ({res['resolution']} @ {res['fps']}fps, profile={res['profile']})",
    )
    return 0


def _info(args: argparse.Namespace) -> int:
    doc, _ = open_project(args)
    if args.full:
        emit(doc.summary(), as_json=args.json)
        return 0
    info = outline(doc, begin=args.begin, end=args.end, lane=args.lane)
    page, more = cut(info["clips"], args.limit, args.skip)
    info["clips"] = pick_fields(page, args.fields)
    if more:
        info["truncated"] = more
    lines = [f"{info['project']}: {info['resolution']} @ {info['fps']}fps, {info['duration']}s, profile={info['profile']}"]
    lines += ["  " + "  ".join(f"{k}={v}" for k, v in c.items()) for c in info["clips"]]
    if more:
        lines.append(f"  ({more['shown']} of {more['total']}; continue with {more['next']})")
    emit(info, as_json=args.json, text="\n".join(lines))
    return 0


def _validate(args: argparse.Namespace) -> int:
    res = validate_project(args.xml, check_media_exists=not args.skip_media_check)
    emit(res, as_json=args.json, text=f"valid={res['valid']} errors={res['error_count']} warnings={res['warning_count']} dtd={res['dtd_path']}")
    return 0 if res["valid"] else EXIT_VALIDATION


def _diff(args: argparse.Namespace) -> int:
    res = diff_projects(args.xml_a, args.xml_b)
    emit(res, as_json=args.json, text=describe(res))
    return 0
