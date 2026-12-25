"""Transactional batch plan & extensible recipe engine."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, NotFoundError, describe_error, suggest
from fcp_cli.core.selectors import resolve_one
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.registry import bind, call_op, find_op

RECIPE_SEARCH_DIRS = (
    Path.cwd() / ".fcp-cli" / "recipes",
    Path.home() / ".config" / "fcp-cli" / "recipes",
    Path(__file__).resolve().parents[1] / "data" / "recipes",
)

_VAR_RE = re.compile(r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_REF_RE = re.compile(r"\$([a-zA-Z_][a-zA-Z0-9_-]*?)(?:\.(start|end)([+-]\d+(?:\.\d+)?)?)?")
# Stands in for a reference while a plan is checked: valid as a selector and as a time.
PLACEHOLDER = "0"

def _substitute_vars(obj: Any, variables: dict[str, Any]) -> Any:
    if isinstance(obj, str):
        full = _VAR_RE.fullmatch(obj)
        if full and full.group(1) in variables:
            return variables[full.group(1)]

        def _repl(m: re.Match[str]) -> str:
            key = m.group(1)
            if key not in variables:
                return m.group(0)
            return str(variables[key])

        return _VAR_RE.sub(_repl, obj)
    if isinstance(obj, list):
        return [_substitute_vars(item, variables) for item in obj]
    if isinstance(obj, dict):
        return {k: _substitute_vars(v, variables) for k, v in obj.items()}
    return obj


def primary_id(value: Any) -> str | None:
    """The clip a step created or changed, for ``$name`` references."""
    if not isinstance(value, dict):
        return None
    if value.get("id"):
        return str(value["id"])
    if value.get("ids"):
        return str(value["ids"][0])
    nested = value.get("overlay")
    return primary_id(nested) if nested else None


# Words shown on screen or stored as labels are never references: "$BROKE" is a fine title.
_WORDING = {"text", "subtitle", "label", "value", "name", "note", "prefix", "suffix"}


def find_refs(obj: Any) -> set[str]:
    if isinstance(obj, str):
        m = _REF_RE.fullmatch(obj)
        return {m.group(1)} if m else set()
    if isinstance(obj, dict):
        return {r for k, v in obj.items() if k not in _WORDING for r in find_refs(v)}
    return {r for item in obj for r in find_refs(item)} if isinstance(obj, list) else set()


def fill_refs(doc: FCPDocument, obj: Any, ids: dict[str, str]) -> Any:
    """Replace ``$name`` with that step's clip, and ``$name.end+0.5`` with a timeline time."""
    if isinstance(obj, list):
        return [fill_refs(doc, v, ids) for v in obj]
    if isinstance(obj, dict):
        return {k: v if k in _WORDING else fill_refs(doc, v, ids) for k, v in obj.items()}
    m = _REF_RE.fullmatch(obj) if isinstance(obj, str) else None
    if m is None:
        return obj
    name, edge, shift = m.groups()
    selector = f"id:{ids[name]}"
    if edge is None:
        return selector
    clip = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)
    t = clip.timeline_offset if edge == "start" else clip.timeline_offset + clip.duration
    return (t + RationalTime.from_seconds(float(shift or 0))).to_fcpxml()


def check_plan(operations: Any) -> None:
    """Find every mistake that can be seen without running the plan, and report them together."""
    if not isinstance(operations, list) or not all(isinstance(s, dict) for s in operations):
        raise FcpCliError(
            "A plan must be a list of steps",
            code="invalid_plan",
            hint='Example: [{"op": "clip.add", "media": "talk.mov"}, {"op": "sfx.add", "sfx": "pop", "at": 2}]',
        )
    problems: list[dict[str, Any]] = []
    names: set[str] = set()
    for i, step in enumerate(operations):
        try:
            op = find_op(step.get("op"))
            params = {k: v for k, v in step.items() if k not in ("op", "as")}
            unknown = sorted(find_refs(params) - names)
            if unknown:
                raise FcpCliError(
                    f"${unknown[0]} does not name an earlier step",
                    code="unknown_reference",
                    hint=f'Name a step with "as". Named so far: {", ".join(sorted(names)) or "none"}',
                )
            bind(op, {k: PLACEHOLDER if find_refs({k: v}) else v for k, v in params.items()})
        except FcpCliError as exc:
            problems.append({"step": i, "op": step.get("op"), **describe_error(exc)[0]})
        if step.get("as"):
            names.add(str(step["as"]))
    if problems:
        first = problems[0]
        raise FcpCliError(
            f"The plan has {len(problems)} invalid step(s). First: step {first['step']} ({first['op']}): {first['message']}",
            code="invalid_plan",
            hint=first.get("hint"),
            details={"problems": problems[:20]},
        )


def apply_batch(
    doc: FCPDocument,
    operations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Run every step on a copy and keep the result only if all of them succeed.

    A step may set ``"as": "hero"``; later steps can then use ``"$hero"`` as a target,
    and ``"$hero.start"`` or ``"$hero.end+0.5"`` as a timeline time.
    """
    check_plan(operations)
    staging = doc.clone()
    results: list[dict[str, Any]] = []
    ids: dict[str, str] = {}
    for idx, step in enumerate(operations):
        op_name = step["op"]
        params = {k: v for k, v in step.items() if k not in ("op", "as")}
        try:
            res = call_op(staging, op_name, fill_refs(staging, params, ids))
        except Exception as exc:
            payload, exit_code = describe_error(exc)
            raise FcpCliError(
                f"Step {idx} ({op_name}) failed, so nothing was changed: {payload['message']}",
                code=payload["code"],
                hint=payload.get("hint"),
                details={"step": idx, "op": op_name},
                exit_code=exit_code,
            ) from exc
        entry: dict[str, Any] = {"step": idx, "op": op_name, "result": res.value}
        if step.get("as"):
            made = primary_id(res.value)
            if made is None:
                raise FcpCliError(f"Step {idx} ({op_name}) does not make a clip, so it cannot be named {step['as']!r}", code="invalid_plan")
            ids[str(step["as"])] = made
            entry["as"] = step["as"]
        results.append(entry)
    doc.adopt(staging)
    return results


def resolve_recipe_path(name_or_path: str | Path) -> Path:
    p = Path(name_or_path).expanduser()
    if p.is_file():
        return p.resolve()
    name = str(name_or_path)
    if not name.endswith(".json"):
        name = f"{name}.json"
    for d in RECIPE_SEARCH_DIRS:
        cand = d / name
        if cand.is_file():
            return cand.resolve()
    names = [r["name"] for r in list_recipes()]
    near = suggest(Path(str(name_or_path)).stem, names)
    raise NotFoundError(
        f"Recipe not found: {name_or_path!r}",
        code="unknown_recipe",
        hint=(f"Did you mean {near[0]}? " if near else "") + f"Available: {', '.join(names)}",
    )


def list_recipes() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for d in RECIPE_SEARCH_DIRS:
        if not d.is_dir():
            continue
        for rp in sorted(d.glob("*.json")):
            if rp.stem in seen:
                continue
            seen.add(rp.stem)
            try:
                data = json.loads(rp.read_text(encoding="utf-8"))
                found.append(
                    {
                        "name": rp.stem,
                        "description": data.get("description", ""),
                        "variables": data.get("variables", []),
                        "steps": len(data.get("operations", [])),
                        "path": str(rp),
                    }
                )
            except Exception:
                continue
    return found


def run_recipe(
    doc: FCPDocument,
    name_or_path: str | Path,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rp = resolve_recipe_path(name_or_path)
    spec = json.loads(rp.read_text(encoding="utf-8"))
    vars_map = dict(spec.get("defaults", {}))
    if variables:
        vars_map.update(variables)
    missing = [v for v in spec.get("variables", []) if v not in vars_map]
    if missing:
        raise FcpCliError(
            f"Recipe {rp.stem} needs {', '.join(missing)}",
            code="missing_variable",
            hint="Pass each one with: " + " ".join(f"--var {v}=..." for v in missing),
        )
    ops = _substitute_vars(spec.get("operations", []), vars_map)
    results = apply_batch(doc, ops)
    return {
        "recipe": rp.stem,
        "path": str(rp),
        "steps_executed": len(results),
        "results": results,
    }
