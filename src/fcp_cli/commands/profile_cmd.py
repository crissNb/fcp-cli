"""Profiles: list, show, choose, analyze."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from fcp_cli import profiles
from fcp_cli.commands import Tree, emit
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError
from fcp_cli.ops.profile_analyze_ops import analyze_inputs, describe_analysis
from fcp_cli.ops.registry import bind, find_op


def register(tree: Tree) -> None:
    p = tree.add("profile", "list", help="List profiles and show which one is active")
    p.add_argument("xml", nargs="?", help="project file, to see the profile stored in it")
    p.set_defaults(func=_list)
    p = tree.add("profile", "show", help="Show what a profile changes")
    p.add_argument("name", nargs="?", help="profile name; the active one when omitted")
    p.add_argument("--section", choices=[s for s, t in profiles.SECTIONS.items() if t is not str], help="one section in full")
    p.set_defaults(func=_show)
    p = tree.add("profile", "use", help="Choose the default profile for a project file, this folder, or everywhere")
    p.add_argument("name", help="profile name, or none to clear")
    p.add_argument("xml", nargs="?", help="store the choice in this project file")
    p.add_argument("--global", dest="everywhere", action="store_true", help="store the choice for your user account")
    p.set_defaults(func=_use)
    p = tree.add("profile", "analyze", help="Inspect exported Final Cut Pro events or projects to draft a profile")
    p.add_argument("inputs", nargs="+", help="exported .fcpxmld, .fcpxml, folder of exports, or .fcpbundle library")
    p.add_argument("--project", action="append", default=None, help="limit analysis to named project(s) inside an event export")
    p.add_argument("--no-levels", action="store_true", help="skip ffmpeg audio loudness measurements")
    p.set_defaults(func=_analyze)


def check_defaults(prof: profiles.Profile) -> None:
    """Refuse a profile whose defaults name operations or parameters that do not exist."""
    for op_name, values in prof.section("defaults").items():
        op = find_op(op_name)
        required = {a.name for a in op.args if a.required}
        try:
            with profiles.use(profiles.Profile("empty", {})):
                bind(op, values)
        except FcpCliError as exc:
            if exc.code == "missing_param" and not required & set(values):
                continue
            raise FcpCliError(f"Profile {prof.name!r}: {exc}", code="invalid_profile", hint=exc.hint) from exc


def _list(args: argparse.Namespace) -> int:
    stored = FCPDocument.load(args.xml).get_setting("profile") if args.xml else None
    name, source = profiles.choose(args.profile, stored)
    items = profiles.list_profiles()
    text = "\n".join(f"{'*' if p['name'] == name else ' '} {p['name']}: {p['description']}" for p in items)
    emit({"active": name, "chosen_by": source, "profiles": items}, as_json=args.json, text=text)
    return 0


def _show(args: argparse.Namespace) -> int:
    name = args.name or profiles.choose(args.profile)[0] or profiles.BASE
    prof = profiles.load_profile(name)
    check_defaults(prof)
    if args.section:
        emit(prof.data.get(args.section) or {}, as_json=args.json)
        return 0
    d = prof.data
    out: dict[str, Any] = {
        "name": prof.name,
        "description": d.get("description", ""),
        "when_to_use": d.get("when_to_use", ""),
        "builds_on": prof.lineage[1:],
        "file": str(prof.path),
        "project": prof.section("project"),
        "brief": d.get("brief", []),
        "targets": prof.section("targets"),
        "defaults": prof.section("defaults"),
        "story": prof.section("story"),
        "text_styles": {k: v.get("about", "") for k, v in prof.section("text_styles").items()},
        "caption_styles": sorted(prof.section("caption_styles")),
        "looks": {k: v.get("about", "") for k, v in prof.section("looks").items()},
        "sfx": sorted(prof.section("sfx")),
        "assets": prof.section("assets"),
        "more": f"fcp-cli profile show {prof.name} --section text_styles",
    }
    emit(out, as_json=args.json)
    return 0


def _use(args: argparse.Namespace) -> int:
    clear = args.name.lower() == "none"
    if not clear:
        check_defaults(profiles.load_profile(args.name))
    if args.xml:
        doc = FCPDocument.load(args.xml)
        doc.set_setting("profile", None if clear else args.name)
        doc.save(validate=not args.no_validate)
        where = str(args.xml)
    else:
        folder = profiles.USER_DIR if args.everywhere else Path.cwd() / ".fcp-cli"
        where = str(profiles.write_choice(None if clear else args.name, folder))
    emit({"profile": None if clear else args.name, "stored_in": where}, as_json=args.json)
    return 0


def _analyze(args: argparse.Namespace) -> int:
    res = analyze_inputs(args.inputs, projects=args.project, measure_levels=not args.no_levels)
    emit(res, as_json=args.json, text=describe_analysis(res))
    return 0
