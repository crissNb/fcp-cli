"""Interactive setup and self-updating commands."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any

from fcp_cli.commands import Tree, emit
from fcp_cli.core.errors import EXIT_OK, EXIT_TOOL
from fcp_cli.ops.setup_ops import (
    HARNESSES,
    WHISPER_MODELS,
    check_environment,
    download_whisper_model,
    install_brew_packages,
    install_skills,
    parse_agents_arg,
    update_cli,
)


def register(tree: Tree) -> None:
    p = tree.add("setup", help="Check dependencies, download a speech model, and install agent skills")
    p.add_argument("--check", action="store_true", help="check what is installed without changing anything")
    p.add_argument("-y", "--yes", action="store_true", help="accept defaults without prompting")
    p.add_argument("--skills-only", action="store_true", help="only install or refresh agent skills")
    p.add_argument("--if-configured", action="store_true", help="only refresh skills when setup was previously run")
    p.add_argument("--agents", default=None, help=f"comma-separated list ({','.join(HARNESSES)}, all, or none)")
    p.add_argument("--project", action="store_true", help="install skills into this folder instead of your home directory")
    p.add_argument("--model", choices=list(WHISPER_MODELS), default="turbo", help="whisper.cpp model to download when missing (default: turbo)")
    p.add_argument("--no-model", action="store_true", help="skip downloading a whisper.cpp speech model")
    p.set_defaults(func=_setup)

    p = tree.add("update", help="Pull the latest fcp-cli and refresh installed agent skills")
    p.add_argument("--check", action="store_true", help="check whether a newer commit is available without changing anything")
    p.add_argument("--skills-only", action="store_true", help="refresh installed skills from the current binary without upgrading")
    p.add_argument("--source", default=None, help="custom git URL or package source to install from")
    p.set_defaults(func=_update)


def _fmt_check(env: dict[str, Any]) -> str:
    def mark(ok: bool) -> str:
        return "ok" if ok else "missing"

    skills = env["skills"]
    agents_str = ", ".join(skills["agents"]) if skills["agents"] else "none"
    lines = [
        f"fcp-cli {env['version']}",
        f"  Final Cut Pro : {'ok' if env['final_cut_pro']['installed'] else 'not found in /Applications'}",
        f"  ffmpeg        : {mark(env['ffmpeg']['installed'])}",
        f"  whisper-cpp   : {mark(env['whisper_cpp']['installed'])}",
        f"  speech model  : {Path(env['whisper_model']['path']).name if env['whisper_model']['installed'] else 'missing'}",
        f"  agent skills  : {'ok' if skills['ready'] else 'not synced'} (agents: {agents_str})",
    ]
    if env["missing"]:
        lines.append(f"\nMissing: {', '.join(env['missing'])}. Run: fcp-cli setup")
    return "\n".join(lines)


def _prompt_yn(question: str, *, default: bool = True) -> bool:
    suffix = "[Y/n]" if default else "[y/N]"
    raw = input(f"{question} {suffix} ").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes")


def _progress_printer(written: int, total: int | None) -> None:
    mb = written / (1024 * 1024)
    if total:
        pct = min(100.0, written * 100.0 / total)
        tot_mb = total / (1024 * 1024)
        sys.stderr.write(f"\r  downloading: {mb:.1f} / {tot_mb:.1f} MB ({pct:.0f}%)")
    else:
        sys.stderr.write(f"\r  downloading: {mb:.1f} MB")
    sys.stderr.flush()


def _format_skipped(skipped: list[dict[str, Any]]) -> list[str]:
    if not skipped:
        return []
    lines = [f"Skipped {len(skipped)} existing unmanaged directory/directories:"]
    for item in skipped:
        lines.append(f"  - {item['path']}")
    return lines


def _setup(args: argparse.Namespace) -> int:
    project_dir = Path.cwd() if args.project else None
    if args.check:
        env = check_environment(project_dir=project_dir)
        emit(env, as_json=args.json, text=_fmt_check(env))
        return EXIT_OK if env["ready"] else EXIT_TOOL

    explicit_agents = parse_agents_arg(args.agents) if args.agents is not None else None
    if args.skills_only:
        res = install_skills(
            agents=explicit_agents,
            project_dir=project_dir,
            dry_run=args.dry_run,
            if_configured=args.if_configured,
        )
        if res.get("skipped") is True:
            text = res.get("hint", "Skills not configured.")
        elif not res["agents"]:
            text = "Removed fcp-cli skills from configured agents."
        else:
            lines = [f"Installed {len(res['skills'])} skills for: {', '.join(res['agents'])}"]
            lines.extend(_format_skipped(res.get("skipped") or []))
            text = "\n".join(lines)
        emit(res, as_json=args.json, text=text)
        return EXIT_OK

    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not args.yes and not args.json and not args.dry_run
    env = check_environment(project_dir=project_dir)
    if interactive:
        print(_fmt_check(env))
        print()

    result: dict[str, Any] = {"dry_run": args.dry_run}

    # 1. Homebrew dependencies
    missing_brew: list[str] = []
    if not env["ffmpeg"]["installed"]:
        missing_brew.append("ffmpeg")
    if not env["whisper_cpp"]["installed"]:
        missing_brew.append("whisper-cpp")
    if missing_brew:
        if not interactive or _prompt_yn(f"Install {' and '.join(missing_brew)} with Homebrew?", default=True):
            result["brew"] = install_brew_packages(missing_brew, dry_run=args.dry_run)
        else:
            result["brew"] = {"skipped": missing_brew}

    # 2. Whisper speech model
    if not env["whisper_model"]["installed"] and not args.no_model:
        chosen_model: str | None = args.model
        if interactive:
            print("Speech model for local transcription:")
            print(f"  [1] turbo   — {WHISPER_MODELS['turbo']['size_mb']} MB, {WHISPER_MODELS['turbo']['about']}")
            print(f"  [2] base-en — {WHISPER_MODELS['base-en']['size_mb']} MB, {WHISPER_MODELS['base-en']['about']}")
            print("  [s] skip for now")
            pick = input("Choose [1]: ").strip().lower()
            if pick in ("s", "skip"):
                chosen_model = None
            elif pick in ("2", "base-en"):
                chosen_model = "base-en"
            else:
                chosen_model = "turbo"
        if chosen_model is not None:
            result["whisper_model"] = download_whisper_model(
                chosen_model,
                dry_run=args.dry_run,
                progress=_progress_printer if interactive else None,
            )
            if interactive:
                sys.stderr.write("\n")
        else:
            result["whisper_model"] = {"skipped": True}

    # 3. Agent skills
    agents_to_use = explicit_agents
    if agents_to_use is None and interactive:
        default_agents = env["skills"]["agents"] or env["skills"]["detected_agents"]
        label = ", ".join(default_agents) if default_agents else "none detected"
        raw = input(
            f"Install skills for [{label}] (Enter to accept, or list: {', '.join(HARNESSES)}, all, none): "
        ).strip()
        agents_to_use = parse_agents_arg(raw) if raw else default_agents

    result["skills"] = install_skills(
        agents=agents_to_use,
        project_dir=project_dir,
        dry_run=args.dry_run,
        if_configured=args.if_configured,
    )

    skills_res = result["skills"]
    summary_lines = []
    if skills_res.get("agents"):
        summary_lines.append(
            f"Ready. Installed {len(skills_res['skills'])} skills for: {', '.join(skills_res['agents'])}."
        )
        summary_lines.append(
            'Next: export an existing Final Cut Pro event (File > Export XML), open your agent, and say: "Create a profile from MyEvent.fcpxmld."'
        )
    else:
        summary_lines.append("Setup complete (no agent skills installed).")
    if isinstance(skills_res.get("skipped"), list) and skills_res["skipped"]:
        summary_lines.extend(_format_skipped(skills_res["skipped"]))
    emit(result, as_json=args.json, text="\n".join(summary_lines))
    return EXIT_OK


def _update(args: argparse.Namespace) -> int:
    res = update_cli(
        check_only=args.check,
        skills_only=args.skills_only,
        source=args.source,
        dry_run=args.dry_run,
    )
    if args.check:
        status = "up to date" if res["up_to_date"] else "update available"
        text = f"fcp-cli {res['local_version']} ({status}); skills ready={res['skills_ready']}"
    else:
        lines = []
        if res.get("updated_cli"):
            lines.append(f"Updated fcp-cli ({res['mode']}).")
        g = res["skills"]["global"]
        if g.get("skipped") is True:
            lines.append(g.get("hint", "Skills not configured."))
        elif g.get("agents"):
            lines.append(f"Refreshed {len(g['skills'])} skills for: {', '.join(g['agents'])}.")
        if "project" in res["skills"] and res["skills"]["project"].get("agents"):
            p = res["skills"]["project"]
            lines.append(f"Refreshed local project skills for: {', '.join(p['agents'])}.")
        text = "\n".join(lines) or "Done."
    emit(res, as_json=args.json, text=text)
    return EXIT_OK
