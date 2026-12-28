"""Locate bundled Agent Skills and plugin metadata across source and wheel installs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fcp_cli import __version__
from fcp_cli.core.errors import FcpCliError


def _has_skills(directory: Path) -> bool:
    return directory.is_dir() and any(directory.glob("*/SKILL.md"))


def bundled_skills_dir(
    repo_root: Path | None = None,
    package_dir: Path | None = None,
) -> Path:
    """Return the directory containing shipped ``<skill>/SKILL.md`` folders."""
    pkg = package_dir if package_dir is not None else Path(__file__).resolve().parent
    repo = repo_root if repo_root is not None else pkg.parent.parent
    for candidate in (repo / "skills", pkg / "_bundled" / "skills"):
        if _has_skills(candidate):
            return candidate
    raise FcpCliError(
        "Bundled skills not found",
        code="skills_not_found",
        hint="Reinstall fcp-cli: uv tool install --force git+https://github.com/crissNb/fcp-cli",
    )


def bundled_antigravity_manifest(
    repo_root: Path | None = None,
    package_dir: Path | None = None,
) -> dict[str, Any]:
    """Return the Antigravity ``plugin.json`` manifest as a dict."""
    pkg = package_dir if package_dir is not None else Path(__file__).resolve().parent
    repo = repo_root if repo_root is not None else pkg.parent.parent
    for candidate in (
        repo / ".antigravity-plugin" / "plugin.json",
        pkg / "_bundled" / "antigravity-plugin.json",
    ):
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    return {
        "name": "fcp-cli",
        "displayName": "fcp-cli",
        "version": __version__,
        "description": "Edit Final Cut Pro projects and build YouTube, TikTok, Shorts, and montage edits from the command line.",
    }


def discover_skills(skills_root: Path | None = None) -> list[Path]:
    """Return sorted skill directories containing a ``SKILL.md`` file."""
    root = skills_root if skills_root is not None else bundled_skills_dir()
    return sorted(p.parent for p in root.glob("*/SKILL.md") if not p.parent.name.startswith("."))
