"""Plans, recipes, and the operation schema."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from fcp_cli import profiles
from fcp_cli.commands import Tree, choose_profile, emit, open_project, save
from fcp_cli.core.errors import EXIT_CODE_DOCS, FcpCliError
from fcp_cli.ops.batch_ops import primary_id, apply_batch, list_recipes, run_recipe
from fcp_cli.ops.registry import TYPE_ABOUT, describe_op, list_ops


def register(tree: Tree) -> None:
    p = tree.add("schema", help="Describe operations: all of them, one group, or full details of some")
    p.add_argument("names", nargs="*", metavar="op-or-group", help="such as sfx.add, clip.overlay, or gag")
    p.set_defaults(func=_schema)
    p = tree.add("apply", help="Run a plan of many operations; all succeed or nothing changes")
    p.add_argument("xml", help="project file")
    p.add_argument("plan", help="JSON file with a list of steps, or - to read it from stdin")
    p.add_argument("--full", action="store_true", help="print every step's complete result")
    p.set_defaults(func=_apply)
    p = tree.add("recipe", "list", help="List recipes and their variables")
    p.set_defaults(func=_recipe_list)
    p = tree.add("recipe", "run", help="Run a recipe")
    p.add_argument("xml", help="project file")
    p.add_argument("recipe", help="recipe name or path")
    p.add_argument("--var", action="append", default=[], metavar="KEY=VALUE", help="value for a variable, repeatable")
    p.add_argument("--full", action="store_true", help="print every step's complete result")
    p.set_defaults(func=_recipe_run)


def _schema(args: argparse.Namespace) -> int:
    with profiles.use(choose_profile(args)):
        if args.names:
            ops = [n for name in args.names for n in ([name] if "." in name else [o["op"] for o in list_ops(name)])]
            emit({"ops": [describe_op(n) for n in ops]}, as_json=True)
            return 0
    groups: dict[str, dict[str, str]] = {}
    for o in list_ops():
        groups.setdefault(o["op"].split(".")[0], {})[o["op"]] = o["about"]
    text = "\n".join(f"{name}: {about}" for ops in groups.values() for name, about in ops.items())
    out = {
        "how_to_call": {
            "one": "fcp-cli <group> <command> <project> ... --json; clip.overlay is written: clip overlay",
            "many": "fcp-cli apply <project> plan.json --json",
            "details": "fcp-cli schema <op> [<op> ...]",
        },
        "groups": groups,
        "targets": TYPE_ABOUT["target"],
        "times": TYPE_ABOUT["timeline_time"],
        "positions": TYPE_ABOUT["point"],
        "exit_codes": EXIT_CODE_DOCS,
    }
    emit(out, as_json=args.json, text=text)
    return 0


def _brief(results: list[dict[str, Any]], full: bool) -> list[dict[str, Any]]:
    if full:
        return results
    return [{k: v for k, v in {"step": r["step"], "op": r["op"], "as": r.get("as"), "id": primary_id(r["result"])}.items() if v is not None} for r in results]


def _apply(args: argparse.Namespace) -> int:
    doc, prof = open_project(args)
    if args.plan == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.plan).expanduser().read_text(encoding="utf-8")
    data = json.loads(raw)
    with profiles.use(prof):
        results = apply_batch(doc, (data.get("operations") or data.get("steps")) if isinstance(data, dict) else data)
        return save(doc, args, {"count": len(results), "steps": _brief(results, args.full), "profile": prof.name if prof else None})


def _recipe_list(args: argparse.Namespace) -> int:
    items = list_recipes()
    emit({"recipes": items}, as_json=args.json, text="\n".join(f"{r['name']} ({', '.join(r['variables'])}): {r['description']}" for r in items) or "No recipes found.")
    return 0


def _recipe_run(args: argparse.Namespace) -> int:
    wrong = [v for v in args.var if "=" not in v]
    if wrong:
        raise FcpCliError(f"--var needs KEY=VALUE, got {wrong[0]!r}")
    doc, prof = open_project(args)
    with profiles.use(prof):
        res = run_recipe(doc, args.recipe, variables=dict(v.split("=", 1) for v in args.var))
        return save(doc, args, {"recipe": res["recipe"], "count": res["steps_executed"], "steps": _brief(res["results"], args.full)})
