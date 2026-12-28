"""Shared pieces of the command line: the parser tree, output, and saving."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, NoReturn

from fcp_cli import profiles
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, describe_error


class Parser(argparse.ArgumentParser):
    """Raises structured errors instead of printing usage and exiting."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        # Abbreviated flags would silently change meaning when a new flag is added.
        kw.setdefault("allow_abbrev", False)
        super().__init__(*args, **kw)

    def error(self, message: str) -> NoReturn:
        raise FcpCliError(message, code="usage", hint=" ".join(self.format_usage().split()))


GROUP_HELP = {
    "setup": "Check dependencies, download a speech model, and install agent skills",
    "update": "Pull the latest fcp-cli and refresh installed agent skills",
    "project": "Create, inspect, check, compare, undo, and redo project files",
    "timeline": "Same as project info and project validate",
    "profile": "Choose an editing style that fills in defaults, looks, and sounds",
    "schema": "Describe every operation, for agents",
    "story": "Build a whole edit from a storyboard",
    "clip": "Add, connect, cut, trim, move, and remove clips",
    "speed": "Speed changes, ramps, freezes, and reverse",
    "motion": "Position, zoom, shake, slides, and split screens",
    "title": "Text, chapter cards, counters, and captions",
    "look": "Named looks and blurred backgrounds",
    "callout": "Arrows, rings, and boxes that point at things",
    "gag": "Comedy: memes, freezes, rewinds, replays, smash zooms",
    "montage": "Music-driven edits",
    "viral": "One-call combinations of zoom, text, and sound",
    "fx": "Video and audio effects",
    "fx video": "Video effects",
    "fx audio": "Audio effects and presets",
    "transition": "Transitions on the main storyline",
    "generator": "Solid colors, flashes, and Final Cut Pro generators",
    "audio": "Levels, ducking, music, voice, and silence",
    "sfx": "Find and place sound effects",
    "marker": "Markers, chapters, keywords, and notes",
    "media": "Inspect media: length, silence, loudness, beats, and speech",
    "catalog": "Find installed effects, titles, transitions, and sounds",
    "recipe": "Reusable plans with variables",
    "fcp": "Read libraries and send projects to Final Cut Pro",
}


class Tree:
    """Builds nested commands from paths such as ``("fx", "video", "add")``."""

    def __init__(self, root: Parser) -> None:
        self._groups: dict[tuple[str, ...], Any] = {(): root.add_subparsers(dest="command", metavar="<command>", parser_class=Parser)}

    def add(self, *path: str, help: str, **kw: Any) -> Parser:
        parent = path[:-1]
        if parent not in self._groups:
            node = self.add(*parent, help=GROUP_HELP[" ".join(parent)])
            self._groups[parent] = node.add_subparsers(dest="_".join(("sub", *parent)), metavar="<command>", required=True, parser_class=Parser)
        return self._groups[parent].add_parser(path[-1], help=help, description=help, **kw)


# ----------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------
def emit(data: Any, *, as_json: bool = False, text: str | None = None) -> None:
    if as_json:
        print(json.dumps(data, indent=2, default=str, ensure_ascii=False))
    elif text is not None:
        print(text)
    elif isinstance(data, dict):
        for k, v in data.items():
            print(f"{k}: {json.dumps(v, default=str, ensure_ascii=False) if isinstance(v, (dict, list)) else v}")
    else:
        print(data)


def cut(items: list[Any], limit: int, skip: int = 0) -> tuple[list[Any], dict[str, Any] | None]:
    """One page of a list, and a note on how to get the rest when there is more."""
    page = items[skip : skip + limit] if limit > 0 else items[skip:]
    if skip + len(page) >= len(items):
        return page, None
    return page, {"shown": len(page), "total": len(items), "next": f"--skip {skip + len(page)}"}


def pick_fields(items: list[dict[str, Any]], fields: str | None) -> list[dict[str, Any]]:
    if not fields:
        return items
    names = [f.strip() for f in fields.split(",") if f.strip()]
    known = {k for i in items for k in i}
    wrong = [n for n in names if items and n not in known]
    if wrong:
        raise FcpCliError(f"Unknown field {wrong[0]!r}", code="unknown_field", hint=f"Fields: {', '.join(sorted(known))}")
    return [{n: i[n] for n in names if n in i} for i in items]


def fail(exc: BaseException, as_json: bool = False) -> int:
    payload, code = describe_error(exc)
    if as_json:
        print(json.dumps({"error": payload}, indent=2, ensure_ascii=False, default=str), file=sys.stderr)
    else:
        print(f"error: {payload['message']}", file=sys.stderr)
        if payload.get("hint"):
            print(f"hint: {payload['hint']}", file=sys.stderr)
    return code


# ----------------------------------------------------------------------
# Projects and profiles
# ----------------------------------------------------------------------
def choose_profile(args: argparse.Namespace, stored: str | None = None) -> profiles.Profile | None:
    name, source = profiles.choose(args.profile, stored)
    if not name:
        return None
    try:
        return profiles.load_profile(name)
    except FcpCliError as exc:
        if exc.code != "unknown_profile" or source == "--profile":
            raise
        raise FcpCliError(
            f"{exc} (chosen by: {source})",
            code=exc.code,
            hint=f"Add {name}.json to {profiles.USER_DIR / 'profiles'}, or go on without it: --profile none. {exc.hint}",
        ) from exc


def open_project(args: argparse.Namespace) -> tuple[FCPDocument, profiles.Profile | None]:
    doc = FCPDocument.load(args.xml, project=getattr(args, "project", None))
    return doc, choose_profile(args, doc.get_setting("profile"))


def save(doc: FCPDocument, args: argparse.Namespace, payload: dict[str, Any], *, text: str | None = None) -> int:
    """Write the project (unless ``--dry-run``) and print the result."""
    if args.dry_run:
        payload = {"dry_run": True, **payload}
    else:
        val = doc.save(validate=not args.no_validate)
        if val is not None and val.warnings:
            payload["warnings"] = [w.message for w in val.warnings[:5]]
            if len(val.warnings) > 5:
                payload["more_warnings"] = len(val.warnings) - 5
    emit(payload, as_json=args.json, text=text)
    return 0
