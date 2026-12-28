"""Storyboards, the style check, and transcripts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable

from fcp_cli import profiles
from fcp_cli.commands import Tree, choose_profile, emit, open_project, save
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import EXIT_VALIDATION, FcpCliError
from fcp_cli.core.geometry import check_region
from fcp_cli.core.media import probe_media
from fcp_cli.core.preview import footage_sheet, pick_times, render_sheet
from fcp_cli.core.speech import sentences, transcribe
from fcp_cli.ops.audit_ops import audit
from fcp_cli.ops.level_ops import level_report
from fcp_cli.ops.story_ops import BEAT_KEYS, STORY_KEYS, build_story, plan_story


def register(tree: Tree) -> None:
    def pacing(p: argparse.ArgumentParser) -> None:
        p.add_argument("--pad", type=float, default=None, help="seconds of silence to keep around speech (default: profile, then 0.08)")
        p.add_argument("--max-pause", type=float, default=None, help="cut pauses longer than this many seconds (default: profile, then 0.35)")

    p = tree.add("story", "plan", help="Check a storyboard and show when each beat happens, without building it")
    p.add_argument("story", help="storyboard .json")
    pacing(p)
    p.set_defaults(func=_plan)
    p = tree.add("story", "build", help="Build a storyboard at the end of a project's timeline")
    p.add_argument("xml", help="project file")
    p.add_argument("story", help="storyboard .json")
    p.add_argument("--replace", action="store_true", help="empty the timeline first; use it to rebuild after changing the storyboard")
    pacing(p)
    p.set_defaults(func=_build)
    p = tree.add("story", "schema", help="Describe the storyboard format, with an example")
    p.set_defaults(func=_schema)

    p = tree.add("project", "check", help="Find mistakes and compare the pacing with the profile")
    p.add_argument("xml", help="project file")
    p.add_argument("--project", default=None, help="project name inside a multi-project event export")
    p.set_defaults(func=_check)

    p = tree.add("project", "levels", help="Measure how loud speech is against music and effects, and find where it is covered")
    p.add_argument("xml", help="project file")
    p.add_argument("--project", default=None, help="project name inside a multi-project event export")
    p.set_defaults(func=_levels)

    p = tree.add("project", "preview", help="Draw frames of the timeline as one picture, without Final Cut Pro")
    p.add_argument("xml", help="project file")
    p.add_argument("--project", default=None, help="project name inside a multi-project event export")
    p.add_argument("-o", "--output", default=None, help=".jpg or .png to write (default: <project>.preview.jpg next to the project)")
    p.add_argument("--at", default=None, help="timeline seconds to draw, such as 1,2.5,8")
    p.add_argument("--from", dest="begin", type=float, default=0.0, help="start of the range to spread frames over (default: 0)")
    p.add_argument("--to", dest="end", type=float, default=None, help="end of the range (default: end of the timeline)")
    p.add_argument("--count", type=int, default=12, help="number of frames when --at is not given, up to 48 (default: 12)")
    p.add_argument("--columns", type=int, default=None, help="frames per row (default: 4, or 7 for vertical video)")
    p.set_defaults(func=_preview)

    p = tree.add("media", "preview", help="Draw frames of footage or images as one picture, to see what they show")
    p.add_argument("files", nargs="+", help="videos or images")
    p.add_argument("-o", "--output", default=None, help=".jpg or .png to write (default: footage.preview.jpg in this folder)")
    p.add_argument("--at", default=None, help="seconds into each file, such as 1,2.5,8")
    p.add_argument("--from", dest="begin", type=float, default=0.0, help="start of the range to spread frames over (default: 0)")
    p.add_argument("--to", dest="end", type=float, default=None, help="end of the range (default: end of each file)")
    p.add_argument("--count", type=int, default=None, help="frames per video (default: 12 for one file, 4 for several; up to 48 in all)")
    p.add_argument("--region", default=None, help="show only this part, as left,top,right,bottom shares, to try a region before using it")
    p.add_argument("--columns", type=int, default=None, help="frames per row (default: 4, or 7 for vertical video)")
    p.set_defaults(func=_footage)

    p = tree.add("media", "transcribe", help="Turn speech into words with exact times, on this computer")
    p.add_argument("file", help="recording")
    p.add_argument("-o", "--output", default=None, help="where to write the words (default: <name>.words.json in this folder)")
    p.add_argument("--model", default=None, help="whisper.cpp model file, or part of its name")
    p.add_argument("--language", default="auto", help="such as en, ja, or ko (default: auto)")
    p.add_argument("--prompt", default=None, help="names and terms to spell correctly")
    p.set_defaults(func=_transcribe)


def _load(args: argparse.Namespace) -> tuple[dict[str, Any], Path]:
    path = Path(args.story).expanduser()
    return json.loads(path.read_text(encoding="utf-8")), path.resolve().parent


def _plan(args: argparse.Namespace) -> int:
    story, folder = _load(args)
    with profiles.use(choose_profile(args)):
        plan = plan_story(story, folder=folder, check_files=True, pad=args.pad, max_pause=args.max_pause)
    beats = [
        {k: v for k, v in {
            "beat": b["beat"], "at": round(b["at"], 2), "duration": round(b["duration"], 2), "say": b["say"] or None,
            "chapter": (b.get("chapter") or {}).get("text"), "steps": [f"{s['op']} +{s['offset']:.2f}" for s in b["steps"]] or None,
        }.items() if v is not None}
        for b in plan["beats"]
    ]
    emit({"duration": plan["duration"], "beats": beats, "notes": plan["notes"]}, as_json=args.json)
    return 0


def _build(args: argparse.Namespace) -> int:
    story, folder = _load(args)
    doc, prof = open_project(args)
    with profiles.use(prof):
        if args.replace:
            doc.empty_timeline()
        res = build_story(doc, story, folder=folder, check_files=True, pad=args.pad, max_pause=args.max_pause)
        res["profile"] = prof.name if prof else None
        res["next"] = f"fcp-cli project check {args.xml} --json"
        return save(doc, args, res)


def _schema(args: argparse.Namespace) -> int:
    example = {
        "voice": "voiceover.wav",
        "words": "voiceover.words.json",
        "captions": "minimal",
        "music": [{"file": "calm.mp3"}, {"file": "tense.mp3", "from_beat": "monster"}],
        "beats": [
            {"say": "Making a game is hard", "show": "gameplay.mov", "text": {"text": "(it is)", "style": "aside", "on": "hard"}},
            {"say": "So I made a monster", "id": "monster", "chapter": "Chapter 1", "subtitle": "The monster",
             "show": {"op": "clip.card", "media": "monster.png", "background": "white"},
             "do": [{"op": "callout.add", "point": [0.6, 0.4], "on": "monster"}]},
            {"pause": 1.2, "do": [{"op": "gag.meme", "media": "stare.png"}]},
        ],
    }
    emit({
        "story": STORY_KEYS,
        "beat": BEAT_KEYS,
        "timing": "on takes a spoken word, word#2 for its second use, or seconds into the beat; at and target are filled in when left out",
        "names": "$show is this beat's picture, $voice its voice clip, and as names any step for later ones",
        "paths": "relative to the storyboard file",
        "example": example,
    }, as_json=True)
    return 0


def _check(args: argparse.Namespace) -> int:
    return _report(args, audit)


def _levels(args: argparse.Namespace) -> int:
    return _report(args, level_report)


def _report(args: argparse.Namespace, measure: Callable[[FCPDocument], dict[str, Any]]) -> int:
    doc, prof = open_project(args)
    with profiles.use(prof):
        res = measure(doc)
    lines = [f"{'passed' if res['passed'] else 'problems found'} ({res['profile']}): " + ", ".join(f"{k}={v}" for k, v in res["measured"].items())]
    lines += [f"  [{i['severity']}] {'' if 'at' not in i else str(i['at']) + 's '}{i['message']}. {i['fix']}" for i in res["issues"]]
    emit(res, as_json=args.json, text="\n".join(lines))
    return 0 if res["passed"] else EXIT_VALIDATION


def _preview(args: argparse.Namespace) -> int:
    doc, _ = open_project(args)
    length = doc.recalculate_spine().to_seconds()
    if args.at:
        times = [float(t) for t in str(args.at).split(",") if t.strip()]
        if late := [t for t in times if not 0 <= t < length]:
            raise FcpCliError(f"{late[0]:g}s is outside the timeline", code="out_of_range", hint=f"The timeline is {length:g}s long")
    else:
        times = pick_times(length, count=max(1, min(48, args.count)), begin=args.begin, end=args.end)
    path = Path(args.xml).expanduser()
    out = Path(args.output) if args.output else path.with_name(f"{path.stem}.preview.jpg")
    emit(render_sheet(doc, times[:48], out, columns=args.columns and max(1, args.columns)), as_json=args.json)
    return 0


def _footage(args: argparse.Namespace) -> int:
    region = check_region([float(v) for v in args.region.split(",")]) if args.region else None
    given = [float(t) for t in args.at.split(",") if t.strip()] if args.at else None
    count = args.count or (12 if len(args.files) == 1 else 4)
    shots = []
    for file in args.files:
        info = probe_media(file)
        length = 0.0 if info.is_still else info.duration.to_seconds()
        if given and not info.is_still and (late := [t for t in given if not 0 <= t < length]):
            raise FcpCliError(f"{late[0]:g}s is outside {Path(file).name}", code="out_of_range", hint=f"It is {length:g}s long")
        shots += [(info, t) for t in ([0.0] if info.is_still else given or pick_times(length, count=max(1, count), begin=args.begin, end=args.end))]
    if len(shots) > 48:
        raise FcpCliError(f"{len(shots)} frames do not fit on one sheet; the most is 48", hint="Use a smaller --count, or fewer files at a time")
    emit(footage_sheet(shots, args.output or "footage.preview.jpg", region=region, columns=args.columns and max(1, args.columns)), as_json=args.json)
    return 0


def _transcribe(args: argparse.Namespace) -> int:
    res = transcribe(args.file, model=args.model, language=args.language, prompt=args.prompt)
    out = Path(args.output).expanduser() if args.output else Path.cwd() / f"{Path(args.file).stem}.words.json"
    lines = sentences(res["words"])
    if not args.dry_run:
        out.write_text(json.dumps({"file": res["file"], "language": res["language"], "words": res["words"]}, ensure_ascii=False, indent=0), encoding="utf-8")
    payload = {
        "words_file": str(out.resolve()),
        "language": res["language"],
        "words": len(res["words"]),
        "duration": round(res["words"][-1]["end"], 1),
        "sentences": lines,
    }
    emit(payload, as_json=args.json, text="\n".join(f"{line['at']:7.1f}  {line['text']}" for line in lines) + f"\n\nWords written to {out}")
    return 0
