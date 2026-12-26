"""Media analysis and the catalog of installed effects and sounds."""

from __future__ import annotations

import argparse
from typing import Any

from fcp_cli import profiles
from fcp_cli.catalog.registry import get_registry
from fcp_cli.commands import Tree, choose_profile, cut, emit, pick_fields
from fcp_cli.core.beats import detect_beats
from fcp_cli.core.media import analyze_loudness, detect_peaks, detect_silence, media_files, probe_media

KINDS = ["video", "transition", "title", "generator", "audio", "audio-bundle", "sfx"]


def register(tree: Tree) -> None:
    def media(name: str, help: str, func: Any) -> argparse.ArgumentParser:
        p = tree.add("media", name, help=help)
        p.add_argument("file", help="media file")
        p.set_defaults(func=func)
        return p

    media("probe", "Show length, size, frame rate, and audio of a file", _probe)
    p = media("detect-silence", "Find speech and silence", _silence)
    p.add_argument("--noise-db", type=float, default=-35.0, help="quieter than this counts as silence")
    p.add_argument("--min-duration", type=float, default=0.4, help="shortest silence, in seconds")
    p.add_argument("--start", type=float, default=None, help="seconds into the file")
    p.add_argument("--duration", type=float, default=None, help="seconds to analyze")
    p = media("loudness", "Measure loudness in LUFS and the true peak", _loudness)
    p.add_argument("--duration", type=float, default=None, help="seconds to analyze")
    p = media("beats", "Find the tempo, beats, bar starts, and drops of a song", _beats)
    p.add_argument("--start", type=float, default=0.0, help="seconds into the song")
    p.add_argument("--max-duration", type=float, default=180.0, help="seconds to analyze")
    p.add_argument("--all", action="store_true", help="also list every beat and onset")
    p = media("peaks", "Find loud moments, for sounds without a steady beat", _peaks)
    p.add_argument("--threshold-db", type=float, default=-12.0, help="louder than this counts")
    p.add_argument("--min-gap", type=float, default=0.35, help="seconds between peaks")
    p.add_argument("--max-duration", type=float, default=120.0, help="seconds to analyze")

    def paged(p: argparse.ArgumentParser, limit: int) -> None:
        p.add_argument("--limit", type=int, default=limit, help=f"how many to show (default: {limit}; 0 for all)")
        p.add_argument("--skip", type=int, default=0, help="how many to skip")
        p.add_argument("--fields", default="name,category", help="comma-separated: name, category, kind, source, uid, path")

    p = tree.add("media", "find", help="Search the images, memes, and songs in the profile's own media folders")
    p.add_argument("query", nargs="?", default="", help="words in the file or folder name; everything when omitted")
    p.add_argument("--limit", type=int, default=40, help="how many to show (default: 40; 0 for all)")
    p.add_argument("--skip", type=int, default=0, help="how many to skip")
    p.set_defaults(func=_find)

    p = tree.add("catalog", "list", help="List installed effects, titles, transitions, generators, and sounds")
    p.add_argument("--type", dest="kind", choices=KINDS, default=None, help="kind of item")
    p.add_argument("--query", default=None, help="words to look for")
    paged(p, 40)
    p.set_defaults(func=_catalog_list)
    p = tree.add("catalog", "inspect", help="Show one item and the parameters it publishes")
    p.add_argument("kind", choices=KINDS[:-1])
    p.add_argument("query", help="name or alias")
    p.set_defaults(func=_catalog_inspect)
    p = tree.add("sfx", "search", help="Search installed sounds, best match first")
    p.add_argument("query", help="words such as whoosh or metal hit")
    paged(p, 15)
    p.set_defaults(func=_sfx_search)


def _probe(args: argparse.Namespace) -> int:
    emit(probe_media(args.file).to_dict(), as_json=args.json)
    return 0


def _find(args: argparse.Namespace) -> int:
    with profiles.use(choose_profile(args)):
        files = media_files()
    words = args.query.lower().split()
    found = [{"name": f.name, "folder": f.parent.name, "path": str(f)} for f in files]
    found = [f for f in found if all(w in f"{f['folder']} {f['name']}".lower() for w in words)]
    page, more = cut(found, args.limit, args.skip)
    out: dict[str, Any] = {"items": page}
    if more:
        out["truncated"] = more
    emit(out, as_json=args.json, text="\n".join(f"{f['folder']}/{f['name']}" for f in page) or "Nothing found. The folders are media_dirs in the profile's assets section.")
    return 0


def _silence(args: argparse.Namespace) -> int:
    res = detect_silence(args.file, noise_db=args.noise_db, min_duration=args.min_duration, start_time=args.start, duration=args.duration)
    emit(res, as_json=args.json, text=f"Found {len(res['silences'])} silences, {len(res['speech'])} speech segments")
    return 0


def _loudness(args: argparse.Namespace) -> int:
    emit(analyze_loudness(args.file, duration=args.duration), as_json=args.json)
    return 0


def _beats(args: argparse.Namespace) -> int:
    res = detect_beats(args.file, start=args.start, max_duration=args.max_duration)
    if not args.all:
        res = {**res, "beats": len(res["beats"]), "onsets": len(res["onsets"]), "downbeats": res["downbeats"][:16]}
    emit(res, as_json=args.json)
    return 0


def _peaks(args: argparse.Namespace) -> int:
    res = detect_peaks(args.file, threshold_db=args.threshold_db, min_gap=args.min_gap, max_duration=args.max_duration)
    emit(res, as_json=args.json, text=f"Found {len(res['peaks'])} peaks")
    return 0


def _emit_entries(args: argparse.Namespace, entries: list[Any]) -> int:
    page, more = cut([e.to_dict() for e in entries], args.limit, args.skip)
    items = pick_fields(page, args.fields)
    out: dict[str, Any] = {"items": items}
    if more:
        out["truncated"] = more
    text = "\n".join("  ".join(str(v) for v in i.values()) for i in items) or "No matches."
    if more:
        text += f"\n({more['shown']} of {more['total']}; continue with {more['next']})"
    emit(out, as_json=args.json, text=text)
    return 0


def _catalog_list(args: argparse.Namespace) -> int:
    with profiles.use(choose_profile(args)):
        return _emit_entries(args, get_registry().list_items(kind=args.kind, query=args.query))


def _catalog_inspect(args: argparse.Namespace) -> int:
    with profiles.use(choose_profile(args)):
        emit(get_registry().inspect(args.kind, args.query), as_json=args.json)
    return 0


def _sfx_search(args: argparse.Namespace) -> int:
    with profiles.use(choose_profile(args)):
        return _emit_entries(args, get_registry().search_sfx(args.query, limit=10_000))
