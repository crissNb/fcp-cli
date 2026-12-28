"""Interactive setup, dependency/model checks, Agent Skills syncing, and self-updating."""

from __future__ import annotations

import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable
from urllib.parse import unquote, urlparse
import urllib.request

from fcp_cli import __version__
from fcp_cli.core.errors import FcpCliError, ToolError
from fcp_cli.core.speech import MODEL_DIRS, find_model
from fcp_cli.skills_bundle import (
    bundled_antigravity_manifest,
    bundled_skills_dir,
    discover_skills,
)

REPO_URL = "https://github.com/crissNb/fcp-cli.git"
HARNESSES: tuple[str, ...] = ("claude", "codex", "opencode", "antigravity", "cursor")

WHISPER_MODELS: dict[str, dict[str, Any]] = {
    "turbo": {
        "filename": "ggml-large-v3-turbo-q5_0.bin",
        "size_mb": 574,
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
        "about": "fast and accurate (multilingual, recommended)",
    },
    "base-en": {
        "filename": "ggml-base.en.bin",
        "size_mb": 148,
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin",
        "about": "smaller and faster (English only)",
    },
}


def _home_dir(home: Path | None = None) -> Path:
    return home.expanduser().resolve() if home is not None else Path.home().resolve()


def _ignore_junk(_directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n.startswith(".") or n == "__pycache__"}


def _config_path(home: Path, project_dir: Path | None = None) -> Path:
    if project_dir is not None:
        return project_dir.resolve() / ".fcp-cli" / "config.json"
    return home / ".config" / "fcp-cli" / "config.json"


def _read_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError as exc:
        raise FcpCliError(f"{path} is not valid JSON: {exc}", code="invalid_config") from exc


def _write_config(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".config.tmp")
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def parse_agents_arg(raw: str | list[str]) -> list[str]:
    """Parse a comma-separated agent list or keywords ``all`` / ``none``."""
    tokens = [t.strip().lower() for t in (raw.split(",") if isinstance(raw, str) else raw) if t.strip()]
    if not tokens or tokens == ["none"]:
        return []
    if "none" in tokens and len(tokens) > 1:
        raise FcpCliError("Cannot combine 'none' with other agents", code="usage")
    if "all" in tokens:
        return list(HARNESSES)
    unknown = [t for t in tokens if t not in HARNESSES]
    if unknown:
        raise FcpCliError(
            f"Unknown agent harness: {unknown[0]!r}",
            code="unknown_agent",
            hint=f"Choose from: {', '.join(HARNESSES)}, all, or none",
        )
    return list(dict.fromkeys(tokens))


def detect_harnesses(home: Path | None = None) -> list[str]:
    """Detect coding agent harnesses installed on this machine."""
    h = _home_dir(home)
    checks: tuple[tuple[str, Path, str], ...] = (
        ("claude", h / ".claude", "claude"),
        ("codex", h / ".codex", "codex"),
        ("opencode", h / ".config" / "opencode", "opencode"),
        ("antigravity", h / ".gemini" / "config", "agy"),
        ("cursor", h / ".cursor", "cursor"),
    )
    found: list[str] = []
    for name, directory, binary in checks:
        if directory.is_dir() or shutil.which(binary):
            found.append(name)
    return found


def _global_symlink_dir(home: Path, harness: str) -> Path | None:
    mapping = {
        "claude": home / ".claude" / "skills",
        "codex": home / ".codex" / "skills",
        "opencode": home / ".config" / "opencode" / "skills",
        "cursor": home / ".cursor" / "skills",
    }
    return mapping.get(harness)


def _project_symlink_dir(project_dir: Path, harness: str) -> Path | None:
    # Antigravity, Codex, and OpenCode discover ./.agents/skills/ natively.
    mapping = {
        "claude": project_dir / ".claude" / "skills",
        "cursor": project_dir / ".cursor" / "skills",
    }
    return mapping.get(harness)


def _antigravity_plugin_dir(home: Path) -> Path:
    return home / ".gemini" / "config" / "plugins" / "fcp-cli"


def _atomic_copy_dir(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}.tmp-"))
    backup: Path | None = None
    try:
        shutil.copytree(src, stage / dest.name, ignore=_ignore_junk)
        staged = stage / dest.name
        if dest.is_symlink():
            dest.unlink()
        elif dest.exists():
            backup = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}.bak-")) / dest.name
            os.replace(dest, backup)
        os.replace(staged, dest)
        if backup is not None:
            shutil.rmtree(backup.parent, ignore_errors=True)
    except Exception:
        if backup is not None and backup.exists() and not dest.exists():
            os.replace(backup, dest)
            shutil.rmtree(backup.parent, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _install_antigravity_plugin(home: Path, skills: list[Path], manifest: dict[str, Any]) -> Path:
    plugin_dir = _antigravity_plugin_dir(home)
    plugin_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_parent = Path(tempfile.mkdtemp(dir=plugin_dir.parent, prefix=".fcp-cli-plugin.tmp-"))
    staged = stage_parent / "fcp-cli"
    backup: Path | None = None
    try:
        staged.mkdir(parents=True)
        (staged / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        skills_out = staged / "skills"
        skills_out.mkdir()
        for skill in skills:
            shutil.copytree(skill, skills_out / skill.name, ignore=_ignore_junk)
        if plugin_dir.is_symlink():
            plugin_dir.unlink()
        elif plugin_dir.exists():
            backup = Path(tempfile.mkdtemp(dir=plugin_dir.parent, prefix=".fcp-cli-plugin.bak-")) / "fcp-cli"
            os.replace(plugin_dir, backup)
        os.replace(staged, plugin_dir)
        if backup is not None:
            shutil.rmtree(backup.parent, ignore_errors=True)
    except Exception:
        if backup is not None and backup.exists() and not plugin_dir.exists():
            os.replace(backup, plugin_dir)
            shutil.rmtree(backup.parent, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)
    return plugin_dir


def _link_skill(target: Path, link_target: str | Path) -> dict[str, Any] | None:
    """Create or replace a symlink; refuse to clobber a real unmanaged directory."""
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        return {"path": str(target), "reason": "existing_unmanaged_directory"}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(link_target)
    return None


def _remove_symlink(target: Path) -> bool:
    if target.is_symlink():
        target.unlink()
        return True
    return False


def install_skills(
    *,
    agents: list[str] | None = None,
    project_dir: Path | None = None,
    home: Path | None = None,
    dry_run: bool = False,
    if_configured: bool = False,
    skills_root: Path | None = None,
) -> dict[str, Any]:
    """Install or declaratively sync bundled skills into canonical and harness directories."""
    h = _home_dir(home)
    scope = "project" if project_dir is not None else "global"
    cfg_path = _config_path(h, project_dir)
    cfg = _read_config(cfg_path)
    prev_setup = cfg.get("setup") if isinstance(cfg.get("setup"), dict) else None

    if if_configured and prev_setup is None:
        return {
            "scope": scope,
            "skipped": True,
            "reason": "not_configured",
            "hint": "Skills were not set up by fcp-cli; run 'fcp-cli setup' to install them for your agents.",
        }

    prev_agents = list(prev_setup.get("agents") or []) if prev_setup else []
    prev_skills = list(prev_setup.get("skills") or []) if prev_setup else []

    if agents is not None:
        selected_agents = parse_agents_arg(agents)
    elif prev_setup is not None:
        selected_agents = [a for a in prev_agents if a in HARNESSES]
    else:
        selected_agents = detect_harnesses(home=h)

    shipped = discover_skills(skills_root)
    shipped_names = [s.name for s in shipped]
    canonical_dir = (project_dir.resolve() / ".agents" / "skills") if project_dir is not None else (h / ".agents" / "skills")

    removed_skills: list[str] = []
    removed_agents: list[str] = [a for a in prev_agents if a not in selected_agents]
    skipped: list[dict[str, Any]] = []
    installed_paths: list[str] = []

    if not selected_agents:
        # --agents none: deprovision only skills/harnesses previously managed by fcp-cli setup.
        managed_names = sorted(set(prev_skills))
        if not dry_run:
            for agent in prev_agents:
                if scope == "global" and agent == "antigravity":
                    pdir = _antigravity_plugin_dir(h)
                    if pdir.is_symlink():
                        pdir.unlink()
                    elif pdir.is_dir():
                        shutil.rmtree(pdir)
                    continue
                sdir = _project_symlink_dir(project_dir.resolve(), agent) if project_dir is not None else _global_symlink_dir(h, agent)
                if sdir is not None:
                    for name in managed_names:
                        _remove_symlink(sdir / name)
            for name in managed_names:
                cpath = canonical_dir / name
                if cpath.is_symlink():
                    cpath.unlink()
                    removed_skills.append(name)
                elif cpath.is_dir():
                    shutil.rmtree(cpath)
                    removed_skills.append(name)
            cfg["setup"] = {"agents": [], "skills": [], "scope": scope, "version": __version__}
            _write_config(cfg_path, cfg)
        else:
            removed_skills = list(prev_skills)
        return {
            "scope": scope,
            "canonical_dir": str(canonical_dir),
            "agents": [],
            "skills": [],
            "removed_agents": removed_agents,
            "removed_skills": removed_skills,
            "skipped": skipped,
            "config_path": str(cfg_path),
            "dry_run": dry_run,
        }

    obsolete = sorted(set(prev_skills) - set(shipped_names))
    if not dry_run:
        # 1. Replace canonical copies atomically.
        for skill in shipped:
            _atomic_copy_dir(skill, canonical_dir / skill.name)
            installed_paths.append(str(canonical_dir / skill.name))

        # 2. Prune obsolete skills from canonical dir and all previously/currently configured harnesses.
        for old_name in obsolete:
            cpath = canonical_dir / old_name
            if cpath.is_symlink():
                cpath.unlink()
            elif cpath.is_dir():
                shutil.rmtree(cpath)
            for agent in set(prev_agents) | set(selected_agents):
                sdir = _project_symlink_dir(project_dir.resolve(), agent) if project_dir is not None else _global_symlink_dir(h, agent)
                if sdir is not None:
                    _remove_symlink(sdir / old_name)
            removed_skills.append(old_name)

        # 3. Clean up deselected harnesses.
        all_known_names = set(prev_skills) | set(shipped_names)
        for agent in removed_agents:
            if scope == "global" and agent == "antigravity":
                pdir = _antigravity_plugin_dir(h)
                if pdir.is_symlink():
                    pdir.unlink()
                elif pdir.is_dir():
                    shutil.rmtree(pdir)
                continue
            sdir = _project_symlink_dir(project_dir.resolve(), agent) if project_dir is not None else _global_symlink_dir(h, agent)
            if sdir is not None:
                for name in all_known_names:
                    _remove_symlink(sdir / name)

        # 4. Provision selected harnesses.
        for agent in selected_agents:
            if scope == "global" and agent == "antigravity":
                manifest = bundled_antigravity_manifest()
                pdir = _install_antigravity_plugin(h, shipped, manifest)
                installed_paths.append(str(pdir))
                continue
            sdir = _project_symlink_dir(project_dir.resolve(), agent) if project_dir is not None else _global_symlink_dir(h, agent)
            if sdir is None:
                continue
            for skill in shipped:
                target = sdir / skill.name
                link_val: str | Path = (
                    f"../../.agents/skills/{skill.name}" if project_dir is not None else (canonical_dir / skill.name)
                )
                problem = _link_skill(target, link_val)
                if problem is not None:
                    skipped.append({"agent": agent, "skill": skill.name, **problem})
                else:
                    installed_paths.append(str(target))

        cfg["setup"] = {
            "agents": selected_agents,
            "skills": shipped_names,
            "scope": scope,
            "version": __version__,
        }
        _write_config(cfg_path, cfg)
    else:
        removed_skills = obsolete

    return {
        "scope": scope,
        "canonical_dir": str(canonical_dir),
        "agents": selected_agents,
        "skills": shipped_names,
        "removed_agents": removed_agents,
        "removed_skills": removed_skills,
        "installed": installed_paths,
        "skipped": skipped,
        "config_path": str(cfg_path),
        "dry_run": dry_run,
    }


def download_whisper_model(
    model_key: str = "turbo",
    dest_dir: Path | None = None,
    *,
    dry_run: bool = False,
    progress: Callable[[int, int | None], None] | None = None,
) -> dict[str, Any]:
    """Download a whisper.cpp GGML model atomically via a ``.part`` file."""
    if model_key not in WHISPER_MODELS:
        raise FcpCliError(
            f"Unknown speech model {model_key!r}",
            code="unknown_model",
            hint=f"Available models: {', '.join(WHISPER_MODELS)}",
        )
    spec = WHISPER_MODELS[model_key]
    target_dir = (dest_dir if dest_dir is not None else MODEL_DIRS[0]).expanduser().resolve()
    dest = target_dir / spec["filename"]
    if dry_run:
        return {"model": model_key, "path": str(dest), "url": spec["url"], "dry_run": True}

    target_dir.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    written = 0
    try:
        with urllib.request.urlopen(spec["url"], timeout=60) as resp:
            raw_len = resp.headers.get("Content-Length") if hasattr(resp, "headers") and resp.headers else None
            total = int(raw_len) if raw_len and str(raw_len).isdigit() else None
            with part.open("wb") as out:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
                    if progress is not None:
                        progress(written, total)
        if total is not None and written != total:
            raise OSError(f"incomplete download ({written}/{total} bytes)")
        os.replace(part, dest)
    except BaseException as exc:
        part.unlink(missing_ok=True)
        if not isinstance(exc, Exception):
            raise
        raise ToolError(
            f"Could not download {spec['filename']}: {exc}",
            code="download_failed",
            hint=f"Download manually from {spec['url']} into {target_dir}",
        ) from exc
    return {"model": model_key, "path": str(dest), "bytes": written}


def install_brew_packages(packages: list[str], *, dry_run: bool = False) -> dict[str, Any]:
    """Install missing Homebrew formulae."""
    if not packages:
        return {"installed": [], "dry_run": dry_run}
    brew = shutil.which("brew")
    if brew is None:
        raise ToolError(
            "Homebrew is not installed",
            code="missing_brew",
            hint=f"Install Homebrew from https://brew.sh, then run: brew install {' '.join(packages)}",
        )
    cmd = [brew, "install", *packages]
    if dry_run:
        return {"command": cmd, "packages": packages, "dry_run": True}
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise ToolError(
            f"brew install failed for {', '.join(packages)}",
            code="brew_failed",
            hint=f"Run manually: brew install {' '.join(packages)}",
        )
    return {"installed": packages, "command": cmd}


def _check_fcp_app() -> dict[str, Any]:
    app = Path("/Applications/Final Cut Pro.app")
    return {"installed": app.is_dir(), "path": str(app) if app.is_dir() else None}


def check_environment(home: Path | None = None, project_dir: Path | None = None) -> dict[str, Any]:
    """Read-only doctor check for dependencies, speech model, and installed Agent Skills."""
    h = _home_dir(home)
    ffmpeg = shutil.which("ffmpeg")
    whisper_cli = shutil.which("whisper-cli")
    try:
        model_path: str | None = str(find_model())
    except FcpCliError:
        model_path = None

    fcp_info = _check_fcp_app()
    detected = detect_harnesses(home=h)
    cfg_path = _config_path(h, project_dir)
    cfg = _read_config(cfg_path)
    setup_state = cfg.get("setup") if isinstance(cfg.get("setup"), dict) else None

    try:
        shipped_names = [s.name for s in discover_skills(bundled_skills_dir())]
    except FcpCliError:
        shipped_names = []

    canonical_dir = (project_dir.resolve() / ".agents" / "skills") if project_dir is not None else (h / ".agents" / "skills")
    configured_agents = list(setup_state.get("agents") or []) if setup_state else []
    skills_ready = False
    if setup_state is not None and configured_agents and shipped_names:
        canonical_ok = all((canonical_dir / n / "SKILL.md").is_file() for n in shipped_names)
        harnesses_ok = True
        for agent in configured_agents:
            if project_dir is None and agent == "antigravity":
                pdir = _antigravity_plugin_dir(h)
                if not ((pdir / "plugin.json").is_file() and all((pdir / "skills" / n / "SKILL.md").is_file() for n in shipped_names)):
                    harnesses_ok = False
                continue
            sdir = _project_symlink_dir(project_dir.resolve(), agent) if project_dir is not None else _global_symlink_dir(h, agent)
            if sdir is not None and not all((sdir / n / "SKILL.md").is_file() for n in shipped_names):
                harnesses_ok = False
        skills_ready = canonical_ok and harnesses_ok and setup_state.get("version") == __version__

    missing: list[str] = []
    if not ffmpeg:
        missing.append("ffmpeg")
    if not whisper_cli:
        missing.append("whisper-cpp")
    if not model_path:
        missing.append("whisper-model")
    if not skills_ready:
        missing.append("skills")

    return {
        "ready": not missing,
        "missing": missing,
        "version": __version__,
        "final_cut_pro": fcp_info,
        "ffmpeg": {"installed": bool(ffmpeg), "path": ffmpeg},
        "whisper_cpp": {"installed": bool(whisper_cli), "path": whisper_cli},
        "whisper_model": {"installed": bool(model_path), "path": model_path},
        "skills": {
            "ready": skills_ready,
            "configured": setup_state is not None,
            "agents": configured_agents,
            "detected_agents": detected,
            "expected": shipped_names,
            "installed_version": setup_state.get("version") if setup_state else None,
            "canonical_dir": str(canonical_dir),
        },
    }


def detect_install_mode() -> dict[str, Any]:
    """Detect whether fcp-cli is installed as an editable git repo, a uv tool, or something else."""
    direct: dict[str, Any] = {}
    try:
        dist = importlib.metadata.distribution("fcp-cli")
        raw = dist.read_text("direct_url.json")
        if raw:
            direct = json.loads(raw)
    except (importlib.metadata.PackageNotFoundError, json.JSONDecodeError, OSError):
        direct = {}

    url = str(direct.get("url") or "")
    dir_info = direct.get("dir_info") if isinstance(direct.get("dir_info"), dict) else {}
    vcs_info = direct.get("vcs_info") if isinstance(direct.get("vcs_info"), dict) else {}

    # Editable local checkout (via direct_url.json or running directly from source tree)
    candidate_repo: Path | None = None
    if dir_info.get("editable") and url.startswith("file://"):
        candidate_repo = Path(unquote(urlparse(url).path))
    else:
        pkg_root = Path(__file__).resolve().parents[3]
        if (pkg_root / ".git").exists() and (pkg_root / "pyproject.toml").is_file():
            candidate_repo = pkg_root

    if candidate_repo is not None and (candidate_repo / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(candidate_repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        commit = proc.stdout.strip() if proc.returncode == 0 else None
        return {
            "mode": "editable_git",
            "repo_dir": str(candidate_repo),
            "commit": commit,
            "url": REPO_URL,
        }

    in_uv_tools = "uv/tools" in sys.prefix.replace("\\", "/")
    if in_uv_tools or vcs_info:
        return {
            "mode": "uv_tool",
            "url": url or REPO_URL,
            "commit": vcs_info.get("commit_id"),
        }

    return {"mode": "other", "prefix": sys.prefix, "url": url or REPO_URL, "commit": vcs_info.get("commit_id")}


def _find_configured_project_root(cwd: Path, home: Path) -> Path | None:
    """Nearest ancestor containing ``.fcp-cli/config.json`` with a ``setup`` entry."""
    cur = cwd.resolve()
    home_resolved = home.resolve()
    for folder in (cur, *cur.parents):
        if folder == home_resolved:
            break
        cfg_file = folder / ".fcp-cli" / "config.json"
        if cfg_file.is_file():
            cfg = _read_config(cfg_file)
            if isinstance(cfg.get("setup"), dict):
                return folder
    return None


def _run_subprocess_skill_sync(*, project_dir: Path | None = None, dry_run: bool = False) -> dict[str, Any]:
    exe = shutil.which("fcp-cli")
    cmd = [exe] if exe else [sys.executable, "-m", "fcp_cli"]
    cmd += ["setup", "--skills-only", "--yes", "--if-configured", "--json"]
    if project_dir is not None:
        cmd.append("--project")
    if dry_run:
        cmd.append("--dry-run")
    proc = subprocess.run(
        cmd,
        cwd=str(project_dir) if project_dir is not None else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ToolError(
            f"Skill sync failed after update: {(proc.stderr or proc.stdout).strip()[:300]}",
            code="skill_sync_failed",
            hint="Run: fcp-cli setup --skills-only",
        )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {"output": proc.stdout.strip()}
    if data.get("skipped") and "hint" not in data:
        data["hint"] = "Skills were not set up by fcp-cli; run 'fcp-cli setup' to install them for your agents."
    return data


def update_cli(
    *,
    check_only: bool = False,
    skills_only: bool = False,
    source: str | None = None,
    dry_run: bool = False,
    home: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Pull the latest fcp-cli and refresh installed Agent Skills using the updated binary."""
    h = _home_dir(home)
    work_dir = (cwd if cwd is not None else Path.cwd()).resolve()
    info = detect_install_mode()
    repo_url = source or str(info.get("url") or REPO_URL)
    if repo_url.startswith("git+"):
        repo_url = repo_url[4:]

    if check_only:
        proc = subprocess.run(
            ["git", "ls-remote", repo_url, "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        remote_commit = proc.stdout.split()[0] if proc.returncode == 0 and proc.stdout.strip() else None
        local_commit = info.get("commit")
        env = check_environment(home=h)
        return {
            "mode": info["mode"],
            "local_version": __version__,
            "local_commit": local_commit,
            "remote_commit": remote_commit,
            "up_to_date": bool(local_commit and remote_commit and local_commit == remote_commit),
            "skills_ready": env["skills"]["ready"],
        }

    if skills_only:
        global_res = install_skills(agents=None, home=h, dry_run=dry_run)
        skills_out: dict[str, Any] = {"global": global_res}
        proj_root = _find_configured_project_root(work_dir, h)
        if proj_root is not None:
            skills_out["project"] = install_skills(agents=None, project_dir=proj_root, home=h, dry_run=dry_run, if_configured=True)
        return {"mode": info["mode"], "updated_cli": False, "skills": skills_out, "dry_run": dry_run}

    mode = info["mode"]
    upgrade_detail: dict[str, Any] = {}
    if mode == "editable_git":
        repo_dir = Path(info["repo_dir"])
        status = subprocess.run(
            ["git", "-C", str(repo_dir), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        if status.returncode != 0:
            raise ToolError(f"Could not inspect git repository {repo_dir}", code="git_failed")
        if status.stdout.strip():
            raise FcpCliError(
                f"Git checkout at {repo_dir} has uncommitted changes",
                code="dirty_repo",
                hint="Commit or stash your changes first, or refresh skills only with: fcp-cli update --skills-only",
            )
        pull_cmd = ["git", "-C", str(repo_dir), "pull", "--ff-only"]
        upgrade_detail["command"] = pull_cmd
        if not dry_run:
            pull = subprocess.run(pull_cmd, capture_output=True, text=True, check=False)
            if pull.returncode != 0:
                raise ToolError(
                    f"git pull failed: {(pull.stderr or pull.stdout).strip()[:300]}",
                    code="git_pull_failed",
                    hint=f"Run manually in {repo_dir}: git pull --ff-only",
                )
            upgrade_detail["output"] = (pull.stdout or pull.stderr).strip()
    elif mode == "uv_tool":
        uv = shutil.which("uv")
        if uv is None:
            raise ToolError(
                "uv is required to upgrade fcp-cli",
                code="missing_uv",
                hint="Install uv from https://docs.astral.sh/uv/getting-started/installation/",
            )
        if source:
            cmd = [uv, "tool", "install", "--force", "--reinstall", source]
        else:
            cmd = [uv, "tool", "upgrade", "fcp-cli", "--reinstall"]
        upgrade_detail["command"] = cmd
        if not dry_run:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise ToolError(
                    f"uv upgrade failed: {(proc.stderr or proc.stdout).strip()[:300]}",
                    code="upgrade_failed",
                    hint=f"Reinstall manually: uv tool install --force git+{REPO_URL}",
                )
            upgrade_detail["output"] = (proc.stdout or proc.stderr).strip()
    else:
        raise ToolError(
            "Cannot auto-update this installation method",
            code="unsupported_install",
            hint=f"Reinstall with uv: uv tool install --force git+{REPO_URL}",
        )

    # Spawn the newly upgraded binary in a fresh subprocess so the NEW bundled skills are installed.
    skills_result: dict[str, Any] = {"global": _run_subprocess_skill_sync(dry_run=dry_run)}
    proj_root = _find_configured_project_root(work_dir, h)
    if proj_root is not None:
        skills_result["project"] = _run_subprocess_skill_sync(project_dir=proj_root, dry_run=dry_run)

    return {
        "mode": mode,
        "updated_cli": not dry_run,
        "upgrade": upgrade_detail,
        "skills": skills_result,
        "dry_run": dry_run,
    }
