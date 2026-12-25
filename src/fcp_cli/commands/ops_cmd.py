"""Editing commands, generated from the operation registry."""

from __future__ import annotations

import argparse
from typing import Any

from fcp_cli import profiles
from fcp_cli.commands import Tree, emit, open_project, save
from fcp_cli.ops.effects_ops import list_clip_effects
from fcp_cli.ops.marker_ops import list_markers
from fcp_cli.ops.registry import OPS, TYPE_ABOUT, Arg, Op, call_op, cli_example

_MANY = ("files", "times")


def _add_argument(parser: argparse.ArgumentParser, arg: Arg) -> None:
    about = arg.about
    if arg.type in TYPE_ABOUT and arg.type != arg.name:
        about += f" ({TYPE_ABOUT[arg.type].split(';')[0]})"
    if arg.choices:
        about += f" [{', '.join(arg.choices)}]"
    if arg.default is not None and not isinstance(arg.default, bool):
        about += f" (default: {arg.default})"
    kw: dict[str, Any] = {"dest": f"p_{arg.name}", "default": argparse.SUPPRESS, "help": about.replace("%", "%%")}
    if arg.positional:
        nargs = "+" if arg.type in _MANY else None if arg.required else "?"
        parser.add_argument(metavar=arg.name, nargs=nargs, **kw)
        return
    if arg.type == "bool":
        parser.add_argument(arg.flag, action="store_true", **kw)
        off = f"--{arg.negative or 'no-' + arg.name.replace('_', '-')}"
        parser.add_argument(off, dest=kw["dest"], default=argparse.SUPPRESS, action="store_false", help=argparse.SUPPRESS)
        return
    action = "append" if arg.type == "map" else "store"
    parser.add_argument(arg.flag, metavar=arg.type, action=action, **kw)
    for alias in arg.aliases:
        parser.add_argument("--" + alias.replace("_", "-"), action=action, **{**kw, "help": argparse.SUPPRESS})


def params_from_args(op: Op, args: argparse.Namespace) -> dict[str, Any]:
    """Only what was typed, so profile and built-in defaults still apply to the rest."""
    given = vars(args)
    return {a.name: given[f"p_{a.name}"] for a in op.args if f"p_{a.name}" in given}


def run_op(args: argparse.Namespace) -> int:
    op: Op = args.op
    doc, prof = open_project(args)
    with profiles.use(prof):
        res = call_op(doc, op.name, params_from_args(op, args))
        payload = dict(res.value)
        if prof is not None:
            payload["profile"] = {"name": prof.name, "filled_in": res.from_profile}
        return save(doc, args, payload)


def register(tree: Tree) -> None:
    for op in OPS.values():
        p = tree.add(*op.cli, help=op.about, epilog=f"Example: {cli_example(op)}".replace("%", "%%"))
        p.add_argument("xml", help="project file")
        for arg in op.args:
            _add_argument(p, arg)
        p.set_defaults(func=run_op, op=op)

    p = tree.add("fx", "list", help="List the effects on a clip")
    p.add_argument("xml", help="project file")
    p.add_argument("target", help="clip")
    p.set_defaults(func=_fx_list)
    p = tree.add("marker", "list", help="List markers and chapters")
    p.add_argument("xml", help="project file")
    p.set_defaults(func=_marker_list)


def _fx_list(args: argparse.Namespace) -> int:
    doc, _ = open_project(args)
    emit(list_clip_effects(doc, args.target), as_json=args.json)
    return 0


def _marker_list(args: argparse.Namespace) -> int:
    doc, _ = open_project(args)
    emit(list_markers(doc), as_json=args.json)
    return 0
