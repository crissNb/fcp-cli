"""Command-line entry point."""

from __future__ import annotations

import argparse
import re
import sys
from typing import Sequence

from fcp_cli import __version__
from fcp_cli.commands import Parser, Tree, fail, fcp_cmd, media_cmd, ops_cmd, plan_cmd, profile_cmd, project_cmd, setup_cmd, story_cmd
from fcp_cli.core.errors import FcpCliError, suggest

_SWITCHES = ("--json", "--dry-run", "--no-validate")


def build_parser() -> Parser:
    parser = Parser(
        prog="fcp-cli",
        description="Edit Final Cut Pro projects from the command line. Agents: start with fcp-cli schema --json.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--json", action="store_true", help="print JSON; errors go to stderr as JSON")
    parser.add_argument("--dry-run", action="store_true", help="check and show the result without writing the project")
    parser.add_argument("--no-validate", action="store_true", help="skip the check against Apple's file definition when saving")
    parser.add_argument("--profile", default=None, metavar="NAME", help="use this profile for one command; none for no profile")
    tree = Tree(parser)
    for module in (setup_cmd, project_cmd, profile_cmd, plan_cmd, story_cmd, ops_cmd, media_cmd, fcp_cmd):
        module.register(tree)
    return parser


def normalize_argv(argv: Sequence[str]) -> list[str]:
    """Let global flags appear anywhere, and values start with a minus sign.

    argparse reads ``--position -480,0`` as two flags, so it becomes
    ``--position=-480,0``.
    """
    front: list[str] = []
    rest: list[str] = []
    it = iter(argv)
    for tok in it:
        if tok in _SWITCHES or tok.startswith("--profile="):
            front.append(tok)
        elif tok == "--profile":
            value = next(it, None)
            if value is None:
                raise FcpCliError("--profile needs a name", code="usage", hint="See: fcp-cli profile list")
            front.append(f"--profile={value}")
        elif rest and re.match(r"-\.?\d", tok) and re.fullmatch(r"--[a-z][a-z0-9-]*", rest[-1]):
            rest[-1] = f"{rest[-1]}={tok}"
        else:
            rest.append(tok)
    return front + rest


def _usage_hint(parser: argparse.ArgumentParser, argv: list[str], exc: FcpCliError) -> str:
    """Name the closest command or flag to the one that was mistyped."""
    words = iter(argv)
    for word in words:
        subs = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        if subs is None:
            break
        if word.startswith("-"):
            continue
        if word not in subs.choices:
            near = suggest(word, subs.choices)
            return (f"Did you mean {near[0]}? " if near else "") + f"Commands: {', '.join(subs.choices)}"
        parser = subs.choices[word]
    flags = [o for a in parser._actions for o in a.option_strings if o.startswith("--")]
    wrong = next((w.split("=")[0] for w in argv if w.startswith("--") and w.split("=")[0] not in flags and w.split("=")[0] not in _SWITCHES), None)
    near = suggest(wrong, flags) if wrong and wrong != "--profile" else []
    usage = " ".join(parser.format_usage().split())
    return (f"Did you mean {near[0]}? " if near else "") + (exc.hint if exc.hint and not near and len(exc.hint) < len(usage) else usage)


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(argv) if argv is not None else sys.argv[1:]
    as_json = "--json" in raw
    parser = build_parser()
    try:
        words = normalize_argv(raw)
        try:
            args = parser.parse_args(words)
        except FcpCliError as exc:
            if exc.code == "usage":
                exc.hint = _usage_hint(parser, words, exc)
            raise
        func = getattr(args, "func", None)
        if func is None:
            parser.print_help()
            return 0
        return int(func(args) or 0)
    except BrokenPipeError:
        return 0
    except Exception as exc:
        return fail(exc, as_json=as_json)


if __name__ == "__main__":
    sys.exit(main())
