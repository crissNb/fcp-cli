"""Editing profiles: a named style that preloads defaults, looks, sounds, and pacing targets.

A profile is one JSON file. Nothing about it is hidden state: ``profile show``
prints what it changes, and any value passed explicitly always wins.

Which profile is active (first match wins):

1. ``--profile NAME`` on the command (``none`` switches profiles off)
2. the profile stored inside the project file (``project create --profile`` or ``profile use``)
3. the ``FCP_CLI_PROFILE`` environment variable
4. the nearest ``.fcp-cli/config.json`` above the working directory
5. ``~/.config/fcp-cli/config.json``

Where profiles are looked up (first match wins, so a local file can replace a
shipped one): ``.fcp-cli/profiles/``, ``~/.config/fcp-cli/profiles/``, then the
profiles shipped in the package.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import copy
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any, Iterator

from fcp_cli.core.errors import FcpCliError, NotFoundError, suggest

BASE = "base"
SHIPPED_DIR = Path(__file__).resolve().parent / "data" / "profiles"
USER_DIR = Path.home() / ".config" / "fcp-cli"

SECTIONS: dict[str, type] = {
    "name": str,
    "extends": str,
    "description": str,
    "when_to_use": str,
    "project": dict,
    "defaults": dict,
    "story": dict,
    "text_styles": dict,
    "caption_styles": dict,
    "looks": dict,
    "sfx": dict,
    "templates": dict,
    "assets": dict,
    "targets": dict,
    "brief": list,
}


@dataclass
class Profile:
    name: str
    data: dict[str, Any]
    path: Path | None = None
    lineage: list[str] = field(default_factory=list)

    def section(self, key: str) -> dict[str, Any]:
        return self.data.get(key) or {}

    def defaults_for(self, op: str) -> dict[str, Any]:
        return copy.deepcopy(self.section("defaults").get(op) or {})

    def named(self, section: str, name: str, label: str) -> dict[str, Any]:
        table = self.section(section)
        if name not in table:
            near = suggest(name, table)
            raise NotFoundError(
                f"Unknown {label} {name!r} in profile {self.name!r}",
                code=f"unknown_{label.replace(' ', '_')}",
                hint=(f"Did you mean {', '.join(near)}? " if near else "") + f"Available: {', '.join(sorted(table))}",
            )
        return copy.deepcopy(table[name])

    def template_candidates(self, kind: str, query: str) -> list[str]:
        cands = (self.section("templates").get(kind) or {}).get(query)
        return [cands] if isinstance(cands, str) else list(cands or [])

    def asset_dirs(self, key: str) -> list[Path]:
        return [Path(p).expanduser() for p in self.section("assets").get(key, [])]


def _config_dirs() -> list[Path]:
    """Workspace ``.fcp-cli`` folders from the working directory upwards, then the user's."""
    here = Path.cwd()
    return [d / ".fcp-cli" for d in (here, *here.parents) if (d / ".fcp-cli").is_dir()] + [USER_DIR]


def profile_dirs() -> list[Path]:
    return [d / "profiles" for d in _config_dirs()] + [SHIPPED_DIR]


def _find(name: str) -> Path:
    direct = Path(name).expanduser()
    if direct.suffix == ".json" and direct.is_file():
        return direct.resolve()
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        for d in profile_dirs():
            cand = d / f"{name}.json"
            if cand.is_file():
                return cand
    names = [p["name"] for p in list_profiles()]
    near = suggest(name, names)
    raise NotFoundError(
        f"Profile not found: {name!r}",
        code="unknown_profile",
        hint=(f"Did you mean {near[0]}? " if near else "") + f"Available: {', '.join(names)}",
    )


def _deep_merge(below: dict[str, Any], above: dict[str, Any]) -> dict[str, Any]:
    out = dict(below)
    for k, v in above.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FcpCliError(f"Profile {path} is not valid JSON: {exc}", code="invalid_profile") from exc
    problems = [f"unknown section {k!r}" for k in data if k not in SECTIONS] if isinstance(data, dict) else ["not a JSON object"]
    if not problems:
        problems = [f"{k!r} must be a {t.__name__}" for k, t in SECTIONS.items() if k in data and not isinstance(data[k], t)]
    if problems:
        raise FcpCliError(
            f"Profile {path} is invalid: {'; '.join(problems)}",
            code="invalid_profile",
            hint=f"Allowed sections: {', '.join(SECTIONS)}",
        )
    return data


def load_profile(name: str) -> Profile:
    """Load a profile and everything it extends. Every profile ends at ``base``."""
    chain: list[tuple[str, dict[str, Any], Path]] = []
    cur: str | None = name
    while cur:
        if any(cur == n for n, _, _ in chain):
            raise FcpCliError(
                f"Profile {name!r} extends itself: {' -> '.join([n for n, _, _ in chain] + [cur])}",
                code="invalid_profile",
            )
        path = _find(cur)
        data = _read(path)
        chain.append((cur, data, path))
        cur = data.get("extends") or (BASE if cur != BASE else None)
    merged: dict[str, Any] = {}
    for _, data, _ in reversed(chain):
        merged = _deep_merge(merged, data)
    top_name = chain[0][1].get("name") or chain[0][2].stem
    merged["name"] = top_name
    return Profile(name=top_name, data=merged, path=chain[0][2], lineage=[n for n, _, _ in chain])


def list_profiles() -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for d in profile_dirs():
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            if p.stem in found or p.stem == BASE:
                continue
            try:
                data = _read(p)
            except FcpCliError as exc:
                found[p.stem] = {"name": p.stem, "description": f"INVALID: {exc}", "source": str(p)}
                continue
            found[p.stem] = {
                "name": p.stem,
                "description": data.get("description", ""),
                "when_to_use": data.get("when_to_use", ""),
                "source": "shipped" if d == SHIPPED_DIR else str(p),
            }
    return [found[k] for k in sorted(found)]


# ----------------------------------------------------------------------
# Selection
# ----------------------------------------------------------------------
def _config_choice(directory: Path) -> str | None:
    cfg = directory / "config.json"
    if not cfg.is_file():
        return None
    try:
        value = json.loads(cfg.read_text(encoding="utf-8")).get("profile")
    except (json.JSONDecodeError, AttributeError) as exc:
        raise FcpCliError(f"{cfg} is not a valid JSON object: {exc}", code="invalid_config") from exc
    return str(value) if value else None


def choose(flag: str | None = None, stored: str | None = None) -> tuple[str | None, str]:
    """Return ``(profile name or None, where the choice came from)``."""
    options: list[tuple[str | None, str]] = [
        (flag, "--profile"),
        (stored, "project file"),
        (os.environ.get("FCP_CLI_PROFILE") or None, "FCP_CLI_PROFILE"),
    ]
    options += [(_config_choice(d), str(d / "config.json")) for d in _config_dirs()]
    for name, source in options:
        if name:
            return (None if name.lower() == "none" else name), source
    return None, "default"


def write_choice(name: str | None, directory: Path) -> Path:
    """Save the default profile in ``directory/config.json``, keeping its other keys."""
    cfg = directory / "config.json"
    data = json.loads(cfg.read_text(encoding="utf-8")) if cfg.is_file() else {}
    if name is None:
        data.pop("profile", None)
    else:
        data["profile"] = name
    directory.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return cfg


# ----------------------------------------------------------------------
# Active profile, visible to every operation
# ----------------------------------------------------------------------
_ACTIVE: ContextVar[Profile | None] = ContextVar("fcp_cli_profile", default=None)
_BASE_CACHE: dict[str, Profile] = {}


def active() -> Profile:
    """The active profile, or ``base`` when none was chosen."""
    cur = _ACTIVE.get()
    if cur is not None:
        return cur
    if BASE not in _BASE_CACHE:
        _BASE_CACHE[BASE] = load_profile(BASE)
    return _BASE_CACHE[BASE]


@contextmanager
def use(profile: Profile | None) -> Iterator[Profile]:
    token = _ACTIVE.set(profile)
    try:
        yield active()
    finally:
        _ACTIVE.reset(token)
